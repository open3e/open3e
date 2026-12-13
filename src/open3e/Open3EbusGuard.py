"""
Bus guard: keep quiet while somebody else is programming a control unit.

The request identifier of an E3 control unit says who is addressed, not who is
asking. On the internal CAN bus of some devices (e.g. Vitocal 200-A ie), the
device's own controller uses UDS as well: during commissioning and software
updates it opens sessions, starts routines, resets units and downloads data to
them. A request of open3e in the middle of such a segmented transfer lands in
the same ISO-TP receiver and may disturb it (refer to discussion #413).

The guard watches all frames in the diagnostic range 0x680..0x6FF that were not
sent by this host and answers two questions before open3e sends a request:

* Is a programming-type exchange going on? Then nothing is sent until the bus
  has been free of such frames for the hold time (default 10 minutes).
* Did somebody else just ask the same unit something ordinary, or did it just
  answer somebody else? Then wait for a short gap first (150 ms), bounded
  (1.5 s), so a controller polling all day cannot silence open3e. Only the
  same unit counts: two testers share identifiers only there, as the unit
  replies to every tester on the same identifier. Traffic to other units, such
  as Viessmann's own service 0x77 running all day on an internal bus, does not
  delay open3e (refer to discussion #393).

The guard cannot see the first foreign frame coming, so one request of open3e
may still coincide with it.

A hold is shared between open3e processes on the same host via a small status
file (default directory /tmp, refer to OPEN3E_BUSGUARD_DIR).

The classification follows bus_guard.c of open3e-esp32 (boonkerz), so both
projects behave the same.
"""

import json
import logging
import os
import threading
import time
from typing import Callable, Dict, Optional, Tuple

try:
    import fcntl
except ImportError:     # not available on Windows, the status file is skipped there
    fcntl = None

from udsoncan.connections import PythonIsoTpConnection


logger = logging.getLogger(__name__)


class _HideRefusals(logging.Filter):
    # udsoncan logs every exception of a request as an error. A refusal of the guard
    # is reported by open3e itself, once and in plain words.
    def filter(self, record):
        return "BusGuardBlocked" not in record.getMessage()


logging.getLogger("UdsClient").addFilter(_HideRefusals())

# ~~~~~~ classification ~~~~~~

NONE = 0        # not the start of a diagnostic message
UDS = 1         # somebody else's ordinary request or reply
CRITICAL = 2    # session change, reset, routine, download

ID_FIRST = 0x680
ID_LAST = 0x6FF
CAN_FILTER = {"can_id": 0x680, "can_mask": 0x780, "extended": False}   # 0x680..0x6FF

HOLD_S = 10 * 60        # silence after the last programming-type frame
SETTLE_S = 0.15         # gap to leave after an ordinary foreign message on the same unit ...
SETTLE_MAX_S = 1.5      # ... and the longest a request of ours is delayed for it

ENV_DIR = "OPEN3E_BUSGUARD_DIR"
ENV_LOCAL = "OPEN3E_BUSGUARD_LOCAL"     # test mode: frames sent on this host count as foreign


def _critical_request(sid: int) -> bool:
    # ECUReset, RoutineControl, RequestDownload, RequestUpload, TransferData, RequestTransferExit.
    # 0x77 is the positive reply to RequestTransferExit, but also Viessmann's own write
    # service (service 77), which devices use among themselves in normal operation. So
    # its reply is not counted; a download is caught by everything around it.
    return sid in (0x11, 0x31) or 0x34 <= sid <= 0x37


def classify(can_id: int, data) -> Tuple[int, Optional[int]]:
    """Return (class, service byte) of a received CAN frame. Pure."""
    data = bytes(data)
    if can_id < ID_FIRST or can_id > ID_LAST or len(data) < 2:
        return NONE, None
    # Only the frame starting a message carries the service byte. Consecutive and
    # flow control frames belong to a message already seen, and the collect stream
    # in the same identifier range consists of frames starting with 0x21 and up.
    pci = data[0] >> 4
    sub = None
    if pci == 0:                                    # single frame
        n = data[0] & 0x0F
        if n < 1 or n > 7 or n > len(data) - 1:
            return NONE, None
        sid = data[1]
        if n >= 2:
            sub = data[2]
    elif pci == 1:                                  # first frame
        total = ((data[0] & 0x0F) << 8) | data[1]
        if total < 8 or len(data) < 8:
            return NONE, None
        sid = data[2]
        sub = data[3]
    else:
        return NONE, None

    # The same identifier may be one unit's reply and another unit's request,
    # so the service byte decides, in both directions.
    if _critical_request(sid):
        return CRITICAL, sid
    if sid >= 0x40 and sid not in (0x77, 0x7F) and _critical_request(sid - 0x40):
        return CRITICAL, sid
    # Session control: 0x01 is the default session. Anything else is somebody
    # settling in for more. Bit 7 suppresses the positive reply.
    if sid in (0x10, 0x50) and sub is not None and (sub & 0x7F) != 0x01:
        return CRITICAL, sid
    # A refusal of a critical service still means somebody tried.
    if sid == 0x7F and sub is not None and _critical_request(sub):
        return CRITICAL, sid
    return UDS, sid


# ~~~~~~ guard ~~~~~~

class BusGuardBlocked(Exception):
    """Raised instead of sending a request while the bus is held."""
    def __init__(self, status: dict):
        self.status = status
        super().__init__(describe(status))


def _hms(epoch) -> str:
    return time.strftime("%H:%M:%S", time.localtime(epoch)) if epoch else "?"


def describe(status: dict) -> str:
    """Human readable text of a hold, e.g. for error messages and logs."""
    if status.get("state") != "hold":
        return "Bus guard: bus is free"
    return (f"Bus guard: service {status.get('sid') or '?'} seen on {status.get('id') or '?'} "
            f"at {_hms(status.get('last'))}, nothing is sent before {_hms(status.get('until'))}")


class BusGuard:
    """State of one CAN interface. Thread safe.

    Times of critical frames and releases are wall clock (epoch) values, as they
    are shared with other processes via the status file. The gap after ordinary
    traffic is local and uses a monotonic clock.
    """

    def __init__(self, channel: str, enabled: bool = True, hold: float = HOLD_S,
                 state_dir: Optional[str] = None, use_state_file: bool = True,
                 include_local: Optional[bool] = None,
                 clock: Callable[[], float] = time.time,
                 monotonic: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.channel = channel
        self.enabled = enabled
        self.hold = float(hold)
        self.include_local = (os.environ.get(ENV_LOCAL, "") not in ("", "0")) if include_local is None else include_local
        self._clock = clock
        self._mono = monotonic
        self._sleep = sleep
        self._lock = threading.Lock()

        self.last_critical = 0.0    # epoch of the last critical frame, local or from the status file
        self.last_id = None
        self.last_sid = None
        self.hold_since = 0.0       # epoch of the first critical frame of the current hold
        self.released = 0.0         # epoch of the last release (by hand or by switching on)
        # When somebody else last used each identifier (monotonic). A new process knows
        # nothing about the bus yet: requests within its first gap wait for its end.
        self._started = self._mono()
        self._last_seen: Dict[int, float] = {}
        self.counters = {"critical": 0, "foreign": 0, "holds": 0, "refused": 0, "settled": 0}
        # Reply identifiers of open3e's own connections: replies to our own requests are
        # not somebody else's traffic and must not cause a gap before the next request.
        self._own_rx: Dict[int, int] = {}

        self.state_file = None
        if use_state_file and fcntl is not None:
            folder = state_dir or os.environ.get(ENV_DIR) or "/tmp"
            name = "".join(c if c.isalnum() or c in "-_." else "_" for c in channel)
            self.state_file = os.path.join(folder, f"open3e-busguard-{name}.json")
        self._file_read_at = None
        self._file_written_at = None
        self._file_warned = False

        self._thread = None
        self._stop = threading.Event()
        self._bus = None

    # ~~~~~~ observation ~~~~~~

    def note(self, can_id: int, data, is_rx: bool = True):
        """Feed a received frame."""
        if not (is_rx or self.include_local):
            return      # sent on this host: open3e itself or another local client
        cls, sid = classify(can_id, data)
        if cls == NONE:
            return
        write_file = False
        with self._lock:
            if cls == UDS and can_id in self._own_rx:
                return      # most likely the reply to our own request. Critical frames always count.
            self.counters["foreign"] += 1
            self._last_seen[can_id] = self._mono()
            if cls == CRITICAL:
                now = self._clock()
                self.counters["critical"] += 1
                if self.enabled and not self._held(now):
                    self.counters["holds"] += 1
                    self.hold_since = now
                self.last_critical = now
                self.last_id = can_id
                self.last_sid = sid
                if self._file_written_at is None or now - self._file_written_at >= 1.0:
                    self._file_written_at = now
                    write_file = True
        if cls == CRITICAL:
            if write_file:
                self._write_file()
            logger.debug("bus guard: critical service 0x%02X on 0x%03X", sid, can_id)

    def register_own(self, rxid: int):
        """A connection of open3e receives its replies on rxid."""
        with self._lock:
            self._own_rx[rxid] = self._own_rx.get(rxid, 0) + 1

    def unregister_own(self, rxid: int):
        with self._lock:
            n = self._own_rx.get(rxid, 0) - 1
            if n > 0:
                self._own_rx[rxid] = n
            else:
                self._own_rx.pop(rxid, None)

    def _held(self, now: float) -> bool:
        # caller holds the lock
        return (self.enabled and self.last_critical > self.released
                and now - self.last_critical < self.hold)

    def blocked(self) -> bool:
        """True while nothing may be sent."""
        self._read_file()
        with self._lock:
            return self._held(self._clock())

    def settle_remaining(self, txid: int, rxid: Optional[int] = None) -> float:
        """Seconds still to wait before asking the unit with request identifier txid,
        because somebody else just asked it (txid) or it just answered somebody else
        (rxid, default txid + 0x10); 0 means go."""
        if not self.enabled:
            return 0.0
        if rxid is None:
            rxid = txid + 0x10
        with self._lock:
            last = max(self._started, self._last_seen.get(txid, 0.0), self._last_seen.get(rxid, 0.0))
            return max(0.0, SETTLE_S - (self._mono() - last))

    def check(self, txid: Optional[int] = None, rxid: Optional[int] = None):
        """Call right before sending a request to the unit with request identifier txid:
        waits for a gap on its identifiers, raises BusGuardBlocked while held. Without
        txid only the hold is checked."""
        if not self.enabled:
            return
        if self.blocked():
            self._refuse()
        start = self._mono()
        settled = False
        while txid is not None:
            gap = self.settle_remaining(txid, rxid)
            if gap <= 0 or self._mono() - start >= SETTLE_MAX_S:
                break
            if not settled:
                settled = True
                with self._lock:
                    self.counters["settled"] += 1
            self._sleep(min(gap, SETTLE_MAX_S - (self._mono() - start)) + 0.001)
        if self.blocked():
            self._refuse()

    def _refuse(self):
        with self._lock:
            self.counters["refused"] += 1
        raise BusGuardBlocked(self.status())

    def observe(self, seconds: float, progress: Optional[Callable[[float], None]] = None) -> dict:
        """Watch the bus for some seconds before sending anything. Returns the status;
        stops early if a hold starts. Needs a running monitor."""
        end = self._mono() + seconds
        while True:
            left = end - self._mono()
            if left <= 0 or self.blocked():
                break
            if progress is not None:
                progress(left)
            self._sleep(min(0.1, left))
        return self.status()

    def release(self):
        """End a hold early: the person at the device knows the commissioning run is
        over. The next critical frame starts a new hold."""
        with self._lock:
            self.released = self._clock()
        self._write_file()

    def set_enabled(self, on: bool):
        with self._lock:
            if on and not self.enabled:
                self.released = self._clock()   # frames seen while switched off do not hold
            self.enabled = on

    def status(self) -> dict:
        self._read_file()
        with self._lock:
            now = self._clock()
            held = self._held(now)
            st = {
                "state": "hold" if held else "free",
                "enabled": self.enabled,
                "id": f"0x{self.last_id:03X}" if self.last_id is not None else None,
                "sid": f"0x{self.last_sid:02X}" if self.last_sid is not None else None,
                "since": self.hold_since if held else None,
                "last": self.last_critical or None,
                "until": self.last_critical + self.hold if held else None,
                "remaining": round(self.last_critical + self.hold - now) if held else 0,
            }
            st.update(self.counters)
            return st

    # ~~~~~~ status file shared between processes ~~~~~~

    def _merge(self, rec: dict):
        # caller holds the lock
        last = float(rec.get("last_critical") or 0)
        if last > self.last_critical:
            if not self._held(self._clock()):
                self.hold_since = float(rec.get("since") or last)
            self.last_critical = last
            self.last_id = rec.get("id", self.last_id)
            self.last_sid = rec.get("sid", self.last_sid)
        self.released = max(self.released, float(rec.get("released") or 0))

    def _record(self) -> dict:
        # caller holds the lock
        return {"last_critical": self.last_critical, "since": self.hold_since,
                "id": self.last_id, "sid": self.last_sid,
                "released": self.released, "pid": os.getpid()}

    def _file_problem(self, e: Exception):
        if not self._file_warned:
            self._file_warned = True
            logger.warning("bus guard: status file %s not usable (%s), hold is not shared with other processes",
                           self.state_file, e)

    def _read_file(self, force: bool = False):
        if self.state_file is None:
            return
        now = self._mono()
        if not force and self._file_read_at is not None and now - self._file_read_at < 1.0:
            return
        self._file_read_at = now
        try:
            with open(self.state_file, "r") as f:
                fcntl.flock(f, fcntl.LOCK_SH)
                rec = json.loads(f.read() or "{}")
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            self._file_problem(e)
            return
        if isinstance(rec, dict):
            try:
                with self._lock:
                    self._merge(rec)
            except (TypeError, ValueError) as e:
                self._file_problem(e)

    def _write_file(self):
        if self.state_file is None:
            return
        try:
            # Written in place: renaming is refused in /tmp (sticky bit) as soon as a
            # service running as root and a command line call as user share the file.
            fd = os.open(self.state_file, os.O_RDWR | os.O_CREAT, 0o666)
            try:
                try:
                    os.fchmod(fd, 0o666)    # despite the umask; only the owner may do so
                except OSError:
                    pass
                fcntl.flock(fd, fcntl.LOCK_EX)
                raw = b""
                while True:
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        break
                    raw += chunk
                try:
                    rec = json.loads(raw.decode() or "{}")
                except ValueError:
                    rec = {}
                with self._lock:
                    if isinstance(rec, dict):
                        self._merge(rec)
                    data = json.dumps(self._record()).encode()
                os.lseek(fd, 0, os.SEEK_SET)
                os.ftruncate(fd, 0)
                os.write(fd, data)
            finally:
                os.close(fd)
        except (OSError, TypeError, ValueError) as e:
            self._file_problem(e)

    # ~~~~~~ monitor thread ~~~~~~

    def start(self, bus=None):
        """Start watching the bus. `bus` is any python-can bus; default is the channel
        opened by Open3Ecan (SocketCAN or e.g. slcan), filtered to the diagnostic range."""
        if self._thread is not None:
            return
        if bus is None:
            from open3e.Open3Ecan import open_bus
            bus = open_bus(self.channel, can_filters=[CAN_FILTER], bitrate=None)
        self._bus = bus
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"busguard-{self.channel}", daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            try:
                msg = self._bus.recv(0.5)
            except Exception as e:     # interface gone: keep trying, the clients will report it
                if self._stop.is_set():
                    break
                logger.warning("bus guard: receiving on %s failed: %s", self.channel, e)
                self._stop.wait(1.0)
                continue
            if msg is None or msg.is_error_frame or msg.is_remote_frame or msg.is_extended_id:
                continue
            self.note(msg.arbitration_id, msg.data, msg.is_rx)

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        if self._bus is not None:
            try:
                self._bus.shutdown()
            except Exception:
                pass
            self._bus = None


# ~~~~~~ one guard per CAN interface and process ~~~~~~

_config = {"enabled": True, "hold": HOLD_S, "state_dir": None}
_guards: Dict[str, BusGuard] = {}
_guards_lock = threading.Lock()


def configure(enabled: Optional[bool] = None, hold: Optional[float] = None, state_dir: Optional[str] = None):
    """Set options for guards created afterwards, e.g. from command line arguments."""
    if enabled is not None:
        _config["enabled"] = enabled
    if hold is not None:
        _config["hold"] = float(hold)
    if state_dir is not None:
        _config["state_dir"] = state_dir


def get_guard(channel: str, start: bool = True) -> BusGuard:
    """The guard of a CAN interface, created and started on first use."""
    with _guards_lock:
        guard = _guards.get(channel)
        if guard is None:
            guard = BusGuard(channel, enabled=_config["enabled"], hold=_config["hold"],
                             state_dir=_config["state_dir"])
            _guards[channel] = guard
            if start and guard.enabled:
                guard.start()
        return guard


class GuardedIsoTpConnection(PythonIsoTpConnection):
    """PythonIsoTpConnection asking the bus guard before each request.

    specific_send() runs once per UDS request in the caller's thread, so the guard
    stops whole requests only and never cuts a transfer already running.
    """

    def __init__(self, isotp_layer, guard: Optional[BusGuard], rxid: Optional[int] = None,
                 name: Optional[str] = None, txid: Optional[int] = None):
        super().__init__(isotp_layer, name)
        self.guard = guard
        self.rxid = rxid
        self.txid = txid if txid is not None else (rxid - 0x10 if rxid is not None else None)
        self._ids = (self.txid, rxid)   # kept after close(), which clears rxid
        if guard is not None and rxid is not None:
            guard.register_own(rxid)

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self.guard is not None and self.rxid is not None:
                self.guard.unregister_own(self.rxid)
                self.rxid = None

    def specific_send(self, payload: bytes, timeout: Optional[float] = None) -> None:
        if self.guard is not None:
            self.guard.check(*self._ids)
        super().specific_send(payload, timeout)
