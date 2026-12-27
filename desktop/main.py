"""Lap Timer workstation, served on this computer in an Edge app window or a browser."""

import argparse
import datetime
import http.client
import json
import os
import secrets
import sqlite3
import subprocess
import tempfile
import threading
import time
import webbrowser
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from card import read_recording
from demo import DEMO_DEVICE, demo_ride
from drive import Drive, MAX_BACKUP
from storage import Store, json_bytes
from telemetry import analyze
from timer import MAX_TELEMETRY, Timer, windows_wifi


ASSETS = Path(__file__).resolve().with_name("web")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/analysis.js": ("analysis.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
LOCAL_DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LapTimerDesktop"


class AppServer(ThreadingHTTPServer):
    def __init__(self, data_dir, port):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir = data_dir
        self.store = Store(data_dir / "LapTimer.sqlite")
        self.drive = Drive(data_dir / "GoogleAccount.dat")
        self.token = secrets.token_urlsafe(32)
        self.mutations = threading.Lock()
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # OAuth redirects include a one-use authorization code in the URL.
        return

    def response(self, status, content=b"", mime="application/json; charset=utf-8", download=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(content)

    def result(self, value, status=200):
        self.response(status, json_bytes(value))

    def read_body(self, limit=1_000_000):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 <= size <= limit:
            raise ValueError("Datoteka je prevelika.")
        return self.rfile.read(size)

    def read_file(self, path, limit):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= limit:
            raise ValueError("Datoteka je prazna ali prevelika.")
        with path.open("wb") as stream:
            while size:
                data = self.rfile.read(min(size, 1024 * 1024))
                if not data:
                    raise ValueError("Prenos datoteke se je prekinil.")
                stream.write(data)
                size -= len(data)

    def json(self):
        value = json.loads(self.read_body() or b"{}")
        if not isinstance(value, dict):
            raise ValueError("Podatki obrazca niso veljavni.")
        return value

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, post):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self.result({"error": "Neveljaven naslov aplikacije."}, 403)
            return
        parsed = urlsplit(self.path)
        route = parsed.path
        query = parse_qs(parsed.query)
        if post and (self.headers.get("Origin") != self.server.origin
                     or self.headers.get("X-Lap-Timer") != self.server.token):
            self.result({"error": "Odpri aplikacijo na njenem lokalnem naslovu."}, 403)
            return
        try:
            if post:
                self.write_route(route)
            else:
                self.read_route(route, query)
        except (BrokenPipeError, ConnectionResetError):
            return
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, http.client.HTTPException, subprocess.SubprocessError) as exc:
            self.result({"error": str(exc) or "Postopka ni bilo mogoče dokončati."}, 400)

    def read_route(self, route, query):
        app = self.server
        if route in STATIC:
            name, mime = STATIC[route]
            body = (ASSETS / name).read_bytes()
            if route == "/":
                body = body.replace(b"{{TOKEN}}", app.token.encode())
            self.response(200, body, mime)
        elif route == "/api/rides":
            self.result(app.store.rides())
        elif route == "/api/analysis":
            identifier = int(query["id"][0])
            self.result(analyze(*app.store.ride(query["device"][0], identifier)))
        elif route == "/api/garage":
            self.result(app.store.garage())
        elif route == "/api/garage/export":
            self.response(200, app.store.export_android(), download="track_day_log_desktop.json")
        elif route == "/api/backup":
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "LapTimer.sqlite"
                app.store.backup(path)
                # Stream the consistent snapshot, including large telemetry archives.
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", 'attachment; filename="LapTimer.sqlite"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(path.stat().st_size))
                self.end_headers()
                with path.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        self.wfile.write(chunk)
        elif route == "/api/drive":
            self.result(app.drive.status())
        elif route == "/api/drive/list":
            self.result(app.drive.backups())
        elif route == "/oauth/callback":
            message = escape(app.drive.complete(query))
            self.response(200, f"<!doctype html><meta charset=utf-8><title>Lap Timer</title><p>{message}</p>"
                               "<p>Vrni se v Lap Timer.</p>".encode(), "text/html; charset=utf-8")
        else:
            self.result({"error": "Stran ne obstaja."}, 404)

    def write_route(self, route):
        app = self.server
        if route == "/api/garage/import":
            raw = self.read_body(64 * 1024 * 1024)
            with app.mutations:
                app.store.replace_android(raw)
            self.result({"ok": True})
        elif route == "/api/garage/tyre":
            with app.mutations:
                self.result(app.store.save_tyre(self.json()))
        elif route == "/api/demo":
            with app.mutations:
                if not any(row["device"] == DEMO_DEVICE for row in app.store.rides()):
                    app.store.store_ride(DEMO_DEVICE, *demo_ride())
            self.result({"device": DEMO_DEVICE, "id": 1})
        elif route == "/api/timer/list":
            self.result(Timer(self.json()["address"]).sessions())
        elif route == "/api/timer/connect":
            body = self.json()
            timer = Timer(body["address"], timeout=1.5)
            windows_wifi(body["ssid"], body["password"])
            deadline = time.monotonic() + 16
            while time.monotonic() < deadline:
                try:
                    self.result(timer.sessions())
                    return
                except (ValueError, OSError, http.client.HTTPException):
                    time.sleep(.6)
            raise ValueError("Timer se ni odzval. Preveri, ali je Windows povezan z njegovim omrežjem, nato izberi Preberi vožnje.")
        elif route == "/api/timer/import":
            body = self.json()
            timer = Timer(body["address"])
            device = timer.sessions()["device"]
            if device != body["device"]:
                raise ValueError("Na naslovu je drug timer. Znova preberi seznam voženj.")
            session_id = int(body["id"])
            ride = timer.laps(session_id)
            warning = ""
            try:
                telemetry = timer.telemetry(session_id)
            except (ValueError, OSError, http.client.HTTPException) as exc:
                telemetry, warning = None, str(exc)
            with app.mutations:
                app.store.store_ride(device, ride, telemetry)
            self.result({"device": device, "id": session_id, "warning": warning})
        elif route == "/api/card/import":
            filename = unquote(self.headers.get("X-Lap-Filename", ""))
            device, ride, telemetry = read_recording(self.read_body(MAX_TELEMETRY), filename)
            with app.mutations:
                app.store.store_ride(device, ride, telemetry)
            self.result({"device": device, "id": ride["session"]["id"], "laps": ride["session"]["lapCount"]})
        elif route == "/api/drive/config":
            app.drive.configure(self.read_body(20_000))
            self.result(app.drive.status())
        elif route == "/api/drive/connect":
            url = app.drive.start(app.origin + "/oauth/callback")
            self.result({"url": url, "opened": webbrowser.open(url)})
        elif route == "/api/drive/disconnect":
            app.drive.sign_out()
            self.result(app.drive.status())
        elif route == "/api/drive/upload":
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "LapTimer.sqlite"
                app.store.backup(path)
                date = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                self.result(app.drive.upload(path, f"LapTimer_{date}.sqlite"))
        elif route in ("/api/restore", "/api/drive/restore"):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "LapTimer.sqlite"
                if route == "/api/restore":
                    self.read_file(path, MAX_BACKUP)
                else:
                    app.drive.download(self.json()["id"], path)
                with app.mutations:
                    app.store.restore(path, app.data_dir / "Pred-obnovo.sqlite")
            self.result({"ok": True})
        elif route == "/api/quit":
            self.result({"ok": True})
            threading.Thread(target=app.shutdown, daemon=True).start()
        else:
            self.result({"error": "Dejanje ne obstaja."}, 404)


def open_window(url, data_dir):
    paths = [Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe"
             for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA") if os.environ.get(key)]
    for edge in paths:
        if edge.is_file():
            return subprocess.Popen([str(edge), f"--app={url}", f"--user-data-dir={data_dir / 'Edge'}",
                                     "--no-first-run", "--disable-background-mode"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    webbrowser.open(url)
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true", help="open in the default browser")
    mode.add_argument("--no-open", action="store_true", help="start the local server only")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--data-dir", type=Path, default=LOCAL_DATA)
    args = parser.parse_args()
    with AppServer(args.data_dir, args.port) as app:
        print(f"Lap Timer · {app.origin}", flush=True)
        if args.no_open or args.browser:
            if args.browser:
                webbrowser.open(app.origin)
            try:
                app.serve_forever()
            except KeyboardInterrupt:
                pass
        else:
            worker = threading.Thread(target=app.serve_forever, daemon=True)
            worker.start()
            process = open_window(app.origin, args.data_dir)
            try:
                while worker.is_alive() and (process is None or process.poll() is None):
                    worker.join(.25)
            except KeyboardInterrupt:
                pass
            finally:
                app.shutdown()


if __name__ == "__main__":
    main()
