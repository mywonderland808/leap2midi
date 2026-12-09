#!/usr/bin/env bash
# Root-only companion to uninstall.sh: remove the udev rule.
# Run from a terminal: sudo ./uninstall-udev.sh [--dry-run] [--yes]
set -euo pipefail

RULE="/etc/udev/rules.d/99-leap2midi.rules"
DRY=0
YES=0

usage() {
  echo "Usage: sudo $0 [--dry-run] [--yes]"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1; shift ;;
    --yes) YES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  echo "This script must be run as root: sudo $0" >&2
  exit 1
fi

if [ ! -f "$RULE" ]; then
  echo "No udev rule at $RULE; nothing to do."
  exit 0
fi

if [ "$DRY" -eq 0 ] && [ "$YES" -eq 0 ]; then
  read -r -p "Remove $RULE? [y/N] " answer
  case "$answer" in
    y|Y|yes|YES) ;;
    *) echo "Aborted."; exit 0 ;;
  esac
fi

if [ "$DRY" -eq 1 ]; then
  echo "WOULD remove $RULE and reload udev"
  exit 0
fi

rm -f -- "$RULE"
udevadm control --reload-rules
udevadm trigger --subsystem-match=usb --action=add
echo "Removed $RULE and reloaded udev."
