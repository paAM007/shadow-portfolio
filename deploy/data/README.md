# Data folder

Mounted read-only at `/data` in the API and worker containers (`SHADOWPF_DATA_PATH` moves it).
Put here what the free exchange files do not carry. Every file is optional except where noted.

```
prices/YYYY-MM-DD.csv        instrument_id,close,volume[,vwap]          (files adapter only: the day's prices)
indices.csv                  index,date,level                           e.g. NIFTY500_TRI, TREPS_RATE
fx.csv                       currency,date,rate                         INR per unit, for overseas holdings
corporate_actions.csv        instrument_id,kind,ex_date,value[,pay_date,note]
real_fund.csv                scheme_id,date,aum,subscriptions,sip,redemptions,nav_<plan>...[,share_<plan>...]
```

Amounts are in rupees. See docs/data.md for each column.
