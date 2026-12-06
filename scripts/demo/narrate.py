"""Synthesize the narration one caption chunk at a time, so subtitle timings are exact.

Usage: uv run python scripts/demo/narrate.py OUTDIR
Voice: OpenAI gpt-4o-mini-tts (TTS=openai, the default; needs OPENAI_API_KEY in .env, a few
cents for the whole video) or macOS `say` (TTS=say, free, robotic).
Writes OUTDIR/segNN.aiff (whole segment) and OUTDIR/captions.json
({segment: [[start_s, end_s, text], ...]}, times relative to the segment's narration start).
Card segments use the 'say' text in record.py; question segments use narration.json.
"""

import ast
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1])
TTS = os.environ.get("TTS", "openai")
SAY = ["say", "-v", "Samantha", "-r", "172"]
TEMPO = os.environ.get("TTS_TEMPO", "1.12")  # keeps the video under 8 minutes
OPENAI_VOICE = os.environ.get("TTS_VOICE", "coral")
STYLE = (
    "Calm, clear, friendly narrator of a software demo. Natural conversational pace, "
    "slight warmth, not salesy. Read IDs like CPS-SOP-211 letter by letter, then the number."
)
GAP = 0.12  # silence between caption chunks
MAX_CHARS = 84


def segments() -> list[dict]:
    tree = ast.parse((HERE / "record.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "SEGMENTS":
            return ast.literal_eval(node.value)
    raise SystemExit("SEGMENTS not found in record.py")


def chunks(text: str) -> list[str]:
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        parts = [sentence]
        while any(len(p) > MAX_CHARS for p in parts):
            nxt = []
            for p in parts:
                if len(p) <= MAX_CHARS:
                    nxt.append(p)
                    continue
                cut = max(p.rfind(sep, 0, MAX_CHARS) for sep in (", ", ": ", "; ", " — "))
                if cut <= 20:
                    cut = p.rfind(" ", 0, MAX_CHARS)
                nxt += [p[: cut + 1].strip(), p[cut + 1 :].strip()]
            parts = nxt
        out += [p for p in parts if p]
    return out


def synth(text: str, out: Path) -> None:
    if TTS == "say":
        subprocess.run([*SAY, "-o", str(out), text], check=True)
        return
    from openai import OpenAI

    import policy_pilot.config  # noqa: F401  (loads .env)

    wav = out.with_suffix(".wav")
    marker = wav.with_suffix(".txt")
    if wav.exists() and marker.exists() and marker.read_text() == text:
        pass  # reuse cached audio for unchanged text
    else:
        with OpenAI().audio.speech.with_streaming_response.create(
            model="gpt-4o-mini-tts",
            voice=OPENAI_VOICE,
            input=text,
            instructions=STYLE,
            response_format="wav",
        ) as r:
            r.stream_to_file(wav)
        wav.with_suffix(".txt").write_text(text)
    # trim the model's leading/trailing silence so caption timings stay tight
    trim = (
        "silenceremove=start_periods=1:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse,atempo="
        + TEMPO
    )
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(wav), "-af", trim, "-ar", "22050", "-ac", "1", str(out)],
        check=True,
        capture_output=True,
    )


def duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(r.stdout.strip())


def main() -> None:
    overrides = json.loads((HERE / "narration.json").read_text())
    tmp = OUT / "chunks"
    tmp.mkdir(parents=True, exist_ok=True)
    silence = tmp / "gap.aiff"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=22050:cl=mono",
            "-t",
            str(GAP),
            str(silence),
        ],
        check=True,
        capture_output=True,
    )
    captions: dict[str, list] = {}
    plan = {i: chunks(overrides.get(str(i), seg["say"])) for i, seg in enumerate(segments())}
    jobs = [(c, tmp / f"s{i:02d}_{k:02d}.aiff") for i, cs in plan.items() for k, c in enumerate(cs)]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda j: synth(*j), jobs))
    for i, cs in plan.items():
        t, files, caps = 0.0, [], []
        for k, c in enumerate(cs):
            f = tmp / f"s{i:02d}_{k:02d}.aiff"
            d = duration(f)
            caps.append([round(t, 3), round(t + d, 3), c])
            files += [f, silence]
            t += d + GAP
        lst = tmp / f"s{i:02d}.txt"
        lst.write_text("".join(f"file '{p.resolve()}'\n" for p in files[:-1]))
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(lst),
                "-c",
                "pcm_s16be",
                str(OUT / f"seg{i:02d}.aiff"),
            ],
            check=True,
            capture_output=True,
        )
        captions[str(i)] = caps
        print(f"seg {i:02d}: {len(caps)} captions, {t - GAP:.1f}s", flush=True)
    (OUT / "captions.json").write_text(json.dumps(captions, indent=1))


if __name__ == "__main__":
    main()
