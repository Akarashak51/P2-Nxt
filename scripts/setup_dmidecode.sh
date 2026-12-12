#!/usr/bin/env bash
# Lets your user run exactly one command as root: `dmidecode -t memory`.
# Nothing else is granted. Undo with: sudo ./scripts/setup_dmidecode.sh --remove
set -euo pipefail

RULE_FILE=/etc/sudoers.d/hwqa-dmidecode

[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo $0" >&2; exit 1; }

if [[ "${1:-}" == "--remove" ]]; then
  rm -f "$RULE_FILE"
  echo "Removed $RULE_FILE"
  exit 0
fi

user="${SUDO_USER:-}"
if [[ -z "$user" || "$user" == root || ! "$user" =~ ^[A-Za-z_][A-Za-z0-9_.-]*$ ]]; then
  echo "Run this with sudo from your normal (non-root) account." >&2
  exit 1
fi

binary=""
for candidate in /usr/sbin/dmidecode /usr/bin/dmidecode /sbin/dmidecode /bin/dmidecode; do
  [[ -x "$candidate" ]] && { binary="$candidate"; break; }
done
[[ -n "$binary" ]] || { echo "Install dmidecode first (apt/dnf/pacman install dmidecode)." >&2; exit 1; }
command -v visudo >/dev/null || { echo "sudo/visudo is required." >&2; exit 1; }

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
echo "$user ALL=(root) NOPASSWD: $binary -t memory" > "$tmp"
visudo -cf "$tmp" >/dev/null   # never install a rule that could break sudo
install -m 0440 -o root -g root "$tmp" "$RULE_FILE"
echo "Done: $user may now run '$binary -t memory' without a password."
