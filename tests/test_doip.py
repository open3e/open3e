"""Shared DoIP session (Open3Edoip.py), tested with a small gateway which serves the newest connection only."""
import socket
import struct
import threading

import pytest
from udsoncan.exceptions import TimeoutException

import open3e.Open3Edoip as doip
from open3e.Open3Edoip import DoipConnection

IP = "127.0.0.1"
REQUEST = b'\x22\x01\x00'


class Gateway():
    ECUS = (0x680, 0x684)       # respond
    SILENT = 0x690              # acknowledged, but no response
    LATE = 0x691                # no response, sends one of another ECU

    def __init__(self):
        self.listener = socket.create_server((IP, 0))
        self.port = self.listener.getsockname()[1]
        self.conns = []
        self.requests = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            self.drop()
            self.conns.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def drop(self):
        for conn in self.conns:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _serve(self, conn):
        def tx(ptype, data):
            conn.sendall(struct.pack("!BBHL", 2, 0xfd, ptype, len(data)) + data)
        try:
            while head := conn.recv(8, socket.MSG_WAITALL):
                _, _, ptype, size = struct.unpack("!BBHL", head)
                data = conn.recv(size, socket.MSG_WAITALL)
                if ptype == 5:      # routing activation, own address of the gateway is 1
                    tx(6, data[:2] + b'\x00\x01\x10' + bytes(4))
                    continue
                tester, target = data[:2], data[2:4]
                address = int.from_bytes(target, "big")
                self.requests.append((address, data[4:]))
                if address in self.ECUS:
                    tx(0x8002, target + tester + b'\x00')
                    tx(0x8001, target + tester + b'\x62\x01\x00' + target)
                elif address == self.SILENT:
                    tx(0x8002, target + tester + b'\x00')
                elif address == self.LATE:
                    tx(0x8002, target + tester + b'\x00')
                    tx(0x8001, b'\x06\x80' + tester + b'\x62\x01\x00\xff')
                else:
                    tx(0x8003, target + tester + b'\x03')
        except OSError:
            pass
        conn.close()


@pytest.fixture
def gateway(monkeypatch):
    gw = Gateway()
    client = doip.DoIPClient
    monkeypatch.setattr(doip, "DoIPClient", lambda ip, address: client(ip, address, tcp_port=gw.port))
    yield gw
    gw.listener.close()
    gw.drop()
    assert doip._sessions == {}     # every test has to close its connections


def read(conn, timeout=1):
    conn.send(REQUEST)
    return conn.wait_frame(timeout=timeout, exception=True)


def test_ecus_share_one_session(gateway):
    a, b = DoipConnection(IP, 0x680).open(), DoipConnection(IP, 0x684).open()
    assert [read(c) for c in (a, b, a)] == [b'\x62\x01\x00\x06\x80', b'\x62\x01\x00\x06\x84', b'\x62\x01\x00\x06\x80']
    assert len(gateway.conns) == 1
    b.close()
    b.close()                       # closing twice must not close the session of the others
    assert read(a) == b'\x62\x01\x00\x06\x80'
    client = a._session.client
    a.close()
    assert client._tcp_sock.fileno() == -1


def test_unknown_address_keeps_session(gateway):
    with DoipConnection(IP, 0x681).open() as absent, DoipConnection(IP, 0x680).open() as conn:
        with pytest.raises(OSError, match="code: 3"):
            read(absent)
        assert read(conn)
    assert len(gateway.conns) == 1


@pytest.mark.parametrize("address", [Gateway.SILENT, Gateway.LATE])
def test_no_response(gateway, address):
    with DoipConnection(IP, address).open() as silent, DoipConnection(IP, 0x680).open() as conn:
        with pytest.raises(TimeoutException):
            read(silent, timeout=0.2)
        assert read(conn) == b'\x62\x01\x00\x06\x80'
    assert len(gateway.conns) == 1


def test_reconnects_without_repeating_requests(gateway):
    with DoipConnection(IP, 0x680).open() as conn:
        read(conn)
        gateway.drop()
        threading.Event().wait(0.1)
        assert read(conn) == b'\x62\x01\x00\x06\x80'
    assert len(gateway.conns) == 2
    assert len(gateway.requests) == 2
