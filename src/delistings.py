"""Step 3: for each company whose data stops early, failure (holders got about nothing) or exit at the last close (takeovers).
Writes delistings.csv. Run: python src/delistings.py"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

from download_daily import BATCH, DATA, HEAD, TLS

EXITS = ["cash_mergers", "stock_mergers", "stock_and_cash_mergers", "worthless_removals", "redemptions"]
HALTED = ["SIVB", "SBNY"]                       # bank failures (Mar 2023): trading stopped at a high price, holders got ~0


def actions(symbols):
    """Alpaca exit actions (mergers, worthless removals, redemptions) since 2016: one row per action, with symbol and date."""
    rows = []
    for i in range(0, len(symbols), BATCH):
        q = {"symbols": ",".join(symbols[i:i + BATCH]), "start": "2016-01-01",
             "end": pd.Timestamp.today().strftime("%Y-%m-%d"), "limit": 1000,
             "types": ",".join(t[:-1] for t in EXITS)}
        token = None
        while True:
            url = "https://data.alpaca.markets/v1/corporate-actions?" + urllib.parse.urlencode(q | ({"page_token": token} if token else {}))
            try:
                page = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=HEAD), context=TLS))
            except urllib.error.HTTPError as e:
                if e.code == 429:                                               # rate limit: wait and retry
                    time.sleep(30)
                    continue
                raise
            rows += [r | {"type": t} for t, recs in (page.get("corporate_actions") or {}).items() for r in recs]
            token = page.get("next_page_token")
            if not token:
                break
    a = pd.DataFrame(rows)
    first = lambda cols: a[[c for c in cols if c in a]].bfill(axis=1).iloc[:, 0]
    a["symbol"] = first(["symbol", "acquiree_symbol"])
    a["date"] = pd.to_datetime(first(["effective_date", "process_date"]))
    return a.drop_duplicates(subset=[c for c in a if c != "id"] if "id" in a else None).reset_index(drop=True)


def delistings(a, d):
    """Last ticker, date and close of each company that stops early; failure if a halted bank or the last close is below
20% of the past year's high, else exit at the last close; plus the first matching Alpaca exit action."""
    d = d.assign(high=d.groupby("company_id")["adj"].transform(lambda c: c.rolling(250, min_periods=1).max()))
    last = d.groupby("company_id").tail(1)
    last = last[last["date"] < d["date"].max()]
    fail = last["ticker"].isin(HALTED) | (last["adj"] < 0.2 * last["high"])
    last = last.assign(outcome=fail.map({True: "failure", False: "exit at last close"}))[
        ["company_id", "ticker", "company", "date", "close", "outcome"]]
    ex = a.sort_values("date")
    fields = [c for c in ["acquirer_symbol", "rate", "acquirer_rate", "acquiree_rate"] if c in ex]
    rows = []
    for _, r in last.iterrows():
        e = ex[(ex["symbol"] == r["ticker"]) & ex["date"].between(r["date"] - pd.Timedelta(days=10), r["date"] + pd.Timedelta(days=365))].head(1)
        rows.append({**r, "exit": e["type"].iloc[0] if len(e) else "none found",
                     "exit date": e["date"].iloc[0] if len(e) else pd.NaT, **{f: e[f].iloc[0] if len(e) else None for f in fields}})
    return pd.DataFrame(rows).rename(columns={"date": "last date", "close": "last close"})


if __name__ == "__main__":
    raw = pd.read_parquet(os.path.join(DATA, "daily_raw.parquet"), columns=["company_id", "ticker", "company", "date", "close"])
    raw["adj"] = pd.read_parquet(os.path.join(DATA, "daily_adj.parquet"), columns=["close"])["close"].to_numpy()
    a = actions(sorted(pd.read_csv(os.path.join(DATA, "members.csv"))["ticker"].unique()))
    print(f"{len(a)} exit actions from Alpaca:", a["type"].value_counts().to_dict())
    dl = delistings(a, raw)
    dl.to_csv(os.path.join(DATA, "delistings.csv"), index=False)
    print(f"{len(dl)} companies stop before the last day:", dl["outcome"].value_counts().to_dict(),
          "| exit listed by Alpaca:", (dl["exit"] != "none found").sum())
    print(dl[dl["outcome"] == "failure"][["company_id", "company", "last date", "last close", "exit"]].to_string(index=False))
