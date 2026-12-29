import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import briefing
from mb import captions, player


class CaptionTests(unittest.TestCase):
    def test_sentences(self):
        self.assertEqual(
            captions.split_sentences(
                "GDP rose 3.4 percent in the U.S. Treasury data. Mr. Warsh agreed.\n\n"
                "“Is it over?” Not yet."),
            ["GDP rose 3.4 percent in the U.S. Treasury data.", "Mr. Warsh agreed.",
             "“Is it over?”", "Not yet."])

    def test_caption_pieces_fit_and_keep_every_word(self):
        text = "Investors who piled in, " * 12 + "are learning a harsh lesson."
        pieces = captions.split_caption(text)
        self.assertTrue(all(len(p) <= captions.MAX_CHARS for p in pieces))
        self.assertEqual(" ".join(pieces), text)

    def test_cues_are_contiguous_and_fill_the_audio(self):
        cues = captions.make_cues(["One. " * 30, "Two."], [6.0, 2.0], 4.0)
        self.assertEqual((cues[0]["start"], cues[-1]["end"]), (0, 4.0))
        self.assertEqual(cues[-1]["start"], 3.0)
        for a, b in zip(cues, cues[1:]):
            self.assertEqual(a["end"], b["start"])
            self.assertLess(a["start"], a["end"])

    def test_pause_separates_sentences(self):
        cues = captions.make_cues(["One.", "Two."], [2.0, 2.0], 5.0, pause=1.0)
        self.assertEqual([(c["start"], c["end"]) for c in cues], [(0, 2.0), (3.0, 5.0)])

    def test_hung_say_falls_back_to_text_length(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("mb.captions._audio_seconds", return_value=10.0), \
                mock.patch("mb.captions.subprocess.run",
                           side_effect=subprocess.TimeoutExpired("say", 1)), \
                contextlib.redirect_stderr(io.StringIO()):
            path = captions.write_captions("Up. Down.", Path(tmp) / "briefing_2026-01-02.mp3", [])
            cues = json.loads(path.read_text(encoding="utf-8"))["cues"]
        self.assertEqual([c["text"] for c in cues], ["Up.", "Down."])
        self.assertEqual(cues[-1]["end"], 10.0)

    def test_digest_is_saved_even_without_subtitles(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("mb.captions._audio_seconds", side_effect=ValueError("bad")), \
                contextlib.redirect_stderr(io.StringIO()):
            path = captions.write_captions("Up.", Path(tmp) / "b.mp3", [{"source": "A"}])
            saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"cues": [], "summary": [{"source": "A"}]})


class BuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "p.swift"
        self.source.write_text("x")
        self.app = Path(tmp.name) / "build" / "P.app"
        self.binary = self.app / "Contents" / "MacOS" / "BriefingPlayer"

    def test_builds_once_then_reuses_until_source_changes(self):
        def compile_(cmd, **kwargs):
            if cmd[0] == "swiftc":
                Path(cmd[-1]).write_text("binary")

        with mock.patch("mb.player.subprocess.run", side_effect=compile_) as run:
            player.build_app(self.source, self.app)
            self.assertTrue(self.binary.is_file())
            player.build_app(self.source, self.app)
            self.assertEqual(run.call_count, 2)  # swiftc + codesign, once
            later = self.binary.stat().st_mtime + 10
            os.utime(self.source, (later, later))
            player.build_app(self.source, self.app)
            self.assertEqual(run.call_count, 4)

    def test_failed_build_keeps_old_app(self):
        self.binary.parent.mkdir(parents=True)
        self.binary.write_text("old")
        os.utime(self.binary, (0, 0))
        with mock.patch("mb.player.subprocess.run",
                        side_effect=subprocess.CalledProcessError(1, "swiftc")):
            with self.assertRaises(subprocess.CalledProcessError):
                player.build_app(self.source, self.app)
        self.assertEqual(self.binary.read_text(), "old")


class MainTests(unittest.TestCase):
    def run_main(self, *flags, captions_error=None, player_error=None, digest_error=None):
        err = io.StringIO()
        with mock.patch("briefing.TopStoriesClient") as client, \
                mock.patch("briefing.build_briefing_text", return_value=("x", [])), \
                mock.patch("briefing.summarize_for_markets", return_value="Script."), \
                mock.patch("briefing.text_to_speech", return_value="a.mp3"), \
                mock.patch("briefing.write_captions", side_effect=captions_error) as written, \
                mock.patch("briefing.make_digest", side_effect=digest_error,
                           return_value=["digest"]), \
                mock.patch("briefing.open_player", side_effect=player_error) as opened, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            client.return_value.fetch.return_value = {"results": []}
            code = briefing.main(["--audio", *flags])
        self.written = written
        return code, err.getvalue(), opened

    def test_opens_only_with_flag(self):
        code, _, opened = self.run_main()
        self.assertEqual(code, 0)
        opened.assert_not_called()
        code, _, opened = self.run_main("--open")
        self.assertEqual(code, 0)
        opened.assert_called_once_with("a.mp3")

    def test_caption_failure_still_opens_player(self):
        code, err, opened = self.run_main("--open", captions_error=OSError("bad"))
        self.assertEqual(code, 0)
        self.assertIn("warning", err)
        opened.assert_called_once()

    def test_digest_failure_keeps_subtitles_and_player(self):
        code, err, opened = self.run_main("--open", digest_error=briefing.SummaryError("down"))
        self.assertEqual(code, 0)
        self.assertIn("warning: no bullet-point summary: down", err)
        self.written.assert_called_once_with("Script.", "a.mp3", [])
        opened.assert_called_once()

    def test_player_failure_does_not_fail_run(self):
        code, err, _ = self.run_main(
            "--open", player_error=subprocess.CalledProcessError(1, "swiftc"))
        self.assertEqual(code, 0)
        self.assertIn("warning", err)


if __name__ == "__main__":
    unittest.main()
