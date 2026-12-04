"""Decisions of package/zigbee2mqtt_watchdog.py. Needs Linux, but no pyserial, module, port or systemd.

Run: python3 tests/test_zigbee2mqtt_watchdog.py, or pytest
"""

import pathlib
import sys
from unittest import mock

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
ZSTACK = "serial:\n  port: /dev/ttyMOD3\n  adapter: zstack\n"


def test_module_slot() -> None:
    assert watchdog.module_slot(ZSTACK) == 3
    assert watchdog.module_slot("serial:\r\n  adapter: 'zstack'\r\n  port: \"/dev/ttyMOD1\"\r\n") == 1
    assert watchdog.module_slot("serial:\n#\n\n  port: /dev/ttyMOD2 # slot\n  adapter: zstack\n") == 2
    assert watchdog.module_slot("serial:\n  port: /dev/ttyMOD2\n  adapter: ember\n") is None
    assert watchdog.module_slot("serial:\n  port: /dev/ttyMOD3\n") is None
    assert watchdog.module_slot("serial:\n  adapter: zstack\nfrontend:\n  port: /dev/ttyMOD1\n") is None
    # ttyMOD0 is what the template of the package carries until a slot is picked
    for port in ("/dev/ttyUSB0", "/dev/ttyMOD0", "/dev/ttyMOD5", "/dev/ttyMOD10"):
        assert watchdog.module_slot(ZSTACK.replace("/dev/ttyMOD3", port)) is None
    assert watchdog.module_slot("") is None


def test_unanswered_in_a_row() -> None:
    assert watchdog.unanswered_in_a_row(REQUEST + REPEAT + PING + OFFLINE + PING) == 3
    assert watchdog.unanswered_in_a_row(PING + PING + DEVICE + PING) == 1
    assert watchdog.unanswered_in_a_row(DEVICE + DEVICE) == 0
    # What the journal read before has given goes on, until a device is heard
    assert watchdog.unanswered_in_a_row(PING, 2) == 3
    assert watchdog.unanswered_in_a_row(DEVICE, 2) == 0
    assert watchdog.unanswered_in_a_row("", 2) == 2
    # Not a request the module has left unanswered, and not a message from a device
    assert watchdog.unanswered_in_a_row("error: \tzh:zstack: AREQ - ZDO - mgmtLqiRsp after 10000ms\n", 2) == 2


def hung(*journals: str, checks: int) -> bool:
    """module_hung() on the journals it reads one by one, zigbee2mqtt exits after that many checks"""
    reads = [("", "cursor")] + [(journal, "cursor") for journal in journals]
    with mock.patch.object(watchdog, "read_journal", side_effect=reads):
        with mock.patch.object(watchdog, "exited", side_effect=[False] * checks + [True]):
            return watchdog.module_hung(mock.Mock(), "/dev/ttyMOD3")


def test_module_hung() -> None:
    assert hung(DEVICE + PING + PING, PING, checks=2)  # three in a row over two checks
    assert not hung(DEVICE + PING + PING, DEVICE, checks=1)
    # A journal without messages from devices: the count is not acted on
    assert not hung(PING + PING + PING, DEVICE, checks=1)
    # zigbee2mqtt has exited: one request left unanswered is enough, as on a start with a silent module
    assert hung(PING, checks=0)
    assert hung(DEVICE, PING, checks=1)
    assert not hung(DEVICE, checks=0)
    # Requests left unanswered while zigbee2mqtt ran do not reset a module it has exited for other reasons
    assert not hung(DEVICE + PING + PING, "", checks=1)


def run_main(config: str, hangs: object, running: bool = True) -> tuple[int, int, int, int]:
    """main() with all it starts replaced: its exit code, the number of starts, stops and resets"""
    fakes = {"module_hung": mock.Mock(side_effect=hangs), "stop": mock.DEFAULT, "reset_module": mock.DEFAULT}
    with mock.patch("builtins.open", mock.mock_open(read_data=config)):
        with mock.patch.object(watchdog.subprocess, "Popen") as popen:
            with mock.patch.multiple(watchdog, **fakes) as called:
                z2m = popen.return_value.__enter__.return_value
                z2m.wait.return_value = z2m.returncode = 7
                z2m.poll.return_value = None if running else 7
                code = watchdog.main()
    return code, popen.call_count, called["stop"].call_count, called["reset_module"].call_count


def test_main() -> None:
    assert run_main(ZSTACK.replace("ttyMOD3", "ttyUSB0"), []) == (7, 1, 0, 0)  # not watched at all
    assert run_main(ZSTACK, [False]) == (7, 1, 0, 0)
    assert run_main(ZSTACK, [True, False]) == (7, 2, 1, 1)  # hung while running: started again
    assert run_main(ZSTACK, [True], running=False) == (7, 1, 0, 1)  # hung and exited: left to systemd
    assert run_main(ZSTACK, OSError("no journalctl")) == (7, 1, 0, 0)


if __name__ == "__main__":
    for name, test in sorted(globals().items()):
        if name.startswith("test_"):
            test()
