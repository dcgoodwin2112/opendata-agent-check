"""Datasets for the task test: tables whose answers are known, and the admission cases."""

from .fixtures import CC0, _resource, _uuid


def _rows(columns, rows):
    return {"fields": list(columns), "rows": [dict(zip(columns, row)) for row in rows]}


STATIONS = _rows(("station", "city", "reading"), [
    ("S1", "Ames", "12"), ("S2", "Boone", "15"), ("S3", "Ames", "9"), ("S4", "Nevada", "15"), ("S5", "Boone", "21"),
    ("S6", "Ames", "30"), ("S7", "Story City", "2")])
# No column whose values are all different: a keyed question lands on a repeated key.
VISITS = _rows(("park", "month"), [("Ada", "Jan"), ("Ada", "Feb"), ("Brook", "Jan"), ("Brook", "Feb")])
# The same row three times, among others: a legitimate table.
REPEATS = _rows(("code", "label"), [("A", "x"), ("A", "x"), ("B", "y"), ("A", "x"), ("B", "y"), ("C", "z"), ("C", "z")])

TASK_DATASETS = [
    {"id": _uuid(11), "name": "stations", "title": "Monitoring stations", "description": "Stations and readings.",
     "licence": CC0, "modified": "2026-10-01",
     "resources": [_resource(1101, "Stations", table=STATIONS, dictionary=True),
                   _resource(1102, "Station guide", kind="file", media="application/pdf", fmt="pdf")]},
    {"id": _uuid(12), "name": "visits", "title": "Park visits", "description": "Visits by park and month.",
     "licence": CC0, "modified": "2026-09-01",
     "resources": [_resource(1201, "Visits", table=VISITS), _resource(1202, "Codes", table=REPEATS)]},
]


def quirky(quirk, table=None, number=1301):
    """One more dataset, whose table's datastore misbehaves in the named way."""
    return {"id": _uuid(13), "name": "quirk", "title": "Quirk", "description": "A table that answers oddly.",
            "licence": CC0, "modified": "2026-08-01",
            "resources": [_resource(number, "Odd table", quirk=quirk, table=table or _rows(
                ("ref", "value"), [(f"R{n}", str(n * n)) for n in range(1, 8)]))]}


def column_holders(source, sampled, redactor, seed="s", per_template=1):
    """`column-holder` questions for a run's sample, as the generator made them before it stopped (13 December
    2026): the template is still read from a file and asked."""
    from dataclasses import replace

    from opendata_agent_check.tasks import questions as q
    datasets = list({entry.dataset.ref.key: entry for entry in sampled if entry.dataset is not None}.values())
    listed = sorted(({"key": entry.dataset.ref.key, "title": q.slot(entry.dataset.title, redactor, empty=True)}
                     for entry in datasets), key=lambda entry: entry["key"])
    held, _, reason = source.holdings([entry["key"] for entry in listed])
    if reason is not None or len(listed) < 2 or any(entry["title"] is None for entry in listed):
        return []
    made = {question.id: question for question in (
        q.make("column-holder", {"datasets": listed, "column": column}) for column, holders in held.items() if len(holders) == 1)}
    questions = []
    for question in sorted(made.values(), key=lambda question: q._rank(seed, question.id)):
        key = q.establish(question, source)
        if not isinstance(key, q.Ungradable) and len(questions) < per_template:
            questions.append(replace(question, fingerprint=q.fingerprint(question.id, key)))
    return questions
