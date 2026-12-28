"""Step 1: S&P 500 membership spells since 2016 (GitHub fja05680/sp500), including companies that later left.
Writes members.csv. Run: python src/members.py"""
import io
import os
import ssl
import urllib.parse
import urllib.request

import certifi
import pandas as pd

OUT = os.path.expanduser(os.environ.get("MARKET_DATA", "~/market_data/sp500"))
START = "2016-01-01"
RAW = "https://raw.githubusercontent.com/fja05680/sp500/master/"
TLS = ssl.create_default_context(cafile=certifi.where())               # python.org Python on macOS has no certificates of its own


def members():
    """Membership spells since START (ticker, company, start, end; empty end = current), checked against the latest components list."""
    get = lambda name: pd.read_csv(io.BytesIO(urllib.request.urlopen(RAW + urllib.parse.quote(name), context=TLS).read()))
    d = get("S&P 500 Ticker Intervals.csv").rename(columns={"start_date": "start", "end_date": "end"})
    d["start"], d["end"] = pd.to_datetime(d["start"]), pd.to_datetime(d["end"])
    d = d[d["end"].isna() | (d["end"] >= START)].assign(start=lambda x: x["start"].clip(lower=pd.Timestamp(START)))
    comp = get("S&P 500 Historical Components.csv")
    last = set(comp.sort_values("date")["tickers"].iloc[-1].split(","))
    print(f"{d['ticker'].nunique()} tickers ({len(d)} spells) since {START}; current: {d['end'].isna().sum()} in intervals, "
          f"{len(last)} in the latest components list ({comp['date'].max()}), differing: {sorted(last ^ set(d.loc[d['end'].isna(), 'ticker']))}")
    return d.sort_values(["ticker", "start"]).reset_index(drop=True)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    members().to_csv(os.path.join(OUT, "members.csv"), index=False)
