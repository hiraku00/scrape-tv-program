from datetime import datetime

from core.logger import setup_logger
from core.output import parse_output, resolve_output_file
from core.watch_list_api import WatchListApiError, append_episodes_to_watch_list


def run_append_watch_list(target_date_str: str) -> bool:
    """収集済みの番組情報をwatch-list DBへ追加する。"""
    logger = setup_logger("append_watch_list")
    target_date = datetime.strptime(target_date_str, "%Y%m%d")
    output_file = resolve_output_file(target_date_str)

    if output_file is None:
        logger.error(f"追記対象の収集結果が見つかりません: output/{target_date_str}.txt")
        return False

    episodes = parse_output(output_file.read_text(encoding="utf-8"))
    if not episodes:
        logger.warning("追記できる番組情報が見つかりませんでした。")
        return False

    try:
        result = append_episodes_to_watch_list(episodes, target_date.strftime("%Y-%m-%d"))
    except (WatchListApiError, OSError, ValueError) as e:
        logger.error(f"watch-list DBへの登録に失敗しました: {e}")
        return False

    logger.info(
        "watch-list DBへ%d件追加しました（重複スキップ%d件、エラー%d件）",
        result["created"],
        result["skipped"],
        result["errors"],
    )
    return result["errors"] == 0
