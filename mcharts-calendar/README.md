# MCharts calendar

A small robot that once a day reads the official release schedules — BLS, BEA, Census, the Federal Reserve,
the ECB, the Bank of England, the Bank of Japan, the Bank of Canada, the SNB, the RBA and the RBNZ — and writes
the dates and times to `docs/calendar.json`. The MCharts platform reads that file. Only dates and times, no figures.

- Runs every day at 04:17 UTC (GitHub Actions, free for public repositories); can be run by hand under Actions.
- If a site changes or is down, the others still update; `manual.json` holds dates checked by hand as a fallback.
- `sources` in the file says which sites were read on the last run.
