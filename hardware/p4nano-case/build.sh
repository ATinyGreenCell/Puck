#!/usr/bin/env bash
# build.sh - build, check and (with --slice) slice the ESP32-P4-NANO case.
#
#   ./build.sh                 cases, STLs, mesh checks, views
#   ./build.sh --slice [-p P]  ...and slice part P (print = the base, the default; lid_print = the lid) for the MK4 in
#                              black PETG, no brim
#
# Slicing: with PUCK_SLICER_LIB set to a slicer library of your own (one that sets PRUSA, the MK4_* profile names and
# BLACK_PETG, and defines prusa, check_vendor, check_mk4, add_thumbnails, record_slice and meta -- as the one this case
# was first sliced with, which also pins the profiles and keeps a print ledger), that; without it, PrusaSlicer's own
# Prusa MK4 Input Shaper profiles from its default data folder, 0.20 SPEED, Generic PETG at 235 C, solid.
# NO BRIM: this is a fit part (the board's edges and the lid's lap sit on its outside edges).
# Ask before starting a print: someone has to see the bed is clear (or let Puck ask: README.md).
set -euo pipefail
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd); cd "$here"
T="$here/tools"
slice=0; part=print; defs=()
while [ $# -gt 0 ]; do case $1 in
  --slice) slice=1; shift ;;
  -p) part=$2; shift 2 ;;
  -D) defs+=(-D "$2"); shift 2 ;;
  *) echo "unknown argument: $1"; exit 1 ;; esac; done
if [ -n "${PUCK_SLICER_LIB:-}" ]; then
  . "$PUCK_SLICER_LIB"
else
  OPENSCAD=${OPENSCAD:-$(command -v openscad || echo openscad)}
  if command -v prusa-slicer > /dev/null; then PRUSA=(prusa-slicer); else PRUSA=(flatpak run com.prusa3d.PrusaSlicer); fi
  MK4_PRINTER=${PUCK_PRINTER_PROFILE:-"Original Prusa MK4 Input Shaper 0.4 nozzle"}   # (another printer: its preset names)
  MK4_PRINT=${PUCK_PRINT_PROFILE:-"0.20mm SPEED @MK4IS 0.4"}
  MK4_PETG="Generic PETG @PGIS"
  BLACK_PETG="$here/print/.petg.ini"
  SLICE_LOG=print/slice.log
  prusa() {   # out args...: PrusaSlicer's Flatpak returns before it has written its output, so wait for it
    local out=$1 t=0 pat; shift
    pat=$(printf '%s' "$out" | sed 's/[][\\.*^$+?(){}|]/\\&/g')
    "${PRUSA[@]}" "$@" >> "$SLICE_LOG" 2>&1 || true
    sleep 1
    while pgrep -f -- "$pat" > /dev/null; do sleep 1; t=$((t + 1)); [ "$t" -lt 1800 ] || return 1; done
    [ -s "$out" ]
  }
  meta() { strings "$1" | grep -m1 -o "$2=.*" | cut -d= -f2- || true; }
  check_vendor() { :; }
  check_mk4() {   # (PrusaSlicer's own profiles may resolve to the MK4S: any MK4 is fine here, and said)
    local m; m=$(meta "$1" printer_model)
    case $m in MK4|MK4IS|MK4S) echo "   sliced for the $m: check that it is yours" ;;
      *) echo "!! $(basename "$1") was sliced for '$m', not an MK4: set PUCK_PRINTER_PROFILE and PUCK_PRINT_PROFILE" >&2; return 1 ;; esac
  }
  add_thumbnails() { :; }
  record_slice() { :; }
fi
mkdir -p stl render print/logs
[ -n "${PUCK_SLICER_LIB:-}" ] || printf 'temperature = 235\nfirst_layer_temperature = 240\nfill_density = 100%%\nfill_pattern = rectilinear\n' > "$BLACK_PETG"

render() {   # part, out-file [extra args]: fails on ANY warning - a misspelt variable is only a warning
  local p=$1 out=$2 log; shift 2
  log=$("$OPENSCAD" --backend=manifold "${defs[@]}" -D "part=\"$p\"" "$@" -o "$out" p4nano_case.scad 2>&1) \
    || { echo "!! $p did not build:"; grep -E 'ERROR|assert' <<< "$log" | head -3; exit 1; }
  if grep -qE '^(WARNING|ERROR)' <<< "$log"; then echo "!! $p: $(grep -m1 -E '^(WARNING|ERROR)' <<< "$log")"; exit 1; fi
  grep -o 'ECHO: "PART[^"]*' <<< "$log" | sed 's/^ECHO: "/   /' | sort -u || true
}

echo "== cases"
python3 "$T/scad_check.py" --cases cases.tsv -j 6 | tail -1 | sed 's/^/   /'
python3 "$T/scad_check.py" --cases cases.tsv -j 6 > /dev/null || { echo "!! a case failed: python3 tools/scad_check.py --cases cases.tsv"; exit 1; }

echo "== parts"
for p in base lid; do
  render "$p" "stl/p4nano_case_$p.stl"
  python3 "$T/stl_info.py" "stl/p4nano_case_$p.stl" | grep -o '"pieces": [0-9]*, "volume": [0-9.]*, "size": [^]]*]' | sed "s/^/   $p: /"
done
render print stl/p4nano_case_print.stl
render lid_print stl/p4nano_case_lid_print.stl
python3 "$T/overhangs.py" stl/p4nano_case_print.stl stl/p4nano_case_lid_print.stl | sed 's/^/   /' \
  || { echo "!! something would print over air"; exit 1; }

echo "== views"
"$OPENSCAD" --backend=manifold -D 'part="base"' --camera=25,25,40,55,0,30,170 --imgsize=1000,800 \
  --colorscheme='Tomorrow Night' --autocenter --viewall -o render/base.png p4nano_case.scad > /dev/null 2>&1 || echo "   (no base png)"
"$OPENSCAD" --backend=manifold -D 'part="assembly"' --camera=25,-40,60,25,25,8 --projection=p --imgsize=1000,800 \
  --colorscheme='Tomorrow Night' --autocenter --viewall -o render/assembly.png p4nano_case.scad > /dev/null 2>&1 || echo "   (no assembly png)"
echo "   render/base.png render/assembly.png"

[ $slice = 1 ] || exit 0
check_vendor
job="p4nano_case_${part}_black"
[ "$part" = print ] && job=p4nano_case_base_black
[ "$part" = lid_print ] && job=p4nano_case_lid_black
stl="$here/stl/p4nano_case_$part.stl"
[ -s "$stl" ] || render "$part" "$stl"
PRESETS=(--printer-profile "$MK4_PRINTER" --print-profile "$MK4_PRINT" --material-profile "$MK4_PETG"
         --load "$BLACK_PETG" --brim-width 0 --center 125,105)
SLICE_LOG="print/logs/$job.log"; : > "$SLICE_LOG"
gcode="$here/print/$job.bgcode"
rm -f "$gcode"
prusa "$gcode" "${PRESETS[@]}" --export-gcode --binary-gcode --output "$gcode" "$stl" || { echo "!! slicing failed, see $SLICE_LOG"; exit 1; }
check_mk4 "$gcode" || exit 1
add_thumbnails "$gcode" "$stl"
record_slice "$gcode" "$stl" normal
echo "$job: $(meta "$gcode" 'estimated printing time (normal mode)'), $(meta "$gcode" 'filament used \[g\]') g -> print/$job.bgcode"
echo "sliced: ask before starting a print; someone has to see the bed is clear"
