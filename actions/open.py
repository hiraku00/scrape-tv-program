import re
import webbrowser

from core.logger import setup_logger
from core.output import resolve_output_file


def run_open(target_date_str: str) -> bool:
    logger = setup_logger("open")

    file_path = resolve_output_file(target_date_str)
    if file_path is None:
        logger.error(f"対象のファイルが見つかりません: output/{target_date_str}.txt（月別フォルダも確認済み）")
        return False

    content = file_path.read_text(encoding="utf-8")

    # URLを抽出
    urls = re.findall(r"https?://\S+", content)

    if not urls:
        logger.warning("ファイル内にURLが見つかりませんでした。")
        return False

    logger.info(f"=== {len(urls)} 件のURLをブラウザで開きます ({file_path.name}) ===")

    for url in urls:
        logger.info(f"Opening: {url}")
        webbrowser.open(url)

    logger.info("✅ すべてのURLを開く処理が完了しました。")
    return True
