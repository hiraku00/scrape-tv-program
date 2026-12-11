import json
import time
from datetime import datetime
from pathlib import Path
from core.logger import setup_logger
from core.output import OUTPUT_DIR, archive_old_outputs, write_output
from scrapers.nhk import NHKScraper
from scrapers.bstbs import BSTBSScraper
from scrapers.tvtokyo import TVTokyoScraper

def run_gather(target_date_str: str):
    logger = setup_logger("gather")
    target_date = datetime.strptime(target_date_str, "%Y%m%d")

    config_path = Path(__file__).parent.parent / "config" / "programs.json"
    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)

    logger.info(f"=== 情報収集開始 ({target_date_str}) ===")
    global_start = time.time()

    episodes = []
    total_count = len(config["nhk"]) + len(config["bstbs"]) + len(config["tvtokyo"])
    current_idx = 1

    # 1. NHK Web
    nhk_scraper = NHKScraper(config["nhk"])
    episodes.extend(nhk_scraper.scrape(target_date, global_start, current_idx, total_count))
    current_idx += len(config["nhk"])

    # 2. BS-TBS Web
    bstbs_scraper = BSTBSScraper(config["bstbs"])
    episodes.extend(bstbs_scraper.scrape(target_date, global_start, current_idx, total_count))
    current_idx += len(config["bstbs"])

    # 3. TV Tokyo Web
    tv_scraper = TVTokyoScraper(config["tvtokyo"])
    episodes.extend(tv_scraper.scrape(target_date, global_start, current_idx, total_count))

    if not episodes:
        logger.warning("取得できたエピソードはありませんでした。")
        return

    out_file, needs_split = write_output(OUTPUT_DIR, target_date_str, episodes)

    status_msg = f"{len(episodes)}件を {out_file.name} に保存しました"
    if needs_split:
        status_msg += f" (自動分割実施。生データは {target_date_str}.raw.txt)"
    logger.info(f"=== 情報収集完了: {status_msg} ===")
    for path in archive_old_outputs():
        logger.info(f"前の日付の出力を月別フォルダへ移しました: {path.relative_to(OUTPUT_DIR.parent)}")
