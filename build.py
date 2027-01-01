import csv, json, os, sys, time, urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from zoneinfo import ZoneInfo

SYD = ZoneInfo("Australia/Sydney"); UTC = timezone.utc
NOW = datetime.now(UTC); DATA = Path("data"); DATA.mkdir(exist_ok=True)
KAYO, TBC = "Kayo", "Broadcaster TBC"
AFL_DEAL = "https://en.wikipedia.org/wiki/2025_AFL_season"
CA_DEAL = "https://india.com.au/cricket/guides/how-to-watch-cricket-in-australia"
F1_SRC = "https://ministryofsport.com/formula-1-and-foxtel-group-secure-multi-year-broadcast-extension-through-2027/"

def get(url, headers={}):
    req = urllib.request.Request(url, headers={"User-Agent": "personal-sport-calendar", **headers})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def ev(uid, sport, title, start, hours, watch=TBC, cost="Unknown", source="None yet"):
    return dict(uid=uid, sport=sport, title=title, start=start.astimezone(UTC).isoformat(),
                hours=hours, watch=watch, cost=cost, source=source, checked=NOW.isoformat())

def iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))

def afl():
    ua = {"User-Agent": "personal-sport-calendar - " + os.environ["CONTACT_EMAIL"]}
    out = []
    for g in get(f"https://api.squiggle.com.au/?q=games;year={NOW.year}", ua)["games"]:
        if not g.get("unixtime"): continue
        e = ev(f"afl-{g['id']}", "AFL", f"{g['hteam'] or 'TBA'} v {g['ateam'] or 'TBA'}",
               datetime.fromtimestamp(g["unixtime"], UTC), 3)
        if not g.get("is_final"):
            e.update(watch=KAYO, cost="Paid", source=AFL_DEAL)
        out.append(e)
    return out

def f1():
    names = {"FirstPractice": "Practice 1", "SecondPractice": "Practice 2", "ThirdPractice": "Practice 3",
             "SprintQualifying": "Sprint Qualifying", "Sprint": "Sprint", "Qualifying": "Qualifying"}
    out = []
    for r in get(f"https://api.jolpi.ca/ergast/f1/{NOW.year}.json")["MRData"]["RaceTable"]["Races"]:
        for key, label in list(names.items()) + [(None, "Race")]:
            s = r if key is None else r.get(key)
            if s and s.get("time"):
                out.append(ev(f"f1-{r['season']}-{r['round']}-{label.replace(' ', '')}", "F1",
                    f"{r['raceName']} {label}", iso(f"{s['date']}T{s['time']}"),
                    2 if label == "Race" else 1, KAYO, "Paid", F1_SRC))
    return out

def nba():
    out, cursor = [], None
    while True:
        q = {"start_date": (NOW - timedelta(3)).date(), "end_date": (NOW + timedelta(45)).date(), "per_page": 100}
        if cursor: q["cursor"] = cursor
        page = get("https://api.balldontlie.io/v1/games?" + urllib.parse.urlencode(q),
                   {"Authorization": os.environ["BALLDONTLIE_KEY"]})
        for g in page["data"]:
            if g.get("datetime"):
                out.append(ev(f"nba-{g['id']}", "NBA",
                    f"{g['visitor_team']['full_name']} at {g['home_team']['full_name']}", iso(g["datetime"]), 2.5))
        cursor = page.get("meta", {}).get("next_cursor")
        if not cursor: return out
        time.sleep(13)  # free tier: 5 requests a minute

def cricket():
    key = os.environ["CRICKET_KEY"]
    def api(path, **q):
        r = get(f"https://api.cricapi.com/v1/{path}?" + urllib.parse.urlencode({"apikey": key, **q}))
        if r.get("status") != "success": raise RuntimeError(r.get("reason", "cricket API error"))
        return r["data"]
    series = {s["id"]: s for term in ("Big Bash", "Australia") for s in api("series", search=term)
              if not any(w in s["name"] for w in ("Women", "Under", "U19", " A "))
              and str(NOW.year) in str(s.get("startDate", "")) + str(s.get("endDate", "")) + s["name"]}
    out = []
    for sid, s in series.items():
        bbl = "Big Bash" in s["name"]
        for m in api("series_info", id=sid)["matchList"]:
            if not bbl and "Australia" not in m.get("teams", []): continue
            if not m.get("dateTimeGMT"): continue
            start = iso(m["dateTimeGMT"] + "+00:00")
            kind = str(m.get("matchType", "")).lower()
            days, hours = (5, 7) if kind == "test" else (1, 8 if kind == "odi" else 3.5)
            home = bbl or "tour of Australia" in s["name"]
            for d in range(days):
                e = ev(f"cr-{m['id']}-{d}", "Cricket", m["name"] + (f" (day {d+1})" if days > 1 else ""),
                       start + timedelta(d), hours)
                if home: e.update(watch=KAYO, cost="Paid", source=CA_DEAL)
                out.append(e)
    return out

def load(name, fetch, failed):
    cache = DATA / f"{name}.json"
    old = json.loads(cache.read_text()) if cache.exists() else []
    try:
        new = fetch()
        if not new and old: raise RuntimeError("source returned nothing")
    except Exception as x:
        failed.append(f"{name}: {type(x).__name__} {x}")
        return old
    merged = {e["uid"]: e for e in old if iso(e["start"]) < NOW - timedelta(2)}
    merged.update({e["uid"]: e for e in new})
    cache.write_text(json.dumps(list(merged.values()), indent=1))
    return list(merged.values())

def manual(events):
    for row in csv.DictReader(open("manual.csv", encoding="utf-8-sig")):
        all_day = len(row["start"]) == 10
        first = date.fromisoformat(row["start"][:10])
        for d in range(int(row["days"] or 1)):
            if all_day:
                start, day = first.isoformat(), first
            else:
                local = datetime.fromisoformat(row["start"]).replace(tzinfo=ZoneInfo(row["tz"]))
                start = (local + timedelta(d)).astimezone(UTC); day = start.astimezone(SYD).date()
            hit = None if all_day else next((e for e in events if e["sport"] == row["sport"]
                  and iso(e["start"]).astimezone(SYD).date() == day and row["match"] in e["title"]), None)
            if not hit:
                hit = dict(uid=f"m-{row['sport']}-{row['match']}-{first}-{d}".replace(" ", ""),
                           sport=row["sport"], hours=float(row["hours"] or 3),
                           title=row["title"] + (f" (day {d+1})" if int(row["days"] or 1) > 1 else ""),
                           start=start if all_day else start.isoformat())
                if all_day: hit["end"] = row["end"]
                events.append(hit)
            hit.update(watch=row["watch"] or TBC, cost=row["cost"] or "Unknown", source=row["source"],
                       checked=row["checked"], status=row["status"])

def esc(s):
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

def fold(line):
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode()) > 74:
            out.append(cur); cur = " "
        cur += ch
    return "\r\n".join(out + [cur])

def ics(events):
    L = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//my sport//EN", "X-WR-CALNAME:My Sport",
         "REFRESH-INTERVAL;VALUE=DURATION:PT4H", "X-PUBLISHED-TTL:PT4H"]
    f = "%Y%m%dT%H%M%SZ"
    for e in sorted(events, key=lambda e: e["start"]):
        title = f"{e['sport']}: {e['title']} | {e['watch']}" + ("" if e["cost"] == "Unknown" else f" ({e['cost']})")
        if e.get("status") == "CANCELLED": title = "CANCELLED " + title
        L += ["BEGIN:VEVENT", f"UID:{e['uid']}@mysport", "DTSTAMP:" + NOW.strftime(f), "SUMMARY:" + esc(title),
              "DESCRIPTION:" + esc(f"Cost: {e['cost']}\nSource: {e['source']}\nLast checked: {e['checked'][:10]}")]
        if "end" in e:
            end = date.fromisoformat(e["end"]) + timedelta(1)
            L += [f"DTSTART;VALUE=DATE:{e['start'].replace('-', '')}", f"DTEND;VALUE=DATE:{end:%Y%m%d}"]
        else:
            s = iso(e["start"])
            L += ["DTSTART:" + s.strftime(f), "DTEND:" + (s + timedelta(hours=e["hours"])).strftime(f)]
        if e.get("status") == "CANCELLED": L.append("STATUS:CANCELLED")
        L.append("END:VEVENT")
    return "\r\n".join(map(fold, L + ["END:VCALENDAR"])) + "\r\n"

if __name__ == "__main__":
    failed, events = [], []
    for name, fn in (("afl", afl), ("f1", f1), ("nba", nba), ("cricket", cricket)):
        events += load(name, fn, failed)
    manual(events)
    Path("public").mkdir(exist_ok=True)
    Path("public/sport.ics").write_bytes(ics(events).encode())
    (DATA / "status.txt").write_text(f"Run {NOW.isoformat()}\n" + "\n".join(failed) + "\n")
    Path("failed.txt").write_text("\n".join(failed))
    print(len(events), "events;", len(failed), "failed sources", failed)
