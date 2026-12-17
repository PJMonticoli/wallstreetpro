"""Do macro, event or sector filters improve v5? A study with its pass criterion written before the first run.
   python backtest/macro_filters.py [--end 2026-12-18]
Baseline: the v5 rules in backtest_wsp.py (entry at the next open, 1.5x ADR20 stop, sale after 20 sessions).
Needs sectors.json (python backtest/sectors.py) and macro/historical_events.json. Bars are cached in backtest/.cache.
Writes macro_filters_out.txt and macro_filters_out.json next to this file (gitignored)."""
import argparse, io, json, os, sys
from datetime import date, timedelta
import numpy as np, pandas as pd, requests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import backtest_wsp as bw  # noqa: E402

START = "2014-01-01"
SECTOR_ETFS = ["XLK", "XLF", "XLV", "XLY", "XLP", "XLE", "XLI", "XLB", "XLU", "XLRE", "XLC"]

# CRITERION, written BEFORE the first run, on the same four dimensions as the 4-Sep audit (expectancy, t, alpha
# against SPY, positive years). K = the trades a filter keeps, X = the v5 trades it removes, V0 = all v5 trades.
# A filter becomes a candidate RULE only if all four hold:
#   1. EXPECTANCY: exp(K) >= exp(V0) + 0.05R, with n(K) >= 1000.
#   2. t: Welch t of exp(K) - exp(X) > 2.
#   3. ALPHA: alpha(K) >= alpha(V0) + 0.05R (alpha = R of the trade minus R of the same notional in SPY over the
#      same holding period).
#   4. YEARS: exp(K) >= exp(V0) in at least 8 of the 12 calendar years 2015-2026.
# Eleven filters are tested at once: a pass with t between 2 and 2.6 is within what chance alone produces across
# eleven tries (one-sided Bonferroni 5%/11 is a t of about 2.6). The absolute bar of the audit (exp > 0.15R with
# n >= 1000, t > 2 against zero, alpha > 0.10R, 8 of 12 years) is also reported for K.
# A filter that fails stays as INFORMATION in the analysis, never as a veto.
MIN_N, D_EXP, D_ALPHA, T_MIN, YEARS_MIN = 1000, 0.05, 0.05, 2.0, 8

V5 = dict(entry_mode="open", trail_mult=None, partial_day=None, time_stop=None, max_hold=20, stop_mult=1.5,
          max_stop_pct=None, max_stop_adr=None, chase_max=None, cost_r=0.070)
VARIANTS = {
    "VIX <= 20": dict(vix_max=20.0),
    "VIX <= 25": dict(vix_max=25.0),
    "VIX <= 30": dict(vix_max=30.0),
    "credit Baa-10y <= 2.5": dict(credit_max=2.5),
    "credit Baa-10y <= 3.0": dict(credit_max=3.0),
    "no FOMC/CPI within 1": dict(event_skip=1, event_kinds=("FOMC", "CPI")),
    "no FOMC/CPI within 2": dict(event_skip=2, event_kinds=("FOMC", "CPI")),
    "no FOMC within 2": dict(event_skip=2, event_kinds=("FOMC",)),
    "no CPI within 2": dict(event_skip=2, event_kinds=("CPI",)),
    "sector > SPY, 3 months": dict(sector_rs=63),
    "sector > SPY, 6 months": dict(sector_rs=126),
}


def fred_csv(sid):
    r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": sid, "cosd": START}, timeout=60)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    return pd.to_numeric(pd.Series(df.iloc[:, 1].values, index=pd.to_datetime(df.iloc[:, 0])), errors="coerce").dropna()


def as_int_days(idx):
    return np.array([int(x.strftime("%Y%m%d")) for x in idx])


def build_ctx(raw, spy_df):
    days = spy_df.index
    keys = as_int_days(days)
    vix = fred_csv("VIXCLS").reindex(days).ffill()
    # The ICE high yield spread on FRED only goes back about 3 years, so the credit filter uses Moody's Baa minus
    # the 10-year Treasury, from the previous session because it is published with a lag.
    credit = fred_csv("BAA10Y").shift(1).reindex(days).ffill()
    ev = json.load(open(os.path.join(ROOT, "macro", "historical_events.json"), encoding="utf-8"))
    events = {k: np.array(sorted(int(d.replace("-", "")) for d in ev[k])) for k in ("FOMC", "CPI")}
    sec = json.load(open(os.path.join(HERE, "sectors.json")))
    rs = {}
    for etf in SECTOR_ETFS:
        if etf not in raw:
            continue
        e = raw[etf]["Close"].reindex(days)
        for n in (63, 126):
            d = (e / e.shift(n) - 1) - (spy_df["Close"] / spy_df["Close"].shift(n) - 1)
            rs[(etf, n)] = {k: v for k, v in zip(keys, d.to_numpy()) if not np.isnan(v)}
    return {"vix": dict(zip(keys, vix.to_numpy())), "credit": dict(zip(keys, credit.to_numpy())),
            "events": events, "sector": {s: v.get("etf") for s, v in sec.items()}, "rs": rs}


def summarize(T, S):
    r = np.array([t["rr"] for t in T])
    mkt = []
    for t in T:
        a, b = S["idx"].get(t["dt"]), S["idx"].get(t["xdt"])
        mkt.append((S["c"][b] / S["c"][a] - 1) * t["fill"] / t["R"] if a is not None and b is not None else np.nan)
    alpha = r - np.array(mkt)
    yrs = pd.Series(r, index=[t["dt"] // 10000 for t in T]).groupby(level=0).mean()
    return {"n": len(r), "exp": r.mean(), "t0": r.mean() / (r.std(ddof=1) / np.sqrt(len(r))),
            "alpha": float(np.nanmean(alpha)), "years": yrs, "pos_years": int((yrs > 0).sum())}


def welch(a, b):
    a, b = np.asarray(a), np.asarray(b)
    if len(a) < 2 or len(b) < 2:
        return np.nan
    return (a.mean() - b.mean()) / np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--end", default=(date.today() + timedelta(days=1)).isoformat(), help="download end date, exclusive")
    a = ap.parse_args()
    cache = os.path.join(HERE, ".cache")
    os.makedirs(cache, exist_ok=True)
    syms = [s.strip().upper() for s in open(os.path.join(HERE, "universe.txt")) if s.strip() and not s.startswith("#")]
    raw = {}
    for k, s in enumerate(dict.fromkeys(syms + ["SPY"] + SECTOR_ETFS)):
        df = bw.load(s, START, a.end, cache)
        if df is not None:
            raw[s] = df
        if k % 50 == 0:
            print(f"  {k}/{len(syms)}", file=sys.stderr, flush=True)
    S = bw.prepare(raw["SPY"])
    regime = {int(S["d"][i]): bool(S["c"][i] > S["e50"][i] > S["e200"][i]) for i in range(len(S["c"]))}
    data = {}
    for s in syms:
        if s in raw:
            D = bw.prepare(raw[s])
            D["reg"] = np.array([regime.get(int(x), False) for x in D["d"]], dtype=bool)
            data[s] = D
    ctx = build_ctx(raw, raw["SPY"])
    window = dict(sig_from=20150101, sig_to=int(a.end.replace("-", "")))

    def run(**over):
        cfg = dict(bw.BASE)
        cfg.update(window)
        cfg.update(V5)
        cfg.update(over)
        sg = bw.signals(data, cfg, ctx)
        return [t for t in (bw.simulate(data[s["sym"]], s, cfg) for s in sg) if t]

    lines = []

    def log(s=""):
        print(s, flush=True)
        lines.append(s)

    base = run()
    B = summarize(base, S)
    key = lambda t: (t["sym"], t["dt"])
    log(f"# Macro filters on v5 | run {date.today()} | {START} to {a.end} | {len(data)} tickers")
    log(f"V0 (v5, no filter): n {B['n']} | expectancy {B['exp']:+.3f}R (t {B['t0']:+.2f}) | alpha {B['alpha']:+.3f}R | positive years {B['pos_years']} of {len(B['years'])}")
    log("Criterion (written before the run): exp(K) >= exp(V0)+0.05R with n>=1000 | t(K-X) > 2 | alpha(K) >= alpha(V0)+0.05R | exp(K) >= exp(V0) in >= 8 of 12 years")
    log("")
    log(f"{'filter':24} {'n K':>5} {'gone':>5} {'exp K':>7} {'exp X':>7} {'dExp':>6} {'t K-X':>6} {'alpha K':>7} {'dAlpha':>6} {'years':>5}  1 2 3 4  verdict")
    res = {"V0": {k: (v if k != "years" else {str(y): x for y, x in v.items()}) for k, v in B.items()}}
    for name, over in VARIANTS.items():
        K = run(**over)
        kept = set(map(key, K))
        X = [t for t in base if key(t) not in kept]
        R = summarize(K, S)
        rx = [t["rr"] for t in X]
        tkx = welch([t["rr"] for t in K], rx)
        yrs = R["years"].reindex(B["years"].index)
        beat = int((yrs >= B["years"]).sum())
        ok = [R["n"] >= MIN_N and R["exp"] >= B["exp"] + D_EXP, tkx > T_MIN, R["alpha"] >= B["alpha"] + D_ALPHA, beat >= YEARS_MIN]
        if all(ok):
            v = "PASSES" + (" (t < 2.6: compatible with chance across 11 tests)" if tkx < 2.6 else "")
        else:
            v = "fails: stays as information"
        absolute = R["n"] >= MIN_N and R["exp"] > 0.15 and R["t0"] > 2 and R["alpha"] > 0.10 and R["pos_years"] >= 8
        log(f"{name:24} {R['n']:5d} {len(X):5d} {R['exp']:+7.3f} {np.mean(rx) if rx else np.nan:+7.3f} {R['exp']-B['exp']:+6.3f} {tkx:+6.2f}"
            f" {R['alpha']:+7.3f} {R['alpha']-B['alpha']:+6.3f} {beat:3d}/12  {' '.join('Y' if o else 'N' for o in ok)}  {v}"
            + (" | also clears the absolute bar of the audit" if absolute else ""))
        res[name] = {"n": R["n"], "removed": len(X), "exp": R["exp"], "exp_removed": float(np.mean(rx)) if rx else None, "t_kx": tkx,
                     "alpha": R["alpha"], "years_beat": beat, "checks": ok, "verdict": v, "absolute_bar": absolute}
    log("")
    log("V0 expectancy by year: " + " ".join(f"{y}:{v:+.2f}" for y, v in B["years"].items()))
    log("Notes: the universe was picked with today's data (survivor bias, pushes results up); scheduled events from")
    log("macro/historical_events.json, without unscheduled meetings, which nobody knew in advance.")
    with open(os.path.join(HERE, "macro_filters_out.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    json.dump(res, open(os.path.join(HERE, "macro_filters_out.json"), "w"), indent=1, default=float)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
