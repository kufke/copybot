"""텔레그램 연동: 알림 보내기 + 명령어(/status 등) 받기.

토큰이 없으면 '연습 모드'로 동작해서, 보낼 메시지를 화면과 파일(data/telegram_outbox.txt)에만 남깁니다.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from .util import fmt_kst, now_ms

HELP = (
    "🤖 카피 모의투자 봇 명령어\n"
    "/status  – 현재 평가금액·수익률\n"
    "/positions – 들고 있는 포지션\n"
    "/traders – 따라 하는 트레이더 명단\n"
    "/report – 지금까지 결과 요약\n"
    "/pause, /resume – 매매 일시정지/재개\n"
    "/help – 도움말"
)


class TelegramBot:
    def __init__(self, token: str, chat_id: str = "", api_url: str = "https://api.telegram.org",
                 outbox_path: str = "data/telegram_outbox.txt", timeout: float = 20.0,
                 prefix: str = "", listen: bool = True):
        self.token = (token or "").strip()
        self.prefix = prefix  # 계좌가 여러 개일 때 어느 계좌 알림인지 앞에 붙임
        self.listen = listen  # False면 보내기만(명령어는 다른 봇 프로그램이 받음: 같은 봇을 둘이 동시에 받으면 충돌)
        self.chat_id = str(chat_id or "").strip()
        self.api = api_url.rstrip("/")
        self.outbox = outbox_path
        self.timeout = timeout
        self.offset = 0
        self.errors = 0
        # 어떤 메시지까지 처리했는지 파일에 남겨, 프로그램을 다시 켜도 같은 명령에 두 번 답하지 않게 한다
        self.state_path = os.path.join(os.path.dirname(os.path.abspath(outbox_path)), "telegram_state.json")
        try:
            with open(self.state_path, encoding="utf-8") as f:
                st = json.load(f)
            self.offset = int(st.get("offset", 0))
            self.chat_id = self.chat_id or str(st.get("chat_id", ""))
        except (OSError, ValueError):
            pass

    def _save_state(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump({"offset": self.offset, "chat_id": self.chat_id}, f)
        except OSError:
            pass

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def _call(self, method: str, payload: dict, timeout: float | None = None):
        url = f"{self.api}/bot{self.token}/{method}"
        req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
            d = json.loads(r.read())
        if not d.get("ok"):
            raise RuntimeError(f"텔레그램 오류: {d}")
        return d["result"]

    def _log(self, text: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.outbox)), exist_ok=True)
        with open(self.outbox, "a", encoding="utf-8") as f:
            f.write(f"[{fmt_kst(now_ms(), True)}] {text}\n{'-' * 40}\n")

    def send(self, text: str) -> bool:
        text = self.prefix + text
        self._log(text)
        if not self.enabled:
            print("[텔레그램 연습모드]\n" + text)
            return False
        if not self.chat_id and self.listen:
            self.poll_commands(lambda *_: None)  # /start 보낸 사람 찾기
            if not self.chat_id:
                print("[텔레그램] chat_id를 모릅니다. 봇에게 /start 를 먼저 보내주세요.")
                return False
        try:
            for i in range(0, len(text), 3900):  # 텔레그램 한 메시지 최대 4096자
                self._call("sendMessage", {"chat_id": self.chat_id, "text": text[i:i + 3900],
                                           "disable_web_page_preview": True})
            return True
        except (urllib.error.URLError, RuntimeError, TimeoutError) as e:
            self.errors += 1
            print(f"[텔레그램] 전송 실패: {e}")
            return False

    def poll_commands(self, handler, wait_seconds: int = 0) -> int:
        """받은 메시지 중 명령어를 처리한다. handler(command, args) -> 답장 문자열.
        chat_id가 비어 있으면 처음 말을 건 사람을 주인으로 등록한다(그 외 사람은 무시)."""
        if not self.enabled or not self.listen:
            return 0
        try:
            ups = self._call("getUpdates", {"offset": self.offset, "timeout": wait_seconds},
                             timeout=wait_seconds + self.timeout)
        except (urllib.error.URLError, RuntimeError, TimeoutError) as e:
            self.errors += 1
            print(f"[텔레그램] 수신 실패: {e}")
            return 0
        n = 0
        if ups:
            self.offset = max(self.offset, max(u["update_id"] for u in ups) + 1)
            self._save_state()  # 답장 보내기 전에 먼저 기록(중간에 꺼져도 중복 답장 방지)
        for u in ups:
            self.offset = max(self.offset, u["update_id"] + 1)
            msg = u.get("message") or u.get("edited_message") or {}
            chat = str((msg.get("chat") or {}).get("id", ""))
            text = (msg.get("text") or "").strip()
            if not chat or not text:
                continue
            if not self.chat_id:
                self.chat_id = chat
                self._save_state()
                print(f"[텔레그램] 주인 chat_id 등록: {chat}")
            if chat != self.chat_id:
                continue
            if text.startswith("/"):
                parts = text.split()
                cmd = parts[0].split("@")[0].lower()
                reply = HELP if cmd in ("/start", "/help") else handler(cmd, parts[1:])
                if reply:
                    self.send(reply)
                n += 1
        return n
