# sp500-survivorship-free-data

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![last commit](https://img.shields.io/github/last-commit/Ade-omole/sp500-survivorship-free-data)

Python scripts that build a **survivorship-bias-free S&P 500 dataset** from free sources: daily bars since 2016 for every company that was in the index at any time, including those later dropped, acquired or bankrupt, plus 1-minute bars for the most liquid stocks.

Testing a strategy only on today's members leaves out the companies that failed or shrank, and flatters every backtest. These scripts rebuild the index as it was on each day.

**No data is included.** Market data comes from Alpaca, whose terms allow personal use only, so you build your own copy with your own free Alpaca keys.

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env          # add your Alpaca keys (free plan is enough)
python src/members.py         # seconds
python src/download_daily.py  # about 15 minutes
python src/delistings.py      # about a minute
python src/download_minute.py # several hours; an interrupted run continues where it stopped
```

Everything is written to `~/market_data/sp500` (set `MARKET_DATA` in `.env` to change it). Each run overwrites its outputs, so a rerun never duplicates anything.

## Using the data

| File | What |
|---|---|
| `daily_raw.parquet`, `daily_adj.parquet` | Daily bars, raw and split+dividend adjusted, one row per company and day |
| `delistings.csv` | For each company whose data ends early: failure (holders got about nothing) or a takeover or other exit at the last close |
| `minute/{company_id}.parquet` | 1-minute bars, raw, regular hours (9:30–16:00 New York), for the periods each company was in the top 200 by liquidity, plus 3 months before each |

**Columns:** `company_id`, `ticker` (the one in use that day), `company`, `date`, `in_index`, open, high, low, close, volume, vwap, trades.

- **Identify stocks by `company_id`, not ticker.** One company keeps one id through renames (FB → META share `FB_2016-01-04`), and a reused ticker gets two ids (Q: Quintiles, later Qnity).
- **Trade only where `in_index` is true**, so that knowing who joins the index later can't leak in. Earlier days are kept as warm-up for indicators.
- **Raw vs adjusted:** adjusted prices for returns, gaps and volatility (they remove the mechanical moves from splits, dividends and spin-offs); raw prices for real price levels: cost per share, price filters, order sizes.
- **Delistings:** a stock's data stops at its last trade. In a cash takeover that is about the deal price; in a failure (SIVB: about $106 on 9 Mar 2023) holders lost almost everything. A strategy holding overnight should book a **failure** as about −100% the day after the `last date`, and close any other exit at the last close.

```python
import pandas as pd
d = pd.read_parquet("~/market_data/sp500/daily_adj.parquet")
tradable = d[d["in_index"]]           # signals may use all rows, trades only these
```

**Liquidity** (`src/liquidity.py`): rank stocks each day inside the strategy rather than keeping a fixed list, which would use future knowledge (a stock illiquid today may have been liquid in 2018).

```python
import sys; sys.path.insert(0, "src")
from liquidity import liquidity
raw, adj = pd.read_parquet(".../daily_raw.parquet"), pd.read_parquet(".../daily_adj.parquet")
L = liquidity(raw, adj, window=60)    # per row: dollar_volume, amihud, rank (1 = most liquid that day), n
```

- `dollar_volume`: median raw close × volume over the last 60 trading days (the median ignores one-off days such as earnings).
- `rank`: among in-index stocks that day, so "top 150" means the same in 2016 and 2026. It uses that day's volume, so **trade on the previous day's rank**: `L.groupby("company_id")["rank"].shift()`.
- `amihud`: mean |adjusted return| / dollar volume, the price move per dollar traded (Amihud 2002). Its ranking agrees closely with dollar volume.

## How it is built

### Step 1: who was in the index, and when (`members.py`)
- **Source:** [fja05680/sp500](https://github.com/fja05680/sp500), file `S&P 500 Ticker Intervals.csv`: one row per **spell** (a continuous period in the index). A careful reconstruction by an individual, not an official S&P record.
- Keeps every spell overlapping 2016 or later (Alpaca's data starts in 2016). A company that left and rejoined has two spells.
- **Check:** today's members must equal the repo's latest date-by-date list; any difference is printed.

### Step 2: daily bars (`download_daily.py`)
- **The right company for each ticker.** Tickers get renamed (FB → META) and reused (Q was Quintiles, later Qnity). Alpaca's `asof` reads a ticker as it was on a given date and returns that company's whole history, so each spell is asked as of the day before it ends.
- A symbol missing from a batch's answer is asked again alone (two symbols leading to one security come back under one key).
- `FIXES` overrides the few spells where Alpaca's mapping breaks:

| Spell | Why | Override |
|---|---|---|
| IR 2016– | The old Ingersoll-Rand became Trane (TT) in Mar 2020; Gardner Denver then took the name IR | Split in Mar 2020: first part fetched as TT, second as IR |
| FTI 2016–21 | FMC Technologies merged into TechnipFMC in Jan 2017; Alpaca's history starts at the merger | Split in Jan 2017; first part with mapping off |
| AA 2016, DLPH 2016–17 | At a spin-off Alpaca starts a new history, so the old company's days are missing | Mapping off |

- **Cleaning:** removes no-trade bars (Alpaca repeats the last price with zero volume: Signature Bank shows $70 every day for two years after it failed) and splits each history at gaps of more than 30 days, keeping only the stretches that overlap the spell (another security under the same ticker, or new shares after a bankruptcy).
- **One company, one id:** spells returning exactly the same history are one company; its `company_id` is its first ticker and first trading day.
- **Check:** for every spell, the share of NYSE trading days with data, and the share of in-index closes equal to what actually traded under the ticker that day. A mismatch means the wrong company.
- **Result (Dec 2026):** 784 spells, 734 companies, 1.75 million rows. Every spell matches the traded bars, and all have at least 95% of their trading days except POM (its last days before the takeover) and stocks added in the latest month.

### Step 3: failure or takeover (`delistings.py`)
- **Failure** if the last adjusted close is below 20% of the past year's high (bankruptcies trade down to cents first), or a bank halted at a high price (SIVB, SBNY); otherwise **exit at the last close**.
- Alpaca's exit actions (mergers, worthless removals, redemptions) are added where listed: type, acquirer and terms. They miss many older takeovers, which is why the outcome comes from prices.
- **Result (Dec 2026):** 134 companies stopped: 10 failures (SVB, Signature Bank, First Republic, Bed Bath & Beyond, Chesapeake, Diamond Offshore, Endo, Ensco, Frontier, Mallinckrodt) and 124 takeovers and other exits.

### Step 4: 1-minute bars (`download_minute.py`)
- Only for the periods each company ranked in the top 200 by liquidity among index members, each started 3 months earlier for warm-up; a new period begins after more than 3 months out. 200 rather than fewer, so cutoffs (top 50, 100, 150, 200) can be tested on the same data.
- Each company is fetched with the symbol and `asof` of its first spell, so renames are followed (FB → META in one file). Each company is saved as soon as it is done; existing files are skipped.
- **Result (Dec 2026):** 454 companies, 964 periods, 234.5 million bars, 6.4 GB.

## Outputs of each step

| Script | Writes |
|---|---|
| `members.py` | `members.csv` (ticker, company, start, end; empty end = current member) |
| `download_daily.py` | `daily_raw.parquet`, `daily_adj.parquet`, `companies.csv` (each spell's `company_id` and how it was fetched), `daily_coverage.csv` (the check per spell) |
| `delistings.py` | `delistings.csv` |
| `download_minute.py` | `minute/{company_id}.parquet`, `minute_periods.csv` |

## Reference
Amihud, Y. (2002). Illiquidity and stock returns: cross-section and time-series effects. *Journal of Financial Markets*, 5(1), 31–56.

## Licence
Code: MIT. Membership data: see the [fja05680/sp500](https://github.com/fja05680/sp500) repository. Market data: Alpaca's terms of use.
