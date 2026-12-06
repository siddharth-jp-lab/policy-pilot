"""Assemble recorded segments into one MP4: trim the answer wait, add narration, concatenate."""

import json
import subprocess
import sys
from pathlib import Path

OUT = Path(sys.argv[1])
FINAL = Path(sys.argv[2])
timings = json.loads((OUT / "timings.json").read_text())
parts = []


def run(cmd):
    subprocess.run(cmd, check=True, capture_output=True)


for t in timings:
    i = t["i"]
    src = t["video"]
    aiff = OUT / f"seg{i:02d}.aiff"
    seg = OUT / f"part{i:02d}.mp4"
    vf_common = "fps=30,scale=1280:800,format=yuv420p"
    if t["kind"] == "ask":
        a_end = t["t_submit"] + 1.6  # show the click and "Researching…"
        b_start = max(a_end, t["t_done"] - 0.4)  # jump to just before the answer lands
        vf = (
            f"[0:v]trim=0:{a_end:.2f},setpts=PTS-STARTPTS[a];"
            f"[0:v]trim=start={b_start:.2f},setpts=PTS-STARTPTS[b];"
            f"[a][b]concat=n=2:v=1:a=0,{vf_common}[v]"
        )
    else:
        vf = f"[0:v]trim=start=0.3,setpts=PTS-STARTPTS,{vf_common}[v]"
    # narration starts 0.4 s in; audio padded with silence to the video length
    run(
        [
            "ffmpeg",
            "-y",
            "-i",
            src,
            "-i",
            str(aiff),
            "-filter_complex",
            vf + ";[1:a]adelay=400|400,apad,aresample=48000,aformat=channel_layouts=stereo[au]",
            "-map",
            "[v]",
            "-map",
            "[au]",
            "-shortest",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "26",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(seg),
        ]
    )
    parts.append(seg)
    print("part", i, "ok", flush=True)

lst = OUT / "parts.txt"
lst.write_text(
    "".join(f"file '{p.resolve()}'\n" for p in parts)
)  # concat resolves relative to the list
run(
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
        "copy",
        "-movflags",
        "+faststart",
        str(FINAL),
    ]
)
print("wrote", FINAL)
