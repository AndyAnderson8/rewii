#!/usr/bin/env bash
# Download the source code of the GPL programs ReWii ships (see NOTICE.md) into a folder,
# and check each archive against a pinned SHA-256. The release workflow attaches these
# archives to every GitHub release, next to the apps.
#
#   tools/third_party_sources.sh OUT_DIR
#
# Each archive is the author's own upload to the Configurable USB Loader project on
# Google Code, now kept by Google's read-only Google Code Archive. A copy in the
# Wayback Machine is tried when that fails. Nothing is used unless its hash matches.
set -euo pipefail

out="${1:?usage: $0 OUT_DIR}"
mkdir -p "$out"

GCODE="https://storage.googleapis.com/google-code-archive-downloads/v2/code.google.com/cfg-loader"
WAYBACK="https://web.archive.org/web/2015id_/https://cfg-loader.googlecode.com/files"

# name in the release | file name upstream | SHA-256
SOURCES=(
  "cfg-loader-v55-src.zip|cfg55-src.zip|8299cfdb46897bce8411c38be6cba1db0df43a5db5ce8709a3859b38f12607f6"
  "cfg-loader-dip-plugin-v55b2-src.zip|dip-plugin-cfg55b2.zip|d995fd7cc0ae2b85068510704b7053e3911c18e397acce40f125506c52bce8d4"
)

sha256() {
  if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

for entry in "${SOURCES[@]}"; do
  IFS='|' read -r name file want <<<"$entry"
  dest="$out/$name"
  ok=""
  for url in "$GCODE/$file" "$WAYBACK/$file"; do
    if curl -fsSL --retry 3 --max-time 300 -o "$dest.part" "$url" && [ "$(sha256 "$dest.part")" = "$want" ]; then
      mv "$dest.part" "$dest"
      ok=1
      echo "$name: $url"
      break
    fi
    echo "::warning::$file from $url failed or has the wrong SHA-256" >&2
  done
  rm -f "$dest.part"
  if [ -z "$ok" ]; then
    echo "::error::could not get $file with SHA-256 $want" >&2
    exit 1
  fi
done
