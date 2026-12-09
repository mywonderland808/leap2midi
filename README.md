# leap2midi

Small CLI that turns data from an original Leap Motion Controller (`f182:0003`)
into MIDI for hardware synths (via an mio10) or a DAW.

No default MIDI destination: unless you pass `--port` / `--virtual` or set them
in the config, the tool runs in monitor-only mode and sends no MIDI.

## Requirements

- Linux x86_64, Python 3.10+ (tested on CachyOS / Python 3.14)
- The Ultraleap Gemini 5.17 tracking service for the **original** Leap Motion
  Controller. `install.sh` fetches it from a public archive and installs it
  locally; no AUR package is required. (Hyperion 6.x is not supported for the
  original controller.)
- `python-mido`, `python-rtmidi` (Arch repos), and the vendored Apache-2.0
  `leapc-python-bindings` in `vendor/`.

## Install

```bash
./install.sh
```

This will (with sudo prompts):

1. download and extract the archived Gemini service `.deb` (~700 MB) into
   `/opt/leap2midi/ultraleap`;
2. create the `leap` user and `plugdev` group, add your user to `plugdev`;
3. install the corrected udev rule for `f182:0003`;
4. build the vendored LeapC CFFI bindings against the extracted `LeapC.h` /
   `libLeapC.so` in a local `.venv`;
5. create a `leap2midi` launcher in `~/.local/bin`.

The service is installed but **not enabled by default**. Start it manually with
`sudo systemctl start ultraleap-hand-tracking-service`, or run `install.sh
--enable-service` to enable it at boot.

No proprietary binaries are committed to this repository.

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

Copy `config.example.toml` to `~/.config/leap2midi/config.toml`. CLI flags
override config values. See `leap2midi --list-signals` for all signal keys.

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

## Roadmap

- v1: this CLI, config-driven mapping, dynamic port selection, no defaults.
- v2: live TUI for monitoring/tracker status, port selection, calibration and
  mapping edits, reusing the `leap2midi` core modules.

## License

MIT for this project. `vendor/leapc-python-bindings` is Apache-2.0. The
Ultraleap tracking service is proprietary and downloaded at install time.
