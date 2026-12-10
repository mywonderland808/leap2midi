# leap2midi

A small CLI that turns hand tracking from an **original Leap Motion Controller**
(USB `f182:0003`) into MIDI — for hardware synths, DAWs, or any other
MIDI-capable software.

There is **no default MIDI destination**: without `--port` / `--virtual` or a
config entry, the app runs in monitor-only mode and sends no MIDI.

## Features

- Uses the official Ultraleap Hyperion 6.2 Linux service; no AUR package needed.
- User-local install: no system-wide Python packages, no system service, no
  root required except for one udev rule.
- All continuous tracking values exposed as configurable MIDI CCs, plus
  finger on/off notes; per-signal channels and CC numbers are configurable.
- Smoothing, deadzone, rate limiting and calibration limits.
- Multiple simultaneous outputs: hardware MIDI ports and virtual ports.
- CLI-managed tracker daemon (`start` / `stop` / `status`) and full uninstall workflow.

## Requirements

- **Linux x86_64** with glibc (the vendor binary is amd64 only; ARM is not
  supported). The `.deb` is extracted, so no `dpkg` is needed and any glibc
  x86_64 distribution should work.
- **Python 3.11+** (`config.py` uses `tomllib`).
- An original Leap Motion Controller (`f182:0003`). Leap Motion Controller 2,
  SIR170 and 3Di are **not** tested.
- `curl`, `tar`, `ar`, `awk`, `grep`, `find`, `sha256sum`, `pgrep` and a C
  compiler (for the vendored CFFI bindings).
- Root access once, to install the udev rule.

## Install

```bash
./install.sh --accept-eula    # accepts Ultraleap's EULA; required for tracking
sudo ./install-udev.sh        # one-time root step, USB permissions
```

`--accept-eula` is opt-in: the installer normally only *checks* EULA status and
tells you how to accept it. Read the agreement at
<https://www.ultraleap.com/legal-documents/> before using it.

Other installer flags:

| Flag | Purpose |
| --- | --- |
| `--accept-eula` | Accept the Ultraleap EULA non-interactively via `leapctl eula -y`. |
| `--prune-cache` | Delete cached `.deb` files after install; checksums are kept. |
| `--skip-tracker` | Rebuild only the Python side using the existing local SDK. |

Installed locations (XDG variables are honoured):

| Path | Contents |
| --- | --- |
| `$XDG_DATA_HOME/leap2midi/ultraleap` | Extracted tracking service, `libLeapC.so.6`, models |
| `$XDG_DATA_HOME/ultraleap` | Ultraleap config and logs |
| `$XDG_CACHE_HOME/leap2midi` | Downloaded `.deb` and checksum |
| `.venv/` in this repo | Python environment and built CFFI bindings |
| `~/.local/bin/leap2midi` | Launcher (sets env; daemon controlled via `start`/`stop`/`status`) |
| `$XDG_CONFIG_HOME/leap2midi/config.toml` | Your configuration |

The installer sets `LIBTRACK_LDAT_DIR` so the service finds its 13 tracking
models under the user-local install path instead of the hardcoded
`/usr/share/ultraleap`. It also ensures the vendor's device-reboot timeouts
(`no_video_device_reboot_timeout`, `no_imu_device_reboot_timeout`) are present
in `$XDG_DATA_HOME/ultraleap/hand_tracker_config.json`, preserving any values
you already set. The downloaded `.deb` stays cached for offline reinstalls;
use `--prune-cache` or `./uninstall.sh --cache-only` to remove it.

## Daemon lifecycle

The tracker is a background daemon owned by the CLI, not by systemd:

```bash
leap2midi status   # RUNNING/STOPPED, PID, uptime, log path
leap2midi start    # start it idempotently
leap2midi stop     # stop it (PID is verified before killing)
leap2midi restart  # stop and start the daemon
```

When you run the app and the daemon is stopped, it is started automatically
with a visible notice: `Tracker started (PID …). Stop with 'leap2midi stop'`.
The PID file lives in `$XDG_RUNTIME_DIR/leap2midi/leapd.pid` (fallback:
`$XDG_DATA_HOME`), logs go to `$XDG_DATA_HOME/leap2midi/leapd.log`, and all
three commands print the log path. `status` reports `UNAVAILABLE` when the
launcher environment is missing (for example, when calling
`python -m leap2midi` directly instead of the `leap2midi` launcher).

The app releases held notes on Ctrl+C, SIGTERM or SIGHUP, so a hardware synth
is not left with stuck notes when the process ends. If tracking stalls (no
frames for 5 seconds), it releases notes and first waits up to 45 seconds for
the tracker to recover on its own; if needed it restarts the daemon once, then
waits again. If the stream still does not return, it exits with a message
asking you to replug the controller.

## Run

```bash
leap2midi --list-ports                         # find your port name first
leap2midi --debug                              # monitor only
leap2midi --port "Your MIDI Port"              # hardware synth
leap2midi --virtual Leap2MIDI                  # virtual port for your DAW
leap2midi --port "Your MIDI Port" --virtual Leap2MIDI
```

In your DAW, add a MIDI input device and select `Leap2MIDI`, then map incoming
CCs/notes as usual. If the application cannot see the virtual port, check
`aconnect -l` and grant that application access to ALSA MIDI devices as needed.

## CLI flags

All value flags override the config file. `--list-ports` and `--list-signals`
exit immediately and do not connect to tracking.

| Flag | Useful? | Meaning |
| --- | --- | --- |
| `--version` | yes | Print the version and exit. |
| `--config PATH` | yes | Use a different config file. |
| `--no-config` | yes | Ignore the config file entirely. |
| `--port NAME` | yes | Real MIDI output; repeatable. Partial names allowed. |
| `--virtual NAME` | yes | Create a virtual output (e.g. for a DAW); repeatable. |
| `--hand HAND` | yes | Only map `L` or `R`; repeatable; replaces `midi.hands`. |
| `--channel-left N` | yes | MIDI channel for the left hand (1–16). |
| `--channel-right N` | yes | MIDI channel for the right hand (1–16). |
| `--mode NAME` | yes | `Desktop`, `HMD` or `ScreenTop`. |
| `--min-confidence F` | yes | Ignore hands below this confidence (0–1). |
| `--smoothing F` | yes | EMA alpha; higher = more responsive (0–1). |
| `--deadzone F` | yes | Minimum normalised change before sending a CC (0–1). |
| `--max-hz N` | yes | Cap continuous MIDI messages per second. |
| `--debug` | yes | Print every value change. |
| `--list-ports` | yes | List available MIDI output ports and exit. |
| `--list-signals` | yes | List all signal keys with effective numbers/enabled state. |

## Configuration

If `$XDG_CONFIG_HOME/leap2midi/config.toml` (default:
`~/.config/leap2midi/config.toml`) does not exist, the built-in defaults are
used: no ports are set, so the app runs in monitor-only mode. To customise it,
copy `config.example.toml` to that path and edit it; run
`leap2midi --list-signals` for all signal keys. Unknown keys produce a warning
and misspelled signal names are rejected with a clear error.

Set `midi.hands = ["L"]` or `["R"]` to use only one hand (or pass `--hand L` /
`--hand R`). Otherwise both hands are mapped, using `channel_left` and
`channel_right` unless a signal overrides `channel`. Note that a per-signal
`channel` override applies to both hands, so use `hands` to restrict a single
controller.

Default mapping (left hand → channel 1, right hand → channel 2):

| Signals | MIDI |
| --- | --- |
| Palm X/Y/Z, roll/pitch/yaw, speed, pinch, grab | CC 1–9 |
| Per-finger curl | CC 10–14 |
| Per-finger tip X/Y/Z | CC 15–29 |
| Finger extended / retracted | Notes 60–64 |
| Generic `pitch` (pitch bend) and `pressure` (channel pressure) signals | Disabled by default |

Continuous values are normalised to the `[limits]` interaction box, smoothed
with an EMA, filtered by a deadzone, and rate-limited to `max_hz`.

`[limits]` also accepts `roll`, `pitch` and `yaw` in radians. They default to
the full `-π..+π` circle, which compresses ordinary wrist motion into a small
part of the CC range. Narrow them to calibrate a control, for example
`roll = [-1.0, 1.0]` and `pitch = [-0.5, 0.5]`; values outside the range are
clamped. `yaw` usually needs little or no narrowing.

## Troubleshooting

- **No tracking values in `--debug`:** check the service log at
  `$XDG_DATA_HOME/leap2midi/leapd.log`. Look for `LMC detected`, an EULA
  refusal, `Found 0 LDATS`, or `Failed to open`. Re-run `./install.sh
  --accept-eula` or `sudo ./install-udev.sh` as indicated.
- **App exits with "Tracking stalled":** the tracker process is alive but its
  camera stream stopped delivering frames (the service log shows
  `error receiving video frames` and a frozen `frame_id`). Restart the tracker
  with `leap2midi restart`; if it recurs, replug the controller.
- **No MIDI messages:** run `leap2midi --list-ports` and verify the exact port
  name in your config or `--port` flag.
- **DAW cannot see the port:** check `aconnect -l`; grant the application access
  to ALSA MIDI devices if needed.
- **Device not detected after boot:** replug the controller or log out/in so
  the udev `uaccess` tag is reapplied.

## Privacy

This app sends MIDI only to the ports you configure. The vendor service runs a
telemetry server bound to `127.0.0.1:1024`; analytics is disabled in the
installed `analytics_config.json`. No proprietary binaries are committed to
this repository.

## Uninstall

```bash
./uninstall.sh --dry-run          # preview
./uninstall.sh                    # remove user-local files (prompts)
./uninstall.sh --cache-only       # only prune cached .debs
sudo ./uninstall-udev.sh          # remove the udev rule
```

`--keep-config` preserves your config when uninstalling. The repository itself
is not deleted.

## Roadmap

- v1: CLI, config-driven mapping, dynamic port selection, no defaults.
- v2: live TUI for monitoring, tracker status, port selection, calibration and
  mapping edits, reusing the same core modules.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT for this project. `vendor/leapc-python-bindings` is Apache-2.0 (see its
`SOURCE.md`). The Ultraleap tracking service is proprietary and downloaded at
install time under Ultraleap's own EULA.

Leap Motion and Ultraleap are trademarks of their respective owners. This
project is not affiliated with, endorsed by, or sponsored by Ultraleap.
