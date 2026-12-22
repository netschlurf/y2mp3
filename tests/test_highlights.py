import array
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from highlights import Energy, SAMPLE_RATE, select_ranges


class SelectionTests(unittest.TestCase):
    def test_partial_block_prefers_its_loudest_part(self):
        windows = [Energy(i * SAMPLE_RATE, SAMPLE_RATE, energy * SAMPLE_RATE)
                   for i, energy in enumerate([1, 1, 10, 10, 1])]
        self.assertEqual(select_ranges(windows, 2 * SAMPLE_RATE),
                         [(2 * SAMPLE_RATE, 4 * SAMPLE_RATE)])

    def test_tiny_remainder_extends_a_selected_section(self):
        windows = [Energy(i * SAMPLE_RATE, SAMPLE_RATE, energy * SAMPLE_RATE)
                   for i, energy in enumerate([10] * 5 + [1] * 5 + [9] * 5)]
        self.assertEqual(select_ranges(windows, 5 * SAMPLE_RATE + 1),
                         [(0, 5 * SAMPLE_RATE + 1)])


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.source = self.directory / "source.wav"
        with wave.open(str(self.source), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(SAMPLE_RATE)
            for amplitude, frequency in [(18000, 330), (1000, 440),
                                         (12000, 880), (500, 220)]:
                samples = array.array("h", (
                    int(amplitude * math.sin(2 * math.pi * frequency * i / SAMPLE_RATE))
                    for i in range(5 * SAMPLE_RATE)
                ))
                if sys.byteorder != "little":
                    samples.byteswap()
                audio.writeframes(samples.tobytes())

    def run_tool(self, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "highlights.py"), str(self.source), *args],
            capture_output=True, text=True,
        )

    def test_selects_loud_sections_in_order_and_matches_duration(self):
        output = self.directory / "result.mp3"
        result = self.run_tool("7.5", "-o", str(output))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0.000000s - 5.000000s", result.stdout)
        self.assertIn("10.000000s - 12.500000s", result.stdout)
        decoded = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(output), "-ac", "1",
             "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
            capture_output=True, check=True,
        ).stdout
        samples = array.array("h")
        samples.frombytes(decoded)
        if sys.byteorder != "little":
            samples.byteswap()
        self.assertLessEqual(abs(len(samples) - 7.5 * SAMPLE_RATE), 1)

        def crossings(start):
            part = samples[start * SAMPLE_RATE:(start + 1) * SAMPLE_RATE]
            return sum(a < 0 <= b for a, b in zip(part, part[1:]))

        self.assertTrue(320 <= crossings(1) <= 340)
        self.assertTrue(870 <= crossings(6) <= 890)

    def test_rejects_long_duration_and_preserves_existing_output(self):
        output = self.directory / "result.mp3"
        result = self.run_tool("20.1", "-o", str(output))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exceeds input duration", result.stderr)
        self.assertFalse(output.exists())

        output.write_bytes(b"existing")
        result = self.run_tool("5", "-o", str(output))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output.read_bytes(), b"existing")

    def test_rejects_nonfinite_and_nonpositive_durations(self):
        for value in ("nan", "inf", "0", "-1", "0.5", "1e308"):
            with self.subTest(value=value):
                result = self.run_tool(value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("seconds", result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_short_final_fragment_keeps_requested_duration(self):
        output = self.directory / "result.mp3"
        result = self.run_tool("5.000125", "-o", str(output))
        self.assertEqual(result.returncode, 0, result.stderr)
        decoded = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(output), "-ac", "1",
             "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
            capture_output=True, check=True,
        ).stdout
        self.assertLessEqual(abs(len(decoded) // 2 - 40001), 8)


if __name__ == "__main__":
    unittest.main()
