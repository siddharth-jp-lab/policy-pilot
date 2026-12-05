#!/usr/bin/env bash
# Download the prebuilt LightRAG index (built from the 364-document corpus,
# before any change release) into var/lightrag. Saves ~1 h of OpenAI calls.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
URL="${INDEX_URL:-}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if [ -n "$URL" ]; then
  curl -fL "$URL" -o "$TMP/index.tar.gz"
elif command -v gh >/dev/null 2>&1; then
  gh release download index-v1 --pattern 'lightrag-index.tar.gz' --dir "$TMP"
  mv "$TMP/lightrag-index.tar.gz" "$TMP/index.tar.gz"
else
  echo "set INDEX_URL to the lightrag-index.tar.gz release asset URL" >&2
  exit 1
fi
mkdir -p "$ROOT/var"
tar -xzf "$TMP/index.tar.gz" -C "$ROOT/var"
echo "LightRAG index installed in $ROOT/var/lightrag"
