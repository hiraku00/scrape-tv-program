import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from bs4 import BeautifulSoup

import core.output as co
import core.watch_list_api as api
from core.models import Episode
from core.utils import TWEET_MAX_LENGTH, count_tweet_length, split_program_block
from scrapers.nhk import NHKScraper


class NHKTitleTest(unittest.TestCase):
    def setUp(self):
        self.scraper = NHKScraper([])

    def _anchor(self, *texts):
        html = "<a>" + "".join(f"<p>{t}</p>" for t in texts) + "</a>"
        return BeautifulSoup(html, "html.parser").a

    def test_strips_program_name_only_before_separator(self):
        strip = self.scraper._strip_program_name
        self.assertEqual(strip("時論公論「円安」", "時論公論"), "「円安」")
        self.assertEqual(strip("時論公論+ 解説", "時論公論"), "時論公論+ 解説")
        self.assertEqual(strip("所さん！事件ですよ：詐欺", "所さん!事件ですよ"), "詐欺")

    def test_anchor_with_three_paragraphs(self):
        a = self._anchor("番組名の見出し", "回のタイトル", "あらすじ")
        self.assertEqual(self.scraper._extract_title_from_anchor(a, "番組"), ("番組名の見出し", "回のタイトル"))

    def test_anchor_skips_name_and_date(self):
        a = self._anchor("所さん！事件ですよ", "2026年12月7日")
        self.assertEqual(
            self.scraper._extract_title_from_anchor(a, "所さん!事件ですよ"),
            ("所さん!事件ですよ", "2026年12月7日"),
        )

    def test_detail_page_title(self):
        soup = BeautifulSoup('<meta property="og:title" content="回のタイトル - 番組！ - NHK">', "html.parser")
        self.assertEqual(self.scraper._extract_title_from_detail(soup, "番組!"), ("番組！", "回のタイトル"))


class NHKAnnouncementLinkTest(unittest.TestCase):
    """「トピックス」欄の告知リンクは、文言ではなく詳細ページからタイトルと時刻を取る。"""

    SERIES = ('<a href="/tv/x/ep/AAA">再放送決定！総合 １２月１２日（土）１５時０５分～ 前編後編</a>'
              '<a href="/tv/x/ep/BBB">👉次回は12月12日放送「後編」です</a>'
              '<a href="/tv/x/ep/BBB"><p>番組 後編</p><p>12月12日 午後4:00 30分</p></a>')

    def fetch(self, detail_start):
        event = {"id": "AAA", "detailedRecentEvent": {
            "startDate": f"{detail_start}T15:05:00+09:00", "endDate": f"{detail_start}T15:54:00+09:00"}}
        chunk = json.dumps("1:" + json.dumps(event))
        detail = ('<meta property="og:title" content="前編 | 番組 | NHK">'
                  f"<script>self.__next_f.push([1,{chunk}])</script>")
        pages = {"https://series": self.SERIES, "https://www.web.nhk/tv/x/ep/AAA": detail}
        with mock.patch("scrapers.nhk.requests.get", side_effect=lambda url, **_: mock.Mock(text=pages[url])):
            eps = NHKScraper([])._fetch_program("番組", "https://series", "NHK総合", datetime(2026, 12, 12))
        return [(e.url[-3:], e.title, e.broadcast_time) for e in eps]

    def test_uses_detail_page(self):
        self.assertEqual(self.fetch("2026-12-12"), [("BBB", "後編", "16:00-16:30"), ("AAA", "前編", "15:05-15:54")])

    def test_drops_announcement_without_broadcast_on_target_date(self):
        self.assertEqual(self.fetch("2026-12-05"), [("BBB", "後編", "16:00-16:30")])


class NHKDetailPageTest(unittest.TestCase):
    """一覧だけで足りない回は、詳細ページからタイトルと放送時間を補う。"""

    def fetch(self, listing, detail, target=datetime(2026, 12, 7)):
        def get(url, **_):
            if url == "https://series":
                return mock.Mock(text=listing)
            if detail is None:
                raise OSError("down")
            return mock.Mock(text=detail)
        scraper = NHKScraper([])
        with mock.patch("scrapers.nhk.requests.get", side_effect=get), mock.patch.object(scraper, "logger"):
            return [(e.title, e.broadcast_time)
                    for e in scraper._fetch_program("番組", "https://series", "NHK総合", target)]

    NO_TITLE = '<a href="/x/ep/A"><p>番組</p>12月7日 ( 月 ) 午後4:00</a>'

    def test_fills_title_and_time(self):
        detail = '<title>回の題 | 番組 | NHK</title><p class="f1yrc8pc">午後4:00-午後4:29</p>'
        self.assertEqual(self.fetch(self.NO_TITLE, detail), [("回の題", "16:00-16:29")])

    def test_keeps_listing_when_detail_is_unavailable(self):
        listing = '<a href="/x/ep/A"><p>番組</p><p>回の題</p>12月7日 ( 月 ) 午後4:00</a>'
        self.assertEqual(self.fetch(listing, None), [("回の題", "16:00")])
        self.assertEqual(self.fetch(self.NO_TITLE, None), [("(タイトル未取得)", "16:00")])

    def test_rerun_uses_embedded_time(self):
        event = {"id": "A", "detailedRecentEvent": {
            "startDate": "2026-12-07T01:10:00+09:00", "endDate": "2026-12-07T02:00:00+09:00"}}
        chunk = json.dumps("1:" + json.dumps(event))
        listing = ('<a href="/x/ep/A"><p>番組</p><p>回の題</p>50分 初回放送日 2026年1月5日 ( 月 ) 午後9:00</a>'
                   f"<script>self.__next_f.push([1,{chunk}])</script>")
        self.assertEqual(self.fetch(listing, None), [("回の題", "01:10-02:00")])
        self.assertEqual(self.fetch(listing, None, datetime(2026, 12, 8)), [])

    def test_confirmed_broadcast_wins_over_stale_schedule(self):
        # 同じ枠に、差し替え前の回の予定が残っていることがある
        slot = {"startDate": "2026-12-07T21:00:00+09:00", "endDate": "2026-12-07T21:50:00+09:00"}
        data = [{"id": "STALE", "detailedComingEvent": slot}, {"id": "AIRED", "detailedRecentEvent": slot}]
        html = f"self.__next_f.push([1,{json.dumps('1:' + json.dumps(data))}])"
        self.assertEqual(NHKScraper([])._extract_event_times(html, datetime(2026, 12, 7)), {"AIRED": "21:00-21:50"})

    def test_description_is_last_resort(self):
        soup = BeautifulSoup('<meta property="og:description" content="番組エピソードです">'
                             '<meta name="description" content="回の説明">', "html.parser")
        self.assertEqual(NHKScraper([])._extract_title_from_detail(soup, "番組"), ("番組", "回の説明"))


class SplitProgramBlockTest(unittest.TestCase):
    def test_keeps_every_item_and_respects_limit(self):
        items = "".join(f"\n・{'あ' * 40}{i}\nhttps://example.com/{i}" for i in range(6))
        tweets = split_program_block("●番組(NHK総合)" + items, "見出し\n\n")
        self.assertGreater(len(tweets), 1)
        self.assertTrue(all(count_tweet_length(t) <= TWEET_MAX_LENGTH for t in tweets))
        self.assertEqual(sum(t.count("https://") for t in tweets), 6)


class WriteAndParseTest(unittest.TestCase):
    def test_round_trip(self):
        episodes = [
            Episode("番組A", "NHK総合", "回1", "https://example.com/1", "21:00-21:50"),
            Episode("番組B (特集)", "BS-TBS", "回2", "", ""),
        ]
        with tempfile.TemporaryDirectory() as d:
            out_file, _ = co.write_output(Path(d), "20261207", episodes)
            self.assertEqual(co.parse_output(out_file.read_text(encoding="utf-8")), episodes)


class WatchListDedupTest(unittest.TestCase):
    def test_skips_registered_items(self):
        fixed = "https://www.web.nhk/tv/pl/series-tep-A/ep/ABC123"
        shared = "https://example.com/archive"
        existing = {f"2026-12-01:{fixed}", f"2026-12-01:{shared}"}
        episodes = [
            Episode("A", "NHK総合", "再放送", fixed),     # 回に固有のURLは日付が違っても重複
            Episode("B", "BS-TBS", "別の日", shared),     # 共有URLは日付が違えば登録
            Episode("C", "テレ東", "URL無し", ""),
        ]
        sent = []

        def fake_post(_base, items):
            sent.extend(items)
            return {"created": len(items)}

        with mock.patch.object(api, "_fetch_existing_external_ids", return_value=existing), \
                mock.patch.object(api, "_post_import", side_effect=fake_post):
            result = api.append_episodes_to_watch_list(episodes, "2026-12-07", api_url="https://wl.example.com")

        self.assertEqual([i["title"] for i in sent], ["別の日", "URL無し"])
        self.assertEqual(result, {"created": 2, "skipped": 1, "errors": 0})


if __name__ == "__main__":
    unittest.main()
