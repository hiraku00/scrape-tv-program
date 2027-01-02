"""2027-01の総点検で見つけた不具合の再発防止テスト。"""

import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import requests

import actions.gather as gather
import actions.post as post
import core.output as co
import main
from actions.xsearch import _carry_over
from core.models import Episode
from core.utils import split_program_block
from scrapers.bstbs import BSTBSScraper
from scrapers.nhk import NHKScraper, parse_listing_schedule
from scrapers.tvtokyo import TVTokyoScraper
from scrapers.x_nhkbs1 import XEpisode


class TempOutputTest(unittest.TestCase):
    """OUTPUT_DIR を一時フォルダに差し替え、画面出力を抑える。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "output"
        self.out.mkdir()
        for patcher in (mock.patch.object(co, "OUTPUT_DIR", self.out),
                        mock.patch.object(gather, "OUTPUT_DIR", self.out),
                        mock.patch("builtins.print")):
            patcher.start()
            self.addCleanup(patcher.stop)


class BSTBSTest(unittest.TestCase):
    @staticmethod
    def _block(m, d):
        return (f'<div class="shitenmatomeArea"><p class="date"><span>{m}</span>月<span>{d}</span>日</p>'
                f'<div class="descriptionArea"><h2>{m}/{d}の回</h2></div></div>')

    def _titles(self, html, target):
        with mock.patch("scrapers.bstbs.requests.get", return_value=mock.Mock(text=html)):
            return [e.title for e in BSTBSScraper([])._fetch_program("報道1930", "u", "BS-TBS", "", target)]

    def test_year_boundary(self):
        html = self._block(1, 4) + self._block(12, 31) + self._block(12, 30)
        self.assertEqual(self._titles(html, datetime(2026, 12, 31)), ["12/31の回"])
        self.assertEqual(self._titles(html, datetime(2027, 1, 4)), ["1/4の回"])
        self.assertEqual(self._titles(html, datetime(2026, 12, 29)), [])


class ListingScheduleTest(unittest.TestCase):
    def check(self, text, expected_date, expected_time):
        self.assertEqual(parse_listing_schedule(text, 2027), (expected_date, expected_time))

    def test_duration_at_head(self):
        self.check("1時間13分 番組 視聴者投票1位 初回放送日 2026年12月30日 ( 水 ) 午後7:30",
                   date(2026, 12, 30), "19:30-20:43")

    def test_start_and_end(self):
        self.check("時論公論 1月4日 ( 月 ) 午後11:50 〜 午前0:00 説明", date(2027, 1, 4), "23:50-00:00")

    def test_numbers_in_title_and_description_are_ignored(self):
        self.check("30分 番組 救出までの5時間 1941年12月8日 7:55の真実 初回放送日 2026年12月7日 ( 月 ) 午後4:00 残り3分",
                   date(2026, 12, 7), "16:00-16:30")
        self.check("番組 100分の1秒 初回放送日 2027年1月8日 ( 金 ) 午後10:30 あと5時間", date(2027, 1, 8), "22:30")

    def test_invalid_date_does_not_crash(self):
        self.check("番組 2月29日 ( 月 ) 午後4:00", None, "16:00")


class FailureReportTest(TempOutputTest):
    def test_network_error_is_reported_as_failure(self):
        config = [{"name": "番組", "url": "https://x", "channel": "NHK総合"}]
        scraper = NHKScraper(config)
        with mock.patch("scrapers.nhk.requests.get", side_effect=requests.ConnectionError("down")), \
                mock.patch.object(scraper, "logger") as logger:
            self.assertEqual(scraper.scrape(datetime(2026, 12, 7), 0.0), [])
        self.assertEqual(scraper.failures, ["番組: down"])
        self.assertIn("取得失敗", logger.info.call_args.args[0])

    def test_tvtokyo_reports_404_and_missing_data(self):
        scraper = TVTokyoScraper([])
        pages = [mock.Mock(status_code=404), mock.Mock(status_code=200, text="<html></html>")]
        with mock.patch("scrapers.tvtokyo.requests.get", side_effect=pages), mock.patch.object(scraper, "logger"):
            scraper._fetch_program("WBS", ["https://a", "https://b"], "テレ東", "", datetime(2026, 12, 7))
        self.assertEqual(len(scraper.failures), 2)

    def test_tvtokyo_extracts_target_date(self):
        data = {"props": {"pageProps": {"items": [
            {"broadcast_date": "2026/12/07", "episode_name": "特集", "episode_id": 1, "disp_broadcast_time": "22:00:00"},
            {"broadcast_date": "2026/12/06", "episode_name": "前日", "episode_id": 2}]}}}
        html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
        with mock.patch("scrapers.tvtokyo.requests.get", return_value=mock.Mock(status_code=200, text=html)):
            eps = TVTokyoScraper([])._fetch_program("WBS", ["https://a"], "テレ東", "22:00-22:58", datetime(2026, 12, 7))
        self.assertEqual(eps, [Episode("WBS", "テレ東", "特集", "https://a/post_1", "22:00-22:58")])

    def test_one_broken_program_does_not_stop_others(self):
        scraper = NHKScraper([{"name": "壊れた番組"}, {"name": "番組"}])
        ok = Episode("番組", "NHK総合", "回", "https://x/1")
        with mock.patch.object(scraper, "logger"):
            result = scraper._scrape_programs(datetime(2026, 12, 7), 0.0, 1, 2, lambda p: p["name"],
                                              mock.Mock(side_effect=[ValueError("bad"), [ok]]))
        self.assertEqual(result, [ok])
        self.assertEqual(len(scraper.failures), 1)

    def _gather(self, episodes, failures):
        scraper = mock.Mock(failures=failures)
        scraper.scrape.return_value = episodes
        with mock.patch.object(gather, "SCRAPERS", [("nhk", mock.Mock(return_value=scraper))]), \
                mock.patch.object(gather, "setup_logger"):
            return gather.run_gather("20261207")

    def test_gather_result_distinguishes_failure_from_no_program(self):
        self.assertTrue(self._gather([], []))
        self.assertFalse(self._gather([], ["番組: down"]))

    def test_gather_backs_up_hand_edited_file(self):
        episodes = [Episode("番組", "NHK総合", "回", "https://x/1", "21:00")]
        self.assertTrue(self._gather(episodes, []))
        self._gather(episodes, [])
        self.assertFalse((self.out / "bk").exists())  # 同じ内容なら残さない
        (self.out / "20261207.txt").write_text("手で編集", encoding="utf-8")
        self._gather(episodes, [])
        [backup] = (self.out / "bk").iterdir()
        self.assertEqual(backup.read_text(encoding="utf-8"), "手で編集")


class EpisodeWithoutUrlTest(TempOutputTest):
    def test_round_trip_keeps_every_episode(self):
        episodes = [Episode("番組", "NHK", t, u, "21:00") for t, u in
                    [("回1", ""), ("回2", ""), ("回3", "https://x/3")]]
        path, _ = co.write_output(self.out, "20261207", episodes)
        text = path.read_text(encoding="utf-8")
        self.assertEqual(co.parse_output(text), episodes)
        self.assertEqual(len(post.build_tweets(text, datetime(2026, 12, 7))), 1)

    def test_split_keeps_episode_without_url(self):
        block = "●番組(NHK)\n" + "\n".join(f"・{'あ' * 50}{i}\nhttps://x/{i}" for i in range(3)) + "\n・URL無しの回"
        self.assertIn("・URL無しの回", "\n".join(split_program_block(block)))

    def test_header_without_parentheses(self):
        self.assertEqual(co.parse_output("●番組名だけ\n・回\nhttps://x/1\n"), [Episode("番組名だけ", "", "回", "https://x/1")])


class PostTest(TempOutputTest):
    ENV = {k: "test" for k in ("API_KEY", "API_SECRET", "ACCESS_TOKEN", "ACCESS_SECRET")}

    def setUp(self):
        super().setUp()
        self.file = self.out / "20261207.txt"
        self.write("回2")
        self.progress = self.out / "post_progress" / "20261207.json"

    def write(self, second, first="回1"):
        self.file.write_text(f"●A(NHK)\n・{first}\nhttps://x/1\n\n●B(NHK)\n・{second}\nhttps://x/2\n", encoding="utf-8")

    def run_post(self, results, **kwargs):
        client = mock.Mock()
        client.create_tweet.side_effect = [
            r if isinstance(r, Exception) else mock.Mock(data={"id": r}) for r in results]
        with mock.patch.dict("os.environ", self.ENV), mock.patch.object(post, "load_dotenv"), \
                mock.patch.object(post.tweepy, "Client", return_value=client), \
                mock.patch.object(post, "setup_logger"), mock.patch.object(post.time, "sleep"):
            ok = post.run_post("20261207", assume_yes=True, **kwargs)
        calls = [(c.kwargs["text"].split("\n・")[1].split("\n")[0], c.kwargs["in_reply_to_tweet_id"])
                 for c in client.create_tweet.call_args_list]
        return ok, calls

    def test_posts_thread_and_clears_progress(self):
        self.assertEqual(self.run_post(["10", "11"]), (True, [("回1", None), ("回2", "10")]))
        self.assertFalse(self.progress.exists())

    def test_resumes_after_failure(self):
        self.assertFalse(self.run_post(["10", RuntimeError("down")])[0])
        self.write("直した回2")  # まだ投稿していない部分は直してよい
        self.assertEqual(self.run_post(["11"]), (True, [("直した回2", "10")]))
        self.assertFalse(self.progress.exists())

    def test_refuses_to_resume_when_posted_part_was_edited(self):
        self.run_post(["10", RuntimeError("down")])
        self.write("回2", first="変えた回1")
        self.assertEqual(self.run_post([]), (False, []))
        self.assertTrue(self.run_post(["20", "21"], restart=True)[0])

    def test_too_long_tweet_stops_before_posting(self):
        self.write("あ" * 150)
        self.assertEqual(self.run_post([]), (False, []))


class CarryOverTest(unittest.TestCase):
    def test_keeps_previous_episode_missing_from_search_results(self):
        def ep(name, tweet):
            return XEpisode(name, "NHK BS", "回", "https://x/1", "21:00", tweet)
        previous = [ep("英雄たちの選択", "t1").to_dict(), ep("英雄たちの選択", "t2").to_dict()]
        self.assertEqual([e.tweet_url for e in _carry_over(previous, [ep("英雄たちの選択　選", "t2")])], ["t1"])


class ExitCodeTest(TempOutputTest):
    def test_missing_file_exits_with_error(self):
        for command in ("open", "append", "merge"):
            with self.subTest(command), self.assertRaises(SystemExit) as ctx:
                main.main([command, "20200101"])
            self.assertEqual(ctx.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
