"""Point-in-time liquidity in a daily stock panel, using only each day and the days before it."""
import pandas as pd


def liquidity(raw, adj, window=60, tradable="in_index"):
    """Per row: dollar_volume (median close × volume over `window` days), rank among `tradable` stocks that day
(1 = most liquid) with n ranked, and amihud (mean |return| / dollar volume)."""
    dv = raw["close"] * raw["volume"]
    ret = adj["close"].groupby(raw["company_id"]).pct_change().abs()
    roll = lambda x, f: x.groupby(raw["company_id"]).transform(lambda s: getattr(s.rolling(window, min_periods=window), f)())
    out = raw[["company_id", "date"]].assign(dollar_volume=roll(dv, "median"), amihud=roll(ret / dv, "mean"))
    ranked = out["dollar_volume"].where(raw[tradable]) if tradable else out["dollar_volume"]
    out["rank"] = ranked.groupby(out["date"]).rank(ascending=False, method="first")
    out["n"] = ranked.groupby(out["date"]).transform("count")                   # tradable stocks ranked that day
    return out
