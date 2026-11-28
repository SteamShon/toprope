#!/usr/bin/env bash
# Fetch TLC's tla2tools.jar, pinned by version and sha256 (ADR-0043), to the path in $1.
#
# Upstream republishes a pre-release under the same tag, so its jar's hash changes without
# notice. The jar we verified is kept as an asset of this repository's release
# `tlc-<version>-<first 8 of sha256>` (made by the tlc-mirror workflow), and is read from there
# first. Upstream is the fallback, under the same hash. Either way only the pinned hash is used.
#
# Env: TLC_VERSION, TLC_SHA256; TLC_UPSTREAM_ONLY=1 skips the mirror (the mirror workflow).
set -euo pipefail
out="${1:?usage: fetch_tlc.sh OUT.jar}"
: "${TLC_VERSION:?set TLC_VERSION (e.g. v1.8.0)}" "${TLC_SHA256:?set TLC_SHA256}"
repo="${GITHUB_REPOSITORY:-SteamShon/toprope}"
mirror="https://github.com/$repo/releases/download/tlc-$TLC_VERSION-${TLC_SHA256:0:8}/tla2tools.jar"
upstream="https://github.com/tlaplus/tlaplus/releases/download/$TLC_VERSION/tla2tools.jar"
urls=("$mirror" "$upstream")
if [ "${TLC_UPSTREAM_ONLY:-}" = 1 ]; then urls=("$upstream"); fi

for url in "${urls[@]}"; do
  # A download sometimes returns a partial or wrong file: retry until the hash matches.
  for i in 1 2 3; do
    rc=0; curl -fsSL --retry 3 -o "$out" "$url" || rc=$?
    if [ "$rc" = 22 ]; then break; fi          # an HTTP error (e.g. 404, no mirror yet): next source
    if [ "$rc" = 0 ] && echo "$TLC_SHA256  $out" | sha256sum -c --quiet -; then
      echo "TLC $TLC_VERSION ($TLC_SHA256) from $url"
      exit 0
    fi
    sleep $((i * 5))
  done
  echo "no jar with sha256 $TLC_SHA256 at $url" >&2
done
rm -f "$out"
echo "TLC $TLC_VERSION with sha256 $TLC_SHA256 is not at the mirror or upstream." >&2
echo "Fix: if upstream republished the tag, check its new jar, then change TLC_SHA256 in" >&2
echo "tla.yml and human-request.yml and run the tlc-mirror workflow on develop." >&2
exit 1
