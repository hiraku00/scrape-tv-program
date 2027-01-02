import re
import requests
from bs4 import BeautifulSoup
from datetime import date, datetime, timedelta
from typing import List

from core.models import Episode
from scrapers.base import BaseScraper
from core.utils import convert_jp_ampm_to_24h
from scrapers.nhk_one import iter_rsc_dicts

def _unify_punct(s: str) -> str:
    """番組名の表記ゆれ（半角"!"と全角"！"など）を吸収するため、句読点を全角に揃える。"""
    if not s:
        return s
    return s.replace("!", "！").replace("?", "？").replace(":", "：").strip()


_TIME = r"(?:午前|午後)?\d{1,2}:\d{2}"
# 一覧の放送日時。「12月28日 ( 月 ) 午後11:35」または「1月4日 ( 月 ) 午後11:30 〜 午後11:40」
_SCHEDULE_RE = re.compile(
    rf"(?:(\d{{4}})年)?(\d{{1,2}})月(\d{{1,2}})日\s*[(（]\s*[月火水木金土日]\s*[)）]\s*({_TIME})(?:\s*[〜～~-]\s*({_TIME}))?"
)
_DATE_RE = re.compile(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日")
_DURATION_RE = re.compile(r"\s*(?:(\d+)時間)?\s*(?:(\d+)分)?")


def parse_listing_schedule(text: str, default_year: int) -> tuple[date | None, str]:
    """一覧の項目の文言から (放送日, "HH:MM-HH:MM" / "HH:MM" / "") を読み取る。

    タイトルやあらすじに含まれる「5時間」「12月8日」などを拾わないよう、
    放送日時の書式と、決まった位置（項目の先頭か開始時刻の直後）の長さだけを使う。
    """
    m = _SCHEDULE_RE.search(text)
    if m:
        start_text, end_text, after = m.group(4), m.group(5), text[m.end():]
    else:
        m = _DATE_RE.search(text)
        t = re.search(_TIME, text)
        start_text, end_text, after = (t.group(), None, text[t.end():]) if t else ("", None, "")

    air_date = None
    if m:
        try:
            air_date = date(int(m.group(1) or default_year), int(m.group(2)), int(m.group(3)))
        except ValueError:  # 年の無い「2月29日」など
            pass

    try:
        start = datetime.strptime(convert_jp_ampm_to_24h(start_text), "%H:%M")
    except ValueError:
        return air_date, ""
    if end_text:
        return air_date, f"{start:%H:%M}-{convert_jp_ampm_to_24h(end_text)}"
    for part in (text, after):
        hours, minutes = _DURATION_RE.match(part).groups()
        duration = timedelta(hours=int(hours or 0), minutes=int(minutes or 0))
        if duration:
            return air_date, f"{start:%H:%M}-{start + duration:%H:%M}"
    return air_date, f"{start:%H:%M}"


class NHKScraper(BaseScraper):
    def scrape(self, target_date: datetime, global_start: float, current_index: int = 1, total_count: int = 1) -> List[Episode]:
        def name_fn(program: dict) -> str:
            return program["name"].replace("{year}", str(target_date.year))

        def fetch_fn(program: dict) -> List[Episode]:
            name = name_fn(program)
            return self._fetch_program(name, program["url"], program["channel"], target_date)

        return self._scrape_programs(target_date, global_start, current_index, total_count, name_fn, fetch_fn)

    # 番組名の直後に来たら「番組名の接頭辞」とみなす区切り文字
    _NAME_SEPARATORS = "：:｜|・-–—「」『』【】()（）"

    def _strip_program_name(self, text: str, name: str) -> str:
        # タイトル先頭の番組名を外す。ただし直後が区切り（空白・「：」・「」など）か末尾の場合だけ。
        # 「時論公論+ ○○」のように番組名の後ろに文字が続く場合は派生企画名の一部なので残す。
        if not text or not name:
            return (text or "").strip()
        pattern = re.sub(r"\\?[!！]", "[!！]", re.escape(name))
        sep = re.escape(self._NAME_SEPARATORS)
        m = re.match(rf"\s*{pattern}(?=$|\s|[{sep}])", text)
        if not m:
            return text.strip()
        rest = text[m.end():]
        return rest.lstrip().lstrip("：:｜|・-–—").strip()

    @staticmethod
    def _is_episode_title(text: str, name: str) -> bool:
        """一覧の文言が、番組名・日付・定型文ではなく、回のタイトルとみなせるか。

        NHKの一覧では番組名の表記ゆれ（半角'!' と全角'！'）があるため、句読点を揃えて比べる。
        """
        return (_unify_punct(text) != _unify_punct(name)
                and not re.fullmatch(r"(?:\d{4}年)?\d{1,2}月\d{1,2}日(?:.*)?", text)
                and not re.fullmatch(r"^『.*』の番組エピソードです$", text))

    def _extract_title_from_anchor(self, a_tag, name: str) -> tuple[str, str]:
        """一覧の項目の<p>から (番組名, 回のタイトル) を取り出す。タイトルが無ければ空文字。"""
        p_texts = [p.get_text(" ", strip=True) for p in a_tag.find_all("p")]
        p_texts = [t for t in p_texts if t.strip()]  # 空文字のpタグを除外

        # 3つ以上なら、通常は 番組名（サブタイトルなどを含む）・回のタイトル・あらすじ の順に並ぶ
        if len(p_texts) >= 3 and self._is_episode_title(p_texts[1], name):
            return p_texts[0], self._strip_program_name(p_texts[1], name) or p_texts[1]

        for text in p_texts:
            if self._is_episode_title(text, name):
                return name, self._strip_program_name(text, name) or text

        # 日付だけしかなければ日付をタイトル扱い
        for text in p_texts:
            if re.fullmatch(r"(?:\d{4}年)?\d{1,2}月\d{1,2}日", text):
                return name, text

        # 番組名しかなければ、ページ側の表記を番組名として返す
        for text in p_texts:
            if _unify_punct(text) == _unify_punct(name):
                return text, ""

        return name, ""

    def _title_from_listing_text(self, text: str, name: str) -> str:
        """<p>からタイトルを取れないとき、項目全体の文言から長さ・日付・番組名を除いて作る。"""
        title = text.split("初回放送日")[0]
        title = re.sub(r"(?:\d{4}年)?\d{1,2}月\d{1,2}日.*$", "", title)
        title = re.sub(r"^\s*(?:\d+時間\s*)?(?:\d+分\s*)?(?:\d+秒\s*)?", "", title)
        return self._strip_program_name(title, name).strip("「」『』")

    def _is_generic_detail_description(self, text: str) -> bool:
        if not text:
            return True
        text = text.strip()
        if re.fullmatch(r"^【NHK】.*番組エピソードです$", text):
            return True
        if re.fullmatch(r"^.*番組エピソードです$", text):
            return True
        return False

    def _extract_title_from_detail(self, dsoup, name: str) -> tuple[str, str]:
        """詳細ページから (番組名, 回のタイトル) を取り出す。タイトルが無ければ空文字。"""
        # NHK表記などを除去し、区切り文字で分割
        raw_title = re.sub(r"\s*[-–—|｜]\s*NHK.*$", "", self._raw_detail_title(dsoup))
        parts = [p.strip() for p in re.split(r"\s*[-–—|｜]\s*", raw_title)]
        parts = [p for p in parts if p and p not in ("NHK", "日本放送協会")]
        if len(parts) == 1:
            title = self._strip_program_name(parts[0], name).strip("「」『』 ")
            return name, title or parts[0]
        if parts:
            return self._split_title_parts(parts, name)

        # description を最後の手段とする
        for selector in ("meta[property='og:description']", "meta[name='description']"):
            content = self._meta_content(dsoup, selector)
            if not self._is_generic_detail_description(content):
                return name, content[:50]
        return name, ""

    @staticmethod
    def _meta_content(dsoup, selector: str) -> str:
        tag = dsoup.select_one(selector)
        return tag.get("content", "").strip() if tag else ""

    def _raw_detail_title(self, dsoup) -> str:
        """og:title -> title -> h1 の順で、最初に見つかった文言を返す。"""
        for selector in ("meta[property='og:title']", "meta[name='title']"):
            title = self._meta_content(dsoup, selector)
            if title:
                return title
        for selector in ("title", "h1"):
            tag = dsoup.select_one(selector)
            title = tag.get_text(" ", strip=True) if tag else ""
            if title:
                return title
        return ""

    @staticmethod
    def _split_title_parts(parts: List[str], name: str) -> tuple[str, str]:
        """「回のタイトル | 番組名」のように分かれた文言を、番組名と回のタイトルに振り分ける。"""
        prog_part = title_part = None
        for p in parts:
            if _unify_punct(name) in _unify_punct(p) or _unify_punct(p) in _unify_punct(name):
                prog_part = p
            else:
                title_part = p
        if not title_part:
            return parts[0], parts[0]
        return prog_part or name, title_part.strip("「」『』 ")

    def _extract_time_from_detail(self, dsoup, current_time_info: str) -> str:
        time_span = dsoup.select_one("div.f1vveb2x span.f1yrc8pc") or dsoup.select_one("p.f1yrc8pc")
        if time_span:
            time_text = time_span.get_text(strip=True)
            if "-" in time_text:
                parts = time_text.split("-")
                s = convert_jp_ampm_to_24h(parts[0])
                e = convert_jp_ampm_to_24h(parts[1])
                return f"{s}-{e}"
            return convert_jp_ampm_to_24h(time_text)
        return current_time_info

    def _extract_event_times(self, html: str, target_date: datetime) -> dict[str, str]:
        # 再放送(アンコール)は一覧の表示テキストに初回放送日しか出ないため、
        # 埋め込みJSON内の各エピソードの detailedRecentEvent / detailedComingEvent から放送日時を拾う。
        # 戻り値: {エピソードID: "HH:MM-HH:MM"}（target_date に放送があるもののみ）
        date_str = target_date.strftime("%Y-%m-%d")
        candidates = {}  # 開始日時 -> [(エピソードID, "HH:MM-HH:MM", 放送済み確定か)]

        for o in iter_rsc_dicts(html):
            ep_id = o.get("id")
            if not ep_id or not ("detailedRecentEvent" in o or "detailedComingEvent" in o):
                continue
            events = {}
            for key in ("detailedRecentEvent", "detailedComingEvent"):
                ev = o.get(key) or {}
                start, end = ev.get("startDate", ""), ev.get("endDate", "")
                if start.startswith(date_str) and end:
                    confirmed = key == "detailedRecentEvent" or events.get(start, ("", False))[1]
                    events[start] = (end, confirmed)
            for start, (end, confirmed) in events.items():
                candidates.setdefault(start, []).append((ep_id, f"{start[11:16]}-{end[11:16]}", confirmed))

        times = {}
        for entries in candidates.values():
            # 同じ枠を複数エピソードが主張する場合（差し替え前の古い予定が残っている等）は放送済み確定のものを優先する
            confirmed = [e for e in entries if e[2]]
            for ep_id, time_info, _ in (confirmed or entries):
                times[ep_id] = time_info
        return times

    @staticmethod
    def _is_announcement(a_tag) -> bool:
        # 一覧の項目は<p>で組まれ、「トピックス」欄などのお知らせリンクは文言だけでできている
        # (例: "再放送決定！総合 １２月１２日（土）１５時０５分～ …")
        return not a_tag.find("p") and "初回放送日" not in a_tag.get_text()

    def _fetch_announced_episode(self, name: str, url: str, channel: str, target_date: datetime) -> Episode | None:
        # お知らせリンクの文言からはタイトルも時刻も決められないため、詳細ページから取る。
        # 対象日に放送が無ければ(別の日の告知など)None。
        try:
            html = self._get_html(url)
        except Exception as e:
            self.logger.warning(f"NHK詳細ページ取得失敗 ({name}): {url} {e}")
            return None

        ep_id = url.rstrip("/").rsplit("/", 1)[-1]
        time_info = self._extract_event_times(html, target_date).get(ep_id)
        if not time_info:
            return None
        prog_name, title = self._extract_title_from_detail(BeautifulSoup(html, "html.parser"), name)
        if not title.strip():
            self.logger.warning(f"NHKタイトル抽出失敗 ({name}): {url}")
            title = "(タイトル未取得)"
        return Episode(program_name=prog_name, channel=channel, title=title, url=url, broadcast_time=time_info)

    def _get_html(self, url: str) -> str:
        resp = requests.get(url, headers=self.HEADERS, timeout=self.TIMEOUT)
        resp.raise_for_status()
        return resp.text

    def _fetch_program(self, name: str, url: str, channel: str, target_date: datetime) -> List[Episode]:
        try:
            html = self._get_html(url)
        except Exception as e:
            self._fail(name, e)
            return []

        event_times = self._extract_event_times(html, target_date)
        results = []
        seen_urls = set()
        seen_ep_ids = set()

        # お知らせリンクは後回しにし、同じ回が一覧の項目にもあればそちらを使う
        links = BeautifulSoup(html, "html.parser").find_all("a", href=True)
        for a_tag in sorted(links, key=self._is_announcement):
            href = a_tag["href"]
            if "/ep/" not in href or href in seen_urls:
                continue
            full_url = href if href.startswith("http") else "https://www.web.nhk" + href
            ep_id = full_url.rstrip("/").rsplit("/", 1)[-1]

            text = a_tag.get_text(" ", strip=True)
            air_date, time_info = parse_listing_schedule(text, target_date.year)
            if air_date == target_date.date():
                if "-" not in time_info:
                    # 一覧に長さが無いときは、埋め込みデータの放送時間を使う
                    time_info = event_times.get(ep_id, time_info)
            elif "初回放送日" in text and ep_id in event_times and ep_id not in seen_ep_ids:
                # 再放送。一覧には初回放送日しか載らないため、埋め込みデータの放送時間を使う
                time_info = event_times[ep_id]
            else:
                continue

            if not self._is_announcement(a_tag):
                episode = self._build_listed_episode(a_tag, text, name, full_url, channel, time_info)
            elif ep_id not in seen_ep_ids:
                episode = self._fetch_announced_episode(name, full_url, channel, target_date)
            else:
                continue

            seen_urls.add(href)
            if episode:
                seen_ep_ids.add(ep_id)
                results.append(episode)

        return results

    def _build_listed_episode(self, a_tag, text: str, name: str, url: str, channel: str, time_info: str) -> Episode:
        """一覧の項目から1回分を作る。タイトルか終了時刻が足りなければ詳細ページで補う。"""
        prog_name, title = self._extract_title_from_anchor(a_tag, name)
        title = title or self._title_from_listing_text(text, name)
        if not title.strip() or "-" not in time_info:
            prog_name, title, time_info = self._complete_from_detail(name, url, prog_name, title, time_info)
        return Episode(
            program_name=prog_name,
            channel=channel,
            title=title if title.strip() else "(タイトル未取得)",
            url=url,
            broadcast_time=time_info,
        )

    def _complete_from_detail(
        self, name: str, url: str, prog_name: str, title: str, time_info: str
    ) -> tuple[str, str, str]:
        """足りないタイトル・放送時間を詳細ページから補い、(番組名, タイトル, 放送時間) を返す。"""
        needs_title = not title.strip()
        try:
            dsoup = BeautifulSoup(self._get_html(url), "html.parser")
        except Exception as e:
            if needs_title:
                self.logger.warning(f"NHK詳細ページ取得失敗 ({name}): {e}")
            return prog_name, title, time_info

        if needs_title:
            prog_name, title = self._extract_title_from_detail(dsoup, name)
            if not title.strip():
                self.logger.warning(f"NHKタイトル抽出失敗 ({name}): {url}")
        if "-" not in time_info:
            time_info = self._extract_time_from_detail(dsoup, time_info)
        return prog_name, title, time_info
