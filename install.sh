#!/usr/bin/env bash
# Install the leap2midi app and its hand-tracking service.
# No proprietary binaries are stored in this repository; they are fetched at
# install time from the vendor's archived (Gemini) or live (Hyperion) package.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CACHE="$HOME/.cache/leap2midi"
VENV="$REPO/.venv"
PREFIX="/opt/leap2midi"
SDK_ROOT="$PREFIX/ultraleap"
SOURCE="gemini"
ENABLE_SERVICE=0

GEMINI_URL='https://web.archive.org/web/20260124060130id_/https://repo.ultraleap.com/apt/pool/main/u/ultraleap-hand-tracking-service/ultraleap-hand-tracking-service_5.17.1.0-a9f25232-1.0_amd64.deb'
HYPERION_URL='https://s3.eu-west-1.amazonaws.com/downloads.ultraleap.com/software/tracking-software/6.2.0/tracking-software-linux-x64-6.2.0.deb'

usage() {
  echo "Usage: $0 [--source gemini|hyperion] [--enable-service] [--skip-tracker]"
  echo
  echo "  --source gemini     archived Gemini 5.17 (default; works with original LMC)"
  echo "  --source hyperion   live Hyperion 6.2 .deb (compatibility with original LMC is unclear)"
  echo "  --enable-service    enable and start the tracking service at boot"
  echo "  --skip-tracker      only set up the Python app/bindings"
}

SKIP_TRACKER=0
while [ $# -gt 0 ]; do
  case "$1" in
    --source) SOURCE="${2:?missing value}"; shift 2 ;;
    --enable-service) ENABLE_SERVICE=1; shift ;;
    --skip-tracker) SKIP_TRACKER=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

case "$SOURCE" in
  gemini) URL="$GEMINI_URL" ;;
  hyperion) URL="$HYPERION_URL" ;;
  *) echo "Invalid --source: $SOURCE" >&2; exit 2 ;;
esac

if [ "$(uname -m)" != "x86_64" ]; then
  echo "This installer only supports x86_64 (the vendor ships amd64 binaries)." >&2
  exit 1
fi

for cmd in curl ar tar python3 awk sha256sum; do
  command -v "$cmd" >/dev/null 2>&1 || { echo "Missing required command: $cmd" >&2; exit 1; }
done

mkdir -p "$CACHE"
DEB="$CACHE/$SOURCE.deb"
SHA_FILE="$CACHE/$SOURCE.sha256"

if [ "$SKIP_TRACKER" -eq 0 ]; then
  if [ ! -s "$DEB" ]; then
    echo "==> Downloading $SOURCE tracking package (~700-900 MB) to $DEB"
    curl -fL --retry 3 -C - -o "$DEB" "$URL"
  fi
  ACTUAL="$(sha256sum "$DEB" | awk '{print $1}')"
  if [ -s "$SHA_FILE" ]; then
    EXPECTED="$(cat "$SHA_FILE")"
    if [ "$ACTUAL" != "$EXPECTED" ]; then
      echo "Checksum mismatch for $DEB. Remove it and retry, or update $SHA_FILE deliberately." >&2
      exit 1
    fi
  else
    echo "$ACTUAL" > "$SHA_FILE"
    echo "==> Recorded SHA256 $ACTUAL in $SHA_FILE"
  fi

  WORK="$(mktemp -d)"
  trap 'rm -rf "$WORK"' EXIT
  echo "==> Extracting $DEB"
  cd "$WORK"
  ar x "$DEB"
  DATA="$(find . -maxdepth 1 -name 'data.tar*' -print -quit)"
  [ -n "$DATA" ] || { echo "No data.tar.* found in .deb" >&2; exit 1; }
  mkdir root
  tar -xf "$DATA" -C root

  HEADER="$(find root -name 'LeapC.h' -print -quit)"
  LIB="$(find root -name 'libLeapC.so.5' -print -quit)"
  [ -n "$LIB" ] || LIB="$(find root -name 'libLeapC.so' -print -quit)"
  SERVICE_BIN="$(find root -type f -name 'ultraleap-hand-tracking-service' -print -quit)"
  if [ -z "$SERVICE_BIN" ]; then
    SERVICE_BIN="$(find root -type f -perm -111 | grep -iE 'tracking|service|leapd' | head -1 || true)"
  fi
  VENDOR_UNIT="$(find root -type f -name 'ultraleap-hand-tracking-service.service' -print -quit)"

  [ -n "$HEADER" ] || { echo "LeapC.h not found in package" >&2; exit 1; }
  [ -n "$LIB" ] || { echo "libLeapC.so not found in package" >&2; exit 1; }
  [ -n "$SERVICE_BIN" ] || { echo "Tracking service binary not found in package" >&2; exit 1; }

  echo "==> Installing tracking service to $SDK_ROOT (requires sudo)"
  sudo mkdir -p "$SDK_ROOT"
  sudo cp -a root/. "$SDK_ROOT/"

  getent group plugdev >/dev/null 2>&1 || sudo groupadd plugdev
  id leap >/dev/null 2>&1 || sudo useradd --system --gid plugdev --no-create-home --home-dir /nonexistent leap
  sudo usermod -aG plugdev "$USER" || true

  echo "==> Installing service configuration (requires sudo)"
  sudo mkdir -p /etc/ultraleap /var/log/ultraleap /etc/ld.so.conf.d
  if [ -f root/etc/ultraleap/hand_tracker_config.json ]; then
    sudo install -m 0644 -o leap -g plugdev root/etc/ultraleap/hand_tracker_config.json /etc/ultraleap/hand_tracker_config.json
  fi
  sudo install -m 0644 -o leap -g plugdev "$REPO/config/analytics_config.json" /etc/ultraleap/analytics_config.json
  sudo chown leap:plugdev /etc/ultraleap /var/log/ultraleap
  INSTALLED_LIBDIR="$PREFIX/$(dirname "${LIB#root/}")"
  echo "$INSTALLED_LIBDIR" | sudo tee /etc/ld.so.conf.d/leap2midi.conf >/dev/null
  sudo ldconfig

  echo "==> Installing udev rule (requires sudo)"
  sudo install -m 0644 "$REPO/udev/99-leap2midi.rules" /etc/udev/rules.d/99-leap2midi.rules
  sudo udevadm control --reload-rules
  sudo udevadm trigger --subsystem-match=usb --action=add

  INSTALLED_BIN="$PREFIX/${SERVICE_BIN#root/}"
  UNIT_TMP="$WORK/ultraleap-hand-tracking-service.service"
  if [ -n "$VENDOR_UNIT" ] && [ -f "$VENDOR_UNIT" ]; then
    awk -v exe="$INSTALLED_BIN" '
      /^ExecStart=/ { print "ExecStart=" exe; next }
      /^User=/      { print "User=leap"; next }
      /^Group=/     { print "Group=plugdev"; next }
      { print }
    ' "$VENDOR_UNIT" > "$UNIT_TMP"
  else
    awk -v exe="$INSTALLED_BIN" '{ gsub(/@EXEC@/, exe); print }' "$REPO/systemd/ultraleap-hand-tracking-service.service.in" > "$UNIT_TMP"
  fi
  echo "==> Installing systemd unit (ExecStart=$INSTALLED_BIN)"
  sudo install -m 0644 "$UNIT_TMP" /etc/systemd/system/ultraleap-hand-tracking-service.service
  sudo systemctl daemon-reload
  if [ "$ENABLE_SERVICE" -eq 1 ]; then
    sudo systemctl enable --now ultraleap-hand-tracking-service
  else
    echo "    Service installed but not enabled. Start it with:"
    echo "      sudo systemctl start ultraleap-hand-tracking-service"
  fi
else
  echo "==> --skip-tracker: locating existing LeapC SDK for the bindings"
  HEADER="$(find "$PREFIX" -name 'LeapC.h' -print -quit 2>/dev/null || true)"
  LIB="$(find "$PREFIX" -name 'libLeapC.so.5' -print -quit 2>/dev/null || true)"
  [ -n "$LIB" ] || LIB="$(find "$PREFIX" -name 'libLeapC.so' -print -quit 2>/dev/null || true)"
  [ -n "$HEADER" ] && [ -n "$LIB" ] || { echo "Existing SDK not found under $PREFIX" >&2; exit 1; }
fi

echo "==> Setting up Python environment at $VENV"
python3 -m venv "$VENV"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet build cffi mido python-rtmidi

echo "==> Building vendored LeapC Python bindings"
export LEAPC_HEADER_OVERRIDE="$HEADER"
export LEAPC_LIB_OVERRIDE="$LIB"
(cd "$REPO/vendor/leapc-python-bindings" && "$VENV/bin/python" -m build leapc-cffi)
unset LEAPC_HEADER_OVERRIDE LEAPC_LIB_OVERRIDE

BUILT="$(find "$REPO/vendor/leapc-python-bindings/leapc-cffi/dist" -name '*.whl' -print -quit 2>/dev/null || true)"
[ -n "$BUILT" ] || BUILT="$(find "$REPO/vendor/leapc-python-bindings/leapc-cffi/dist" -name '*.tar.gz' -print -quit)"
"$VENV/bin/pip" install --quiet "$BUILT"
"$VENV/bin/pip" install --quiet -e "$REPO/vendor/leapc-python-bindings/leapc-python-api"
"$VENV/bin/pip" install --quiet -e "$REPO"

CFI="$REPO/vendor/leapc-python-bindings/leapc-cffi/src/leapc_cffi"
[ -e "$CFI/libLeapC.so.5" ] || ln -s libLeapC.so "$CFI/libLeapC.so.5"

echo "==> Creating launcher in ~/.local/bin"
SITE="$("$VENV/bin/python" -c 'import site; print(site.getsitepackages()[0])')"
LIBDIR="$(dirname "$LIB")"
mkdir -p "$HOME/.local/bin"
LAUNCHER="$HOME/.local/bin/leap2midi"
{
  echo '#!/usr/bin/env bash'
  echo "export LEAPSDK_INSTALL_LOCATION=\"$SITE\""
  echo "export LD_LIBRARY_PATH=\"$LIBDIR\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}\""
  echo "exec \"$VENV/bin/python\" -m leap2midi \"\$@\""
} > "$LAUNCHER"
chmod +x "$LAUNCHER"

echo
echo "Done. Verify with:"
echo "  $LAUNCHER --list-ports"
echo "  $LAUNCHER --debug"
echo "Note: plugdev membership takes effect after your next login."
