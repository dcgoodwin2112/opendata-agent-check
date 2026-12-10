"""DCAT-US: which version a catalogue declares, and (with the `validate` extra) validation of its datasets
against that version's own JSON schemas, which ship with this package.

Nothing here makes a request. A schema reference that is not one of the shipped files is an error, never a fetch.
"""

import json
import re
from importlib import resources

# What a catalogue's `conformsTo` says, by version. 1.1 gives a URL as text; 3.0 gives a Standard object (or a list
# of them) that names the version by its `identifier`, the URL, or by its `title` alone, as the standard's own
# examples do.
_DECLARES = (("1.1", re.compile(r"https?://project-open-data\.cio\.gov/v1\.1/schema/?(catalog\.json)?#?\Z")),
             ("3.0", re.compile(r"https?://resources\.data\.gov/dcat-us/3\.0(\.\d{1,3})?/?\Z")))
_TITLES = (("3.0", re.compile(r"DCAT-US 3\.0(\.\d{1,3})?\Z")),)
MAX_PATTERN_TEXT = 1000  # characters of a portal's string a schema's pattern is tried on
MAX_UNIQUE_ITEMS = 1000  # entries of a portal's list that are compared with each other
# Fields a dataset must carry, for the presence check: each version's schema, less the two a federal agency alone owes.
REQUIRED = {"1.1": ("title", "description", "keyword", "modified", "publisher", "contactPoint", "identifier", "accessLevel"),
            "3.0": ("title", "description", "contactPoint", "identifier")}
FEDERAL_ONLY = ("bureauCode", "programCode")
SOURCES = {"1.1": "DCAT-US 1.1 (Project Open Data v1.1 schema, resources.data.gov)",
           "3.0": "DCAT-US 3.0.0 (GSA/dcat-us at 4996591)"}
MAX_ERRORS = 50  # read from one dataset
MAX_SHOWN = 5  # written for one dataset
_NAME = re.compile(r"[A-Za-z@][A-Za-z0-9@:_-]{0,39}\Z")


def declared(value) -> tuple:
    """(what `conformsTo` says as text or "", the version it names or None). The text is the portal's, whole:
    the caller bounds and redacts it."""
    said, titles = [], []
    for entry in (value if isinstance(value, list) else [value])[:10]:
        if isinstance(entry, dict):
            if isinstance(entry.get("title"), str):
                titles.append(entry["title"].strip())
            entry = entry.get("identifier") or entry.get("@id") or entry.get("title")
        if isinstance(entry, str) and entry.strip():
            said.append(entry.strip())
    for texts, patterns in ((said, _DECLARES), (titles, _TITLES)):
        for text in texts:
            for version, pattern in patterns:
                if pattern.match(text):
                    return text, version
    return (said[0] if said else ""), None


class Unavailable(Exception):
    """The `validate` extra is not installed."""


def library():
    """The jsonschema package, or Unavailable."""
    try:
        import jsonschema
        import referencing
        import referencing.jsonschema
    except ImportError as error:
        raise Unavailable("--validate needs the validate extra: pip install 'opendata-agent-check[validate]'") from error
    return jsonschema, referencing


def _files(version):
    folder = resources.files("opendata_agent_check").joinpath("schema", f"dcat-us-{version}")
    return {entry.name: json.loads(entry.read_text(encoding="utf-8")) for entry in folder.iterdir() if entry.name.endswith(".json")}


class _TooMuch(Exception):
    """A value from the portal that a schema keyword would take too long over."""


def _bounded(jsonschema, cls):
    """`cls` with the two keywords whose cost grows faster than their input held to a size: a schema's pattern is
    not tried on a long string (a pattern with overlapping repeats can take the square of its length), and a long
    list is not searched for duplicates. Past either, the dataset is not judged."""
    pattern, unique = cls.VALIDATORS["pattern"], cls.VALIDATORS["uniqueItems"]

    def bounded_pattern(validator, value, instance, schema):
        if isinstance(instance, str) and len(instance) > MAX_PATTERN_TEXT:
            raise _TooMuch()
        yield from pattern(validator, value, instance, schema)

    def bounded_unique(validator, value, instance, schema):
        if isinstance(instance, list) and len(instance) > MAX_UNIQUE_ITEMS:
            raise _TooMuch()
        yield from unique(validator, value, instance, schema)

    return jsonschema.validators.extend(cls, {"pattern": bounded_pattern, "uniqueItems": bounded_unique})


def validators(version) -> dict:
    """{"dataset": validator, and for 1.1 "dataset-non-federal": validator}. Each holds the shipped schemas and no way
    to fetch another."""
    jsonschema, referencing = library()
    # Without each file's own `$schema`: the dialect is given below, and a schema that names its dialect is
    # handed, when a reference reaches it, to the library's stock validator, which is not the bounded one.
    files = {name: {key: value for key, value in schema.items() if key != "$schema"} for name, schema in _files(version).items()}
    if version == "1.1":
        base, spec, cls = "https://project-open-data.cio.gov/v1.1/schema/", referencing.jsonschema.DRAFT4, _bounded(jsonschema, jsonschema.Draft4Validator)
        registry = referencing.Registry().with_resources(
            [(base + name, referencing.Resource.from_contents(schema, default_specification=spec)) for name, schema in files.items()])
        dataset = files["dataset.json"]
        # The non-federal form: the same schema without the two fields only a federal agency owes.
        plain = dict(dataset, required=[name for name in dataset["required"] if name not in FEDERAL_ONLY])
        return {"dataset": cls(dataset, registry=registry), "dataset-non-federal": cls(plain, registry=registry)}
    spec, cls = referencing.jsonschema.DRAFT202012, _bounded(jsonschema, jsonschema.Draft202012Validator)
    registry = referencing.Registry().with_resources(
        [(schema["$id"], referencing.Resource.from_contents(schema, default_specification=spec)) for schema in files.values()])
    return {"dataset": cls(files["Dataset.json"], registry=registry)}


def errors(validator, dataset) -> list:
    """What is wrong with one dataset, as short phrases built from the schema's own words and the names of
    fields: never a value from the portal. [] when it is valid; ["could not be checked"] when checking failed."""
    found = []
    try:
        for error in validator.iter_errors(dataset):
            where = ".".join("[]" if isinstance(piece, int) else piece if _NAME.match(str(piece)) else "?" for piece in error.absolute_path)
            if error.validator == "required" and isinstance(error.instance, dict):
                for name in error.validator_value:
                    if name not in error.instance:
                        found.append(f"{where + '.' if where else ''}{name} is missing")
            else:
                found.append(f"{where or 'the dataset'}: {error.validator}")
            if len(found) >= MAX_ERRORS:
                break
    except Exception:  # an unresolvable reference, a value too deep or too long to check: not a verdict
        return ["could not be checked"]
    return sorted(set(found))


def phrase(found) -> str:
    return "; ".join(found[:MAX_SHOWN]) + (f"; and {len(found) - MAX_SHOWN} more" if len(found) > MAX_SHOWN else "")
