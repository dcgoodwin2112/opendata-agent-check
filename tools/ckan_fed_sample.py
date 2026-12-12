#!/usr/bin/env python3
"""Load the sample federal catalogue (tools/fed_sample.py) into the local CKAN (docs/local-ckan.md).

    python3 tools/ckan_fed_sample.py TOKEN_FILE CA_FILE OUT_DIR [--replace] [--clean]

Each dataset becomes a CKAN dataset of the organisation `doe`; each CSV file is uploaded and its rows put in the
datastore, with the dictionary as the fields' labels and notes; the non-public dataset is private. OUT_DIR (made
here) gets `data.json`: the catalogue as DCAT-US 1.1 with every file's address the portal's own, for the site to
serve at /data.json (tools/ckan_state.py). Loopback only. `--replace` first purges the sample's own datasets, by their
names, and no other; `--clean` loads the
sample without its edge cases.
"""

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ckan_sample  # noqa: E402
import fed_sample  # noqa: E402

ORG = "doe"
SITE = "https://localhost:8443"
TYPES = {"string": "text", "integer": "int", "number": "numeric", "date": "date", "datetime": "timestamp", "boolean": "bool"}
BATCH = 2000  # a larger one can take the datastore longer than the client waits


def package(dataset, entry) -> dict:
    """What package_create is given for one dataset of the catalogue."""
    extras = {"identifier": dataset["identifier"], "bureauCode": dataset["bureauCode"][0], "programCode": dataset["programCode"][0],
              "accessLevel": dataset["accessLevel"], "modified": dataset["modified"], "publisher": dataset["publisher"]["name"]}
    return {"name": dataset["identifier"], "title": dataset["title"], "notes": dataset["description"], "owner_org": ORG,
            "license_id": "cc-zero" if "license" in dataset else "", "private": "non-public" in entry["cases"],
            "tags": [{"name": word} for word in dataset["keyword"]], "author": dataset["publisher"]["name"],
            "maintainer": dataset["contactPoint"]["fn"], "maintainer_email": dataset["contactPoint"]["hasEmail"].removeprefix("mailto:"),
            "extras": [{"key": key, "value": value} for key, value in extras.items()]}


def fields(dictionary, columns) -> list:
    """The datastore's fields for a table: typed, and described where the table has a dictionary."""
    if dictionary is None:
        return [{"id": name, "type": kind} for name, kind in columns]
    return [{"id": field["name"], "type": TYPES[field["type"]], "info": {"label": field["title"], "notes": field["description"]}}
            for field in dictionary["fields"]]


def rows_of(body, kinds) -> list:
    import csv
    import io
    read = csv.DictReader(io.StringIO(body.decode()))
    return [{name: (None if value == "" and kinds[name] != "text" else value) for name, value in row.items()} for row in read]


def main(argv) -> int:
    if len(argv) < 3:
        raise SystemExit(__doc__)
    call = ckan_sample.client(open(argv[0]).read().strip(), argv[1])
    ckan_sample.no_pusher(call)
    out = pathlib.Path(argv[2])
    out.mkdir(parents=True)  # never into a directory that is there
    catalogue, files, dictionaries, manifest = fed_sample.build(f"{SITE}/sample", cases="--clean" not in argv)
    if ORG not in call("organization_list"):
        call("organization_create", name=ORG, title=fed_sample.DEPARTMENT, description="Sample data: an invented department.")
    ours = {dataset["identifier"] for dataset in fed_sample.build()[0]["dataset"]}  # only these are ever purged
    existing = [found["name"] for found in call("package_search", fq=f"organization:{ORG}", include_private=True, rows=1000)["results"]
                if found["name"] in ours]
    if existing and "--replace" not in argv:
        raise SystemExit(f"the {ORG} organisation already holds {len(existing)} dataset(s) of this sample; pass --replace to purge them first")
    for name in existing:
        call("dataset_purge", id=name)

    for dataset in catalogue["dataset"]:
        entry = manifest[dataset["identifier"]]
        made = call("package_create", **package(dataset, entry))
        for number, distribution in enumerate(dataset.get("distribution", [])):
            name = distribution["downloadURL"].rsplit("/", 1)[1]
            common = {"package_id": made["id"], "name": distribution["title"], "format": distribution["format"], "mimetype": distribution["mediaType"]}
            if name not in files or not distribution["downloadURL"].startswith(SITE):  # the dead link, the other host: as they are
                resource = call("resource_create", url=distribution["downloadURL"], **common)
            else:
                resource = call("resource_create", files={"upload": (name, distribution["mediaType"], files[name])}, **common)
            distribution["downloadURL"] = resource["url"]
            if number == 0 and entry["csv"]:
                dictionary = dictionaries.get(entry["dictionary"]) if entry["dictionary"] else None
                header = files[entry["csv"]].split(b"\n", 1)[0].decode().split(",")
                spec = fields(dictionary, [(column, "text") for column in header])
                rows = rows_of(files[entry["csv"]], {field["id"]: field["type"] for field in spec})
                call("datastore_create", resource_id=resource["id"], force=True, fields=spec, records=rows[:BATCH])
                for start in range(BATCH, len(rows), BATCH):
                    call("datastore_upsert", resource_id=resource["id"], force=True, method="insert", records=rows[start:start + BATCH])
                if dictionary:  # CKAN has no address for a dictionary of its own: the resource's page shows it
                    distribution["describedBy"] = f"{SITE}/dataset/{made['name']}/dictionary/{resource['id']}"
                    distribution["describedByType"] = "text/html"
                else:
                    distribution.pop("describedBy", None)
        dataset["landingPage"] = f"{SITE}/dataset/{made['name']}"
        print(f"{made['name']}: {entry['rows']} rows" + (f" ({', '.join(entry['cases'])})" if entry["cases"] else ""))

    public = dict(catalogue, dataset=[dataset for dataset in catalogue["dataset"] if dataset["accessLevel"] == "public"])
    (out / "data.json").write_text(json.dumps(public, indent=2) + "\n", encoding="utf-8")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(catalogue['dataset'])} datasets in {SITE}; data.json ({len(public['dataset'])} public) in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
