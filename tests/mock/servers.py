"""가짜 하이퍼리퀴드 API 서버 + 가짜 텔레그램 서버 (테스트 전용, 내 컴퓨터 안에서만 동작)."""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeExchange:
    """SyntheticMarket을 실제 하이퍼리퀴드와 같은 주소·같은 JSON 모양으로 제공한다."""

    def __init__(self, market):
        self.m = market
        self.now = market.end
        self.calls = {}
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj, code=200):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.path.startswith("/Mainnet/leaderboard"):
                    outer.calls["leaderboard"] = outer.calls.get("leaderboard", 0) + 1
                    return self._send(outer.m.leaderboard(outer.now))
                self._send({"error": "not found"}, 404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/_control":
                    outer.now = int(body["now"])
                    return self._send({"ok": True})
                if self.path != "/info":
                    return self._send({"error": "not found"}, 404)
                typ = body.get("type")
                outer.calls[typ] = outer.calls.get(typ, 0) + 1
                m, now = outer.m, outer.now
                if typ == "allMids":
                    return self._send(m.mids(now))
                if typ == "clearinghouseState":
                    return self._send(m.clearinghouse(body["user"].lower(), now))
                if typ == "userFillsByTime":
                    return self._send(m.fills_by_time(body["user"].lower(), int(body["startTime"]),
                                                      body.get("endTime"), now))
                if typ == "portfolio":
                    return self._send(m.portfolio(body["user"].lower(), now))
                if typ == "candleSnapshot":
                    r = body["req"]
                    return self._send(m.candles(r["coin"], r["interval"], int(r["startTime"]),
                                                int(r["endTime"]), now))
                if typ == "meta":
                    return self._send({"universe": [{"name": c, "szDecimals": 3, "maxLeverage": 20}
                                                    for c in m.coins]})
                self._send({"error": f"unknown type {typ}"}, 400)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()


class FakeTelegram:
    """텔레그램 Bot API 흉내: sendMessage는 기록, getUpdates는 미리 넣어 둔 메시지를 돌려줌."""

    def __init__(self, token="123:TEST"):
        self.token = token
        self.sent = []
        self.updates = []
        self._uid = 1000
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                m = re.match(r"^/bot([^/]+)/(\w+)$", self.path)
                if not m or m.group(1) != outer.token:
                    res = {"ok": False, "error_code": 401, "description": "Unauthorized"}
                elif m.group(2) == "sendMessage":
                    outer.sent.append(body)
                    res = {"ok": True, "result": {"message_id": len(outer.sent)}}
                elif m.group(2) == "getUpdates":
                    off = int(body.get("offset", 0))
                    res = {"ok": True, "result": [u for u in outer.updates if u["update_id"] >= off]}
                else:
                    res = {"ok": False, "description": "unknown method"}
                b = json.dumps(res).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def user_says(self, text, chat_id=555):
        self._uid += 1
        self.updates.append({"update_id": self._uid,
                             "message": {"message_id": self._uid, "chat": {"id": chat_id},
                                         "text": text}})

    def stop(self):
        self.httpd.shutdown()
