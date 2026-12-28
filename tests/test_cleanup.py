import tempfile
import unittest
from pathlib import Path

from mb.cleanup import apply_plan, make_plan


def run(start, briefing=None):
    body = f"wrote audio to audio/briefing_{briefing}.mp3\nscript é\n" if briefing else "error: x\n"
    return f"{start} 09:00:00 === START ===\n{body}{start} 09:01:00 === EXIT ===\n"


class CleanupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "audio").mkdir()
        (self.root / "logs").mkdir()
        self.log = self.root / "logs" / "briefing.log"
        self.log.write_text("", encoding="utf-8")

    def add(self, *days, data=b"mp3"):
        for day in days:
            (self.root / "audio" / f"briefing_{day}.mp3").write_bytes(data)

    def names(self):
        return sorted(p.name for p in (self.root / "audio").iterdir())

    def test_keeps_newest_dates_across_gaps(self):
        self.add("2026-01-05", "2026-02-10", "2026-03-20", "2026-03-21")
        apply_plan(make_plan(self.root, 3))
        self.assertEqual(self.names(), [
            "briefing_2026-02-10.mp3", "briefing_2026-03-20.mp3", "briefing_2026-03-21.mp3"])

    def test_plan_alone_changes_nothing(self):
        self.add("2026-01-01", "2026-01-02")
        self.log.write_text(run("2026-01-01", "2026-01-01"), encoding="utf-8")
        before = self.log.read_bytes()
        plan = make_plan(self.root, 1)
        self.assertEqual((len(plan.audio), len(plan.runs)), (1, 1))
        self.assertEqual(len(self.names()), 2)
        self.assertEqual(self.log.read_bytes(), before)

    def test_fewer_than_limit_removes_nothing(self):
        self.add("2026-01-02")
        self.log.write_text(run("2026-01-01"), encoding="utf-8")
        plan = make_plan(self.root, 5)
        self.assertEqual((plan.audio, plan.runs), ([], []))

    def test_log_follows_briefing_date(self):
        # A run just after midnight can save under the previous (UTC) date.
        self.add("2026-01-01", "2026-01-02", "2026-01-05")
        kept = run("2026-01-03", "2026-01-02") + run("2026-01-05", "2026-01-05") + run("2026-01-06")
        self.log.write_text(
            run("2026-01-01") + run("2026-01-02", "2026-01-01") + kept, encoding="utf-8")
        apply_plan(make_plan(self.root, 2))
        self.assertEqual(self.log.read_text(encoding="utf-8"), kept)

    def test_removes_old_subtitles(self):
        self.add("2026-01-01", "2026-01-02")
        for name in ("briefing_2026-01-01.json", "briefing_2026-01-02.json", "notes.json"):
            (self.root / "audio" / name).write_text("x")
        apply_plan(make_plan(self.root, 1))
        self.assertEqual(self.names(), [
            "briefing_2026-01-02.json", "briefing_2026-01-02.mp3", "notes.json"])

    def test_subtitles_do_not_count_as_briefings(self):
        self.add("2026-01-01")
        (self.root / "audio" / "briefing_2026-01-02.json").write_text("x")
        self.assertEqual(make_plan(self.root, 1).audio, [])

    def test_ignores_other_files(self):
        self.add("2026-01-01", "2026-01-02", "2026-99-99")
        others = ["notes.txt", "briefing_2025-01-01.mp3.bak", "my_briefing_2025-01-01.mp3"]
        for name in others:
            (self.root / "audio" / name).write_text("x")
        apply_plan(make_plan(self.root, 1))
        self.assertEqual(self.names(), sorted(
            others + ["briefing_2026-01-02.mp3", "briefing_2026-99-99.mp3"]))

    def test_empty_audio_does_not_count(self):
        self.add("2026-01-01")
        self.add("2026-01-02", data=b"")
        self.assertEqual(make_plan(self.root, 1).audio, [])

    def test_rejects_zero(self):
        with self.assertRaises(ValueError):
            make_plan(self.root, 0)


if __name__ == "__main__":
    unittest.main()
