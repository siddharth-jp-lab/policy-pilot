#!/usr/bin/env bash
# Download the prebuilt LightRAG index (built from the 364-document corpus,
# before any change release) into var/lightrag. Saves ~1 h of OpenAI calls.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
URL="${INDEX_URL:-https://github.com/siddharth-jp-lab/policy-pilot/releases/download/index-v1/lightrag-index.tar.gz}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "downloading $URL"
curl -fL "$URL" -o "$TMP/index.tar.gz"
mkdir -p "$ROOT/var"
tar -xzf "$TMP/index.tar.gz" -C "$ROOT/var"
echo "LightRAG index installed in $ROOT/var/lightrag"
