#!/usr/bin/env python3
"""Runs zigbee2mqtt and resets a Zigbee module that has stopped answering it.

A WBE2R-R-ZIGBEE v.2 has been seen to go silent after weeks of work: zigbee2mqtt writes errors
to the journal and stays active with a dead network. Only for the "zstack" adapter on
/dev/ttyMOD1..4, anything else is just started.

Usage: zigbee2mqtt_watchdog.py   as ExecStart of the service, in the directory of zigbee2mqtt
Exit:  the exit code of zigbee2mqtt
Log:   warning what went wrong, notice what was done, debug the rest
"""

import os
import re
import signal
import subprocess  # nosec B404 - runs zigbee2mqtt, journalctl and the gpiod tools: fixed argv, no shell
import sys
import termios
import time
from typing import Optional

CONFIG_PATH = "data/configuration.yaml"
CHECK_PERIOD_S = 300  # how often the journal of a running zigbee2mqtt is read
HUNG_ERRORS = 3  # in a row. A single such error has been seen on a working module under load
STOP_TIMEOUT_S = 120  # zigbee2mqtt is killed then. Above the 90 s systemd gives a service to stop
NO_ANSWER = re.compile(r"SRSP - \w+ - \w+ after \d+ms")  # zigbee-herdsman znp.ts, a request left unanswered
PUBLISHED = "MQTT publish: "  # how zigbee2mqtt logs what it sends to MQTT, a failed request included
FROM_DEVICE = re.compile(r'"linkquality":\d')  # in what it publishes on a message from a device
RTS_PULSE = "1000ms"  # wb-cc2652p-flasher
BOOTLOADER_TIMEOUT_S = 2  # cc2538-bsl
BOOTLOADER_ACK = b"\x00\xcc"
WARNING, NOTICE, DEBUG = 4, 5, 7


def log(priority: int, text: str) -> None:
    """The journal takes the level as a "<N>" prefix"""
    print(f"<{priority}>zigbee2mqtt watchdog: {text}", flush=True)


def module_slot(config: str) -> Optional[int]:
    """Slot of the module the configuration text names, None unless it is a zstack one in a slot"""
    block = re.search(r"^serial:.*\n((?:[ \t#].*\n?|\r?\n)*)", config, re.MULTILINE)
    lines = block.group(1) if block else ""
    keys = dict(re.findall(r"^[ \t]+(port|adapter):\s*['\"]?([^\s'\"#]+)", lines, re.MULTILINE))
    slot = re.fullmatch(r"/dev/ttyMOD([1-4])", keys.get("port", ""))
    return int(slot.group(1)) if slot and keys.get("adapter") == "zstack" else None


def unanswered_in_a_row(journal: str, count: int = 0) -> int:
    """Requests the module has left unanswered since the last message from a device, at any log level.

    count is what the journal read before has given. A message from a device proves the module alive
    """
    for line in journal.splitlines():
        if PUBLISHED in line:
            if FROM_DEVICE.search(line):
                count = 0
        elif NO_ANSWER.search(line):
            count += 1
    return count


def read_journal(cursor: str) -> tuple[str, str]:
    """What the service has written after the cursor, and the cursor to go on from. No cursor, no lines"""
    position = f"--after-cursor={cursor}" if cursor else "--lines=1"
    shown = subprocess.run(  # nosec B603 - fixed argv, no shell
        ["/usr/bin/journalctl", "--unit=zigbee2mqtt", "--output=cat", "--show-cursor", position],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    ).stdout
    lines, found, new_cursor = shown.rpartition("-- cursor: ")
    return (lines if cursor else ""), (new_cursor.strip() if found else cursor)


def exited(process: subprocess.Popen, seconds: float) -> bool:
    try:
        process.wait(seconds)
    except subprocess.TimeoutExpired:
        return False
    return True


def module_hung(z2m: subprocess.Popen, port: str) -> bool:
    """Waits for zigbee2mqtt to exit or for the module to stop answering it, True for a module to reset"""
    count, heard, (_, cursor) = 0, False, read_journal("")  # only what this run of zigbee2mqtt writes
    while not exited(z2m, CHECK_PERIOD_S):
        journal, cursor = read_journal(cursor)
        count = unanswered_in_a_row(journal, count)
        # A journal that shows no messages from devices cannot end a row: nothing is done by the count
        heard = heard or bool(FROM_DEVICE.search(journal))
        waiting = "" if heard else ", not acted on until a device is heard"
        log(DEBUG, f"{count} requests in a row left unanswered by the Zigbee module on {port}{waiting}")
        if heard and count >= HUNG_ERRORS:
            return True
    # On start zigbee2mqtt gives up after the first request the module has not answered
    return unanswered_in_a_row(read_journal(cursor)[0], count) > 0


def stop(z2m: subprocess.Popen) -> None:
    """npm exits at once, node goes on closing the network and holds the port: the group is waited for"""
    os.killpg(z2m.pid, signal.SIGTERM)
    deadline = time.monotonic() + STOP_TIMEOUT_S
    try:
        while True:
            z2m.poll()  # npm left unreaped would keep the group in place
            os.killpg(z2m.pid, 0)
            if time.monotonic() > deadline:
                log(WARNING, f"zigbee2mqtt has not stopped in {STOP_TIMEOUT_S} s, killing it")
                os.killpg(z2m.pid, signal.SIGKILL)
                deadline = float("inf")
            time.sleep(1)
    except ProcessLookupError:
        pass


def reset_module(slot: int, port: str) -> None:
    """Pulses the RTS line as wb-cc2652p-flasher does, then has the ROM bootloader start the firmware"""
    import serial  # pylint: disable=import-outside-toplevel # zigbee2mqtt starts with a broken pyserial too

    found = subprocess.run(  # nosec B603 - fixed argv, no shell
        ["/usr/bin/gpioinfo", f"MOD{slot} RTS"], capture_output=True, text=True, check=False
    ).stdout.split()
    if len(found) < 2:
        log(WARNING, f'no gpio line named "MOD{slot} RTS", the module is not reset')
        return
    for value in ("1", "0"):
        subprocess.run(  # nosec B603 - fixed argv, no shell
            ["/usr/bin/gpioset", "-p", RTS_PULSE, "-t0", "-c", found[0], f"{found[1]}={value}"], check=False
        )
    # Back to an input, as after boot
    subprocess.run(  # nosec B603 - fixed argv, no shell
        ["/usr/bin/gpioget", "-c", found[0], found[1]], capture_output=True, check=False
    )
    with serial.Serial(port, 115200, timeout=BOOTLOADER_TIMEOUT_S) as uart:
        uart.reset_input_buffer()
        uart.write(b"\x55\x55")  # the bootloader finds the baud rate by these
        synced = uart.read_until(BOOTLOADER_ACK).endswith(BOOTLOADER_ACK)
        uart.write(b"\x03\x25\x25")  # COMMAND_RESET
        if synced and uart.read_until(BOOTLOADER_ACK).endswith(BOOTLOADER_ACK):
            log(NOTICE, f"the Zigbee module on {port} is reset")
        else:
            log(WARNING, f"the bootloader of the Zigbee module on {port} did not answer after the pulse")


def main() -> int:
    try:
        with open(CONFIG_PATH, encoding="utf-8", errors="replace") as config:
            slot = module_slot(config.read())
    except OSError:
        slot = None
    port = f"/dev/ttyMOD{slot}"
    log(DEBUG, f"watching the Zigbee module on {port}" if slot else "no zstack module in a slot to watch")
    while True:
        with subprocess.Popen(  # nosec B603 - fixed argv, no shell
            ["/usr/bin/npm", "start"], start_new_session=True
        ) as z2m:
            try:
                if slot is None or not module_hung(z2m, port):
                    return z2m.wait()
                log(WARNING, f"the Zigbee module on {port} does not answer zigbee2mqtt, resetting it")
                running = z2m.poll() is None
                if running:
                    stop(z2m)
                reset_module(slot, port)
                if not running:
                    return z2m.returncode
            # The service must not fall because of the watchdog. pyserial lets termios.error through
            except (OSError, termios.error, ImportError) as error:
                log(WARNING, f"cannot look after the Zigbee module on {port}: {error}")
                return z2m.wait()


if __name__ == "__main__":
    sys.exit(main())
