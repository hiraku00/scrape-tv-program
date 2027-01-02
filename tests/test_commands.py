"""append / merge / open / gather の、ファイルを読んでから書くまでの流れを確かめる。"""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import actions.append_watch_list as append
import actions.gather as gather
import actions.merge as merge
import actions.open as open_action
import core.output as co
from core.models import Episode
from core.watch_list_api import WatchListApiError
from scrapers.bstbs import BSTBSScraper
from scrapers.nhk_one import extract_episodes
from scrapers.tvtokyo import TVTokyoScraper
from scrapers.x_nhkbs1 import build_search_url

DATE = "20261207"


class CommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "output"
        self.out.mkdir()
        self.log = mock.Mock()
        patchers = [mock.patch.object(m, "OUTPUT_DIR", self.out) for m in (co, gather, merge)]
        patchers += [mock.patch.object(m, "setup_logger", return_value=self.log)
                     for m in (append, gather, merge, open_action)]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, *episodes, date=DATE, folder=None):
        co.write_output(folder or self.out, date, list(episodes))

    def read(self, path):
        return co.parse_output(path.read_text(encoding="utf-8"))


class AppendTest(CommandTest):
    EPISODE = Episode("番組", "NHK総合", "回", "https://x/1", "21:00")

    def run_append(self, **kwargs):
        with mock.patch.object(append, "append_episodes_to_watch_list", **kwargs) as send:
            return append.run_append_watch_list(DATE), send

    def test_sends_file_content(self):
        self.write(self.EPISODE)
        ok, send = self.run_append(return_value={"created": 1, "skipped": 0, "errors": 0})
        self.assertTrue(ok)
        send.assert_called_once_with([self.EPISODE], "2026-12-07")

    def test_failures_are_reported(self):
        self.write(self.EPISODE)
        self.assertFalse(self.run_append(return_value={"created": 0, "skipped": 0, "errors": 1})[0])
        self.assertFalse(self.run_append(side_effect=WatchListApiError("down"))[0])
        self.assertIn("down", self.log.error.call_args.args[0])

    def test_empty_file_is_not_sent(self):
        (self.out / f"{DATE}.txt").write_text("見出しだけ\n", encoding="utf-8")
        ok, send = self.run_append()
        self.assertFalse(ok)
        send.assert_not_called()


class MergeCommandTest(CommandTest):
    X = {"program_name": "英雄たちの選択", "channel": "NHK BS", "title": "水野忠邦", "url": build_search_url("q"),
         "broadcast_time": "17:00", "tweet_url": "t1", "search_query": "q"}

    def write_x(self, *episodes):
        path = co.x_json_path(DATE)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"episodes": episodes}), encoding="utf-8")

    def test_merges_into_archived_file_and_is_idempotent(self):
        archived = co.archive_dir(DATE)
        self.write(Episode("WBS", "テレ東", "特集", "https://x/wbs", "22:00-22:58"),
                   Episode("英雄たちの選択", "NHK BS", "水野忠邦", "https://x/ep/A", "17:00"), folder=archived)
        self.write_x(self.X)
        self.assertTrue(merge.run_merge(DATE))
        first = (archived / f"{DATE}.txt").read_text(encoding="utf-8")
        self.assertEqual([(e.program_name, e.url) for e in self.read(archived / f"{DATE}.txt")],
                         [("英雄たちの選択", "https://x/ep/A"), ("WBS", "https://x/wbs")])
        self.assertTrue(merge.run_merge(DATE))
        self.assertEqual((archived / f"{DATE}.txt").read_text(encoding="utf-8"), first)
        self.assertFalse((self.out / f"{DATE}.txt").exists())

    def test_without_gather_result(self):
        self.write_x(self.X)
        self.assertTrue(merge.run_merge(DATE))
        self.assertEqual([e.title for e in self.read(self.out / f"{DATE}.txt")], ["水野忠邦"])

    def test_nothing_to_merge(self):
        self.write_x()
        self.assertFalse(merge.run_merge(DATE))


class OpenCommandTest(CommandTest):
    def test_opens_every_url(self):
        self.write(Episode("A", "NHK", "回1", "https://x/1", "21:00"), Episode("B", "NHK", "回2", "https://x/2", "22:00"))
        with mock.patch.object(open_action.webbrowser, "open") as browser:
            self.assertTrue(open_action.run_open(DATE))
        self.assertEqual([c.args[0] for c in browser.call_args_list], ["https://x/1", "https://x/2"])

    def test_no_url(self):
        self.write(Episode("A", "NHK", "回1", "", "21:00"))
        with mock.patch.object(open_action.webbrowser, "open") as browser:
            self.assertFalse(open_action.run_open(DATE))
        browser.assert_not_called()


class GatherCommandTest(CommandTest):
    def test_splits_long_program_and_archives_previous_day(self):
        self.write(Episode("昨日", "NHK", "回", "https://x/0"), date="20261206")
        episodes = [Episode("番組", "NHK総合", "あ" * 60 + str(i), f"https://x/{i}", "21:00") for i in range(4)]
        scraper = mock.Mock(failures=[])
        scraper.scrape.return_value = episodes
        with mock.patch.object(gather, "SCRAPERS", [("nhk", mock.Mock(return_value=scraper))]):
            self.assertTrue(gather.run_gather(DATE))
        self.assertEqual(self.read(self.out / f"{DATE}.txt"), episodes)
        self.assertEqual(self.read(self.out / f"{DATE}.raw.txt"), episodes)
        self.assertTrue((self.out / "2612" / "20261206.txt").exists())
        self.assertFalse((self.out / "20261206.txt").exists())


class ScrapeEntryPointTest(unittest.TestCase):
    """設定ファイルの形のまま、各スクレイパーの入口から呼べること。"""

    def test_bstbs_reads_date_without_spans(self):
        html = ('<div class="shitenmatomeArea"><p class="date">12月7日(月)</p>'
                '<div class="descriptionArea"><h2>回の 題</h2></div></div>')
        scraper = BSTBSScraper([{"name": "報道1930", "channel": "BS-TBS", "time": "19:30-20:54", "url": "https://x"}])
        with mock.patch("scrapers.bstbs.requests.get", return_value=mock.Mock(text=html)), \
                mock.patch.object(scraper, "logger"):
            self.assertEqual(scraper.scrape(datetime(2026, 12, 7), 0.0),
                             [Episode("報道1930", "BS-TBS", "回の題", "https://x", "19:30-20:54")])

    def test_tvtokyo_connection_error_is_failure(self):
        scraper = TVTokyoScraper([{"name": "WBS", "channel": "テレ東", "time": "22:00-22:58", "urls": ["https://x"]}])
        with mock.patch("scrapers.tvtokyo.requests.get", side_effect=OSError("down")), \
                mock.patch.object(scraper, "logger"):
            self.assertEqual(scraper.scrape(datetime(2026, 12, 7), 0.0), [])
        self.assertEqual(len(scraper.failures), 1)


class ExtractEpisodesTest(unittest.TestCase):
    def test_merges_duplicated_entries(self):
        event = {"startDate": "2026-12-09T21:00:00+09:00", "endDate": "2026-12-09T21:45:00+09:00"}
        data = {"list": [{"id": "A", "detailedRecentEvent": event},
                         {"id": "A", "name": "回の題", "detailedRecentEvent": event, "detailedComingEvent": None},
                         {"id": "B", "name": "放送情報なし"}]}
        chunk = json.dumps("1:" + json.dumps(data) + "\n2:[壊れたJSON\n3:\"文字列\"")
        [episode] = extract_episodes(f"<script>self.__next_f.push([1,{chunk}])</script>")
        self.assertEqual((episode.id, episode.name, episode.events),
                         ("A", "回の題", [(event["startDate"], event["endDate"])]))


if __name__ == "__main__":
    unittest.main()
