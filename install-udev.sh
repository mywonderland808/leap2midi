#!/usr/bin/env bash
# One-time root step: allow the current user to access the Leap Motion Controller.
# Run this from a terminal:  sudo ./install-udev.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RULE="/etc/udev/rules.d/99-leap2midi.rules"
DRY=0

usage() {
  echo "Usage: sudo $0 [--dry-run]"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  echo "This script must be run as root: sudo $0" >&2
  exit 1
fi

# Use the first group that actually exists; many distros have no 'plugdev'.
GROUP=""
for candidate in video plugdev input; do
  if getent group "$candidate" >/dev/null 2>&1; then
    GROUP="$candidate"
    break
  fi
done

GROUP_RULE=""
if [ -n "$GROUP" ]; then
  GROUP_RULE=", GROUP=\"$GROUP\", MODE=\"0664\""
fi

TMP="$(mktemp "${TMPDIR:-/tmp}/leap2midi-udev.XXXXXX")"
trap 'rm -f "$TMP"' EXIT
awk -v rule="$GROUP_RULE" '{ gsub(/@GROUP_RULE@/, rule); print }' \
  "$REPO/udev/99-leap2midi.rules" > "$TMP"

echo "==> Installing udev rule (group: ${GROUP:-none, uaccess only})"
if [ "$DRY" -eq 1 ]; then
  echo "WOULD install the following rule to $RULE:"
  cat "$TMP"
  exit 0
fi
install -m 0644 "$TMP" "$RULE"
udevadm control --reload-rules
udevadm trigger --subsystem-match=usb --action=add
echo "Done. If the device was already plugged in, unplug/replug it or log out and back in."
