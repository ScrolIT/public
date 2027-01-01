#!/usr/bin/env bash
# For running pytest from VS Code only (Testing panel and play buttons); it has no
# effect on pytest run from a terminal or in CI.
#
# Points the root .vscode/settings.json at one project: sets
# python.defaultInterpreterPath and python.testing.cwd.
#
# Usage: scripts/set-vscode-pytest-target.sh <path-from-repo-root>
#   scripts/set-vscode-pytest-target.sh storer
#   scripts/set-vscode-pytest-target.sh summary-pipeline/poller
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
settings="$root/.vscode/settings.json"

if [ $# -ne 1 ]; then
  echo "usage: ${0##*/} <path-from-repo-root>" >&2
  exit 2
fi

target="${1%/}"

[ -d "$root/$target" ] || { echo "no such directory: $target" >&2; exit 1; }
[ -x "$root/$target/.venv/bin/python" ] || { echo "no virtualenv at $target/.venv" >&2; exit 1; }
[ -f "$settings" ] || { echo "missing $settings" >&2; exit 1; }

# -i.bak (attached suffix) works with both GNU and BSD/macOS sed.
sed -i.bak -E \
  -e "s#(\"python\.defaultInterpreterPath\": \"\\$\{workspaceFolder\}/)[^\"]*(/\.venv/bin/python\")#\1${target}\2#" \
  -e "s#(\"python\.testing\.cwd\": \"\\$\{workspaceFolder\}/)[^\"]*(\")#\1${target}\2#" \
  "$settings"
rm -f "$settings.bak"

grep -E 'defaultInterpreterPath|testing\.cwd' "$settings"
echo "-> $target. Run 'Developer: Reload Window' in VS Code."
