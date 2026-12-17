"""
Option -dev and the device lists Open3EdatapointsVcal.py etc. were removed in 0.10.0, refer to issue #433.
No CAN or DoIP connection needed: both checks fail before a connection is opened.
"""
import subprocess
import sys

import pytest

import open3e.Open3EdatapointsVariants
from open3e.Open3Eclass import O3Eclass


def test_option_dev_stops_with_hint():
    result = subprocess.run([sys.executable, "-m", "open3e.Open3Eclient", "-dev", "vcal", "-r", "268"],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 2
    assert "option -dev was removed" in result.stderr
    assert "open3e_depictSystem" in result.stderr


def test_class_refuses_device_name():
    with pytest.raises(ValueError, match="expected a data point file"):
        O3Eclass(ecutx=0x680, can="vcan_not_used", dev="vcal")


@pytest.mark.parametrize("name", ["Vcal", "Vdens", "Vair", "Vx3"])
def test_device_lists_removed(name):
    with pytest.raises(ModuleNotFoundError):
        __import__(f"open3e.Open3Edatapoints{name}")


def test_variant_961_length_1():
    codec = open3e.Open3EdatapointsVariants.dataIdentifiers["dids"][961][1]
    assert codec.string_len == 1
    assert codec.decode(bytes([5])) == 5
