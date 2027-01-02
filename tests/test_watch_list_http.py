"""watch-list APIとの通信を、手元に立てたHTTPサーバーで確かめる。"""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import core.watch_list_api as api
from core.models import Episode

ENV = {"WATCH_LIST_ACCESS_CLIENT_ID": "CF-Access-Client-Id: test-id", "WATCH_LIST_ACCESS_CLIENT_SECRET": "test-secret"}


class FakeServer:
    """respond(method, path, body) -> (ステータス, 本文, 追加ヘッダー) で応答し、届いたリクエストを記録する。"""

    def __init__(self, case: unittest.TestCase, respond):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                body = json.loads(raw) if raw else None
                outer.requests.append((self.command, self.path, body, self.headers))
                status, content, headers = respond(self.command, self.path, body)
                data = content.encode() if isinstance(content, str) else json.dumps(content).encode()
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _handle

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{server.server_port}"
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        case.addCleanup(server.server_close)
        case.addCleanup(server.shutdown)


class WatchListHttpTest(unittest.TestCase):
    def setUp(self):
        for patcher in (mock.patch.dict("os.environ", ENV), mock.patch.object(api, "load_dotenv")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_reads_every_page_and_registers_only_new_items(self):
        stored = [{"sourceSystem": "other", "externalId": f"x{i}"} for i in range(100)]
        stored.append({"sourceSystem": "tv-program", "externalId": "2026-12-07:https://example.com/old"})

        def respond(method, path, body):
            if method == "POST":
                return 200, {"created": len(body["items"]), "errors": 0, "messages": []}, {}
            offset = int(parse_qs(urlsplit(path).query)["offset"][0])
            return 200, {"items": stored[offset:offset + 100], "pagination": {"hasMore": offset + 100 < len(stored)}}, {}

        server = FakeServer(self, respond)
        result = api.append_episodes_to_watch_list([
            Episode("A", "テレ東", "登録済み", "https://example.com/old?utm_source=x&fbclid=y", "22:00-22:58"),
            Episode("B", "NHK総合", "新しい回", "https://www.web.nhk/x/ep/NEW", "9:05-9:30"),
        ], "2026-12-07", api_url=server.url + "/?a=b")

        self.assertEqual(result, {"created": 1, "skipped": 1, "errors": 0})
        self.assertEqual([r[0] for r in server.requests], ["GET", "GET", "POST"])
        for _, _, _, headers in server.requests:
            self.assertEqual(headers["CF-Access-Client-Id"], "test-id")  # 「ヘッダー名: 値」の形の設定も読める
            self.assertEqual(headers["CF-Access-Client-Secret"], "test-secret")
        [item] = server.requests[-1][2]["items"]
        self.assertEqual(item["externalId"], "2026-12-07:https://www.web.nhk/x/ep/NEW")
        self.assertEqual((item["creatorName"], item["seriesTitle"], item["title"]), ("NHK", "B", "新しい回"))
        self.assertEqual(item["airedAt"], "2026-12-07T09:05")
        self.assertEqual(item["links"][0]["label"], "NHK ONE")

    def test_sends_in_batches_and_sums_results(self):
        def respond(method, path, body):
            if method == "GET":
                return 200, {"items": []}, {}
            return 200, {"created": len(body["items"]) - 1, "errors": 1, "messages": [{"error": "重複のためスキップ"}]}, {}

        server = FakeServer(self, respond)
        episodes = [Episode("A", "テレ東", str(i), f"https://example.com/{i}") for i in range(201)]
        result = api.append_episodes_to_watch_list(episodes, "2026-12-07", api_url=server.url)
        self.assertEqual([len(r[2]["items"]) for r in server.requests if r[0] == "POST"], [200, 1])
        self.assertEqual(result, {"created": 199, "skipped": 2, "errors": 2})

    def _error(self, *response):
        server = FakeServer(self, lambda *_: response)
        with self.assertRaises(api.WatchListApiError) as ctx:
            api._request_json(server.url, method="GET")
        self.assertNotIn("test-secret", str(ctx.exception))
        return str(ctx.exception)

    def test_errors_are_reported(self):
        self.assertIn("HTTP 403", self._error(403, "forbidden", {}))
        self.assertIn("JSONではありません", self._error(200, "<html>login</html>", {}))
        self.assertIn("応答形式が不正", self._error(200, [], {}))

    def test_connection_error_is_reported(self):
        with mock.patch.object(api, "build_opener") as opener:
            opener.return_value.open.side_effect = TimeoutError("timed out")
            with self.assertRaisesRegex(api.WatchListApiError, "接続に失敗"):
                api._request_json("https://wl.example.com", method="GET")

    def test_credentials_are_not_sent_to_another_site(self):
        other = FakeServer(self, lambda *_: (200, {}, {}))
        self.assertIn("別のサイト", self._error(302, "", {"Location": other.url + "/login"}))
        self.assertEqual(other.requests, [])

    def test_redirect_within_same_site_is_followed(self):
        server = FakeServer(self, lambda _m, path, _b: (200, {"ok": 1}, {}) if path == "/new" else (302, "", {"Location": "/new"}))
        self.assertEqual(api._request_json(server.url + "/old", method="GET"), {"ok": 1})

    def test_url_is_required(self):
        for value in ("", "ftp://example.com", "example.com"):
            with self.subTest(value), mock.patch.dict("os.environ", {"WATCH_LIST_API_URL": value}), \
                    self.assertRaisesRegex(api.WatchListApiError, "WATCH_LIST_API_URL"):
                api.append_episodes_to_watch_list([], "2026-12-07")


class ConversionTest(unittest.TestCase):
    def test_aired_at(self):
        for time, expected in (("21:00-21:50", "2026-12-07T21:00"), ("0:05", "2026-12-07T00:05"),
                               ("", None), ("25:00", None), ("未定", None)):
            with self.subTest(time):
                self.assertEqual(api._aired_at("2026-12-07", time), expected)

    def test_link_label(self):
        for url, label in (("https://txbiz.tv-tokyo.co.jp/wbs/oa/post_1", "テレ東BIZ"),
                           ("https://bs.tbs.co.jp/houdou1930/", "BS-TBS"), ("https://www.tbs.co.jp/x", "TBS"),
                           ("https://example.com/?u=www.web.nhk", "放送ページ")):
            with self.subTest(url):
                self.assertEqual(api._link_label(url), label)


if __name__ == "__main__":
    unittest.main()
