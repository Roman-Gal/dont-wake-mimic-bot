"""Telegram-native game bot, plus the retained standalone browser prototype."""
import argparse
import json
import os
import re
import secrets
import time
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from build import ROOT, build
from game import Store, initial, snapshot
from bot_ui import HELP_TEXT, SHORT_RULES, render


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class APIError(Exception):
    pass


class Telegram:
    def __init__(self, token):
        self.base = f"https://api.telegram.org/bot{token}/"

    def call(self, method, data=None, timeout=8):
        request = Request(self.base + method, data=encode(data or {}).encode(),
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=timeout) as response:
                result = json.load(response)
        except HTTPError as error:
            try:
                description = json.load(error).get("description", "Telegram refused request")
            except (ValueError, OSError):
                description = "Telegram refused request"
            raise APIError(f"{method}: HTTP {error.code}: {description}") from None
        except (URLError, TimeoutError, OSError):
            # Never include the request URL: it contains the bot token.
            raise APIError(f"{method}: connection failed") from None
        if not result.get("ok"):
            raise APIError(f"{method}: {result.get('description', 'failed')}")
        return result["result"]


def process_callback(api, store, query):
    message = query.get("message", {})
    chat = message.get("chat", {})
    owner = query["from"]["id"]
    message_id = message.get("message_id")
    key = f"tg:{chat.get('id')}:{message_id}"
    try:
        if chat.get("type") != "private" or chat.get("id") != owner or not message_id:
            raise PermissionError("Гра доступна лише у власному чаті з ботом")
        data = query.get("data", "")
        if not isinstance(data, str) or len(data.encode()) > 64 or not re.fullmatch(r"m:(?:s|h|[obn]:\d+)", data):
            raise ValueError("Некоректна дія")
        action = data[2:]
        if action == "h":
            store.act(key, owner, "s")
            api.call("answerCallbackQuery", dict(callback_query_id=query["id"],
                                                 text=SHORT_RULES, show_alert=True))
            return
        state = store.act(key, owner, action)
    except (ValueError, PermissionError) as error:
        api.call("answerCallbackQuery", dict(callback_query_id=query["id"],
                                             text=str(error) + ". Відкрий /play.", show_alert=True))
        return
    try:
        api.call("answerCallbackQuery", dict(callback_query_id=query["id"]))
    except APIError as error:
        print(error, flush=True)
    try:
        api.call("editMessageText", dict(chat_id=owner, message_id=message_id, **render(state)))
    except APIError as error:
        if "message is not modified" not in str(error).lower():
            # The move is committed. Old buttons and refresh return it without rerolling.
            print(error, flush=True)


def process_update(api, store, update):
    if "callback_query" in update:
        process_callback(api, store, update["callback_query"])
        return
    message = update.get("message", {})
    chat = message.get("chat", {})
    if chat.get("type") != "private":
        return
    text = message.get("text", "").split()
    command = text[0].split("@")[0] if text else ""
    if command not in ("/start", "/play", "/help"):
        return
    owner = message.get("from", {}).get("id")
    if chat["id"] != owner:
        return
    store.set_meta("last_private_chat", owner)
    if command == "/help":
        api.call("sendMessage", dict(chat_id=owner, text=HELP_TEXT))
        return
    sent = api.call("sendMessage", dict(chat_id=owner, **render(snapshot(initial()))))
    store.ensure(f"tg:{owner}:{sent['message_id']}", owner)
    store.set_meta(f"last_card:{owner}", sent["message_id"])
    print("Native game card delivered.", flush=True)


def run_bot():
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Додай BOT_TOKEN у mimic-widget/.env (приклад у .env.example).")
    api = Telegram(token)
    try:
        identity = api.call("getMe")
        if api.call("getWebhookInfo").get("url"):
            raise SystemExit("У бота вже є webhook. Використай окремого бота або вимкни його webhook.")
    except APIError as error:
        raise SystemExit(str(error)) from None
    store = Store(ROOT / "data" / "telegram.sqlite3")
    offset_key = "offset:" + str(identity["id"])
    offset = int(store.get_meta(offset_key, 0))
    print(f"@{identity.get('username', identity['id'])}: ready. Native messages and inline buttons.", flush=True)
    while True:
        try:
            updates = api.call("getUpdates", dict(offset=offset, timeout=20,
                               allowed_updates=["message", "callback_query"]), timeout=30)
            for update in updates:
                try:
                    process_update(api, store, update)
                except APIError as error:
                    print(error, flush=True)
                offset = update["update_id"] + 1
                store.set_meta(offset_key, offset)
        except APIError as error:
            print(error, flush=True)
            time.sleep(3)


def preview_server(port):
    html, raw, packed = build()
    store = Store(ROOT / "data" / "preview.sqlite3")
    shell = (ROOT / "preview" / "index.html").read_bytes()
    shim = (ROOT / "preview" / "bridge.js").read_text(encoding="utf-8")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def session(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
            except CookieError:
                pass
            key = cookie["mimic"].value if "mimic" in cookie else ""
            if not re.fullmatch(r"[a-f0-9]{64}", key):
                key = secrets.token_hex(32)
            return key

        def reply(self, body, content_type, status=200, session=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'self'")
            if session:
                self.send_header("Set-Cookie", f"mimic={session}; HttpOnly; SameSite=Strict; Path=/")
            self.end_headers()
            self.wfile.write(body)

        def valid_host(self):
            return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_GET(self):
            if not self.valid_host():
                return self.reply(b"Invalid host", "text/plain", 403)
            if self.path == "/favicon.ico":
                return self.reply(b"", "image/x-icon", 204)
            if self.path == "/":
                return self.reply(shell, "text/html; charset=utf-8")
            if self.path == "/card":
                key = self.session()
                state = store.ensure(key, key)
                bridge = shim.replace("/*INITIAL*/{}", encode(state))
                card = html.replace("<head>", '<head><meta name="viewport" content="width=device-width, initial-scale=1"><script>' + bridge + "</script>", 1)
                return self.reply(card.encode(), "text/html; charset=utf-8", session=key)
            return self.reply(b"Not found", "text/plain", 404)

        def do_POST(self):
            origin = self.headers.get("Origin")
            allowed = (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}")
            if (not self.valid_host() or origin not in allowed or
                    self.headers.get("X-Mimic-Preview") != "1"):
                return self.reply(b"Forbidden", "text/plain", 403)
            if self.path != "/api/action":
                return self.reply(b"Not found", "text/plain", 404)
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 256:
                    raise ValueError("Invalid length")
                body = json.loads(self.rfile.read(length))
                action = body.get("action") if isinstance(body, dict) else None
                if not isinstance(action, str) or not 1 <= len(action.encode()) <= 64:
                    raise ValueError("Invalid action")
                key = self.session()
                state = store.act(key, key, action)
            except (ValueError, PermissionError, UnicodeDecodeError):
                return self.reply(b'{"error":"Invalid request"}', "application/json", 400)
            return self.reply(encode(state).encode(), "application/json; charset=utf-8")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Preview: http://127.0.0.1:{port} | {raw} bytes / {packed} zlib", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Не буди міміка — Telegram bot")
    parser.add_argument("mode", choices=["preview", "bot"], nargs="?", default="bot")
    parser.add_argument("--port", type=int, default=8791)
    args = parser.parse_args()
    try:
        preview_server(args.port) if args.mode == "preview" else run_bot()
    except KeyboardInterrupt:
        print("\nStopped.")
