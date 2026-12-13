import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import actions.xsearch as xsearch
import core.output as co
from test_xsearch import TIMELINE

PREVIOUS = {
    "program_name": "世界のドキュメンタリー　選", "channel": "NHK BS", "title": "前回の回",
    "url": "https://www.web.nhk/tv/an/wdoc/ep/AAA", "broadcast_time": "23:00-23:45",
    "tweet_url": "https://x.com/NHK_BS1/status/1", "search_query": "",
}


class HtmlCleanupTest(unittest.TestCase):
    def test_removes_parsed_html_and_keeps_failed_one(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "output"
            with mock.patch.object(co, "OUTPUT_DIR", out), \
                    mock.patch.object(xsearch, "OUTPUT_DIR", out), \
                    mock.patch.object(xsearch, "setup_logger"), \
                    mock.patch.object(xsearch, "_fetch_series_episodes", return_value=[]), \
                    mock.patch.object(xsearch, "_ask_unresolved_urls", return_value=False):
                folder = co.x_dir("20261209")
                folder.mkdir(parents=True)
                parsed = folder / "20261209_heroes.html"
                failed = folder / "20261209_wdoc.html"
                parsed.write_text(TIMELINE, encoding="utf-8")
                failed.write_text("<html></html>", encoding="utf-8")
                json_path = co.x_json_path("20261209")
                json_path.write_text(json.dumps({"episodes": [PREVIOUS]}), encoding="utf-8")

                xsearch.run_xsearch("20261209", from_html=True)

                self.assertFalse(parsed.exists())
                self.assertTrue(failed.exists())
                episodes = json.loads(json_path.read_text(encoding="utf-8"))["episodes"]
                self.assertIn(PREVIOUS, episodes)


if __name__ == "__main__":
    unittest.main()
