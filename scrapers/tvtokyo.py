import json
import re
import requests
import traceback
from datetime import datetime, timedelta
from typing import List

from core.models import Episode
from scrapers.base import BaseScraper

def build_broadcast_time(disp_time, config_time: str) -> str:
    """放送時間 "HH:MM-HH:MM" を作る。

    disp_time はJSON内の開始時刻（例: "22:00:00"。無い・nullのこともある）。無ければ設定の時刻を使う。
    設定に終了時刻があれば、設定の放送枠の長さを開始時刻に足して終了時刻を求める（日付をまたぐ枠にも対応）。
    """
    config_time = config_time or ""
    actual = str(disp_time).strip() if disp_time else ""
    if not actual:
        return config_time
    if "-" in actual:
        return actual
    actual = actual[:5]  # "22:00:00" -> "22:00"
    if "-" not in config_time:
        return actual
    try:
        start_conf, end_conf = config_time.split("-", 1)
        duration = datetime.strptime(end_conf, "%H:%M") - datetime.strptime(start_conf, "%H:%M")
        if duration <= timedelta(0):
            duration += timedelta(days=1)  # 23:30-00:30 のように日付をまたぐ枠
        end = datetime.strptime(actual, "%H:%M") + duration
    except ValueError:
        return f"{actual}-"
    return f"{actual}-{end.strftime('%H:%M')}"


class TVTokyoScraper(BaseScraper):
    def scrape(self, target_date: datetime, global_start: float, current_index: int = 1, total_count: int = 1) -> List[Episode]:
        def fetch_fn(program: dict) -> List[Episode]:
            return self._fetch_program(
                program["name"], program["urls"], program["channel"], program["time"], target_date
            )

        return self._scrape_programs(
            target_date, global_start, current_index, total_count, lambda p: p["name"], fetch_fn
        )

    def _fetch_program(self, name: str, urls: List[str], channel: str, config_time: str, target_date: datetime) -> List[Episode]:
        results = []
        seen_urls = set()
        target_date_norm = target_date.strftime("%Y%m%d")

        for list_url in urls:
            try:
                resp = requests.get(list_url, headers=self.HEADERS, timeout=self.TIMEOUT)
                if resp.status_code != 200:
                    self._fail(name, f"HTTP {resp.status_code} {list_url}")
                    continue
                html = resp.text
                
                # Next.js の JSON を抽出
                match = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>', html)
                if not match:
                    self._fail(name, f"ページ内のデータが見つかりません {list_url}")
                    continue
                
                data = json.loads(match.group(1))
                page_props = data.get('props', {}).get('pageProps', {})
                server_data = page_props.get('dataFromServer', {})
                
                # 複数のデータパスを試行
                items = (
                    server_data.get('detailResult', {}).get('data') or 
                    server_data.get('items') or 
                    page_props.get('items') or []
                )
                
                if not items:
                    self.logger.debug(f"JSON内にアイテムが見つかりません: {list_url}")
                    continue

                for item in items:
                    raw_date = str(item.get('broadcast_date') or '')
                    clean_date = raw_date.replace('/', '').replace('-', '')
                    title = (item.get('episode_name') or '').strip()
                    self.logger.debug(f"チェック中: {title} (日付: {raw_date})")

                    if clean_date != target_date_norm:
                        continue
                    ep_id = item.get('episode_id')
                    if not ep_id or not title:
                        continue

                    full_url = f"{list_url}/post_{ep_id}"
                    if full_url in seen_urls:
                        continue
                    seen_urls.add(full_url)

                    final_time_str = build_broadcast_time(item.get('disp_broadcast_time'), config_time)
                    self.logger.debug(f"ヒット: {title} ({full_url})")
                    results.append(Episode(
                        program_name=name,
                        channel=channel,
                        title=title,
                        url=full_url,
                        broadcast_time=final_time_str
                    ))
            except Exception as e:
                self._fail(name, f"{list_url} {e}")
                self.logger.debug(traceback.format_exc())

        return results
