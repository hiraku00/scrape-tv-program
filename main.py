import argparse
import sys
from datetime import datetime, timedelta

from actions.append_watch_list import run_append_watch_list
from actions.gather import run_gather
from actions.merge import run_merge
from actions.open import run_open
from actions.post import run_post
from actions.xsearch import run_xsearch

# コマンド名: (説明, 実行する関数, 追加オプション)
COMMANDS = {
    "gather": ("Webスクレイピングで番組情報を収集し、結果をファイルに保存します。",
               lambda args: run_gather(args.date), []),
    "xsearch": ("X(@NHK_BS1)の告知ポストから英雄たちの選択などの放送回を取得します。",
                lambda args: run_xsearch(args.date, from_html=args.from_html),
                [("--from-html", "X検索をせず、残っているHTML（解析できなかった番組の分）を解析し直します。")]),
    "merge": ("gatherの結果とxsearchの結果を統合します。",
              lambda args: run_merge(args.date), []),
    "append": ("収集済みの情報をwatch-list DBへ登録します。",
               lambda args: run_append_watch_list(args.date), []),
    "open": ("取得した情報に含まれるURLをブラウザで一括で開きます。",
             lambda args: run_open(args.date), []),
    "post": ("取得した情報を整理してTwitterに投稿します（プレビューを出し、確認してから投稿）。",
             lambda args: run_post(args.date, assume_yes=args.yes, restart=args.restart),
             [("--yes", "確認せずに投稿します。"),
              ("--restart", "途中まで投稿した記録を使わず、最初から投稿します。")]),
}


def _date_arg(value: str) -> str:
    """日付引数を YYYYMMDD に正規化する。YYMMDD（6桁）は 20YYMMDD として扱う。

    strptime("%Y%m%d") は "261216" を 2612年1月6日と誤解釈して通してしまうため、桁数を先に検証する。
    """
    normalized = f"20{value}" if len(value) == 6 else value
    try:
        if len(normalized) != 8 or not normalized.isdigit():
            raise ValueError(value)
        datetime.strptime(normalized, "%Y%m%d")
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"日付の形式が正しくありません: {value} (例: 20260501 または 260501)") from None
    return normalized


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python main.py", description="ニュース番組の情報収集・投稿")
    subparsers = parser.add_subparsers(dest="command", metavar="コマンド")
    for name, (help_text, run, flags) in COMMANDS.items():
        sub = subparsers.add_parser(name, help=help_text, description=help_text)
        sub.add_argument("date", nargs="?", type=_date_arg, help="日付 YYYYMMDD（YYMMDDも可。省略時は前日）")
        for flag, flag_help in flags:
            sub.add_argument(flag, action="store_true", help=flag_help)
        sub.set_defaults(run=run)
    return parser


def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        sys.exit(1)

    if args.date is None:
        # デフォルトは前日
        args.date = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
        print(f"INFO: 日付が指定されていないため、前日の日付 ({args.date}) を使用します。")

    # 失敗したら終了コード1で終える（自動実行で失敗に気づけるように）
    if args.run(args) is False:
        sys.exit(1)


if __name__ == "__main__":
    main()
