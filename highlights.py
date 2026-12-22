#!/usr/bin/env python3
"""Select energetic parts of an audio file and join them into an MP3."""

import argparse
import array
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, NamedTuple, Tuple


SAMPLE_RATE = 8000
BLOCK_SECONDS = 5


class Energy(NamedTuple):
    start: int
    length: int
    total: int


def die(message: str) -> None:
    sys.stderr.write(f"highlights: {message}\n")
    sys.exit(1)


def analyze(ffmpeg: str, source: Path, env: dict) -> List[Energy]:
    """Measure mean-square energy in one-second mono windows."""
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(source),
        "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
        "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
    ]
    windows = []
    with tempfile.TemporaryFile() as errors:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors,
                              env=env) as process:
            assert process.stdout is not None
            start = 0
            while True:
                data = process.stdout.read(SAMPLE_RATE * 2)
                if not data:
                    break
                samples = array.array("h")
                samples.frombytes(data)
                if sys.byteorder != "little":
                    samples.byteswap()
                windows.append(Energy(start, len(samples),
                                      sum(value * value for value in samples)))
                start += len(samples)
            code = process.wait()
        if code:
            errors.seek(0)
            detail = errors.read().decode("utf-8", errors="replace").strip()
            die(f"ffmpeg could not analyze the input: {detail}")
    if not windows:
        die("input contains no audio samples")
    return windows


def best_partial(block: List[Energy], length: int) -> int:
    """Find the most energetic part of a block at one-second resolution."""
    first = block[0].start
    end = block[-1].start + block[-1].length
    candidates = [window.start for window in block if window.start + length <= end]
    candidates.append(end - length)

    def energy(start: int) -> float:
        stop = start + length
        return sum(
            window.total * max(0, min(stop, window.start + window.length)
                               - max(start, window.start)) / window.length
            for window in block
        )

    return max(candidates, key=energy)


def select_ranges(windows: List[Energy], target: int) -> List[Tuple[int, int]]:
    blocks = [windows[i:i + BLOCK_SECONDS]
              for i in range(0, len(windows), BLOCK_SECONDS)]
    blocks.sort(key=lambda block: (
        -sum(window.total for window in block)
        / sum(window.length for window in block),
        block[0].start,
    ))
    selected = []
    remaining = target
    for block in blocks:
        if remaining < SAMPLE_RATE and selected:
            limit = windows[-1].start + windows[-1].length
            candidates = set()
            for start, end in selected:
                candidates.update((start - remaining, end))
            candidates = [
                start for start in candidates
                if 0 <= start and start + remaining <= limit
                and all(start + remaining <= left or start >= right
                        for left, right in selected)
            ]
            if candidates:
                def energy(start: int) -> float:
                    return sum(
                        window.total * max(0, min(start + remaining,
                                                  window.start + window.length)
                                           - max(start, window.start)) / window.length
                        for window in windows
                    )

                start = max(sorted(candidates), key=energy)
                selected.append((start, start + remaining))
                break
        block_length = sum(window.length for window in block)
        length = min(remaining, block_length)
        start = block[0].start if length == block_length else best_partial(block, length)
        selected.append((start, start + length))
        remaining -= length
        if not remaining:
            break

    merged = []
    for start, end in sorted(selected):
        if merged and merged[-1][1] == start:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def render(ffmpeg: str, source: Path, output: Path, ranges: List[Tuple[int, int]],
           bitrate: int, env: dict) -> None:
    if len(ranges) == 1:
        inputs = ["0:a:0"]
        filters = []
    else:
        inputs = [f"source{i}" for i in range(len(ranges))]
        filters = [f"[0:a:0]asplit={len(ranges)}"
                   + "".join(f"[{label}]" for label in inputs)]

    for i, ((start, end), label) in enumerate(zip(ranges, inputs)):
        filters.append(
            f"[{label}]atrim=start={start / SAMPLE_RATE:.6f}:"
            f"end={end / SAMPLE_RATE:.6f},asetpts=PTS-STARTPTS[part{i}]"
        )
    if len(ranges) == 1:
        joined = "[part0]"
    else:
        filters.append("".join(f"[part{i}]" for i in range(len(ranges)))
                       + f"concat=n={len(ranges)}:v=0:a=1[joined]")
        joined = "[joined]"
    target = sum(end - start for start, end in ranges)
    filters.append(f"{joined}aresample=48000,atrim=end_sample={target * 6},"
                   "asetpts=N/SR/TB[out]")

    with tempfile.TemporaryDirectory() as directory:
        temporary = Path(directory) / "highlights.mp3"
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-n",
            "-i", str(source), "-filter_complex", ";".join(filters),
            "-map", "[out]", "-vn", "-c:a", "libmp3lame",
            "-ar", "48000", "-b:a", f"{bitrate}k", str(temporary),
        ]
        result = subprocess.run(command, env=env, capture_output=True, text=True,
                                errors="replace")
        if result.returncode:
            die(f"ffmpeg could not create the MP3: {result.stderr.strip()}")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            die("ffmpeg produced no output")
        rendered = analyze(ffmpeg, temporary, env)
        actual = rendered[-1].start + rendered[-1].length
        if abs(actual - target) > SAMPLE_RATE // 1000:
            die(f"output duration differs from requested duration "
                f"({actual / SAMPLE_RATE:.6f}s)")
        try:
            with temporary.open("rb") as src, output.open("xb") as dst:
                try:
                    shutil.copyfileobj(src, dst)
                except OSError:
                    dst.close()
                    output.unlink()
                    raise
        except FileExistsError:
            die(f"output already exists: {output}")
        except OSError as error:
            die(f"could not write output {output}: {error}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Join the most energetic audio sections into an MP3."
    )
    parser.add_argument("input", help="input audio file")
    parser.add_argument("seconds", type=float, help="desired output length in seconds")
    parser.add_argument("-o", "--output", help="output MP3 (default: <input>.highlights.mp3)")
    parser.add_argument("-b", "--bitrate", type=int, default=192,
                        help="MP3 bitrate in kbps (default: 192)")
    args = parser.parse_args()

    if not math.isfinite(args.seconds) or args.seconds <= 0:
        die("seconds must be a positive finite number")
    sample_count = args.seconds * SAMPLE_RATE
    if not math.isfinite(sample_count):
        die("seconds is too large")
    target = round(sample_count)
    if target < SAMPLE_RATE:
        die("seconds must be at least 1")
    if args.bitrate <= 0:
        die("bitrate must be positive")

    source = Path(args.input).expanduser().resolve()
    if not source.is_file():
        die(f"input not found: {source}")
    output = (Path(args.output).expanduser().resolve() if args.output
              else source.with_name(f"{source.stem}.highlights.mp3"))
    if output.suffix.lower() != ".mp3":
        die("output must have an .mp3 extension")
    if output == source:
        die("output must differ from input")
    if output.exists():
        die(f"output already exists: {output}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        die("ffmpeg not found on PATH")
    env = dict(os.environ)
    env.pop("LD_LIBRARY_PATH", None)
    windows = analyze(ffmpeg, source, env)
    available = windows[-1].start + windows[-1].length
    if target > available:
        die(f"requested duration exceeds input duration ({available / SAMPLE_RATE:.3f}s)")
    ranges = select_ranges(windows, target)
    render(ffmpeg, source, output, ranges, args.bitrate, env)
    print(f"Saved {target / SAMPLE_RATE:.6f}s to {output}")
    for start, end in ranges:
        print(f"  {start / SAMPLE_RATE:.6f}s - {end / SAMPLE_RATE:.6f}s")


if __name__ == "__main__":
    main()
