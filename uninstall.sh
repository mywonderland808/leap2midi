#!/usr/bin/env bash
# Remove the user-local leap2midi installation. Does not delete this repo.
# Run --dry-run first to preview exactly what would be removed.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/leap2midi"
XDG_DATA="${XDG_DATA_HOME:-$HOME/.local/share}/ultraleap"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/leap2midi"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}"
KEEP_CONFIG=0
CACHE_ONLY=0
YES=0
DRY=0

usage() {
  echo "Usage: $0 [--dry-run] [--yes] [--keep-config] [--cache-only]"
  echo
  echo "  --dry-run     print what would be removed, change nothing"
  echo "  --yes         skip the confirmation prompt"
  echo "  --keep-config keep \$XDG_CONFIG_HOME/leap2midi/config.toml"
  echo "  --cache-only  only prune cached .debs (checksums kept); leave install intact"
  echo
  echo "The udev rule needs a separate root step: sudo ./uninstall-udev.sh"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1; shift ;;
    --yes) YES=1; shift ;;
    --keep-config) KEEP_CONFIG=1; shift ;;
    --cache-only) CACHE_ONLY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [ "$CACHE_ONLY" -eq 1 ]; then
  echo "leap2midi cache prune"
  echo "  cache: $CACHE"
  if [ "$DRY" -eq 1 ]; then
    echo "WOULD remove cached .deb files in $CACHE (checksums kept)"
    echo "Dry run complete; nothing was changed."
    exit 0
  fi
  if [ "$YES" -eq 0 ]; then
    read -r -p "Remove cached .debs? [y/N] " answer
    case "$answer" in
      y|Y|yes|YES) ;;
      *) echo "Aborted."; exit 0 ;;
    esac
  fi
  find "$CACHE" -maxdepth 1 -type f -name '*.deb' -delete 2>/dev/null || true
  echo "Pruned cached .debs; checksums kept. The rest of the install was untouched."
  exit 0
fi

echo "leap2midi uninstall"
echo "  repo:        $REPO"
echo "  tracker:     $DATA"
echo "  vendor cfg:  $XDG_DATA"
echo "  launcher:    $HOME/.local/bin/leap2midi"
echo "  cache:       $CACHE"
echo "  app config:  $CONFIG_DIR/leap2midi $([ "$KEEP_CONFIG" -eq 1 ] && echo '(kept)' || echo '(removed)')"

if [ "$DRY" -eq 0 ] && [ "$YES" -eq 0 ]; then
  read -r -p "Remove these files? [y/N] " answer
  case "$answer" in
    y|Y|yes|YES) ;;
    *) echo "Aborted."; exit 0 ;;
  esac
fi

remove_path() {
  local p
  for p in "$@"; do
    if [ -e "$p" ] || [ -L "$p" ]; then
      if [ "$DRY" -eq 1 ]; then
        echo "WOULD rm -rf $p"
      else
        rm -rf -- "$p"
        echo "removed $p"
      fi
    fi
  done
}

# Stop the daemon through its own CLI (verifies the PID before killing).
LAUNCHER="$HOME/.local/bin/leap2midi"
BIN="$DATA/ultraleap/usr/bin/leapd"
if [ -x "$LAUNCHER" ] && "$LAUNCHER" status 2>/dev/null | grep -q 'RUNNING'; then
  if [ "$DRY" -eq 1 ]; then
    echo "WOULD stop tracker via: $LAUNCHER stop"
  else
    "$LAUNCHER" stop || true
    echo "stopped tracker"
  fi
elif pgrep -f "^$BIN$" >/dev/null 2>&1; then
  if [ "$DRY" -eq 1 ]; then
    echo "WOULD stop running tracker: $BIN"
  else
    pkill -f "$BIN" || true
    echo "stopped tracker"
  fi
fi

# Disable and remove the optional user unit if it exists.
UNIT="$CONFIG_DIR/systemd/user/leap2midi-tracker.service"
if [ -f "$UNIT" ]; then
  if [ "$DRY" -eq 1 ]; then
    echo "WOULD disable systemd --user leap2midi-tracker.service"
  else
    systemctl --user disable --now leap2midi-tracker.service >/dev/null 2>&1 || true
    echo "disabled user unit"
  fi
  remove_path "$UNIT"
  if [ "$DRY" -eq 0 ]; then systemctl --user daemon-reload || true; fi
fi

remove_path \
  "$HOME/.local/bin/leap2midi" \
  "$DATA" \
  "$XDG_DATA" \
  "$HOME/.config/ultraleap" \
  "$CACHE"

if [ "$KEEP_CONFIG" -eq 0 ]; then
  remove_path "$CONFIG_DIR/leap2midi"
fi

# Generated build artifacts inside the repo (source files are untouched).
remove_path \
  "$REPO/.venv" \
  "$REPO/leap2midi.egg-info" \
  "$REPO/leap2midi/__pycache__" \
  "$REPO/tests/__pycache__" \
  "$REPO/vendor/leapc-python-bindings/leapc-cffi/dist" \
  "$REPO/vendor/leapc-python-bindings/leapc-cffi/build" \
  "$REPO/vendor/leapc-python-bindings/leapc-cffi/src/leapc_cffi.egg-info" \
  "$REPO/vendor/leapc-python-bindings/leapc-python-api/src/leap.egg-info" \
  "$REPO/vendor/leapc-python-bindings/leapc-cffi/src/leapc_cffi/LeapC.h" \
  "$REPO/vendor/leapc-python-bindings/leapc-cffi/src/leapc_cffi/libLeapC.so" \
  "$REPO/vendor/leapc-python-bindings/leapc-cffi/src/leapc_cffi/libLeapC.so.5"

if [ "$DRY" -eq 1 ]; then
  echo "WOULD remove __pycache__ dirs and _leapc_cffi*.so files under $REPO"
else
  find "$REPO" -type d -name __pycache__ -prune -exec rm -rf -- {} + 2>/dev/null || true
  find "$REPO" -type f -name '_leapc_cffi*.so' -delete 2>/dev/null || true
fi

if [ -f /etc/udev/rules.d/99-leap2midi.rules ]; then
  echo
  echo "Root step still needed: sudo $REPO/uninstall-udev.sh"
fi

if [ "$DRY" -eq 1 ]; then
  echo "Dry run complete; nothing was changed."
else
  echo "Uninstall complete. The repository itself was left in place."
fi
