"""Veri katmanı: API-Football (v3) + Open-Meteo hava durumu.

- Her çağrı diskte önbelleğe alınır (TTL'li), böylece sayfa yenilemeleri kotayı yemez.
- Günlük kota, API'nin döndürdüğü başlıklardan okunur ve saklanır.
- Anahtar yoksa DEMO verisi kullanılır.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

BASE = "https://v3.football.api-sports.io"
TZ = ZoneInfo("Europe/Istanbul")
CACHE_DIR = Path(os.environ.get("MAC_CACHE_DIR", "/tmp/mac_analiz_cache"))
CACHE_DIR.mkdir(parents=True, exist_ok=True)

LEAGUES = {
    39: "Premier Lig",
    140: "La Liga",
    135: "Serie A",
    203: "Süper Lig",
    2: "Şampiyonlar Ligi",
    3: "UEFA Avrupa Ligi",
    848: "Konferans Ligi",
}
CUP_IDS = {2, 3, 848}


class ApiError(Exception):
    pass


def _key(endpoint: str, params: dict) -> str:
    raw = endpoint + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
    return hashlib.sha1(raw.encode()).hexdigest()


def _read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text())
    except Exception:
        return default


def _write_json(p: Path, data) -> None:
    try:
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        tmp.replace(p)
    except Exception:
        pass


class Client:
    def __init__(self, api_key: str | None):
        self.api_key = (api_key or "").strip()
        self.demo = not self.api_key
        self.calls_this_session = 0
        if self.demo:
            from demo import DemoSource  # yerel modül

            self._demo = DemoSource()

    # ---------------------------------------------------------------- kota
    @staticmethod
    def quota() -> dict:
        return _read_json(CACHE_DIR / "_quota.json", {}) or {}

    def _save_quota(self, headers) -> None:
        q = {
            "limit": headers.get("x-ratelimit-requests-limit"),
            "remaining": headers.get("x-ratelimit-requests-remaining"),
            "at": datetime.now(TZ).strftime("%H:%M"),
        }
        if q["remaining"] is not None:
            _write_json(CACHE_DIR / "_quota.json", q)

    # ---------------------------------------------------------------- çağrı
    def get(self, endpoint: str, params: dict | None = None, ttl: int = 600, force: bool = False):
        params = params or {}
        if self.demo:
            return self._demo.get(endpoint, params)
        path = CACHE_DIR / f"{_key(endpoint, params)}.json"
        cached = _read_json(path)
        if cached and not force and time.time() - cached["t"] < ttl:
            return cached["data"]
        try:
            r = requests.get(
                f"{BASE}/{endpoint}",
                params=params,
                headers={"x-apisports-key": self.api_key},
                timeout=20,
            )
        except requests.RequestException as e:
            if cached:  # ağ hatasında eski veri
                return cached["data"]
            raise ApiError(f"Bağlantı hatası: {e}") from e
        self.calls_this_session += 1
        self._save_quota(r.headers)
        if r.status_code != 200:
            raise ApiError(f"API {r.status_code}: {r.text[:200]}")
        body = r.json()
        errs = body.get("errors")
        if errs and (isinstance(errs, dict) and errs or isinstance(errs, list) and errs):
            msg = json.dumps(errs, ensure_ascii=False)
            if "season" in msg.lower() or "plan" in msg.lower():
                msg += " — Ücretsiz plan bu sezona/özelliğe erişim vermiyor olabilir."
            if "requests" in msg.lower() or "limit" in msg.lower():
                msg += " — Günlük istek kotası dolmuş olabilir (00:00 UTC'de yenilenir)."
            if cached:
                return cached["data"]
            raise ApiError(msg)
        data = body.get("response", [])
        _write_json(path, {"t": time.time(), "data": data})
        return data

    # ------------------------------------------------------------ yardımcılar
    def fixtures_by_date(self, day: str):
        """Tek çağrıda o günün tüm maçları; 7 lige göre süzülür."""
        rows = self.get("fixtures", {"date": day, "timezone": "Europe/Istanbul"}, ttl=1800)
        return [f for f in rows if f["league"]["id"] in LEAGUES]

    def live_fixtures(self):
        ids = "-".join(str(i) for i in LEAGUES)
        return self.get("fixtures", {"live": ids, "timezone": "Europe/Istanbul"}, ttl=45)

    def fixture(self, fid: int, ttl: int = 60, force: bool = False):
        r = self.get("fixtures", {"id": fid, "timezone": "Europe/Istanbul"}, ttl=ttl, force=force)
        return r[0] if r else None

    def predictions(self, fid: int):
        r = self.get("predictions", {"fixture": fid}, ttl=6 * 3600)
        return r[0] if r else None

    def injuries(self, fid: int):
        return self.get("injuries", {"fixture": fid}, ttl=3 * 3600)

    def odds(self, fid: int, ttl: int = 1800):
        r = self.get("odds", {"fixture": fid}, ttl=ttl)
        return r[0] if r else None

    def live_odds(self, fid: int):
        r = self.get("odds/live", {"fixture": fid}, ttl=60)
        return r[0] if r else None

    def standings(self, league: int, season: int):
        r = self.get("standings", {"league": league, "season": season}, ttl=6 * 3600)
        return r[0]["league"]["standings"] if r else []

    def lineups(self, fid: int, ttl: int = 600, force: bool = False):
        return self.get("fixtures/lineups", {"fixture": fid}, ttl=ttl, force=force)

    def team_last(self, team: int, n: int = 1):
        return self.get("fixtures", {"team": team, "last": n, "timezone": "Europe/Istanbul"}, ttl=6 * 3600)

    def team_next(self, team: int, n: int = 2):
        return self.get("fixtures", {"team": team, "next": n, "timezone": "Europe/Istanbul"}, ttl=6 * 3600)


# ------------------------------------------------------------------ hava
def weather(city: str | None, kickoff_iso: str) -> dict | None:
    """Open-Meteo (ücretsiz, anahtarsız). Maç saatindeki tahmin."""
    if not city:
        return None
    ko = datetime.fromisoformat(kickoff_iso)
    if ko - datetime.now(ko.tzinfo) > timedelta(days=15):
        return None
    path = CACHE_DIR / f"w_{_key(city, {'d': kickoff_iso[:13]})}.json"
    c = _read_json(path)
    if c and time.time() - c["t"] < 3 * 3600:
        return c["data"]
    try:
        name = city.split(",")[0].split("(")[0].strip()
        g = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": name, "count": 1, "language": "tr"},
            timeout=10,
        ).json()
        if not g.get("results"):
            return None
        loc = g["results"][0]
        day = ko.strftime("%Y-%m-%d")
        f = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "hourly": "temperature_2m,precipitation,wind_speed_10m,snowfall",
                "timezone": "auto",
                "start_date": day,
                "end_date": day,
            },
            timeout=10,
        ).json()
        h = f["hourly"]
        idx = min(range(len(h["time"])), key=lambda i: abs(int(h["time"][i][11:13]) - ko.astimezone(ZoneInfo(f.get("timezone", "UTC"))).hour))
        data = {
            "yer": loc.get("name"),
            "sicaklik": h["temperature_2m"][idx],
            "yagis": h["precipitation"][idx],
            "ruzgar": h["wind_speed_10m"][idx],
            "kar": h.get("snowfall", [0] * len(h["time"]))[idx],
        }
        _write_json(path, {"t": time.time(), "data": data})
        return data
    except Exception:
        return None


# ------------------------------------------------------- oran geçmişi
def save_odds_snapshot(fid: int, snapshot: dict) -> list:
    """Oran hareketini izlemek için her analizde en iyi oranları saklar."""
    path = CACHE_DIR / f"oddshist_{fid}.json"
    hist = _read_json(path, []) or []
    if not hist or hist[-1]["o"] != snapshot:
        hist.append({"t": datetime.now(TZ).strftime("%d.%m %H:%M"), "o": snapshot})
        _write_json(path, hist[-50:])
    return hist


def save_analysis(fid: int, data: dict) -> None:
    _write_json(CACHE_DIR / f"analysis_{fid}.json", data)


def load_analysis(fid: int) -> dict | None:
    return _read_json(CACHE_DIR / f"analysis_{fid}.json")


def save_live_history(fid: int, hist: list) -> None:
    _write_json(CACHE_DIR / f"livehist_{fid}.json", hist[-200:])


def load_live_history(fid: int) -> list:
    return _read_json(CACHE_DIR / f"livehist_{fid}.json", []) or []
