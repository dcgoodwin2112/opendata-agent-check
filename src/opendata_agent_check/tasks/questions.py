"""Questions about a portal's own data, with answers computed through its API.

A question is admitted only when its answer is established. The answer is held
by the grader (`Key`); nothing here writes one, and a generated question's file
entry carries a fingerprint of it, not the answer.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation

from .. import jsonio
from ..model import Got, Query, ResourceRef, valid_key
from .reading import PAGE, Unread, Whole, failed, read_whole
from .text import normal

FORMAT = "opendata-agent-check/questions/1"
TEMPLATES = ("row-count", "distinct-values", "keyed-value", "column-holder")
HAND = "hand"
KINDS = ("integer", "number", "string", "key", "text")
PER_TEMPLATE = 5
SLOT = 80  # the longest portal value put in a question
ANSWER = 200  # the longest cell that can be an answer or a key value
MAX_EXPONENT = 40  # of a number that can be one
HAND_TEXT = 1000
MAX_QUESTIONS = 200
MAX_FILE_BYTES = 1024 * 1024
MAX_SKIPPED = 100

SENTENCES = {
    "row-count": 'How many rows does the table "table" of the dataset "dataset" have?',
    "distinct-values": 'How many different values does the column "column" have in the table "table" of the dataset '
                       '"dataset"?',
    "keyed-value": 'In the table "table" of the dataset "dataset", exactly one row has the value "key_value" in the '
                   'column "key_column". What is that row\'s value in the column "column"?',
    "column-holder": 'Exactly one of the datasets listed in "datasets" has a table with a column named "column". '
                     "Which dataset is it? Answer with its identifier or its title.",
}
_TABLE = ("dataset", "resource", "dataset_title", "resource_title")
_INPUTS = {
    "row-count": _TABLE,
    "distinct-values": _TABLE + ("column",),
    "keyed-value": _TABLE + ("key_column", "key_value", "column", "kind"),
    "column-holder": ("datasets", "column"),
}


_WORD = re.compile(r"[A-Za-z0-9]+")


class QuestionsError(ValueError):
    """A questions file this tool will not use. The message holds nothing from the file."""


@dataclass(frozen=True)
class Key:
    """An established answer. Held by the grader only."""

    kind: str
    canonical: str
    accept: tuple = ()  # for a `key`: the identifier, matched exactly, then the titles matched as strings are
    tolerance: str = None  # a decimal, as text


@dataclass(frozen=True)
class Ungradable:
    reason: str


@dataclass(frozen=True)
class Question:
    id: str
    template: str
    kind: str
    sentence: str  # client text
    fields: tuple = ()  # (name, value) pairs of portal data, in the order shown
    inputs: dict = field(default_factory=dict, compare=False)
    fingerprint: str = None
    hand: Key = field(default=None, repr=False)  # a hand-written question's answer, from the operator's file

    @property
    def ask_id(self) -> str:
        """What a model or a script is told to tell questions apart: never derived from an answer
        (a hand-written question's `id` is)."""
        if self.template != HAND:
            return self.id
        return question_id(HAND, {"text": self.sentence, "kind": self.kind})

    def asked(self) -> "Asked":
        """The question as a solver may see it: no answer, and nothing made from one."""
        return Asked(self.sentence, tuple(self.fields))

    @property
    def text(self) -> str:
        """The question as one string: the sentence, then its data as JSON."""
        if not self.fields:
            return self.sentence
        return self.sentence + "\n" + json.dumps(dict(self.fields), ensure_ascii=False)


@dataclass(frozen=True)
class Asked:
    sentence: str  # client text, or the operator's own for a hand-written question
    fields: tuple = ()  # (name, value) pairs of portal data


# -- values -------------------------------------------------------------------

def canonical(value):
    """(kind, text) for a cell that can be an answer or a key value, else None."""
    if isinstance(value, str):
        return ("string", value) if 0 < len(value) <= ANSWER and value.isprintable() and value == value.strip() else None
    if isinstance(value, jsonio.Written):
        written = value.text
    elif isinstance(value, (int, float)):
        written = repr(value)  # a boolean's is no number, and is refused below
    else:
        return None
    if len(written) > 40:
        return None
    try:
        number = Decimal(written)
    except InvalidOperation:
        return None
    # Bounded before it is written out in full: 1e5000 is six characters and five thousand digits.
    if not number.is_finite() or not -MAX_EXPONENT <= number.adjusted() <= MAX_EXPONENT or number.as_tuple().exponent < -MAX_EXPONENT:
        return None
    if number == 0:
        return "number", "0"
    plain = format(number, "f")  # every digit as written: `normalize` would round to the context's precision
    return "number", plain.rstrip("0").rstrip(".") if "." in plain else plain


def slot(value, redactor, *, empty=False):
    """A portal value fit to put in a question, or None: one bounded printable
    line that the redactor leaves as it is."""
    if not isinstance(value, str):
        return None
    if value == "":
        return "" if empty else None
    if len(value) > SLOT or not value.isprintable() or value != value.strip():
        return None
    return value if redactor.text(value, limit=4 * SLOT) == value else None


def plain_pair(name, value, redactor) -> bool:
    """Whether the redactor leaves a value alone when it sees the column it came from: a value from a
    column named like a credential is not one to show."""
    names = {name, "_".join(_WORD.findall(name)), *_WORD.findall(name), *name.split()}
    for label in names:  # the redactor reads the word before the sign as the label, so every word is tried as one
        pair = f"{label}={value}"
        if redactor.text(pair, limit=8 * SLOT) != pair:
            return False
    return True


def question_id(template, inputs) -> str:
    body = json.dumps([template, inputs], sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "q" + hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def fingerprint(question_id_, key) -> str:
    return hashlib.sha256(f"{question_id_}\n{key.kind}\n{key.canonical}".encode("utf-8")).hexdigest()


def _rank(seed, text) -> str:
    return hashlib.sha256(f"{seed}:{text}".encode("utf-8")).hexdigest()


# -- the portal, as questions see it --------------------------------------------

class Refused(set):
    """The identifiers of datasets and tables a direct request for which this client was refused. A dataset
    the run knows by two names (CKAN's id and its name) is refused under both, whichever was learnt first."""

    def __init__(self):
        super().__init__()
        self._same = {}
        self.everything = False  # a refusal that could not be put to one dataset or table: all are held refused

    def know(self, *names) -> None:
        group = {name for name in names if name}
        for name in list(group):
            group |= self._same.get(name, set())
        for name in group:
            self._same[name] = group

    def holds(self, name) -> bool:
        return self.everything or name in self or bool(self._same.get(name, set()) & self)


class Source:
    """Each table read whole once, each dataset's metadata once."""

    def __init__(self, adapter, page=PAGE, expired=None):
        self.adapter = adapter
        self.page = page
        self._expired = expired or (lambda: False)  # the run's end, asked before each request
        self._whole, self._columns, self._datasets = {}, {}, {}
        self.refused = Refused()  # identifiers a direct request for which was refused or asked for a login

    def whole(self, resource, dataset):
        if resource not in self._whole:
            self._whole[resource] = read_whole(self.adapter, ResourceRef(resource, dataset, 0), page=self.page,
                                               expired=self._expired)
            if self._whole[resource] == Unread("refused"):
                self.refused.add(resource)
        return self._whole[resource]

    def remember(self, key, got) -> None:
        self._datasets[key] = got

    def dataset(self, key):
        if key not in self._datasets:
            if self._expired():
                return Got("not-tested", reason="time", detail="the run's time was up")
            self._datasets[key] = self.adapter.metadata(key)
        got = self._datasets[key]
        if got.outcome == "refused":
            self.refused.add(key)
        elif got.ok:
            self.refused.know(key, got.value.ref.key, got.value.ref.name)  # whichever is refused later, both are
        return got

    def columns(self, resource, dataset):
        """(names, None) for a table whose columns the portal described, ((), None)
        for a resource that is no table, or (None, reason)."""
        if resource not in self._columns:
            self._columns[resource] = self._read_columns(resource, dataset)
            if self._columns[resource][1] == "refused":
                self.refused.add(resource)
        return self._columns[resource]

    def _read_columns(self, resource, dataset):
        whole = self._whole.get(resource)
        if isinstance(whole, Whole) and whole.fields_whole:
            return whole.fields, None
        if isinstance(whole, Unread) and whole.reason == "no-table":
            return (), None
        if isinstance(whole, Unread) and whole.fields is not None:
            return whole.fields, None
        if self._expired():
            return None, "time"
        got = self.adapter.query(Query(ResourceRef(resource, dataset, 0), limit=1))
        if got.outcome == "unsupported":
            # "Not a table" stands only where nothing was read of it before.
            return ((), None) if whole is None else (None, whole.reason)
        if not got.ok:
            return None, failed(got)
        if not got.value.fields_whole:
            return None, "no-fields"
        return tuple(name for name in got.value.fields if name not in self.adapter.internal_columns), None

    def holdings(self, keys):
        """({column: datasets holding it}, {key: dataset}, None) over every table of
        every listed dataset, or (None, None, reason) when one could not be read."""
        held, datasets = {}, {}
        for key in keys:
            got = self.dataset(key)
            if not got.ok:
                return None, None, failed(got) if got.outcome != "unsupported" else "error"
            dataset = got.value
            if dataset.skipped_distributions:
                return None, None, "unread-table"
            for distribution in self.adapter.distributions(dataset):
                if not valid_key(distribution.ref.key):
                    return None, None, "unread-table"
                names, reason = self.columns(distribution.ref.key, key)
                if reason is not None:
                    return None, None, reason
                for name in names:
                    held.setdefault(name, set()).add(key)
            datasets[key] = dataset
        return held, datasets, None


# -- templates ----------------------------------------------------------------

def make(template, inputs) -> Question:
    """A generated question from its template and inputs: the sentence is the
    client's, the fields are the inputs shown to a solver."""
    if template == "column-holder":
        fields = (("datasets", [{"id": entry["key"], "title": entry["title"]} for entry in inputs["datasets"]]),
                  ("column", inputs["column"]))
        kind = "key"
    else:
        fields = (("dataset", inputs["dataset_title"]), ("dataset_id", inputs["dataset"]),
                  ("table", inputs["resource_title"]), ("table_id", inputs["resource"]))
        fields += tuple((name, inputs[name]) for name in ("key_column", "key_value", "column") if name in inputs)
        kind = inputs["kind"] if template == "keyed-value" else "integer"
    return Question(id=question_id(template, inputs), template=template, kind=kind, sentence=SENTENCES[template],
                    fields=fields, inputs=inputs)


def establish(question, source):
    """The question's answer through the API, as a Key, or an Ungradable."""
    if question.template == HAND:
        return question.hand
    inputs = question.inputs
    if question.template == "column-holder":
        held, datasets, reason = source.holdings([entry["key"] for entry in inputs["datasets"]])
        if reason is not None:
            return Ungradable(reason)
        holders = held.get(inputs["column"], ())
        if len(holders) != 1:
            return Ungradable("not-unique" if holders else "no-column")
        key = next(iter(holders))
        # The question offers its own titles: one is an answer only when no other listed dataset shares it.
        # nor is one that is another listed dataset's identifier.
        shown = next(entry["title"] for entry in inputs["datasets"] if entry["key"] == key)
        if any(normal(entry["title"]) == normal(key) for entry in inputs["datasets"]):
            return Ungradable("ambiguous")  # the right identifier is also a title on the list, as titles are read
        # Compared as the grader compares a title: "ACME" and "acme" are one spelling to it.
        others = {normal(text) for entry in inputs["datasets"] if entry["key"] != key for text in (entry["key"], entry["title"])}
        return Key("key", key, accept=(key, shown) if shown and normal(shown) not in others else (key,))
    got = source.dataset(inputs["dataset"])
    if not got.ok:
        return Ungradable(failed(got) if got.outcome != "unsupported" else "error")
    if inputs["resource"] not in {d.ref.key for d in source.adapter.distributions(got.value)}:
        return Ungradable("moved")  # the table answers, and is no longer this dataset's
    whole = source.whole(inputs["resource"], inputs["dataset"])
    if isinstance(whole, Unread):
        return Ungradable(whole.reason)
    if question.template == "row-count":
        return Key("integer", str(len(whole.rows)))
    if not whole.rows:
        return Ungradable("empty-table")
    column = inputs["column"]
    if not all(column in row for row in whole.rows):
        return Ungradable("no-column")
    if question.template == "distinct-values":
        cells = [canonical(row[column]) for row in whole.rows]
        if None in cells:
            return Ungradable("empty-values")
        return Key("integer", str(len(set(cells))))
    matches = [row for row in whole.rows
               if (canonical(row.get(inputs["key_column"])) or (None, None))[1] == inputs["key_value"]]
    if len(matches) != 1:
        return Ungradable("duplicate-key" if matches else "no-row")
    cell = canonical(matches[0][column])
    if cell is None:
        return Ungradable("empty-values")
    return Key(*cell)


_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")


def _keyed(base, whole, columns, seed, redactor):
    """One keyed-value candidate for a table: a key column (one whose values are
    all different, where there is one), a row and another column. Not a column whose answer can be had without
    the row: one with the same value in every row, or whose value for this row is written in a title the
    question shows."""
    usable = [c for c in columns if all(canonical(row.get(c)) is not None for row in whole.rows)]
    if len(columns) < 2 or not usable:
        return None
    distinct = [c for c in usable if len({canonical(row[c]) for row in whole.rows}) == len(whole.rows)]
    key_column = (distinct or usable)[0]
    row = min(whole.rows, key=lambda r: _rank(seed, base["resource"] + ":" + canonical(r[key_column])[1]))
    key_value = canonical(row[key_column])[1]
    if slot(key_value, redactor) is None or not plain_pair(key_column, key_value, redactor):
        return None
    # As an answer is graded: case and spacing apart, and a number without the commas of its thousands.
    titles = _THOUSANDS.sub("", normal(f"{base['dataset_title']} \n {base['resource_title']}"))
    for column in sorted((c for c in columns if c != key_column), key=lambda c: _rank(seed, base["resource"] + ":" + c)):
        cell = canonical(row.get(column))
        if cell is None or re.search(rf"(?<!\w){re.escape(normal(cell[1]))}(?!\w)", titles):
            continue  # written in a title, as a word or number of its own
        if len({normal(value[1]) for value in (canonical(other.get(column)) for other in whole.rows) if value is not None}) < 2:
            continue  # one answer whatever the row
        return {**base, "key_column": key_column, "key_value": key_value, "column": column, "kind": cell[0]}
    return None


def generate(source, sampled, redactor, *, seed, per_template=PER_TEMPLATE):
    """(questions, skipped) for a run's sampled datasets. `skipped` says what could
    not be made a question, and why: [{"template", "resource", "reason"}]."""
    skipped, candidates = [], {template: [] for template in TEMPLATES}

    def skip(template, resource, reason):
        if len(skipped) < MAX_SKIPPED:
            skipped.append({"template": template, "resource": resource, "reason": reason})

    # Two handles can name one dataset: it is one candidate.
    datasets = list({entry.dataset.ref.key: entry for entry in sampled if entry.dataset is not None}.values())
    for entry in datasets:
        dataset = entry.dataset
        source.remember(dataset.ref.key, entry.got)
        for distribution in entry.distributions:
            key = distribution.ref.key
            if not valid_key(key):
                skip("table", None, "unmatched")
                continue
            whole = source.whole(key, dataset.ref.key)
            if isinstance(whole, Unread):
                if whole.reason != "no-table":
                    skip("table", key, whole.reason)
                continue
            titles = slot(dataset.title, redactor, empty=True), slot(distribution.title, redactor, empty=True)
            if None in titles:
                skip("table", key, "slot")
                continue
            base = {"dataset": dataset.ref.key, "resource": key, "dataset_title": titles[0], "resource_title": titles[1]}
            candidates["row-count"].append(base)
            columns = [name for name in whole.fields if slot(name, redactor) is not None and plain_pair(name, "x", redactor)]
            if not whole.rows:
                continue
            candidates["distinct-values"] += [{**base, "column": column} for column in columns]
            keyed = _keyed(base, whole, columns, seed, redactor)
            if keyed is not None:
                candidates["keyed-value"].append(keyed)
    listed = sorted(({"key": entry.dataset.ref.key, "title": slot(entry.dataset.title, redactor, empty=True)}
                     for entry in datasets), key=lambda entry: entry["key"])
    if len(listed) >= 2:
        held, _, reason = source.holdings([entry["key"] for entry in listed])
        if reason is not None:
            skip("column-holder", None, reason)
        elif any(entry["title"] is None for entry in listed):
            skip("column-holder", None, "slot")
        else:
            candidates["column-holder"] = [{"datasets": listed, "column": column} for column, holders in held.items()
                                           if len(holders) == 1 and slot(column, redactor) is not None
                                           and plain_pair(column, "x", redactor)]
    questions = []
    for template in TEMPLATES:
        made = {question.id: question for question in (make(template, inputs) for inputs in candidates[template])}
        made = sorted(made.values(), key=lambda q: _rank(seed, q.id))  # a column a portal lists twice is one question
        admitted = 0
        for question in made:
            if admitted >= per_template:
                break
            key = establish(question, source)
            if isinstance(key, Ungradable):
                skip(template, question.inputs.get("resource"), key.reason)
                continue
            questions.append(replace(question, fingerprint=fingerprint(question.id, key)))
            admitted += 1
    return questions, skipped


# -- the questions file -----------------------------------------------------------

def dump(questions, skipped, *, origin, platform, seed, generated, version, base_path="") -> str:
    """`base_path` is the path the portal is installed under. It is written only where there is one, so a file
    for a portal at the root of its host is the file it has always been; a file without it is of the root."""
    entries = []
    for question in questions:
        entries.append({"id": question.id, "template": question.template, "inputs": question.inputs,
                        "text": question.text, "kind": question.kind, "tolerance": None,
                        "fingerprint": question.fingerprint})
    document = {"format": FORMAT, "tool": {"name": "opendata-agent-check", "version": version}, "generated": generated,
                "portal": {"origin": origin, "platform": platform, **({"base_path": base_path} if base_path else {})},
                "seed": seed, "questions": entries,
                "skipped": list(skipped)}
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"


def _valid_inputs(template, inputs, redactor) -> bool:
    if not isinstance(inputs, dict) or tuple(sorted(inputs)) != tuple(sorted(_INPUTS[template])):
        return False
    if "column" in inputs and slot(inputs["column"], redactor) is None:
        return False
    if template == "column-holder":
        listed = inputs["datasets"]
        return (isinstance(listed, list) and 2 <= len(listed) <= 20 and all(
            isinstance(entry, dict) and sorted(entry) == ["key", "title"] and valid_key(entry["key"])
            and slot(entry["title"], redactor, empty=True) is not None for entry in listed)
            and len({entry["key"] for entry in listed}) == len(listed))
    if not (valid_key(inputs["dataset"]) and valid_key(inputs["resource"])):
        return False
    if any(slot(inputs[name], redactor, empty=True) is None for name in ("dataset_title", "resource_title")):
        return False
    if template == "keyed-value":
        return (inputs["kind"] in ("string", "number") and slot(inputs["key_column"], redactor) is not None
                and slot(inputs["key_value"], redactor) is not None
                and plain_pair(inputs["key_column"], inputs["key_value"], redactor))
    return True


def _hand(entry) -> Question:
    """A hand-written question: the operator's own text and answer."""
    text, kind, answer, tolerance = entry.get("text"), entry.get("kind"), entry.get("answer"), entry.get("tolerance")
    for value in (text, answer):
        try:
            isinstance(value, str) and value.encode("utf-8")
        except UnicodeEncodeError:  # half of a surrogate pair, written as an escape
            raise QuestionsError("a hand-written question holds text that is not valid Unicode") from None
    if not (isinstance(text, str) and 0 < len(text) <= HAND_TEXT and kind in KINDS):
        raise QuestionsError("a hand-written question needs a text of 1 to 1000 characters and a known kind")
    if kind in ("integer", "number"):
        cell = canonical(answer)
        if cell is None or cell[0] != "number" or (kind == "integer" and not cell[1].lstrip("-").isdigit()):
            raise QuestionsError("a hand-written question's answer does not fit its kind")
        written = cell[1]
    elif isinstance(answer, str) and 0 < len(answer) <= HAND_TEXT and answer.isprintable() and answer == answer.strip():
        written = answer  # one line with no space at either end: what an answer line can carry
    else:
        raise QuestionsError("a hand-written question's answer does not fit its kind")
    if tolerance is not None:
        allowed = canonical(tolerance) if kind == "number" and not isinstance(tolerance, (bool, str)) else None
        if allowed is None or not 0 <= Decimal(allowed[1]) < 1:
            raise QuestionsError("a tolerance is a number from 0 up to 1, for a question of kind number")
        tolerance = allowed[1]  # as written: 0.01 and 0.010000000000000000001 are two questions
    key = Key(kind, written, accept=(written, written) if kind == "key" else (), tolerance=tolerance)
    identity = question_id(HAND, {"text": text, "kind": kind, "answer": written, "tolerance": tolerance})
    return Question(id=identity, template=HAND, kind=kind, sentence=text, fingerprint=fingerprint(identity, key), hand=key)


def load(data: bytes, *, origin, platform, redactor) -> list:
    """The questions of a file, for this portal. Nothing in the file is taken on
    trust: a generated question is rebuilt from its template and inputs, and a
    file that says otherwise is refused."""
    document = jsonio.loads(data, limit=MAX_FILE_BYTES, exact=True)  # a hand-written decimal is kept as written
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise QuestionsError("not a questions file of format " + FORMAT)
    portal = jsonio.as_dict(document.get("portal"))
    if portal.get("origin") != origin or portal.get("platform") != platform:
        raise QuestionsError("the questions file was made for another portal or platform")
    entries = document.get("questions")
    if not isinstance(entries, list) or not 0 < len(entries) <= MAX_QUESTIONS:
        raise QuestionsError(f"a questions file holds 1 to {MAX_QUESTIONS} questions")
    questions = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise QuestionsError("a question is not an object")
        template = entry.get("template")
        if template == HAND:
            questions.append(_hand(entry))
            continue
        if template not in TEMPLATES or not _valid_inputs(template, entry.get("inputs"), redactor):
            raise QuestionsError("a question's template or inputs are not ones this tool writes")
        question = make(template, entry["inputs"])
        mark = entry.get("fingerprint")
        if (entry.get("id") != question.id or entry.get("text") != question.text or entry.get("kind") != question.kind
                or entry.get("tolerance") is not None
                or not (isinstance(mark, str) and len(mark) == 64 and all(c in "0123456789abcdef" for c in mark))):
            raise QuestionsError("a question does not match its template and inputs: the file was edited")
        questions.append(replace(question, fingerprint=mark))
    if len({question.id for question in questions}) != len(questions):
        raise QuestionsError("two questions have the same id")
    return questions
