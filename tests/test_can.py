"""
Open3Ecan: CAN channel syntax and the shared bus for interfaces that can be opened
only once (e.g. a USB-CAN adapter with slcan firmware on a serial port).

python-can's `virtual` interface stands in for the adapter: `virtual:<name>` goes
through the shared bus like `slcan:/dev/ttyACM0`, and a plain virtual bus on the
same channel plays the other devices on the CAN bus.
"""

import threading
import time
import uuid

import can
import isotp
import pytest

import open3e.Open3Ecan as o3can
from open3e.Open3EbusGuard import BusGuard, CAN_FILTER


@pytest.mark.parametrize("spec, expected", [
    ("can0", ("socketcan", "can0")),
    ("vcan3", ("socketcan", "vcan3")),
    ("/dev/ttyACM0", ("slcan", "/dev/ttyACM0")),
    ("/dev/cuaU1", ("slcan", "/dev/cuaU1")),
    ("COM3", ("slcan", "COM3")),
    ("com12", ("slcan", "com12")),
    ("slcan:/dev/ttyACM0", ("slcan", "/dev/ttyACM0")),
    ("slcan:COM3", ("slcan", "COM3")),
    ("gs_usb:0", ("gs_usb", "0")),
    ("socketcan:can1", ("socketcan", "can1")),
    ("nosuchiface:x", ("socketcan", "nosuchiface:x")),
])
def test_parse_channel(spec, expected):
    assert o3can.parse_channel(spec) == expected


@pytest.fixture
def channel():
    name = "o3e-" + uuid.uuid4().hex[:8]
    yield name
    o3can._close_all()


def recv_all(bus, timeout=0.3):
    out = []
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        msg = bus.recv(0.05)
        if msg is not None:
            out.append(msg)
    return out


def test_one_shared_bus_per_channel(channel):
    a = o3can.open_bus("virtual:" + channel)
    b = o3can.open_bus("virtual:" + channel)
    assert isinstance(a, o3can.SharedBusClient)
    assert a._shared is b._shared
    assert len(o3can._shared) == 1
    a.shutdown()
    assert len(o3can._shared) == 1          # b still uses it
    b.shutdown()
    assert o3can._shared == {}              # last client closes the adapter
    c = o3can.open_bus("virtual:" + channel)   # and it can be opened again
    c.shutdown()


def test_received_frames_go_to_every_client(channel):
    peer = can.Bus(interface="virtual", channel=channel)
    a = o3can.open_bus("virtual:" + channel)
    b = o3can.open_bus("virtual:" + channel)
    try:
        peer.send(can.Message(arbitration_id=0x690, data=b"\x03\x62\x01\x00", is_extended_id=False))
        for bus in (a, b):
            got = recv_all(bus)
            assert [m.arbitration_id for m in got] == [0x690]
            assert got[0].is_rx is True
    finally:
        a.shutdown(); b.shutdown(); peer.shutdown()


def test_sent_frames_reach_the_bus_and_other_clients_as_local(channel):
    peer = can.Bus(interface="virtual", channel=channel)
    a = o3can.open_bus("virtual:" + channel)
    b = o3can.open_bus("virtual:" + channel)
    try:
        a.send(can.Message(arbitration_id=0x680, data=b"\x03\x22\x01\x00", is_extended_id=False))
        assert [m.arbitration_id for m in recv_all(peer)] == [0x680]
        got = recv_all(b)
        assert [m.arbitration_id for m in got] == [0x680]
        assert got[0].is_rx is False        # like the SocketCAN loopback
        assert recv_all(a) == []            # no echo to the sender itself
    finally:
        a.shutdown(); b.shutdown(); peer.shutdown()


def test_filters_per_client(channel):
    peer = can.Bus(interface="virtual", channel=channel)
    a = o3can.open_bus("virtual:" + channel, can_filters=[CAN_FILTER])
    b = o3can.open_bus("virtual:" + channel, can_filters=[{"can_id": 0x123, "can_mask": 0x7FF}])
    try:
        for cid in (0x123, 0x691, 0x7DF):
            peer.send(can.Message(arbitration_id=cid, data=b"\x01\x00", is_extended_id=False))
        assert [m.arbitration_id for m in recv_all(a)] == [0x691]
        assert [m.arbitration_id for m in recv_all(b)] == [0x123]
    finally:
        a.shutdown(); b.shutdown(); peer.shutdown()


def test_isotp_over_shared_bus(channel):
    """A multi-frame ISO-TP transfer in both directions, as open3e's UDS requests use it."""
    peer_bus = can.Bus(interface="virtual", channel=channel)
    ours_bus = o3can.open_bus("virtual:" + channel)
    other_bus = o3can.open_bus("virtual:" + channel)        # e.g. the bus guard, reading along
    params = {"tx_padding": 0, "tx_data_min_length": 8, "blocksize": 0, "stmin": 0}
    ours = isotp.CanStack(ours_bus, address=isotp.Address(isotp.AddressingMode.Normal_11bits, txid=0x680, rxid=0x690), params=params)
    peer = isotp.CanStack(peer_bus, address=isotp.Address(isotp.AddressingMode.Normal_11bits, txid=0x690, rxid=0x680), params=params)
    for s in (ours, peer):
        s.start()
    try:
        request = bytes(range(40))
        reply = bytes(range(100, 160))
        ours.send(request)
        assert peer.recv(block=True, timeout=3) == request
        peer.send(reply)
        assert ours.recv(block=True, timeout=3) == reply
        assert len(recv_all(other_bus)) > 2     # the other client saw the whole exchange
    finally:
        for s in (ours, peer):
            s.stop()
        ours_bus.shutdown(); other_bus.shutdown(); peer_bus.shutdown()


def test_bus_guard_on_shared_bus(channel):
    """The guard holds on a foreign programming frame, but not on open3e's own one."""
    spec = "virtual:" + channel
    guard = BusGuard(spec, use_state_file=False)
    guard.start()
    peer = can.Bus(interface="virtual", channel=channel)
    ours = o3can.open_bus(spec)
    try:
        ours.send(can.Message(arbitration_id=0x68C, data=bytes.fromhex("021101"), is_extended_id=False))
        time.sleep(0.3)
        assert guard.status()["critical"] == 0      # own frame, sent on this host
        peer.send(can.Message(arbitration_id=0x68C, data=bytes.fromhex("021101"), is_extended_id=False))
        deadline = time.monotonic() + 2
        while guard.status()["critical"] == 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert guard.status()["critical"] == 1
    finally:
        guard.stop()
        ours.shutdown(); peer.shutdown()


def test_own_frames_reported_back_by_the_interface_are_skipped(channel):
    """Interfaces like gs_usb report sent frames with is_rx False: send() already passed them on."""
    a = o3can.open_bus("virtual:" + channel)
    b = o3can.open_bus("virtual:" + channel)
    a._shared.bus.receive_own_messages = True   # the adapter reports our own frames back
    try:
        a.send(can.Message(arbitration_id=0x680, data=b"\x01", is_extended_id=False))
        got = recv_all(b)
        assert [(m.arbitration_id, m.is_rx) for m in got] == [(0x680, False)]   # once, as local
        assert recv_all(a) == []                # no echo to the sender
    finally:
        a.shutdown(); b.shutdown()


@pytest.fixture
def port(tmp_path, monkeypatch):
    """A path standing in for a serial port; the virtual interface takes any channel name."""
    p = tmp_path / "ttyACM0"
    p.write_bytes(b"")
    monkeypatch.setenv("OPEN3E_BUSGUARD_DIR", str(tmp_path))
    yield str(p)
    o3can._close_all()


def foreign_lock(port):
    """Take the port's lock like a second open3e process would."""
    import fcntl, os
    fd = os.open(o3can.lock_file_path(port), os.O_RDONLY | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


@pytest.mark.skipif(not hasattr(__import__("os"), "fork"), reason="POSIX only")
def test_port_is_locked_while_open(port):
    import os
    a = o3can.open_bus("virtual:" + port)
    b = o3can.open_bus("virtual:" + port)       # same process: shares the bus, no conflict
    assert foreign_lock(port) is None           # another process cannot take the port
    a.shutdown()
    assert foreign_lock(port) is None           # still in use by b
    b.shutdown()
    fd = foreign_lock(port)                     # released with the last client
    assert fd is not None
    os.close(fd)


@pytest.mark.skipif(not hasattr(__import__("os"), "fork"), reason="POSIX only")
def test_second_process_on_a_locked_port_fails_before_opening(port, monkeypatch):
    import os
    fd = foreign_lock(port)
    opened = []
    monkeypatch.setattr(o3can.can, "Bus", lambda **kw: opened.append(kw))
    try:
        with pytest.raises(can.CanInitializationError, match="in use"):
            o3can.open_bus("virtual:" + port)
        assert opened == []                     # adapter not touched (no C/S5/O sent)
        assert o3can._shared == {}
    finally:
        os.close(fd)


def test_o3eclass_close_releases_its_bus_client(channel):
    """O3Eclass.close() shuts its bus down, so e.g. the listener's service 77 writes leak no clients."""
    from open3e.Open3Eclass import O3Eclass
    import open3e.Open3EbusGuard as bg
    spec = "virtual:" + channel
    first = O3Eclass(ecutx=0x680, can=spec)
    try:
        shared = o3can._shared[("virtual", channel)]
        n = len(shared._clients)
        for _ in range(5):
            O3Eclass(ecutx=0x680, can=spec).close()
        assert len(shared._clients) == n
        first.close()
        assert len(shared._clients) == n - 1
    finally:
        guard = bg._guards.pop(spec, None)
        if guard is not None:
            guard.stop()


@pytest.mark.skipif(not hasattr(__import__("os"), "fork"), reason="POSIX only")
def test_lock_does_not_open_the_port(port, monkeypatch):
    """Some systems (e.g. OpenBSD) allow a serial port to be opened only once: leave it to the interface."""
    import os
    real_open = os.open
    opened = []
    monkeypatch.setattr(o3can.os, "open", lambda path, *a, **kw: (opened.append(path), real_open(path, *a, **kw))[1])
    fd = o3can._lock_port(port)
    try:
        assert port not in opened
        assert set(opened) == {o3can.lock_file_path(port)}
    finally:
        os.close(fd)


def test_lock_file_follows_symlinks(port, tmp_path):
    link = tmp_path / "by-id-canable"
    link.symlink_to(port)
    assert o3can.lock_file_path(str(link)) == o3can.lock_file_path(port)


@pytest.mark.skipif(not hasattr(__import__("os"), "fork"), reason="POSIX only")
def test_existing_lock_file_is_opened_without_creating_it(port, monkeypatch):
    """Linux refuses O_CREAT in /tmp for an existing file of another user (fs.protected_regular)."""
    import os
    fd = foreign_lock(port)
    real_open = os.open

    def protected_open(path, flags, *a, **kw):
        if flags & os.O_CREAT and os.path.exists(path):
            raise PermissionError(13, "Permission denied", path)
        return real_open(path, flags, *a, **kw)
    monkeypatch.setattr(o3can.os, "open", protected_open)
    try:
        with pytest.raises(can.CanInitializationError, match="in use"):
            o3can._lock_port(port)
    finally:
        os.close(fd)
