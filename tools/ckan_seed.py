"""Seed the local CKAN fixture through its API (loopback only)."""
import json, ssl, sys, urllib.request
BASE = "https://localhost:8443/api/3/action/"
TOKEN = open(sys.argv[1]).read().strip()
CTX = ssl._create_unverified_context()
def call(action, **data):
    req = urllib.request.Request(BASE + action, data=json.dumps(data).encode(), headers={"Authorization": TOKEN, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, context=CTX) as r:
            return json.load(r)["result"]
    except urllib.error.HTTPError as e:
        print("ERR", action, e.code, e.read()[:300]); return None
call("organization_create", name="city", title="City")
def dataset(name, title, notes, license_id="cc-zero", private=False):
    return call("package_create", name=name, title=title, notes=notes, license_id=license_id, owner_org="city", private=private)
def table(pkg, name, fields, rows, info=False):
    res = call("resource_create", package_id=pkg["id"], name=name, url="https://localhost:8443/placeholder.csv", format="CSV", mimetype="text/csv")
    spec = [{"id": f, "type": "text", **({"info": {"label": f.title(), "notes": f"The {f}."}} if info else {})} for f in fields]
    call("datastore_create", resource_id=res["id"], force=True, fields=spec, records=[{f: f"{f}-{n}" for f in fields} for n in range(1, rows + 1)])
    return res
air = dataset("air-quality", "Air quality readings", "**Hourly** air quality readings from the city's [monitoring stations](https://localhost:8443/about).")
table(air, "Readings 2025", ["station", "reading", "taken"], 7, info=True)
table(air, "Readings 2026", ["station", "reading", "taken"], 3)
budget = dataset("budget", "Adopted budget", "The adopted budget by department and fund.")
table(budget, "Budget lines", ["department", "fund", "amount"], 12, info=True)
call("resource_create", package_id=budget["id"], name="Budget book", url="https://localhost:8443/budget.pdf", format="PDF", mimetype="application/pdf")
parks = dataset("parks", "Parks", "Every park the city maintains.")
table(parks, "Parks list", ["park", "acres"], 0)
roads = dataset("roads", "Road segments", "", license_id="")
call("resource_create", package_id=roads["id"], name="Road segments", url="https://files.example.test/roads.csv", format="CSV")
permits = dataset("permits", "Building permits", "Private dataset.", private=True)
table(permits, "Permits", ["permit", "issued"], 4)
print("seeded", [d and d["name"] for d in (air, budget, parks, roads, permits)])
