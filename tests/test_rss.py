import contextlib
import http.client
import io
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import mock

import briefing
from mb import rss
from mb.rss import FeedItem, SourceResult, _clean, recent, render_section

NOW = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)


def item(title="story", hours_old=1.0, dated=True):
    published = NOW - timedelta(hours=hours_old) if dated else None
    return FeedItem(
        source="FT", title=title, summary="", link="https://x/y", published=published,
    )


class CleanTests(unittest.TestCase):
    def test_strips_tags_and_entities(self):
        self.assertEqual(_clean("<p>Yen &amp; yuan  jump</p>"), "Yen & yuan jump")

    def test_none_is_empty(self):
        self.assertEqual(_clean(None), "")


class RecentTests(unittest.TestCase):
    def test_keeps_only_items_within_window(self):
        items = [item("fresh", 2), item("stale", 30)]
        kept = recent(items, now=NOW, max_age_hours=24.0)
        self.assertEqual([i.title for i in kept], ["fresh"])

    def test_drops_undated_items(self):
        kept = recent([item("no date", dated=False)], now=NOW)
        self.assertEqual(kept, [])

    def test_sorted_newest_first(self):
        items = [item("older", 10), item("newer", 1)]
        self.assertEqual([i.title for i in recent(items, now=NOW)], ["newer", "older"])


class RenderSectionTests(unittest.TestCase):
    def test_labels_source_and_lists_items(self):
        res = SourceResult("The Economist", "https://e/rss.xml", [item("Rates in focus", 3)], None)
        out = render_section(res, now=NOW)
        self.assertIn("SOURCE: THE ECONOMIST — RSS, last 24h", out)
        self.assertIn("Rates in focus", out)

    def test_empty_source_still_labeled(self):
        res = SourceResult("The Economist", None, [], "HTTP 403")
        out = render_section(res, now=NOW)
        self.assertIn("SOURCE: THE ECONOMIST", out)
        self.assertIn("No items in the last 24 hours.", out)
        self.assertIn("HTTP 403", out)


class LookbackTests(unittest.TestCase):
    TZ = timezone(timedelta(hours=1))

    def test_monday_reaches_friday_evening(self):
        for hour, minute in ((0, 5), (9, 0), (23, 30)):
            now = datetime(2027, 1, 4, hour, minute, tzinfo=self.TZ)
            start = now - timedelta(hours=rss.lookback_hours(now))
            self.assertEqual(start, datetime(2027, 1, 1, 18, 0, tzinfo=self.TZ))

    def test_other_days_look_back_24_hours(self):
        for day in range(5, 11):  # Tuesday to Sunday
            now = datetime(2027, 1, day, 9, 0, tzinfo=self.TZ)
            self.assertEqual(rss.lookback_hours(now), 24)

    def test_monday_briefing_uses_the_longer_window(self):
        now = datetime(2027, 1, 4, 9, 0, tzinfo=self.TZ)
        result = SourceResult("A", "https://a", [replace(item("weekend"), published=now)], None)
        with mock.patch("briefing.collect_rss", return_value=[result]) as collect:
            text, _ = briefing.build_briefing_text("NYT", now=now)
        self.assertEqual(collect.call_args.kwargs["max_age_hours"], 63)
        self.assertIn("SOURCE: A — RSS, last 63h", text)


class CollectTests(unittest.TestCase):
    def collect(self, sources, **kwargs):
        """Run collect() with ``{label: items, or an exception to raise}``."""
        def parse(raw, label):
            return sources[label]

        def fetch(url, timeout):
            if isinstance(sources[url], Exception):
                raise sources[url]
            return b""

        feeds = {label: (label,) for label in sources}
        with mock.patch.object(rss, "SOURCE_FEEDS", feeds), \
                mock.patch.object(rss, "_fetch", fetch), mock.patch.object(rss, "_parse", parse):
            return rss.collect(NOW, **kwargs)

    @staticmethod
    def story(title, hours_old=1.0, link=None):
        return replace(item(title, hours_old), link=link or f"https://x/{title}")

    def test_repeats_are_used_once(self):
        a, b = self.collect({
            "A": [self.story("one", link="https://x/1"), self.story("Two")],
            "B": [self.story("one, reworded", link="https://x/1"), self.story("two", link="https://y"),
                  self.story("three")]})
        self.assertEqual([i.title for i in a.items], ["one", "Two"])
        self.assertEqual([i.title for i in b.items], ["three"])

    def test_keeps_newest_up_to_limit(self):
        res, = self.collect({"A": [self.story(f"s{n}", n / 2) for n in range(30, 0, -1)]})
        self.assertEqual([i.title for i in res.items],
                         [f"s{n}" for n in range(1, rss.MAX_ITEMS + 1)])

    def test_monday_window_allows_more_stories(self):
        stories = [self.story(f"s{n}", n) for n in range(1, 60)]
        res, = self.collect({"A": stories}, max_age_hours=64)
        self.assertEqual(len(res.items), rss.MAX_ITEMS_MONDAY)

    def test_long_summary_is_shortened(self):
        res, = self.collect({"A": [replace(self.story("s"), summary="word " * 500)]})
        self.assertLessEqual(len(res.items[0].summary), rss.MAX_SUMMARY_CHARS)
        self.assertTrue(res.items[0].summary.endswith("word …"))

    def test_order_is_fixed_and_failures_are_isolated(self):
        out = self.collect({
            "A": http.client.IncompleteRead(b""), "B": [self.story("b")],
            "C": TimeoutError("slow"), "D": [self.story("d")]})
        self.assertEqual([r.label for r in out], ["A", "B", "C", "D"])
        self.assertEqual([len(r.items) for r in out], [0, 1, 0, 1])
        self.assertIsNone(out[0].feed_url)

    def test_quiet_source_is_left_out_but_failed_one_is_reported(self):
        results = [SourceResult("Quiet", "https://q", [], None),
                   SourceResult("Broken", None, [], "HTTP 500"),
                   SourceResult("Busy", "https://b", [item("news")], None)]
        err = io.StringIO()
        with mock.patch("briefing.collect_rss", return_value=results), \
                contextlib.redirect_stderr(err):
            text, _ = briefing.build_briefing_text("NYT", now=NOW)
        self.assertNotIn("QUIET", text)
        self.assertIn("SOURCE: BROKEN", text)
        self.assertIn("SOURCE: BUSY", text)
        self.assertIn("note: Quiet: nothing new", err.getvalue())
        self.assertIn("warning: Broken: feed failed (HTTP 500)", err.getvalue())


if __name__ == "__main__":
    unittest.main()
