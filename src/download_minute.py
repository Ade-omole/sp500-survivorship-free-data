"""Step 4: 1-minute bars (raw, regular hours) for the periods each company ranked in the top TOP by liquidity, plus WARMUP.
One file per company; existing files are skipped, so a rerun continues. Run: python src/download_minute.py"""
import os

import pandas as pd

from download_daily import DATA, fetch
from liquidity import liquidity

TOP = 200
WARMUP = pd.Timedelta(days=92)                                                  # history before each period (indicators)
GAP = pd.Timedelta(days=92)                                                     # out of the top longer than this = new period
OUT = os.path.join(DATA, "minute")


def periods(raw, adj):
    """Per company: periods in the top TOP, split where it was out for more than GAP, each started WARMUP earlier."""
    L = liquidity(raw, adj)
    top = L[L["rank"] <= TOP].sort_values(["company_id", "date"])
    new = top.groupby("company_id")["date"].diff().gt(GAP).astype(int).groupby(top["company_id"]).cumsum()
    p = top.groupby([top["company_id"], new])["date"].agg(["min", "max"]).reset_index(level=1, drop=True).reset_index()
    p["start"] = (p["min"] - WARMUP).clip(lower=pd.Timestamp("2016-01-01"))
    p["end"] = p["max"] + pd.Timedelta(days=1)
    return p[["company_id", "start", "end"]]


def bars(symbol, asof, start, end):
    """Raw 1-minute bars for one company and period, regular hours (9:30–16:00 New York) only."""
    b = pd.DataFrame(fetch([symbol], start.strftime("%Y-%m-%d"), "raw", asof or None, "1Min", end.strftime("%Y-%m-%d")).get(symbol, []))
    if not len(b):
        return b
    b = b.rename(columns={"t": "time", "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume", "vw": "vwap", "n": "trades"})
    b["time"] = pd.to_datetime(b["time"]).dt.tz_convert("America/New_York")
    hm = b["time"].dt.hour * 60 + b["time"].dt.minute
    return b[(hm >= 570) & (hm < 960)].reset_index(drop=True)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    raw = pd.read_parquet(os.path.join(DATA, "daily_raw.parquet"))
    adj = pd.read_parquet(os.path.join(DATA, "daily_adj.parquet"))
    p = periods(raw, adj)
    p.to_csv(os.path.join(DATA, "minute_periods.csv"), index=False)
    spell = pd.read_csv(os.path.join(DATA, "companies.csv"), keep_default_na=False).groupby("company_id").first()
    print(f"{p['company_id'].nunique()} companies, {len(p)} periods, "
          f"{((p['end'] - p['start']).dt.days.sum() / 365.25):.0f} company-years")
    for i, (cid, g) in enumerate(p.groupby("company_id"), 1):
        path = os.path.join(OUT, f"{cid}.parquet")
        if os.path.exists(path):
            continue
        sym, asof = spell.loc[cid, "symbol"], spell.loc[cid, "asof"]
        b = pd.concat([bars(sym, asof, r["start"], r["end"]) for _, r in g.iterrows()], ignore_index=True)
        if asof == "-":                                                          # mapping off: keep the spell's own days
            s = spell.loc[cid]
            day = b["time"].dt.tz_localize(None).dt.normalize()
            b = b[(day >= pd.Timestamp(s["start"])) & ((day < pd.Timestamp(s["end"])) if s["end"] else True)]
        b.to_parquet(path, index=False)
        print(f"{i}/{p['company_id'].nunique()} {cid}: {len(b):,} bars")
