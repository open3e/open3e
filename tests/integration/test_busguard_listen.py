"""
Bus guard in listener mode: status on <topic>/busguard, cyclic reads skipped
during a hold, commands refused on <topic>/ERR, release by command, end of a
hold by expiry.

On vcan every frame is sent on this host, so the guard ignores them unless
OPEN3E_BUSGUARD_LOCAL=1. Each test uses its own status file directory, so a
hold never leaks into other tests.
"""
import json
import time

import can
import pytest

import tests.util.open3e_cmd as open3e
from tests.util.wait import wait_for

ECU = "0x680"
DID = 256
CRITICAL_FRAME = (0x69C, bytes.fromhex("027601"))     # TransferData reply of the outdoor unit
GUARD_ENV = {"OPEN3E_BUSGUARD_LOCAL": "1"}


def send_critical_frame():
    with can.Bus(interface="socketcan", channel=open3e.OPEN3E_DEFAULT_ARGUMENTS[1]) as bus:
        can_id, data = CRITICAL_FRAME
        bus.send(can.Message(arbitration_id=can_id, data=data.ljust(8, b"\x00"), is_extended_id=False))


def guard_states(client):
    return [json.loads(p)["state"] for p in client.messages("busguard") if p]


def wait_for_state(client, state, after=0, timeout=10):
    """Wait for a status message with this state, received after the first `after` status messages."""
    wait_for(lambda: state in guard_states(client)[after:], timeout=timeout)


@pytest.fixture
def guard_client(open3e_mqtt_client):
    client = open3e_mqtt_client
    client.clear_retained("busguard")       # a retained status of an earlier run must not count
    time.sleep(0.3)
    client.subscribe_topic("busguard")
    client.subscribe_topic("ERR")
    client.subscribe(ECU, DID)
    return client


def listen_cyclic(tmp_path, hold_min):
    return open3e.listen([
        "-r", f"{ECU}.{DID}", "-t", "1", "-j",
        "--guard-dir", str(tmp_path),
        "--guard-hold", str(hold_min),
    ], env=GUARD_ENV)


def test_listen_busguard_hold_skips_cyclic_reads(guard_client, tmp_path):
    client = guard_client
    did_topic = client.did_topic(ECU, DID)

    with listen_cyclic(tmp_path, hold_min=1):
        wait_for(lambda: client.is_open3e_online())
        wait_for_state(client, "free")
        wait_for(lambda: len(client.messages(did_topic)) >= 2, timeout=10)

        n = len(guard_states(client))
        send_critical_frame()
        wait_for_state(client, "hold", after=n)

        status = json.loads(client.messages("busguard")[-1])
        assert status["id"] == "0x69C"
        assert status["sid"] == "0x76"
        assert status["remaining"] > 50

        time.sleep(1.5)     # a read already on its way may still come in
        reads_at_hold = len(client.messages(did_topic))
        time.sleep(4)
        assert len(client.messages(did_topic)) == reads_at_hold, "cyclic reads go on during the hold"
        assert client.messages("ERR") == [], "skipped cyclic reads are not errors"


def test_listen_busguard_refuses_command(guard_client, tmp_path):
    client = guard_client
    did_topic = client.did_topic(ECU, DID)

    with open3e.listen(["--guard-dir", str(tmp_path)], env=GUARD_ENV):
        wait_for(lambda: client.is_open3e_online())
        wait_for_state(client, "free")

        n = len(guard_states(client))
        send_critical_frame()
        wait_for_state(client, "hold", after=n)

        client.publish_cmd("read-json", ECU, [DID])
        wait_for(lambda: len(client.messages("ERR")) == 1)

        assert client.messages("ERR")[0].startswith("command not executed: Bus guard: service 0x76 seen on 0x69C")
        assert client.messages(did_topic) == []


def test_listen_busguard_release_and_expiry(guard_client, tmp_path):
    client = guard_client
    did_topic = client.did_topic(ECU, DID)

    with listen_cyclic(tmp_path, hold_min=0.1):     # 6 s
        wait_for(lambda: client.is_open3e_online())
        wait_for_state(client, "free")

        # ended by command
        n = len(guard_states(client))
        send_critical_frame()
        wait_for_state(client, "hold", after=n)
        n = len(guard_states(client))
        client.publish_raw_cmd({"mode": "busguard-release"})
        wait_for_state(client, "free", after=n, timeout=3)
        reads = len(client.messages(did_topic))
        wait_for(lambda: len(client.messages(did_topic)) > reads, timeout=5)

        # ended by expiry
        n = len(guard_states(client))
        send_critical_frame()
        wait_for_state(client, "hold", after=n)
        held_at = time.time()
        n = len(guard_states(client))
        wait_for_state(client, "free", after=n, timeout=10)
        assert time.time() - held_at > 4, "the hold ended too early"
        reads = len(client.messages(did_topic))
        wait_for(lambda: len(client.messages(did_topic)) > reads, timeout=5)

        assert client.messages("ERR") == []
