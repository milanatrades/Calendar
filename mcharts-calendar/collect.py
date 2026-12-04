#!/usr/bin/env python3
"""MCharts economic calendar robot.

Once a day it reads the official release schedules (US statistics agencies and central banks),
and writes docs/calendar.json, which the MCharts platform reads.  Only dates and times are taken,
no figures.  Standard library only.  Each source is read separately: if one site changes or is
down, the others still update, and the app keeps its built-in schedule for what is missing.
"""
import html, json, re, sys, time, urllib.request
from datetime import datetime, date, timezone
from zoneinfo import ZoneInfo

UA = "Mozilla/5.0 (compatible; MChartsCalendarBot/1.0; +https://github.com)"
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                          "august", "september", "october", "november", "december"])}
MON_ABBR = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "aug": 8,
            "sept": 9, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
TZ = {"NY": ZoneInfo("America/New_York"), "FRA": ZoneInfo("Europe/Berlin"), "LON": ZoneInfo("Europe/London"),
      "TOK": ZoneInfo("Asia/Tokyo"), "ZRH": ZoneInfo("Europe/Zurich"), "SYD": ZoneInfo("Australia/Sydney"),
      "AKL": ZoneInfo("Pacific/Auckland")}
MONTH_RE = r"(January|February|March|April|May|June|July|August|September|October|November|December)"


def get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,text/calendar,*/*"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # network hiccup: wait and try again
            last = e
            time.sleep(3 * (i + 1))
    raise last


def text_of(page):
    """HTML to plain text: tags become spaces, entities decoded, whitespace collapsed."""
    page = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", page)
    page = re.sub(r"(?s)<[^>]+>", " ", page)
    page = html.unescape(page).replace("–", "-").replace("—", "-").replace("\xa0", " ")
    return re.sub(r"\s+", " ", page)


def ev(kind, d, hm, tz, **extra):
    h, m = map(int, hm.split(":"))
    t = datetime(d.year, d.month, d.day, h, m, tzinfo=TZ[tz])
    e = {"k": kind, "d": d.isoformat(), "hm": hm, "t": int(t.timestamp() * 1000)}
    e.update(extra)
    return e


# ───────────── iCalendar feeds (BLS, BEA) ─────────────
def ics_events(raw):
    raw = re.sub(r"\r?\n[ \t]", "", raw)  # unfold long lines
    out = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", raw, re.S):
        summ = re.search(r"^SUMMARY[^:]*:(.*)$", block, re.M)
        st = re.search(r"^DTSTART([^:]*):(\d{8})(?:T(\d{4,6})(Z)?)?", block, re.M)
        if not (summ and st):
            continue
        s = summ.group(1).replace("\\,", ",").replace("\\;", ";").strip()
        d = datetime.strptime(st.group(2), "%Y%m%d").date()
        hm = None
        if st.group(3):
            hh, mm = int(st.group(3)[:2]), int(st.group(3)[2:4])
            if st.group(4):  # UTC time: convert to New York
                local = datetime(d.year, d.month, d.day, hh, mm, tzinfo=timezone.utc).astimezone(TZ["NY"])
                d, hh, mm = local.date(), local.hour, local.minute
            hm = f"{hh:02d}:{mm:02d}"
        out.append((s, d, hm))
    return out


def bls():
    rules = [("nfp", r"^Employment Situation\b", "08:30"), ("cpi", r"^Consumer Price Index\b", "08:30"),
             ("ppi", r"^Producer Price Index\b", "08:30"), ("jolts", r"^Job Openings and Labor Turnover Survey\b", "10:00"),
             ("eci", r"^Employment Cost Index\b", "08:30")]
    res = []
    for s, d, hm in ics_events(get("https://www.bls.gov/schedule/news_release/bls.ics")):
        for k, rx, dflt in rules:
            if re.search(rx, s, re.I):
                res.append(ev(k, d, hm or dflt, "NY"))
                break
    return res


def bea():
    res = []
    for s, d, hm in ics_events(get("https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics")):
        low = s.lower()
        if re.search(r"\bgdp\b|gross domestic product", low) and not re.search(r"state|county|industr|metro|territor|puerto", low):
            k = "gdp_a" if "advance" in low else "gdp_s" if "second" in low else "gdp_t" if "third" in low else None
            if k:
                res.append(ev(k, d, hm or "08:30", "NY"))
        elif low.startswith("personal income and outlays"):
            res.append(ev("pce", d, hm or "08:30", "NY"))
        elif re.match(r"u\.s\. international trade in goods and services", low) and "annual" not in low:
            res.append(ev("trade", d, hm or "08:30", "NY"))
    return res


# ───────────── Census (HTML list view) ─────────────
def census():
    t = text_of(get("https://www.census.gov/economic-indicators/calendar-listview.html"))
    rules = [("retail", r"Advance Monthly Sales for Retail and Food Services"),
             ("durable", r"Advance Report on Durable Goods"),
             ("housing", r"New Residential Construction")]
    res = []
    for k, name in rules:
        for m in re.finditer(name + r"[^.]{0,200}?" + MONTH_RE + r" (\d{1,2}), (\d{4})\s*(\d{1,2}):(\d{2}) ?([AP]M)", t):
            mo, dd, yy = MONTHS[m.group(1).lower()], int(m.group(2)), int(m.group(3))
            hh = int(m.group(4)) % 12 + (12 if m.group(6) == "PM" else 0)
            res.append(ev(k, date(yy, mo, dd), f"{hh:02d}:{m.group(5)}", "NY"))
    return res


# ───────────── central banks ─────────────
def fomc():
    t = text_of(get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"))
    res = []
    parts = re.split(r"(\d{4}) FOMC Meetings", t)
    for i in range(1, len(parts) - 1, 2):
        year, body = int(parts[i]), parts[i + 1]
        for m in re.finditer(MONTH_RE + r"(?:/" + MONTH_RE + r")?\s+(\d{1,2})-(\d{1,2})(\*?)(?!\s*,\s*\d{4})", body):
            mo = MONTHS[(m.group(2) or m.group(1)).lower()]
            res.append(ev("fomc", date(year, mo, int(m.group(4))), "14:00", "NY", sep=bool(m.group(5))))
    return res


def ecb():
    t = text_of(get("https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"))
    res = []
    for m in re.finditer(r"(\d{2})/(\d{2})/(\d{4})\s+Governing Council of the ECB: monetary policy meeting[^()]{0,60}\(Day 2\)", t):
        res.append(ev("ecb", date(int(m.group(3)), int(m.group(2)), int(m.group(1))), "14:15", "FRA"))
    return res


def boe():
    t = text_of(get("https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates"))
    res = []
    parts = re.split(r"(\d{4}) (?:confirmed|provisional) dates", t)
    for i in range(1, len(parts) - 1, 2):
        year, body = int(parts[i]), parts[i + 1][:3000]
        for m in re.finditer(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday) (\d{1,2}) " + MONTH_RE, body):
            res.append(ev("boe", date(year, MONTHS[m.group(2).lower()], int(m.group(1))), "12:00", "LON"))
    return res


def boj():
    t = text_of(get("https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm"))
    res = []
    parts = re.split(r"Table\s*:\s*(\d{4})", t)
    ab = r"(Jan|Feb|Mar|Apr|May|June|Jun|July|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?"
    for i in range(1, len(parts) - 1, 2):
        year, body = int(parts[i]), parts[i + 1][:6000]
        for m in re.finditer(ab + r"\s+(\d{1,2})\s*\([A-Za-z]+\.?\),\s*(?:" + ab + r"\s+)?(\d{1,2})\s*\([A-Za-z]+\.?\)", body):
            mo = MON_ABBR[(m.group(3) or m.group(1)).lower()]
            # BoJ has no fixed time: the statement usually comes around midday Tokyo time
            res.append(ev("boj", date(year, mo, int(m.group(4))), "12:00", "TOK", approx=True))
    return res


def boc():
    t = text_of(get("https://www.bankofcanada.ca/press/upcoming-events/"))
    res = []
    for m in re.finditer(MONTH_RE + r" (\d{1,2}), (\d{4})\s+Interest Rate Announcement", t):
        res.append(ev("boc", date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))), "09:45", "NY"))
    return res


def snb():
    res = []
    for url in ("https://www.snb.ch/en/ifor/media/id/media_events", "https://www.snb.ch/en/ifor/media/id/media_events?dsrp_8bc92701.page=1"):
        t = text_of(get(url))
        for m in re.finditer(r"Monetary policy assessment of (\d{1,2}) " + MONTH_RE + r" (\d{4})", t):
            res.append(ev("snb", date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1))), "09:30", "ZRH"))
    return res


def rba():
    t = text_of(get("https://www.rba.gov.au/schedules-events/board-meeting-schedules.html"))
    res = []
    parts = re.split(r"Board meeting schedule (\d{4})", t)
    for i in range(1, len(parts) - 1, 2):
        year, body = int(parts[i]), parts[i + 1]
        mp = re.search(r"Monetary Policy Board(.*?)(?:Payments System Board|Board meeting schedule|$)", body)
        if not mp:
            continue
        for m in re.finditer(r"(\d{1,2})(?: " + MONTH_RE + r")?\s*-\s*(\d{1,2}) " + MONTH_RE, mp.group(1)):
            res.append(ev("rba", date(year, MONTHS[m.group(4).lower()], int(m.group(3))), "14:30", "SYD"))
    return res


def rbnz():
    t = text_of(get("https://www.rbnz.govt.nz/news-and-events/how-we-release-information/ocr-decision-dates-and-financial-stability-report-dates-to-feb-2028"))
    res = []
    body = t.split("Financial Stability Report dates")[0]
    year = None
    for m in re.finditer(r"\b(20\d\d)\b|(\d{1,2}) " + MONTH_RE + r"\s+Monetary Policy (?:Review|Statement)", body):
        if m.group(1):
            year = int(m.group(1))
        elif year:
            res.append(ev("rbnz", date(year, MONTHS[m.group(3).lower()], int(m.group(2))), "14:00", "AKL"))
    return res


SOURCES = {"BLS": bls, "BEA": bea, "Census": census, "FOMC": fomc, "ECB": ecb, "BoE": boe, "BoJ": boj,
           "BoC": boc, "SNB": snb, "RBA": rba, "RBNZ": rbnz}
# how many dates a working source gives at least: fewer means the page changed and we do not trust it
MIN_N = {"BLS": 10, "BEA": 3, "Census": 3, "FOMC": 6, "ECB": 6, "BoE": 6, "BoJ": 6, "BoC": 1, "SNB": 2, "RBA": 6, "RBNZ": 4}


def main():
    now = datetime.now(timezone.utc)
    lo = int((now.timestamp() - 40 * 86400) * 1000)  # keep the last 40 days and everything ahead
    events, report = [], {}
    for name, fn in SOURCES.items():
        try:
            got = [e for e in fn() if e["t"] >= lo]
            if len(got) < MIN_N[name] and name not in ("BoC",):
                raise ValueError(f"only {len(got)} dates found")
            events += got
            report[name] = {"ok": True, "n": len(got)}
        except Exception as e:
            report[name] = {"ok": False, "err": str(e)[:200]}
        print(f"{name:7s} {report[name]}", flush=True)

    # manual.json: dates checked by hand on the official sites, used where a robot source failed
    try:
        manual = json.load(open("manual.json"))
        have = {e["k"] for e in events}
        for k, row in manual.get("dates", {}).items():
            if k in have:
                continue
            hm, tz = row["hm"], row["tz"]
            for d in row["d"]:
                e = ev(k, date.fromisoformat(d.rstrip("*")), hm, tz, manual=True)
                if d.endswith("*"):
                    e["sep"] = True
                if e["t"] >= lo:
                    events.append(e)
    except FileNotFoundError:
        pass

    # one entry per kind and day
    seen, uniq = set(), []
    for e in sorted(events, key=lambda e: (e["t"], e["k"])):
        key = (e["k"], e["d"])
        if key not in seen:
            seen.add(key)
            uniq.append(e)
    out = {"v": 1, "updated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "sources": report,
           "kinds": sorted({e["k"] for e in uniq}), "events": uniq}
    with open("docs/calendar.json", "w") as f:
        json.dump(out, f, separators=(",", ":"))
    ok = sum(1 for r in report.values() if r["ok"])
    print(f"{len(uniq)} dates, {ok}/{len(report)} sources read")
    # fail the run (GitHub then e-mails the owner) only when nothing at all could be read
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
