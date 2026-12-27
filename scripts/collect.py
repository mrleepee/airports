#!/usr/bin/env python3
"""Collect ALC arrivals/departures from Aena, merge into data/YYYY-MM-DD.json.
Usage: collect.py [--report]   (--report also writes reports/YYYY-MM-DD.md)"""
import json, os, sys, urllib.request, datetime, zoneinfo
URL = "https://www.aena.es/sites/Satellite?pagename=AENA_ConsultarVuelos&airport=ALC&flightType={}"
TZ = zoneinfo.ZoneInfo("Europe/Madrid")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Aena status codes: raw code is always preserved; meanings below are inferred from
# Aena's Spanish codes and are only a convenience label.
LABELS = {"": "No status yet", "SCH": "Scheduled", "FLY": "In flight", "LAN": "Landed", "BOR": "Boarding (raw BOR)",
 "INI": "Check-in/boarding started (raw INI)", "IBK": "Baggage belt open (raw IBK)", "RET": "Delayed (raw RET)",
 "HOR": "Schedule changed (raw HOR)", "ULL": "Final call (raw ULL)", "EMB": "Boarding (raw EMB)",
 "CER": "Gate closed (raw CER)", "CAN": "Cancelled", "DIV": "Diverted", "DEP": "Departed"}
def fetch(t):
    r = urllib.request.Request(URL.format(t), headers={"User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(r, timeout=90))
def main():
    now = datetime.datetime.now(TZ); today = now.strftime("%d/%m/%Y"); iso = now.strftime("%Y-%m-%d")
    path = os.path.join(ROOT, "data", iso + ".json")
    db = json.load(open(path)) if os.path.exists(path) else {"date": iso, "flights": {}, "runs": []}
    run = {"at": now.isoformat(timespec="seconds"), "ok": {}, "err": {}}
    for t, kind in (("L", "arrival"), ("S", "departure")):
        try:
            rows = fetch(t); n = 0
            for x in rows:
                if x["fecha"] != today: continue
                n += 1
                key = f'{kind}|{x["numVuelo"]}|{x["compania"]}|{x["horaProgramada"]}|{x["iataOtro"]}'
                rec = {"date": iso, "type": kind, "flight": f'{x["iataCompania"]}{x["numVuelo"]}',
                  "airline": x.get("nombreCompania"), "other_airport": x.get("iataOtro"), "other_city": x.get("ciudadIataOtro"),
                  "scheduled": x["horaProgramada"], "estimated_date": x.get("fechaEstimada"), "estimated": x.get("horaEstimada"),
                  "status_code": x.get("estado"), "terminal": x.get("terminal"), "aircraft": x.get("tipoAeronave"),
                  "gate": x.get("puertaPrimera"), "belt": x.get("cintaPrimera"), "raw": {k: v for k, v in x.items() if not k.startswith("urlLogo")},
                  "source": URL.format(t), "collected_at": run["at"]}
                old = db["flights"].get(key)
                rec["first_seen"] = old["first_seen"] if old else run["at"]
                db["flights"][key] = rec
            run["ok"][kind] = n
        except Exception as e:
            run["err"][kind] = repr(e)
    db["runs"].append(run)
    json.dump(db, open(path, "w"), indent=1, ensure_ascii=False, sort_keys=True)
    print(json.dumps(run))
    if "--report" in sys.argv: report(db, iso)
def report(db, iso):
    F = list(db["flights"].values())
    def tab(kind):
        rows = sorted((f for f in F if f["type"] == kind), key=lambda f: f["scheduled"])
        o = [f"| Flight | Airline | {'Origin' if kind=='arrival' else 'Destination'} | Scheduled | Estimated/Actual | Status |", "|---|---|---|---|---|---|"]
        for f in rows:
            o.append(f'| {f["flight"]} | {f["airline"]} | {f["other_city"]} ({f["other_airport"]}) | {f["scheduled"][:5]} | {(f["estimated"] or "")[:5]} | {f["status_code"] or "-"} ({LABELS.get(f["status_code"],"unknown code")}) |')
        return rows, "\n".join(o)
    A, at = tab("arrival"); D, dt = tab("departure")
    from collections import Counter
    def tot(kind): return ", ".join(f"{k or 'none'} {v}" for k, v in Counter(f["status_code"] for f in F if f["type"] == kind).most_common()) or "none"
    def mins(hhmm): return int(hhmm[:2]) * 60 + int(hhmm[3:5])
    def delay(f):  # signed minutes vs schedule, wrapping across midnight; None without an estimate
        if not f["estimated"]: return None
        d = (mins(f["estimated"]) - mins(f["scheduled"])) % 1440
        return d - 1440 if d > 720 else d
    delayed = [f for f in F if (delay(f) or 0) >= 15]
    canc = [f for f in F if f["status_code"] in ("CAN",)]
    exc = []
    for f in sorted(F, key=lambda f: (f["type"], f["scheduled"])):
        why = []
        if f["status_code"] == "CAN": why.append("CANCELLED")
        if f["status_code"] == "DIV": why.append("DIVERTED")
        if f["status_code"] in ("RET", "HOR"): why.append(f'status {f["status_code"]}')
        d = delay(f)
        if d is not None and d >= 15: why.append(f"{d} min late")
        if f["status_code"] not in LABELS: why.append("raw status code not mapped; final status unconfirmed")
        if why: exc.append(f'- {f["type"]} {f["flight"]} ({f["other_airport"]}) sched {f["scheduled"][:5]} est {(f["estimated"] or "")[:5]} status {f["status_code"]}: ' + "; ".join(why))
    first_run = db["runs"][0]["at"]; last_run = db["runs"][-1]["at"]
    earliest = min((f["scheduled"][:5] for f in F), default="n/a")
    later = sum(1 for f in F if f["scheduled"][:5] > last_run[11:16])
    completeness = (f"Complete: not confirmed. First run for this date: {first_run}; earliest scheduled flight in the data: {earliest}. "
        "Aena's feed lists flights only from roughly the last hour onward (see README), so flights that landed or departed before the first run's window are not in this dataset. "
        f"Statuses are the latest observation (last run {last_run}); {later} flights scheduled after that time had not operated, so their final status is unconfirmed. "
        "Only the latest observation per flight is stored, so status changes between runs are not kept. Labels are inferred from raw codes; raw codes are preserved.")
    last = db["runs"][-1]["at"]; fails = [r for r in db["runs"] if r["err"]]
    md = f"""# ALC daily report {iso}
## Daily Summary
- Date: {iso}
- Arrivals collected: {len(A)}
- Departures collected: {len(D)}
- Cancellations: {len(canc)}
- Delayed (estimate >= 15 min after schedule, midnight-aware): {len(delayed)}
- Arrival status codes (raw): {tot('arrival')}
- Departure status codes (raw): {tot('departure')}
- Collection runs: {len(db['runs'])} (first {db['runs'][0]['at']}, last {last}); failed runs: {len(fails)}
## Arrivals
{at}
## Departures
{dt}
## Exceptions
""" + ("\n".join(exc) or "- none") + f"""
## Data completeness
{completeness}
"""
    open(os.path.join(ROOT, "reports", iso + ".md"), "w").write(md)
main()
