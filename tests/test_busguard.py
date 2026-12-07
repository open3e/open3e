"""
Bus guard (Open3EbusGuard): classification of foreign frames, hold, gap after
ordinary traffic, status file shared between processes, guarded connection.
No CAN interface needed.

A miss in the classification is silent in the bad direction: open3e keeps
polling into a download. A false alarm is loud but harmless. The cases follow
test/test_busguard.c of open3e-esp32, so both projects behave the same.
"""

import json
import os
import queue
import time
from unittest.mock import MagicMock

import can
import isotp
import pytest

from open3e import Open3EbusGuard as bg
from open3e.Open3EbusGuard import BusGuard, BusGuardBlocked, classify, CRITICAL, UDS, NONE


def cls(can_id, hexstr):
    return classify(can_id, bytes.fromhex(hexstr))[0]


# ~~~~~~ classification ~~~~~~

@pytest.mark.parametrize("can_id,frame,expected", [
    # the replies seen in discussion #413
    (0x69C, "0471010203", CRITICAL),            # RoutineControl reply
    (0x69C, "025101", CRITICAL),                # ECUReset reply
    (0x69C, "0474200FFA", CRITICAL),            # RequestDownload reply
    (0x69C, "027601", CRITICAL),                # TransferData reply
    # and the requests that cause them
    (0x68C, "0431010203", CRITICAL),            # RoutineControl request
    (0x68C, "021101", CRITICAL),                # ECUReset request
    (0x68C, "100B340044000100", CRITICAL),      # RequestDownload, first frame
    (0x68C, "1102360100112233", CRITICAL),      # TransferData, first frame
    (0x68C, "0137", CRITICAL),                  # RequestTransferExit
    (0x68C, "021002", CRITICAL),                # programming session
    (0x68C, "021083", CRITICAL),                # extended session, reply suppressed
    (0x69C, "065003003201F4", CRITICAL),        # session reply
    (0x69C, "037F3433", CRITICAL),              # refused download
    (0x69C, "037F3178", CRITICAL),              # routine pending
    # ordinary traffic: a gap, not a hold
    (0x680, "0322010C", UDS),                   # read request
    (0x690, "0562010C1234", UDS),               # read reply
    (0x690, "1027620100AABBCC", UDS),           # read reply, first frame
    (0x680, "052E018C0102", UDS),               # write request
    (0x680, "1009770204011122", UDS),           # Viessmann's write service 77
    (0x690, "0177", UDS),                       # its service byte as a reply is not a download
    (0x680, "021001", UDS),                     # default session
    (0x680, "023E80", UDS),                     # tester present
    (0x690, "037F2231", UDS),                   # refused read
    # not a message start at all
    (0x68C, "2136343536373811", NONE),          # consecutive frame
    (0x69C, "300000", NONE),                    # flow control
    (0x693, "21010C0512340000", NONE),          # collect stream
    (0x68C, "0731", NONE),                      # single frame longer than the frame
    (0x68C, "1005340000000000", NONE),          # first frame shorter than a single one
    (0x451, "021101", NONE),                    # outside the diagnostic range
    (0x700, "021101", NONE),                    # outside the diagnostic range
    (0x68C, "02", NONE),                        # one byte
])
def test_classify(can_id, frame, expected):
    assert cls(can_id, frame) == expected


def test_classify_returns_service_byte():
    assert classify(0x68C, bytes.fromhex("1102360100112233")) == (CRITICAL, 0x36)
    assert classify(0x690, bytes.fromhex("0562010C1234")) == (UDS, 0x62)
    assert classify(0x693, bytes.fromhex("21010C0512340000")) == (NONE, None)


def test_can_filter_covers_diagnostic_range_only():
    f = bg.CAN_FILTER
    match = lambda i: (i & f["can_mask"]) == (f["can_id"] & f["can_mask"])
    assert all(match(i) for i in range(0x680, 0x700))
    assert not any(match(i) for i in list(range(0x600, 0x680)) + list(range(0x700, 0x780)) + [0x451, 0x250])


# ~~~~~~ hold and gap ~~~~~~

class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t
        self.m = 1000.0

    def time(self):
        return self.t

    def mono(self):
        return self.m

    def sleep(self, s):
        self.t += s
        self.m += s

    def advance(self, s):
        self.sleep(s)


def make_guard(clock, **kw):
    kw.setdefault("use_state_file", False)
    return BusGuard("can0", clock=clock.time, monotonic=clock.mono, sleep=clock.sleep, **kw)


def note(g, can_id, hexstr, is_rx=True):
    g.note(can_id, bytes.fromhex(hexstr), is_rx)


def test_hold():
    c = Clock()
    g = make_guard(c)
    c.advance(1)
    assert not g.blocked()
    note(g, 0x680, "0322010C")
    assert not g.blocked(), "an ordinary request does not hold"
    c.advance(0.05)
    assert g.settle_remaining(0x680) == pytest.approx(0.10), "but asks for a gap"
    c.advance(0.10)
    assert g.settle_remaining(0x680) == pytest.approx(0, abs=1e-9), "which ends"

    note(g, 0x68C, "100B340044000100")
    assert g.blocked(), "a download holds"
    st = g.status()
    assert st["state"] == "hold" and st["id"] == "0x68C" and st["sid"] == "0x34"
    assert st["holds"] == 1 and st["critical"] == 1
    assert st["until"] == pytest.approx(c.time() + bg.HOLD_S)

    c.advance(bg.HOLD_S - 1)
    assert g.blocked(), "still held just before the end"
    note(g, 0x69C, "027601")
    c.advance(2)
    assert g.blocked(), "each further frame extends it"
    st = g.status()
    assert st["holds"] == 1 and st["critical"] == 2, "without starting a second hold"
    c.advance(bg.HOLD_S - 2)
    assert not g.blocked(), "released after the silence"


def test_release_by_hand():
    c = Clock()
    g = make_guard(c)
    note(g, 0x68C, "021101")
    assert g.blocked()
    c.advance(1)
    g.release()
    assert not g.blocked(), "released by hand"
    c.advance(1)
    note(g, 0x68C, "021101")
    assert g.blocked(), "the next frame holds again"
    assert g.status()["holds"] == 2


def test_switched_off():
    c = Clock()
    g = make_guard(c)
    g.set_enabled(False)
    note(g, 0x68C, "021101")
    assert not g.blocked(), "switched off: free"
    assert g.settle_remaining(0x68C) == 0, "switched off: no gap either"
    g.check(0x68C)  # does not raise
    st = g.status()
    assert st["critical"] == 1 and st["state"] == "free" and not st["enabled"], "but still counts what it sees"
    c.advance(1)
    g.set_enabled(True)
    assert not g.blocked(), "switched on again: old frames do not hold"


def test_shorter_hold():
    c = Clock()
    g = make_guard(c, hold=60)
    note(g, 0x68C, "021101")
    c.advance(59)
    assert g.blocked()
    c.advance(1)
    assert not g.blocked()


def test_local_frames_ignored_unless_test_mode(monkeypatch):
    c = Clock()
    monkeypatch.delenv(bg.ENV_LOCAL, raising=False)
    g = make_guard(c)
    note(g, 0x68C, "021101", is_rx=False)
    assert not g.blocked() and g.status()["foreign"] == 0

    monkeypatch.setenv(bg.ENV_LOCAL, "1")
    g = make_guard(c)
    note(g, 0x68C, "021101", is_rx=False)
    assert g.blocked()


def test_first_request_waits_for_a_gap():
    c = Clock()
    g = make_guard(c)
    assert g.settle_remaining(0x680) == pytest.approx(bg.SETTLE_S)
    t0 = c.mono()
    g.check(0x680)
    assert c.mono() - t0 >= bg.SETTLE_S
    assert g.status()["settled"] == 1
    assert g.settle_remaining(0x68C) == 0, "only the first gap of the process"


def test_gap_only_for_the_same_unit():
    # discussion #393: two testers share identifiers only when they ask the same unit
    c = Clock()
    g = make_guard(c)
    c.advance(1)
    note(g, 0x68C, "1009770204011122")      # service 77 to 0x68C, all day on an internal bus
    note(g, 0x69C, "0177")
    assert g.status()["foreign"] == 2, "counted"
    assert g.settle_remaining(0x680) == 0, "but no gap for another unit"
    t0 = c.mono()
    g.check(0x680)
    assert c.mono() == t0 and g.status()["settled"] == 0
    assert g.settle_remaining(0x68C) == pytest.approx(bg.SETTLE_S), "somebody else asked 0x68C"
    g.check(0x68C)
    assert c.mono() - t0 >= bg.SETTLE_S and g.status()["settled"] == 1


def test_gap_after_reply_of_the_unit_to_somebody_else():
    c = Clock()
    g = make_guard(c)
    c.advance(1)
    note(g, 0x690, "0562010C1234")          # 0x680 answered somebody else
    assert g.settle_remaining(0x680) == pytest.approx(bg.SETTLE_S)
    note(g, 0x6A5, "0562010C1234")          # a reply on a custom identifier
    assert g.settle_remaining(0x685) == 0
    assert g.settle_remaining(0x685, 0x6A5) == pytest.approx(bg.SETTLE_S)


def test_check_without_unit_only_holds():
    c = Clock()
    g = make_guard(c)
    t0 = c.mono()
    g.check()                               # no gap at start ...
    assert c.mono() == t0
    note(g, 0x68C, "021101")
    with pytest.raises(BusGuardBlocked):    # ... but the hold
        g.check()


def test_check_wait_is_bounded():
    # a controller asking all day delays open3e, but cannot silence it
    c = Clock()
    g = make_guard(c)
    orig_sleep = c.sleep

    def busy_sleep(s):
        orig_sleep(s)
        note(g, 0x68C, "0322010C")       # foreign request after every sleep
    g._sleep = busy_sleep
    t0 = c.mono()
    g.check(0x68C)
    assert c.mono() - t0 == pytest.approx(bg.SETTLE_MAX_S, abs=0.01)


def test_check_raises_while_held():
    c = Clock()
    g = make_guard(c)
    note(g, 0x69C, "037F3433")
    with pytest.raises(BusGuardBlocked) as e:
        g.check(0x680)
    assert "0x7F" in str(e.value) and "0x69C" in str(e.value)
    assert e.value.status["state"] == "hold"
    assert g.status()["refused"] == 1


def test_check_raises_if_hold_starts_during_gap():
    c = Clock()
    g = make_guard(c)
    orig_sleep = c.sleep

    def sleep_and_download(s):
        orig_sleep(s)
        note(g, 0x68C, "100B340044000100")
    g._sleep = sleep_and_download
    with pytest.raises(BusGuardBlocked):
        g.check(0x680)


def test_observe_stops_early_on_hold():
    c = Clock()
    g = make_guard(c)
    calls = []

    def progress(left):
        calls.append(left)
        if len(calls) == 5:
            note(g, 0x68C, "021002")
    st = g.observe(10, progress)
    assert st["state"] == "hold"
    assert len(calls) == 5


def test_observe_full_time():
    c = Clock()
    g = make_guard(c)
    t0 = c.mono()
    st = g.observe(2)
    assert st["state"] == "free"
    assert c.mono() - t0 == pytest.approx(2)


def test_describe():
    assert bg.describe({"state": "free"}) == "Bus guard: bus is free"
    c = Clock()
    g = make_guard(c)
    note(g, 0x68C, "1102360100112233")
    text = bg.describe(g.status())
    assert "service 0x36" in text and "0x68C" in text and "nothing is sent before" in text


# ~~~~~~ status file shared between processes ~~~~~~

def test_hold_is_shared_via_status_file(tmp_path):
    c = Clock()
    a = make_guard(c, use_state_file=True, state_dir=str(tmp_path))
    b = make_guard(c, use_state_file=True, state_dir=str(tmp_path))
    assert not b.blocked()
    note(a, 0x68C, "021101")
    b._file_read_at = None          # skip read cache
    assert b.blocked(), "another process learns about the hold"
    st = b.status()
    assert st["id"] == "0x68C" and st["sid"] == "0x11"


def test_release_is_shared_via_status_file(tmp_path):
    c = Clock()
    a = make_guard(c, use_state_file=True, state_dir=str(tmp_path))
    b = make_guard(c, use_state_file=True, state_dir=str(tmp_path))
    note(a, 0x68C, "021101")
    c.advance(1)
    b.release()                     # e.g. open3e --guard-release
    a._file_read_at = None
    assert not a.blocked(), "the release reaches the process holding"
    c.advance(1)
    note(a, 0x68C, "021101")
    b._file_read_at = None
    assert b.blocked(), "a new critical frame holds again everywhere"


def test_new_process_sees_running_hold(tmp_path):
    c = Clock()
    a = make_guard(c, use_state_file=True, state_dir=str(tmp_path))
    note(a, 0x68C, "021002")
    c.advance(300)
    late = make_guard(c, use_state_file=True, state_dir=str(tmp_path))
    assert late.blocked()
    assert late.status()["remaining"] == bg.HOLD_S - 300


def test_status_file_name_and_mode(tmp_path):
    c = Clock()
    a = BusGuard("can0", state_dir=str(tmp_path), clock=c.time, monotonic=c.mono, sleep=c.sleep)
    note(a, 0x68C, "021101")
    path = tmp_path / "open3e-busguard-can0.json"
    assert path.exists()
    assert (os.stat(path).st_mode & 0o777) == 0o666
    rec = json.loads(path.read_text())
    assert rec["id"] == 0x68C and rec["sid"] == 0x11


def test_status_file_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(bg.ENV_DIR, str(tmp_path))
    g = BusGuard("can1")
    assert g.state_file == str(tmp_path / "open3e-busguard-can1.json")


def test_broken_status_file_is_ignored(tmp_path, caplog):
    (tmp_path / "open3e-busguard-can0.json").write_text("{not json")
    c = Clock()
    g = make_guard(c, use_state_file=True, state_dir=str(tmp_path))
    assert not g.blocked()
    note(g, 0x68C, "021101")       # overwrites the broken file
    assert g.blocked()
    rec = json.loads((tmp_path / "open3e-busguard-can0.json").read_text())
    assert rec["sid"] == 0x11


def test_missing_directory_only_warns(tmp_path, caplog):
    c = Clock()
    g = make_guard(c, use_state_file=True, state_dir=str(tmp_path / "missing"))
    note(g, 0x68C, "021101")
    assert g.blocked(), "the local hold works without the file"
    assert "not usable" in caplog.text


# ~~~~~~ monitor thread ~~~~~~

class FakeBus:
    def __init__(self):
        self.q = queue.Queue()
        self.shut = False

    def recv(self, timeout):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def shutdown(self):
        self.shut = True


def test_monitor_thread_feeds_guard():
    g = BusGuard("can0", use_state_file=False, include_local=False)
    bus = FakeBus()
    g.start(bus)
    try:
        bus.q.put(can.Message(arbitration_id=0x680, data=bytes.fromhex("0322010C"), is_extended_id=False, is_rx=False))
        bus.q.put(can.Message(arbitration_id=0x693, data=bytes.fromhex("21010C0512340000"), is_extended_id=False))
        bus.q.put(can.Message(arbitration_id=0x68C, data=bytes.fromhex("021101"), is_extended_id=False))
        deadline = time.monotonic() + 2
        while not g.blocked() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert g.blocked()
        st = g.status()
        assert st["foreign"] == 1, "own frame and collect frame not counted"
    finally:
        g.stop()
    assert bus.shut


def test_get_guard_one_per_channel(monkeypatch):
    monkeypatch.setattr(bg, "_guards", {})
    bg.configure(enabled=True, hold=120, state_dir="/nonexistent-open3e")
    try:
        a = bg.get_guard("vcanX", start=False)
        assert bg.get_guard("vcanX", start=False) is a
        assert bg.get_guard("vcanY", start=False) is not a
        assert a.hold == 120
    finally:
        bg.configure(enabled=True, hold=bg.HOLD_S)
        bg._config["state_dir"] = None


# ~~~~~~ guarded connection ~~~~~~

def guarded_connection(guard):
    conn = bg.GuardedIsoTpConnection.__new__(bg.GuardedIsoTpConnection)
    conn.subconn = MagicMock()
    conn.guard = guard
    conn.rxid = conn.txid = None
    conn._ids = (None, None)
    return conn


def test_connection_sends_when_free():
    c = Clock()
    g = make_guard(c)
    conn = guarded_connection(g)
    conn.specific_send(b"\x22\x01\x00")
    conn.subconn.specific_send.assert_called_once_with(b"\x22\x01\x00", None)


def test_connection_sends_nothing_while_held():
    c = Clock()
    g = make_guard(c)
    note(g, 0x68C, "021101")
    conn = guarded_connection(g)
    with pytest.raises(BusGuardBlocked):
        conn.specific_send(b"\x22\x01\x00")
    conn.subconn.specific_send.assert_not_called()


def test_connection_waits_for_its_own_unit_only():
    c = Clock()
    g = make_guard(c)
    c.advance(1)
    conn = bg.GuardedIsoTpConnection(MagicMock(spec=isotp.TransportLayer), g, 0x690)
    conn.subconn = MagicMock()
    assert conn.txid == 0x680, "request identifier derived from the reply identifier"
    custom = bg.GuardedIsoTpConnection(MagicMock(spec=isotp.TransportLayer), g, 0x6A5, txid=0x685)
    custom.subconn = MagicMock()
    assert custom.txid == 0x685

    note(g, 0x68C, "0322010C")          # another unit
    t0 = c.mono()
    conn.specific_send(b"\x22\x01\x00")
    assert c.mono() == t0
    note(g, 0x680, "0322010C")          # the same unit
    conn.specific_send(b"\x22\x01\x00")
    assert c.mono() - t0 >= bg.SETTLE_S
    note(g, 0x6A5, "0562010C1234")      # on its own reply identifier: most likely our reply
    t0 = c.mono()
    custom.specific_send(b"\x22\x01\x00")
    assert c.mono() == t0
    note(g, 0x685, "0322010C")          # somebody else asking the unit with the custom identifiers
    t0 = c.mono()
    custom.specific_send(b"\x22\x01\x00")
    assert c.mono() - t0 >= bg.SETTLE_S
    conn.close()
    custom.close()


def test_connection_without_guard():
    conn = guarded_connection(None)
    conn.specific_send(b"\x22\x01\x00")
    conn.subconn.specific_send.assert_called_once()


# ~~~~~~ timeline of discussion #413 ~~~~~~

def test_timeline_of_discussion_413():
    """Reconstructed from the open3e log in discussion #413: the controller of a
    Vitocal 200-A ie updated its outdoor unit 0x68C during commissioning, while a
    Home Assistant automation read 0x680 at :00 and 0x68C at :10 of every minute.
    With the guard, no request after the first foreign critical reply goes out
    until ten minutes after the last one."""
    def at(hms):
        h, m, s = (int(x) for x in hms.split(":"))
        return 1_800_000_000.0 + h * 3600 + m * 60 + s

    foreign = [                                     # replies of the outdoor unit, seen on 0x69C
        ("07:48:13", "0471010203"), ("07:48:13", "025101"),
        ("07:50:10", "027601"), ("07:50:11", "0471010203"),
        ("07:51:13", "0177"),                       # RequestTransferExit reply: 0x77 alone does not hold
        ("07:54:13", "0474200FFA"), ("07:54:14", "0471010203"),
        ("07:56:13", "0471010203"), ("07:58:13", "0471010203"),
        ("07:59:13", "025101"),
    ]
    requests = []                                   # open3e: 0x680 at :00, 0x68C at :10
    for minute in range(45, 60 + 15):
        h, m = 7 + minute // 60, minute % 60
        requests.append((f"{h:02d}:{m:02d}:00", 0x680))
        requests.append((f"{h:02d}:{m:02d}:10", 0x68C))

    events = sorted([(at(t), "foreign", f) for t, f in foreign] + [(at(t), "request", a) for t, a in requests],
                    key=lambda e: e[0])
    c = Clock(events[0][0] - 1)
    g = make_guard(c)
    sent, refused = [], []
    for t, kind, what in events:
        c.advance(t - c.time())
        if kind == "foreign":
            note(g, 0x69C, what)
        else:
            try:
                g.check(what)
                sent.append((t, what))
            except BusGuardBlocked:
                refused.append((t, what))

    first_critical, last_critical = at("07:48:13"), at("07:59:13")
    assert all(t < first_critical or t >= last_critical + bg.HOLD_S for t, _ in sent)
    assert [t for t, _ in refused][0] == at("07:49:00")
    assert [t for t, _ in refused][-1] == at("08:09:10")
    assert (at("08:10:00"), 0x680) in sent, "polling resumes ten minutes after the last critical frame"
    assert g.status()["holds"] == 1


# ~~~~~~ replies to open3e's own requests ~~~~~~

def test_own_replies_cause_no_gap():
    # on a real bus the reply to our own request is received like any foreign frame
    c = Clock()
    g = make_guard(c)
    c.advance(1)
    g.register_own(0x690)
    note(g, 0x690, "1027620100AABBCC")
    assert g.settle_remaining(0x680) == 0 and g.status()["foreign"] == 0
    note(g, 0x680, "0322010C")          # but somebody else asking 0x680 does
    assert g.settle_remaining(0x680) > 0


def test_critical_frame_on_own_reply_id_still_holds():
    # discussion #413: open3e read 0x68C while the controller updated it, replies on 0x69C
    c = Clock()
    g = make_guard(c)
    g.register_own(0x69C)
    note(g, 0x69C, "027601")
    assert g.blocked()


def test_register_own_is_counted():
    c = Clock()
    g = make_guard(c)
    c.advance(1)
    g.register_own(0x690)
    g.register_own(0x690)
    g.unregister_own(0x690)
    note(g, 0x690, "0562010C1234")
    assert g.settle_remaining(0x680) == 0, "still one connection on 0x690"
    g.unregister_own(0x690)
    note(g, 0x690, "0562010C1234")
    assert g.settle_remaining(0x680) > 0


def test_connection_registers_and_unregisters_reply_id():
    c = Clock()
    g = make_guard(c)
    conn = bg.GuardedIsoTpConnection.__new__(bg.GuardedIsoTpConnection)
    conn.subconn = MagicMock()
    conn.guard, conn.rxid = g, 0x690
    g.register_own(0x690)
    conn.close()
    conn.subconn.close.assert_called_once()
    assert 0x690 not in g._own_rx
    conn.close()                        # twice does no harm
    assert 0x690 not in g._own_rx
