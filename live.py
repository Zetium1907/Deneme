"""Canlı maç motoru: baskı endeksi, gol / korner / kart beklentisi ve uyarılar."""
from __future__ import annotations

import math

STAT_MAP = {
    "Shots on Goal": "on", "Total Shots": "total", "Shots insidebox": "inside", "Shots outsidebox": "outside",
    "Blocked Shots": "blocked", "Corner Kicks": "corners", "Ball Possession": "poss", "Fouls": "fouls",
    "Yellow Cards": "yc", "Red Cards": "rc", "Goalkeeper Saves": "saves", "expected_goals": "xg",
}
KEYS = ("on", "total", "inside", "outside", "blocked", "corners", "poss", "fouls", "yc", "rc", "saves", "xg")
BASE_PRESSURE_10 = 9.0  # ortalama bir takımın 10 dakikadaki baskı puanı (iki takım toplamı ~18)


def _num(v):
    if v is None:
        return 0.0
    try:
        return float(str(v).replace("%", ""))
    except ValueError:
        return 0.0


def parse_stats(fx):
    home_id = fx["teams"]["home"]["id"]
    out = {"home": {k: 0.0 for k in KEYS}, "away": {k: 0.0 for k in KEYS}, "has_xg": False}
    for block in fx.get("statistics") or []:
        side = "home" if block["team"]["id"] == home_id else "away"
        for s in block.get("statistics") or []:
            k = STAT_MAP.get(s.get("type"))
            if k:
                out[side][k] = _num(s.get("value"))
                if k == "xg" and s.get("value") not in (None, ""):
                    out["has_xg"] = True
    reds = {"home": 0, "away": 0}
    for e in fx.get("events") or []:
        if e.get("type") == "Card" and "Red" in (e.get("detail") or ""):
            reds["home" if e["team"]["id"] == home_id else "away"] += 1
    for side in ("home", "away"):
        out[side]["rc"] = max(out[side]["rc"], reds[side])
        if not out["has_xg"]:  # şut kalitesinden kaba xG
            ins, outs = out[side]["inside"], out[side]["outside"]
            out[side]["xg"] = 0.10 * ins + 0.03 * outs if ins + outs else 0.09 * out[side]["total"]
    return out


def pressure(d):
    return 3 * d["on"] + 1.5 * d["inside"] + 1.0 * d["total"] + 1.2 * d["corners"] + 1.0 * d["blocked"]


def _minute(fx):
    st = fx["fixture"]["status"]
    m = st.get("elapsed") or 0
    return (45 if st.get("short") == "HT" else m), st.get("short")


def snapshot(fx):
    m, _ = _minute(fx)
    s = parse_stats(fx)
    return {"m": m, "h": s["home"], "a": s["away"], "g": [fx["goals"]["home"] or 0, fx["goals"]["away"] or 0]}


def update_history(hist, fx):
    snap = snapshot(fx)
    if not hist or hist[-1]["m"] != snap["m"] or hist[-1]["h"] != snap["h"] or hist[-1]["a"] != snap["a"]:
        hist.append(snap)
    return hist


def _poisson_cdf(k, mu):
    return sum(math.exp(-mu) * mu**i / math.factorial(i) for i in range(k + 1))


def _live_odds_lines(item):
    out = []
    for bet in (item or {}).get("odds", []) or []:
        if "over/under" not in (bet.get("name") or "").lower():
            continue
        for v in bet.get("values", []):
            if v.get("suspended"):
                continue
            try:
                out.append((v["value"], float(v.get("handicap")), float(v["odd"])))
            except (TypeError, ValueError, KeyError):
                pass
    return out


def analyze_live(fx, hist, pre_lam=None, corners_line=None, live_odds=None):
    m, short = _minute(fx)
    hname, aname = fx["teams"]["home"]["name"], fx["teams"]["away"]["name"]
    gh, ga = fx["goals"]["home"] or 0, fx["goals"]["away"] or 0
    st = parse_stats(fx)
    H, A = st["home"], st["away"]
    el = max(m, 1)
    rem = max(2, 95 - m) if m > 45 or short in ("HT", "2H") else 95 - m
    if short == "HT":
        rem = 50
    pre = pre_lam or (1.40, 1.15)

    # --- son ~10 dakika (geçmişten fark) ---------------------------------
    ref = None
    for snap in reversed(hist[:-1] if hist else []):
        if snap["m"] <= m - 8:
            ref = snap
            break
    if ref is None and hist and len(hist) > 1 and m - hist[0]["m"] >= 3:
        ref = hist[0]
    if ref:
        span = max(1, m - ref["m"])
        dH = {k: H[k] - ref["h"].get(k, 0) for k in KEYS}
        dA = {k: A[k] - ref["a"].get(k, 0) for k in KEYS}
        window = f"son {span} dk"
    else:  # ilk yükleme: maç geneli ortalaması
        span = el
        dH, dA = dict(H), dict(A)
        window = "maç geneli (geçmiş birikiyor)"
    ph, pa = pressure(dH) * 10 / span, pressure(dA) * 10 / span
    share_h = ph / (ph + pa) if ph + pa > 0 else 0.5
    intensity = max(0.3, min(2.5, (ph + pa) / (2 * BASE_PRESSURE_10)))

    # --- gol hızı ---------------------------------------------------------
    w = min(0.6, el / 150)
    rh = (1 - w) * pre[0] / 95 + w * H["xg"] / el
    ra = (1 - w) * pre[1] / 95 + w * A["xg"] / el
    diff = gh - ga
    if m >= 55 and diff:
        if diff > 0:
            rh, ra = rh * 0.90, ra * 1.15
        else:
            rh, ra = rh * 1.15, ra * 0.90
    rh *= 0.70 ** H["rc"] * 1.25 ** A["rc"]
    ra *= 0.70 ** A["rc"] * 1.25 ** H["rc"]
    rh_st = rh * (0.6 + 0.8 * share_h) * (0.7 + 0.3 * intensity)
    ra_st = ra * (0.6 + 0.8 * (1 - share_h)) * (0.7 + 0.3 * intensity)
    win15 = min(15, rem)
    p_goal_15 = 1 - math.exp(-(rh_st + ra_st) * win15)
    mu_rest = (rh + ra) * rem
    p_goal_rest = 1 - math.exp(-mu_rest)
    p_two_more = 1 - _poisson_cdf(1, mu_rest)
    p_next_home = rh_st / (rh_st + ra_st) if rh_st + ra_st else 0.5

    # --- korner ----------------------------------------------------------
    c_pre = (corners_line or 10.0) / 95
    c_obs = (H["corners"] + A["corners"]) / el
    c_rate = (1 - w) * c_pre + w * c_obs
    c_st = c_rate * (0.6 + 0.4 * intensity)
    p_corner_10 = 1 - math.exp(-c_st * min(10, rem))
    exp_corners_final = H["corners"] + A["corners"] + c_rate * rem
    corner_side = hname if share_h >= 0.5 else aname

    # --- kart ------------------------------------------------------------
    cards_now = H["yc"] + A["yc"] + H["rc"] + A["rc"]
    k_rate = (1 - w) * 4.3 / 95 + w * cards_now / el
    fouls10 = (dH["fouls"] + dA["fouls"]) * 10 / span
    exp_cards_final = cards_now + k_rate * rem * (1.15 if fouls10 >= 5 else 1.0)

    res = {
        "minute": m, "status": short, "score": (gh, ga), "stats": st, "window": window,
        "press": (ph, pa), "share_h": share_h, "intensity": intensity,
        "p_goal_15": p_goal_15, "p_goal_rest": p_goal_rest, "p_two_more": p_two_more,
        "p_next_home": p_next_home, "exp_final": (gh + rh * rem, ga + ra * rem),
        "p_corner_10": p_corner_10, "exp_corners": exp_corners_final, "corner_side": corner_side,
        "exp_cards": exp_cards_final, "fouls10": fouls10, "alerts": [],
    }
    if short in ("FT", "AET", "PEN"):
        return res

    al = res["alerts"]

    def alert(key, level, title, body):
        al.append({"key": key, "level": level, "title": title, "body": body, "minute": m})

    lead_team, lead_share = (hname, share_h) if share_h >= 0.5 else (aname, 1 - share_h)
    dl = dH if share_h >= 0.5 else dA

    if short != "HT" and lead_share >= 0.68 and intensity >= 1.2 and p_goal_15 >= 0.33 and m < 88:
        alert(f"press-{lead_team}", "high" if p_goal_15 >= 0.45 else "mid", f"Gol baskısı: {lead_team}",
              f"{window} baskının %{lead_share * 100:.0f}'i {lead_team}'da. Sonraki {win15} dk gol olasılığı %{p_goal_15 * 100:.0f}, "
              f"golü {lead_team} atarsa olasılığı %{(p_next_home if lead_team == hname else 1 - p_next_home) * 100:.0f}.")

    if short != "HT" and lead_share >= 0.62 and (dl["blocked"] + dl["inside"] >= 3 or dl["corners"] >= 2):
        alert(f"corner-{lead_team}", "mid", f"Korner beklentisi: {lead_team}",
              f"Ceza sahasına yüklenme var ({window}: {dl['inside']:.0f} ceza sahası şutu, {dl['blocked']:.0f} blok). "
              f"Sonraki 10 dk korner olasılığı %{p_corner_10 * 100:.0f}; maç sonu korner beklentisi ~{exp_corners_final:.1f}.")

    for side, name in (("home", hname), ("away", aname)):
        rc = st[side]["rc"]
        if rc:
            other = aname if side == "home" else hname
            alert(f"red-{name}-{rc:.0f}", "high", f"Kırmızı kart: {name} {rc:.0f} kişi eksik",
                  f"{other} lehine dengeler değişti. Sonraki golü {other} atma olasılığı "
                  f"%{((1 - p_next_home) if side == 'home' else p_next_home) * 100:.0f}; kalan sürede gol olasılığı %{p_goal_rest * 100:.0f}.")

    if pre_lam and m >= 55:
        fav, fav_side = (hname, "home") if pre_lam[0] - pre_lam[1] >= 0.4 else ((aname, "away") if pre_lam[1] - pre_lam[0] >= 0.4 else (None, None))
        if fav:
            fav_winning = diff > 0 if fav_side == "home" else diff < 0
            fs = share_h if fav_side == "home" else 1 - share_h
            if not fav_winning and fs >= 0.55:
                pn = p_next_home if fav_side == "home" else 1 - p_next_home
                alert(f"fav-{fav}-{gh}-{ga}", "mid", f"Favori {fav} kazanamıyor ama bastırıyor",
                      f"Skor {gh}-{ga}. Sonraki golün {fav}'dan gelme olasılığı %{pn * 100:.0f}, kalan sürede gol %{p_goal_rest * 100:.0f}.")

    if 30 <= m <= 80 and short != "HT" and intensity < 0.6 and p_goal_rest < 0.55:
        alert(f"low-{gh + ga}", "low", "Düşük tempo → alt eğilimi",
              f"Baskı ortalamanın %{intensity * 100:.0f}'i. Kalan sürede gol olasılığı %{p_goal_rest * 100:.0f} "
              f"(toplam {gh + ga + 0.5} üst için).")

    xg_tot = H["xg"] + A["xg"]
    if gh + ga == 0 and 30 <= m <= 75 and xg_tot >= 1.2:
        alert("xg-nil", "mid", "Golsüz ama pozisyon çok",
              f"Toplam {'xG' if st['has_xg'] else 'tahmini xG'} {xg_tot:.2f}, skor 0-0. Kalan sürede gol olasılığı %{p_goal_rest * 100:.0f}.")

    if m >= 78 and diff == 0 and intensity >= 1.1 and short != "HT":
        alert(f"late-{gh}", "mid", "Son dakika golü potansiyeli",
              f"Beraberlik ve tempo yüksek. Kalan {rem} dk'da gol olasılığı %{p_goal_rest * 100:.0f}.")

    if m >= 15 and (fouls10 >= 6 or (cards_now >= 2 and cards_now / el * 95 >= 6)):
        alert(f"cards-{int(cards_now)}", "low", "Kart riski yükseliyor",
              f"{window}: 10 dakikada {fouls10:.1f} faul, şu ana kadar {cards_now:.0f} kart. Maç sonu kart beklentisi ~{exp_cards_final:.1f}.")

    # canlı oranla değer kontrolü
    for val, line, odd in _live_odds_lines(live_odds):
        if abs(line - (gh + ga + 0.5)) > 0.01:
            continue
        p = p_goal_rest if val.lower().startswith("over") else 1 - p_goal_rest
        edge = p * odd - 1
        if edge >= 0.06:
            alert(f"lodds-{val}-{line}-{odd}", "high", f"Canlı oranda değer: {'Üst' if val.lower().startswith('over') else 'Alt'} {line}",
                  f"Oran {odd:.2f}, model olasılığı %{p * 100:.0f} (adil oran {1 / p:.2f}) → beklenen değer %{edge * 100:+.0f}.")
    return res
