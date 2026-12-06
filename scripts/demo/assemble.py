"""Assemble recorded segments into one MP4 with narration and burned-in subtitles.

Usage: uv run --no-project python scripts/demo/assemble.py OUTDIR FINAL.mp4

Per segment: the wait for the answer is cut, the clip is fitted to its narration (trimmed,
or the last frame held), and the narration is laid over it. Subtitles come from
OUTDIR/captions.json (written by narrate.py); an .srt is written next to FINAL.
"""

import json
import subprocess
import sys
from pathlib import Path

OUT = Path(sys.argv[1])
FINAL = Path(sys.argv[2])
LEAD = 0.4  # narration starts this long into each segment
TAIL = 0.9  # and the picture stays this long after it ends
timings = json.loads((OUT / "timings.json").read_text())
captions = json.loads((OUT / "captions.json").read_text())


def run(cmd):
    subprocess.run(cmd, check=True, capture_output=True)


def duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(r.stdout.strip())


def ts(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


parts, srt, offset = [], [], 0.0
for t in timings:
    i = t["i"]
    aiff = OUT / f"seg{i:02d}.aiff"
    target = LEAD + duration(aiff) + TAIL
    seg = OUT / f"part{i:02d}.mp4"
    common = "fps=30,scale=1280:800,format=yuv420p"
    if t["kind"] == "ask":
        a_end = t["t_submit"] + 1.6  # show the click and "Researching…"
        b_start = max(a_end, t["t_done"] - 0.4)  # jump to just before the answer lands
        v = (
            f"[0:v]trim=0:{a_end:.2f},setpts=PTS-STARTPTS[a];"
            f"[0:v]trim=start={b_start:.2f},setpts=PTS-STARTPTS[b];[a][b]concat=n=2:v=1:a=0[c];[c]"
        )
    else:
        v = "[0:v]trim=start=0.3,setpts=PTS-STARTPTS[c];[c]"
    # hold the last frame if the narration outlasts the clip, then cut to the target length
    v += (
        f"tpad=stop_mode=clone:stop_duration=60,trim=0:{target:.2f},setpts=PTS-STARTPTS,{common}[v]"
    )
    a = f"[1:a]adelay={int(LEAD * 1000)}|{int(LEAD * 1000)},apad,aresample=48000,aformat=channel_layouts=stereo[au]"
    run(
        [
            "ffmpeg",
            "-y",
            "-i",
            t["video"],
            "-i",
            str(aiff),
            "-filter_complex",
            f"{v};{a}",
            "-map",
            "[v]",
            "-map",
            "[au]",
            "-t",
            f"{target:.2f}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "24",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(seg),
        ]
    )
    real = duration(seg)
    for start, end, text in captions[str(i)]:
        srt.append((offset + LEAD + start, offset + LEAD + end, text))
    parts.append(seg)
    print(f"part {i:02d}: {real:.1f}s", flush=True)
    offset += real

lst = OUT / "parts.txt"
lst.write_text(
    "".join(f"file '{p.resolve()}'\n" for p in parts)
)  # concat resolves relative to the list
joined = OUT / "joined.mp4"
run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])

srt_path = FINAL.with_suffix(".srt")
srt_path.write_text(
    "".join(f"{n}\n{ts(s)} --> {ts(e)}\n{text}\n\n" for n, (s, e, text) in enumerate(srt, 1))
)
style = (
    "FontName=Helvetica,FontSize=15,PrimaryColour=&H00FFFFFF,BackColour=&H99000000,"
    "BorderStyle=4,Outline=4,Shadow=0,MarginV=18,Alignment=2"
)
sub = str(srt_path.resolve()).replace(":", r"\:")
run(
    [
        "ffmpeg",
        "-y",
        "-i",
        str(joined),
        "-vf",
        f"subtitles='{sub}':original_size=1280x800:force_style='{style}'",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "24",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        str(FINAL),
    ]
)
print("wrote", FINAL, f"{duration(FINAL):.1f}s;", srt_path)
