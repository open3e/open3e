"""
DoIP connection of open3e.

A CAN bus can be used by many sockets at the same time. A DoIP gateway is different: every
connection is a TCP session of its own, and the gateway of the Viessmann devices seems to serve
the newest one only (issue #338). So all ECUs of one process share one session per gateway, and
each request carries the address of the ECU it is meant for.

    conn = DoipConnection("192.168.1.1", 0x680)

is used like any other udsoncan connection. The session is opened with the first connection and
closed with the last one. Requests have to be sent one after the other, so there must not be
several threads sending requests to the same gateway.
"""

import select
import socket
import threading
import time

from doipclient import DoIPClient
from doipclient.messages import DiagnosticMessage
from udsoncan.connections import BaseConnection
from udsoncan.exceptions import TimeoutException


class _Session():
    """One TCP session to a gateway, shared by all connections of this process."""

    def __init__(self, ip:str, address:int):
        self.ip = ip
        self.address = address
        self.users = 0
        self.client = None
        self.connect()

    def connect(self):
        self.disconnect()
        self.client = DoIPClient(self.ip, self.address)

    def disconnect(self):
        client, self.client = self.client, None
        if client is not None:
            client.close()

    def _closed_by_gateway(self) -> bool:
        sock = self.client._tcp_sock
        try:
            readable, _, _ = select.select([sock], [], [], 0)
            return bool(readable) and sock.recv(1, socket.MSG_PEEK) == b''
        except OSError:
            return True

    def send(self, address:int, payload:bytes):
        # Reconnect before anything is sent. A request which failed is never repeated here,
        # it could be a write.
        if self.client is None or self._closed_by_gateway():
            self.connect()
        try:
            self.client.send_diagnostic_to_address(address, bytearray(payload))
        except OSError as e:
            # No errno: the gateway rejected the request, e.g. unknown address. The session is fine.
            # Otherwise it is lost, the next request opens a new one.
            if isinstance(e, TimeoutError) or e.errno is not None:
                self.disconnect()
            raise

    def receive(self, address:int, timeout:float) -> bytes:
        end = time.monotonic() + timeout
        while self.client is not None:
            left = end - time.monotonic()
            if left <= 0:
                break
            msg = self.client.read_doip(timeout=left)
            # skip everything else, e.g. a late response of another ECU
            if isinstance(msg, DiagnosticMessage) and msg.source_address == address:
                return bytes(msg.user_data)
        raise TimeoutError("ECU failed to respond in time")


_sessions = {}      # ip:_Session
_lock = threading.Lock()


class DoipConnection(BaseConnection):
    """udsoncan connection to one ECU, using the shared session of the gateway."""

    def __init__(self, ip:str, ecutx:int, name:str=None):
        BaseConnection.__init__(self, name)
        self.ip = ip
        self.ecutx = ecutx
        self.opened = False
        with _lock:
            if ip not in _sessions:
                _sessions[ip] = _Session(ip, ecutx)
            self._session = _sessions[ip]
            self._session.users += 1

    def open(self):
        self.opened = True
        return self

    def close(self):
        self.opened = False
        with _lock:
            session, self._session = self._session, None
            if session is None:
                return      # closed already
            session.users -= 1
            if session.users == 0:
                del _sessions[self.ip]
                session.disconnect()

    def is_open(self):
        return self.opened

    def __enter__(self):
        return self

    def __exit__(self, type, value, traceback):
        self.close()

    def specific_send(self, payload, timeout=None):
        if self._session is None:
            raise RuntimeError("DoIP connection is closed")
        self._session.send(self.ecutx, payload)

    def specific_wait_frame(self, timeout=2):
        if self._session is None:
            raise RuntimeError("DoIP connection is closed")
        try:
            return self._session.receive(self.ecutx, 2 if timeout is None else timeout)
        except TimeoutError as e:
            raise TimeoutException(str(e)) from e

    def empty_rxqueue(self):
        pass

    def empty_txqueue(self):
        pass
