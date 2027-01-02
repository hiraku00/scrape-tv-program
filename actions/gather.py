import time
from datetime import datetime
from core.config import load_config
from core.logger import setup_logger
from core.output import OUTPUT_DIR, archive_old_outputs, write_output
from scrapers.nhk import NHKScraper
from scrapers.bstbs import BSTBSScraper
from scrapers.tvtokyo import TVTokyoScraper

# (config/programs.json のキー, スクレイパー)。収集はこの順に行う。媒体を足すときはここに追加する
SCRAPERS = [
    ("nhk", NHKScraper),
    ("bstbs", BSTBSScraper),
    ("tvtokyo", TVTokyoScraper),
]


def run_gather(target_date_str: str) -> bool:
    logger = setup_logger("gather")
    target_date = datetime.strptime(target_date_str, "%Y%m%d")

    config = load_config()

    logger.info(f"=== 情報収集開始 ({target_date_str}) ===")
    global_start = time.time()

    episodes = []
    failures = []
    total_count = sum(len(config[key]) for key, _ in SCRAPERS)
    current_idx = 1

    for key, scraper_class in SCRAPERS:
        scraper = scraper_class(config[key])
        episodes.extend(scraper.scrape(target_date, global_start, current_idx, total_count))
        failures.extend(scraper.failures)
        current_idx += len(config[key])

    if failures:
        logger.error(f"⚠️ 取得に失敗したページが{len(failures)}件あります（番組が無かったのではなく、読めていません）:")
        for failure in failures:
            logger.error(f"  - {failure}")

    if not episodes:
        logger.warning("取得できたエピソードはありませんでした。")
        return not failures

    out_file, needs_split = write_output(OUTPUT_DIR, target_date_str, episodes, backup=True)

    status_msg = f"{len(episodes)}件を {out_file.name} に保存しました"
    if needs_split:
        status_msg += f" (自動分割実施。生データは {target_date_str}.raw.txt)"
    logger.info(f"=== 情報収集完了: {status_msg} ===")
    for path in archive_old_outputs():
        logger.info(f"前の日付の出力を月別フォルダへ移しました: {path.relative_to(OUTPUT_DIR.parent)}")
    return True
