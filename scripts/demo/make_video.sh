#!/usr/bin/env bash
# Record the demo video from the real system: needs the server on :8000 with all releases
# applied (`uv run policy-pilot serve`), OPENAI_API_KEY with credits, Google Chrome, ffmpeg,
# and macOS `say` for the narration. Output: submission/demo/policypilot-demo.mp4 (subtitles
# burned in) and policypilot-demo.srt. Question narration is in narration.json: re-check it
# against the new answers after re-recording.
set -euo pipefail
cd "$(dirname "$0")/../.."
PW=(uv run --no-project --with playwright)
"${PW[@]}" playwright install ffmpeg >/dev/null
EVAL_RUN="${EVAL_RUN:-r3}" "${PW[@]}" python scripts/demo/build_cards.py
rm -rf var/demo/out
"${PW[@]}" python scripts/demo/record.py var/demo/out
uv run --no-project python scripts/demo/narrate.py var/demo/out  # chunked narration + caption timings
mkdir -p submission/demo
uv run --no-project python scripts/demo/assemble.py var/demo/out submission/demo/policypilot-demo.mp4
