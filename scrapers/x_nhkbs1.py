"""X(@NHK_BS1)の番組告知ポストを解析し、NHK ONEのエピソードURLを特定する。

告知ポストは放送の数分前に、次の書式で投稿される。

    NHK BS1 12/09 21:00 アナザーストーリーズ「スーパーカー狂想曲」 #nhkbs1 #アナザーストーリーズ
    NHK BS1 12/07 21:00 英雄たちの選択　選　シリーズ　島の歴史旅　種子島〜戦国を変えたイノベーション〜 #nhkbs1
    NHK BS1 12/10 10:40 ＢＳ世界のドキュメンタリー選「北の女と南の男　韓国　脱北者“結婚のリアル”」 #nhkbs1

ポスト内のリンクは番組のシリーズページ（一覧）なので、エピソードURLは
シリーズページに埋め込まれたエピソード情報（放送日時・名前）から照合して決める。
"""

import re
from urllib.parse import quote_plus
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import List, Optional

from bs4 import BeautifulSoup

from scrapers.nhk_one import EpisodeInfo, normalize_title

JST = timezone(timedelta(hours=9))
RERUN_SUFFIX = "　選"
# タイトルだけで照合するときに同じ回とみなす類似度の下限
TITLE_MATCH_THRESHOLD = 0.7
SNOWFLAKE_EPOCH_MS = 1288834974657

_HEADER_RE = re.compile(r"^\s*NHK\s*BS1?\s+(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})\s+(.+)$", re.S)


@dataclass
class Tweet:
    text: str
    url: str
    posted_at: Optional[datetime]  # JST
    has_show_more: bool = False


@dataclass
class XEpisode:
    """xsearchの結果1件。output/x/YYMM/YYYYMMDD.x.json の episodes の要素になる。"""
    program_name: str      # 再放送は「　選」付き
    channel: str
    title: str
    url: str
    broadcast_time: str    # "HH:MM-HH:MM" または "HH:MM"
    tweet_url: str
    search_query: str = ""  # NHK ONEで見つからなかったときのGoogle検索用クエリ

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Candidate:
    """告知ポストから読み取った1回分の放送。"""
    program: dict          # config の programs の要素
    is_rerun: bool
    title: str
    air_date: date
    start_time: str        # "HH:MM"
    tweet_url: str


def parse_timeline_html(html: str) -> List[Tweet]:
    """XのタイムラインHTML（Copy HTMLでコピーしたもの）からポストを取り出す。"""
    soup = BeautifulSoup(html, "html.parser")
    tweets = []
    seen = set()
    # 2026-12にXのHTMLから data-testid が消え、本文は id="…-text"、投稿時刻は id="…-time" のリンクになった。
    # どちらの形も読めるようにしておく
    for article in soup.select("article"):
        text_el = article.select_one('[data-testid="tweetText"], [id$="-text"]')
        if not text_el:
            continue
        text = text_el.get_text()

        url = ""
        time_el = article.select_one("time")
        link = time_el.find_parent("a") if time_el else article.select_one('a[id$="-time"]')
        href = link.get("href", "") if link else ""
        if "/status/" not in href:
            status_link = article.select_one('a[href*="/status/"]')
            href = status_link.get("href", "") if status_link else ""
        if href:
            url = href if href.startswith("http") else f"https://x.com{href}"
            url = re.sub(r"(/status/\d+).*$", r"\1", url)
        if url in seen:
            continue
        seen.add(url)

        posted_at = None
        if time_el and time_el.get("datetime"):
            try:
                posted_at = datetime.fromisoformat(time_el["datetime"].replace("Z", "+00:00")).astimezone(JST)
            except ValueError:
                pass
        if posted_at is None:
            # 新しいHTMLの時刻は「6時間」などの表示だけなので、投稿IDから求める
            posted_at = _posted_at_from_url(url)

        tweets.append(Tweet(
            text=text,
            url=url,
            posted_at=posted_at,
            has_show_more=article.select_one('[data-testid="tweet-text-show-more-link"]') is not None
            or any(el.get_text(strip=True) == "さらに表示" for el in article.select("button, a")),
        ))
    return tweets


def _posted_at_from_url(url: str) -> Optional[datetime]:
    """投稿ID（Snowflake）に含まれる投稿時刻をJSTで返す。IDが読めなければNone。"""
    m = re.search(r"/status/(\d{15,})", url)
    if not m:
        return None
    ms = (int(m.group(1)) >> 22) + SNOWFLAKE_EPOCH_MS
    return datetime.fromtimestamp(ms / 1000, JST)


def parse_tweet(tweet: Tweet, programs: List[dict], fallback_year: int) -> Optional[Candidate]:
    """告知ポスト1件を解析する。書式に合わない、または対象番組でなければNone。"""
    m = _HEADER_RE.match(tweet.text.replace("\n", " "))
    if not m:
        return None
    month, day, hour, minute, body = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), m.group(5)

    # 末尾のハッシュタグとURLを外す
    body = re.sub(r"https?://\S+", "", body)
    body = re.sub(r"(?:\s*#\S+)+\s*$", "", body).strip()

    year = tweet.posted_at.year if tweet.posted_at else fallback_year
    if tweet.posted_at and tweet.posted_at.month == 12 and month == 1:
        year += 1
    try:
        air_date = date(year, month, day)
    except ValueError:
        return None

    for program in programs:
        names = [program["name"]] + program.get("aliases", [])
        for name in names:
            pm = re.match(
                rf"^(?:ＢＳ|BS)?\s*{re.escape(name)}\s*(選(?=[\s「『▽]|$))?(.*)$",
                body,
                re.S,
            )
            if not pm:
                continue
            title = pm.group(2).strip().lstrip("▽").strip()
            if not title:
                return None
            return Candidate(
                program=program,
                is_rerun=pm.group(1) is not None,
                title=title,
                air_date=air_date,
                start_time=f"{hour:02d}:{minute}",
                tweet_url=tweet.url,
            )
    return None


def _title_score(a: str, b: str) -> float:
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return 0.0
    if na in nb or nb in na:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def _hhmm(iso: str) -> str:
    return iso[11:16]


def find_episode(candidate: Candidate, episodes: List[EpisodeInfo]) -> tuple[Optional[EpisodeInfo], str]:
    """放送日時、次にタイトルで照合してエピソードを決める。

    戻り値: (エピソード, 放送時間 "HH:MM-HH:MM" または "HH:MM")
    """
    start_prefix = f"{candidate.air_date.isoformat()}T{candidate.start_time}"

    # 1. 放送日時が一致する回（同じ枠を複数の回が主張する場合はタイトルが近い方）
    by_time = []
    for ep in episodes:
        for start, end in ep.events:
            if start.startswith(start_prefix):
                by_time.append((ep, end))
                break
    scored = [(ep, _title_score(candidate.title, ep.name)) for ep in episodes]
    scored = [x for x in scored if x[1] >= TITLE_MATCH_THRESHOLD]
    best_by_title = max(scored, key=lambda x: x[1])[0] if scored else None

    if by_time:
        ep, end = max(by_time, key=lambda x: _title_score(candidate.title, x[0].name))
        # 差し替え前の古い放送予定が残っている場合など、時間は合うがタイトルがまったく違うときは
        # タイトルが一致する回を優先する
        if not (best_by_title and best_by_title is not ep
                and _title_score(candidate.title, ep.name) < TITLE_MATCH_THRESHOLD):
            time_info = f"{candidate.start_time}-{_hhmm(end)}" if end else candidate.start_time
            return ep, time_info

    # 2. タイトルが一致する回（古い回の再放送などで、放送日時が載っていない場合）
    if not best_by_title:
        return None, candidate.start_time
    ep = best_by_title
    # 放送時間の長さは、ほかの放送日時から求める
    duration = _duration(ep)
    if not duration:
        return ep, candidate.start_time
    end = datetime.strptime(candidate.start_time, "%H:%M") + duration
    return ep, f"{candidate.start_time}-{end.strftime('%H:%M')}"


def _duration(ep: EpisodeInfo) -> Optional[timedelta]:
    for start, end in ep.events:
        if start and end:
            try:
                return datetime.fromisoformat(end) - datetime.fromisoformat(start)
            except ValueError:
                continue
    return None


def build_search_query(program_name: str, title: str) -> str:
    """NHK ONEで見つからなかった回を、手でGoogle検索するためのクエリ。"""
    clean_title = re.sub(r"[「」『』]", " ", title).replace("　", " ")
    clean_title = re.sub(r"\s+", " ", clean_title).strip()
    return f'"{program_name}" "{clean_title}" "NHK ONE"'


GOOGLE_SEARCH_URL = "https://www.google.com/search?q="


def build_search_url(query: str) -> str:
    """Google検索クエリを埋め込んだ検索URL。"""
    return GOOGLE_SEARCH_URL + quote_plus(query)


def is_search_url(url: str) -> bool:
    """URLを特定できず、Google検索URLが入っているか。"""
    return (url or "").startswith(GOOGLE_SEARCH_URL)


def to_x_episode(candidate: Candidate, channel: str, episodes: List[EpisodeInfo]) -> XEpisode:
    """候補をNHK ONEのエピソードと照合して、出力1件にする。"""
    program = candidate.program
    display_name = program["name"] + (RERUN_SUFFIX if candidate.is_rerun else "")
    ep, time_info = find_episode(candidate, episodes)
    if ep:
        return XEpisode(
            program_name=display_name,
            channel=channel,
            title=candidate.title,
            url=f"{program['series_url'].rstrip('/')}/ep/{ep.id}",
            broadcast_time=time_info,
            tweet_url=candidate.tweet_url,
        )
    # 見つからない回は、url にGoogle検索URLを入れておく（手でエピソードURLに置き換える）
    query = build_search_query(program["name"], candidate.title)
    return XEpisode(
        program_name=display_name,
        channel=channel,
        title=candidate.title,
        url=build_search_url(query),
        broadcast_time=time_info,
        tweet_url=candidate.tweet_url,
        search_query=query,
    )
