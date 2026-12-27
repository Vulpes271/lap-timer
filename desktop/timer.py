"""Windows Wi-Fi and the timer's local, read-only API."""

import http.client
import ipaddress
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from xml.sax.saxutils import escape


MAX_TELEMETRY = 128 * 1024 * 1024
LOCAL_NETWORKS = tuple(ipaddress.ip_network(network) for network in (
    "192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "169.254.0.0/16", "127.0.0.0/8"))


def windows_wifi(ssid, password):
    if os.name != "nt":
        raise ValueError("Poveži se z omrežjem timerja v nastavitvah Wi-Fi svojega sistema.")
    if not ssid or len(ssid.encode()) > 32 or any(ord(char) < 32 for char in ssid):
        raise ValueError("Vpiši veljaven SSID timerja.")
    hex_key = bool(re.fullmatch(r"[a-fA-F0-9]{64}", password))
    if not hex_key and not (8 <= len(password) <= 63 and all(32 <= ord(char) <= 126 for char in password)):
        raise ValueError("Vpiši geslo WPA2 timerja (8–63 znakov).")
    profile = "Lap Timer " + ssid.encode().hex()
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
      <name>{profile}</name><SSIDConfig><SSID><hex>{ssid.encode().hex().upper()}</hex>
      <name>{escape(ssid)}</name></SSID></SSIDConfig>
      <connectionType>ESS</connectionType><connectionMode>manual</connectionMode>
      <MSM><security><authEncryption><authentication>WPA2PSK</authentication>
      <encryption>AES</encryption><useOneX>false</useOneX></authEncryption>
      <sharedKey><keyType>{"networkKey" if hex_key else "passPhrase"}</keyType>
      <protected>false</protected><keyMaterial>{escape(password)}</keyMaterial></sharedKey>
      </security></MSM>
    </WLANProfile>"""

    def netsh(*arguments):
        result = subprocess.run(["netsh", "wlan", *arguments], capture_output=True, timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            if arguments[0] == "add":
                raise ValueError("Windows ni mogel dodati profila Wi-Fi. Poveži se z omrežjem timerja v nastavitvah Windows, nato izberi Preberi vožnje.")
            raise ValueError("Windows ni sprejel zahteve za povezavo. Preveri omrežje in geslo ali se poveži v nastavitvah Windows.")

    with tempfile.TemporaryDirectory(prefix="lap-wifi-") as directory:
        path = Path(directory) / "timer.xml"
        path.write_text(xml, encoding="utf-8")
        netsh("add", "profile", f"filename={path}", "user=current")
    netsh("connect", f"name={profile}", f"ssid={ssid}")


def _session(info):
    if not isinstance(info, dict) or type(info.get("id")) is not int or not 0 < info["id"] < 2**63:
        raise ValueError("Timer je poslal neveljaven ID vožnje.")
    if type(info.get("day")) is not int or not 0 <= info["day"] <= 99991231:
        raise ValueError("Timer je poslal neveljaven datum.")
    if type(info.get("lapCount")) is not int or not 0 <= info["lapCount"] <= 512:
        raise ValueError("Timer je poslal neveljavno število krogov.")
    if not isinstance(info.get("track"), str) or not isinstance(info.get("number"), int):
        raise ValueError("Timer je poslal neveljaven opis vožnje.")
    return info


def validate_ride(payload, session_id, *, card=False):
    if not isinstance(payload, dict) or not isinstance(payload.get("laps"), list):
        raise ValueError("Timer je poslal neveljavne čase.")
    info = _session(payload.get("session"))
    if info["id"] != session_id or info["lapCount"] != len(payload["laps"]):
        raise ValueError("Časi se ne ujemajo z izbrano vožnjo.")
    previous = 0
    for lap in payload["laps"]:
        if not isinstance(lap, dict) or type(lap.get("number")) is not int or type(lap.get("lapMs")) is not int:
            raise ValueError("Timer je poslal neveljavno zaporedje krogov.")
        number = lap["number"]
        if not previous < number <= 512 or (not card and number != previous + 1):
            raise ValueError("Timer je poslal neveljavno zaporedje krogov.")
        previous = number
        times = lap.get("sectorsMs")
        if not 0 < lap["lapMs"] <= 3_600_000:
            raise ValueError("Čas kroga je neveljaven.")
        if card and times is None:
            continue
        if (not isinstance(times, list) or len(times) != 3
                or not all(type(value) is int and value > 0 for value in times)
                or abs(sum(times) - lap["lapMs"]) > 3):
            raise ValueError("Sektorji se ne ujemajo s časom kroga.")
    return payload


class Timer:
    def __init__(self, address, timeout=5):
        url = urlsplit(address if "://" in address else "http://" + address)
        try:
            ip = ipaddress.IPv4Address(url.hostname or "")
            port = url.port or 80
        except ValueError as exc:
            raise ValueError("Vpiši lokalni naslov IPv4 timerja, na primer 192.168.4.1.") from exc
        if (url.scheme != "http" or url.username is not None or url.path not in ("", "/")
                or url.query or url.fragment or not any(ip in network for network in LOCAL_NETWORKS)):
            raise ValueError("Vpiši lokalni naslov IPv4 timerja, na primer 192.168.4.1.")
        self.ip, self.port = str(ip), port
        self.timeout = timeout

    def get(self, endpoint, query=None, limit=1_000_000):
        path = "/api/v1/" + endpoint
        if query:
            path += "?" + urlencode(query)
        connection = http.client.HTTPConnection(self.ip, self.port, timeout=self.timeout)
        try:
            connection.request("GET", path, headers={"Connection": "close"})
            with connection.getresponse() as response:
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise ValueError("Odgovor timerja je prevelik.")
                return response.status, response.headers, body
        finally:
            connection.close()

    def sessions(self):
        status, _, raw = self.get("sessions")
        if status != 200:
            raise ValueError(f"Timer ni vrnil seznama voženj (HTTP {status}).")
        data = json.loads(raw)
        if (not isinstance(data, dict) or data.get("version") != 1
                or not isinstance(data.get("device"), str) or not 0 < len(data["device"]) <= 128
                or not isinstance(data.get("sessions"), list)):
            raise ValueError("Timer je poslal neveljaven seznam voženj.")
        for info in data["sessions"]:
            _session(info)
        return data

    def laps(self, session_id):
        status, _, raw = self.get("laps", {"id": session_id})
        if status != 200:
            raise ValueError(f"Časi vožnje niso na voljo (HTTP {status}).")
        return validate_ride(json.loads(raw), session_id)

    def telemetry(self, session_id):
        data, total = bytearray(), None
        while total is None or len(data) < total:
            for attempt in range(3):
                status, headers, chunk = self.get("telemetry", {"id": session_id, "offset": len(data)}, limit=8192)
                if status not in (409, 503) or attempt == 2:
                    break
                time.sleep(.25 * (attempt + 1))
            if status == 404 and not data:
                return None
            if status != 200:
                raise ValueError(f"Telemetrija ni na voljo (HTTP {status}). Poskusi znova v boksih.")
            size = int(headers.get("X-Telemetry-Size") or 0)
            if not chunk or not 0 < size <= MAX_TELEMETRY or (total is not None and total != size):
                raise ValueError("Datoteka telemetrije je nepopolna ali se je med prenosom spremenila.")
            total = size
            data.extend(chunk)
            if len(data) > total:
                raise ValueError("Dolžina telemetrije ni skladna z datoteko na timerju.")
        if not data.startswith(f"LAPTIMER,1,{session_id},".encode()):
            raise ValueError("Prejeta telemetrija ne pripada izbrani vožnji.")
        return bytes(data)
