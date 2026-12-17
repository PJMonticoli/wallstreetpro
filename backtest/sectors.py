"""Sector of every ticker in backtest/universe.txt, from yfinance, mapped to its SPDR sector ETF.
Writes sectors.json next to this file and only fetches tickers it does not have yet. macro_filters.py reads it.
   python backtest/sectors.py"""
import json, os, time
import yfinance as yf

HERE = os.path.dirname(os.path.abspath(__file__))
ETF = {"Technology": "XLK", "Financial Services": "XLF", "Healthcare": "XLV", "Consumer Cyclical": "XLY",
       "Consumer Defensive": "XLP", "Energy": "XLE", "Industrials": "XLI", "Basic Materials": "XLB",
       "Utilities": "XLU", "Real Estate": "XLRE", "Communication Services": "XLC"}


def main():
    out_path = os.path.join(HERE, "sectors.json")
    out = json.load(open(out_path)) if os.path.exists(out_path) else {}
    syms = [s.strip().upper() for s in open(os.path.join(HERE, "universe.txt")) if s.strip() and not s.startswith("#")]
    for k, s in enumerate(syms):
        if s in out:
            continue
        try:
            info = yf.Ticker(s).info
            qt, sec = info.get("quoteType"), info.get("sector")
            out[s] = {"type": qt, "sector": sec, "etf": ETF.get(sec)}
        except Exception:
            out[s] = {"type": None, "sector": None, "etf": None}
        if k % 25 == 0:
            json.dump(out, open(out_path, "w"), indent=0, sort_keys=True)
            print(f"{k}/{len(syms)}", flush=True)
        time.sleep(0.2)
    json.dump(out, open(out_path, "w"), indent=0, sort_keys=True)
    miss = [s for s, v in out.items() if not v.get("etf")]
    print(f"done: {len(out)} tickers, {len(miss)} without a sector ETF (ETFs or missing): {' '.join(miss[:40])}")


if __name__ == "__main__":
    main()
