"""No model downloads or real media required."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import audit
import cli
import scanner
import worker


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.movie = self.root / "A film.mkv"
        self.movie.write_bytes(b"sample")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def scan(self):
        rows = []
        scanner.scan(self.root, self.db, True, rows.append)
        return rows

    def test_detection_and_cache(self):
        with (
            patch.object(scanner, "probe", return_value=("Audio", "und", 5400)) as probe,
            patch.object(scanner, "sample", side_effect=["ja", "ja"]),
        ):
            first = self.scan()
            self.assertEqual(first, self.scan())
            self.assertEqual(first[0]["language"], "ja")
            self.assertEqual(first[0]["status"], "Candidates")
            probe.assert_called_once()
        self.movie.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            worker.generate(self.db, self.root, self.movie, None, "auto", plan=True)

    def test_ambiguous_and_non_speech(self):
        for languages in [["ja", "en"], [None] * 4]:
            with patch.object(scanner, "sample", side_effect=languages):
                self.assertEqual(scanner.assess(self.movie, "und", 5400)[0], "Review")

    def test_sidecar_hidden_and_symlink(self):
        self.movie.with_suffix(".en.srt").write_text("existing")
        (self.root / ".hidden.mov").touch()
        (self.root / "linked.mp4").symlink_to(self.movie)
        rows = self.scan()
        self.assertEqual([i["status"] for i in rows], ["Covered"])

    def test_same_stem_and_audio_tracks(self):
        self.movie.with_suffix(".mp4").touch()
        self.assertEqual([i["status"] for i in self.scan()], ["Review", "Review"])

    def test_dry_run_and_new_sidecar(self):
        with patch.object(scanner, "probe", return_value=("Audio", "it", 5400)):
            scanner.scan(self.root, self.db, False, lambda x: None)
        out = worker.generate(self.db, self.root, self.movie, None, "auto", plan=True)
        self.assertFalse(out.exists())
        out.write_text("keep")
        with self.assertRaises(ValueError):
            worker.generate(self.db, self.root, self.movie, None, "auto")
        self.assertEqual(out.read_text(), "keep")

    def test_cli_json_scan(self):
        out = io.StringIO()
        with (
            patch.object(cli, "HOME", self.root),
            patch("shutil.which", return_value="tool"),
            patch.object(scanner, "probe", return_value=("Audio", "eng", 90)),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(
                cli.run(cli.parser().parse_args(["scan", "--json", str(self.movie)])), 0
            )
        events = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual(events[0]["audio_tag"], "eng")
        self.assertEqual(events[-1]["videos"], 1)

    def test_source_warnings(self):
        source = self.movie.with_suffix(".srt")
        source.write_bytes(
            b"1\n00:00:00,000 --> 00:00:01,000\nCaf\xe9\n\n2\n00:00:02,000 --> 00:00:01,000\nBad"
        )
        warnings = []
        self.assertEqual(audit.convert(source, "0:s:0", warnings), [(0, 1000, "Café")])
        self.assertEqual(len(warnings), 2)

    def test_comparison(self):
        cue = [(0, 2000, "the next train leaves at 6")]
        late = [(5000, 7000, cue[0][2])]
        wrong = [(0, 2000, "the next train leaves at 7")]
        self.assertEqual(audit.compare(cue, cue)[0][1], "Similar")
        self.assertTrue(audit.compare(late, cue)[0][1].startswith("Possible offset"))
        self.assertEqual(audit.compare(wrong, cue)[0][1], "Number or negation")
        self.assertEqual(audit.compare([], cue)[0][1], "Whisper only")
        self.assertEqual(audit.compare(cue, [])[0][1], "Existing only")
        self.assertNotIn("<script>", audit.section("<script>", audit.compare(cue, [])))
