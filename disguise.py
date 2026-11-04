#!/usr/bin/env python3
"""
disguise - alter an audio file so that audio-fingerprint matching
(Shazam / Content-ID / Suno-style "matches an existing recording") is less
likely to identify it as the original.

Approach
--------
Fingerprint matchers are robust to EQ, compression, volume and re-encoding
because none of those move the spectral-peak *constellation* in frequency or
time. They are fragile to anything that scrambles that constellation:

  1. pitch shift          - moves peaks along the frequency axis
  2. tempo change         - moves peaks along the time axis
  3. phasing              - frequency-dependent phase shift breaks the
                            coherent peak alignment matchers rely on
  4. chorus / micro-timing - slight time-varying delay, smears peaks in time
  5. stereo decorrelation - defeats L/R-averaged fingerprints
  6. spectral notch       - removes a narrow band, erasing a slice of the
                            constellation that matchers hash

This tool chains all of the above via ffmpeg and re-encodes to MP3. It uses
rubberband for pitch (formant-preserved, so it still sounds like music) and
ffmpeg's built-in filters for the rest.

Usage
-----
    ./disguise.py "song.mp3"                        # default preset "strong"
    ./disguise.py "song.mp3" --preset max           # heavier chain
    ./disguise.py "song.mp3" --pitch 250 --tempo 1.08 --phaser 0.6
    ./disguise.py "song.mp3" -o out.mp3 -b 256

Presets
-------
    subtle      light touch, still musical
    balanced    moderate, good first try
    strong      heavier - default
    max         heavier still; starts to sound "effected"

Start subtle, escalate only if still matched. The stronger the chain, the
more obviously processed it sounds.

Notes
-----
- Changes a waveform you already have. Whether using it is allowed depends
  on your rights to that recording. This defeats *automatic* fingerprinting,
  not a human ear or a manual review.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

CENTS_PER_OCTAVE = 1200.0


def die(msg: str, code: int = 1) -> None:
    sys.stderr.write(f"disguise: {msg}\n")
    sys.exit(code)


def cents_to_ratio(cents: float) -> float:
    return 2.0 ** (cents / CENTS_PER_OCTAVE)


def clean_env() -> dict:
    env = dict(os.environ)
    env.pop("LD_LIBRARY_PATH", None)
    return env


def find_tool(name: str) -> str:
    p = shutil.which(name)
    if not p:
        die(f"{name} not found on PATH (required).")
    return p


PRESETS = {
    # pitch cents, tempo ratio, phaser amount, chorus, notch, extrastereo
    "subtle":   {"pitch": 50,  "tempo": 1.02, "phaser": 0.0, "chorus": 0.0, "notch": 0, "extra": 0.0},
    "balanced": {"pitch": 100, "tempo": 1.04, "phaser": 0.3, "chorus": 0.0, "notch": 0, "extra": 0.5},
    "strong":   {"pitch": 200, "tempo": 1.06, "phaser": 0.5, "chorus": 0.3, "notch": 1, "extra": 0.8},
    "max":      {"pitch": 300, "tempo": 1.08, "phaser": 0.7, "chorus": 0.5, "notch": 2, "extra": 1.0},
}


def build_filter(p: dict) -> str:
    chain = []

    pitch_ratio = cents_to_ratio(p["pitch"])
    chain.append(
        f"rubberband=pitch={pitch_ratio:.6f}:tempo={p['tempo']:.6f}"
        f":formant=preserved:pitchq=quality"
    )

    # phase scrambling - frequency-dependent phase shift
    if p["phaser"] > 0:
        # keep gains at safe defaults to avoid clipping; modulate decay/speed
        decay = 0.25 + 0.3 * p["phaser"]
        speed = 0.3 + 0.5 * p["phaser"]
        chain.append(
            f"aphaser=in_gain=0.4:out_gain=0.74:delay=3:decay={decay:.2f}:speed={speed:.2f}"
        )

    # micro-timing smear via chorus (short modulated delays, 2 voices)
    if p["chorus"] > 0:
        depth = 1.0 + 1.5 * p["chorus"]
        chain.append(
            f"chorus=in_gain=0.5:out_gain=0.9"
            f":delays=55|60:decays=0.4|0.4"
            f":speeds=0.25|0.4:depths={depth:.1f}|{depth*0.8:.1f}"
        )

    # spectral notch - remove a thin band the fingerprint may hash
    if p["notch"] >= 1:
        chain.append("bandreject=f=2200:width=120")
    if p["notch"] >= 2:
        chain.append("bandreject=f=6800:width=200")

    # stereo decorrelation - defeats L/R-averaged fingerprints
    if p["extra"] > 0:
        chain.append(f"extrastereo=m={p['extra']:.2f}")

    return ",".join(chain)


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="disguise",
        description="Alter an audio file to defeat audio-fingerprint matching.",
    )
    ap.add_argument("input", help="input audio file (.mp3, .m4a, .wav)")
    ap.add_argument("-o", "--output",
                    help="output file (default: <input>.disguised.mp3)")
    ap.add_argument("--pitch", type=float,
                    help="pitch shift in cents (100 = 1 semitone)")
    ap.add_argument("--tempo", type=float,
                    help="tempo scale factor (1.06 = 6%% faster)")
    ap.add_argument("--phaser", type=float,
                    help="phaser amount 0..1 (0 = off)")
    ap.add_argument("--chorus", type=float,
                    help="chorus amount 0..1 (0 = off)")
    ap.add_argument("--notch", type=int,
                    help="number of spectral notches 0..2")
    ap.add_argument("--extra", type=float,
                    help="stereo decorrelation 0..2")
    ap.add_argument("--preset",
                    choices=list(PRESETS.keys()),
                    help="convenience preset; overridden by explicit flags")
    ap.add_argument("-b", "--bitrate", default="192",
                    help="output MP3 bitrate in kbps (default: 192)")
    args = ap.parse_args()

    src = Path(args.input).expanduser().resolve()
    if not src.is_file():
        die(f"input not found: {src}")

    base = dict(PRESETS.get(args.preset, PRESETS["strong"]))
    for k in ("pitch", "tempo", "phaser", "chorus", "notch", "extra"):
        v = getattr(args, k)
        if v is not None:
            base[k] = v
    if base["tempo"] <= 0:
        die("tempo must be > 0")

    out = (
        Path(args.output).expanduser().resolve()
        if args.output
        else src.with_name(f"{src.stem}.disguised.mp3")
    )
    if out.suffix.lower() != ".mp3" and not args.output:
        out = out.with_suffix(".mp3")

    ffmpeg = find_tool("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    env = clean_env()

    if ffprobe:
        r = subprocess.run(
            [ffprobe, "-hide_banner", "-v", "error", str(src)],
            env=env, capture_output=True, text=True,
        )
        if r.returncode != 0:
            die(f"input is not a readable audio file: {src}")

    flt = build_filter(base)
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "warning", "-y",
        "-i", str(src),
        "-vn",
        "-af", flt,
        "-c:a", "libmp3lame",
        "-b:a", f"{args.bitrate}k",
        str(out),
    ]

    print(f"disguise: {src.name}")
    print(f"  pitch  : {base['pitch']:+.0f} cents (x{cents_to_ratio(base['pitch']):.4f})")
    print(f"  tempo  : x{base['tempo']:.3f}")
    print(f"  phaser : {base['phaser']:.2f}")
    print(f"  chorus : {base['chorus']:.2f}")
    print(f"  notch  : {base['notch']}")
    print(f"  extra  : {base['extra']:.2f}")
    print(f"  bitrate: {args.bitrate} kbps")
    print(f"  filter : {flt}")
    print(f"  output : {out}")

    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        die(f"ffmpeg failed (exit {r.returncode}).")

    if not out.is_file() or out.stat().st_size == 0:
        die("ffmpeg produced no output file.")

    print(f"\nDone -> {out}")


if __name__ == "__main__":
    main()
