"""Maç Analiz Paneli — Streamlit uygulaması.

Çalıştırma:  streamlit run app.py
Anahtar:     .streamlit/secrets.toml içinde API_FOOTBALL_KEY (yoksa DEMO modu)
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

import api
import live
import model
from api import LEAGUES, TZ, ApiError, Client

st.set_page_config(page_title="Maç Analiz Paneli", page_icon="⚽", layout="wide")
st.markdown(
    """<style>
    .block-container{padding-top:1.2rem;max-width:1200px}
    div[data-testid="stMetricValue"]{font-size:1.5rem}
    .score{font-size:2rem;font-weight:700;text-align:center;margin:.2rem 0}
    .sub{color:#888;font-size:.9rem}
    .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(105px,1fr));gap:8px;margin:.4rem 0 .8rem}
    .kpi{border:1px solid rgba(128,128,128,.25);border-radius:10px;padding:8px 10px}
    .kpi b{display:block;font-size:1.35rem;line-height:1.2}
    .kpi span{font-size:.78rem;color:#888}
    </style>""",
    unsafe_allow_html=True,
)


def secret(name, default=""):
    try:
        return st.secrets.get(name, default)
    except Exception:
        return default


# ------------------------------------------------------------------ giriş
pw = secret("APP_PASSWORD")
if pw and not st.session_state.get("ok"):
    st.title("⚽ Maç Analiz Paneli")
    entered = st.text_input("Şifre", type="password")
    if entered == pw:
        st.session_state.ok = True
        st.rerun()
    elif entered:
        st.error("Şifre yanlış.")
    st.stop()

ss = st.session_state
ss.setdefault("analyses", {})
ss.setdefault("live_hist", {})
ss.setdefault("alerts", {})
ss.setdefault("seen", {})

# --------------------------------------------------------------- kenar çubuğu
with st.sidebar:
    st.header("Ayarlar")
    key = secret("API_FOOTBALL_KEY") or ss.get("manual_key", "")
    if not secret("API_FOOTBALL_KEY"):
        mk = st.text_input("API-Football anahtarı", value=ss.get("manual_key", ""), type="password",
                           help="Boş bırakırsanız DEMO verisi kullanılır. Kalıcı olması için Secrets'a ekleyin.")
        ss.manual_key = mk
        key = mk
    client = Client(key)
    if client.demo:
        st.warning("DEMO modu: sayılar uydurmadır.")
    else:
        q = Client.quota()
        if q:
            st.metric("Kalan günlük istek", f"{q.get('remaining')}/{q.get('limit')}", help=f"Son güncelleme {q.get('at')}. 03:00'te (TR) sıfırlanır.")
    market_w = st.slider("Piyasaya (oranlara) güven", 0.0, 1.0, 0.6, 0.05,
                         help="Bahis oranları çoğu zaman en iyi tahmindir. 0 = sadece model, 1 = sadece piyasa.")
    deep = st.toggle("Derin analiz (dinlenme + rotasyon)", value=True, help="Maç başına ~4-6 ek istek kullanır.")
    interval = st.select_slider("Canlı yenileme (sn)", options=[30, 60, 90, 120, 180, 300], value=120,
                                help="Ücretsiz planda 120+ önerilir: 90 dakikalık maç ≈ 45 istek.")
    want_live_odds = st.toggle("Canlı oranları da çek", value=False, help="Her yenilemede +1 istek.")

st.title("⚽ Maç Analiz Paneli")
tab_pre, tab_live, tab_help = st.tabs(["📋 Maç önü", "🔴 Canlı", "ℹ️ Nasıl çalışır"])


# ======================================================================
def kickoff(fx):
    return datetime.fromisoformat(fx["fixture"]["date"]).astimezone(TZ)


def label(fx):
    s = fx["fixture"]["status"]["short"]
    tag = {"NS": "", "FT": " · bitti", "HT": " · devre", "1H": " · canlı", "2H": " · canlı"}.get(s, f" · {s}")
    g = fx.get("goals") or {}
    sc = f" ({g.get('home')}-{g.get('away')})" if g.get("home") is not None else ""
    return f"{kickoff(fx):%H:%M} · {LEAGUES.get(fx['league']['id'], fx['league']['name'])} · {fx['teams']['home']['name']} – {fx['teams']['away']['name']}{sc}{tag}"


def kpis(items):
    """Telefonda da 3'lü ızgara kalan kompakt göstergeler."""
    import html
    cells = "".join(f"<div class='kpi'><span>{html.escape(str(l))}</span><b>{html.escape(str(v))}</b></div>" for l, v in items)
    st.markdown(f"<div class='kpis'>{cells}</div>", unsafe_allow_html=True)


def stars(n):
    return "★" * n + "☆" * (5 - n)


def safe(fn, *a, warn=None, **k):
    try:
        return fn(*a, **k)
    except ApiError as e:
        if warn is not None:
            warn.append(str(e))
        return None


def run_analysis(fx, force_lineups=False):
    fid = fx["fixture"]["id"]
    w = []
    pred = safe(client.predictions, fid, warn=w)
    inj = safe(client.injuries, fid, warn=w)
    odds_item = safe(client.odds, fid, warn=w, ttl=900 if (kickoff(fx) - datetime.now(TZ)) < timedelta(hours=3) else 3600)
    stand = safe(client.standings, fx["league"]["id"], fx["league"]["season"], warn=w)
    wx = api.weather((fx["fixture"].get("venue") or {}).get("city"), fx["fixture"]["date"])
    mins_to_ko = (kickoff(fx) - datetime.now(TZ)).total_seconds() / 60
    lineups = []
    if mins_to_ko < 80 or force_lineups:
        lineups = safe(client.lineups, fid, warn=w, force=force_lineups) or []
    confirmed = len(lineups) == 2 and all(l.get("startXI") for l in lineups)

    rest, rotation = {}, {}
    if deep:
        for side in ("home", "away"):
            tid = fx["teams"][side]["id"]
            last = safe(client.team_last, tid, 1, warn=w) or []
            nxt = safe(client.team_next, tid, 2, warn=w) or []
            rest[side] = {
                "last": last[0]["fixture"]["date"] if last else None,
                "next": [(n["fixture"]["date"], n["league"]["id"]) for n in nxt if n["fixture"]["id"] != fid],
            }
            if confirmed and last:
                prev = safe(client.lineups, last[0]["fixture"]["id"], warn=w, ttl=7 * 86400) or []
                prev_xi = {p["player"]["id"] for l in prev if l["team"]["id"] == tid for p in l.get("startXI", [])}
                now_xi = {p["player"]["id"] for l in lineups if l["team"]["id"] == tid for p in l.get("startXI", [])}
                if prev_xi and now_xi:
                    rotation[side] = len(now_xi - prev_xi)

    res = model.analyze(fx, pred, inj, stand, odds_item, rest, rotation, wx, market_w, confirmed)
    hist = api.save_odds_snapshot(fid, model.best_odds_snapshot(res["odds"])) if res["odds"] else []
    out = {
        "fx": fx, "res": res, "pred": pred, "inj": inj or [], "lineups": lineups, "weather": wx,
        "odds_hist": hist, "warnings": list(dict.fromkeys(w)), "at": datetime.now(TZ).strftime("%H:%M"),
    }
    ss.analyses[fid] = out
    api.save_analysis(fid, {"lam": res["lam"], "corners_line": res["corners_line"], "at": out["at"]})
    return out


def show_analysis(a):
    fx, r = a["fx"], a["res"]
    h, aw = fx["teams"]["home"]["name"], fx["teams"]["away"]["name"]
    st.subheader(f"{h} – {aw}")
    venue = fx["fixture"].get("venue") or {}
    st.markdown(
        f"<div class='sub'>{kickoff(fx):%d.%m %H:%M} · {fx['league']['name']} · {fx['league'].get('round', '')} · "
        f"{venue.get('name') or ''} · Hakem: {fx['fixture'].get('referee') or 'açıklanmadı'}</div>",
        unsafe_allow_html=True,
    )
    if r["lineups_confirmed"]:
        st.success(f"Kadrolar açıklandı — analiz ilk 11'lere göre güncellendi ({a['at']}).")
    else:
        st.info(f"Ön analiz ({a['at']}). Kadrolar genelde maçtan ~60 dk önce açıklanır; o zaman güncelleyin.")
    for wmsg in a["warnings"]:
        st.warning(wmsg)

    p = r["probs"]
    kpis([
        ("Gol beklentisi", f"{r['lam'][0]:.2f} – {r['lam'][1]:.2f}"),
        (f"1 · {h}", f"%{p['1'] * 100:.0f}"), ("X", f"%{p['X'] * 100:.0f}"), (f"2 · {aw}", f"%{p['2'] * 100:.0f}"),
        ("2.5 Üst", f"%{p['Ü2.5'] * 100:.0f}"), ("KG Var", f"%{p['KG Var'] * 100:.0f}"),
        ("Güven", f"%{r['confidence'] * 100:.0f}"),
    ])
    st.markdown("#### Önerilen bahisler")
    if r["recs"]:
        df = pd.DataFrame([{
            "Derece": stars(x["Yıldız"]), "Bahis": x["Bahis"], "Olasılık": f"%{x['Olasılık'] * 100:.0f}",
            "Adil oran": f"{x['Adil oran']:.2f}", "En iyi oran": f"{x['En iyi oran']:.2f}", "Site": x["Site"],
            "Değer": f"{x['Değer'] * 100:+.1f}%", "Risk": x["Risk"],
        } for x in r["recs"]])
        good = df[[x["Yıldız"] >= 2 for x in r["recs"]]]
        if len(good):
            st.dataframe(good, hide_index=True, width="stretch")
        else:
            st.write("Oranlarda belirgin değer yok. Bu maçı pas geçmek de bir karardır.")
        with st.expander("Tüm pazarlar"):
            st.dataframe(df, hide_index=True, width="stretch")
        st.caption("Değer = olasılık × en iyi oran − 1. Pozitif değer uzun vadede kazanç beklentisidir, tek maçta garanti değildir. "
                   "★★★★★ yalnızca hem değer ≥%8 hem güven ≥%60 olduğunda verilir.")
    else:
        st.write("Bu maç için oran bulunamadı (oranlar genelde maçtan 1-14 gün önce açılır).")

    cc = st.columns(2)
    with cc[0]:
        st.markdown("#### En olası sonuçlar")
        probs_sorted = sorted(((k, v) for k, v in p.items() if 0.55 <= v < 0.97 and not k.startswith("A0")), key=lambda x: -x[1])[:6]
        for k, v in probs_sorted:
            o = r["odds"].get(k)
            st.write(f"**{k}** — %{v * 100:.0f}" + (f" · oran {o['best']:.2f}" if o else ""))
        st.write("**Skor:** " + " · ".join(f"{i}-{j} (%{v * 100:.0f})" for (i, j), v in r["scores"]))
    with cc[1]:
        st.markdown("#### Korner / kart / hava")
        st.write(f"Piyasanın korner beklentisi: **{r['corners_line'] or '—'}**")
        st.write(f"Piyasanın kart beklentisi: **{r['cards_line'] or '—'}**")
        wx = a["weather"]
        if wx:
            st.write(f"Hava: {wx['sicaklik']:.0f}°C, yağış {wx['yagis']:.1f} mm, rüzgâr {wx['ruzgar']:.0f} km/s")
        lm, lk = r["lam_model"], r["lam_market"]
        st.write(f"Model: {lm[0]:.2f}–{lm[1]:.2f} · Piyasa: " + (f"{lk[0]:.2f}–{lk[1]:.2f}" if lk else "yok"))
        if a["pred"] and a["pred"].get("predictions", {}).get("advice"):
            st.caption("API-Football'un kendi tavsiyesi: " + a["pred"]["predictions"]["advice"])

    st.markdown("#### Neden? — hesaba katılan faktörler")
    if r["factors"]:
        st.dataframe(pd.DataFrame([{"": "▲" if f["yon"] > 0 else ("▼" if f["yon"] < 0 else "•"), **{k: v for k, v in f.items() if k != "yon"}}
                                   for f in r["factors"]]), hide_index=True, width="stretch")

    c2 = st.columns(2)
    with c2[0]:
        st.markdown("#### Sakat / cezalı")
        if a["inj"]:
            for side, name in (("home", h), ("away", aw)):
                tid = fx["teams"][side]["id"]
                rows = [x for x in a["inj"] if x["team"]["id"] == tid]
                if rows:
                    st.write(f"**{name}**")
                    for x in rows:
                        t = "kesin yok" if x["player"].get("type") == "Missing Fixture" else "şüpheli"
                        st.write(f"- {x['player']['name']} — {x['player'].get('reason') or ''} ({t})")
        else:
            st.write("Bildirilen eksik yok (ya da veri yok).")
    with c2[1]:
        st.markdown("#### Oran hareketi")
        hist = a["odds_hist"]
        if len(hist) >= 2:
            first, last = hist[0]["o"], hist[-1]["o"]
            rows = []
            for k in last:
                if k in first:
                    d = last[k] - first[k]
                    rows.append({"Pazar": k, f"{hist[0]['t']}": first[k], f"{hist[-1]['t']}": last[k],
                                 "Hareket": ("▼ düştü (para geliyor)" if d < -0.04 else ("▲ yükseldi" if d > 0.04 else "sabit"))})
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        else:
            st.write("İlk kayıt alındı. Daha sonra tekrar analiz ettiğinizde oran hareketi burada görünür.")

    if a["lineups"]:
        st.markdown("#### İlk 11'ler")
        lc = st.columns(2)
        for i, l in enumerate(a["lineups"][:2]):
            with lc[i]:
                st.write(f"**{l['team']['name']}** ({l.get('formation') or '?'})")
                st.write(", ".join(p["player"]["name"] for p in l.get("startXI", [])))


# =============================================================== MAÇ ÖNÜ
with tab_pre:
    today = datetime.now(TZ).date()
    c = st.columns([1, 2])
    day = c[0].date_input("Tarih", value=today, min_value=today - timedelta(days=1), max_value=today + timedelta(days=14), format="DD.MM.YYYY")
    sel_leagues = c[1].multiselect("Ligler", options=list(LEAGUES), default=list(LEAGUES), format_func=lambda i: LEAGUES[i])
    try:
        fixtures = [f for f in client.fixtures_by_date(day.isoformat()) if f["league"]["id"] in sel_leagues]
    except ApiError as e:
        st.error(str(e))
        fixtures = []
    fixtures.sort(key=lambda f: f["fixture"]["timestamp"])
    if not fixtures:
        st.info("Bu tarihte seçili liglerde maç yok.")
    else:
        fid = st.selectbox("Maç seçin", [f["fixture"]["id"] for f in fixtures],
                           format_func=lambda i: label(next(f for f in fixtures if f["fixture"]["id"] == i)))
        fx = next(f for f in fixtures if f["fixture"]["id"] == fid)
        b = st.columns(3)
        go = b[0].button("Analiz et", type="primary", width="stretch")
        upd = b[1].button("Kadroları kontrol et / güncelle", width="stretch")
        auto = b[2].toggle("Kadro gelince otomatik güncelle", value=False,
                           help="Maça 90 dk'dan az kaldıysa 10 dakikada bir kadroyu kontrol eder (her kontrol 1 istek).")
        if go:
            with st.spinner("Veriler toplanıyor…"):
                run_analysis(fx)
        if upd:
            with st.spinner("Kadrolar kontrol ediliyor…"):
                run_analysis(fx, force_lineups=True)

        mins = (kickoff(fx) - datetime.now(TZ)).total_seconds() / 60

        @st.fragment(run_every=600 if (auto and 0 < mins < 90) else None)
        def lineup_watch():
            a = ss.analyses.get(fid)
            if auto and a and not a["res"]["lineups_confirmed"] and 0 < mins < 90:
                lu = safe(client.lineups, fid, ttl=540) or []
                if len(lu) == 2:
                    run_analysis(fx)
                    st.toast("Kadrolar açıklandı, analiz güncellendi.", icon="✅")
                    st.rerun()
                st.caption(f"Kadro bekleniyor… son kontrol {datetime.now(TZ):%H:%M}")

        lineup_watch()
        if fid in ss.analyses:
            show_analysis(ss.analyses[fid])
        else:
            st.caption("Her analiz ~5 istek, derin analiz açıksa ~9-11 istek kullanır. Sonuçlar önbelleğe alınır.")


# ================================================================== CANLI
with tab_live:
    c = st.columns([1, 3])
    if c[0].button("Canlı maçları getir", width="stretch") or "live_list" in ss:
        try:
            ss.live_list = client.live_fixtures()
        except ApiError as e:
            st.error(str(e))
            ss.live_list = ss.get("live_list", [])
    lst = ss.get("live_list", [])
    if not lst:
        st.info("Şu an 7 ligde canlı maç yok ya da henüz getirilmedi.")
    else:
        lid = c[1].selectbox("Canlı maç", [f["fixture"]["id"] for f in lst],
                             format_func=lambda i: label(next(f for f in lst if f["fixture"]["id"] == i)))
        tracking = st.toggle("Takibi başlat", value=False, help=f"Her {interval} sn'de 1 istek (+ canlı oran açıksa 1).")

        @st.fragment(run_every=interval if tracking else None)
        def live_panel():
            fx = safe(client.fixture, lid, ttl=max(20, interval - 5))
            if not fx:
                st.error("Maç verisi alınamadı.")
                return
            hist = ss.live_hist.get(lid) or api.load_live_history(lid)
            hist = live.update_history(hist, fx)
            ss.live_hist[lid] = hist
            api.save_live_history(lid, hist)
            pre = api.load_analysis(lid)
            lodds = safe(client.live_odds, lid) if want_live_odds else None
            r = live.analyze_live(fx, hist, tuple(pre["lam"]) if pre else None, pre.get("corners_line") if pre else None, lodds)
            h, aw = fx["teams"]["home"]["name"], fx["teams"]["away"]["name"]
            st.markdown(f"<div class='score'>{h} {r['score'][0]} – {r['score'][1]} {aw}</div>"
                        f"<div class='sub' style='text-align:center'>{r['minute']}' · {r['status']} · güncellendi {datetime.now(TZ):%H:%M:%S}</div>",
                        unsafe_allow_html=True)
            if not pre:
                st.caption("İpucu: Bu maçı önce 'Maç önü' sekmesinde analiz ederseniz canlı tahminler daha isabetli olur.")

            # uyarılar
            feed = ss.alerts.setdefault(lid, [])
            seen = ss.seen.setdefault(lid, {})
            for al in r["alerts"]:
                last = seen.get(al["key"])
                if last is None or r["minute"] - last >= 10:
                    seen[al["key"]] = r["minute"]
                    al["at"] = datetime.now(TZ).strftime("%H:%M")
                    feed.insert(0, al)
                    st.toast(al["title"], icon="🚨" if al["level"] == "high" else "⚠️")

            kpis([
                ("Sonraki 15 dk gol", f"%{r['p_goal_15'] * 100:.0f}"),
                ("Kalan sürede gol", f"%{r['p_goal_rest'] * 100:.0f}"),
                ("2+ gol daha", f"%{r['p_two_more'] * 100:.0f}"),
                (f"Sonraki gol · {h}", f"%{r['p_next_home'] * 100:.0f}"),
                ("10 dk'da korner", f"%{r['p_corner_10'] * 100:.0f}"),
                ("Korner bekl. (maç sonu)", f"{r['exp_corners']:.1f}"),
                ("Kart bekl. (maç sonu)", f"{r['exp_cards']:.1f}"),
                ("Beklenen skor", f"{r['exp_final'][0]:.1f} – {r['exp_final'][1]:.1f}"),
            ])
            st.markdown(f"**Baskı ({r['window']})** — {h} %{r['share_h'] * 100:.0f} · {aw} %{(1 - r['share_h']) * 100:.0f} · "
                        f"tempo: %{r['intensity'] * 100:.0f} (ortalama = %100)")
            st.progress(min(1.0, max(0.0, r["share_h"])))

            st.markdown("#### Uyarılar")
            if not feed:
                st.write("Henüz uyarı yok. Baskı, kart, tempo ve oran değeri izleniyor.")
            for al in feed[:12]:
                box = {"high": st.error, "mid": st.warning}.get(al["level"], st.info)
                box(f"**{al['minute']}' · {al['title']}**\n\n{al['body']}")

            S = r["stats"]
            rows = [("xG" if S["has_xg"] else "Tahmini xG", "xg"), ("İsabetli şut", "on"), ("Toplam şut", "total"),
                    ("Ceza sahası şutu", "inside"), ("Bloklanan şut", "blocked"), ("Korner", "corners"),
                    ("Topla oynama %", "poss"), ("Faul", "fouls"), ("Sarı kart", "yc"), ("Kırmızı kart", "rc")]
            with st.expander("İstatistikler", expanded=True):
                st.dataframe(pd.DataFrame([{h: (f"{S['home'][k]:.2f}" if k == "xg" else f"{S['home'][k]:.0f}"), "": n,
                                            aw: (f"{S['away'][k]:.2f}" if k == "xg" else f"{S['away'][k]:.0f}")} for n, k in rows]),
                             hide_index=True, width="stretch")
            if len(hist) >= 3:
                st.markdown("#### Baskı akışı")
                pts = []
                for i in range(1, len(hist)):
                    a0, a1 = hist[i - 1], hist[i]
                    span = max(1, a1["m"] - a0["m"])
                    dh = {k: a1["h"][k] - a0["h"].get(k, 0) for k in live.KEYS}
                    da = {k: a1["a"][k] - a0["a"].get(k, 0) for k in live.KEYS}
                    pts.append({"dk": a1["m"], h: live.pressure(dh) * 10 / span, aw: -live.pressure(da) * 10 / span})
                st.bar_chart(pd.DataFrame(pts).set_index("dk"), height=220)
                st.caption("Yukarı = ev sahibi baskısı, aşağı = deplasman baskısı (10 dakikalık hıza çevrilmiş).")

        live_panel()


# ============================================================ NASIL ÇALIŞIR
with tab_help:
    st.markdown("""
**Maç önü analiz** şu adımlarla yapılır:

1. **Taban gol beklentisi:** Ev sahibinin iç saha, deplasmanın dış saha attığı/yediği gol ortalamaları (az maç oynandıysa lig ortalamasına çekilir).
2. **Ayarlar:** son 5 maç formu, sakat/cezalı oyuncu sayısı, puan durumu ve motivasyon (şampiyonluk, Avrupa, düşme hattı, hedefsizlik), eleme turu baskısı, dinlenme süresi, yaklaşan Avrupa maçı (rotasyon riski), ilk 11 değişiklikleri, hava durumu, aralarındaki son maçlar.
3. **Piyasa:** Birden çok sitedeki oranlar toplanır, kâr marjı silinir (varsa en keskin piyasa olan Pinnacle esas alınır) ve oranların ima ettiği gol beklentisi bulunur.
4. **Harman:** Model ile piyasa, kenar çubuğundaki "Piyasaya güven" ayarına göre birleştirilir.
5. **Değer ve derece:** Her bahis için olasılık × en iyi oran − 1 hesaplanır. Yıldızlar değerin büyüklüğüne ve analizin güvenine göre verilir.

**Canlı takip:** Her yenilemede istatistikler kaydedilir. Son ~10 dakikadaki isabetli şut, ceza sahası şutu, korner ve blok farklarından **baskı endeksi** çıkar. Maç önü gol beklentisi, maçtaki xG hızı, skor durumu ve kırmızı kartlarla güncellenir. Uyarılar: gol baskısı, korner beklentisi, kırmızı kart, kazanamayan favori, düşük tempo (alt), golsüz ama yüksek xG, son dakika, kart riski, canlı oranda değer.

**Sınırlar (dürüst olmak gerekirse):**
- Futbolda şans payı yüksektir. ★★★★★ bile tek maçta kaybedebilir; değer ancak çok sayıda bahiste kendini gösterir.
- Bahis piyasası genelde çok isabetlidir; modelin piyasadan çok ayrıştığı durumlarda çoğu zaman piyasa haklıdır.
- Kilit oyuncunun eksikliği ile yedek oyuncunun eksikliği aynı sayılır; eksik listesine kendiniz göz atın.
- Hakem istatistiği bu veri kaynağında yok; hakem adı gösterilir.
- Ücretsiz planda günde 100 istek var: ~6-8 maç analizi + 1 maçın canlı takibi. Canlı takipte yenilemeyi 120 sn+ tutun.

Kendinize bir bütçe koyun ve kaybı kovalamayın.
""")
