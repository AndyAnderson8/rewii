#!/bin/bash
# Checks ReWii Sync's C code. CI runs it; run it before committing:
#
#   sync/tools/lint.sh         check
#   sync/tools/lint.sh --fix   format the code first (clang-format), then check
#
# What it checks, each as an error:
#   - formatting, in the style of sync/.clang-format (clang-format)
#   - GCC's warnings, with more than the build uses, and its static analyser (-fanalyzer)
#   - clang-tidy, with the checks in sync/.clang-tidy (bugs, security, the analyser)
#   - cppcheck
#
# It needs devkitPPC, for the Wii's compiler and libogc's headers. Without it, it runs
# itself in the devkitPPC Docker image, as CI does. The clang tools come from PyPI at the
# versions below (through uv), so every machine formats the same way.
set -euo pipefail

CLANG_FORMAT=20.1.8
CLANG_TIDY=20.1.0
IMAGE=${SYNC_IMAGE:-devkitpro/devkitppc:latest}

sync_dir=$(cd "$(dirname "$0")/.." && pwd)
if [ ! -d /opt/devkitpro/libogc ]; then
    uv=$(command -v uv) || { echo "lint.sh needs uv (https://docs.astral.sh/uv/)" >&2; exit 2; }
    mkdir -p "${XDG_CACHE_HOME:-$HOME/.cache}/uv"
    exec docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -e UV_CACHE_DIR=/uv-cache \
        -v "${XDG_CACHE_HOME:-$HOME/.cache}/uv:/uv-cache" -v "$uv:/usr/local/bin/uv:ro" \
        -v "$sync_dir:/src" -w /src "$IMAGE" tools/lint.sh "$@"
fi
cd "$sync_dir"

# the code written by hand (assets.c and assets.h are made by tools/mkassets.py)
sources=(source/main.c source/gfx.c source/ui.c source/wad.c source/saves.c source/titles.c source/wiiinfo.c
    source/parse.c source/usb.c source/sha1.c)
headers=(source/gfx.h source/ui.h source/wad.h source/saves.h source/titles.h source/wiiinfo.h
    source/parse.h source/usb.h source/sha1.h)
tests=(tests/parse_test.c)  # built on a computer by tests/test_sync_parse.py; only formatted here
ogc=/opt/devkitpro/libogc/include
target=(-DGEKKO -DHW_RVL -I"$ogc" -I"$ogc/ogc")
failed=0
step() { printf '\n== %s\n' "$1"; }

step "clang-format $CLANG_FORMAT"
if [ "${1:-}" = "--fix" ]; then
    uv tool run -q --from "clang-format==$CLANG_FORMAT" clang-format -i "${sources[@]}" "${headers[@]}" "${tests[@]}"
fi
uv tool run -q --from "clang-format==$CLANG_FORMAT" clang-format --dry-run --Werror "${sources[@]}" "${headers[@]}" "${tests[@]}" ||
    { failed=1; echo "Not formatted: run sync/tools/lint.sh --fix"; }

step "GCC warnings and -fanalyzer"
export PATH=/opt/devkitpro/devkitPPC/bin:$PATH
warnings=(-Wall -Wextra -Wno-unused-parameter -Wshadow -Wformat=2 -Wnull-dereference -Wmissing-prototypes
    -Wmissing-declarations -Wvla -Wpointer-arith -Wwrite-strings -Wduplicated-cond
    -Wduplicated-branches -Wlogical-op -Wjump-misses-init -Wimplicit-fallthrough -Walloca -Wredundant-decls
    -Wold-style-definition -fanalyzer -Werror)
for f in "${sources[@]}"; do
    powerpc-eabi-gcc -std=gnu11 -O2 -mrvl -mcpu=750 -meabi -mhard-float "${target[@]}" "${warnings[@]}" \
        -c "$f" -o /dev/null || failed=1
done

step "clang-tidy $CLANG_TIDY"
libc=/opt/devkitpro/devkitPPC/powerpc-eabi/include
uv tool run -q --from "clang-tidy==$CLANG_TIDY" clang-tidy --quiet "${sources[@]}" -- --target=powerpc-none-eabi \
    -std=gnu11 -isystem "$libc" "${target[@]}" || failed=1

step "cppcheck"
cppcheck --enable=warning,performance,portability --inconclusive --std=c11 --error-exitcode=1 -q \
    --suppress=missingIncludeSystem --suppress=invalidPrintfArgType_uint "${target[@]}" "${sources[@]}" ||
    failed=1

if [ "$failed" = 0 ]; then echo $'\nAll checks passed.'; else echo $'\nSome checks failed.'; fi
exit "$failed"
