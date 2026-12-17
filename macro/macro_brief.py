"""Macro layer: one screen with levels, recent change and a one-line read, plus the event calendar.
Everything here is INFORMATION, not a veto: a datum becomes a rule only after a backtest with a criterion
written before the run says so (see docs/macro-fundamentals.md).
   python macro/macro_brief.py [--days 30] [--save]
FRED_API_KEY (optional) and SEC_USER_AGENT are read from the environment or from the file named by
WSP_ENV_FILE (default ~/.wallstreetpro-secrets/.env), never from the repo."""
import argparse, io, json, os, sys
from datetime import date, datetime, timedelta, timezone
import numpy as np, pandas as pd, requests

HERE = os.path.dirname(os.path.abspath(__file__))
TIMEOUT = 30
SERIES = {
    "VIXCLS": "VIX", "DGS2": "Treasury 2y", "DGS10": "Treasury 10y", "T10Y2Y": "10y minus 2y",
    "BAMLH0A0HYM2": "High yield spread", "UNRATE": "Unemployment", "PAYEMS": "Payrolls (thousands)",
    "CPIAUCSL": "CPI", "CPILFESL": "Core CPI", "DFEDTARU": "Fed upper", "DFEDTARL": "Fed lower",
}


def load_env():
    path = os.environ.get("WSP_ENV_FILE") or os.path.join(os.path.expanduser("~"), ".wallstreetpro-secrets", ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))
    return {"FRED_API_KEY": os.environ.get("FRED_API_KEY"), "SEC_USER_AGENT": os.environ.get("SEC_USER_AGENT")}


def fred(series_id, start="2014-01-01", key=None):
    """FRED API with a key; without one, the public CSV download of the same series."""
    if key:
        r = requests.get("https://api.stlouisfed.org/fred/series/observations", timeout=TIMEOUT,
                         params={"series_id": series_id, "api_key": key, "file_type": "json", "observation_start": start})
        r.raise_for_status()
        obs = r.json()["observations"]
        s = pd.Series({pd.Timestamp(o["date"]): o["value"] for o in obs})
    else:
        r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": series_id, "cosd": start}, timeout=TIMEOUT)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        s = pd.Series(df.iloc[:, 1].values, index=pd.to_datetime(df.iloc[:, 0]))
    return pd.to_numeric(s, errors="coerce").dropna()


def ago(s, days):
    """Value of a series about `days` calendar days before its last observation."""
    old = s[: s.index[-1] - timedelta(days=days)]
    return old.iloc[-1] if len(old) else np.nan


def spy_regime():
    import yfinance as yf
    df = yf.Ticker("SPY").history(period="2y", auto_adjust=False)
    c = df["Close"]
    e50, e200 = c.ewm(span=50, adjust=False).mean(), c.ewm(span=200, adjust=False).mean()
    last = df.index[-1]
    now_et = datetime.now(timezone(timedelta(hours=-5)))
    intraday = last.date() == now_et.date() and now_et.hour < 16
    ok = c.iloc[-1] > e50.iloc[-1] > e200.iloc[-1]
    return {"close": c.iloc[-1], "e50": e50.iloc[-1], "e200": e200.iloc[-1], "ok": bool(ok), "date": last.date(), "intraday": intraday}


def calendar():
    return json.load(open(os.path.join(HERE, "calendar.json"), encoding="utf-8"))


def holidays():
    return [e["date"] for e in calendar()["events"] if e["type"] == "HOLIDAY" and not e["time"]]


def sessions_until(d, today=None):
    return int(np.busday_count(today or date.today(), d, holidays=holidays()))


def upcoming(days, today=None):
    cal = calendar()
    today = today or date.today()
    out = []
    for e in cal["events"]:
        d = date.fromisoformat(e["date"])
        if today <= d <= today + timedelta(days=days):
            out.append((d, e))
    return cal, out


def collect(key=None):
    """Every series and its read. Returns (rows, flags, errors); each row is (label, value text, read)."""
    from concurrent.futures import ThreadPoolExecutor
    data, errors = {}, []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {sid: ex.submit(fred, sid, "2014-01-01", key) for sid in SERIES}
    for sid, fu in futs.items():
        try:
            data[sid] = fu.result()
        except Exception as e:
            errors.append(f"{sid}: {str(e)[:80]}")
    rows, flags = [], []

    def has(*ids):
        return all(i in data and len(data[i]) for i in ids)

    if has("VIXCLS"):
        v = data["VIXCLS"]
        lv, m1 = v.iloc[-1], v.iloc[-1] - ago(v, 30)
        pct = (v[v.index >= v.index[-1] - timedelta(days=3650)] < lv).mean()
        read = "calm" if lv < 15 else "normal" if lv < 20 else "elevated" if lv < 30 else "stress"
        rows.append(("VIX", f"{lv:.1f} ({m1:+.1f} in 1 month, {pct:.0%} percentile of 10 years) on {v.index[-1]:%d-%b}", read))
        if lv >= 25:
            flags.append(("🟡", f"VIX {lv:.1f}: high volatility, ADR-based stops sit further away in dollars", f"FRED VIXCLS {v.index[-1]:%Y-%m-%d}"))
    if has("DGS2", "DGS10", "T10Y2Y"):
        y2, y10, sp = data["DGS2"], data["DGS10"], data["T10Y2Y"]
        rows.append(("Rates", f"2y {y2.iloc[-1]:.2f}% ({(y2.iloc[-1]-ago(y2,90))*100:+.0f}bp in 3 months) | 10y {y10.iloc[-1]:.2f}% "
                     f"({(y10.iloc[-1]-ago(y10,90))*100:+.0f}bp) on {y10.index[-1]:%d-%b}",
                     "2y rising: the market expects more Fed hikes" if y2.iloc[-1] - ago(y2, 90) > 0.15 else
                     "2y falling: the market expects cuts" if y2.iloc[-1] - ago(y2, 90) < -0.15 else "2y stable"))
        inv12 = (sp[sp.index >= sp.index[-1] - timedelta(days=365)] < 0).any()
        read = ("inverted" if sp.iloc[-1] < 0 else
                "positive, un-inverted in the last year (historically recessions came after the un-inversion)" if inv12 else "positive")
        rows.append(("Curve 10y-2y", f"{sp.iloc[-1]:+.2f} ({(sp.iloc[-1]-ago(sp,90))*100:+.0f}bp in 3 months)", read))
    if has("BAMLH0A0HYM2"):
        h = data["BAMLH0A0HYM2"]
        lv, m1 = h.iloc[-1], h.iloc[-1] - ago(h, 30)
        read = "tight (high risk appetite)" if lv < 3.5 else "normal" if lv < 5 else "credit stress" if lv < 7 else "credit crisis"
        rows.append(("High yield", f"{lv:.2f}% ({m1*100:+.0f}bp in 1 month) on {h.index[-1]:%d-%b}", read))
        if lv >= 5 or m1 >= 0.75:
            flags.append(("🔴" if lv >= 7 else "🟡", f"high yield spread {lv:.2f}% ({m1*100:+.0f}bp in 1 month): credit is tightening",
                          f"FRED BAMLH0A0HYM2 {h.index[-1]:%Y-%m-%d}"))
    if has("CPIAUCSL", "CPILFESL"):
        cpi, core = data["CPIAUCSL"], data["CPILFESL"]
        yoy, cyoy = cpi.iloc[-1] / cpi.iloc[-13] - 1, core.iloc[-1] / core.iloc[-13] - 1
        a3 = (core.iloc[-1] / core.iloc[-4]) ** 4 - 1
        read = ("3-month core below the year-on-year rate: cooling" if a3 < cyoy - 0.003 else
                "3-month core above the year-on-year rate: accelerating" if a3 > cyoy + 0.003 else "stable")
        rows.append(("Inflation", f"CPI {yoy:.1%} y/y | core {cyoy:.1%}, 3-month core annualized {a3:.1%} ({cpi.index[-1]:%b-%Y} data)", read))
        if a3 > 0.035:
            flags.append(("🟡", f"3-month annualized core CPI {a3:.1%}: pressure for more hikes", f"FRED CPILFESL {core.index[-1]:%Y-%m}"))
    if has("PAYEMS"):
        p = data["PAYEMS"].diff().dropna()
        rows.append(("Jobs", f"payrolls {p.iloc[-1]:+.0f}k, 3-month average {p.iloc[-3:].mean():+.0f}k, 12 months {p.iloc[-12:].mean():+.0f}k ({p.index[-1]:%b-%Y} data)",
                     "slowing" if p.iloc[-3:].mean() < p.iloc[-12:].mean() - 25 else "accelerating" if p.iloc[-3:].mean() > p.iloc[-12:].mean() + 25 else "stable"))
        if p.iloc[-3:].mean() < 0:
            flags.append(("🔴", f"negative payrolls on a 3-month average ({p.iloc[-3:].mean():+.0f}k)", f"FRED PAYEMS {p.index[-1]:%Y-%m}"))
    if has("UNRATE"):
        u = data["UNRATE"]
        m3 = u.rolling(3).mean()
        sahm = m3.iloc[-1] - m3.iloc[-13:-1].min()
        rows.append(("Unemployment", f"{u.iloc[-1]:.1f}% ({u.iloc[-1]-u.iloc[-13]:+.1f} in 12 months) | Sahm rule {sahm:+.2f} ({u.index[-1]:%b-%Y} data)",
                     "Sahm >= 0.50: historical recession signal" if sahm >= 0.5 else "Sahm near the threshold" if sahm >= 0.3 else "no recession signal"))
        if sahm >= 0.5:
            flags.append(("🔴", f"Sahm rule {sahm:+.2f}: in the past it marked the start of a recession", f"FRED UNRATE {u.index[-1]:%Y-%m}"))
        elif sahm >= 0.3:
            flags.append(("🟡", f"Sahm rule {sahm:+.2f}, close to 0.50", f"FRED UNRATE {u.index[-1]:%Y-%m}"))
    if has("DFEDTARU", "DFEDTARL"):
        hi, lo = data["DFEDTARU"], data["DFEDTARL"]
        ch3, ch12 = hi.iloc[-1] - ago(hi, 91), hi.iloc[-1] - ago(hi, 365)
        rows.append(("Fed", f"{lo.iloc[-1]:.2f} to {hi.iloc[-1]:.2f}% | {ch3*100:+.0f}bp in 3 months, {ch12*100:+.0f}bp in 12",
                     "hiking cycle" if ch3 > 0 else "cutting cycle" if ch3 < 0 else "on hold"))
    return rows, flags, errors


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30, help="calendar window")
    ap.add_argument("--save", action="store_true", help="also write the output to macro/out/")
    a = ap.parse_args()
    env = load_env()
    lines = []

    def log(s=""):
        print(s)
        lines.append(s)

    key = env["FRED_API_KEY"]
    rows, flags, errors = collect(key)
    try:
        spy = spy_regime()
    except Exception as e:
        spy, errors = None, errors + [f"SPY: {str(e)[:80]}"]
    cal, ev = upcoming(a.days)
    n_red = sum(f[0] == "🔴" for f in flags)
    reg = ("🟢 SPY > EMA50 > EMA200" if spy and spy["ok"] else "🔴 SPY out of regime" if spy else "regime unknown")
    log(f"=== MACRO {date.today():%d-%b-%Y} {datetime.now():%H:%M} local === {reg} · {n_red} red, {len(flags)-n_red} yellow · {len(ev)} events in {a.days} days")
    if spy:
        log(f"REGIME   SPY {spy['close']:.2f} (EMA50 {spy['e50']:.2f} / EMA200 {spy['e200']:.2f}) {'INTRADAY, provisional' if spy['intraday'] else 'close ' + str(spy['date'])}"
            f" | the only macro filter that is a rule (measured in the backtest)")
    for lab, val, read in rows:
        log(f"{lab:13} {val} -> {read}")
    log("Threshold reads (VIX 15/20/30, high yield 3.5/5/7) are market conventions, not measured in this system.")
    if flags:
        log("FLAGS (information, not a veto)")
        for icon, txt, src in flags:
            log(f"  {icon} {txt} [{src}]")
    log(f"EVENTS next {a.days} days (verified {cal['verified_on']}):")
    for d, e in ev:
        n = sessions_until(d)
        log(f"  {d:%a %d-%b} {e['time'] or '':5} {e['type']:7} {e['what']}  (in {n} sessions)" + ("  <- within 5 sessions" if n <= 5 and e["type"] != "HOLIDAY" else ""))
    if not ev:
        log("  Clean window.")
    ld = cal["last_decision"]
    log(f"LAST FED {ld['date']}: {ld['fed_funds_target']}% ({ld['change']}, {ld['vote']}). \"{ld['inflation_sentence']}\" [{ld['source']}]")
    src = "FRED API with a key" if key else "FRED public download (no FRED_API_KEY)"
    log(f"Source: {src}; SPY from yfinance. The ICE high yield series on FRED only covers the last 3 years." + (f" ERRORS: {'; '.join(errors)}" if errors else ""))
    if a.save:
        os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
        with open(os.path.join(HERE, "out", f"{date.today():%Y%m%d}_macro.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
