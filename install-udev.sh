#!/usr/bin/env bash
# One-time root step: allow the current user to access the Leap Motion Controller.
# Run this from a terminal:  sudo ./install-udev.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "$(id -u)" -ne 0 ]; then
  echo "This script must be run as root: sudo $0" >&2
  exit 1
fi

echo "==> Installing corrected udev rule for f182:0003"
install -m 0644 "$REPO/udev/99-leap2midi.rules" /etc/udev/rules.d/99-leap2midi.rules
udevadm control --reload-rules
udevadm trigger --subsystem-match=usb --action=add
echo "Done. If the device was already plugged in, unplug/replug it or log out and back in."
