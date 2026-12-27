"""Google installed-app sign-in and Drive backups."""

import base64
import ctypes
import hashlib
import json
import os
import secrets
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from storage import json_bytes


TOKEN = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive.file"
TAG = "lap-timer-desktop-v1"
MAX_BACKUP = 1024 * 1024 * 1024


def windows_protect(data, decrypt=False):
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, result = Blob(len(data), buffer), Blob()
    crypt = ctypes.windll.crypt32
    protect = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not protect(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(result.data)


def request(url, data=None, headers=None, method=None, allow_resume=False):
    try:
        return urlopen(Request(url, data=data, headers=headers or {}, method=method), timeout=45)
    except HTTPError as exc:
        if allow_resume and exc.code == 308:
            return exc
        with exc:
            code = exc.code
        if code in (401, 403):
            raise ValueError(f"Google Drive je zavrnil dostop (HTTP {code}). Preveri račun, Drive API in dovoljenja.") from None
        raise ValueError(f"Napaka pri povezavi z Googlom (HTTP {code}).") from None


class Drive:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.config, self.session, self.pending = {}, {}, None
        self.message = ""
        if os.name == "nt" and path.exists():
            try:
                saved = json.loads(windows_protect(path.read_bytes(), decrypt=True))
                self.config, self.session = saved["client"], saved["account"]
            except (OSError, ValueError, KeyError):
                self.message = "Shranjene Google prijave ni mogoče odpreti. Poveži račun znova."

    def _save(self):
        if os.name == "nt":
            temporary = self.path.with_suffix(".tmp")
            temporary.write_bytes(windows_protect(json_bytes({"client": self.config, "account": self.session})))
            temporary.replace(self.path)

    def configure(self, raw):
        data = json.loads(raw)
        installed = data.get("installed") if isinstance(data, dict) else None
        if not isinstance(installed, dict):
            raise ValueError("Izberi OAuth JSON odjemalca vrste Desktop app iz Google Cloud.")
        values = {key: installed.get(key) for key in ("client_id", "client_secret")}
        if not all(isinstance(value, str) and value for value in values.values()) or not values["client_id"].endswith(".apps.googleusercontent.com"):
            raise ValueError("Izberi OAuth JSON odjemalca vrste Desktop app iz Google Cloud.")
        with self.lock:
            self.config, self.session, self.pending = values, {}, None
            self.message = ""
            self._save()

    def status(self):
        with self.lock:
            return {"configured": bool(self.config), "account": self.session.get("account"),
                    "pending": bool(self.pending and time.monotonic() < self.pending["until"]),
                    "message": self.message}

    def start(self, redirect):
        with self.lock:
            if not self.config:
                raise ValueError("Najprej izberi Google OAuth JSON za namizno aplikacijo.")
            verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            self.message = ""
            self.pending = dict(redirect=redirect, verifier=verifier, state=state, until=time.monotonic() + 300)
            query = urlencode({
                "client_id": self.config["client_id"], "redirect_uri": redirect, "response_type": "code",
                "scope": SCOPE, "access_type": "offline", "prompt": "consent select_account", "state": state,
                "code_challenge": challenge, "code_challenge_method": "S256",
            })
        return "https://accounts.google.com/o/oauth2/v2/auth?" + query

    def _exchange(self, values):
        data = urlencode(self.config | values).encode()
        with request(TOKEN, data, {"Content-Type": "application/x-www-form-urlencoded"}) as result:
            return json.load(result)

    def complete(self, query):
        with self.lock:
            pending = self.pending
            if not pending or time.monotonic() >= pending["until"] or not secrets.compare_digest(
                query.get("state", [""])[0].encode(), pending["state"].encode()
            ):
                return "Prijava je potekla. Začni novo prijavo v aplikaciji."
            self.pending = None
            try:
                if query.get("error") or not query.get("code"):
                    raise ValueError("Uporabnik ni odobril dostopa do Google Drive.")
                tokens = self._exchange({
                    "code": query["code"][0], "redirect_uri": pending["redirect"],
                    "code_verifier": pending["verifier"], "grant_type": "authorization_code",
                })
                with request(API + "/about?fields=user(emailAddress,displayName)", headers={
                    "Authorization": "Bearer " + tokens["access_token"],
                }) as result:
                    user = json.load(result)["user"]
                self.session = {
                    "account": user.get("emailAddress") or user.get("displayName") or "Google Drive",
                    "refresh_token": tokens.get("refresh_token"),
                    "access_token": tokens["access_token"], "until": time.time() + tokens["expires_in"],
                }
                self._save()
                self.message = "Google račun je povezan."
            except (OSError, ValueError, KeyError) as exc:
                self.message = f"Prijava ni uspela. {exc}"
            return self.message

    def sign_out(self):
        with self.lock:
            self.session, self.pending = {}, None
            self.message = ""
            self._save()

    def _headers(self):
        with self.lock:
            if not self.session:
                raise ValueError("Najprej poveži Google račun.")
            if time.time() + 60 >= self.session["until"]:
                if not self.session.get("refresh_token"):
                    raise ValueError("Google prijava je potekla. Ponovno poveži račun.")
                token = self._exchange({"refresh_token": self.session["refresh_token"], "grant_type": "refresh_token"})
                self.session.update(access_token=token["access_token"], until=time.time() + token["expires_in"])
                self._save()
            return {"Authorization": "Bearer " + self.session["access_token"]}

    def backups(self):
        filters = {"q": f"trashed = false and appProperties has {{ key='backup' and value='{TAG}' }}",
                   "fields": "nextPageToken,files(id,name,modifiedTime,size,webViewLink)",
                   "orderBy": "modifiedTime desc", "pageSize": 100}
        files = []
        while True:
            with request(API + "/files?" + urlencode(filters), headers=self._headers()) as result:
                data = json.load(result)
            files.extend(data.get("files", []))
            if not data.get("nextPageToken"):
                return files
            filters["pageToken"] = data["nextPageToken"]

    def upload(self, path, name):
        total = path.stat().st_size
        metadata = {"name": name, "appProperties": {"backup": TAG}, "mimeType": "application/octet-stream"}
        headers = self._headers() | {"Content-Type": "application/json",
                                   "X-Upload-Content-Type": "application/octet-stream",
                                   "X-Upload-Content-Length": str(total)}
        with request(UPLOAD + "?uploadType=resumable&fields=id,name,webViewLink",
                     json_bytes(metadata), headers) as created:
            location = created.headers["Location"]
        upload_url = urlsplit(location)
        if upload_url.scheme != "https" or upload_url.hostname not in ("www.googleapis.com", "content.googleapis.com"):
            raise ValueError("Google je vrnil neveljaven naslov za nalaganje.")
        with path.open("rb") as stream:
            offset = 0
            while offset < total:
                data = stream.read(min(total - offset, 4 * 1024 * 1024))
                headers = self._headers() | {"Content-Type": "application/octet-stream",
                                           "Content-Range": f"bytes {offset}-{offset + len(data) - 1}/{total}"}
                with request(location, data, headers, method="PUT", allow_resume=True) as response:
                    if response.code in (200, 201):
                        return json.load(response)
                    end = response.headers.get("Range", "").removeprefix("bytes=0-")
                    acknowledged = int(end) + 1 if end.isdecimal() else 0
                    if not offset < acknowledged <= offset + len(data):
                        raise ValueError("Google Drive ni potrdil nalaganja. Poskusi znova.")
                    offset = acknowledged
                    stream.seek(offset)
        raise ValueError("Google Drive ni potrdil končne datoteke.")

    def download(self, file_id, path):
        file_url = API + "/files/" + quote(file_id, safe="")
        with request(file_url + "?fields=appProperties,size", headers=self._headers()) as response:
            info = json.load(response)
        size = int(info.get("size", 0))
        if info.get("appProperties", {}).get("backup") != TAG or not 0 < size <= MAX_BACKUP:
            raise ValueError("Izbrana datoteka ni združljiva namizna kopija.")
        with request(file_url + "?alt=media", headers=self._headers()) as response, path.open("wb") as target:
            remaining = size
            while remaining:
                data = response.read(min(remaining, 1024 * 1024))
                if not data:
                    raise ValueError("Prenos kopije z Google Drive se je prekinil.")
                target.write(data)
                remaining -= len(data)
