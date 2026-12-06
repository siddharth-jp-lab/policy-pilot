"""Synthesize the narration one caption chunk at a time, so subtitle timings are exact.

Usage: uv run --no-project python scripts/demo/narrate.py OUTDIR
Writes OUTDIR/segNN.aiff (whole segment) and OUTDIR/captions.json
({segment: [[start_s, end_s, text], ...]}, times relative to the segment's narration start).
Card segments use the 'say' text in record.py; question segments use narration.json.
"""

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1])
VOICE = ["say", "-v", "Samantha", "-r", "172"]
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
    for i, seg in enumerate(segments()):
        text = overrides.get(str(i), seg["say"])
        t, files, caps = 0.0, [], []
        for k, c in enumerate(chunks(text)):
            f = tmp / f"s{i:02d}_{k:02d}.aiff"
            subprocess.run([*VOICE, "-o", str(f), c], check=True)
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
