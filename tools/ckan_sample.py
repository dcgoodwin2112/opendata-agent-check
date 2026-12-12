#!/usr/bin/env python3
"""Load a sample catalogue into the local CKAN (docs/local-ckan.md): eight datasets of an invented city, each
with a CSV file uploaded to the portal and the same rows in the datastore, most with a data dictionary.

    python3 tools/ckan_sample.py TOKEN_FILE CA_FILE [--replace]

The data is generated here, from a fixed seed: nothing is downloaded and none of it describes a real place.
Loopback only. `--replace` first purges every dataset of the `city` organisation (the seed's and this
script's), so the catalogue holds this sample and nothing else.
"""

import csv
import datetime
import io
import json
import random
import ssl
import sys
import urllib.error
import urllib.request
import uuid

BASE = "https://localhost:8443/api/3/action/"
ORG = "city"
WARDS = ["North", "Riverside", "Old Town", "Eastgate", "Hillcrest", "Southbank"]


def client(token, ca_file):
    context = ssl.create_default_context(cafile=ca_file)

    def call(action, files=None, **data):
        headers = {"Authorization": token}
        if files:
            boundary = uuid.uuid4().hex
            parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
                     for name, value in data.items()]
            parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                      f"Content-Type: {media}\r\n\r\n".encode() + body + b"\r\n" for name, (filename, media, body) in files.items()]
            body = b"".join(parts) + f"--{boundary}--\r\n".encode()
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        else:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(BASE + action, data=body, headers=headers)
        try:
            with urllib.request.urlopen(request, context=context, timeout=60) as response:
                return json.load(response)["result"]
        except urllib.error.HTTPError as error:
            raise SystemExit(f"{action}: {error.code} {error.read()[:300]!r}")

    return call


def no_pusher(call):
    """Stop where CKAN loads uploaded files into the datastore itself: its rows would be added to the loader's."""
    loads = {"datapusher", "xloader"} & set(call("status_show")["extensions"])
    if loads:
        raise SystemExit(f"the CKAN plugin {', '.join(sorted(loads))} is on: it would put each uploaded file's rows in the "
                         "datastore a second time. Take it out of CKAN__PLUGINS in .env and run `docker compose up -d`")


def days(rng, start, end):
    first = datetime.date.fromisoformat(start)
    return (first + datetime.timedelta(days=rng.randrange((datetime.date.fromisoformat(end) - first).days + 1))).isoformat()


def permits(rng):
    kinds = ["New construction", "Addition", "Alteration", "Demolition", "Electrical", "Plumbing", "Roofing"]
    return [{"permit_number": f"BP-2025-{n:05d}", "issued_date": days(rng, "2025-01-02", "2025-12-30"),
             "permit_type": rng.choice(kinds), "ward": rng.choice(WARDS), "valuation_usd": rng.randrange(2, 900) * 500,
             "status": rng.choices(["Issued", "Finaled", "Expired"], [5, 4, 1])[0]} for n in range(1, 421)]


def requests_311(rng):
    kinds = ["Pothole", "Streetlight out", "Missed collection", "Graffiti", "Illegal dumping", "Noise", "Tree down"]
    rows = []
    for n in range(1, 641):
        opened = days(rng, "2025-01-01", "2025-12-20")
        open_days = rng.choice([0, 1, 1, 2, 3, 5, 8, 13, 21])
        closed = rng.random() < 0.9
        rows.append({"request_id": f"SR-{250000 + n}", "opened_date": opened, "category": rng.choice(kinds), "ward": rng.choice(WARDS),
                     "status": "Closed" if closed else "Open",
                     "closed_date": (datetime.date.fromisoformat(opened) + datetime.timedelta(days=open_days)).isoformat() if closed else None,
                     "days_open": open_days if closed else None})
    return rows


def air(rng):
    stations = ["Riverside Park", "Old Town Hall", "Eastgate School", "Hillcrest Reservoir"]
    rows = []
    for offset in range(0, 364, 3):
        day = (datetime.date(2025, 1, 1) + datetime.timedelta(days=offset)).isoformat()
        for station in stations:
            pm25 = round(max(1.0, rng.gauss(9, 4)), 1)
            rows.append({"reading_date": day, "station": station, "pm25_ug_m3": pm25, "ozone_ppb": rng.randrange(12, 58),
                         "aqi": int(pm25 * 4.2) + rng.randrange(0, 6)})
    return rows


def budget(rng):
    departments = ["Police", "Fire", "Public Works", "Parks and Recreation", "Library", "Planning", "Transit", "Water", "Finance", "City Clerk"]
    kinds = ["Personnel", "Operations", "Capital"]
    return [{"fiscal_year": year, "department": department, "fund": "Enterprise" if department in ("Transit", "Water") else "General",
             "category": kind, "adopted_usd": rng.randrange(40, 4000) * 10000}
            for year in (2023, 2024, 2025, 2026) for department in departments for kind in kinds]


def parks(rng):
    names = ["Heron", "Mill Race", "Founders", "Cedar", "Quarry", "Lantern", "Orchard", "Ferry", "Meadow", "Signal", "Willow", "Granite"]
    kinds = ["Park", "Green", "Playground", "Commons"]
    return [{"park_id": f"P{n:03d}", "name": f"{names[n % len(names)]} {kinds[n % len(kinds)]}", "ward": WARDS[n % len(WARDS)],
             "acres": round(rng.uniform(0.4, 62), 1), "has_playground": rng.random() < 0.6, "has_restrooms": rng.random() < 0.45,
             "latitude": round(44.95 + rng.uniform(-0.06, 0.06), 5), "longitude": round(-93.1 + rng.uniform(-0.08, 0.08), 5)}
            for n in range(1, 49)]


def transit(rng):
    routes = [("1", "Bus"), ("4", "Bus"), ("9", "Bus"), ("14", "Bus"), ("22", "Bus"), ("61", "Bus"), ("Green", "Light rail"), ("Blue", "Light rail")]
    return [{"month": f"{year}-{month:02d}", "route": route, "mode": mode,
             "boardings": int((90000 if mode == "Light rail" else 18000) * rng.uniform(0.7, 1.3)),
             "on_time_percent": round(rng.uniform(78, 96), 1)}
            for year in (2023, 2024, 2025) for month in range(1, 13) for route, mode in routes]


def inspections(rng):
    first = ["Blue Door", "Corner", "Harbor", "Lucky", "Old Mill", "Sunrise", "Three Bridges", "Union", "Copper Kettle", "Night Owl"]
    second = ["Cafe", "Diner", "Bakery", "Grill", "Noodle House", "Taqueria", "Deli", "Pizzeria"]
    rows = []
    for n in range(1, 521):
        score = min(100, max(52, int(rng.gauss(88, 8))))
        rows.append({"inspection_id": f"FI-{n:06d}", "inspection_date": days(rng, "2025-01-06", "2025-12-19"),
                     "establishment": f"{rng.choice(first)} {rng.choice(second)}", "ward": rng.choice(WARDS), "score": score,
                     "grade": "A" if score >= 90 else "B" if score >= 80 else "C", "critical_violations": max(0, (100 - score) // 9 - rng.randrange(0, 2))})
    return rows


def trees(rng):
    species = ["Honeylocust", "Red maple", "Bur oak", "American elm", "Littleleaf linden", "Hackberry", "Ginkgo", "Kentucky coffeetree"]
    return [{"tree_id": 100000 + n, "species": rng.choice(species), "diameter_cm": rng.randrange(4, 96), "planted_year": rng.randrange(1962, 2026),
             "condition": rng.choices(["Good", "Fair", "Poor", "Dead"], [6, 3, 1, 0.3])[0], "ward": rng.choice(WARDS)} for n in range(1, 801)]


def column(name, kind, label, notes):
    return {"id": name, "type": kind, "info": {"label": label, "notes": notes}}


# name, title, description, licence, tags, file title, rows, columns, whether the columns are described, notes file
DATASETS = [
    ("building-permits-2025", "Building permits issued, 2025",
     "Every building permit the city issued in 2025, one row a permit, with its type, ward, declared valuation and current status. "
     "Updated monthly from the permitting system.", "cc-zero", ["permits", "construction", "housing"], "Building permits 2025", permits,
     [column("permit_number", "text", "Permit number", "The permit's identifier, unique in this table."),
      column("issued_date", "date", "Issued", "The date the permit was issued."),
      column("permit_type", "text", "Type", "The kind of work permitted."),
      column("ward", "text", "Ward", "The ward the property is in."),
      column("valuation_usd", "int", "Valuation (USD)", "The applicant's declared value of the work, in US dollars."),
      column("status", "text", "Status", "Issued, Finaled or Expired, as of the last update.")], True, None),
    ("service-requests-2025", "311 service requests, 2025",
     "Requests for city services made by phone, web and app in 2025. Open requests have no closing date. "
     "Addresses are left out; the ward is given.", "cc-by", ["311", "service requests"], "Service requests 2025", requests_311,
     [column("request_id", "text", "Request", "The request's identifier."),
      column("opened_date", "date", "Opened", "The date the request was made."),
      column("category", "text", "Category", "What was asked for."),
      column("ward", "text", "Ward", "The ward of the location reported."),
      column("status", "text", "Status", "Open or Closed."),
      column("closed_date", "date", "Closed", "The date the request was closed; empty while it is open."),
      column("days_open", "int", "Days open", "Days from opening to closing; empty while it is open.")], True,
     "How this table is made\n\nRequests are exported from the service desk each night. Duplicates of one report are merged into the "
     "earliest request. A request reopened by a resident keeps its first opening date.\n"),
    ("air-quality-daily-2025", "Air quality, daily readings, 2025",
     "Daily fine particulate and ozone readings from the city's four monitoring stations, every third day of 2025, with the "
     "air quality index computed from them.", "cc-zero", ["air quality", "environment", "health"], "Daily readings 2025", air,
     [column("reading_date", "date", "Date", "The day of the reading."),
      column("station", "text", "Station", "The monitoring station."),
      column("pm25_ug_m3", "numeric", "PM2.5", "Fine particulate matter, 24-hour mean, micrograms per cubic metre."),
      column("ozone_ppb", "int", "Ozone", "Daily maximum 8-hour ozone, parts per billion."),
      column("aqi", "int", "AQI", "Air quality index for the day.")], True, None),
    ("adopted-budget", "Adopted budget by department, 2023 to 2026",
     "The adopted operating and capital budget for each department and fiscal year, by category of spending.", "cc-by",
     ["budget", "finance"], "Adopted budget", budget,
     [column("fiscal_year", "int", "Fiscal year", "The fiscal year, which begins on 1 January."),
      column("department", "text", "Department", "The department the money is appropriated to."),
      column("fund", "text", "Fund", "General or Enterprise."),
      column("category", "text", "Category", "Personnel, Operations or Capital."),
      column("adopted_usd", "int", "Adopted (USD)", "The amount adopted by the council, in US dollars.")], True,
     "Reading the budget table\n\nAmounts are as adopted, before amendments made during the year. Enterprise funds are paid for by "
     "fares and rates, not by the general levy.\n"),
    ("parks", "Parks and public greens",
     "Every park, green and playground the city maintains, with its size, ward, amenities and location.", "odc-pddl",
     ["parks", "recreation"], "Parks", parks,
     [column("park_id", "text", "Park", "The park's identifier."), column("name", "text", "Name", "The park's name."),
      column("ward", "text", "Ward", "The ward the park is in."), column("acres", "numeric", "Acres", "Area in acres."),
      column("has_playground", "bool", "Playground", "Whether the park has a playground."),
      column("has_restrooms", "bool", "Restrooms", "Whether the park has public restrooms."),
      column("latitude", "numeric", "Latitude", "WGS 84."), column("longitude", "numeric", "Longitude", "WGS 84.")], True, None),
    ("transit-ridership", "Transit ridership by route and month",
     "Monthly boardings and on-time performance for each bus and light rail route, 2023 to 2025.", "cc-by",
     ["transit", "transportation"], "Ridership by month", transit,
     [column("month", "text", "", ""), column("route", "text", "", ""), column("mode", "text", "", ""),
      column("boardings", "int", "", ""), column("on_time_percent", "numeric", "", "")], False, None),
    ("food-inspections-2025", "Food establishment inspections, 2025",
     "Routine inspections of restaurants and other food establishments in 2025, with the score, grade and number of "
     "critical violations found.", "cc-zero", ["inspections", "food safety", "health"], "Inspections 2025", inspections,
     [column("inspection_id", "text", "Inspection", "The inspection's identifier."),
      column("inspection_date", "date", "Date", "The date of the inspection."),
      column("establishment", "text", "Establishment", "The establishment's trading name."),
      column("ward", "text", "Ward", "The ward the establishment is in."),
      column("score", "int", "Score", "Out of 100."),
      column("grade", "text", "Grade", "A for 90 and over, B for 80 to 89, C below 80."),
      column("critical_violations", "int", "Critical violations", "Violations that can cause illness, found at this inspection.")], True, None),
    ("street-trees", "Street tree inventory",
     "Trees in the public right of way, from the 2025 survey: species, trunk diameter, year planted and condition.", "",
     ["trees", "environment"], "Street trees", trees,
     [column("tree_id", "int", "", ""), column("species", "text", "", ""), column("diameter_cm", "int", "", ""),
      column("planted_year", "int", "", ""), column("condition", "text", "", ""), column("ward", "text", "", "")], False, None),
]


def csv_bytes(columns, rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, [c["id"] for c in columns], lineterminator="\n")
    writer.writeheader()
    writer.writerows({name: "" if value is None else value for name, value in row.items()} for row in rows)
    return out.getvalue().encode()


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    call = client(open(argv[0]).read().strip(), argv[1])
    no_pusher(call)
    if ORG not in call("organization_list"):
        call("organization_create", name=ORG, title="City")
    existing = [d["name"] for d in call("package_search", fq=f"organization:{ORG}", include_private=True, rows=1000)["results"]]
    if existing and "--replace" not in argv:
        raise SystemExit(f"the {ORG} organisation already holds {len(existing)} dataset(s); pass --replace to purge them first")
    for name in existing:
        call("dataset_purge", id=name)
    rng = random.Random("opendata-agent-check sample")
    for name, title, notes, licence, tags, file_title, make, columns, described, readme in DATASETS:
        rows = make(rng)
        dataset = call("package_create", name=name, title=title, notes=notes, license_id=licence, owner_org=ORG,
                       tags=[{"name": tag} for tag in tags], author="Office of Data", maintainer="Office of Data")
        resource = call("resource_create", package_id=dataset["id"], name=file_title, format="CSV", mimetype="text/csv",
                        description=f"{len(rows)} rows.", files={"upload": (name + ".csv", "text/csv", csv_bytes(columns, rows))})
        fields = [dict(c) if described else {"id": c["id"], "type": c["type"]} for c in columns]
        call("datastore_create", resource_id=resource["id"], force=True, fields=fields, records=rows)
        if readme:
            call("resource_create", package_id=dataset["id"], name="Notes on this dataset", format="TXT", mimetype="text/plain",
                 files={"upload": (name + "-notes.txt", "text/plain", readme.encode())})
        print(f"{name}: {len(rows)} rows, {len(columns)} columns" + ("" if described else ", no data dictionary"))


if __name__ == "__main__":
    main(sys.argv[1:])
