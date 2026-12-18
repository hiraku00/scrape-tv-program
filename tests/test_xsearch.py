import unittest
from datetime import date

from core.models import Episode
from actions.merge import merge_episodes
from scrapers.nhk_one import EpisodeInfo
from scrapers.x_nhkbs1 import (
    build_search_query,
    build_search_url,
    is_search_url,
    find_episode,
    parse_timeline_html,
    parse_tweet,
    to_x_episode,
)

PROGRAMS = [
    {"key": "heroes", "keyword": "英雄の選択", "name": "英雄たちの選択",
     "series_url": "https://www.web.nhk/tv/an/heroes/pl/series-tep-2QVXZQV7NM"},
    {"key": "another", "keyword": "アナザーストーリーズ", "name": "アナザーストーリーズ",
     "series_url": "https://www.web.nhk/tv/an/anotherstories/pl/series-tep-VWRZ1WWNYP"},
    {"key": "wdoc", "keyword": "世界のドキュメンタリー", "name": "世界のドキュメンタリー",
     "series_url": "https://www.web.nhk/tv/an/wdoc/pl/series-tep-WV2GPJ1YY9"},
]


def _article(status_id: str, iso: str, text: str, show_more: bool = False) -> str:
    more = '<button data-testid="tweet-text-show-more-link">さらに表示</button>' if show_more else ""
    return f"""
    <article data-testid="tweet">
      <div data-testid="User-Name"><span>NHK BS</span></div>
      <a href="/NHK_BS1/status/{status_id}"><time datetime="{iso}">12月9日</time></a>
      <div data-testid="tweetText"><span>{text}</span>
        <a href="/hashtag/nhkbs1">#nhkbs1</a></div>
      {more}
      <a href="https://t.co/DuyunjxI9e">www.web.nhk</a>
    </article>"""


TIMELINE = "<html><body>" + "".join([
    _article("1", "2026-12-09T07:57:26.000Z", "NHK BS1 12/09 17:00 英雄たちの選択　幕府を再び偉大に！水野忠邦の「天保の改革」 "),
    _article("2", "2026-12-07T11:57:26.000Z", "NHK BS1 12/07 21:00 英雄たちの選択　選　シリーズ　島の歴史旅　種子島〜戦国を変えたイノベーション〜 "),
    _article("1", "2026-12-09T07:57:26.000Z", "重複したポスト"),
]) + "</body></html>"


def _tweet(text, iso="2026-12-09T12:00:00+09:00"):
    from datetime import datetime
    from scrapers.x_nhkbs1 import Tweet
    return Tweet(text=text, url="https://x.com/NHK_BS1/status/9", posted_at=datetime.fromisoformat(iso))


# data-testid がないHTML（2026-12以降）
TIMELINE_NO_TESTID = """<html><body>
<article role="none">
  <a href="/NHK_BS1">NHK BS</a>
  <a id="_r_1_-time" href="/NHK_BS1/status/2132833662542737708">18時間</a>
  <div dir="auto" lang="ja"><span id="_r_1_-text"><span>NHK BS1 12/15 22:45 </span><span>世界のドキュメンタリー</span><span>「バグボーイ」 </span><span><a href="/hashtag/nhkbs1">#nhkbs1</a></span></span></div>
</article>
</body></html>"""


class ParseTimelineTest(unittest.TestCase):
    def test_reads_html_without_testid(self):
        [tweet] = parse_timeline_html(TIMELINE_NO_TESTID)
        self.assertEqual(tweet.url, "https://x.com/NHK_BS1/status/2132833662542737708")
        self.assertEqual(tweet.posted_at.strftime("%Y-%m-%d"), "2026-12-15")
        self.assertIn("世界のドキュメンタリー「バグボーイ」", tweet.text)
        self.assertFalse(tweet.has_show_more)

    def test_extracts_text_url_and_jst_time(self):
        tweets = parse_timeline_html(TIMELINE)
        self.assertEqual(len(tweets), 2)  # 同じstatusは1件にまとめる
        self.assertEqual(tweets[0].url, "https://x.com/NHK_BS1/status/1")
        self.assertEqual(tweets[0].posted_at.strftime("%Y-%m-%d %H:%M"), "2026-12-09 16:57")
        self.assertIn("水野忠邦", tweets[0].text)


class ParseTweetTest(unittest.TestCase):
    def check(self, text, program, rerun, title, start="21:00", air=date(2026, 12, 9)):
        c = parse_tweet(_tweet(text), PROGRAMS, 2026)
        self.assertIsNotNone(c, text)
        self.assertEqual(c.program["name"], program)
        self.assertEqual(c.is_rerun, rerun)
        self.assertEqual(c.title, title)
        self.assertEqual(c.start_time, start)
        self.assertEqual(c.air_date, air)

    def test_bracket_title(self):
        self.check("NHK BS1 12/09 21:00 アナザーストーリーズ「スーパーカー狂想曲」 #nhkbs1 #アナザーストーリーズ",
                   "アナザーストーリーズ", False, "「スーパーカー狂想曲」")

    def test_triangle_separator(self):
        self.check("NHK BS1 12/09 22:45 世界のドキュメンタリー▽揺らぐ信用　シャンパーニュとボルドーの裏側で #nhkbs1",
                   "世界のドキュメンタリー", False, "揺らぐ信用　シャンパーニュとボルドーの裏側で", start="22:45")

    def test_rerun_with_bs_prefix(self):
        self.check("NHK BS1 12/09 10:40 ＢＳ世界のドキュメンタリー選「北の女と南の男　韓国　脱北者“結婚のリアル”」 #nhkbs1",
                   "世界のドキュメンタリー", True, "「北の女と南の男　韓国　脱北者“結婚のリアル”」", start="10:40")

    def test_rerun_with_spaces(self):
        self.check("NHK BS1 12/09 21:00 英雄たちの選択　選　シリーズ　島の歴史旅　種子島〜戦国を変えたイノベーション〜 #nhkbs1",
                   "英雄たちの選択", True, "シリーズ　島の歴史旅　種子島〜戦国を変えたイノベーション〜")

    def test_suffix_after_bracket_is_kept(self):
        self.check("NHK BS1 12/17 10:40 世界のドキュメンタリー選ヘル・ジャンパーウクライナ国際救出ボランティア #nhkbs1",
                   "世界のドキュメンタリー", True, "ヘル・ジャンパーウクライナ国際救出ボランティア",
                   start="10:40", air=date(2026, 12, 17))
        self.check("NHK BS1 12/09 10:40 世界のドキュメンタリー　選「戦時のホワイトハウス　中枢の内幕」後編 #nhkbs1",
                   "世界のドキュメンタリー", True, "「戦時のホワイトハウス　中枢の内幕」後編", start="10:40")

    def test_new_year_date(self):
        c = parse_tweet(_tweet("NHK BS1 01/01 00:00 アナザーストーリーズ「新年」", iso="2026-12-31T23:57:00+09:00"),
                        PROGRAMS, 2026)
        self.assertEqual(c.air_date, date(2027, 1, 1))

    def test_non_announcement_is_ignored(self):
        self.assertIsNone(parse_tweet(_tweet("今夜のアナザーストーリーズはお休みです"), PROGRAMS, 2026))
        self.assertIsNone(parse_tweet(_tweet("NHK BS1 12/09 21:00 ほかの番組「x」"), PROGRAMS, 2026))


EPISODES = [
    EpisodeInfo("PQHL1W6BDS", "スーパーカー狂想曲",
                [("2026-12-09T21:00:00+09:00", "2026-12-09T21:45:00+09:00"),
                 ("2026-12-14T11:00:00+09:00", "2026-12-14T11:45:00+09:00")]),
    EpisodeInfo("LNMRNR6PPQ", "「ラスベガスVS.MITの天才〜全米を騒然とさせた頭脳戦〜」",
                [("2023-02-17T22:00:00+09:00", "2023-02-17T22:45:00+09:00")]),
]


class FindEpisodeTest(unittest.TestCase):
    def candidate(self, text):
        return parse_tweet(_tweet(text), PROGRAMS, 2026)

    def test_match_by_broadcast_time(self):
        c = self.candidate("NHK BS1 12/09 21:00 アナザーストーリーズ「スーパーカー狂想曲」")
        ep, time_info = find_episode(c, EPISODES)
        self.assertEqual(ep.id, "PQHL1W6BDS")
        self.assertEqual(time_info, "21:00-21:45")

    def test_match_by_title_when_time_is_not_listed(self):
        c = self.candidate("NHK BS1 12/09 11:00 アナザーストーリーズ▽ラスベガスＶＳ．ＭＩＴの天才　全米騒然の頭脳戦")
        ep, time_info = find_episode(c, EPISODES)
        self.assertEqual(ep.id, "LNMRNR6PPQ")
        self.assertEqual(time_info, "11:00-11:45")  # 長さは他の放送日時から求める

    def test_unmatched_builds_google_query(self):
        c = self.candidate("NHK BS1 12/09 20:00 英雄たちの選択　選　シリーズ　島の歴史旅　種子島〜戦国を変えたイノベーション〜")
        x = to_x_episode(c, "NHK BS", EPISODES)
        self.assertEqual(x.url, build_search_url(x.search_query))
        self.assertTrue(is_search_url(x.url))
        self.assertEqual(x.program_name, "英雄たちの選択　選")
        self.assertEqual(x.broadcast_time, "20:00")
        self.assertEqual(x.search_query,
                         '"英雄たちの選択" "シリーズ 島の歴史旅 種子島〜戦国を変えたイノベーション〜" "NHK ONE"')

    def test_title_wins_over_stale_time_slot(self):
        # 12/09 21:00 の枠に別の回の予定が残っていても、タイトルが一致する回を選ぶ
        c = self.candidate("NHK BS1 12/09 21:00 アナザーストーリーズ▽ラスベガスＶＳ．ＭＩＴの天才　全米騒然の頭脳戦")
        ep, time_info = find_episode(c, EPISODES)
        self.assertEqual(ep.id, "LNMRNR6PPQ")
        self.assertEqual(time_info, "21:00-21:45")

    def test_matched_episode_url(self):
        c = self.candidate("NHK BS1 12/09 21:00 アナザーストーリーズ「スーパーカー狂想曲」")
        x = to_x_episode(c, "NHK BS", EPISODES)
        self.assertEqual(x.url, "https://www.web.nhk/tv/an/anotherstories/pl/series-tep-VWRZ1WWNYP/ep/PQHL1W6BDS")
        self.assertEqual(x.search_query, "")

    def test_search_url_matches_google_format(self):
        # ユーザーが示した例と同じ q= の値になること
        query = build_search_query("世界のドキュメンタリー", "「北の女と南の男　韓国　脱北者“結婚のリアル”」")
        self.assertEqual(
            build_search_url(query),
            "https://www.google.com/search?q=%22%E4%B8%96%E7%95%8C%E3%81%AE%E3%83%89%E3%82%AD%E3%83%A5%E3%83%A1%E3%83%B3%E3%82%BF%E3%83%AA%E3%83%BC%22"
            "+%22%E5%8C%97%E3%81%AE%E5%A5%B3%E3%81%A8%E5%8D%97%E3%81%AE%E7%94%B7+%E9%9F%93%E5%9B%BD+%E8%84%B1%E5%8C%97%E8%80%85"
            "%E2%80%9C%E7%B5%90%E5%A9%9A%E3%81%AE%E3%83%AA%E3%82%A2%E3%83%AB%E2%80%9D%22+%22NHK+ONE%22",
        )

    def test_query_strips_brackets(self):
        self.assertEqual(build_search_query("世界のドキュメンタリー", "「戦時のホワイトハウス　中枢の内幕」後編"),
                         '"世界のドキュメンタリー" "戦時のホワイトハウス 中枢の内幕 後編" "NHK ONE"')


class MergeTest(unittest.TestCase):
    def test_x_side_wins_and_merge_is_idempotent(self):
        gather = [
            Episode("WBS", "テレ東", "特集", "https://example.com/wbs", "22:00-22:58"),
            Episode("アナザーストーリーズ", "NHK BS", "運命の分岐点",
                    "https://www.web.nhk/tv/an/anotherstories/pl/series-tep-VWRZ1WWNYP/ep/PQHL1W6BDS", "21:00"),
        ]
        x = [
            Episode("アナザーストーリーズ", "NHK BS", "「スーパーカー狂想曲」",
                    "https://www.web.nhk/tv/an/anotherstories/pl/series-tep-VWRZ1WWNYP/ep/PQHL1W6BDS", "21:00-21:45"),
            Episode("英雄たちの選択　選", "NHK BS", "種子島", "", "21:00"),
        ]
        merged = merge_episodes(gather, x)
        self.assertEqual([e.title for e in merged], ["特集", "「スーパーカー狂想曲」", "種子島"])
        # 2回目（前回の統合結果に、URLを後から入れたX側を統合）
        x2 = [x[0], Episode("英雄たちの選択　選", "NHK BS", "種子島", "https://www.web.nhk/x/ep/AAA", "21:00")]
        merged2 = merge_episodes(merged, x2)
        self.assertEqual([(e.title, e.url) for e in merged2][1:],
                         [("「スーパーカー狂想曲」", x[0].url), ("種子島", "https://www.web.nhk/x/ep/AAA")])


class MergeKeepsUrlTest(unittest.TestCase):
    def test_url_in_gather_replaces_search_url(self):
        gather = [Episode("世界のドキュメンタリー　選", "NHK BS", "「共存か排除か」", "https://www.web.nhk/x/ep/XRL", "11:00")]
        x = [Episode("世界のドキュメンタリー　選", "NHK BS", "「共存か排除か」", build_search_url("q"), "11:00")]
        merged = merge_episodes(gather, x)
        self.assertEqual([e.url for e in merged], ["https://www.web.nhk/x/ep/XRL"])

    def test_url_in_gather_is_kept_when_x_has_none(self):
        gather = [Episode("世界のドキュメンタリー　選", "NHK BS", "「共存か排除か」", "https://www.web.nhk/x/ep/XRL", "11:00")]
        x = [Episode("世界のドキュメンタリー　選", "NHK BS", "「共存か排除か」", "", "11:00")]
        merged = merge_episodes(gather, x)
        self.assertEqual([(e.title, e.url) for e in merged], [("「共存か排除か」", "https://www.web.nhk/x/ep/XRL")])


if __name__ == "__main__":
    unittest.main()



class AskUnresolvedUrlsTest(unittest.TestCase):
    def results(self):
        from scrapers.x_nhkbs1 import XEpisode
        return [
            XEpisode("世界のドキュメンタリー　選", "NHK BS", "「北の女と南の男」", build_search_url("q1"), "10:40", "t1", "q1"),
            XEpisode("英雄たちの選択", "NHK BS", "解決済み", "https://www.web.nhk/a/ep/AAA", "17:00", "t2"),
            XEpisode("英雄たちの選択　選", "NHK BS", "種子島", build_search_url("q3"), "21:00", "t3", "q3"),
        ]

    def run_ask(self, answers, results):
        from unittest import mock
        from actions.xsearch import _ask_unresolved_urls
        with mock.patch("sys.stdin.isatty", return_value=True), \
             mock.patch("builtins.input", side_effect=answers), \
             mock.patch("builtins.print"):
            return _ask_unresolved_urls(results)

    def test_asks_each_unresolved_in_order(self):
        results = self.results()
        # 1件目: 不正な入力 → 正しいURL、2件目: Enterで飛ばす
        changed = self.run_ask(["abc", "https://www.web.nhk/tv/an/wdoc/ep/Y3JN7J1NZ8", ""], results)
        self.assertTrue(changed)
        self.assertEqual(results[0].url, "https://www.web.nhk/tv/an/wdoc/ep/Y3JN7J1NZ8")
        self.assertEqual(results[0].search_query, "")
        self.assertEqual(results[1].url, "https://www.web.nhk/a/ep/AAA")
        self.assertTrue(is_search_url(results[2].url))

    def test_eof_keeps_entered_urls(self):
        results = self.results()
        changed = self.run_ask(["https://www.web.nhk/x/ep/BBB", EOFError()], results)
        self.assertTrue(changed)
        self.assertEqual(results[0].url, "https://www.web.nhk/x/ep/BBB")
        self.assertTrue(is_search_url(results[2].url))


class CleanInputTest(unittest.TestCase):
    def test_removes_escape_left_by_gui(self):
        from actions.xsearch import clean_input
        self.assertEqual(clean_input("\x1bhttps://www.web.nhk/x/ep/Y3JN7J1NZ8 "), "https://www.web.nhk/x/ep/Y3JN7J1NZ8")


class ArchiveOldOutputsTest(unittest.TestCase):
    def test_keeps_latest_and_moves_older_to_month_folder(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        import core.output as co
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            for name in ["20261130.txt", "20261209.txt", "20261209.raw.txt", "20261210.txt", "memo.txt"]:
                (out / name).write_text(name)
            (out / "2612").mkdir()
            (out / "2612" / "20261209.txt").write_text("old")
            # 直下に .raw.txt が無い日付は、月別フォルダの古い .raw.txt を消す
            (out / "2611").mkdir()
            (out / "2611" / "20261130.raw.txt").write_text("stale")
            with mock.patch.object(co, "OUTPUT_DIR", out):
                moved = co.archive_old_outputs()
            self.assertEqual(sorted(p.name for p in out.iterdir() if p.is_file()), ["20261210.txt", "memo.txt"])
            self.assertEqual((out / "2612" / "20261209.txt").read_text(), "20261209.txt")  # 上書き
            self.assertTrue((out / "2612" / "20261209.raw.txt").exists())
            self.assertEqual(sorted(p.name for p in (out / "2611").iterdir()), ["20261130.txt"])
            self.assertEqual(len(moved), 3)

    def test_single_date_is_left_alone(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        import core.output as co
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "20261210.txt").write_text("x")
            with mock.patch.object(co, "OUTPUT_DIR", out):
                self.assertEqual(co.archive_old_outputs(), [])
            self.assertTrue((out / "20261210.txt").exists())
