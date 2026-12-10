# Contributing

Contributions are welcome. Please keep changes focused and small.

## Development setup

The Python package itself only needs `mido` and `python-rtmidi`:

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m unittest discover -s tests -v
```

The full hand-tracking stack (vendor service, vendored CFFI bindings, launcher)
is installed by `./install.sh`; use `./install.sh --accept-eula` only if you have
read and accept the Ultraleap EULA.

## Guidelines

- Run the unit tests, `ruff check leap2midi tests` (configured in
  `pyproject.toml`) and `bash -n install.sh install-udev.sh uninstall.sh
  uninstall-udev.sh` before opening a pull request.
- Do not commit proprietary binaries, downloaded `.deb` files, venv contents or
  generated build artifacts.
- Keep MIDI mapping decisions in `config.py` / `mapping.py` so the v2 TUI can
  reuse the same core modules.
- Tracker lifecycle lives in `daemon.py`; use `leap2midi start|stop|status`
  instead of spawning `leapd` ad hoc. Tests can point `LEAP2MIDI_LEAPD` at a
  fake executable to exercise start/stop without the vendor service.
- Update `README.md` when flags, defaults, or install steps change.

## Reporting issues

Include your distro, Python version, `lsusb` output for `f182:0003`, the tracking
service log (`~/.local/share/leap2midi/leapd.log`), and the output of
`leap2midi --list-ports`.
