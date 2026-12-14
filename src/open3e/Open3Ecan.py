"""
   Copyright 2026 open3e contributors

   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.

CAN bus access for open3e.

The CAN channel (`-c`) is given as `[interface:]channel`:

    can0                    SocketCAN on Linux (default, as before)
    /dev/ttyACM0            USB-CAN adapter with slcan firmware on a serial port,
    /dev/cuaU1, COM3        e.g. CANable / CANable 2.0 (Linux, BSD, macOS, Windows)
    slcan:/dev/ttyACM0      any python-can interface, given explicitly
    gs_usb:0                e.g. a candleLight adapter via libusb

SocketCAN may be opened any number of times, so open3e opens one socket per ECU
connection and one for the bus guard, as before. Other interfaces, a serial port
in particular, should be opened only once. For those, every user in the process
gets a client of one shared bus: a reader thread passes each received frame to all
clients, and a frame sent by one client is passed to the others marked as sent on
this host (is_rx False), just like the SocketCAN loopback, so the bus guard tells
open3e's own requests from foreign ones the same way on every interface.

A port given as a path (e.g. /dev/ttyACM0) is locked before the adapter is
opened, so a second open3e process on the same port stops with an error instead
of reconfiguring the adapter under the first one. Serial ports are not opened
exclusively on Linux, so without the lock both would run and disturb each other.
The lock is taken with flock() on a lock file (default directory /tmp, refer to
OPEN3E_BUSGUARD_DIR), not on the port itself: some systems, e.g. OpenBSD, let a
serial port be opened only once, so the port is opened only by the interface.
"""

import atexit
import copy
import errno
import logging
import os
import queue
import re
import threading
from typing import Dict, Optional, Sequence, Tuple

import can

BITRATE = 250000            # E3 CAN bus
QUEUE_MAX = 10000           # frames buffered per client before the oldest are dropped

logger = logging.getLogger(__name__)


def parse_channel(spec: str) -> Tuple[str, str]:
    """Split a channel given on the command line into (python-can interface, channel)."""
    iface, sep, channel = spec.partition(":")
    if sep and iface in can.interfaces.VALID_INTERFACES:
        return iface, channel
    if spec.startswith("/dev/") or re.fullmatch(r"COM\d+", spec, re.IGNORECASE):
        return "slcan", spec
    return "socketcan", spec


def open_bus(spec: str, can_filters: Optional[Sequence[dict]] = None,
             bitrate: Optional[int] = BITRATE) -> can.BusABC:
    """Open the CAN bus given by `spec` (refer to parse_channel). Close it with shutdown()."""
    iface, channel = parse_channel(spec)
    if iface == "socketcan":
        from can.interfaces.socketcan import SocketcanBus
        kwargs = {} if bitrate is None else {"bitrate": bitrate}
        return SocketcanBus(channel=channel, can_filters=can_filters, **kwargs)
    with _shared_lock:
        shared = _shared.get((iface, channel))
        if shared is None:
            shared = _SharedBus(iface, channel, BITRATE if bitrate is None else bitrate)
            _shared[(iface, channel)] = shared
        return shared.client(can_filters)


def lock_file_path(channel: str) -> str:
    """The lock file of a port given as a path; symlinks (e.g. /dev/serial/by-id/...) share it."""
    folder = os.environ.get("OPEN3E_BUSGUARD_DIR") or "/tmp"
    name = "".join(c if c.isalnum() or c in "-_." else "_" for c in os.path.realpath(channel))
    return os.path.join(folder, f"open3e-port{name}.lock")


def _lock_port(channel: str) -> Optional[int]:
    """Lock a port given as a path against other processes; returns the lock's fd or None.

    Raises can.CanInitializationError if another process holds the lock.
    """
    if os.name != "posix" or not channel.startswith("/") or not os.path.exists(channel):
        return None             # COM ports are exclusive anyway, URLs and missing paths: no lock
    import fcntl
    path = lock_file_path(channel)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        try:
            # Without O_CREAT first: Linux refuses it in /tmp for an existing file of another
            # user (fs.protected_regular), even for root.
            fd = os.open(path, flags)
        except FileNotFoundError:
            fd = os.open(path, flags | os.O_CREAT, 0o644)
    except OSError as e:
        logger.warning("CAN %s: cannot create lock file %s, continuing without lock: %s", channel, path, e)
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        os.close(fd)
        if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
            raise can.CanInitializationError(
                f"{channel} is in use by another process (e.g. another open3e); "
                "run only one open3e process per adapter") from e
        logger.warning("CAN %s: cannot lock the port, continuing without lock: %s", channel, e)
        return None
    return fd


class _SharedBus:
    """One opened bus, shared by all clients in this process."""

    def __init__(self, interface: str, channel: str, bitrate: int):
        self.interface = interface
        self.channel = channel
        self._lock_fd = _lock_port(channel)        # before can.Bus(), which configures the adapter
        try:
            self.bus = can.Bus(interface=interface, channel=channel, bitrate=bitrate)
        except BaseException:
            self._unlock()
            raise
        self._clients = []
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"can-{interface}-{channel}", daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            try:
                msg = self.bus.recv(0.1)
            except Exception as e:      # adapter gone: keep trying, the clients will time out
                if self._stop.is_set():
                    break
                logger.warning("CAN %s:%s: receiving failed: %s", self.interface, self.channel, e)
                self._stop.wait(1.0)
                continue
            if msg is None:
                continue
            if not msg.is_rx:   # own frame reported back by the interface (e.g. gs_usb):
                continue        # send() already passed it to the other clients
            with self._lock:
                clients = list(self._clients)
            for c in clients:
                c._put(msg)

    def send(self, sender, msg: can.Message, timeout: Optional[float]):
        with self._send_lock:
            self.bus.send(msg, timeout)
        echo = copy.copy(msg)
        echo.is_rx = False          # like the SocketCAN loopback: sent on this host
        with self._lock:
            clients = [c for c in self._clients if c is not sender]
        for c in clients:
            c._put(echo)

    def client(self, can_filters) -> "SharedBusClient":
        c = SharedBusClient(self, can_filters)
        with self._lock:
            self._clients.append(c)
        return c

    def remove(self, client):
        with self._lock:
            if client in self._clients:
                self._clients.remove(client)
            last = not self._clients
        if last:
            with _shared_lock:
                if _shared.get((self.interface, self.channel)) is self:
                    del _shared[(self.interface, self.channel)]
            self.close()

    def close(self):
        if self._stop.is_set():
            return
        self._stop.set()
        self._thread.join(2.0)
        try:
            self.bus.shutdown()
        finally:
            self._unlock()

    def _unlock(self):
        if self._lock_fd is not None:
            os.close(self._lock_fd)     # releases the flock
            self._lock_fd = None


class SharedBusClient(can.BusABC):
    """A python-can bus on top of a shared bus, with its own receive queue and filters."""

    def __init__(self, shared: _SharedBus, can_filters=None):
        self._shared = shared
        self._queue: "queue.Queue[can.Message]" = queue.Queue(QUEUE_MAX)
        self.channel_info = f"{shared.interface}:{shared.channel} (shared)"
        super().__init__(channel=shared.channel, can_filters=can_filters)

    def _put(self, msg: can.Message):
        if not self._matches_filters(msg):
            return
        while True:
            try:
                self._queue.put_nowait(msg)
                return
            except queue.Full:      # nobody reads: drop the oldest frame
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    pass

    def _recv_internal(self, timeout: Optional[float]):
        try:
            return self._queue.get(timeout=timeout), True      # already filtered in _put()
        except queue.Empty:
            return None, True

    def send(self, msg: can.Message, timeout: Optional[float] = None) -> None:
        self._shared.send(self, msg, timeout)

    def shutdown(self) -> None:
        if not self._is_shutdown:
            self._shared.remove(self)
        super().shutdown()


_shared: Dict[Tuple[str, str], _SharedBus] = {}
_shared_lock = threading.Lock()


@atexit.register
def _close_all():
    """Close shared buses still open at exit, so a serial adapter leaves the bus cleanly."""
    with _shared_lock:
        buses = list(_shared.values())
        _shared.clear()
    for b in buses:
        try:
            b.close()
        except Exception:
            pass
