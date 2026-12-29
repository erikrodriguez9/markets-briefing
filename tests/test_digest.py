import json
import unittest
from types import SimpleNamespace
from unittest import mock

import briefing
from mb.digest import Story, digest_request, gather_stories, group_bullets, outlet_name

STORIES = [Story("The New York Times", "Fed holds", "Rates steady.", "https://nyt/1"),
           Story("Financial Times", "Oil up", "", "https://ft/1"),
           Story("Bloomberg Markets", "Dollar dips", "", "https://bb/1"),
           Story("Financial Times", "Gold", "", "https://ft/2")]


class DigestTests(unittest.TestCase):
    def test_outlet_names(self):
        self.assertEqual(outlet_name("Financial Times (FT)"), "Financial Times")
        self.assertEqual(outlet_name("Financial Times (FT) – Markets"), "Financial Times")
        self.assertEqual(outlet_name("The Economist"), "The Economist")

    def test_gather_merges_sections_and_skips_bad_links(self):
        def feed(label, *links):
            return SimpleNamespace(label=label, items=[
                SimpleNamespace(title="t", summary="s", link=link) for link in links])

        article = SimpleNamespace(title="n", abstract="a", url="https://nyt/1")
        stories = gather_stories([article], [
            feed("Financial Times (FT)", "https://ft/1", "", "javascript:x"),
            feed("Financial Times (FT) – Markets", "https://ft/2")])
        self.assertEqual([(s.outlet, s.url) for s in stories], [
            ("The New York Times", "https://nyt/1"), ("Financial Times", "https://ft/1"),
            ("Financial Times", "https://ft/2")])

    def test_request_numbers_stories_from_one(self):
        text = digest_request("Script.", STORIES)
        self.assertIn("[1] The New York Times: Fed holds\nRates steady.", text)
        self.assertIn("[4] Financial Times: Gold", text)

    def test_groups_by_source_and_ignores_unknown_or_repeated_stories(self):
        groups = group_bullets({"bullets": [
            {"story": 4, "text": "Gold rose."}, {"story": 1, "text": "Fed held."},
            {"story": 9, "text": "Invented."}, {"story": 0, "text": "Invented."},
            {"story": 1, "text": "Again."}, {"story": 2, "text": "Oil rose."}]}, STORIES)
        self.assertEqual([(g["source"], [i["url"] for i in g["items"]]) for g in groups], [
            ("The New York Times", ["https://nyt/1"]),
            ("Financial Times", ["https://ft/2", "https://ft/1"])])
        self.assertEqual(groups[0]["items"][0],
                         {"text": "Fed held.", "title": "Fed holds", "url": "https://nyt/1"})

    def test_bad_reply_is_a_summary_error(self):
        for reply in ("{\"bullets\": [", json.dumps({"other": 1}), json.dumps([])):
            with mock.patch("briefing.ask_claude", return_value=reply):
                with self.assertRaises(briefing.SummaryError):
                    briefing.make_digest("Script.", STORIES)

    def test_timeout_is_a_summary_error(self):
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "x"}), \
                mock.patch("briefing.urllib.request.urlopen", side_effect=TimeoutError("slow")):
            with self.assertRaisesRegex(briefing.SummaryError, "slow"):
                briefing.ask_claude("s", "c")


if __name__ == "__main__":
    unittest.main()
