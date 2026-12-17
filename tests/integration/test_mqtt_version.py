"""
Version of open3e on <topic>/version (retained), published on connect to the broker
"""
import time
from importlib.metadata import version

import tests.util.open3e_cmd as open3e
from tests.util.wait import wait_for


def test_version_published_on_connect(open3e_mqtt_client):
    client = open3e_mqtt_client
    client.clear_retained("version")        # a retained version of an earlier run must not count
    time.sleep(0.3)
    client.subscribe_topic("version")

    with open3e.listen():
        wait_for(lambda: any(client.messages("version")))

    payload = [p for p in client.messages("version") if p][-1]
    assert payload.startswith(f"{version('open3e')} (")
    assert payload.endswith(")")
