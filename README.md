# leap2midi

Small CLI that turns data from an original Leap Motion Controller (`f182:0003`)
into MIDI for hardware synths (via an mio10) or a DAW.

No default MIDI destination: unless you pass `--port` / `--virtual` or set them
in the config, the tool runs in monitor-only mode and sends no MIDI.

## Requirements

- Linux x86_64, Python 3.10+ (tested on CachyOS / Python 3.14)
- The official Ultraleap Hyperion 6.2 Linux package (verified: it detects the
  original `f182:0003` controller). `install.sh` fetches it from Ultraleap's
  own S3 download server; no AUR package is required.
- `python-mido`, `python-rtmidi` (Arch repos), and the vendored Apache-2.0
  `leapc-python-bindings` in `vendor/`.

## Install (user-local; no sudo)

```bash
./install.sh                 # official Hyperion 6.2 from Ultraleap's S3
# then, once, in a terminal with sudo:
sudo ./install-udev.sh
```

`install.sh` installs everything into your own directories:

- tracker runtime: `~/.local/share/leap2midi/ultraleap`
- Python environment and vendored bindings: this repo's `.venv`
- cache: `~/.cache/leap2midi/hyperion.deb` (kept for offline reinstall)
- launcher: `~/.local/bin/leap2midi`
- config: `~/.config/leap2midi/config.toml` (created with no ports set) and `~/.local/share/ultraleap/`

`install.sh` also accepts the Ultraleap EULA non-interactively via
`leapctl eula -y` (required before the service will stream hand data), and sets
`LIBTRACK_LDAT_DIR` so the service finds its 13 tracking models under the
user-local install path instead of the hardcoded `/usr/share/ultraleap`.

The downloaded `.deb` stays in `~/.cache/leap2midi/` for offline reinstall.
Run `./install.sh --prune-cache` after a successful install to delete cached
`.deb` files; checksums are kept so the next download is still verified.
`uninstall.sh` removes the whole cache.

No system service is installed, and the optional user unit is **not** written by
default. The launcher starts `leapd` automatically when you run the app and
stops it when the app exits. If you later want auto-start at login, run
`./install.sh --with-user-unit` and then
`systemctl --user enable --now leap2midi-tracker`.

The only root step is `install-udev.sh`, which installs the corrected udev rule
so your user can open the USB device. No proprietary binaries are committed to
this repository.

## Run

```bash
# discover ports
leap2midi --list-ports

# hardware synth on a specific mio10 port
leap2midi --port "mio10 DIN 1"

# monitor only, no MIDI
leap2midi --debug

# plus a virtual port for your DAW (Flatpak can see host ALSA MIDI ports)
leap2midi --virtual Leap2MIDI --port "mio10 DIN 1"
```

In your DAW, add a MIDI input device and select `Leap2MIDI`, then map incoming
CCs/notes as usual. If the Flatpak sandbox cannot see the virtual port, check
`aconnect -l` and, if needed, grant access with `flatpak override --user
YOUR.APP.ID --device=all`.

## Configuration

A starter config already exists at `~/.config/leap2midi/config.toml` (same as
`config.example.toml`) with **no ports set** — monitor-only until you fill in
`[midi] ports` or use CLI flags. CLI flags override config values. See
`leap2midi --list-signals` for all signal keys.

Default mapping uses left hand on channel 1, right hand on channel 2:

| Signals | MIDI |
| --- | --- |
| palm X/Y/Z, roll/pitch/yaw, speed, pinch, grab | CC 1–9 |
| per-finger extension (curl) | CC 10–14 |
| per-finger tip X/Y/Z | CC 15–29 |
| finger extended / retracted | notes 60–64 |
| palm Y as pitch bend, pinch as channel pressure | disabled by default |

Continuous values are normalised to the `[limits]` interaction box, smoothed
with an EMA, filtered by a deadzone, and rate-limited to `max_hz`.

## Uninstall

```bash
./uninstall.sh --dry-run          # preview, changes nothing
./uninstall.sh                    # removes user-local files (prompts)
./uninstall.sh --cache-only       # only prune cached .debs, keep checksums
sudo ./uninstall-udev.sh          # removes the udev rule
```

`--cache-only` leaves the working install intact and is equivalent to
`install.sh --prune-cache`, but without reinstalling. `--keep-config` preserves
`~/.config/leap2midi/config.toml` when reinstalling.
The repository itself is not deleted. The uninstaller stops a running tracker,
removes the launcher, tracker runtime, configs, cache, venv and generated build
artifacts. The udev rule is handled separately because it requires root.

## Roadmap

- v1: this CLI, config-driven mapping, dynamic port selection, no defaults.
- v2: live TUI for monitoring/tracker status, port selection, calibration and
  mapping edits, reusing the `leap2midi` core modules.

## License

MIT for this project. `vendor/leapc-python-bindings` is Apache-2.0. The
Ultraleap tracking service is proprietary and downloaded at install time.
