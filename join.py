#!/usr/bin/env python3
"""
join - concatenate MP3 files into one, with optional crossfade at the seams.

Typical use: you have a main melody (A) and a middle section (B) and want a
song structure A -> B -> A. Pass the files in the order you want them played.

Usage:
    ./join.py A.mp3 B.mp3 -o song.mp3                    # A -> B
    ./join.py A.mp3 B.mp3 A.mp3 -o song.mp3              # A -> B -> A
    ./join.py A.mp3 B.mp3 A.mp3 --crossfade 3 -o song.mp3   # 3s crossfade at each seam

Notes:
- Inputs can differ in sample rate / channels; everything is re-encoded to a
  common MP3 so the join is always clean (no format-mismatch failures).
- Crossfade overlaps the end of one clip with the start of the next over the
  given seconds, fading one out as the other fades in. Set to 0 for hard cuts.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def die(msg: str, code: int = 1) -> None:
    sys.stderr.write(f"join: {msg}\n")
    sys.exit(code)


def clean_env() -> dict:
    env = dict(os.environ)
    env.pop("LD_LIBRARY_PATH", None)
    return env


def duration(env: dict, f: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        die("ffprobe not found on PATH (required).")
    r = subprocess.run(
        [ffprobe, "-hide_banner", "-v", "error", "-show_entries",
         "format=duration", "-of", "csv=p=0", str(f)],
        env=env, capture_output=True, text=True,
    )
    try:
        return float(r.stdout.strip())
    except ValueError:
        die(f"could not read duration of {f}")


def resample_common(env: dict, files, tmpdir: Path, bitrate: str):
    """Re-encode every input to a common format (48k stereo mp3) so concat
    works regardless of the sources' sample rate / channels."""
    out = []
    for i, f in enumerate(files):
        p = tmpdir / f"clip_{i:02d}.mp3"
        r = subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "warning", "-y",
            "-i", str(f), "-vn",
            "-ar", "48000", "-ac", "2", "-b:a", f"{bitrate}k",
            str(p),
        ], env=env, capture_output=True, text=True)
        if r.returncode != 0:
            sys.stderr.write(r.stderr)
            die(f"ffmpeg failed preparing {f}")
        out.append(p)
    return out


def concat_hard(env: dict, clips, out: Path):
    """Concat by re-encoding through the concat filter (robust)."""
    inputs = []
    for c in clips:
        inputs += ["-i", str(c)]
    fcomp = "".join(f"[{i}:a]" for i in range(len(clips)))
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-y", *inputs,
           "-filter_complex", f"{fcomp}concat=n={len(clips)}:v=0:a=1[a]",
           "-map", "[a]", "-b:a", "256k", str(out)]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        die("ffmpeg failed during concat.")


def concat_crossfade(env: dict, clips, out: Path, xf: float, bitrate: str):
    """Crossfade each seam with ffmpeg's acrossfade filter, chained."""
    # Start from first clip; acrossfade takes 2 inputs and outputs 1, so we
    # chain: acrossfade(xf) over clip0+clip1 -> mid; acrossfade(xf) over mid+clip2...
    if len(clips) == 1:
        shutil.copyfile(clips[0], out)
        return
    inputs = []
    for c in clips:
        inputs += ["-i", str(c)]
    # Build filter: [0][1]acrossfade=d=X[xf1]; [xf1][2]acrossfade=d=X[xf2]; ...
    parts = []
    prev = "0"
    for i in range(1, len(clips)):
        label = f"xf{i}" if i < len(clips) - 1 else "a"
        parts.append(f"[{prev}][{i}]acrossfade=d={xf}:c1=tri:c2=tri[{label}]")
        prev = label
    graph = ";".join(parts)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-y", *inputs,
           "-filter_complex", graph, "-map", "[a]",
           "-ar", "48000", "-ac", "2", "-b:a", f"{bitrate}k", str(out)]
    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        die("ffmpeg failed during crossfade join.")


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="join",
        description="Concatenate MP3 files into one (song structure).",
    )
    ap.add_argument("files", nargs="+", help="MP3 files in play order")
    ap.add_argument("-o", "--output", default="joined.mp3",
                    help="output file (default: joined.mp3)")
    ap.add_argument("--crossfade", type=float, default=0.0,
                    help="crossfade seconds at each seam (0 = hard cut)")
    ap.add_argument("-b", "--bitrate", default="256",
                    help="output MP3 bitrate in kbps (default: 256)")
    args = ap.parse_args()

    if not shutil.which("ffmpeg"):
        die("ffmpeg not found on PATH (required).")
    env = clean_env()

    files = [Path(f).expanduser().resolve() for f in args.files]
    for f in files:
        if not f.is_file():
            die(f"input not found: {f}")

    out = Path(args.output).expanduser().resolve()
    total_in = sum(duration(env, f) for f in files)

    with tempfile.TemporaryDirectory() as td:
        tmpdir = Path(td)
        clips = resample_common(env, files, tmpdir, args.bitrate)

        if args.crossfade > 0:
            # clamp crossfade to the shorter of each seam's clips via the
            # global value (acrossfade handles per-pair clipping internally)
            concat_crossfade(env, clips, out, args.crossfade, args.bitrate)
        else:
            concat_hard(env, clips, out)

    if not out.is_file() or out.stat().st_size == 0:
        die("ffmpeg produced no output.")

    total_out = duration(env, out)
    print(f"joined {len(files)} file(s) -> {out}")
    print(f"  in total : {total_in:.1f}s")
    print(f"  out      : {total_out:.1f}s"
          + (f"  (crossfade {args.crossfade}s)" if args.crossfade else ""))
    print(f"  bitrate  : {args.bitrate} kbps")


if __name__ == "__main__":
    main()
