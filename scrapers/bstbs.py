import re
import requests
from bs4 import BeautifulSoup
from datetime import datetime
from typing import List

from core.models import Episode
from scrapers.base import BaseScraper


class BSTBSScraper(BaseScraper):
    def scrape(self, target_date: datetime, global_start: float, current_index: int = 1, total_count: int = 1) -> List[Episode]:
        def fetch_fn(program: dict) -> List[Episode]:
            return self._fetch_program(
                program["name"], program["url"], program["channel"], program.get("time", ""), target_date
            )

        return self._scrape_programs(
            target_date, global_start, current_index, total_count, lambda p: p["name"], fetch_fn
        )

    def _fetch_program(self, name: str, url: str, channel: str, time_info: str, target_date: datetime) -> List[Episode]:
        try:
            resp = requests.get(url, headers=self.HEADERS, timeout=self.TIMEOUT)
            resp.raise_for_status()
            resp.encoding = "utf-8"
        except Exception as e:
            self._fail(name, e)
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        target_day = target_date.date()

        for archive_block in soup.select("div.shitenmatomeArea"):
            date_tag = archive_block.select_one("p.date")
            if not date_tag:
                continue

            entry_date = self._parse_entry_date(date_tag, target_date)
            if not entry_date:
                continue

            if entry_date.date() == target_day:
                title_tag = archive_block.select_one(".descriptionArea h2")
                title = self._extract_title(title_tag, name) if title_tag else ""
                if not title:
                    self.logger.warning(f"BS-TBSタイトル抽出失敗 ({name}): {url}")
                    title = "(タイトル未取得)"

                return [Episode(
                    program_name=name,
                    channel=channel,
                    title=title,
                    url=url,
                    broadcast_time=time_info,
                )]

            if entry_date.date() < target_day:
                self.logger.debug(f"{name}: {target_date.strftime('%Y/%m/%d')} は掲載なし。{entry_date.strftime('%Y/%m/%d')} まで確認して停止")
                break

        return []

    @staticmethod
    def _extract_title(title_tag, name: str) -> str:
        title = re.sub(r"\s+", "", title_tag.get_text("", strip=True))
        if title:
            return title
        # 特番は見出しが画像だけなので、画像の説明文を使う。番組ロゴ（「報道1930 スペシャル」）は、回のタイトルが無いときだけ使う
        alts = [" ".join(img.get("alt", "").split()) for img in title_tag.select("img")]
        alts = [alt for alt in alts if alt]
        return " ".join([alt for alt in alts if not alt.startswith(name)] or alts)

    def _parse_entry_date(self, date_tag, target_date: datetime) -> datetime | None:
        spans = [span.get_text(strip=True) for span in date_tag.find_all("span")]
        if len(spans) >= 2:
            try:
                return self._nearest_date(int(spans[0]), int(spans[1]), target_date)
            except ValueError:
                return None

        text = date_tag.get_text("", strip=True)
        match = re.search(r"(\d{1,2})月(\d{1,2})日", text)
        if not match:
            return None

        return self._nearest_date(int(match.group(1)), int(match.group(2)), target_date)

    @staticmethod
    def _nearest_date(month: int, day: int, target_date: datetime) -> datetime | None:
        """ページには年が載らないため、対象日に最も近い年の日付とみなす（年末年始をまたぐ一覧に対応）。"""
        dates = []
        for year in (target_date.year - 1, target_date.year, target_date.year + 1):
            try:
                dates.append(datetime(year, month, day))
            except ValueError:
                pass
        return min(dates, key=lambda d: abs(d - target_date)) if dates else None
