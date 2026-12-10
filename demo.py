"""DEMO verisi: API anahtarı girilmeden uygulamanın nasıl çalıştığını gösterir.
Biçim API-Football v3 yanıtlarıyla aynıdır. Takımlar gerçek, sayılar UYDURMADIR.
Canlı maçlar saate göre ilerler (her 100 dakikada bir başa döner).
"""
from __future__ import annotations

import math
import random
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")

# id, ad, şehir, hücum, savunma (1 = lig ortalaması)
TEAMS = {
    611: ("Fenerbahçe", "Istanbul", 1.25, 0.85),
    645: ("Galatasaray", "Istanbul", 1.35, 0.80),
    549: ("Beşiktaş", "Istanbul", 1.10, 0.95),
    998: ("Trabzonspor", "Trabzon", 1.00, 1.00),
    42: ("Arsenal", "London", 1.40, 0.70),
    49: ("Chelsea", "London", 1.20, 0.95),
    541: ("Real Madrid", "Madrid", 1.45, 0.80),
    536: ("Sevilla", "Sevilla", 0.90, 1.10),
    505: ("Inter", "Milano", 1.30, 0.75),
    492: ("Napoli", "Napoli", 1.15, 0.90),
    157: ("Bayern München", "München", 1.55, 0.85),
    85: ("Paris Saint Germain", "Paris", 1.40, 0.85),
    50: ("Manchester City", "Manchester", 1.40, 0.85),
    530: ("Atletico Madrid", "Madrid", 1.05, 0.80),
}
LEAGUE_META = {
    203: ("Süper Lig", "Turkey"),
    39: ("Premier League", "England"),
    140: ("La Liga", "Spain"),
    135: ("Serie A", "Italy"),
    2: ("UEFA Champions League", "World"),
    3: ("UEFA Europa League", "World"),
    848: ("UEFA Europa Conference League", "World"),
}

PLAYERS = ["Kaleci", "Sağ bek", "Stoper A", "Stoper B", "Sol bek", "Ön libero", "Merkez OS",
           "Sağ kanat", "10 numara", "Sol kanat", "Santrfor", "Yedek 1", "Yedek 2", "Yedek 3"]


def _now():
    return datetime.now(TZ)


class DemoSource:
    def __init__(self):
        now = _now()
        base = now.replace(minute=0, second=0, microsecond=0)
        cycle = int(time.time() // 60) % 100  # canlı maç dakikası için döngü
        self.cycle = cycle
        # (id, lig, ev, dep, başlama)
        self.fx = [
            (900001, 203, 645, 611, base + timedelta(hours=2), "Regular Season - 15"),
            (900002, 39, 42, 49, base + timedelta(minutes=50), "Regular Season - 16"),
            (900003, 140, 541, 536, base + timedelta(hours=5), "Regular Season - 16"),
            (900004, 135, 505, 492, base + timedelta(hours=26), "Regular Season - 15"),
            (900005, 2, 157, 85, now - timedelta(minutes=cycle + (15 if cycle > 45 else 0)), "League Stage - 6"),
            (900006, 848, 549, 998, now - timedelta(minutes=(cycle + 37) % 100), "League Stage - 6"),
            (900007, 3, 50, 530, base + timedelta(hours=3), "League Stage - 6"),
        ]

    # ---------------------------------------------------------- yönlendirme
    def get(self, endpoint, params):
        p = params
        if endpoint == "fixtures":
            if "id" in p:
                f = self._find(int(p["id"]))
                return [self._fixture(f, detail=True)] if f else []
            if "live" in p:
                return [self._fixture(f) for f in self.fx if self._minute(f) is not None]
            if "date" in p:
                return [self._fixture(f) for f in self.fx]
            if "team" in p and "last" in p:
                t = int(p["team"])
                return [self._past(t, d) for d in (4,)]
            if "team" in p and "next" in p:
                t = int(p["team"])
                return [self._past(t, -d) for d in (3, 7)]
        if endpoint == "predictions":
            return [self._pred(self._find(int(p["fixture"])))]
        if endpoint == "injuries":
            return self._inj(self._find(int(p["fixture"])))
        if endpoint == "odds":
            return [self._odds(self._find(int(p["fixture"])))]
        if endpoint == "odds/live":
            return self._live_odds(self._find(int(p["fixture"])))
        if endpoint == "standings":
            return self._stand(int(p["league"]))
        if endpoint == "fixtures/lineups":
            f = self._find(int(p["fixture"]))
            return self._lineups(f) if f and (f[4] - _now()).total_seconds() < 3600 else []
        return []

    def _find(self, fid):
        return next((f for f in self.fx if f[0] == fid), None)

    # ------------------------------------------------------------ dakika
    def _minute(self, f):
        el = (_now() - f[4]).total_seconds() / 60
        if el < 0 or el > 110:
            return None
        if el <= 47:
            return int(el)
        if el <= 62:
            return 45  # devre arası
        return min(90, int(el - 15))

    def _lam(self, f):
        h, a = TEAMS[f[2]], TEAMS[f[3]]
        return 1.45 * h[2] * a[3] * 1.05, 1.15 * a[2] * h[3]

    # ------------------------------------------------------------ maç
    def _fixture(self, f, detail=False):
        fid, lg, h, a, ko, rnd = f
        m = self._minute(f)
        el_total = (_now() - ko).total_seconds() / 60
        if m is None:
            status = {"long": "Not Started", "short": "NS", "elapsed": None} if el_total < 0 else {"long": "Match Finished", "short": "FT", "elapsed": 90}
        elif 47 < el_total <= 62:
            status = {"long": "Halftime", "short": "HT", "elapsed": 45}
        else:
            status = {"long": "Second Half" if m > 45 else "First Half", "short": "2H" if m > 45 else "1H", "elapsed": m}
        st = self._stats(f, m or 0) if m is not None else None
        goals = {"home": st["gh"], "away": st["ga"]} if st else {"home": None, "away": None}
        out = {
            "fixture": {"id": fid, "referee": "Demo Hakem", "timezone": "Europe/Istanbul", "date": ko.isoformat(),
                        "timestamp": int(ko.timestamp()), "venue": {"id": 1, "name": TEAMS[h][0] + " Stadı", "city": TEAMS[h][1]},
                        "status": status},
            "league": {"id": lg, "name": LEAGUE_META[lg][0], "country": LEAGUE_META[lg][1], "season": 2026, "round": rnd},
            "teams": {"home": {"id": h, "name": TEAMS[h][0]}, "away": {"id": a, "name": TEAMS[a][0]}},
            "goals": goals,
        }
        if detail and st:
            out["events"] = st["events"]
            out["statistics"] = [
                {"team": {"id": h, "name": TEAMS[h][0]}, "statistics": st["home"]},
                {"team": {"id": a, "name": TEAMS[a][0]}, "statistics": st["away"]},
            ]
            out["lineups"] = self._lineups(f)
        return out

    def _stats(self, f, m):
        """Dakikaya kadar deterministik olay üretimi (aynı tohum = tutarlı geçmiş)."""
        rng = random.Random(f[0])
        lh, la = self._lam(f)
        s = {k: [0, 0] for k in ("on", "off", "blk", "in", "out", "cor", "foul", "yc", "rc", "sav", "xg")}
        gh = ga = 0
        events = []
        for minute in range(1, 91):
            # baskı dalgaları
            wave = math.sin(minute / 9 + f[0] % 7)
            for side, lam in ((0, lh), (1, la)):
                push = 1 + 0.6 * (wave if side == 0 else -wave)
                r_shot = lam / 95 * 9 * push
                roll = [rng.random() for _ in range(8)]
                if minute > m:
                    continue
                if roll[0] < r_shot:
                    inside = roll[1] < 0.6
                    s["in" if inside else "out"][side] += 1
                    xg = 0.13 if inside else 0.04
                    s["xg"][side] += xg
                    k = roll[2]
                    if k < 0.33:
                        s["on"][side] += 1
                        if roll[3] < xg / 0.33 * 1.1:
                            if side == 0:
                                gh += 1
                            else:
                                ga += 1
                            events.append({"time": {"elapsed": minute, "extra": None}, "team": {"id": f[2 + side], "name": TEAMS[f[2 + side]][0]},
                                           "player": {"name": PLAYERS[rng.randint(7, 10)]}, "type": "Goal", "detail": "Normal Goal"})
                        else:
                            s["sav"][1 - side] += 1
                    elif k < 0.6:
                        s["blk"][side] += 1
                        if roll[4] < 0.30:
                            s["cor"][side] += 1
                    else:
                        s["off"][side] += 1
                if roll[5] < 0.022 * push:
                    s["cor"][side] += 1
                if roll[6] < 0.13:
                    s["foul"][side] += 1
                    if roll[7] < 0.15:
                        s["yc"][side] += 1
                        events.append({"time": {"elapsed": minute, "extra": None}, "team": {"id": f[2 + side], "name": TEAMS[f[2 + side]][0]},
                                       "player": {"name": PLAYERS[rng.randint(1, 6)]}, "type": "Card", "detail": "Yellow Card"})
        poss_h = 50 + int(10 * (TEAMS[f[2]][2] - TEAMS[f[3]][2]) * 2)

        def side(i, poss):
            return [
                {"type": "Shots on Goal", "value": s["on"][i]},
                {"type": "Shots off Goal", "value": s["off"][i]},
                {"type": "Total Shots", "value": s["on"][i] + s["off"][i] + s["blk"][i]},
                {"type": "Blocked Shots", "value": s["blk"][i]},
                {"type": "Shots insidebox", "value": s["in"][i]},
                {"type": "Shots outsidebox", "value": s["out"][i]},
                {"type": "Fouls", "value": s["foul"][i]},
                {"type": "Corner Kicks", "value": s["cor"][i]},
                {"type": "Ball Possession", "value": f"{poss}%"},
                {"type": "Yellow Cards", "value": s["yc"][i]},
                {"type": "Red Cards", "value": s["rc"][i]},
                {"type": "Goalkeeper Saves", "value": s["sav"][i]},
                {"type": "expected_goals", "value": f"{s['xg'][i]:.2f}"},
            ]
        return {"gh": gh, "ga": ga, "events": events, "home": side(0, poss_h), "away": side(1, 100 - poss_h)}

    def _past(self, team, days_ago):
        d = _now() - timedelta(days=days_ago)
        return {"fixture": {"id": 800000 + team + days_ago, "date": d.isoformat(), "status": {"short": "FT" if days_ago > 0 else "NS"}},
                "league": {"id": 2 if days_ago == -3 and team in (645, 42, 541, 505) else 203, "name": "Demo"},
                "teams": {"home": {"id": team, "name": TEAMS.get(team, ("?",))[0]}, "away": {"id": 1, "name": "Rakip"}},
                "goals": {"home": 1, "away": 1}}

    # ---------------------------------------------------------- tahmin
    def _pred(self, f):
        fid, lg, h, a, ko, rnd = f

        def team(t, home):
            n = TEAMS[t]
            gf_h = round(1.45 * n[2] * 1.05, 2)
            gf_a = round(1.15 * n[2], 2)
            ga_h = round(1.15 * n[3], 2)
            ga_a = round(1.45 * n[3], 2)
            att = int(50 + (n[2] - 1) * 100)
            de = int(50 + (1 - n[3]) * 100)
            return {"id": t, "name": n[0],
                    "last_5": {"form": f"{(att + de) // 2}%", "att": f"{att}%", "def": f"{de}%",
                               "goals": {"for": {"total": int(gf_h * 5), "average": str(gf_h)}, "against": {"total": int(ga_h * 5), "average": str(ga_h)}}},
                    "league": {"form": "WWDLWWDW" if att > 60 else "DLWDLWDL",
                               "fixtures": {"played": {"home": 7, "away": 7, "total": 14}},
                               "goals": {"for": {"average": {"home": str(gf_h), "away": str(gf_a), "total": str(round((gf_h + gf_a) / 2, 2))}},
                                         "against": {"average": {"home": str(ga_h), "away": str(ga_a), "total": str(round((ga_h + ga_a) / 2, 2))}}}}}
        h2h = [{"teams": {"home": {"id": h}, "away": {"id": a}}, "goals": {"home": g1, "away": g2}, "fixture": {"date": f"202{5 - i // 2}-0{i + 1}-10"}}
               for i, (g1, g2) in enumerate([(2, 1), (1, 1), (0, 2), (3, 2), (1, 0)])]
        return {"predictions": {"advice": "Demo tavsiye: " + TEAMS[h][0] + " veya beraberlik", "percent": {"home": "45%", "draw": "28%", "away": "27%"}},
                "teams": {"home": team(h, True), "away": team(a, False)}, "h2h": h2h}

    def _inj(self, f):
        fid, lg, h, a, *_ = f
        rows = [(h, "Sol kanat", "Diz sakatlığı", "Missing Fixture"), (a, "Stoper A", "Kırmızı kart cezası", "Missing Fixture"),
                (a, "Santrfor", "Kas sakatlığı", "Questionable")]
        return [{"player": {"name": p, "type": t, "reason": r}, "team": {"id": tm, "name": TEAMS[tm][0]}} for tm, p, r, t in rows]

    # ------------------------------------------------------------ oran
    def _odds(self, f):
        lh, la = self._lam(f)
        lh *= 0.97
        from model import score_matrix, market_probs
        mp = market_probs(score_matrix(lh, la))
        rng = random.Random(f[0] * 3)
        books = []
        for name, margin in (("Bet365", 1.055), ("Pinnacle", 1.025), ("1xBet", 1.04), ("Bwin", 1.065), ("Marathonbet", 1.035)):
            def o(p):
                return f"{max(1.01, 1 / (p * margin) * (1 + rng.uniform(-0.03, 0.03))):.2f}"
            corners = 9.6 + (TEAMS[f[2]][2] + TEAMS[f[3]][2] - 2) * 3
            pc = 1 / (1 + math.exp(-(corners - 9.5) * 0.45))
            books.append({"id": 1, "name": name, "bets": [
                {"id": 1, "name": "Match Winner", "values": [{"value": "Home", "odd": o(mp["1"])}, {"value": "Draw", "odd": o(mp["X"])}, {"value": "Away", "odd": o(mp["2"])}]},
                {"id": 12, "name": "Double Chance", "values": [{"value": "Home/Draw", "odd": o(mp["1X"])}, {"value": "Home/Away", "odd": o(mp["12"])}, {"value": "Draw/Away", "odd": o(mp["X2"])}]},
                {"id": 5, "name": "Goals Over/Under", "values": [x for ln in ("1.5", "2.5", "3.5") for x in
                                                                 ({"value": f"Over {ln}", "odd": o(mp[f"Ü{ln}"])}, {"value": f"Under {ln}", "odd": o(mp[f"A{ln}"])})]},
                {"id": 8, "name": "Both Teams Score", "values": [{"value": "Yes", "odd": o(mp["KG Var"])}, {"value": "No", "odd": o(mp["KG Yok"])}]},
                {"id": 45, "name": "Corners Over Under", "values": [{"value": "Over 9.5", "odd": o(pc)}, {"value": "Under 9.5", "odd": o(1 - pc)}]},
                {"id": 80, "name": "Cards Over/Under", "values": [{"value": "Over 4.5", "odd": o(0.48)}, {"value": "Under 4.5", "odd": o(0.52)}]},
            ]})
        return {"bookmakers": books, "update": _now().isoformat()}

    def _live_odds(self, f):
        m = self._minute(f)
        if m is None:
            return []
        st = self._stats(f, m)
        tot = st["gh"] + st["ga"]
        rem = max(1, 95 - m)
        lh, la = self._lam(f)
        p = 1 - math.exp(-(lh + la) * rem / 95)
        return [{"fixture": {"id": f[0], "status": {"elapsed": m}},
                 "odds": [{"id": 36, "name": "Over/Under Line", "values": [
                     {"value": "Over", "odd": f"{1 / (p * 1.07):.2f}", "handicap": f"{tot + 0.5}", "main": True, "suspended": False},
                     {"value": "Under", "odd": f"{1 / ((1 - p) * 1.07):.2f}", "handicap": f"{tot + 0.5}", "main": True, "suspended": False}]}]}]

    # --------------------------------------------------------- puan durumu
    def _stand(self, lg):
        if lg in (2, 3, 848):
            return []
        ids = [t for t in TEAMS][:8] if lg == 203 else list(TEAMS)[4:12]
        rows = []
        for i, t in enumerate(sorted(ids, key=lambda t: -TEAMS[t][2] / TEAMS[t][3])):
            rows.append({"rank": i + 1, "team": {"id": t, "name": TEAMS[t][0]}, "points": 36 - i * 3, "goalsDiff": 15 - i * 3,
                         "form": "WWDLW", "description": "Promotion - Champions League" if i < 2 else ("Relegation" if i > 5 else None),
                         "all": {"played": 15}})
        for j in range(8, 18):
            rows.append({"rank": j + 1, "team": {"id": 7000 + j, "name": f"Takım {j}"}, "points": 15 - j // 2, "goalsDiff": -j,
                         "form": "LDLLW", "description": "Relegation" if j >= 15 else None, "all": {"played": 15}})
        return [{"league": {"standings": [rows]}}]

    def _lineups(self, f):
        out = []
        for t in (f[2], f[3]):
            out.append({"team": {"id": t, "name": TEAMS[t][0]}, "formation": "4-2-3-1",
                        "coach": {"name": "Demo Hoca"},
                        "startXI": [{"player": {"id": t * 100 + i, "name": PLAYERS[i], "number": i + 1, "pos": "GDDDDMMMMMF"[i]}} for i in range(11)],
                        "substitutes": [{"player": {"id": t * 100 + 11 + i, "name": PLAYERS[11 + i], "number": 12 + i}} for i in range(3)]})
        return out
