"""Fundamental red flags for one ticker, by horizon. Information, not a veto: nothing here is a rule until a
backtest passes (see docs/macro-fundamentals.md). Every line carries its source and date.
   python fundamentals/red_flags.py TICKER [--horizon short|medium|long] [--save DIR]
EDGAR needs SEC_USER_AGENT ("Name email", the SEC fair access policy); without it EDGAR is skipped.
Keys come from the environment or WSP_ENV_FILE (see macro/macro_brief.py), never from the repo."""
import argparse, os, re, sys, time, warnings
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
import numpy as np, pandas as pd, requests, yfinance as yf

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "macro"))
from macro_brief import load_env  # noqa: E402

warnings.filterwarnings("ignore")
SECTOR_ETF = {"Technology": "XLK", "Financial Services": "XLF", "Healthcare": "XLV", "Consumer Cyclical": "XLY",
              "Consumer Defensive": "XLP", "Energy": "XLE", "Industrials": "XLI", "Basic Materials": "XLB",
              "Utilities": "XLU", "Real Estate": "XLRE", "Communication Services": "XLC"}
ISSUANCE = ("S-1", "S-1/A", "S-3", "S-3/A", "S-3ASR", "F-1", "F-1/A", "F-3", "F-3/A", "F-3ASR")
ANNUAL = ("10-K", "20-F", "40-F")
HORIZONS = ("short", "medium", "long")


def row(df, *names):
    for n in names:
        if n in df.index:
            s = df.loc[n].dropna()
            if len(s):
                return s
    return None


def fmt_usd(x):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "n/a"
    a = abs(x)
    s = f"{a/1e9:.2f}B" if a >= 1e9 else f"{a/1e6:.1f}M" if a >= 1e6 else f"{a:,.0f}"
    return ("-$" if x < 0 else "$") + s


class Sheet:
    def __init__(self, tk, horizon):
        self.tk, self.h = tk, horizon
        self.rows, self.flags, self.notes = [], [], []

    def add(self, layer, text):
        self.rows.append((layer, text))

    def flag(self, icon, text, src):
        self.flags.append((icon, text, src))

    def want(self, h):
        return HORIZONS.index(self.h) >= HORIZONS.index(h)


def shares(sh, t):
    try:
        s = t.get_shares_full(start=(date.today() - timedelta(days=420)).isoformat())
    except Exception:
        s = None
    if s is None or not len(s):
        sh.notes.append("no share count series in yfinance")
        return
    s = s[~s.index.duplicated(keep="last")].sort_index()
    target = s.index[-1] - pd.Timedelta(days=365)
    old = s[s.index <= target]
    base = old.iloc[-1] if len(old) else s.iloc[0]
    bdate = old.index[-1] if len(old) else s.index[0]
    ch = s.iloc[-1] / base - 1
    src = f"yfinance get_shares_full {s.index[-1]:%Y-%m-%d}"
    sh.add("Dilution", f"shares {s.iloc[-1]/1e6:,.1f}M on {s.index[-1]:%d-%b-%Y}, {ch:+.1%} against {base/1e6:,.1f}M on {bdate:%d-%b-%Y}")
    if ch >= 0.20:
        sh.flag("🔴", f"shares {ch:+.0%} in a year: heavy dilution (net issuance predicts lower returns, Pontiff and Woodgate 2008)", src)
    elif ch >= 0.05:
        sh.flag("🟡", f"shares {ch:+.0%} in a year", src)
    elif ch <= -0.02:
        sh.flag("🟢", f"shares {ch:+.0%} in a year: net buybacks", src)


def balance(sh, t, info):
    q = t.quarterly_balance_sheet
    a = t.balance_sheet
    bs = q if q is not None and len(q.columns) else a
    if bs is None or not len(bs.columns):
        sh.notes.append("no balance sheet in yfinance")
        return None, None
    cash_s = row(bs, "Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents")
    debt_s = row(bs, "Total Debt")
    cash = float(cash_s.iloc[0]) if cash_s is not None else np.nan
    debt = float(debt_s.iloc[0]) if debt_s is not None else 0.0
    d = (cash_s.index[0] if cash_s is not None else bs.columns[0])
    age = (pd.Timestamp(date.today()) - pd.Timestamp(d)).days
    sh.add("Balance", f"cash {fmt_usd(cash)} | debt {fmt_usd(debt)} | net {fmt_usd(cash - debt)} (balance sheet of {pd.Timestamp(d):%d-%b-%Y}, {age} days old)")
    if age > 200:
        sh.flag("🟡", f"the latest balance sheet is {age} days old: look for newer figures in the company releases or filings", f"yfinance balance {pd.Timestamp(d):%Y-%m-%d}")
    return cash, debt, pd.Timestamp(d)


def cashflow(sh, t, cash, debt, bdate):
    q = t.quarterly_cashflow
    lab, ocf, fcf, cfd = None, None, None, None
    if q is not None and len(q.columns) >= 4:
        o, f = row(q, "Operating Cash Flow"), row(q, "Free Cash Flow")
        if o is not None and len(o) >= 4:
            ocf, lab, cfd = float(o.iloc[:4].sum()), "last 4 quarters", o.index[0]
            fcf = float(f.iloc[:4].sum()) if f is not None and len(f) >= 4 else None
    if ocf is None:
        a = t.cashflow
        if a is not None and len(a.columns):
            o, f, cx = row(a, "Operating Cash Flow"), row(a, "Free Cash Flow"), row(a, "Capital Expenditure")
            if o is not None:
                ocf, cfd = float(o.iloc[0]), o.index[0]
                lab = f"fiscal year to {pd.Timestamp(cfd):%d-%b-%Y}"
                fcf = float(f.iloc[0]) if f is not None else (ocf + float(cx.iloc[0]) if cx is not None else None)
    if ocf is None:
        sh.notes.append("no cash flow statement in yfinance")
        return
    src = f"yfinance cashflow {pd.Timestamp(cfd):%Y-%m-%d}"
    txt = f"operating cash flow {fmt_usd(ocf)} | free cash flow {fmt_usd(fcf)} ({lab})"
    if fcf is not None and fcf < 0 and cash and not np.isnan(cash):
        runway = cash / -fcf
        txt += f" | runway {runway:.1f} years on the balance sheet cash"
        if runway < 1:
            sh.flag("🔴", f"runway {runway:.1f} years: needs money within a year (issuance or debt)", src)
        elif runway < 2:
            sh.flag("🟡", f"runway {runway:.1f} years", src)
        if debt and debt > cash:
            sh.flag("🔴", "burning cash with more debt than cash", src)
    elif fcf is not None and fcf > 0:
        sh.flag("🟢", f"positive free cash flow {fmt_usd(fcf)} ({lab})", src)
    sh.add("Cash", txt)


def margins_valuation(sh, t, info):
    inc = t.income_stmt
    rev = row(inc, "Total Revenue", "Operating Revenue") if inc is not None and len(inc.columns) else None
    gp = row(inc, "Gross Profit") if rev is not None else None
    op = row(inc, "Operating Income") if rev is not None else None
    if rev is not None and rev.iloc[0] < 10e6:
        sh.add("Margins", f"revenue FY{pd.Timestamp(rev.index[0]):%Y} {fmt_usd(float(rev.iloc[0]))}: almost no sales, margins say nothing")
        sh.flag("🟡", f"annual revenue {fmt_usd(float(rev.iloc[0]))}: practically pre-revenue (trading_system.md 1.3, restriction 6)", "yfinance income_stmt")
    elif rev is not None and len(rev) >= 2 and op is not None and len(op) >= 2:
        m = [(rev.index[i], op.iloc[i] / rev.iloc[i] if rev.iloc[i] else np.nan) for i in range(min(3, len(rev), len(op)))]
        sh.add("Margins", "operating margin " + " | ".join(f"FY{pd.Timestamp(d):%Y} {v:.0%}" for d, v in m)
               + (f" | gross margin FY{pd.Timestamp(gp.index[0]):%Y} {gp.iloc[0]/rev.iloc[0]:.0%}" if gp is not None else ""))
        if m[0][1] < m[1][1] - 0.05:
            sh.flag("🟡", f"operating margin falls from {m[1][1]:.0%} to {m[0][1]:.0%}", "yfinance income_stmt")
    else:
        g, o = info.get("grossMargins"), info.get("operatingMargins")
        if g is not None or o is not None:
            sh.add("Margins", f"TTM gross {g if g is None else f'{g:.0%}'} | operating {o if o is None else f'{o:.0%}'} (yfinance info; no annual revenue series)")
    v = {k: info.get(k) for k in ("trailingPE", "forwardPE", "priceToSalesTrailing12Months", "priceToBook", "enterpriseToEbitda")}
    parts = [f"{n} {v[k]:.1f}" for k, n in (("trailingPE", "P/E"), ("forwardPE", "fwd P/E"), ("priceToSalesTrailing12Months", "P/S"),
                                             ("priceToBook", "P/B"), ("enterpriseToEbitda", "EV/EBITDA")) if isinstance(v[k], (int, float))]
    hist = ""
    if rev is not None and len(rev) >= 3:
        try:
            px = t.history(period="6y", auto_adjust=False)["Close"]
            px.index = px.index.tz_localize(None)
            so = row(t.balance_sheet, "Ordinary Shares Number")
            ps = []
            for d in rev.index[:5]:
                p = px[:pd.Timestamp(d)]
                s_ = so[so.index == d] if so is not None else []
                if len(p) and len(s_) and rev[d]:
                    ps.append(p.iloc[-1] * float(s_.iloc[0]) / rev[d])
            cur = v["priceToSalesTrailing12Months"]
            if len(ps) >= 3 and isinstance(cur, (int, float)):
                med = float(np.median(ps))
                hist = f" | P/S today {cur:.1f} against a median of {med:.1f} at fiscal year ends ({len(ps)} years)"
        except Exception:
            pass
    if parts:
        sh.add("Valuation", ", ".join(parts) + hist + " (against the sector: not built yet)")


def earnings(sh, t, info):
    nxt, last = None, None
    try:
        ed = t.get_earnings_dates(limit=8)
        if ed is not None and len(ed):
            ed.index = ed.index.tz_localize(None)
            fut = ed[ed.index >= pd.Timestamp(date.today())]
            past = ed[(ed.index < pd.Timestamp(date.today())) & ed["Reported EPS"].notna()]
            nxt = fut.index.min() if len(fut) else None
            last = past.iloc[0] if len(past) else None
            if last is not None:
                last = (past.index[0], last)
    except Exception:
        pass
    if nxt is None:
        try:
            cal = t.calendar or {}
            if cal.get("Earnings Date"):
                nxt = pd.Timestamp(cal["Earnings Date"][0])
        except Exception:
            pass
    if nxt is None:
        sh.add("Earnings", "no date in yfinance (foreign issuer or no coverage): check the company releases")
    else:
        n = int(np.busday_count(date.today(), nxt.date()))
        sh.add("Earnings", f"next {nxt:%d-%b-%Y} (in {n} sessions)")
        if n <= 5:
            sh.flag("🔴", f"earnings in {n} sessions: v5 guardrail 3 (no earnings within about 5 days)", "yfinance earnings dates")
        elif n <= 15:
            sh.flag("🟡", f"earnings in {n} sessions: inside a 20-session trade", "yfinance earnings dates")
    if last is not None and sh.want("medium"):
        d, r = last
        est, rep = r["EPS Estimate"], r["Reported EPS"]
        sh.add("Surprise", f"last report {d:%d-%b-%Y}: EPS {rep:+.2f} against {est:+.2f} expected ({rep-est:+.2f} a share)"
               " | post-earnings drift is nearly gone outside microcaps (Martineau 2022)")


def analysts(sh, t, info):
    if not sh.want("medium"):
        return
    try:
        tr = t.eps_trend
        per = "0y" if date.today().month <= 9 else "+1y"
        r = tr.loc[per]
        if pd.notna(r["current"]) and pd.notna(r["90daysAgo"]):
            ch = r["current"] - r["90daysAgo"]
            rel = ch / abs(r["90daysAgo"]) if abs(r["90daysAgo"]) > 0.05 else np.nan
            sh.add("Estimates", f"EPS {per} {r['current']:+.2f} today, {r['30daysAgo']:+.2f} 30 days ago, {r['90daysAgo']:+.2f} 90 days ago"
                   + (f" ({rel:+.0%})" if pd.notna(rel) else ""))
            few = (info.get("numberOfAnalystOpinions") or 0) < 3
            if few:
                sh.rows[-1] = ("Estimates", sh.rows[-1][1] + " | fewer than 3 analysts: not flagged")
            elif pd.notna(rel) and rel <= -0.10:
                sh.flag("🟡", f"EPS estimate {per} cut {rel:+.0%} in 90 days (revisions drift, Chan, Jegadeesh and Lakonishok 1996)", "yfinance eps_trend")
            elif pd.notna(rel) and rel >= 0.10:
                sh.flag("🟢", f"EPS estimate {per} raised {rel:+.0%} in 90 days", "yfinance eps_trend")
    except Exception:
        pass
    try:
        ud = t.upgrades_downgrades
        ud.index = pd.to_datetime(ud.index)
        rec = ud[ud.index >= pd.Timestamp(date.today() - timedelta(days=90))]
        up, dn = (rec["Action"] == "up").sum(), (rec["Action"] == "down").sum()
        cut = (rec["currentPriceTarget"] < rec["priorPriceTarget"]).sum() if "currentPriceTarget" in rec else 0
        raise_ = ((rec["currentPriceTarget"] > rec["priorPriceTarget"]) & (rec["priorPriceTarget"] > 0)).sum() if "currentPriceTarget" in rec else 0
        sh.add("Analysts", f"{info.get('numberOfAnalystOpinions') or 0} analysts, mean recommendation {(info.get('recommendationMean') or 0):.1f} (1 strong buy, 5 sell)"
               f" | mean target ${info.get('targetMeanPrice') or 0:.2f}, low ${info.get('targetLowPrice') or 0:.2f}"
               f" | 90 days: {up} upgrades and {dn} downgrades, {raise_} target raises and {cut} cuts")
        if dn > up and dn >= 2:
            sh.flag("🟡", f"more downgrades than upgrades in 90 days ({dn} against {up})", "yfinance upgrades_downgrades")
    except Exception:
        pass


def ownership(sh, info):
    si, ins = info.get("shortPercentOfFloat"), info.get("heldPercentInsiders")
    if si is not None or ins is not None:
        sh.add("Ownership", f"short {si:.1%} of the float" if si is not None else "short n/a")
        if ins is not None:
            sh.rows[-1] = ("Ownership", sh.rows[-1][1] + f" | insiders {ins:.0%}")
        if si is not None and si >= 0.20:
            sh.flag("🟡", f"short {si:.0%} of the float: a large bearish bet (and fuel for sharp squeezes)", "yfinance info")


def rel_strength(sh, t, info):
    if not sh.want("medium"):
        return
    etf = SECTOR_ETF.get(info.get("sector"))
    tickers = [sh.tk, "SPY"] + ([etf] if etf else [])
    try:
        px = yf.download(tickers, period="1y", auto_adjust=True, progress=False)["Close"].dropna()
        out = []
        for n, lab in ((63, "3m"), (126, "6m")):
            if len(px) > n:
                r = px.iloc[-1] / px.iloc[-n - 1] - 1
                out.append(f"{lab} {r[sh.tk]:+.0%} (SPY {r['SPY']:+.0%}" + (f", {etf} {r[etf]:+.0%})" if etf else ")"))
        sh.add("Rel. strength", " | ".join(out) + " | 3 to 12 month momentum: Jegadeesh and Titman 1993; it crashes in bear market rebounds, Daniel and Moskowitz 2016")
    except Exception as e:
        sh.notes.append(f"relative strength: {str(e)[:60]}")


NAME_SUFFIXES = re.compile(r"[,.]?\s+(inc|corp|corporation|co|company|global|holdings|group|ltd|limited|plc|sa|nv|ag|new|class [a-c])\.?$", re.I)


def name_terms(tk, name):
    core = (name or "").strip()
    while True:
        cut = NAME_SUFFIXES.sub("", core).strip(" ,.")
        if cut == core:
            break
        core = cut
    return [re.compile(rf"\b{re.escape(tk)}\b")] + ([re.compile(rf"\b{re.escape(core)}\b", re.I)] if len(core) >= 3 else [])


def news(sh, t, days, tk=None, name=None):
    # The Yahoo feed tags every article that lists the ticker anywhere, so market roundups and other
    # companies' stories come through. A stock keeps a headline only if its title names the company or the
    # article's first tagged ticker is this one (the feed lists the article's main company first).
    try:
        items = t.get_news(count=40) or []
    except Exception:
        try:
            items = t.news or []
        except Exception:
            items = []
    terms = name_terms(tk, name) if tk else []
    cut = datetime.utcnow() - timedelta(days=days)
    shown = dropped = 0
    for it in items:
        c = it.get("content", it)
        d = c.get("pubDate") or c.get("displayTime")
        try:
            dt = datetime.strptime(d[:19], "%Y-%m-%dT%H:%M:%S")
        except Exception:
            continue
        if dt < cut:
            continue
        title = " ".join((c.get("title") or "").split())
        tags = [x.get("symbol") for x in ((c.get("finance") or {}).get("stockTickers") or [])]
        if terms and not (any(rx.search(title) for rx in terms) or (tags and tags[0] == tk)):
            dropped += 1
            continue
        if shown < 6:
            sh.add("Headline", f"{dt:%d-%b} {title[:110]} ({(c.get('provider') or {}).get('displayName','?')}, via Yahoo: a provider, not a primary source)")
            shown += 1
    if not shown:
        sh.add("Headline", f"no headlines naming the company in yfinance in {days} days")
    if dropped:
        sh.add("Headlines", f"{dropped} feed items dropped for not naming the company (market notes or other companies)")


class Edgar:
    def __init__(self, ua):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": ua, "Accept-Encoding": "gzip, deflate"})

    def get(self, url, as_json=True):
        time.sleep(0.15)
        r = self.s.get(url, timeout=30)
        r.raise_for_status()
        return r.json() if as_json else r.text

    def cik(self, tk):
        for v in self.get("https://www.sec.gov/files/company_tickers.json").values():
            if v["ticker"].upper() == tk.upper():
                return int(v["cik_str"])
        return None


def edgar(sh, ua, days_recent):
    if not ua:
        sh.flag("🟡", "EDGAR skipped: SEC_USER_AGENT is not set. Check by hand on sec.gov: issuance (S-3/F-3/424B), going concern in the last 10-K or 20-F, Form 4", "configuration")
        return
    E = Edgar(ua)
    try:
        cik = E.cik(sh.tk)
        if cik is None:
            sh.notes.append("EDGAR: ticker without a CIK (ETF or not registered)")
            return
        sub = E.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        rec = pd.DataFrame(sub["filings"]["recent"])
        rec["filingDate"] = pd.to_datetime(rec["filingDate"])
    except Exception as e:
        sh.notes.append(f"EDGAR: {str(e)[:80]}")
        return
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}"
    foreign = rec["form"].isin(["20-F", "6-K"]).any()
    yr = rec[rec["filingDate"] >= pd.Timestamp(date.today() - timedelta(days=365))]
    counts = yr["form"].value_counts()
    sh.add("EDGAR", f"CIK {cik}, {'foreign issuer (20-F/6-K, no Form 4)' if foreign else 'domestic issuer'} | 12 months: "
           + ", ".join(f"{k} {v}" for k, v in counts.items() if k in ISSUANCE + ANNUAL + ("8-K", "6-K", "10-Q", "4") or k.startswith("424B")))
    iss = yr[yr["form"].isin(ISSUANCE)]
    pros = yr[yr["form"].str.startswith("424B")]
    if len(pros):
        last = pros.iloc[0]
        recent = last["filingDate"] >= pd.Timestamp(date.today() - timedelta(days=90))
        sh.flag("🔴" if recent else "🟡", f"{len(pros)} 424B prospectuses in 12 months, the last on {last['filingDate']:%d-%b-%Y} ({last['form']}): shares were sold",
                f"EDGAR {base}/{last['accessionNumber'].replace('-', '')}/{last['primaryDocument']}")
    if len(iss):
        last = iss.iloc[0]
        sh.flag("🟡", f"registration {last['form']} of {last['filingDate']:%d-%b-%Y}: it can sell new shares whenever it wants (shelf or ATM)",
                f"EDGAR {base}/{last['accessionNumber'].replace('-', '')}/{last['primaryDocument']}")
    new = rec[rec["filingDate"] >= pd.Timestamp(date.today() - timedelta(days=days_recent))]
    for _, f in new.head(8).iterrows():
        sh.add("Filed", f"{f['filingDate']:%d-%b} {f['form']} {str(f.get('primaryDocDescription') or '')[:60]} {str(f.get('items') or '')[:30]}".rstrip())
    ann = rec[rec["form"].isin(ANNUAL)]
    if len(ann):
        a = ann.iloc[0]
        url = f"{base}/{a['accessionNumber'].replace('-', '')}/{a['primaryDocument']}"
        try:
            txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", E.get(url, as_json=False))).lower()
            hits = []
            for m in re.finditer(r"substantial doubt", txt):
                w = txt[max(0, m.start() - 400): m.end() + 400]
                pre = txt[max(0, m.start() - 80): m.start()]
                if "going concern" in w and not re.search(r"\bno\b|\bnot\b|alleviat", pre):
                    hits.append(txt[max(0, m.start() - 150): m.end() + 150])
            if hits:
                sh.flag("🔴", f"going concern: the {a['form']} of {a['filingDate']:%d-%b-%Y} mentions substantial doubt ({len(hits)} times). Automatic read: confirm it in the document."
                        f" First quote: \"...{hits[0][:220]}...\"", f"EDGAR {url}")
            else:
                sh.add("Going concern", f"no substantial doubt in the {a['form']} of {a['filingDate']:%d-%b-%Y} (automatic text search)")
        except Exception as e:
            sh.notes.append(f"going concern: could not read the {a['form']} ({str(e)[:60]})")
    if not foreign:
        f4 = rec[(rec["form"] == "4") & (rec["filingDate"] >= pd.Timestamp(date.today() - timedelta(days=90)))].head(15)
        sold = bought = 0.0
        for _, f in f4.iterrows():
            try:
                xml = E.get(f"{base}/{f['accessionNumber'].replace('-', '')}/{f['primaryDocument'].split('/')[-1]}", as_json=False)
                root = ET.fromstring(xml)
                for tr in root.iter("nonDerivativeTransaction"):
                    code = tr.findtext("transactionCoding/transactionCode")
                    q = float(tr.findtext("transactionAmounts/transactionShares/value") or 0)
                    p = float(tr.findtext("transactionAmounts/transactionPricePerShare/value") or 0)
                    if code == "S":
                        sold += q * p
                    elif code == "P":
                        bought += q * p
            except Exception:
                continue
        sh.add("Insiders", f"Form 4 in 90 days ({len(f4)} read): open-market sales {fmt_usd(sold)}, open-market purchases {fmt_usd(bought)}"
               " | purchases carry more information than sales (Lakonishok and Lee 2001)")
        if bought > 0:
            sh.flag("🟢", f"insider open-market purchases of {fmt_usd(bought)} in 90 days", "EDGAR Form 4")
    else:
        sh.add("Insiders", "foreign issuer: no Form 4. Officer sales appear only in releases or 6-K filings (check by hand)")


def collect(tk, horizon="short", env=None):
    env = env or load_env()
    t = yf.Ticker(tk)
    sh = Sheet(tk.upper(), horizon)
    try:
        info = t.info or {}
    except Exception:
        info = {}
    sh.name, sh.qtype = info.get("longName") or tk, info.get("quoteType")
    sh.add("Company", f"{sh.name} | {info.get('sector') or 'n/a'} / {info.get('industry') or 'n/a'} | market cap {fmt_usd(info.get('marketCap'))} | {info.get('quoteType')}")
    if sh.qtype == "ETF":
        sh.add("ETF", "no balance sheet, earnings or dilution: the macro layer and the technicals apply")
        rel_strength(sh, t, info)
        news(sh, t, 14)
        return sh
    px = info.get("regularMarketPrice") or info.get("currentPrice")
    if px and px < 5:
        sh.flag("🔴", f"price ${px:.2f}: penny stock (under $5), a buy is banned by trading_system.md 1.3, restriction 6", "yfinance info")
    shares(sh, t)
    earnings(sh, t, info)
    edgar(sh, env.get("SEC_USER_AGENT"), 14 if horizon == "short" else 45)
    res = balance(sh, t, info)
    if res and res[0] is not None:
        cashflow(sh, t, res[0], res[1], res[2])
    ownership(sh, info)
    analysts(sh, t, info)
    rel_strength(sh, t, info)
    if sh.want("long"):
        margins_valuation(sh, t, info)
    news(sh, t, 14, tk.upper(), info.get("shortName") or info.get("longName"))
    return sh


def render(sh):
    reds = [f for f in sh.flags if f[0] == "🔴"]
    yel = [f for f in sh.flags if f[0] == "🟡"]
    grn = [f for f in sh.flags if f[0] == "🟢"]
    out = [f"=== SHEET {sh.tk} · {date.today():%d-%b-%Y} · {sh.h} horizon === 🔴 {len(reds)} · 🟡 {len(yel)} · 🟢 {len(grn)} (information, not a veto)"]
    for icon, txt, src in reds + yel + grn:
        out.append(f"{icon} {txt} [{src}]")
    for layer, txt in sh.rows:
        out.append(f"  {layer:13} {txt}")
    for n in sh.notes:
        out.append(f"  note: {n}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ticker")
    ap.add_argument("--horizon", choices=HORIZONS, default="short")
    ap.add_argument("--save", help="folder to save the output in")
    a = ap.parse_args()
    lines = render(collect(a.ticker, a.horizon))
    print("\n".join(lines))
    if a.save:
        os.makedirs(a.save, exist_ok=True)
        with open(os.path.join(a.save, f"{date.today():%Y%m%d}_{a.ticker.upper()}_{a.horizon}.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
