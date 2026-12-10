"""Maç önü modeli.

1) Takımların iç/dış saha gol ortalamalarından Poisson gol beklentisi (λ)
2) Form, sakat/cezalı, motivasyon, yorgunluk, rotasyon, hava, H2H, kupa turu ayarları
3) Bahis oranlarından (marj temizlenmiş) piyasanın λ'sı
4) İkisinin harmanı → tüm pazarlar için olasılık → en iyi oranla karşılaştırma → değer + yıldız
"""
from __future__ import annotations

import math
import re
from datetime import datetime

MAX_G = 10
RHO = -0.06  # Dixon-Coles düşük skor düzeltmesi
PRIOR_H, PRIOR_A = 1.45, 1.15


# ------------------------------------------------------------- olasılık
def _pois(k, lam):
    return math.exp(-lam) * lam**k / math.factorial(k)


def score_matrix(lh, la):
    m = [[_pois(i, lh) * _pois(j, la) for j in range(MAX_G + 1)] for i in range(MAX_G + 1)]
    tau = {(0, 0): 1 - lh * la * RHO, (0, 1): 1 + lh * RHO, (1, 0): 1 + la * RHO, (1, 1): 1 - RHO}
    for (i, j), t in tau.items():
        m[i][j] *= max(t, 0.0)
    s = sum(map(sum, m))
    return [[v / s for v in row] for row in m]


def market_probs(m):
    p = {"1": 0.0, "X": 0.0, "2": 0.0, "KG Var": 0.0}
    tot = {}
    for i, row in enumerate(m):
        for j, v in enumerate(row):
            if i > j:
                p["1"] += v
            elif i == j:
                p["X"] += v
            else:
                p["2"] += v
            if i and j:
                p["KG Var"] += v
            tot[i + j] = tot.get(i + j, 0) + v
    p["KG Yok"] = 1 - p["KG Var"]
    p["1X"], p["X2"], p["12"] = p["1"] + p["X"], p["X"] + p["2"], p["1"] + p["2"]
    for ln in (0.5, 1.5, 2.5, 3.5, 4.5):
        over = sum(v for g, v in tot.items() if g > ln)
        p[f"Ü{ln}"], p[f"A{ln}"] = over, 1 - over
    p["Ev Ü0.5"] = 1 - sum(m[0])
    p["Ev Ü1.5"] = 1 - sum(m[0]) - sum(m[1])
    p["Dep Ü0.5"] = 1 - sum(row[0] for row in m)
    return p


def top_scores(m, n=5):
    cells = [((i, j), m[i][j]) for i in range(6) for j in range(6)]
    return sorted(cells, key=lambda x: -x[1])[:n]


# ----------------------------------------------------------------- oranlar
LABELS = {
    "Match Winner": {"Home": "1", "Draw": "X", "Away": "2"},
    "Double Chance": {"Home/Draw": "1X", "Home/Away": "12", "Draw/Away": "X2"},
    "Both Teams Score": {"Yes": "KG Var", "No": "KG Yok"},
}
GROUPS_FIXED = [("1", "X", "2"), ("KG Var", "KG Yok")]


def parse_odds(item):
    """{pazar: {"best": oran, "best_bm": ad, "avg": ort, "n": adet, "pin": pinnacle}}"""
    out = {}
    if not item:
        return out
    for bm in item.get("bookmakers", []):
        for bet in bm.get("bets", []):
            name = bet.get("name", "")
            for v in bet.get("values", []):
                val = str(v.get("value", ""))
                key = None
                if name in LABELS:
                    key = LABELS[name].get(val)
                elif name == "Goals Over/Under":
                    mm = re.match(r"(Over|Under) (\d+\.5)$", val)
                    if mm:
                        key = ("Ü" if mm[1] == "Over" else "A") + mm[2]
                elif name == "Corners Over Under":
                    mm = re.match(r"(Over|Under) (\d+\.5)$", val)
                    if mm:
                        key = "Korner " + ("Ü" if mm[1] == "Over" else "A") + mm[2]
                elif name == "Cards Over/Under":
                    mm = re.match(r"(Over|Under) (\d+\.5)$", val)
                    if mm:
                        key = "Kart " + ("Ü" if mm[1] == "Over" else "A") + mm[2]
                if not key:
                    continue
                try:
                    odd = float(v["odd"])
                except (TypeError, ValueError, KeyError):
                    continue
                if odd <= 1.0:
                    continue
                d = out.setdefault(key, {"all": [], "pin": None})
                d["all"].append((bm.get("name", "?"), odd))
                if "pinnacle" in bm.get("name", "").lower():
                    d["pin"] = odd
    for k, d in out.items():
        bm, best = max(d["all"], key=lambda x: x[1])
        d.update(best=best, best_bm=bm, avg=sum(o for _, o in d["all"]) / len(d["all"]), n=len(d["all"]))
    return out


def _pairs(odds):
    """Marj temizlemek için tamamlayıcı pazar grupları."""
    groups = [g for g in GROUPS_FIXED if all(k in odds for k in g)]
    for k in odds:
        for pre in ("", "Korner ", "Kart "):
            if k.startswith(pre + "Ü") and (pre or not k.startswith(("Korner", "Kart"))):
                other = pre + "A" + k[len(pre) + 1:]
                if other in odds:
                    groups.append((k, other))
    return groups


def fair_probs(odds):
    """Önce Pinnacle (en keskin piyasa), yoksa ortalama oran; marj orantılı silinir."""
    fair = {}
    for g in _pairs(odds):
        use_pin = all(odds[k]["pin"] for k in g)
        inv = [1 / (odds[k]["pin"] if use_pin else odds[k]["avg"]) for k in g]
        s = sum(inv)
        for k, v in zip(g, inv):
            fair[k] = v / s
    if all(k in fair for k in ("1", "X", "2")):
        fair["1X"], fair["X2"], fair["12"] = fair["1"] + fair["X"], fair["X"] + fair["2"], fair["1"] + fair["2"]
    return fair


def fit_market(fair):
    """Piyasa olasılıklarına en uyan (λev, λdep) — kaba ızgara + ince ayar."""
    if not all(k in fair for k in ("1", "2")):
        return None
    target = [(k, fair[k]) for k in ("1", "X", "2", "Ü2.5", "Ü1.5", "Ü3.5") if k in fair]

    def err(lh, la):
        p = market_probs(score_matrix(lh, la))
        return sum((p[k] - v) ** 2 for k, v in target)

    best = min(((err(h / 10, a / 10), h / 10, a / 10) for h in range(2, 41, 2) for a in range(2, 41, 2)))
    _, bh, ba = best
    best = min(((err(bh + dh / 100, ba + da / 100), bh + dh / 100, ba + da / 100)
                for dh in range(-20, 21, 4) for da in range(-20, 21, 4) if bh + dh / 100 > 0.05 and ba + da / 100 > 0.05))
    return best[1], best[2]


def market_line(fair, prefix):
    """Korner/kart için piyasanın beklediği toplam (Ü olasılığı %50 olan çizgi)."""
    pts = sorted((float(k[len(prefix) + 1:]), v) for k, v in fair.items() if k.startswith(prefix + "Ü"))
    if not pts:
        return None
    line, p = pts[0]
    # tek çizgiden kaba tahmin: lojistik eğim ~0.45
    return round(line + math.log(p / (1 - p)) / 0.45, 1) if 0.02 < p < 0.98 else line


# --------------------------------------------------------------- yardımcı
def _f(x, d=None):
    try:
        return float(str(x).replace("%", ""))
    except (TypeError, ValueError):
        return d


def _team_rows(standings, tid):
    for grp in standings or []:
        for r in grp:
            if r["team"]["id"] == tid:
                return r, grp
    return None, None


def motivation(standings, tid, name):
    row, grp = _team_rows(standings, tid)
    if not row:
        return 0.0, None
    n = len(grp)
    played = (row.get("all") or {}).get("played") or 0
    progress = played / max(1, (n - 1) * 2)
    pts = row["points"]
    leader = grp[0]["points"]
    desc = lambda r: (r.get("description") or "").lower()
    releg = [r for r in grp if "relegation" in desc(r)]
    euro = [r for r in grp if any(w in desc(r) for w in ("champions", "europa", "conference"))]
    tags = []
    if row["rank"] <= 4 and leader - pts <= 6:
        tags.append("şampiyonluk yarışı")
    if euro:
        last_euro = max(euro, key=lambda r: r["rank"])
        if row["rank"] <= last_euro["rank"] + 3 and abs(last_euro["points"] - pts) <= 4 and "şampiyonluk yarışı" not in tags:
            tags.append("Avrupa yarışı")
    if releg:
        first_rel = min(releg, key=lambda r: r["rank"])
        if row["rank"] >= first_rel["rank"] or pts - first_rel["points"] <= 4:
            tags.append("düşme hattı")
    txt = f"{name}: {row['rank']}. sıra, {pts} puan"
    if tags:
        return 0.03, txt + " — " + ", ".join(tags)
    if progress > 0.7:
        return -0.04, txt + " — sezon sonu, hedefsiz görünüyor"
    return 0.0, txt


def _days(a_iso, b_iso):
    try:
        return (datetime.fromisoformat(b_iso) - datetime.fromisoformat(a_iso)).total_seconds() / 86400
    except Exception:
        return None


# ---------------------------------------------------------------- analiz
def analyze(fx, pred=None, injuries=None, standings=None, odds_item=None, rest=None,
            rotation=None, weather=None, market_weight=0.6, lineups_confirmed=False):
    """rest = {"home": {"last": iso, "next": [(iso, league_id)]}, "away": {...}}
    rotation = {"home": n_değişiklik, "away": n}"""
    home, away = fx["teams"]["home"], fx["teams"]["away"]
    ko = fx["fixture"]["date"]
    rnd = (fx["league"].get("round") or "")
    factors = []

    def add(f, side, effect, yon):
        factors.append({"Faktör": f, "Taraf": side, "Etki": effect, "yon": yon})

    # 1) taban λ -------------------------------------------------------
    lh, la, sample = PRIOR_H, PRIOR_A, 0
    if pred:
        th, ta = pred["teams"]["home"], pred["teams"]["away"]
        lg_h, lg_a = th.get("league") or {}, ta.get("league") or {}
        try:
            ph = lg_h["fixtures"]["played"]["home"] or 0
            pa = lg_a["fixtures"]["played"]["away"] or 0
            h_for = _f(lg_h["goals"]["for"]["average"]["home"])
            h_ag = _f(lg_h["goals"]["against"]["average"]["home"])
            a_for = _f(lg_a["goals"]["for"]["average"]["away"])
            a_ag = _f(lg_a["goals"]["against"]["average"]["away"])
            sample = min(ph, pa)
            if None not in (h_for, h_ag, a_for, a_ag) and sample:
                raw_h = math.sqrt(max(h_for, 0.1) * max(a_ag, 0.1))
                raw_a = math.sqrt(max(a_for, 0.1) * max(h_ag, 0.1))
                w = sample / (sample + 6)  # az maçta lig ortalamasına çek
                lh = w * raw_h + (1 - w) * PRIOR_H
                la = w * raw_a + (1 - w) * PRIOR_A
                add("İç/dış saha gol ortalamaları", "Maç", f"Taban beklenti {lh:.2f} – {la:.2f} ({sample} maçlık örnek)", 0)
        except (KeyError, TypeError):
            pass
        # 2) form (son 5) -----------------------------------------------
        l5h, l5a = th.get("last_5") or {}, ta.get("last_5") or {}
        for side, l5, opp_l5, is_home in (("Ev", l5h, l5a, True), ("Dep", l5a, l5h, False)):
            att, opp_def = _f(l5.get("att"), 50), _f(opp_l5.get("def"), 50)
            k = 1 + (att - 50) / 50 * 0.08 - (opp_def - 50) / 50 * 0.06
            k = max(0.85, min(1.15, k))
            if abs(k - 1) >= 0.01:
                add("Son 5 maç formu (hücum vs rakip savunma)", side, f"{(k - 1) * 100:+.0f}% gol beklentisi", 1 if k > 1 else -1)
            if is_home:
                lh *= k
            else:
                la *= k
        # H2H ---------------------------------------------------------
        h2h = [g for g in (pred.get("h2h") or [])[:6] if g["goals"]["home"] is not None]
        if len(h2h) >= 3:
            avg = sum(g["goals"]["home"] + g["goals"]["away"] for g in h2h) / len(h2h)
            sc = 1 + 0.10 * (avg / (lh + la) - 1)
            sc = max(0.93, min(1.07, sc))
            lh, la = lh * sc, la * sc
            add("Aralarındaki son maçlar (H2H)", "Maç", f"Maç başı {avg:.1f} gol → toplam {(sc - 1) * 100:+.0f}%", 0)

    # 3) sakat / cezalı ----------------------------------------------------
    miss = {"home": [], "away": []}
    for r in injuries or []:
        side = "home" if r["team"]["id"] == home["id"] else "away"
        if r["player"].get("type") == "Missing Fixture":
            miss[side].append(r["player"]["name"])
    for side, lab in (("home", "Ev"), ("away", "Dep")):
        n = len(miss[side])
        if n:
            att = 1 - min(0.12, 0.025 * n)
            opp = 1 + min(0.08, 0.015 * n)
            if side == "home":
                lh, la = lh * att, la * opp
            else:
                la, lh = la * att, lh * opp
            add(f"Kesin eksik: {n} oyuncu", lab, f"Hücum {(att - 1) * 100:+.0f}%, rakip {(opp - 1) * 100:+.0f}% (kilit oyuncu mu? listeye bakın)", -1)

    # 4) motivasyon --------------------------------------------------------
    if standings:
        for side, t, lab in (("home", home, "Ev"), ("away", away, "Dep")):
            k, txt = motivation(standings, t["id"], t["name"])
            if txt:
                add("Puan durumu / motivasyon", lab, txt + (f" → {k * 100:+.0f}%" if k else ""), 1 if k > 0 else (-1 if k < 0 else 0))
            if side == "home":
                lh *= 1 + k
            else:
                la *= 1 + k
    if re.search(r"final|semi|quarter|round of|play-?off|knockout", rnd, re.I):
        lh, la = lh * 0.96, la * 0.96
        add("Eleme turu", "Maç", f"{rnd}: kontrollü oyun eğilimi → toplam -4%", -1)

    # 5) yorgunluk / fikstür ----------------------------------------------
    for side, lab in (("home", "Ev"), ("away", "Dep")):
        r = (rest or {}).get(side) or {}
        if r.get("last"):
            d = _days(r["last"], ko)
            if d is not None and 0 < d < 10:
                k = -0.04 if d < 3 else (-0.02 if d < 4 else 0)
                txt = f"Son maçtan beri {d:.1f} gün"
                if k:
                    txt += f" → {k * 100:+.0f}%"
                add("Dinlenme süresi", lab, txt, -1 if k else 0)
                if side == "home":
                    lh *= 1 + k
                else:
                    la *= 1 + k
        for nx_iso, nx_lg in r.get("next") or []:
            d = _days(ko, nx_iso)
            if d and 0.5 < d <= 4 and nx_lg in (2, 3, 848) and fx["league"]["id"] not in (2, 3, 848):
                if not lineups_confirmed:
                    if side == "home":
                        lh *= 0.98
                    else:
                        la *= 0.98
                add("Rotasyon riski", lab, f"{d:.0f} gün sonra Avrupa maçı var → kadro açıklanınca kontrol (-2%)", -1)
                break

    # 6) kadro rotasyonu (ilk 11 açıklanınca) ------------------------------
    for side, lab in (("home", "Ev"), ("away", "Dep")):
        n = (rotation or {}).get(side)
        if n is None:
            continue
        k = -0.06 if n >= 5 else (-0.03 if n >= 3 else 0)
        add("İlk 11 değişikliği", lab, f"Önceki maça göre {n} değişiklik" + (f" → {k * 100:+.0f}%" if k else ""), -1 if k else 0)
        if side == "home":
            lh *= 1 + k
        else:
            la *= 1 + k

    # 7) hava --------------------------------------------------------------
    if weather:
        k = 1.0
        notes = [f"{weather['sicaklik']:.0f}°C, yağış {weather['yagis']:.1f} mm, rüzgâr {weather['ruzgar']:.0f} km/s"]
        if weather["yagis"] >= 2 or (weather.get("kar") or 0) > 0.2:
            k *= 0.95
            notes.append("ağır zemin")
        if weather["ruzgar"] >= 35:
            k *= 0.96
            notes.append("sert rüzgâr")
        if weather["sicaklik"] >= 30:
            k *= 0.96
            notes.append("sıcak, tempo düşer")
        lh, la = lh * k, la * k
        add("Hava durumu", "Maç", ", ".join(notes) + (f" → toplam {(k - 1) * 100:+.0f}%" if k != 1 else ""), -1 if k < 1 else 0)

    lam_model = (max(lh, 0.15), max(la, 0.15))

    # 8) piyasa -------------------------------------------------------------
    odds = parse_odds(odds_item)
    fair = fair_probs(odds)
    lam_mkt = fit_market(fair)
    if lam_mkt:
        w = market_weight
        lam = (math.exp(w * math.log(lam_mkt[0]) + (1 - w) * math.log(lam_model[0])),
               math.exp(w * math.log(lam_mkt[1]) + (1 - w) * math.log(lam_model[1])))
    else:
        lam = lam_model
    m = score_matrix(*lam)
    probs = market_probs(m)
    p_model = market_probs(score_matrix(*lam_model))

    # 9) güven ---------------------------------------------------------------
    conf = 0.35
    if pred and sample >= 5:
        conf += 0.2
    elif pred:
        conf += 0.1
    books = max((d["n"] for d in odds.values()), default=0)
    if books >= 3:
        conf += 0.2
    elif books:
        conf += 0.1
    if lineups_confirmed:
        conf += 0.1
    if injuries is not None:
        conf += 0.05
    agree = None
    if lam_mkt:
        agree = abs(sum(lam_model) - sum(lam_mkt)) / sum(lam_mkt) + abs(p_model["1"] - fair.get("1", p_model["1"]))
        conf -= min(0.25, agree * 0.6)
        if agree > 0.25:
            add("Model ↔ piyasa ayrışması", "Maç", "Model ile oranlar belirgin farklı: piyasa bilmediğimiz bir bilgiyi (sakatlık, kadro) fiyatlıyor olabilir", -1)
    conf = max(0.1, min(0.95, conf))

    # 10) öneriler -------------------------------------------------------------
    recs = []
    for k, d in odds.items():
        if k.startswith(("Korner", "Kart")):
            p, src = fair.get(k), "piyasa"
        else:
            p, src = probs.get(k), "model+piyasa"
        if p is None:
            continue
        edge = p * d["best"] - 1
        stars = 1
        if edge >= 0.08 and conf >= 0.6:
            stars = 5
        elif edge >= 0.05:
            stars = 4
        elif edge >= 0.03:
            stars = 3
        elif edge >= 0.01:
            stars = 2
        if conf < 0.45:
            stars = min(stars, 3)
        risk = "Düşük" if p >= 0.65 else ("Orta" if p >= 0.45 else ("Yüksek" if p >= 0.25 else "Çok yüksek"))
        if p < 0.25:
            stars = min(stars, 3)
        recs.append({"Bahis": k, "Olasılık": p, "Adil oran": 1 / p if p > 0 else None, "En iyi oran": d["best"],
                     "Site": d["best_bm"], "Değer": edge, "Yıldız": stars, "Risk": risk, "Kaynak": src, "Site sayısı": d["n"]})
    recs.sort(key=lambda r: (-r["Yıldız"], -r["Değer"]))

    return {
        "lam_model": lam_model, "lam_market": lam_mkt, "lam": lam, "probs": probs, "p_model": p_model,
        "fair": fair, "odds": odds, "recs": recs, "factors": factors, "confidence": conf,
        "scores": top_scores(m), "missing": miss,
        "corners_line": market_line(fair, "Korner "), "cards_line": market_line(fair, "Kart "),
        "lineups_confirmed": lineups_confirmed,
    }


def best_odds_snapshot(odds):
    keys = ("1", "X", "2", "Ü2.5", "A2.5", "KG Var")
    return {k: odds[k]["best"] for k in keys if k in odds}
