# Market and fund data

The platform needs four kinds of data every trading day:

- prices
- index levels, including the benchmark's total-return index
- the real fund's NAV and flows
- for some holdings, valuations, FX rates and corporate actions

It also needs a one-off instrument master and monthly portfolio disclosures.

## Sources

| Data | Free source (built in) | Otherwise |
|---|---|---|
| Equity, ETF, REIT and InvIT closes and volumes | NSE cash-market bhavcopy (UDiFF) | Files or a vendor plug-in |
| Futures and options settlement prices | NSE F&O bhavcopy (UDiFF) | Files or a vendor plug-in |
| Price indices (Nifty 50, Nifty 500 and others) | NSE index close file | Files |
| **Total-return indices (the benchmark)** | Not in NSE's daily files | `indices.csv`, from NSE Indices or your vendor |
| Real fund NAV per plan | AMFI `NAVAll.txt` | `real_fund.csv` |
| **Real fund AUM and daily flows** | Not published daily | `real_fund.csv`, from your registrar (CAMS or KFintech) |
| Bonds, T-bills, CP, CD | Not free | `prices/`, from the AMFI-appointed valuation agencies (CRISIL, ICRA) via your vendor |
| TREPS rate | Not in NSE files | `indices.csv` as `TREPS_RATE` (in percent), or the scheme default |
| FX for overseas holdings | Not in NSE files | `fx.csv` (INR per unit) |
| Corporate actions | Not in a usable form | `corporate_actions.csv` |
| Sector, market-cap category, issuer, group, rating | Not in exchange files | The instrument master |

Select the primary source with `SHADOWPF_MARKET_DATA_ADAPTER`:

- `nse_eod` uses the free NSE files and AMFI.
- `files` reads only the data folder, for offline or air-gapped use.
- Any other name loads an installed vendor plug-in.

Whatever the primary source, the data folder is merged into each day. Index and FX levels in the folder take precedence. Prices in the folder fill instruments the primary source lacks, which is how bond valuations arrive.

The NSE parsers read columns by name and fail loudly if a required column disappears, so a format change is caught on the first day rather than producing wrong numbers silently.

> **Not yet live-tested.** The NSE and AMFI parsers are written against the published layouts (UDiFF bhavcopies, `ind_close_all`, `NAVAll.txt`) and tested on fixtures. Run them against a few live days before a programme starts.

## The data folder

The folder is `deploy/data` in Docker, mounted at `/data`, or `SHADOWPF_DATA_DIR`. Every file is optional; use only what you need. Amounts are in rupees and dates are ISO (`2026-12-18`).

### `prices/YYYY-MM-DD.csv`

```
instrument_id,close,volume[,vwap]
```

This is one day's prices. With the `files` adapter it is the whole market. With another adapter it adds vendor valuations, for example of bonds and money market instruments. For bonds and money market instruments, give the clean price per 100 of face value; the platform adds accrued interest.

### `indices.csv`

```
index,date,level
NIFTY500_TRI,2026-12-18,36012.55
TREPS_RATE,2026-12-18,6.42
```

Index ids are the index name in capitals with spaces removed. For example, "Nifty 500 TRI" becomes `NIFTY500_TRI`, which must match `benchmark` in the scheme file.

### `fx.csv`

```
currency,date,rate          # INR per unit of currency
USD,2026-12-18,84.10
```

### `corporate_actions.csv`

```
instrument_id,kind,ex_date,value[,pay_date,note]
INE000A01001,dividend,2026-12-18,5.00,2027-01-10,Interim dividend
INE000B01002,split,2026-12-20,5            # 5 new shares for each 1
```

`kind` is one of the following, and `value` means something different for each:

| kind | value |
|---|---|
| `dividend` | Rupees per share |
| `distribution` | Rupees per unit, for REITs and InvITs |
| `split` | New shares for each old share |
| `bonus` | Bonus shares for each share held |

### `real_fund.csv`

```
scheme_id,date,aum,subscriptions,sip,redemptions,nav_direct,nav_regular[,share_direct,share_regular]
example-flexi-cap,2027-04-01,295000000000,1500000000,900000000,600000000,63.5116,58.3939
```

This is the real scheme's published day. The columns are:

- `aum` is needed on the first day only. After that it rolls forward from flows and the change in NAV, unless you supply it.
- `subscriptions`, `sip` and `redemptions` are the day's flows in rupees, from your registrar.
- `nav_<plan>` gives one column per plan in the scheme file.
- `share_<plan>` is optional and splits the day's flows across plans. Without it, the scheme file's `plan_share` is used.

If a day has no row and the scheme file lists `amfi_codes`, the NAV is read from AMFI and the day's flows are taken as zero.

## Instrument master

Load it with `shadowpf load-instruments FILE` (CSV or JSON). Classification here takes priority over anything an exchange file says. The columns are listed below; see [examples/instruments.example.csv](examples/instruments.example.csv).

| Column | Meaning |
|---|---|
| `id` | ISIN, or the platform's id for derivatives |
| `symbol`, `name` | Exchange symbol and name |
| `asset_class` | One of `equity`, `overseas_equity`, `reit`, `invit`, `gsec`, `sdl`, `corporate_bond`, `tbill`, `cp`, `cd`, `treps`, `index_future`, `stock_future`, `index_option`, `stock_option` |
| `sector`, `industry` | Your sector classification, used by the sector limit and attribution |
| `market_cap` | `large`, `mid` or `small`, from AMFI's half-yearly list |
| `issuer`, `group`, `rating` | Used by the issuer, group and rated-debt limits |
| `currency` | Defaults to INR |
| `listed` | Defaults to true |
| `face_value`, `coupon_rate`, `coupon_frequency`, `day_count`, `issue_date`, `maturity` | Debt terms. `coupon_rate` is a fraction (0.071); `day_count` is `30/360` (G-secs) or `ACT/365` |
| `underlying`, `lot_size`, `expiry`, `strike`, `option_type` | Derivatives terms. `option_type` is `call` or `put` |
| `indices` | Index memberships, separated by `\|` or `;` |

New listings that arrive from exchange files are created with these fields empty. Classify them in the next master load.

## Portfolio disclosures

`shadowpf load-holdings SCHEME DATE FILE [--aum RUPEES]` loads the real fund's holdings as of a date. The file is a CSV with `instrument_id,quantity,market_value`. For equities and units, quantity is the number held. For bonds and money market instruments, it is the face value in rupees. Load each monthly disclosure. It sets the starting book of a programme that copies the fund. If the programme allows participants to see holdings, it is also what they see.
