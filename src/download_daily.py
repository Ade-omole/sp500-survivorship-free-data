"""Step 2: daily bars since 2016, raw and adjusted, for every S&P 500 member (members.csv), one row per company and day.
Writes daily_raw.parquet, daily_adj.parquet, companies.csv and daily_coverage.csv. Run: python src/download_daily.py"""
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

import certifi
import numpy as np
import pandas as pd
import pandas_market_calendars as mcal
from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, "..", ".env"))
DATA = os.path.expanduser(os.environ.get("MARKET_DATA", "~/market_data/sp500"))
TLS = ssl.create_default_context(cafile=certifi.where())
HEAD = {"APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"], "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"]}
BATCH = 50                                                                      # symbols per request (same asof)
FIXES = pd.DataFrame([  # spells where Alpaca's mapping breaks (README step 2); symbol = ticker to fetch,
    # asof "" = today, "-" = mapping off (bars traded under the ticker, kept to the spell's dates)
    ["IR", "Ingersoll-Rand (now Trane)", "2016-01-01", "2020-03-02", "TT", ""],
    ["IR", "Ingersoll Rand (was Gardner Denver)", "2020-03-02", None, "IR", ""],
    ["FTI", "FMC Technologies", "2016-01-01", "2017-01-17", "FTI", "-"],
    ["FTI", "TechnipFMC", "2017-01-17", "2021-02-12", "FTI", "2021-02-11"],
    ["AA", "Alcoa Inc.", "2016-01-01", "2016-11-01", "AA", "-"],
    ["DLPH", "Delphi Automotive", "2016-01-01", "2017-12-05", "DLPH", "-"]],
    columns=["ticker", "company", "start", "end", "symbol", "asof"]).astype({"start": "datetime64[ns]", "end": "datetime64[ns]"})


def fetch(symbols, start, adjustment, asof=None, timeframe="1Day", end=None):
    """SIP bars for several symbols as of one date: {symbol: [bars]}; retries on rate limits and network drops."""
    q = {"symbols": ",".join(symbols), "timeframe": timeframe, "start": start, "adjustment": adjustment, "feed": "sip", "limit": 10000}
    q |= {k: v for k, v in [("asof", asof), ("end", end)] if v}
    out, token = {}, None
    while True:
        url = "https://data.alpaca.markets/v2/stocks/bars?" + urllib.parse.urlencode(q | ({"page_token": token} if token else {}))
        try:
            page = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=HEAD), context=TLS))
        except urllib.error.HTTPError as e:
            if e.code == 429:                                                   # free plan: about 200 requests a minute
                time.sleep(30)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):         # network drop: wait and retry
            time.sleep(30)
            continue
        for s, b in (page.get("bars") or {}).items():
            out.setdefault(s, []).extend(b)
        token = page.get("next_page_token")
        if not token:
            return out


def spells():
    """members.csv with FIXES applied: one row per spell, with the symbol and asof date to fetch it with."""
    m = pd.read_csv(os.path.join(DATA, "members.csv"), parse_dates=["start", "end"])
    m = m.assign(symbol=m["ticker"], asof=(m["end"] - pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d").fillna(""))
    m = pd.concat([m[~m["ticker"].isin(FIXES["ticker"])], FIXES])
    return m.sort_values(["ticker", "start"]).reset_index(drop=True)


def clean(b, sp, own_days):
    """Drop no-trade bars and keep only the stretches (split at gaps over 30 days) that overlap the spell;
with own_days (mapping off), only the spell's own days."""
    if not len(b):
        return b
    b = b[b["v"] > 0]
    t = pd.to_datetime(b["t"].str[:10])
    inside = (t >= sp["start"]) & ((t < sp["end"]) if pd.notna(sp["end"]) else True)
    if own_days:
        return b[inside].reset_index(drop=True)
    stretch = (t.diff().dt.days > 30).cumsum()
    return b[inside.groupby(stretch).transform("any")].reset_index(drop=True)


def histories(m, adjustment):
    """Bars for each spell, asked as of its asof date: {spell row: DataFrame}."""
    out = {}
    for asof, g in m.groupby("asof"):
        for i in range(0, len(g), BATCH):
            chunk = g.iloc[i:i + BATCH]
            got = fetch(list(chunk["symbol"].unique()), "2016-01-01", adjustment, asof or None)
            for s in set(chunk["symbol"]) - set(got):
                got |= fetch([s], "2016-01-01", adjustment, asof or None)
            for k, sp in chunk.iterrows():
                b = clean(pd.DataFrame(got.get(sp["symbol"], [])), sp, asof == "-")
                if len(b):
                    out[k] = b
    print(f"{adjustment}: {len(out)} of {len(m)} spells returned data")
    return out


def companies(m, hist):
    """Spells with exactly the same history are one company; company_id = first ticker_first day."""
    fp = {k: hash(tuple(b["t"].str[:10] + b["c"].round(4).astype(str))) for k, b in hist.items()}
    first = {k: b["t"].iloc[0][:10] for k, b in hist.items()}
    m = m.loc[list(hist)].assign(fp=pd.Series(fp), first=pd.Series(first)).sort_values("start")
    m["company_id"] = m.groupby("fp")["ticker"].transform("first") + "_" + m.groupby("fp")["first"].transform("first")
    clash = m.groupby("company_id")["fp"].transform(lambda f: pd.factorize(f)[0])  # same id, different history (rare)
    m.loc[clash > 0, "company_id"] += "_" + (clash[clash > 0] + 1).astype(str)
    return m.drop(columns=["fp", "first"])


def daily(hist, ids):
    """One row per company and day, with the ticker in use that day and in_index."""
    cols = {"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume", "vw": "vwap", "n": "trades"}
    parts = []
    for cid, sp in ids.groupby("company_id"):
        b = hist[sp.index[0]].rename(columns=cols)
        b["date"] = pd.to_datetime(b["t"].str[:10])
        i = np.maximum(np.searchsorted(sp["start"].to_numpy(), b["date"].to_numpy(), side="right") - 1, 0)
        b["ticker"], b["company"] = sp["ticker"].to_numpy()[i], sp["company"].to_numpy()[i]
        b["in_index"] = np.logical_or.reduce([(b["date"] >= s) & ((b["date"] < e) if pd.notna(e) else True) for s, e in zip(sp["start"], sp["end"])])
        parts.append(b.assign(company_id=cid))
    return pd.concat(parts)[["company_id", "ticker", "company", "date", "in_index", *cols.values()]].reset_index(drop=True)


def check(m, ids, d):
    """Per spell: share of NYSE trading days with data, and share of closes equal to what traded under the ticker that day."""
    days = pd.DatetimeIndex(mcal.get_calendar("NYSE").schedule("2016-01-01", pd.Timestamp.today()).index)
    tickers = sorted(m["ticker"].unique())
    traded = {}
    for i in range(0, len(tickers), BATCH):
        traded |= fetch(tickers[i:i + BATCH], "2016-01-01", "raw", "-")
    close = d[d["in_index"]].set_index(["company_id", "date"])["close"]
    rows = []
    for k, sp in m.join(ids["company_id"]).iterrows():
        inside = (days >= sp["start"]) & ((days < sp["end"]) if pd.notna(sp["end"]) else True)
        ours = close.get(sp["company_id"], pd.Series(dtype=float)) if isinstance(sp["company_id"], str) else pd.Series(dtype=float)
        ours = ours[(ours.index >= sp["start"]) & ((ours.index < sp["end"]) if pd.notna(sp["end"]) else True)]
        t = pd.DataFrame(traded.get(sp["ticker"], []))
        t = pd.Series(t["c"].to_numpy(), pd.to_datetime(t["t"].str[:10])) if len(t) else pd.Series(dtype=float)
        both = ours.index.intersection(t.index)
        same = (abs(ours[both] - t[both]) < 0.01).mean() * 100 if len(both) else np.nan
        rows.append({**sp[["ticker", "company", "start", "end", "company_id"]], "expected": inside.sum(), "days": len(ours),
                     "share %": round(100 * len(ours) / max(inside.sum(), 1), 1), "same as traded %": round(same, 1)})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    os.makedirs(DATA, exist_ok=True)
    m = spells()
    for adj, name in [("raw", "daily_raw"), ("all", "daily_adj")]:
        hist = histories(m, adj)
        if adj == "raw":
            ids = companies(m, hist)                                            # company ids from the raw run
        d = daily(hist, ids)
        d.to_parquet(os.path.join(DATA, f"{name}.parquet"), index=False)
        print(f"saved {name}.parquet: {len(d):,} rows, {d['company_id'].nunique()} companies")
        if adj == "raw":
            raw = d
    ids.to_csv(os.path.join(DATA, "companies.csv"), index=False)
    multi = ids.groupby("company_id")["ticker"].agg(lambda t: " -> ".join(t)).loc[lambda x: x.str.contains("->")]
    reused = ids.groupby("ticker")["company_id"].nunique().loc[lambda x: x > 1]
    print("one company, several spells or tickers:", dict(multi))
    print("one ticker, several companies:", list(reused.index))
    cov = check(m, ids, raw)
    cov.to_csv(os.path.join(DATA, "daily_coverage.csv"), index=False)
    bad = cov[(cov["share %"] < 95) | (cov["same as traded %"] < 99)].sort_values("share %")
    print(f"check: {len(cov) - len(bad)} of {len(cov)} spells have at least 95% of trading days and match the traded bars; the rest:")
    print(bad.drop(columns="company_id").to_string(index=False) if len(bad) else "none")
