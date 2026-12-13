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
