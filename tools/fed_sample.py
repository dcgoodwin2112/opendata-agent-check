#!/usr/bin/env python3
"""Write a sample catalogue of an invented federal department: a DCAT-US 1.1 `data.json`, a CSV file for each
table, a data dictionary for most, and a manifest that says which dataset is which edge case.

    python3 tools/fed_sample.py OUT_DIR [--base-url URL] [--clean]

The data is generated here, from a fixed seed: nothing is downloaded, the department, its bureaus and their codes
are invented, and no row describes anything real. The same arguments write the same bytes. `--base-url` is where
OUT_DIR will be served from (default https://portal.example/sample).

    OUT_DIR/data.json          the catalogue (public and non-public datasets; a loader keeps the latter private)
    OUT_DIR/files/NAME.csv     one per table, and one .zip that no datastore reads
    OUT_DIR/dictionaries/NAME.json   {"title", "fields": [{"name", "type", "title", "description"}]}
    OUT_DIR/manifest.json      for each dataset: its files, its dictionary, and the edge cases it is there for
"""

import argparse
import csv
import datetime
import io
import json
import pathlib
import random
import sys
import zipfile

SEED = "opendata-agent-check fed sample 1"
DEPARTMENT = "Department of Examples"
# Invented: no agency has bureau code 999. The shapes are DCAT-US 1.1's (NNN:NN, NNN:NNN).
BUREAUS = {
    "bss": ("Bureau of Sample Statistics", "999:10", "999:001"),
    "oig": ("Office of Illustrative Grants", "999:20", "999:002"),
    "psa": ("Placeholder Safety Administration", "999:30", "999:003"),
    "nds": ("National Demonstration Service", "999:40", "999:004"),
}
REGIONS = ["Northeast", "Southeast", "Midwest", "Plains", "Mountain", "Pacific"]
YEARS = (2023, 2024, 2025)
LICENCE = "https://creativecommons.org/publicdomain/zero/1.0/"
BIG_ROWS = 40000  # above the most rows either platform returns to one request (CKAN: 32,000)
PLAIN_ROWS = 4000  # the same table where it is not there as a case


def day(rng, year, last_month=12):
    first = datetime.date(year, 1, 1)
    return (first + datetime.timedelta(days=rng.randrange((datetime.date(year, last_month, 28) - first).days + 1))).isoformat()


def field(name, kind, title, description):
    return {"name": name, "type": kind, "title": title, "description": description}


def grants(rng, year):
    kinds = ["Formula", "Competitive", "Cooperative agreement", "Continuation"]
    rows = [{"award_id": f"G-{year}-{n:04d}", "award_date": day(rng, year), "region": rng.choice(REGIONS),
             "award_type": rng.choice(kinds), "amount_usd": rng.randrange(10, 4000) * 250,
             "recipient_type": rng.choice(["State agency", "Local government", "University", "Nonprofit", "Tribal government"])}
            for n in range(1, rng.randrange(180, 320))]
    return rows, [field("award_id", "string", "Award identifier", "Unique within the department: G, the fiscal year, a sequence number."),
                  field("award_date", "date", "Date awarded", "The day the award was signed."),
                  field("region", "string", "Region", "One of the department's six regions."),
                  field("award_type", "string", "Type of award", "Formula, Competitive, Cooperative agreement or Continuation."),
                  field("amount_usd", "integer", "Amount (US dollars)", "The obligated amount, in whole dollars."),
                  field("recipient_type", "string", "Type of recipient", "The kind of organisation that received the award.")]


def inspections(rng, year):
    rows = []
    for n in range(1, rng.randrange(260, 520)):
        found = rng.choice([0, 0, 0, 1, 1, 2, 3, 5])
        rows.append({"inspection_id": f"I-{year}-{n:05d}", "inspected_date": day(rng, year), "region": rng.choice(REGIONS),
                     "facility_class": rng.choice(["A", "B", "C"]), "violations": found,
                     "result": "Pass" if found == 0 else rng.choice(["Pass with conditions", "Fail"])})
    return rows, [field("inspection_id", "string", "Inspection identifier", "I, the fiscal year, a sequence number."),
                  field("inspected_date", "date", "Date inspected", "The day of the visit."),
                  field("region", "string", "Region", "One of the department's six regions."),
                  field("facility_class", "string", "Class of facility", "A (largest) to C (smallest)."),
                  field("violations", "integer", "Violations found", "The count of violations recorded at the visit."),
                  field("result", "string", "Result", "Pass, Pass with conditions, or Fail.")]


def indicators(rng, year):
    rows = [{"month": f"{year}-{month:02d}", "region": region, "index_value": round(rng.uniform(80, 130), 1),
             "sample_size": rng.randrange(400, 2400), "revised": rng.random() < 0.2}
            for month in range(1, 13) for region in REGIONS]
    return rows, [field("month", "string", "Month", "The month measured, as YYYY-MM."),
                  field("region", "string", "Region", "One of the department's six regions."),
                  field("index_value", "number", "Index value", "The indicator, where the 2020 average is 100."),
                  field("sample_size", "integer", "Sample size", "Responses the value rests on."),
                  field("revised", "boolean", "Revised", "True where the value replaced one published earlier.")]


def spending(rng, year):
    programs = ["Outreach", "Field operations", "Research", "Compliance", "Training", "Technology", "Administration",
                "Grants management", "Statistics", "Inspections", "Public affairs", "Facilities"]
    rows = [{"fiscal_year": year, "quarter": quarter, "program": program, "obligations_usd": rng.randrange(40, 9000) * 1000,
             "outlays_usd": rng.randrange(30, 8000) * 1000}
            for quarter in (1, 2, 3, 4) for program in programs]
    return rows, [field("fiscal_year", "integer", "Fiscal year", "The federal fiscal year."),
                  field("quarter", "integer", "Quarter", "1 to 4, of the fiscal year."),
                  field("program", "string", "Program", "The program the money was for."),
                  field("obligations_usd", "integer", "Obligations (US dollars)", "Obligated in the quarter."),
                  field("outlays_usd", "integer", "Outlays (US dollars)", "Paid out in the quarter.")]


def complaints(rng, year):
    rows = []
    for n in range(1, rng.randrange(300, 700)):
        closed = rng.random() < 0.85
        rows.append({"complaint_id": f"C-{year}-{n:05d}", "received_date": day(rng, year, 11), "region": rng.choice(REGIONS),
                     "category": rng.choice(["Service", "Safety", "Billing", "Access", "Other"]),
                     "status": "Closed" if closed else "Open", "days_to_close": rng.choice([1, 2, 3, 5, 8, 13, 21, 34]) if closed else None})
    return rows, [field("complaint_id", "string", "Complaint identifier", "C, the fiscal year, a sequence number."),
                  field("received_date", "date", "Date received", "The day the complaint arrived."),
                  field("region", "string", "Region", "One of the department's six regions."),
                  field("category", "string", "Category", "What the complaint was about."),
                  field("status", "string", "Status", "Open or Closed."),
                  field("days_to_close", "integer", "Days to close", "Empty while the complaint is open.")]


def offices(rng, year):
    rows = [{"office_code": f"{region[:2].upper()}-{n:02d}", "region": region, "staff": rng.randrange(4, 160),
             "public_counter": rng.random() < 0.6, "latitude": round(rng.uniform(26, 48), 4), "longitude": round(rng.uniform(-123, -70), 4)}
            for region in REGIONS for n in range(1, rng.randrange(9, 16))]
    return rows, [field("office_code", "string", "Office code", "Two letters of the region and a number."),
                  field("region", "string", "Region", "One of the department's six regions."),
                  field("staff", "integer", "Staff", "Full-time staff at the end of the fiscal year."),
                  field("public_counter", "boolean", "Public counter", "True where the office serves visitors."),
                  field("latitude", "number", "Latitude", "Decimal degrees, WGS 84. Invented."),
                  field("longitude", "number", "Longitude", "Decimal degrees, WGS 84. Invented.")]


def readings(rng, year, count=BIG_ROWS):
    start = datetime.datetime(year, 1, 1)
    rows = [{"reading_id": n, "station": f"ST-{rng.randrange(1, 61):03d}", "observed_at": (start + datetime.timedelta(minutes=13 * n)).isoformat(),
             "value": round(rng.gauss(50, 12), 2), "flag": rng.choices(["", "E", "M"], [18, 1, 1])[0]} for n in range(1, count + 1)]
    return rows, [field("reading_id", "integer", "Reading number", "Counts from 1 within the year."),
                  field("station", "string", "Station", "One of 60 monitoring stations."),
                  field("observed_at", "datetime", "Observed at", "Local time of the reading."),
                  field("value", "number", "Value", "The measured value, in the station's unit."),
                  field("flag", "string", "Flag", "E for estimated, M for missing and filled; empty otherwise.")]


# (slug, maker, bureau, title, description, theme, keywords, how often)
TABLES = (
    ("grant-awards", grants, "oig", "Grant awards", "Awards made by the Office of Illustrative Grants, one row per award.",
     "Grants", ["grants", "awards", "funding"], "R/P1Y"),
    ("facility-inspections", inspections, "psa", "Facility inspections", "Inspections of regulated facilities and what each found.",
     "Safety", ["inspections", "violations", "compliance"], "R/P1Y"),
    ("monthly-indicators", indicators, "bss", "Monthly indicators by region", "The department's headline index, by month and region.",
     "Statistics", ["indicators", "index", "monthly"], "R/P1M"),
    ("program-spending", spending, "bss", "Program spending by quarter", "Obligations and outlays for each program, by quarter.",
     "Budget", ["spending", "obligations", "outlays"], "R/P3M"),
    ("public-complaints", complaints, "psa", "Public complaints", "Complaints received from the public and how long each took to close.",
     "Service", ["complaints", "customer service"], "R/P1Y"),
    ("field-offices", offices, "nds", "Field offices", "The department's field offices, with staffing and location.",
     "Operations", ["offices", "locations", "staffing"], "R/P1Y"),
    ("station-readings", readings, "nds", "Monitoring station readings", "Every reading from the 60 monitoring stations.",
     "Monitoring", ["monitoring", "readings", "stations"], "R/PT1H"),
)

# Which dataset is there for which case. A check that looks for one finds it by this, not by guessing.
CASES = {
    "station-readings-2025": ["big-table"],            # more rows than one request returns
    "grant-awards-2023": ["no-licence"],
    "facility-inspections-2023": ["stale-modified"],
    "monthly-indicators-2023": ["no-dictionary"],
    "program-spending-2023": ["dead-link"],             # a second distribution whose file is not there
    "public-complaints-2023": ["not-in-datastore"],     # a second distribution no datastore reads
    "field-offices-2023": ["other-origin"],             # a second distribution on another host
    "public-complaints-2024": ["non-public"],
    "strategic-plan": ["no-distribution"],
}


def csv_bytes(fields, rows) -> bytes:
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, [column["name"] for column in fields], lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: ("" if value is None else str(value).lower() if isinstance(value, bool) else value) for key, value in row.items()})
    return text.getvalue().encode()


def zip_bytes(name, body) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(zipfile.ZipInfo(name, (2024, 1, 1, 0, 0, 0)), body)  # a fixed time: the same bytes every run
    return data.getvalue()


def build(base_url="https://portal.example/sample", cases=True):
    """(catalogue, {file name: bytes}, {dictionary name: dict}, manifest). Nothing is written. Without `cases`, the
    same tables with no edge case among them: every dataset public, licensed, described, with one file that is there."""
    base_url, cases_wanted = base_url.rstrip("/"), cases
    files, dictionaries, datasets, manifest = {}, {}, [], {}
    for slug, maker, bureau, title, description, theme, keywords, periodicity in TABLES:
        for year in YEARS:
            if maker is readings and year != 2025:
                continue  # one big table is enough
            name = f"{slug}-{year}"
            rng = random.Random(f"{SEED} {name}")
            cases = CASES.get(name, []) if cases_wanted else []
            rows, fields = maker(rng, year) if maker is not readings or "big-table" in cases else readings(rng, year, PLAIN_ROWS)
            files[f"{name}.csv"] = csv_bytes(fields, rows)
            office, bureau_code, program_code = BUREAUS[bureau]
            distribution = [{"@type": "dcat:Distribution", "title": f"{title}, fiscal year {year} (CSV)", "format": "CSV",
                             "mediaType": "text/csv", "downloadURL": f"{base_url}/files/{name}.csv"}]
            if "no-dictionary" not in cases:
                dictionaries[f"{name}.json"] = {"title": f"{title}, fiscal year {year}", "fields": fields}
                distribution[0].update(describedBy=f"{base_url}/dictionaries/{name}.json", describedByType="application/json")
            if "dead-link" in cases:
                distribution.append({"@type": "dcat:Distribution", "title": "Earlier release (withdrawn)", "format": "CSV",
                                     "mediaType": "text/csv", "downloadURL": f"{base_url}/files/{name}-withdrawn.csv"})
            if "not-in-datastore" in cases:
                files[f"{name}-notes.zip"] = zip_bytes("notes.txt", f"Notes on {title}, fiscal year {year}. Invented.\n")
                distribution.append({"@type": "dcat:Distribution", "title": "Method notes (ZIP)", "format": "ZIP",
                                     "mediaType": "application/zip", "downloadURL": f"{base_url}/files/{name}-notes.zip"})
            if "other-origin" in cases:
                distribution.append({"@type": "dcat:Distribution", "title": "Map layer (another host)", "format": "GeoJSON",
                                     "mediaType": "application/geo+json", "downloadURL": f"https://maps.agency.example/{name}.geojson"})
            dataset = {
                "@type": "dcat:Dataset", "identifier": f"doe-{name}", "title": f"{title}, fiscal year {year}",
                "description": f"{description} Fiscal year {year}. Sample data: invented, describing nothing real.",
                "keyword": keywords + ["sample data"], "theme": [theme],
                "modified": "2011-03-15" if "stale-modified" in cases else f"{year + 1}-0{1 + len(slug) % 6}-15",
                "issued": f"{year + 1}-01-10", "temporal": f"{year - 1}-10-01/{year}-09-30", "accrualPeriodicity": periodicity,
                "publisher": {"@type": "org:Organization", "name": office,
                              "subOrganizationOf": {"@type": "org:Organization", "name": DEPARTMENT}},
                "contactPoint": {"@type": "vcard:Contact", "fn": f"{office} data desk", "hasEmail": f"mailto:data-{bureau}@agency.example"},
                "accessLevel": "non-public" if "non-public" in cases else "public",
                "bureauCode": [bureau_code], "programCode": [program_code], "language": ["en-US"], "spatial": "United States",
                "landingPage": f"https://agency.example/data/{name}", "distribution": distribution,
            }
            if "no-licence" not in cases:
                dataset["license"] = LICENCE
            datasets.append(dataset)
            manifest[dataset["identifier"]] = {
                "name": name, "cases": cases, "rows": len(rows), "csv": f"{name}.csv",
                "dictionary": None if "no-dictionary" in cases else f"{name}.json",
                "other_files": [f"{name}-notes.zip"] if "not-in-datastore" in cases else [],
            }
    office, bureau_code, program_code = BUREAUS["bss"]
    if not cases_wanted:
        return _catalogue(datasets), files, dictionaries, manifest
    datasets.append({
        "@type": "dcat:Dataset", "identifier": "doe-strategic-plan", "title": "Data strategy, 2024 to 2027",
        "description": "The department's plan for its data. A document, listed without a file. Sample data: invented.",
        "keyword": ["strategy", "sample data"], "theme": ["Governance"], "modified": "2024-02-01",
        "publisher": {"@type": "org:Organization", "name": office, "subOrganizationOf": {"@type": "org:Organization", "name": DEPARTMENT}},
        "contactPoint": {"@type": "vcard:Contact", "fn": f"{office} data desk", "hasEmail": "mailto:data-bss@agency.example"},
        "accessLevel": "public", "bureauCode": [bureau_code], "programCode": [program_code], "license": LICENCE,
        "landingPage": "https://agency.example/data/strategy",
    })
    manifest["doe-strategic-plan"] = {"name": "strategic-plan", "cases": CASES["strategic-plan"], "rows": 0, "csv": None,
                                      "dictionary": None, "other_files": []}
    return _catalogue(datasets), files, dictionaries, manifest


def _catalogue(datasets) -> dict:
    return {
        "@context": "https://project-open-data.cio.gov/v1.1/schema/catalog.jsonld", "@type": "dcat:Catalog",
        "conformsTo": "https://project-open-data.cio.gov/v1.1/schema",
        "describedBy": "https://project-open-data.cio.gov/v1.1/schema/catalog.json", "dataset": datasets,
    }


def main(argv) -> int:
    parser = argparse.ArgumentParser(description="Write the sample catalogue of an invented federal department.")
    parser.add_argument("out", help="a directory that does not exist yet")
    parser.add_argument("--base-url", default="https://portal.example/sample", help="where the directory will be served from")
    parser.add_argument("--clean", action="store_true", help="no edge case: every dataset is the plain one")
    options = parser.parse_args(argv)
    out = pathlib.Path(options.out)
    catalogue, files, dictionaries, manifest = build(options.base_url, cases=not options.clean)
    out.mkdir(parents=True)  # never into a directory that is there
    (out / "files").mkdir()
    (out / "dictionaries").mkdir()
    (out / "data.json").write_text(json.dumps(catalogue, indent=2) + "\n", encoding="utf-8")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for name, body in files.items():
        (out / "files" / name).write_bytes(body)
    for name, dictionary in dictionaries.items():
        (out / "dictionaries" / name).write_text(json.dumps(dictionary, indent=2) + "\n", encoding="utf-8")
    print(f"{len(catalogue['dataset'])} datasets, {len(files)} files, {len(dictionaries)} dictionaries in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
