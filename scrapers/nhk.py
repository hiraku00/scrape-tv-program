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

    def _extract_title_from_anchor(self, a_tag, name: str) -> tuple[str, str]:
        p_texts = [p.get_text(" ", strip=True) for p in a_tag.find_all("p")]
        p_texts = [t for t in p_texts if t.strip()]  # 空文字のpタグを除外

        # NOTE: NHKの一覧では番組名の表記ゆれ（例: 半角'!' と全角'！'）があり、
        #       そのまま番組名を削除すると空文字になってしまう場合がある。
        #       対策: 句読点を正規化して比較し、<p>が番組名そのものなら番組名を返す。

        # 要素数が3つ以上の場合、通常は
        # p[0]: 番組タイトル（サブタイトルやキャッチコピー等を含む）
        # p[1]: 各回固有のエピソードタイトル
        # p[2]: あらすじ・説明文
        # となっているため、p[0]を番組名、p[1]をエピソードタイトルとして採用する。
        if len(p_texts) >= 3:
            prog_name_candidate = p_texts[0]
            title_candidate = p_texts[1]
            if (not re.fullmatch(r"(?:\d{4}年)?\d{1,2}月\d{1,2}日(?:.*)?", title_candidate) and
                not re.fullmatch(r"^『.*』の番組エピソードです$", title_candidate) and
                _unify_punct(title_candidate) != _unify_punct(name)):
                
                # 必要に応じて番組名が含まれている場合は除去する
                cleaned = self._strip_program_name(title_candidate, name)

                final_title = cleaned if (cleaned and len(cleaned) > 0) else title_candidate
                return prog_name_candidate, final_title

        # 要素数が2つ以下、または上記条件に該当しなかった場合は従来のロジックを実行
        for text in p_texts:
            if not text or _unify_punct(text) == _unify_punct(name):
                continue
            if re.fullmatch(r"(?:\d{4}年)?\d{1,2}月\d{1,2}日(?:.*)?", text):
                continue
            if re.fullmatch(r"^『.*』の番組エピソードです$", text):
                continue
            # テキスト内に番組名が含まれている場合は除去する
            cleaned = self._strip_program_name(text, name)

            if cleaned and len(cleaned) > 0:
                return name, cleaned
            return name, text

        # 日付だけしかなければ日付をタイトル扱い
        for text in p_texts:
            if re.fullmatch(r"(?:\d{4}年)?\d{1,2}月\d{1,2}日", text):
                return name, text

        # ここまでで候補が見つからなければ、表示されている<p>のいずれかが
        # 番組名そのもの（句読点の差などを含む）か確認して、番組名を返す
        for text in p_texts:
            if _unify_punct(text) == _unify_punct(name):
                return text, ""

        return name, ""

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
        # og:title -> title -> h1 の順で取得し、エピソードタイトルと番組名に分解する
        raw_title = ""
        for selector in [
            "meta[property='og:title']",
            "meta[name='title']",
        ]:
            tag = dsoup.select_one(selector)
            if tag:
                raw_title = tag.get("content", "").strip()
                if raw_title:
                    break

        if not raw_title:
            title_tag = dsoup.select_one("title")
            if title_tag:
                raw_title = title_tag.get_text(" ", strip=True)

        if not raw_title:
            heading = dsoup.select_one("h1")
            if heading:
                raw_title = heading.get_text(" ", strip=True)

        if raw_title:
            # NHK表記などを除去
            raw_title = re.sub(r"\s*[-–—|｜]\s*NHK.*$", "", raw_title)
            # 区切り文字で分割
            parts = re.split(r'\s*[-–—|｜]\s*', raw_title)
            # 空文字やNHKなどを除外
            parts = [p.strip() for p in parts if p.strip() and p.strip() not in ("NHK", "日本放送協会")]
            
            if len(parts) >= 2:
                # 設定された番組名 name が含まれるパーツを探す
                prog_part = None
                title_part = None
                
                for p in parts:
                    if _unify_punct(name) in _unify_punct(p) or _unify_punct(p) in _unify_punct(name):
                        prog_part = p
                    else:
                        title_part = p
                
                # 分離できたらそれを返す
                if prog_part and title_part:
                    return prog_part, title_part.strip("「」『』 ")
                elif title_part:
                    return name, title_part.strip("「」『』 ")
                else:
                    return parts[0], parts[0]
            elif len(parts) == 1:
                # 分割できなかった場合は、name を除いてタイトルとする
                title_text = self._strip_program_name(parts[0], name)
                title_text = title_text.strip("「」『』 ")
                if title_text:
                    return name, title_text
                return name, parts[0]

        # description を最後の手段とする
        for selector in [
            "meta[property='og:description']",
            "meta[name='description']",
        ]:
            tag = dsoup.select_one(selector)
            if tag:
                content = tag.get("content", "").strip()
                if content and not self._is_generic_detail_description(content):
                    return name, content[:50]

        return name, ""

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
            resp = requests.get(url, headers=self.HEADERS, timeout=self.TIMEOUT)
            resp.raise_for_status()
        except Exception as e:
            self.logger.warning(f"NHK詳細ページ取得失敗 ({name}): {url} {e}")
            return None

        ep_id = url.rstrip("/").rsplit("/", 1)[-1]
        time_info = self._extract_event_times(resp.text, target_date).get(ep_id)
        if not time_info:
            return None
        prog_name, title = self._extract_title_from_detail(BeautifulSoup(resp.text, "html.parser"), name)
        if not title.strip():
            self.logger.warning(f"NHKタイトル抽出失敗 ({name}): {url}")
            title = "(タイトル未取得)"
        return Episode(program_name=prog_name, channel=channel, title=title, url=url, broadcast_time=time_info)

    def _fetch_program(self, name: str, url: str, channel: str, target_date: datetime) -> List[Episode]:
        try:
            resp = requests.get(url, headers=self.HEADERS, timeout=self.TIMEOUT)
            resp.raise_for_status()
        except Exception as e:
            self._fail(name, e)
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        rerun_times = self._extract_event_times(resp.text, target_date)
        results = []
        seen_urls = set()
        seen_ep_ids = set()

        # お知らせリンクは後回しにし、同じ回が一覧の項目にもあればそちらを使う
        for a_tag in sorted(soup.find_all("a", href=True), key=self._is_announcement):
            text = a_tag.get_text(" ", strip=True)
            href = a_tag["href"]
            if "/ep/" not in href or href in seen_urls:
                continue

            full_url = href if href.startswith("http") else "https://www.web.nhk" + href
            # 再放送の場合、一覧テキストには初回放送日しか載らないため埋め込みJSON側の放送時間を使う
            ep_id = full_url.rstrip("/").rsplit("/", 1)[-1]
            rerun_time = rerun_times.get(ep_id) if "初回放送日" in text else None

            air_date, time_info = parse_listing_schedule(text, target_date.year)
            date_matched = air_date == target_date.date()
            if date_matched:
                rerun_time = None
            elif not rerun_time or ep_id in seen_ep_ids:
                continue

            if self._is_announcement(a_tag):
                if ep_id in seen_ep_ids:
                    continue
                seen_urls.add(href)
                episode = self._fetch_announced_episode(name, full_url, channel, target_date)
                if episode:
                    seen_ep_ids.add(ep_id)
                    results.append(episode)
                continue

            # タイトルと動的番組名の抽出
            prog_name_detected, title_candidate = self._extract_title_from_anchor(a_tag, name)
            if not title_candidate:
                title_candidate = text
                if "初回放送日" in text:
                    title_candidate = text.split("初回放送日")[0]

                # ノイズ除去
                title_candidate = re.sub(r"(?:\d{4}年)?\d{1,2}月\d{1,2}日.*$", "", title_candidate)
                title_candidate = re.sub(r"^\s*(?:\d+時間\s*)?(?:\d+分\s*)?(?:\d+秒\s*)?", "", title_candidate)
                title_candidate = self._strip_program_name(title_candidate, name)
                title_candidate = title_candidate.strip("「」『』")

            if not prog_name_detected:
                prog_name_detected = name

            if rerun_time:
                time_info = rerun_time
            elif "-" not in time_info:
                # 一覧に長さが無いときは、埋め込みデータの放送時間を使う
                time_info = rerun_times.get(ep_id, time_info)

            seen_urls.add(href)
            seen_ep_ids.add(ep_id)

            # 一覧でタイトルが取得できない、あるいは時間情報が不十分な場合、詳細ページへアクセス
            detail_soup = None
            if not title_candidate.strip() or not time_info or "-" not in time_info:
                try:
                    detail_resp = requests.get(full_url, headers=self.HEADERS, timeout=self.TIMEOUT)
                    detail_resp.raise_for_status()
                    detail_soup = BeautifulSoup(detail_resp.text, "html.parser")
                except Exception as detail_e:
                    if not title_candidate.strip():
                        self.logger.warning(f"NHK詳細ページ取得失敗 ({name}): {detail_e}")
                else:
                    if not title_candidate.strip():
                        prog_name_detected, title_candidate = self._extract_title_from_detail(detail_soup, name)
                        if not title_candidate.strip():
                            self.logger.warning(f"NHKタイトル抽出失敗 ({name}): {full_url}")
                    if not time_info or "-" not in time_info:
                        time_info = self._extract_time_from_detail(detail_soup, time_info)

            if not title_candidate.strip():
                title_candidate = "(タイトル未取得)"

            results.append(Episode(
                program_name=prog_name_detected,
                channel=channel,
                title=title_candidate,
                url=full_url,
                broadcast_time=time_info
            ))

        return results
