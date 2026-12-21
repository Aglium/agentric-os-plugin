"""How a source of events hands out many at once (`batch` in stand-in.yaml): written from the ordinary examples of the
stand-in, and what is missing said in plain words where they do not say enough.

The connections' program plays many events at once and a restart with it, and a source without it fails. One event is
written with its number in it (${n}); what differs between two examples is what gets the number. How a system that is
asked for its events hands them out (from which place, how many) is never guessed: a system described kinder than it is
hides events that get lost. That is read in its documentation and said by whoever builds the connection.
"""
import copy
import json
import re

SITUATIONS = ("eventsAllArrive", "goesOnAfterRestart")
PLACE = re.compile(r"\$\{(?:(\d+)\+)?n\}")
TIME = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d)\d")
DAY = re.compile(r"^(\d{4}-\d\d-)\d\d$")


class Unsaid(Exception):
    """What the examples do not say: `what` in words, `to_do` what to add."""

    def __init__(self, what, to_do):
        super().__init__(what)
        self.what, self.to_do = what, to_do


def needed(schema):
    """Whether the installation's connections' program plays many events at once: an older one knows no `batch`."""
    return any(s.get("key") == SITUATIONS[0] for s in schema.file("contract-set.json").get("situations") or [])


def with_batches(schema, stand_in):
    """The stand-in with `batch` written for each source it can be written for, and what was written, in words, for whoever
    builds the connection to hold against the system's documentation. What was given is never changed, only added to."""
    events = stand_in.get("events") if isinstance(stand_in, dict) else None
    if not isinstance(events, dict) or not needed(schema):
        return stand_in, []
    stand_in = copy.deepcopy(stand_in)
    written = []
    for name, source in stand_in["events"].items():
        if not isinstance(source, dict) or source.get("checkedBy"):
            continue
        given = source.get("batch")
        if given is None and source.get("called") is None:
            continue  # asked for: how it hands them out has to be said first
        if given is not None and (not isinstance(given, dict) or _whole(given)):
            continue
        try:
            made = from_examples(source)
        except Unsaid:
            continue
        given = given or {}
        if any(k in given for k in ("event", "answer", "request")):
            # a part written by hand is not mixed with another numbering: only the whole of the three is filled in
            continue
        source["batch"] = dict(made, **given)
        one = made.get("request") or made["answer"]
        many = "${events}" in json.dumps(one.get("body"))
        written.append({"events": name, "batch": source["batch"], "said":
                        "Written from the examples: %s. Hold it against the system's documentation, and correct it where "
                        "the system does otherwise." % ("many events come in one %s" if many else "each event comes in a %s of its own")
                        % ("call" if made.get("request") else "answer")})
    return stand_in, written


def _whole(batch):
    return "event" in batch and "gives" in batch and ("answer" in batch or "request" in batch)


def lacking(schema, description, stand_in, sources, routes, report):
    """Says in the report what keeps many events at once and a restart from being checked, or makes the check worth little."""
    if not sources or not needed(schema):
        return
    given = (stand_in or {}).get("events") if isinstance(stand_in, dict) else None
    given = given if isinstance(given, dict) else {}
    for name, source in sources.items():
        label = source.get("label") or name
        at = "standIn.events[%s]" % name
        said = given.get(name)
        if stand_in is None:
            report.leave("standIn", "The connection tells of events (“%s”), and no stand-in is given here. Without one that says "
                         "how the system gives them the connection does not pass its check, because nobody saw whether it "
                         "loses any" % label,
                         "write the stand-in from the system's documentation, with the source under events and its batch; "
                         "leave it out only when the connection already has one that says so")
        elif not isinstance(said, dict):
            report.leave(at, "The stand-in does not say how the system gives the events of “%s”, so the connection does not "
                             "pass its check" % label,
                         "say it under events of the stand-in: how it is asked or calls, three ordinary events and batch")
        elif said.get("checkedBy"):
            report.warn(at + ".checkedBy", "That test has to put many events through at once and go on after a restart, and to "
                                           "name both situations (%s), such as in the names of its methods: else the source "
                                           "fails" % " and ".join(SITUATIONS))
        elif not isinstance(said.get("batch"), dict) or not _whole(said["batch"]):
            _say_what_is_missing(at, label, said, report)
        else:
            _look_at(at, label, source, said, routes, description, report)


def _say_what_is_missing(at, label, said, report):
    fails = "How the system hands out many events of “%s” at once is not said (batch), so the connection does not pass " \
            "its check: one that takes only the last event of an answer would go unnoticed" % label
    batch = said.get("batch") if isinstance(said.get("batch"), dict) else {}
    if any(k in batch for k in ("event", "answer", "request", "gives")):
        lacks = [w for k, w in (("event", "event (one event with its number, ${n})"), ("gives", "gives (the event that has to arrive)"))
                 if k not in batch]
        if "answer" not in batch and "request" not in batch:
            lacks.append("request (what the system sends)" if said.get("called") is not None else "answer (what the system answers, with \"${events}\")")
        report.problem(at + ".batch", "says only a part. It still needs %s; or leave out event, %s and gives, and they are written from "
                       "the ordinary examples" % (", ".join(lacks), "request" if said.get("called") is not None else "answer"))
        return
    try:
        made = from_examples(said)
    except Unsaid as unsaid:
        report.leave(at + ".batch", "%s. It cannot be written from the examples either: %s" % (fails, unsaid.what), unsaid.to_do)
        return
    places = _places(made["event"])
    report.leave(at + ".batch", "%s. The event itself can be written from the examples; what they do not say is from which "
                 "event on the system gives them when it is asked again" % fails,
                 "read in the system's documentation how it is asked for what is new, and say it as batch: {from: {query: <the "
                 "value of the question, or field: of its body>, after: “%s”}} when it gives only the events after that place, "
                 "first in place of after when it gives the event at that place too, with forgets: true when it then drops the "
                 "earlier ones, and limit: {query: <name>, most: <number>} when it gives only so many at once. Only a system "
                 "that gives every event each time it is asked gets batch: {}. The rest is written for you"
                 % (places[0] if places else "<the event's place, with ${n}>"))


def _look_at(at, label, source, said, routes, description, report):
    """A whole batch: whether it is many different events of the source, given the way the source is received."""
    batch, called = said["batch"], said.get("called") is not None
    at += ".batch"
    if not PLACE.search(json.dumps(batch["event"])):
        report.problem(at + ".event", "has no number in it (${n}), so all events would be one and the same: put it where the "
                                      "system's events differ, such as the id")
    if called and "answer" in batch:
        report.problem(at + ".answer", "is what a system answers when it is asked, but this one calls the connection (called): say request")
    if not called and "request" in batch:
        report.problem(at + ".request", "is what a system sends when it calls the connection, but this one is asked: say answer")
    part = "request" if "request" in batch else "answer"
    body = json.dumps((batch.get(part) or {}).get("body") if isinstance(batch.get(part), dict) else None)
    if '"${events}"' not in body and '"${event}"' not in body:
        report.problem("%s.%s.body" % (at, part), "says nowhere where the events stand: put \"${events}\" where the list of them is, or "
                                                  "\"${event}\" where the one is when they come one at a time")
    offered = source.get("events") or []
    for event in batch["gives"] if isinstance(batch["gives"], list) else [batch["gives"]]:
        kind = event.get("type") if isinstance(event, dict) else None
        if kind and offered and kind not in offered:
            report.problem(at + ".gives", "is “%s”, which “%s” does not tell of: %s" % (kind, label, ", ".join(map(str, offered))))
    asked_from = batch.get("from")
    if called:
        return
    if isinstance(asked_from, dict):
        template = asked_from.get("first") or asked_from.get("after")
        if isinstance(template, str) and not PLACE.search(template):
            report.problem(at + ".from", "names the same place for every event: write it with the event's number, as in its id")
        elif isinstance(template, str):
            values = {str(filled(p, 0)) for p in _places(batch["event"])}
            if values and str(filled(template, 0)) not in values:
                report.warn(at + ".from", "The place “%s” is in no value of the event, so the connection cannot learn it from the event: "
                                          "right only when the answer says it (\"${last}\")" % template)
    elif _uses_cursor(source, routes, description):
        report.warn(at + ".from", "Unsaid, the system gives every event each time it is asked, but the routes ask on from a cursor: "
                                  "say from which place it gives them, else a cursor that moves too far is not seen")


def _uses_cursor(source, routes, description):
    start = "direct:%s.%s" % (description.get("connector"), source.get("operation"))
    for entry in routes if isinstance(routes, list) else []:
        route = entry.get("route") if isinstance(entry, dict) else None
        if isinstance(route, dict) and isinstance(route.get("from"), dict) and route["from"].get("uri") == start:
            return bool(re.search(r"\bcursor\b", json.dumps(route["from"].get("steps"))))
    return False


def filled(template, n):
    """A text of a batch with the event's number in it."""
    return PLACE.sub(lambda m: str(int(m.group(1) or 0) + n), template) if isinstance(template, str) else template


def _places(event):
    """The numbered values of an event, those that count on their own (${41+n}) first: where a system is likely asked from."""
    found = [v for _, v in _leaves(event) if isinstance(v, str) and PLACE.search(v)]
    return sorted(found, key=lambda v: 0 if PLACE.fullmatch(v) else 1)


# --- one event with its number, from two ordinary examples -----------------------------------------------------

def from_examples(source):
    """event, answer or request, and gives, from two ordinary examples about one subject: what differs between them is
    what gets the number. Raises Unsaid with what they lack."""
    called = source.get("called") is not None
    part = "request" if called else "answer"
    usable = [e for e in source.get("ordinary") or [] if isinstance(e, dict) and isinstance(e.get("gives"), dict)
              and isinstance(e.get(part), dict) and isinstance(e[part].get("body"), (dict, list)) and not e.get("also")]
    if any(isinstance(e, dict) and e.get("also") for e in source.get("ordinary") or []):
        raise Unsaid("each event needs another request (also)", "write the whole batch: one event with ${n} for its number, %s, also with "
                     "${n} in it, and gives" % part)
    pairs = [(a, b) for i, a in enumerate(usable) for b in usable[i + 1:] if a["gives"].get("type") == b["gives"].get("type")]
    if not pairs:
        raise Unsaid("it takes two ordinary examples of one kind of event, each giving one event and with its %s as JSON"
                     % ("call" if called else "answer"),
                     "add a second ordinary event of the same kind about the same subject")
    first, second = next(((a, b) for a, b in pairs if a["gives"].get("subjectId") == b["gives"].get("subjectId")), pairs[0])
    body, other = first[part]["body"], second[part]["body"]
    where = _where_the_event_is(body, other)
    if where is None and not called:
        raise Unsaid("the two examples do not differ in one place of a list only, so it is not seen where the list of events stands",
                     "write the whole batch: one event with ${n} for its number, the answer with \"${events}\" where the list stands "
                     "(\"${last}\" and \"${more}\" where it says where to go on from and whether more wait), from, and gives")
    event, different = (_at(body, where + [0]), _at(other, where + [0])) if where is not None else (body, other)
    numbered = {}
    event = _numbered(event, different, numbered)
    if not numbered:
        raise Unsaid("the two examples say the same, so nothing tells one event from another",
                     "give the second ordinary event an id, a time or a text of its own, as the system would")
    gives = _what_arrives(first["gives"], second["gives"], numbered)
    if not PLACE.search(json.dumps(gives)):
        raise Unsaid("what arrives (gives) differs in nothing that can be told from the event",
                     "say in gives of both examples a detail that differs, such as eventId or the text in payload")
    made = {"event": event, part: copy.deepcopy(first[part]), "gives": gives}
    if where is None:
        made[part]["body"] = "${event}"
    elif not where:
        made[part]["body"] = "${events}"
    else:
        _at(made[part]["body"], where[:-1])[where[-1]] = "${events}"
    return made


def _at(value, path):
    for key in path:
        value = value[key]
    return value


def _where_the_event_is(a, b):
    """The path of the innermost list of one that holds everything in which the two bodies differ; None when none does."""
    found, path = None, []
    while True:
        if isinstance(a, list) and isinstance(b, list) and len(a) == len(b) == 1:
            found, step = list(path), 0
        elif isinstance(a, dict) and isinstance(b, dict) and set(a) == set(b):
            differ = [k for k in a if a[k] != b[k]]
            if len(differ) != 1:
                return found
            step = differ[0]
        else:
            return found
        path.append(step)
        a, b = a[step], b[step]


def _same_kind(a, b):
    return type(a) is type(b)


def _numbered(a, b, numbered):
    """The event a with a number wherever b says otherwise; what was numbered is kept: {value as it was: with its number}."""
    if isinstance(a, dict):
        return {k: _numbered(v, b[k], numbered) if isinstance(b, dict) and k in b else copy.deepcopy(v) for k, v in a.items()}
    if isinstance(a, list):
        same = isinstance(b, list) and len(a) == len(b)
        return [_numbered(v, b[i], numbered) if same else copy.deepcopy(v) for i, v in enumerate(a)]
    if a == b or not _same_kind(a, b):
        return a
    template = _template(a)
    if template is None:
        return a
    numbered[(type(a), a)] = template
    return template


def _template(value):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    if isinstance(value, int):
        return "${%d+n}" % value if value >= 0 else None
    if "${" in value:
        return None
    if TIME.match(value):
        return TIME.sub(lambda m: m.group(1) + "${n}", value)
    if DAY.match(value):
        return DAY.sub(lambda m: m.group(1) + "1${n}", value)
    if re.search(r"\d", value):
        return re.sub(r"\d(?=\D*$)", "${n}", value)
    # words with a space are a text somebody wrote; one word may be a state the system knows, so it stays
    return value + " ${n}" if " " in value.strip() else None


def _what_arrives(gives, other, numbered):
    """What has to arrive of an event, with its number where the event has it. A detail that differs between the examples
    and cannot be told from the event is left out, never guessed."""
    said = {}
    for key, value in gives.items():
        if key == "payload" and isinstance(value, dict):
            payload = _what_arrives(value, other.get(key) if isinstance(other.get(key), dict) else {}, numbered)
            if payload:
                said[key] = payload
        elif not isinstance(value, (dict, list)):
            if (type(value), value) in numbered:
                said[key] = numbered[(type(value), value)]
            elif key in other and other[key] == value:
                said[key] = value
    return said


def _leaves(value, path=()):
    if isinstance(value, dict):
        for k, v in value.items():
            for leaf in _leaves(v, path + (k,)):
                yield leaf
    elif isinstance(value, list):
        for i, v in enumerate(value):
            for leaf in _leaves(v, path + (i,)):
                yield leaf
    else:
        yield path, value
