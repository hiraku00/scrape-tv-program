import json
import os
import sys
import time
import tweepy
from datetime import datetime, timezone
from pathlib import Path
from core.logger import setup_logger
import core.output
from core.output import resolve_output_file
from core.utils import TWEET_HARD_LIMIT, TWEET_MAX_LENGTH, build_header, count_tweet_length, split_program_block
from dotenv import load_dotenv


def post_tweet_with_retry(client, text, in_reply_to_tweet_id, logger, max_retries=3, base_delay=10):
    """ツイート投稿関数 (リトライ、レート制限考慮)"""
    for attempt in range(max_retries):
        try:
            # 投稿実行
            response = client.create_tweet(
                text=text,
                in_reply_to_tweet_id=in_reply_to_tweet_id,
                user_auth=True
            )
            return response.data["id"]

        except tweepy.errors.TooManyRequests as e:
            logger.warning(f"レートリミット超過 (429エラー): {e}")
            reset_time = None
            if hasattr(e, 'response') and e.response is not None and hasattr(e.response, 'headers'):
                reset_header = e.response.headers.get('x-rate-limit-reset')
                if reset_header:
                    try:
                        reset_time = int(reset_header)
                        logger.info(f"レートリミットリセット時刻 (ヘッダーより): {datetime.fromtimestamp(reset_time, tz=timezone.utc)}")
                    except ValueError:
                        pass

            if reset_time:
                wait_time = datetime.fromtimestamp(reset_time, tz=timezone.utc) - datetime.now(timezone.utc)
                delay = max(1, wait_time.total_seconds()) + 5
                logger.warning(f"リセット時刻に基づき、{delay:.1f} 秒待機します...")
            else:
                delay = base_delay * (2 ** attempt)
                logger.warning(f"リセット時刻不明。{delay}秒待機します...")

            time.sleep(delay)

        except tweepy.errors.Forbidden as e:
            logger.error(f"Twitter APIエラー (Forbidden - 403): {e}")
            is_duplicate = False
            if hasattr(e, 'api_codes') and 187 in getattr(e, 'api_codes', []):
                is_duplicate = True
            elif "duplicate content" in str(e).lower():
                is_duplicate = True

            if is_duplicate:
                logger.error("重複ツイートのため、リトライせずに終了します。")
            else:
                logger.error("重複以外のForbiddenエラーのため、リトライせずに終了します。")
            return None

        except tweepy.errors.HTTPException as e:
            if e.response is not None and e.response.status_code == 402:
                logger.error(f"Twitter投稿エラー: 402 Payment Required - {e}")
                logger.error("【注意】Twitter API (Freeプラン) の月間ツイート数上限(1500件) または24時間上限(50件) に達した可能性があります。")
                return None
            logger.error(f"Twitter API HTTPエラー: {e}")
            return None

        except tweepy.TweepyException as e:
            logger.error(f"Tweepyエラー: {e}")
            delay = base_delay * (2 ** attempt)
            time.sleep(delay)

        except Exception as e:
            logger.error(f"予期せぬエラー: {e}", exc_info=True)
            return None

    logger.error("ツイート投稿のリトライ上限回数に達しました。")
    return None


def confirm_post(count: int, assume_yes: bool = False) -> bool:
    """投稿してよいかを確認する。--yes 指定時は確認しない。対話できない場合は投稿しない。"""
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print("対話できない環境のため投稿を中止しました（確認なしで投稿するには --yes を付けてください）。")
        return False
    try:
        answer = input(f"\n上記 {count} 件を投稿しますか？ [y/N]: ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def build_tweets(content: str, target_dt: datetime) -> list[str]:
    """出力ファイルの内容を、投稿順のツイート本文に組み立てる。"""
    content = content.strip()
    # すでにファイルにヘッダーが含まれている場合は除去する
    header = build_header(target_dt)
    if content.startswith(header):
        content = content[len(header):].strip()

    tweets = []
    for block in content.split("\n\n"):
        if not block.strip():
            continue
        # 最初のツイートにのみヘッダーを付与
        block_header = "" if tweets else header
        if block.startswith("●") and count_tweet_length(block_header + block) > TWEET_MAX_LENGTH:
            parts = split_program_block(block, block_header)
        else:
            parts = [block]
        parts[0] = block_header + parts[0]
        tweets.extend(part.strip() for part in parts)
    return tweets


def _progress_path(target_date_str: str) -> Path:
    """投稿済みのツイートの記録。最後まで投稿できたら削除する。"""
    return core.output.OUTPUT_DIR / "post_progress" / f"{target_date_str}.json"


def load_progress(path: Path, tweets: list[str]) -> list[dict]:
    """前回途中まで投稿した記録を返す。無ければ空。投稿済みの本文が今回と食い違う場合は ValueError。"""
    if not path.exists():
        return []
    posted = json.loads(path.read_text(encoding="utf-8"))
    if [p["text"] for p in posted] != tweets[:len(posted)]:
        raise ValueError("投稿済みの部分が編集されています")
    return posted


def save_progress(path: Path, posted: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(posted, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_post(target_date_str: str, assume_yes: bool = False, restart: bool = False) -> bool:
    logger = setup_logger("post")
    load_dotenv()

    # 認証情報の取得
    credentials = {
        "consumer_key": os.getenv("API_KEY"),
        "consumer_secret": os.getenv("API_SECRET"),
        "access_token": os.getenv("ACCESS_TOKEN"),
        "access_token_secret": os.getenv("ACCESS_SECRET"),
    }
    if not all(credentials.values()):
        logger.error("Twitter投稿用の認証情報(API_KEY, etc.)が.envに設定されていません。")
        return False

    # ファイルの読み込み（gather後に手編集された内容もそのまま反映する）
    # 直下に無ければ月別フォルダ（output/YYMM）も探す
    main_file = resolve_output_file(target_date_str)
    if main_file is None:
        logger.error(f"投稿対象のファイルが見つかりません: output/{target_date_str}.txt（月別フォルダも確認済み）")
        return False
    logger.info(f"投稿対象: {main_file.name}")

    tweets = build_tweets(main_file.read_text(encoding="utf-8"), datetime.strptime(target_date_str, "%Y%m%d"))
    if not tweets:
        logger.warning("ファイルが空のため、投稿をスキップします。")
        return False

    progress_path = _progress_path(target_date_str)
    try:
        posted = [] if restart else load_progress(progress_path, tweets)
    except (ValueError, KeyError, TypeError) as e:
        logger.error(f"前回の投稿の続きから再開できません: {e}")
        logger.error("投稿済みの部分を元に戻すか、最初から投稿し直す場合は --restart を付けてください。")
        return False

    # プレビュー表示
    logger.info(f"=== 投稿プレビュー (全 {len(tweets)} 件) ===")
    if posted:
        logger.info(f"前回 {len(posted)} 件目まで投稿済みのため、{len(posted) + 1} 件目から再開します。")
    for i, t in enumerate(tweets[len(posted):], len(posted) + 1):
        print(f"\n--- ツイート {i} ---\n{t}\n" + "-"*20)

    # 途中で失敗してスレッドが切れないよう、長すぎるツイートは投稿を始める前に止める
    too_long = [(i, n) for i, n in enumerate(map(count_tweet_length, tweets), 1)
                if i > len(posted) and n > TWEET_HARD_LIMIT]
    if too_long:
        for i, n in too_long:
            logger.error(f"ツイート {i} が長すぎます（{n}/{TWEET_HARD_LIMIT}。全角は2文字と数えます）")
        logger.error(f"{main_file.name} を編集して短くしてから、もう一度実行してください。")
        return False

    if not confirm_post(len(tweets) - len(posted), assume_yes):
        logger.info("投稿を中止しました。")
        return False

    try:
        return _post_thread(tweepy.Client(**credentials), tweets, posted, progress_path, logger)
    except Exception as e:
        logger.error(f"Twitter投稿予期せぬエラー: {e}")
        return False


def _post_thread(client, tweets: list[str], posted: list[dict], progress_path: Path, logger) -> bool:
    """posted の続きからスレッドとして投稿する。1件ごとに記録し、失敗したら次回そこから再開できるようにする。"""
    logger.info(f"=== 全 {len(tweets)} 件中 {len(tweets) - len(posted)} 件を投稿します ===")
    for idx in range(len(posted) + 1, len(tweets) + 1):
        logger.info(f"📝 {idx}/{len(tweets)} 件目を投稿中...")
        tweet_id = post_tweet_with_retry(
            client=client,
            text=tweets[idx - 1],
            in_reply_to_tweet_id=posted[-1]["id"] if posted else None,
            logger=logger,
        )
        if not tweet_id:
            logger.error(f"❌ {idx} 件目のツイート投稿に失敗したため、以降の投稿を中止します。")
            if posted:
                logger.error("もう一度 post を実行すると、続きから投稿します。")
            return False

        posted.append({"id": str(tweet_id), "text": tweets[idx - 1]})
        save_progress(progress_path, posted)

        if idx < len(tweets):
            logger.info("⏳ 5秒待機...")
            time.sleep(5)

    progress_path.unlink(missing_ok=True)
    logger.info("✅ すべての投稿が完了しました。")
    return True
