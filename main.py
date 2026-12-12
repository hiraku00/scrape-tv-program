import sys
from datetime import datetime, timedelta
from actions.gather import run_gather
from actions.post import run_post
from actions.open import run_open
from actions.append_watch_list import run_append_watch_list
from actions.xsearch import run_xsearch
from actions.merge import run_merge

def print_help():
    print("""
使用方法: python main.py [コマンド] [日付:YYYYMMDD] [オプション] (日付省略時は前日)
コマンド一覧:
  gather   - Webスクレイピングで番組情報を収集し、結果をファイルに保存します。
  xsearch  - X(@NHK_BS1)の告知ポストから英雄たちの選択などの放送回を取得します。
             --from-html: X検索をせず、保存済みのHTMLを解析し直します。
  merge    - gatherの結果とxsearchの結果を統合します。
  append   - 収集済みの情報をwatch-list DBへ登録します。
  open     - 取得した情報に含まれるURLをブラウザで一括で開きます。
  post     - 取得した情報を整理してTwitterに投稿します（プレビューを出し、確認してから投稿）。
             --yes: 確認せずに投稿します。
""")

def main():
    if len(sys.argv) < 2:
        print_help()
        sys.exit(1)

    command = sys.argv[1]
    options = [a for a in sys.argv[2:] if a.startswith("--")]
    positionals = [a for a in sys.argv[2:] if not a.startswith("--")]

    if positionals:
        target_date = positionals[0]
    else:
        # デフォルトは前日
        target_date = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
        print(f"INFO: 日付が指定されていないため、前日の日付 ({target_date}) を使用します。")

    try:
        datetime.strptime(target_date, "%Y%m%d")
    except ValueError:
        print(f"エラー: 日付の形式が正しくありません: {target_date} (例: 20260501)")
        sys.exit(1)

    if command == "gather":
        run_gather(target_date)
    elif command == "xsearch":
        run_xsearch(target_date, from_html="--from-html" in options)
    elif command == "merge":
        run_merge(target_date)
    elif command == "append":
        run_append_watch_list(target_date)
    elif command == "open":
        run_open(target_date)
    elif command == "post":
        run_post(target_date, assume_yes="--yes" in options)
    else:
        print(f"エラー: 不明なコマンドです: {command}")
        print_help()
        sys.exit(1)

if __name__ == "__main__":
    main()
