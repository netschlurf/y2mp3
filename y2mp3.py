#!/usr/bin/env python3
"""
y2mp3 - Download audio from YouTube as MP3.

Examples:
    y2mp3 "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    y2mp3 -o ./music -b 256 URL1 URL2
    y2mp3 --no-thumbnail URL
    y2mp3 -s 30 -e 90 URL           # only 0:30..1:30
    y2mp3 -s 00:01:12 URL           # from 1:12 to the end

Requires: yt-dlp (pip install yt-dlp) and ffmpeg on PATH.
"""

import argparse
import shutil
import sys
from pathlib import Path

try:
    from yt_dlp import YoutubeDL
    from yt_dlp.version import __version__ as YTDLP_VERSION
    from yt_dlp.utils import download_range_func
except ImportError:
    sys.exit(
        "yt-dlp is not installed.\n"
        "  pip install yt-dlp\n"
        "ffmpeg is also required for MP3 conversion."
    )


def die(msg: str, code: int = 1) -> None:
    sys.stderr.write(f"y2mp3: {msg}\n")
    sys.exit(code)


def parse_time(s: str):
    """Parse a time spec into seconds (float), or None if not parseable.

    Accepts plain seconds ("90", "12.5") and HH:MM:SS / MM:SS ("00:01:30").
    """
    s = s.strip()
    if not s:
        return None
    if ":" in s:
        parts = s.split(":")
        if len(parts) > 3:
            return None
        try:
            nums = [float(p) for p in parts]
        except ValueError:
            return None
        # right-align: SS, then MM:SS, then HH:MM:SS
        nums = [0] * (3 - len(nums)) + nums
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    try:
        return float(s)
    except ValueError:
        return None


def check_ffmpeg() -> None:
    if not shutil.which("ffmpeg"):
        die(
            "ffmpeg not found on PATH (required for MP3 conversion).\n"
            "  Debian/Ubuntu: sudo apt install ffmpeg\n"
            "  macOS:         brew install ffmpeg\n"
            "  Windows:       https://ffmpeg.org/download.html"
        )


def build_opts(outdir: Path, bitrate: str, embed_thumb: bool,
               quiet: bool, no_playlist: bool,
               start_s, end_s) -> dict:
    postprocessors = [
        {
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": str(bitrate),
        }
    ]
    if embed_thumb:
        postprocessors.append({"key": "EmbedThumbnail"})
        postprocessors.append({"key": "FFmpegMetadata"})

    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(outdir / "%(title)s [%(id)s].%(ext)s"),
        "postprocessors": postprocessors,
        "quiet": quiet,
        "no_warnings": quiet,
        "noprogress": quiet,
        "noplaylist": no_playlist,
        "ignoreerrors": True,
    }

    # download_ranges: yt-dlp's own download_range_func (the same factory the
    # `--download-sections` CLI flag uses). It cuts server-side via ffmpeg, so
    # only the requested range is fetched. Times are in seconds; 0 / inf mean
    # "from start" / "to end". Needs ffmpeg on PATH (the launcher ensures that).
    if start_s is not None or end_s is not None:
        s = start_s if start_s is not None else 0
        e = end_s if end_s is not None else float("inf")
        opts["download_ranges"] = download_range_func([], [[s, e]], False)
        # Re-encode at the cut so the section is actually trimmed. Without
        # this, yt-dlp stream-copies and some formats (e.g. Opus/251) keep the
        # full duration, ignoring the range.
        opts["force_keyframes_at_cuts"] = True

    return opts


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="y2mp3",
        description="Download audio from YouTube as MP3.",
        epilog="Requires yt-dlp and ffmpeg.",
    )
    parser.add_argument("url", nargs="+", help="one or more YouTube URLs")
    parser.add_argument("-o", "--output", default=".",
                        help="output directory (default: current dir)")
    parser.add_argument("-b", "--bitrate", default="192",
                        help="MP3 bitrate in kbps (default: 192)")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="suppress yt-dlp progress output")
    parser.add_argument("--no-thumbnail", action="store_true",
                        help="do not embed cover art / metadata")
    parser.add_argument("-P", "--no-playlist", action="store_true",
                        help="if a URL points at a playlist, "
                             "download only the single matched video")
    parser.add_argument("-s", "--start", default="",
                        help="start time, in seconds or HH:MM:SS "
                             "(e.g. 30 or 00:00:30); empty = from start")
    parser.add_argument("-e", "--end", default="",
                        help="end time, in seconds or HH:MM:SS "
                             "(e.g. 90 or 00:01:30); empty = to end")
    parser.add_argument("--version", action="version",
                        version=f"y2mp3 (yt-dlp {YTDLP_VERSION})")
    args = parser.parse_args()

    check_ffmpeg()

    start_s = parse_time(args.start)
    end_s = parse_time(args.end)
    if (args.start and start_s is None):
        die(f"--start must be seconds or HH:MM:SS, got: {args.start!r}")
    if (args.end and end_s is None):
        die(f"--end must be seconds or HH:MM:SS, got: {args.end!r}")
    if start_s is not None and end_s is not None and end_s <= start_s:
        die(f"--end ({args.end}) must be after --start ({args.start})")

    outdir = Path(args.output).expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)

    opts = build_opts(
        outdir, args.bitrate,
        not args.no_thumbnail, args.quiet, args.no_playlist,
        start_s, end_s,
    )

    total = len(args.url)
    failures = []
    for i, url in enumerate(args.url, 1):
        if total > 1:
            print(f"\n[{i}/{total}] {url}", flush=True)
        try:
            with YoutubeDL(opts) as ydl:
                ydl.download([url])
        except Exception as e:  # noqa: BLE001 - surface any per-URL failure
            sys.stderr.write(f"y2mp3: failed for {url}: {e}\n")
            failures.append(url)

    if failures:
        die(f"{len(failures)} URL(s) failed: {', '.join(failures)}")

    print(f"\nDone. Files saved to: {outdir}")


if __name__ == "__main__":
    main()
