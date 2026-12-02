Tests of package/zigbee2mqtt_watchdog.py
========================================

Run `python3 tests/test_zigbee2mqtt_watchdog.py` or `python3 -m pytest tests/` from the repository
root; `scripts/test-deb.sh` does the former. Needs Linux and `python3-serial`, but no Zigbee module,
port or systemd.

| Test | What it checks |
|---|---|
| `test_module_slot` | which `serial:` settings name a module the watchdog looks after |
| `test_unanswered_in_a_row` | how the lines of the zigbee2mqtt journal add up to requests left unanswered in a row |
