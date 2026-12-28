import contextlib
import io
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import briefing


class AudioTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "briefing_2026-01-02.mp3"
        patcher = mock.patch("briefing.shutil.which", side_effect=lambda n: f"/bin/{n}")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_hung_say_fails_and_keeps_existing_audio(self):
        self.path.write_bytes(b"earlier")

        def hang(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

        with mock.patch("briefing.subprocess.run", side_effect=hang), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertFalse(briefing._say_to_mp3("hello", str(self.path)))
        self.assertIn("timed out", err.getvalue())
        self.assertEqual(self.path.read_bytes(), b"earlier")

    def test_success_leaves_only_the_mp3(self):
        def fake(cmd, **kwargs):
            if cmd[0] != "say":
                Path(cmd[-1]).write_bytes(b"mp3")

        with mock.patch("briefing.subprocess.run", side_effect=fake):
            self.assertTrue(briefing._say_to_mp3("hello", str(self.path)))
        self.assertEqual([p.name for p in self.path.parent.iterdir()], [self.path.name])

    def test_file_uses_local_date(self):
        # 00:30 on the 30th in UTC+1 is still the 29th in UTC.
        now = datetime(2026, 10, 30, 0, 30, tzinfo=timezone(timedelta(hours=1)))
        with mock.patch("briefing._say_to_mp3", return_value=True):
            path = briefing.text_to_speech("hi", out_dir=str(self.path.parent), now=now)
        self.assertTrue(path.endswith("briefing_2026-10-30.mp3"))


if __name__ == "__main__":
    unittest.main()
