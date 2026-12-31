#!/bin/sh
# Builds PuckOS, and tries it. Everything it makes goes into build/ (or $PUCKOS_BUILD).
#
#   ./build.sh test     its own tests, with every check the compiler has
#   ./build.sh pictures all its screens, as pictures, in build/pictures
#   ./build.sh web      the same program for a browser: build/web, to be opened through any web server
#   ./build.sh linux    for the Linux this is built on: build/puckos
#   ./build.sh arm      for an instrument with an ARMv7-A + NEON processor (e.g. a Cortex-A8) and any Linux, however old: build/arm/puckos, one file
#
# For a browser or an ARM it needs one more tool, a C compiler that knows other processors:
#   uv tool install ziglang     (or: ZIG="python -m ziglang" ./build.sh web)
set -eu
cd "$(dirname "$0")"
out="${PUCKOS_BUILD:-build}"
mkdir -p "$out"
at_once="$(nproc)"
[ "$at_once" -le 12 ] || at_once=12       # (they are small: a laptop stays usable)

strict="-std=c11 -Wall -Wextra -Wshadow"
checked="$strict -g -O2 -fsanitize=address,undefined -fno-sanitize-recover=undefined"
cc="${CC:-gcc}"
core="pk hash json profile protocol engine guard thermal files settings library own scpi clock machine"
draw="gfx font_data look ui_parts ui os png link touch tells"
zig="${ZIG:-python-zig}"

# objects WHERE FLAGS FILE...: src/FILE.c to WHERE/FILE.o, the ones that are older than what they are made of
objects() {
    where="$1"; flags="$2"; shift 2
    mkdir -p "$where"
    for f in "$@"; do
        if [ ! -e "$where/$f.o" ] || [ -n "$(find src build.sh -newer "$where/$f.o" \( -name '*.h' -o -name "$f.c" -o -name build.sh \) | head -n 1)" ]; then echo "$f"; fi
    done | xargs -r -P "$at_once" -I '{}' $cc $flags -c 'src/{}.c' -o "$where/{}.o"
}

case "${1:-test}" in
test)
    objects "$out/checked" "$checked" $core $draw files_disk
    ls tests/test_*.c | sed 's/.*\/\(.*\)\.c/\1/' | xargs -P "$at_once" -I '{}' sh -c "$cc $checked 'tests/{}.c' '$out'/checked/*.o -lm -o '$out/{}'"
    disk="$out/disk"
    mkdir -p "$disk"
    { ls tests/test_*.c | sed 's/.*\/\(.*\)\.c/\1/'; for i in 0 1 2 3 4 5 6 7 8 9 10 11 12 13; do echo "test_ui $i"; done; for i in 1 2 3 4 5 6; do echo "test_scpi $i"; done; for i in 1 2 3 4; do echo "test_link $i"; done; } |
        PK_TEST_DISK="$disk" OUT="$out" xargs -P "$at_once" -I '{}' sh -c '
            said="$OUT/$(echo "{}" | tr " " -).said"
            if "$OUT/"{} >"$said" 2>&1; then tail -n 1 "$said"; else cat "$said"; exit 1; fi'
    ;;
pictures)
    objects "$out/checked" "$checked" $core $draw files_disk
    mkdir -p "$out/pictures"
    $cc $checked tests/pictures.c "$out"/checked/*.o -lm -o "$out/pictures.run"
    "$out/pictures.run" "$out/pictures"
    ;;
web)
    mkdir -p "$out/web"
    $zig cc -target wasm32-wasi -mexec-model=reactor $strict -Os -flto -Wl,--strip-all platform/web.c \
        $(for f in $core $draw; do echo "src/$f.c"; done) -lm -o "$out/web/puckos.wasm"
    cp web/index.html "$out/web/"
    ls -l "$out/web"
    ;;
linux)
    objects "$out/plain" "$strict -O2" $core $draw files_disk
    $cc $strict -O2 platform/linux/*.c "$out"/plain/*.o -lm -o "$out/puckos"
    ls -l "$out/puckos"
    ;;
arm)                                                       # ARMv7-A with NEON, like the SimpliAmp's Cortex-A8 (an i.MX, kernel of 2010: nothing of its own is used). ARMv5/ARMv6 (arm926/arm1136) fault with "Illegal instruction". CPU= overrides, but must keep NEON
    mkdir -p "$out/arm"
    $zig cc -target arm-linux-musleabihf -mcpu=${CPU:-cortex_a8} $strict -Os -static -s platform/linux/*.c \
        $(for f in $core $draw files_disk; do echo "src/$f.c"; done) -lm -o "$out/arm/puckos"
    ls -l "$out/arm/puckos"
    ;;
*) sed -n '2,13p' "$0"; exit 2 ;;
esac
