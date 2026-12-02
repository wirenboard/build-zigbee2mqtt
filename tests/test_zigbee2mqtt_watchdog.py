"""Decisions of package/zigbee2mqtt_watchdog.py. Needs python3-serial, but no module, port or systemd.

Run: python3 tests/test_zigbee2mqtt_watchdog.py, or pytest
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "package"))

# The script is not a package, hence the path above
import zigbee2mqtt_watchdog as watchdog  # pylint: disable=wrong-import-position # isort: skip

# Lines of zigbee2mqtt 2.14.3 from the journal of a controller, shortened
NO_ANSWER = "SRSP - AF - dataRequest after 6000ms"
PING = f"\x1b[33mwarning\x1b[39m: \tz2m: Failed to ping '0x1' (attempt 1/2, ({NO_ANSWER}))\n"
REQUEST = f"error: \tz2m: Request 'zigbee2mqtt/bridge/request/permit_join' failed: '{NO_ANSWER}'\n"
REPEAT = f"info: \tz2m:mqtt: MQTT publish: topic 'x', payload '{{\"error\":\"{NO_ANSWER}\"}}'\n"
DEVICE = "info: \tz2m:mqtt: MQTT publish: topic 'zigbee2mqtt/0x1', payload '{\"linkquality\":255}'\n"
OFFLINE = "info: \tz2m:mqtt: MQTT publish: topic 'zigbee2mqtt/0x1/availability', payload 'offline'\n"


def test_module_slot():
    assert watchdog.module_slot("serial:\n  port: /dev/ttyMOD3\n  adapter: zstack\n") == 3
    assert watchdog.module_slot("serial:\r\n  adapter: 'zstack'\r\n  port: \"/dev/ttyMOD1\"\r\n") == 1
    assert watchdog.module_slot("serial:\n  port: /dev/ttyMOD2\n  adapter: ember\n") is None
    assert watchdog.module_slot("serial:\n  port: /dev/ttyUSB0\n  adapter: zstack\n") is None
    assert watchdog.module_slot("serial:\n  adapter: zstack\nfrontend:\n  port: /dev/ttyMOD1\n") is None
    assert watchdog.module_slot("") is None


def test_unanswered_in_a_row():
    assert watchdog.unanswered_in_a_row(REQUEST + REPEAT + PING + OFFLINE + PING) == 3
    assert watchdog.unanswered_in_a_row(PING + PING + DEVICE + PING) == 1
    assert watchdog.unanswered_in_a_row(DEVICE + DEVICE) == 0
    # What the journal read before has given goes on, until a device is heard
    assert watchdog.unanswered_in_a_row(PING, 2) == 3
    assert watchdog.unanswered_in_a_row(DEVICE, 2) == 0
    assert watchdog.unanswered_in_a_row("", 2) == 2


if __name__ == "__main__":
    test_module_slot()
    test_unanswered_in_a_row()
