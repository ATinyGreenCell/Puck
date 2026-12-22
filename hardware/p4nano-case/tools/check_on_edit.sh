#!/usr/bin/env bash
# check_on_edit.sh - a Claude Code PostToolUse hook: after any edit to a .scad or cases.tsv in this folder, run the
# regression cases. Silent when they pass. When one fails it prints the failures and exits 2, which Claude Code
# feeds back to the model as a blocking error, so a broken model cannot slip through to a print unnoticed.
#
# Enable it per project in .claude/settings.json (see claude-hook.example.json beside this file).
set -uo pipefail
here=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
f=$(python3 -c 'import json, sys
d = json.load(sys.stdin)
print((d.get("tool_input") or {}).get("file_path") or (d.get("tool_response") or {}).get("filePath") or "")' 2>/dev/null)
case $f in "$here"/*) ;; *) exit 0 ;; esac
case $f in */stl/*|*/render/*|*/print/*) exit 0 ;; *.scad|*/cases.tsv) ;; *) exit 0 ;; esac
out=$(cd "$here" && python3 tools/scad_check.py --cases cases.tsv 2>&1) && exit 0
{ echo "model checks FAILED after editing ${f#"$here"/}:"
  grep -E '^FAIL' <<< "$out" | head -20
  echo "(full run: tools/scad_check.py --cases cases.tsv)"; } >&2
exit 2
