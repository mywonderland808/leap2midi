#!/usr/bin/env bash
# User-local install of leap2midi. No sudo is used here.
# One root step is required separately: sudo ./install-udev.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/leap2midi"
SDK_ROOT="$DATA/ultraleap"
VENV="$REPO/.venv"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/leap2midi"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}"
USER_CONFIG="${XDG_DATA_HOME:-$HOME/.local/share}/ultraleap"
SKIP_TRACKER=0
WITH_USER_UNIT=0
PRUNE_CACHE=0
ACCEPT_EULA=0
EULA_CHECKED=0

HYPERION_URL='https://s3.eu-west-1.amazonaws.com/downloads.ultraleap.com/software/tracking-software/6.2.0/tracking-software-linux-x64-6.2.0.deb'

usage() {
  echo "Usage: $0 [--skip-tracker] [--with-user-unit] [--prune-cache] [--accept-eula]"
  echo
  echo "Everything is installed under \$XDG_DATA_HOME/leap2midi and this repo's .venv."
  echo "Afterwards run once in a terminal: sudo ./install-udev.sh"
  echo "--with-user-unit writes an optional systemd --user unit (off by default)."
  echo "--prune-cache   delete cached .debs after install (checksums are kept)."
  echo "--accept-eula   accept Ultraleap's EULA non-interactively (required for tracking)."
}

while [ $# -gt 0 ]; do
  case "$1" in
    --skip-tracker) SKIP_TRACKER=1; shift ;;
    --with-user-unit) WITH_USER_UNIT=1; shift ;;
    --prune-cache) PRUNE_CACHE=1; shift ;;
    --accept-eula) ACCEPT_EULA=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

URL="$HYPERION_URL"

if [ "$(uname -m)" != "x86_64" ]; then
  echo "Only x86_64 is supported (vendor ships amd64 binaries)." >&2
  exit 1
fi
for cmd in curl ar tar python3 awk sha256sum pgrep; do
  command -v "$cmd" >/dev/null 2>&1 || { echo "Missing required command: $cmd" >&2; exit 1; }
done

mkdir -p "$CACHE" "$DATA"
DEB="$CACHE/hyperion.deb"
SHA_FILE="$CACHE/hyperion.sha256"

if [ "$SKIP_TRACKER" -eq 0 ]; then
  if [ ! -s "$DEB" ]; then
    echo "==> Downloading official Hyperion tracking package (~875 MB) to $DEB"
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
    echo "==> Recorded SHA256 $ACTUAL"
  fi

  WORK="$(mktemp -d "${TMPDIR:-/tmp}/leap2midi-install.XXXXXX")"
  trap 'rm -rf "$WORK"' EXIT
  echo "==> Extracting $DEB"
  cd "$WORK"
  ar x "$DEB"
  DATA_ARCHIVE="$(find . -maxdepth 1 -name 'data.tar*' -print -quit)"
  [ -n "$DATA_ARCHIVE" ] || { echo "No data.tar.* in .deb" >&2; exit 1; }
  mkdir root
  tar -xf "$DATA_ARCHIVE" -C root

  HEADER="$(find root -name 'LeapC.h' -print -quit)"
  [ -n "$HEADER" ] && HEADER="$PWD/$HEADER"
  LIB="$(find root -type f -path '*/ultraleap-hand-tracking-service/libLeapC.so*' -print -quit)"
  [ -n "$LIB" ] || LIB="$(find root -name 'libLeapC.so.5' -print -quit)"
  [ -n "$LIB" ] || LIB="$(find root -name 'libLeapC.so.6' -print -quit)"
  [ -n "$LIB" ] || LIB="$(find root -name 'libLeapC.so' -print -quit)"
  [ -n "$LIB" ] && LIB="$PWD/$LIB"
  SERVICE_BIN="$(find root -type f -name 'leapd' -print -quit)"
  [ -n "$SERVICE_BIN" ] && SERVICE_BIN="$PWD/$SERVICE_BIN"
  [ -n "$SERVICE_BIN" ] || SERVICE_BIN="$(find root -type f -name 'ultraleap-hand-tracking-service' -print -quit)"
  [ -n "$SERVICE_BIN" ] && SERVICE_BIN="$PWD/$SERVICE_BIN"

  [ -n "$HEADER" ] || { echo "LeapC.h not found in package" >&2; exit 1; }
  [ -n "$LIB" ] || { echo "libLeapC.so not found in package" >&2; exit 1; }
  [ -n "$SERVICE_BIN" ] || { echo "Tracking service binary not found in package" >&2; exit 1; }

  echo "==> Installing tracker runtime to $SDK_ROOT"
  mkdir -p "$SDK_ROOT"
  cp -a root/. "$SDK_ROOT/"
  # Convert temporary extraction paths to their installed locations.
  LIB="$SDK_ROOT/${LIB#$PWD/root/}"
  HEADER="$SDK_ROOT/${HEADER#$PWD/root/}"

  echo "==> Writing user configuration to $USER_CONFIG"
  mkdir -p "$USER_CONFIG"
  # Hyperion reads XDG_DATA_HOME/ultraleap; EULA acceptance lives here.
  cp "$REPO/config/control_panel_config.json" "$USER_CONFIG/control_panel_config.json"
  cp "$REPO/config/analytics_config.json" "$USER_CONFIG/analytics_config.json"

  echo "==> Checking Ultraleap EULA status"
  EULA_CHECKED=1
  EULA_BIN="$SDK_ROOT/usr/bin/leapd"
  EULA_CTL="$SDK_ROOT/usr/bin/leapctl"
  EULA_LOG="$DATA/install-leapd.log"
  EULA_LIBDIR="$(dirname "$LIB")"
  EULA_SERVICE_PID=""
  if pgrep -f "^$EULA_BIN$" >/dev/null 2>&1; then
    echo "    Tracker already running; using it."
  else
    LD_LIBRARY_PATH="$EULA_LIBDIR" LIBTRACK_EULA_ALWAYS_ACCEPTED=true \
      LIBTRACK_LDAT_DIR="$SDK_ROOT/usr/share/ultraleap" \
      "$EULA_BIN" > "$EULA_LOG" 2>&1 &
    EULA_SERVICE_PID=$!
    i=0
    while [ "$i" -lt 30 ]; do
      if grep -q 'Server Listening Settings' "$EULA_LOG" 2>/dev/null; then break; fi
      sleep 0.25
      i=$((i + 1))
    done
  fi
  if [ "$ACCEPT_EULA" -eq 1 ]; then
    EULA_OUT="$(LD_LIBRARY_PATH="$EULA_LIBDIR" "$EULA_CTL" eula -y 2>&1 || true)"
  else
    # 'q' exits the interactive viewer without accepting anything.
    EULA_OUT="$(printf 'q\n' | LD_LIBRARY_PATH="$EULA_LIBDIR" "$EULA_CTL" eula 2>&1 || true)"
  fi
  echo "$EULA_OUT" | tail -3
  if [ -n "$EULA_SERVICE_PID" ]; then
    kill "$EULA_SERVICE_PID" 2>/dev/null || true
    wait "$EULA_SERVICE_PID" 2>/dev/null || true
  fi
  if echo "$EULA_OUT" | grep -qiE 'Accepted SDK agreement|Licenses accepted already'; then
    echo "    EULA accepted."
  elif [ "$ACCEPT_EULA" -eq 0 ]; then
    echo "    EULA not accepted. Read https://www.ultraleap.com/legal-documents/" >&2
    echo "    and re-run with --accept-eula to enable hand tracking." >&2
  else
    echo "    Warning: could not confirm EULA acceptance; run '$EULA_CTL eula -y' later." >&2
  fi
else
  echo "==> --skip-tracker: locating existing LeapC SDK"
  HEADER="$(find "$SDK_ROOT" -name 'LeapC.h' -print -quit 2>/dev/null || true)"
  LIB="$(find "$SDK_ROOT" -type f -path '*/ultraleap-hand-tracking-service/libLeapC.so*' -print -quit 2>/dev/null || true)"
  [ -n "$LIB" ] || LIB="$(find "$SDK_ROOT" -name 'libLeapC.so.5' -print -quit 2>/dev/null || true)"
  [ -n "$LIB" ] || LIB="$(find "$SDK_ROOT" -name 'libLeapC.so.6' -print -quit 2>/dev/null || true)"
  [ -n "$LIB" ] || LIB="$(find "$SDK_ROOT" -name 'libLeapC.so' -print -quit 2>/dev/null || true)"
  [ -n "$HEADER" ] && [ -n "$LIB" ] || { echo "Existing SDK not found under $SDK_ROOT" >&2; exit 1; }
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

# leap/__init__.py expects libLeapC.so.5 to exist; Hyperion ships .6.
CFI="$REPO/vendor/leapc-python-bindings/leapc-cffi/src/leapc_cffi"
[ -e "$CFI/libLeapC.so.5" ] || ln -s libLeapC.so "$CFI/libLeapC.so.5"

BIN="$SDK_ROOT/usr/bin/leapd"

if [ "$WITH_USER_UNIT" -eq 1 ]; then
  echo "==> Writing optional user systemd unit"
  mkdir -p "$CONFIG_DIR/systemd/user"
  {
    echo '[Unit]'
    echo 'Description=Ultraleap tracker for leap2midi'
    echo ''
    echo '[Service]'
    echo 'Type=simple'
    echo "Environment=\"LD_LIBRARY_PATH=$(dirname "$LIB")\""
    echo 'Environment="LIBTRACK_EULA_ALWAYS_ACCEPTED=true"'
    echo 'Environment="LIBTRACK_DISABLE_CRASH_REPORTING=1"'
    echo "Environment=\"LIBTRACK_LDAT_DIR=$SDK_ROOT/usr/share/ultraleap\""
    echo "ExecStart=\"$BIN\""
    echo 'Restart=on-failure'
    echo ''
    echo '[Install]'
    echo 'WantedBy=default.target'
  } > "$CONFIG_DIR/systemd/user/leap2midi-tracker.service"
fi

echo "==> Creating launcher in ~/.local/bin"
SITE="$("$VENV/bin/python" -c 'import site; print(site.getsitepackages()[0])')"
LIBDIR="$(dirname "$LIB")"
LOG="$DATA/leapd.log"
mkdir -p "$HOME/.local/bin"
LAUNCHER="$HOME/.local/bin/leap2midi"
{
  echo '#!/usr/bin/env bash'
  echo 'set -e'
  echo "export LEAPSDK_INSTALL_LOCATION=\"$SITE\""
  echo "export LD_LIBRARY_PATH=\"$LIBDIR\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}\""
  echo 'export LIBTRACK_EULA_ALWAYS_ACCEPTED=true'
  echo 'export LIBTRACK_DISABLE_CRASH_REPORTING=1'
  echo "export LIBTRACK_LDAT_DIR=\"$SDK_ROOT/usr/share/ultraleap\""
  echo "BIN=\"$BIN\""
  echo "LOG=\"$LOG\""
  echo 'SKIP=0'
  echo 'for arg in "$@"; do'
  echo '  case "$arg" in --list-ports|--list-signals|-h|--help) SKIP=1 ;; esac'
  echo 'done'
  echo 'if [ "$SKIP" -eq 0 ] && ! pgrep -f "^$BIN$" >/dev/null 2>&1; then'
  echo '  "$BIN" >"$LOG" 2>&1 &'
  echo '  sleep 1'
  echo 'fi'
  echo "\"$VENV/bin/python\" -m leap2midi \"\$@\""
} > "$LAUNCHER"
chmod +x "$LAUNCHER"

if [ "$PRUNE_CACHE" -eq 1 ]; then
  echo "==> Pruning cached .deb files (checksums kept)"
  find "$CACHE" -maxdepth 1 -type f -name '*.deb' -delete 2>/dev/null || true
fi

echo
echo "Done. Next, run this once in a terminal (needs root):"
echo "  sudo $REPO/install-udev.sh"
echo "Then verify with:"
echo "  $LAUNCHER --debug"
if [ "$EULA_CHECKED" -eq 1 ] && ! echo "${EULA_OUT:-}" | grep -qiE 'Accepted SDK agreement|Licenses accepted already'; then
  echo
  echo "EULA is not accepted yet; re-run with --accept-eula after reviewing it."
fi
