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


class SearchFlowTest(unittest.TestCase):
    def test_searches_each_program_and_keeps_going_after_failure(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "output"
            pages = [None, "<html>ポストなし</html>", TIMELINE]
            with mock.patch.object(co, "OUTPUT_DIR", out), mock.patch.object(xsearch, "OUTPUT_DIR", out), \
                    mock.patch.object(xsearch, "setup_logger") as logger, \
                    mock.patch.object(xsearch, "resolve_positions", return_value={}), \
                    mock.patch.object(xsearch, "fetch_search_html", side_effect=pages) as fetch, \
                    mock.patch.object(xsearch.requests, "get", side_effect=OSError("down")), \
                    mock.patch("sys.stdin.isatty", return_value=False), mock.patch("builtins.print"):
                self.assertTrue(xsearch.run_xsearch("20261209"))
                saved = json.loads(co.x_json_path("20261209").read_text(encoding="utf-8"))["episodes"]
                html_files = [p.name for p in co.x_dir("20261209").glob("*.html")]
        self.assertEqual([c.args[0] for c in fetch.call_args_list],
                         ["英雄の選択 from:NHK_BS1", "アナザーストーリーズ from:NHK_BS1", "世界のドキュメンタリー from:NHK_BS1"])
        self.assertEqual([e["program_name"] for e in saved], ["英雄たちの選択"])
        self.assertTrue(xsearch.is_search_url(saved[0]["url"]))  # シリーズページが読めなければ検索URLを入れる
        self.assertEqual(html_files, ["20261209_another.html"])  # ポストを読めなかった分だけ残す
        self.assertEqual(logger.return_value.error.call_count, 2)

    def test_manual_url_survives_rerun(self):
        manual = {**PREVIOUS, "program_name": "英雄たちの選択", "url": "https://www.web.nhk/x/ep/MANUAL"}
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "output"
            with mock.patch.object(co, "OUTPUT_DIR", out), mock.patch.object(xsearch, "OUTPUT_DIR", out), \
                    mock.patch.object(xsearch, "setup_logger"), \
                    mock.patch.object(xsearch, "_fetch_series_episodes", return_value=[]), \
                    mock.patch("sys.stdin.isatty", return_value=False):
                co.x_dir("20261209").mkdir(parents=True)
                (co.x_dir("20261209") / "20261209_heroes.html").write_text(TIMELINE, encoding="utf-8")
                co.x_json_path("20261209").write_text(json.dumps({"episodes": [manual]}), encoding="utf-8")
                xsearch.run_xsearch("20261209", from_html=True)
                [episode] = json.loads(co.x_json_path("20261209").read_text(encoding="utf-8"))["episodes"]
        self.assertEqual((episode["url"], episode["search_query"]), (manual["url"], ""))
        self.assertIn("水野忠邦", episode["title"])  # URL以外は今回の結果を使う

    def test_from_html_without_saved_files_fails(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(co, "OUTPUT_DIR", Path(d)), \
                mock.patch.object(xsearch, "setup_logger"):
            self.assertFalse(xsearch.run_xsearch("20261209", from_html=True))
            self.assertFalse(co.x_json_path("20261209").exists())


if __name__ == "__main__":
    unittest.main()
