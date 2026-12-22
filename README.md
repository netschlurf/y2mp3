# y2mp3

Command-line tool to download audio from YouTube as MP3.

## Requirements

- Python 3.8+ (to create the virtualenv)
- `ffmpeg` on your system PATH (MP3 conversion + metadata)
- network access

## Setup

The project ships a launcher (`./y2mp3`) that uses an isolated virtualenv
containing `yt-dlp` and a bundled `deno` runtime (modern yt-dlp needs a JS
runtime for reliable YouTube extraction).

```bash
# 1. create the virtualenv and install yt-dlp
python3 -m venv .venv
.venv/bin/pip install yt-dlp

# 2. (recommended) install deno into the venv for full format support
curl -fsSL https://deno.land/install.sh | DENO_INSTALL="$PWD/.venv" sh -s -- --yes
rm -rf .venv/.shellRcBackups          # the installer touches ~/.zshrc; the launcher doesn't need it
# (if the installer added a line to your ~/.zshrc, you can remove it - the
#  launcher sets the PATH itself)

# 3. ffmpeg (Debian/Ubuntu):
sudo apt install ffmpeg
# macOS: brew install ffmpeg

# 4. make the launcher executable
chmod +x y2mp3
```

The tool works without deno too, but some videos (age-restricted /
signature-protected) may fail. To drop deno and save ~96MB, just delete
`.venv/bin/deno`.

## Usage

```bash
./y2mp3 "https://www.youtube.com/watch?v=..."
```

| Flag                   | Description                                              |
|------------------------|---------------------------------------------------------|
| `-o, --output DIR`     | output directory (default: current dir)                 |
| `-b, --bitrate KBPS`   | MP3 bitrate in kbps (default: 192)                      |
| `-q, --quiet`          | suppress yt-dlp progress output                         |
| `--no-thumbnail`       | do not embed cover art / metadata                       |
| `-P, --no-playlist`    | download only the single video if URL is in a playlist |
| `-s, --start TIME`     | start time in seconds or HH:MM:SS (e.g. 30 or 00:00:30) |
| `-e, --end TIME`       | end time in seconds or HH:MM:SS (empty = start / end)   |
| `--version`            | show version                                            |

Files are named `<title> [<id>].mp3` to avoid collisions.

`-s`/`-e` cut the audio to a time range. yt-dlp fetches only the requested
section server-side via ffmpeg (so a 15s clip of a 1h video downloads only that
chunk). Either flag is optional - `-s 30` means "from 0:30 to the end",
`-e 90` means "from the start to 1:30".

```bash
./y2mp3 -P -s 30 -e 90 "https://youtu.be/..."      # 0:30 .. 1:30
./y2mp3 -P -s 00:01:12 "https://youtu.be/..."      # from 1:12 to the end
./y2mp3 -P -e 45 "https://youtu.be/..."            # first 45 seconds
```

## highlights.py - create an audio highlight

`highlights.py` selects energetic parts of a local audio file and joins them
in their original order into one MP3. It needs Python 3.8+ and `ffmpeg` with
MP3 encoding support on PATH. It does not need `yt-dlp`.

```bash
python highlights.py "song.mp3" 60
python highlights.py "song.mp3" 30.5 -o "short.mp3" -b 256
```

The second argument is the desired duration in seconds (at least one second).
By default the output is `<input>.highlights.mp3` at 192 kbps. Existing output
files are not overwritten, and durations longer than the decoded input are
rejected.

The tool measures mono loudness in one-second windows, ranks five-second
blocks by average energy, and uses the strongest blocks. The last selected
block may be shorter to meet the requested duration; a remainder under one
second is attached to a selected section when possible. Duration is rounded to
1/8000 second. The decoded MP3 is checked to within 1 ms of that duration.
Adjacent blocks are merged; other transitions are hard cuts. This is a
loudness heuristic, not an understanding of the music: quiet important
passages can be omitted. MP3 container duration may differ slightly from
playback duration due to encoder padding.

## disguise.py - defeat audio-fingerprint matching

`disguise.py` alters an existing audio file (the MP3 from `y2mp3`, or any
`.mp3`/`.m4a`/`.wav`) so that fingerprint-based matching ("This audio matches
an existing recording") is less likely to flag it. It shifts pitch + tempo and
re-encodes - the one combination fingerprint matchers can't easily absorb.
Requires only `ffmpeg` (with the `rubberband` filter, included in Debian's
ffmpeg).

```bash
./disguise.py "downloads/song.mp3"                      # balanced preset
./disguise.py "downloads/song.mp3" --preset subtle      # gentler
./disguise.py "downloads/song.mp3" --pitch 200 --tempo 1.06 -o out.mp3
```

| Option        | Meaning                                                       |
|---------------|---------------------------------------------------------------|
| `-o FILE`     | output file (default `<input>.disguised.mp3`)                 |
| `--pitch N`   | pitch shift in cents (100 = 1 semitone; +raise / -lower)      |
| `--tempo R`   | tempo factor (1.0 = same, 1.06 = 6% faster)                   |
| `--phaser F`  | phase scrambling 0..1 (frequency-dependent phase shift)       |
| `--chorus F`  | micro-timing smear 0..1 (modulated short delays)               |
| `--notch N`   | spectral notch count 0..2 (removes fingerprint-hashable bands) |
| `--extra F`   | stereo decorrelation 0..2 (defeats L/R-averaged fingerprints) |
| `--preset`    | see below                                                     |
| `-b KBPS`     | output bitrate (default 192)                                   |

Presets (pitch+tempo alone rarely suffice; stronger presets add phaser,
chorus, spectral notches and stereo decorrelation):

| Preset     | pitch | tempo | phaser | chorus | notch | extra |
|------------|-------|-------|--------|--------|-------|-------|
| `subtle`   | +50   | x1.02 | 0      | 0      | 0     | 0     |
| `balanced` | +100  | x1.04 | 0.3    | 0      | 0     | 0.5   |
| `strong`   | +200  | x1.06 | 0.5    | 0.3    | 1     | 0.8   |
| `max`      | +300  | x1.08 | 0.7    | 0.5    | 2     | 1.0   |

Escalation path: if `--pitch 200 --tempo 1.06` alone was matched (you tried
this), the issue is that pitch+tempo only shift the peak constellation
*rigidly* - a strong matcher can still align it. The added phaser/chorus/
notch/extrastereo actually *destroy* the constellation instead of just
shifting it. Run `--preset max` first; if that's still matched, raise
`--pitch` to 400+ and add a second `bandreject` by running twice.

Examples:

```bash
./y2mp3 "https://youtu.be/jNQXAC9IVRw"
./y2mp3 -o ~/music -b 256 "URL1" "URL2"
./y2mp3 --no-thumbnail "https://www.youtube.com/playlist?list=..."
```
