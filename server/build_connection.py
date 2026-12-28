"""Builds a connection (its description, connector.yaml, and its routes in Camel's YAML DSL) and checks it the way the
installation and the connections' program will, before anybody tries it.

A connection is given as data: the description as an object shaped like connector.yaml, the routes as a list shaped
like Camel's YAML DSL. It is checked against the schema: the description's format and what holds it together, the
routes against Camel's own YAML DSL schema and catalog (every address, every option), and both against the contract
the routes keep with the platform (a route for every operation, settings named and never written in, refusals,
events, no code in routes, pages and webhooks only for a connection that serves them), and for what Camel itself would
refuse when the routes start: a ! simple does not take in a condition, a }} or {{ that closes or opens no setting. What
is wrong is said with where it is; YAML is written only from what passed.
"""
import re

import build_batch
import schema_check
import yaml_out
from build_workflow import Report

PLACE = re.compile(r"\{\{(\?)?([^}:]+)(:[^}]*)?\}\}")
SCRIPTS = {"groovy", "js", "java", "joor", "python", "mvel", "ognl", "spel", "csimple", "datasonnet"}
ENDPOINT_STEPS = {"to", "toD", "enrich", "pollEnrich", "wireTap", "poll"}
NESTED = ("steps", "when", "otherwise", "doCatch", "doFinally")
# what the not-sign may begin in a condition of Camel's simple language (4.14), each after a space: !=, !=~, !contains...
NOT_OPERATOR = re.compile(r"(?<=\s)!(=~|=|contains|~~|regex|in|is|range)(?=\s)")


def check(schema, description, routes, stand_in=None):
    """What is wrong with a connection and what is worth knowing, as a report. stand_in: its stand-in.yaml as an object,
    when there is one."""
    report = Report()
    if stand_in is not None and isinstance(description, dict):
        _check_stand_in(schema, description, stand_in, report)
    if isinstance(description, dict):
        build_batch.lacking(schema, description, stand_in, _sources(description), routes, report)
    if not isinstance(description, dict):
        report.problem("description", "has to be the description as an object, shaped like connector.yaml")
        return report
    for where, what in schema_check.problems(schema.file("connector.schema.json"), description):
        report.problem("description" + ("." + where if where else ""), what)
    _hold_together(schema, description, report)
    if serves_pages(description):
        report.warn("description.serves", "Once its program is started, people and other systems reach it at %s of the "
                                          "installation's address: a route from platform-http:/<path> answers %s<path>, "
                                          "and is told that prefix in the header X-Forwarded-Prefix, to write its links "
                                          "with. Ids with a slash go in the query, not in the path"
                    % (served_path(description), served_path(description)))
    if routes is None:
        report.warn("routes", "There are no routes: the connection's program has to come from elsewhere, and says itself what it offers")
        return report
    if not isinstance(routes, list):
        report.problem("routes", "have to be a list of routes, shaped like Camel's YAML DSL: [{route: {id, from: {uri, steps}}}]")
        return report
    for where, what in schema_check.problems(schema.file("camel/yaml-dsl.schema.json"), routes, scalars_as_text=True):
        report.problem("routes" + where if where.startswith("[") else "routes." + where, what)
    _routes_keep_the_contract(schema, description, routes, report)
    return report


def serves_pages(description):
    """Whether the connection answers requests from outside the installation (serves: http)."""
    return isinstance(description, dict) and description.get("serves") == "http"


def served_path(description):
    """Where a connection that serves pages is reached, at the installation's own address."""
    return "/connections/%s/" % (description.get("connector") or "<connector>")


def refusals(description):
    """The refusals each operation names, {operation: [{status, reason, when}]}, for the operations that name any."""
    named = {}
    for o in _named((description or {}).get("operations") or [] if isinstance(description, dict) else []):
        listed = [r for r in o.get("refuses") or [] if isinstance(r, dict) and r.get("status") and r.get("reason")]
        if listed:
            named[o["name"]] = listed
    return named


def operations(description):
    """The operations a description declares, {name: its declaration}."""
    return {o["name"]: o for o in _named((description or {}).get("operations") or [] if isinstance(description, dict) else [])}


def refusals_said(listed):
    """The refusals an operation names, in words: REJECTED_SIGNED_OUT (when the account was signed out), ..."""
    return ", ".join("%s_%s%s" % (r.get("status"), r.get("reason"), " (%s)" % r["when"] if r.get("when") else "")
                     for r in listed) or "none"


def files(description, routes, stand_in=None):
    """The connection's files as text: connector.yaml, the routes and, when there is one, stand-in.yaml."""
    written = {"connector.yaml": "# What this connection offers. Built with the agentric-os plugin.\n" + yaml_out.dump(description)}
    if routes is not None:
        written["routes/%s.camel.yaml" % description.get("connector")] = yaml_out.dump(routes)
    if stand_in is not None:
        written["stand-in.yaml"] = ("# How the system answers, for the contract set. Every value is made up: no secret, "
                                    "nothing of a customer.\n" + yaml_out.dump(stand_in))
    return written


# --- the stand-in and the contract set ---------------------------------------------------------------------------

def _check_stand_in(schema, description, stand_in, report):
    """A stand-in of the connection's system (stand-in.yaml): its format, and that it speaks of what the description
    says: its operations, the refusals they name, the settings it lists."""
    for where, what in schema_check.problems(schema.file("stand-in.schema.json"), stand_in):
        report.problem("standIn" + ("." + where if where else ""), what)
    if not isinstance(stand_in, dict):
        return
    declared = operations(description)
    for source in _sources(description).values():
        # the operation a source is asked with is called like any other, listed among the operations or not
        if source.get("operation"):
            declared.setdefault(source["operation"], {"name": source["operation"], "kind": "read"})
    settings = set(description.get("configuration") or []) | set(description.get("optionalConfiguration") or [])
    address = stand_in.get("address")
    for key in [address] if isinstance(address, str) else address if isinstance(address, list) else []:
        if key not in settings:
            report.problem("standIn.address", "puts the stand-in's address into “%s”, which the description lists neither "
                                              "under configuration nor under optionalConfiguration" % key)
    for key in stand_in.get("settings") or {}:
        if key not in settings:
            report.warn("standIn.settings", "gives “%s”, which the description does not list, so no route reads it" % key)
    named = refusals(description)
    for name, answer in (stand_in.get("operations") or {}).items():
        at = "standIn.operations[%s]" % name
        if name not in declared:
            report.problem(at, "is not an action the description offers: %s" % (", ".join(sorted(declared)) or "none"))
            continue
        if not isinstance(answer, dict):
            continue
        if answer.get("twice") is not None and declared[name].get("kind") == "read":
            report.warn(at + ".twice", "“%s” only reads, so a repeat is never judged: twice says nothing for it" % name)
        offered = set(declared[name]["arguments"]) if isinstance(declared[name].get("arguments"), dict) else set()
        files = declared[name].get("takesFiles") if isinstance(declared[name].get("takesFiles"), dict) else {}
        for where, text in _texts(answer.get("request"), at + ".request"):
            for arg in re.findall(r"\$\{arg\.([^}.\[]+)", text):
                if arg in files:
                    report.warn(where, "says “${arg.%s}”, which are files: here that is a list of their names, never what is in them, so a "
                                       "request that carries the files is not taken for it. Leave it out of request: what is in each file "
                                       "is looked for in what was sent" % arg)
            for arg in re.findall(r"\$\{arg\.([^}.]+)", text) if offered else []:
                if arg not in offered:
                    report.problem(where, "says “${arg.%s}”, which is not an argument of “%s”: %s" % (arg, name, ", ".join(sorted(map(str, offered)))))
        listed = {r.get("reason") for r in named.get(name) or []}
        for given in answer.get("refuses") or []:
            if isinstance(given, dict) and given.get("reason") not in listed:
                report.problem(at + ".refuses", "answers the refusal “%s”, which the description does not name for “%s” "
                                                "(it names: %s)" % (given.get("reason"), name,
                                                                     ", ".join(sorted(r for r in listed if r)) or "none"))
    _check_events_given(description, stand_in, settings, report)
    if stand_in.get("checkedBy") and stand_in.get("operations"):
        report.warn("standIn.checkedBy", "says a test checks the connection instead of the situations, so the answers it "
                                         "gives the operations are not used")


def _sources(description):
    return {s["name"]: s for s in _named(description.get("eventSources") or [])}


def _check_events_given(description, stand_in, settings, report):
    """How the stand-in gives the events of each source: a source the description has, received the way it is."""
    sources = _sources(description)
    given = stand_in.get("events")
    for name, source in (given.items() if isinstance(given, dict) else []):
        at = "standIn.events[%s]" % name
        if name not in sources:
            report.problem(at, "is not a source of events of the description: %s" % (", ".join(sorted(sources)) or "it has none"))
            continue
        if not isinstance(source, dict) or source.get("checkedBy"):
            continue
        if source.get("called") is not None and not serves_pages(description):
            report.problem(at, "is given by the system calling the connection (called), but the description does not say serves: http, "
                               "so nothing can call it")
        if source.get("called") is not None and sources[name].get("operation"):
            report.problem(at, "is given by the system calling the connection (called), but the description says it is asked for with "
                               "“%s”: say asked" % sources[name]["operation"])
        signature = source["called"].get("signature") if isinstance(source.get("called"), dict) else None
        if isinstance(signature, dict) and signature.get("secret") not in settings:
            report.problem(at + ".called.signature", "is made with the setting “%s”, which the description does not list" % signature.get("secret"))
        _check_always_sent(at, source, report)
        left_out = sources[name].get("leavesOut") or {}
        for i, example in enumerate(source.get("unsupported") or []):
            key = example.get("leftOut") if isinstance(example, dict) else None
            if key and key not in left_out:
                report.problem("%s.unsupported[%d]" % (at, i), "is left out as “%s”, which the description does not name under leavesOut of "
                                                               "this source: say it there, in words for the people who choose the events" % key)


def _check_always_sent(at, source, report):
    """What the stand-in says the system always sends: a part an ordinary example has, named as the check names it
    (items[].customer.email), with where that is known from. The installation's check takes the author's word for it."""
    always = source.get("alwaysSent")
    if not isinstance(always, dict):
        return
    said = set()
    for example in source.get("ordinary") or []:
        if isinstance(example, dict):
            body = (example.get("request") if "request" in example else example.get("answer")) or {}
            _parts(body.get("body") if isinstance(body, dict) else None, "", said)
    for key, where in always.items():
        if key not in said:
            near = sorted(one for one in said if one.startswith(key.rsplit(".", 1)[0] + ".") and one != key)[:6]
            report.problem("%s.alwaysSent[%s]" % (at, key), "no ordinary example has it, so there is nothing to say it of; name it as the "
                                                            "check names it" + (", such as " + ", ".join(near) if near else ""))
        if not isinstance(where, str) or not where.strip():
            report.problem("%s.alwaysSent[%s]" % (at, key), "say where it is known from: the page of the system's documentation that "
                                                            "says so, or how it was checked")


def _parts(value, at, said):
    """Each part of what the system says, as the check names it: names joined by dots, a list as []."""
    if at:
        said.add(at)
    if isinstance(value, dict):
        for key, inner in value.items():
            _parts(inner, (at + "." if at else "") + key, said)
    elif isinstance(value, list):
        for inner in value:
            _parts(inner, at + "[]", said)


def _events_in_set(source, given, situations):
    """Which situations of receiving will run for a source of events, which stay unchecked, with what to do, and which
    fail as the stand-in is: many events at once and a restart, without its batch."""
    name, will, left, fails = source["name"], [], [], []
    if given.get("checkedBy"):
        return ["Checked by the test %s" % given["checkedBy"]], [], []

    def one(key, runs, to_do, what=None):
        said = situations[key]["said"] + (": %s" % what if what else "")
        if runs:
            will.append(said)
        else:
            left.append({"said": said, "toDo": to_do})

    def gives(example):
        return [e for e in (example.get("gives") if isinstance(example.get("gives"), list) else [example.get("gives")]) if isinstance(e, dict)]

    ordinary = [e for e in given.get("ordinary") or [] if isinstance(e, dict)]
    events = [e for example in ordinary for e in gives(example)]
    example = "give an ordinary example in the stand-in, under events of “%s”" % name
    for event in source.get("events") or []:
        one("eventArrives", any(e.get("type") == event for e in events), "%s, that gives “%s”" % (example, event), event)
    one("eventNotSupported", given.get("unsupported"), "say in the stand-in, under unsupported of “%s”, what the system also sends and "
        "the connection does not pass on, and name it under leavesOut of the source" % name)
    one("eventTwice", ordinary, example)
    one("eventsDiffer", len(ordinary) > 1, "give two ordinary examples about one subject and two about different ones, under events of “%s”" % name)
    if not source.get("operation"):
        one("eventNotTaken", ordinary, example)
        one("receivingStops", ordinary, example)
    for key in build_batch.SITUATIONS:
        if key in situations:
            (will if given.get("batch") else fails).append(situations[key]["said"])
    return will, left, fails


def contract_set(schema, description, stand_in=None):
    """Which situations of the contract set (contract-set.json) the connections' program will run on this connection
    against a stand-in of its system, and which will stay unchecked and why, worked out without running anything."""
    contract = schema.file("contract-set.json")
    situations = {s["key"]: s for s in contract["situations"]}
    stand_in = stand_in if isinstance(stand_in, dict) else {}
    if stand_in.get("checkedBy"):
        said = "Checked by the test %s instead of the situations against a stand-in." % stand_in["checkedBy"]
        given = stand_in.get("events") if isinstance(stand_in.get("events"), dict) else {}
        apart = [s.get("label") or n for n, s in _sources(description).items() if not given.get(n)]
        if apart and build_batch.needed(schema):
            said += (" That speaks for its actions only: it does not pass until events of the stand-in say how “%s” gives its "
                     "events, or name the test that checks it." % "”, “".join(apart))
        return {"said": said}
    answers = stand_in.get("operations") or {}
    named = refusals(description)
    by_operation, runs, unchecked, failing = [], 0, 0, 0
    for name, declared in operations(description).items():
        given = answers.get(name) if isinstance(answers.get(name), dict) else {}
        will, left = [], []
        for key in ("refuses", "notFound", "noAnswer", "unreadable", "signInRefused"):
            will.append(situations[key]["said"])
        if given.get("answer") is not None:
            will.append(situations["answers"]["said"])
        else:
            left.append({"said": situations["answers"]["said"], "toDo": "say in the stand-in what the system answers "
                                                                      "“%s” when all is well" % name})
        if declared.get("arguments"):
            if given.get("answer") is not None:
                will.append(situations["sent"]["said"])
            else:
                left.append({"said": situations["sent"]["said"], "toDo": "say in the stand-in what the system answers “%s”, and in "
                                                                       "its request where each argument goes (${arg.<name>}; never the files "
                                                                       "it takes: they are looked for in what was sent)" % name})
        if declared.get("kind") != "read" and declared.get("repeatable") is not False:
            if given.get("answer") is not None:
                will.append(situations["repeated"]["said"])
            else:
                left.append({"said": situations["repeated"]["said"], "toDo": "say in the stand-in what the system answers "
                                                                           "“%s”, and with twice what it answers the "
                                                                           "same change a second time" % name})
        answered = {r.get("reason") for r in given.get("refuses") or [] if isinstance(r, dict)}
        for refusal in named.get(name) or []:
            said = "%s: %s" % (situations["namedRefusal"]["said"], refusal.get("when") or refusal.get("reason"))
            if refusal.get("reason") in answered:
                will.append(said)
            else:
                left.append({"said": said, "toDo": "say in the stand-in, under refuses of “%s”, what the system answers "
                                                   "for %s" % (name, refusal.get("reason"))})
        runs += len(will)
        unchecked += len(left)
        entry = {"operation": declared.get("label") or name, "willRun": will}
        if left:
            entry["unchecked"] = left
        by_operation.append(entry)
    events = stand_in.get("events") if isinstance(stand_in.get("events"), dict) else {}
    for name, source in _sources(description).items():
        will, left, fails = _events_in_set(source, events.get(name) if isinstance(events.get(name), dict) else {}, situations)
        runs += len(will)
        unchecked += len(left)
        failing += len(fails)
        by_operation.append(dict({"events": source.get("label") or name, "willRun": will}, **dict(
            {"unchecked": left} if left else {}, **({"willFail": fails} if fails else {}))))
    said = ("Not run yet: %d situation%s will be run against a stand-in of the system when the installation takes the "
            "connection, and %d will stay unchecked until the stand-in says what they need." % (
                runs, "" if runs == 1 else "s", unchecked) if unchecked else
            "Not run yet: all %d situations will be run against a stand-in of the system when the installation takes "
            "the connection." % runs)
    if failing:
        said += (" %d will fail: how the system hands out many events at once is not said (batch), and a connection that "
                 "tells of events does not pass without it." % failing)
    if not stand_in:
        said += " There is no stand-in (stand-in.yaml) yet: write one from the system's documentation."
    return {"said": said, "operations": by_operation}


# --- the description -------------------------------------------------------------------------------------------

def _named(items):
    return [item for item in items if isinstance(item, dict) and isinstance(item.get("name"), str)]


def _listed(description, key):
    """The settings a description lists under key; none when it is not written as a list, which is said elsewhere."""
    return description[key] if isinstance(description.get(key), list) else []


def _hold_together(schema, description, report):
    operations = _named(description.get("operations") or [])
    names = [o["name"] for o in operations]
    reads = {o["name"] for o in operations if o.get("kind") == "read"}
    # the operation a source is pulled with is one of its reads, whether or not operations lists it
    reads |= {s["operation"] for s in description.get("eventSources") or [] if isinstance(s, dict) and s.get("operation")}
    for name in set(n for n in names if names.count(n) > 1):
        report.problem("description.operations", "The action “%s” is listed twice. Keep one" % name)
    for o in operations:
        at = "description.operations[%s]" % o["name"]
        command = o.get("kind") != "read"
        if not o.get("label") and not o.get("description"):
            report.warn(at, "has no label or description, so people will see its bare name")
        redo = o.get("redo")
        if command and redo is None:
            report.warn(at, "does not say what doing it again means (redo: sets | creates | sends): it will not be done again when a case is redone from a step")
        if "undo" in o:
            report.problem(at, "says what cancels it (undo) beside redo, where it is not read, so it would be taken as one that cannot "
                               "be cancelled. Put it inside: redo: {kind: creates, undo: {operation: ..., arguments: {...}}}")
        if not command and redo is not None:
            report.warn(at, "only looks something up, so redo says nothing for it")
        if isinstance(redo, dict):
            undo = (redo.get("undo") or {}).get("operation")
            if undo and undo not in names:
                report.problem(at, "is to be cancelled with “%s”, which is not among its actions" % undo)
        outside = o.get("changesOutside")
        if outside is not None and not command:
            report.warn(at, "only looks something up, so changesOutside says nothing for it")
        elif outside is False and (redo.get("kind") if isinstance(redo, dict) else redo) == "sends":
            report.problem(at, "is said to change nothing outside (changesOutside: false) and to send something that cannot be taken back (redo: sends). "
                               "An action that changes nothing outside is really done in a test run: take changesOutside: false away when it sends anything")
        taken = o.get("takesFiles")
        if taken and not command:
            report.problem(at, "only looks something up, and only an action that changes something can be given files of the case: take takesFiles away")
        if command and isinstance(taken, dict) and taken and not o.get("takes"):
            report.warn(at, "takes files and does not say how long it may take, so it has 15 seconds with fetching them, and larger files "
                            "do not come in time. Say takes, such as takes: 3m: fetching has a third of it")
        arguments = o.get("arguments") if isinstance(o.get("arguments"), dict) else {}
        for argument, said in (taken.items() if isinstance(taken, dict) else []):
            if argument not in arguments:
                report.problem(at + ".takesFiles", "takes files as “%s”, which is not among its arguments. Add it there with a few words on "
                                                   "what it is" % argument)
            setting = said.get("setting") if isinstance(said, dict) else None
            if setting and setting not in _listed(description, "configuration") + _listed(description, "optionalConfiguration"):
                report.problem(at + ".takesFiles", "is said to be limited by the setting “%s”, which the description does not list. Add it to "
                                                   "optionalConfiguration" % setting)
        if not command and o.get("repeatable") is not None:
            report.warn(at, "only looks something up, which is always harmless to send again, so repeatable says nothing for it")
        reasons = [r.get("reason") for r in o.get("refuses") or [] if isinstance(r, dict) and r.get("reason")]
        for reason in sorted(set(r for r in reasons if reasons.count(r) > 1)):
            report.problem(at + ".refuses", "names the refusal “%s” twice: a reason is said once within its action, "
                                            "under one status, since a workflow catches it by its reason" % reason)
        for r in o.get("refuses") or []:
            if isinstance(r, dict) and isinstance(r.get("when"), str) and not r["when"].strip():
                report.problem(at + ".refuses", "says nothing of when the system refuses with “%s”: write it in plain "
                                                "words a person and an agent act on, such as “the account was signed "
                                                "out of the system”" % r.get("reason"))
        verify = (o.get("verify") or {}).get("operation") if isinstance(o.get("verify"), dict) else None
        if verify and verify not in reads:
            report.problem(at, "is to be checked with “%s”, which is not one of its reads" % verify)
    check_with = (description.get("check") or {}).get("operation") if isinstance(description.get("check"), dict) else None
    if check_with and check_with not in reads:
        report.problem("description.check", "The connection is to be tried with “%s”, which is not one of its reads" % check_with)
    sources = [s for s in description.get("eventSources") or [] if isinstance(s, dict)]
    told = set()
    pushed = []
    for s in sources:
        told.update(e for e in s.get("events") or [] if isinstance(e, str))
        if not s.get("operation"):
            pushed.append(s.get("name"))
    for e in [e for e in description.get("events") or [] if isinstance(e, dict)]:
        at = "description.events[%s]" % e.get("type")
        if e.get("type") and e["type"] not in told:
            report.warn(at, "is described, but no source of events lists it, so it never arrives")
        if e.get("readWith") and e["readWith"] not in reads:
            report.problem(at, "says its details are read with “%s”, which is not one of its reads" % e["readWith"])
        if not e.get("label"):
            report.warn(at, "has no label, so people choosing what a workflow starts on see its bare type")
    kinds = {k["key"]: k for k in schema.file("connection-kinds.json")}
    for kind in description.get("provides") or []:
        known = kinds.get(kind)
        if known is None:
            report.warn("description.provides", "“%s” is not a kind of connection the platform knows: %s" % (kind, ", ".join(kinds)))
            continue
        for needed in known.get("needs") or []:
            if needed not in names:
                report.warn(
                    "description.provides", "It says it is %s, but has no action “%s”, which every one offers" % (known["label"].lower(), needed))
        for event in known.get("tells") or []:
            if event not in told:
                (report.problem if kind == "channel" else report.warn)(
                    "description.provides", "It says it is %s, but no source of events tells “%s”" % (known["label"].lower(), event))
    if not names and not sources:
        report.problem("description", "offers nothing: no action under operations and no event under eventSources")
    if "setup" in description:
        report.warn("description.setup", "is said by the connection's program when it runs; leave it out")
    return pushed


# --- the routes ------------------------------------------------------------------------------------------------

def _routes_keep_the_contract(schema, description, routes, report):
    name = description.get("connector") or ""
    contract = schema.file("connector-contract.json")
    runner = schema.file("runner.json")
    camel = schema.file("camel/index.json")
    settings = set(_listed(description, "configuration"))
    optional = set(_listed(description, "optionalConfiguration"))
    read_by_program = set()
    promised = [o["name"] for o in _named(description.get("operations") or [])]
    promised += [s["operation"] for s in description.get("eventSources") or [] if isinstance(s, dict) and s.get("operation")]
    pushed = [s.get("name") for s in description.get("eventSources") or [] if isinstance(s, dict) and not s.get("operation")]
    refusing = set(contract["failures"]["refusals"].values())
    statuses = {v: k for k, v in contract["failures"]["refusals"].items()}
    named_refusals = refusals(description)
    helpers = {h["bean"] for h in contract.get("helpers") or []}
    carried = set(runner["builtIn"]) | set(runner["carried"]["camel"])
    components = {c["name"]: c for c in camel["components"]}
    carrying = [None]  # the operation the route being read carries out
    answered, ids = {}, []
    publishes = []
    pages = []

    def endpoint(uri, parameters, at, dynamic):
        if not isinstance(uri, str) or not uri:
            return
        if "?" in uri and not dynamic:
            report.problem(at, "The options of “%s” are written into the address; put them under parameters:" % uri)
        scheme = uri.split(":", 1)[0]
        if dynamic and ("${" in scheme or "{{" in scheme or uri.startswith("${")):
            named = [c for c in description.get("components") or [] if c in components]
            if not named:
                report.warn(at, "The component is only known when the route runs: name it under components: in the description")
                return
            # an address put together from a setting, such as {{shop.base-url}}/orders: its options are those of the component named
            scheme, uri = named[0], named[0] + ":" + uri
        signs_in = sorted(k for k in (parameters or {}) if str(k) in ("authMethod", "authBearerToken", "authUsername", "authPassword", "authDomain", "authHost"))
        if signs_in:
            report.problem(at, "signs in with %s: those options send nothing until the system asks the HTTP way (a 401 with "
                               "WWW-Authenticate), and many systems with an API key never ask, so requests go out signed in as nobody. Set the header yourself: setHeader Authorization "
                               "with simple \"Bearer {{%s.api-key}}\" (connection_contract, authentication)" % (", ".join(signs_in), name))
        if uri.startswith("direct:agentricos.events.publish"):
            publishes.append(at)
        component = components.get(scheme) or next((c for c in components.values() if scheme in _alternatives(schema, c["name"])), None)
        if component is None:
            if scheme not in carried:
                report.warn(at, "“%s” is not among what the connections' program carries: it is fetched once when the connection is first started, which needs the network, and its options are not checked here" % scheme)
            return
        details = schema.file("camel/components/%s.json" % component["name"])
        properties = details.get("properties") or {}
        path = uri.split(":", 1)[1] if ":" in uri else ""
        path = path.split("?", 1)[0].lstrip("/")
        required_paths = [k for k, p in properties.items() if p.get("kind") == "path" and p.get("required")]
        if required_paths and not path:
            report.problem(at, "“%s” needs %s after “%s:”" % (uri, " and ".join(required_paths), scheme))
        prefixes = [p["prefix"] for p in properties.values() if p.get("prefix")]
        for key, value in (parameters or {}).items():
            if any(str(key).startswith(prefix) for prefix in prefixes):
                continue
            prop = properties.get(key)
            if prop is None or prop.get("kind") == "path":
                if details.get("lenientProperties"):
                    report.warn(at, "“%s” is not an option of %s: it is passed on to the system as it is" % (key, scheme))
                else:
                    near = [k for k in properties if k.lower().startswith(str(key)[:3].lower())][:6]
                    report.problem(at, "“%s” is not an option of %s%s" % (key, scheme, (": perhaps " + ", ".join(near)) if near else ""))
                continue
            literal = isinstance(value, str) and not PLACE.search(value) and "${" not in value
            if prop.get("enum") and literal and value not in prop["enum"]:
                report.problem(at, "“%s” of %s is “%s”; it can be one of: %s" % (key, scheme, value, ", ".join(prop["enum"])))
            if prop.get("secret") and value not in (None, "") and not (isinstance(value, str) and PLACE.search(value)):
                report.problem(at, "“%s” of %s is a secret: name a setting ({{%s.%s}}) instead of writing it in" % (key, scheme, name, key.lower()))

    def step(item, at, guarded=False):
        if not isinstance(item, dict) or len(item) != 1:
            return
        kind, body = next(iter(item.items()))
        here = "%s.%s" % (at, kind)
        if kind in ("process", "script"):
            report.problem(here, "Routes carry no code: say it with simple, jq and the EIPs instead")
        if isinstance(body, dict):
            if kind not in ("when", "otherwise", "doCatch", "doFinally") and not body.get("id"):
                report.warn(here, "has no id: give it one that says what it does")
            elif body.get("id"):
                ids.append(body["id"])
            for language in SCRIPTS & set(body):
                report.problem(here, "is written in %s: routes carry no code, write it in simple or jq" % language)
            if isinstance(body.get("expression"), dict):
                for language in SCRIPTS & set(body["expression"]):
                    report.problem(here, "is written in %s: routes carry no code, write it in simple or jq" % language)
            if kind in ENDPOINT_STEPS:
                endpoint(body.get("uri"), body.get("parameters"), here, kind in ("toD", "poll") or "${" in str(body.get("uri")))
            if kind == "bean":
                bean = body.get("ref") or body.get("beanType")
                if bean and bean not in helpers:
                    report.warn(here, "uses “%s”, a helper of a connection the platform comes with; a new connection does not build on it" % bean)
            if kind in ("filter", "validate"):
                _condition(body, here, report)
            if kind == "loop" and body.get("doWhile") in (True, "true"):
                _condition(body, here, report)
            if kind == "throwException":
                if body.get("exceptionType") not in refusing and not guarded:
                    report.problem(here, "A route refuses with one of: %s" % ", ".join(sorted(refusing)))
                if not body.get("message"):
                    report.problem(here, "says no message: whoever asked reads it, so say what is wrong and what to do")
                _a_reason(body, here, statuses.get(body.get("exceptionType")), carrying[0], named_refusals, report)
            if kind == "setProperty" and body.get("name") == "eventSource":
                value = body.get("constant") or body.get("simple") or (body.get("expression") or {}).get("constant")
                if value and value not in pushed:
                    report.problem(here, "sends events of the source “%s”, which the description does not list without an operation" % value)
            for nested in NESTED:
                inner = body.get(nested)
                if isinstance(inner, list):
                    for i, child in enumerate(inner):
                        if nested == "when" or nested == "doCatch":
                            branch = "%s.%s[%d]" % (here, nested, i)
                            if nested == "when":
                                _condition(child, branch, report)
                            elif isinstance(child, dict) and isinstance(child.get("onWhen"), dict):
                                _condition(child["onWhen"], branch + ".onWhen", report)
                            for j, s in enumerate((child or {}).get("steps") or []):
                                step(s, "%s.steps[%d]" % (branch, j), guarded)
                        else:
                            step(child, "%s.%s[%d]" % (here, nested, i), guarded or (kind == "doTry" and nested == "steps"))
                elif isinstance(inner, dict):
                    for j, s in enumerate(inner.get("steps") or []):
                        step(s, "%s.%s.steps[%d]" % (here, nested, j), guarded)
        elif isinstance(body, str) and kind in ENDPOINT_STEPS:
            endpoint(body, None, here, kind == "toD")

    for i, item in enumerate(routes):
        if not isinstance(item, dict):
            continue
        if "route" not in item:
            if set(item) - {"routeConfiguration", "beans"}:
                report.problem("routes[%d]" % i, "Each route starts with route: (with an id and from:)")
            continue
        route = item.get("route") or {}
        at = "routes[%d]" % i
        if not route.get("id"):
            report.problem(at, "The route has no id: give it one that says what it does")
        else:
            ids.append(route["id"])
        start = route.get("from") or {}
        uri = start.get("uri") if isinstance(start, dict) else None
        carrying[0] = None
        if isinstance(uri, str) and uri.split("?", 1)[0].startswith("direct:%s." % name):
            carrying[0] = uri.split("?", 1)[0][len("direct:%s." % name):]
        if isinstance(uri, str):
            address = uri.split("?", 1)[0]
            taking = address + "|" + str(sorted((start.get("parameters") or {}).items()))
            if taking in answered:
                report.problem(at, "Two routes start at %s: keep one" % address)
            answered[taking] = at
            answered.setdefault(address, at)
            endpoint(uri, start.get("parameters"), at + ".from", False)
            if address.split(":", 1)[0] == "platform-http":
                pages.append(at)
                _a_page(description, address, at + ".from", report)
            if address.startswith("direct:%s." % name) and address[len("direct:%s." % name):] not in promised:
                report.warn(at, "starts at %s, which the description does not promise: only other routes reach it" % address)
        for j, s in enumerate(start.get("steps") or [] if isinstance(start, dict) else []):
            step(s, "%s.steps[%d]" % (at, j))

    for operation in promised:
        if "direct:%s.%s" % (name, operation) not in answered:
            report.problem("routes", "The description promises “%s”, but no route carries it out. Add a route that starts with from: uri: direct:%s.%s" % (operation, name, operation))
    for i in set(x for x in ids if ids.count(x) > 1):
        report.problem("routes", "The id “%s” is used twice: ids say which step is which, keep each once" % i)
    if serves_pages(description) and not pages:
        report.warn("description.serves", "says the connection serves http, but no route starts at platform-http:/<path>, "
                                          "so nothing answers at %s. Leave serves out, or add the route that answers" % served_path(description))
    if pushed and not publishes:
        report.problem("routes", "The source(s) %s send events themselves, but no route sends any to direct:agentricos.events.publish" % ", ".join(map(str, pushed)))

    for at, text in _texts(routes, "routes"):
        settings_said = _settings_said(text)
        if settings_said:
            report.problem(at, settings_said)
            continue
        if "${!" in text:
            report.problem(at, "“%s” cannot be read by the connection's program: in simple there is no ! inside ${...}. "
                               "Compare the value instead, such as ${header.found} == false" % text)
        for place in PLACE.finditer(text):
            key = place.group(2)
            if key not in settings and key not in optional:
                report.problem(at, "names the setting “%s”, which the description lists neither under configuration nor under optionalConfiguration" % key)
            elif key in optional and not place.group(1) and not place.group(3):
                report.problem(at, "names “%s”, which the connection can do without, with no default: write {{%s:default}}, or {{?%s}} for an option" % (key, key, key))
    for o in _named(description.get("operations") or []):
        for argument, said in (o["takesFiles"].items() if isinstance(o.get("takesFiles"), dict) else []):
            if isinstance(said, dict) and said.get("setting"):
                # read by the connections' program, which holds the limit, and by no route
                read_by_program.add(said["setting"])
            if not any(re.search(r"\b%s\b" % re.escape(argument), text) for at, text in _texts(routes, "") if not at.endswith((".id", ".uri", ".description"))):
                report.warn("routes", "“%s” takes files as “%s”, and no route reads “%s”: they would be fetched and go nowhere. The argument "
                                      "is a list, each file with its name and its path on the program's disk" % (o["name"], argument, argument))
    for key in (settings | optional) - read_by_program:
        if not any(re.search(r"\{\{\??%s(:[^}]*)?\}\}" % re.escape(key), text) for _, text in _texts(routes, "")):
            report.warn("description", "The setting “%s” is listed, but no route uses it" % key)


REASON_SAID = re.compile(r"^\s*([A-Z][A-Z0-9_]*):\s")


def _a_reason(body, at, status, operation, named, report):
    """A refusal a route gives with a reason (its message starting REASON: ...): the reason has to be one the operation
    names under that status, or the connections' program drops it and the caller gets the plain refusal."""
    message = body.get("message")
    said = REASON_SAID.match(message) if isinstance(message, str) else None
    if not said or status is None or operation is None:
        return
    reason = said.group(1)
    listed = named.get(operation) or []
    if status == "UNAVAILABLE":
        report.warn(at, "gives the reason “%s” with UNAVAILABLE, which takes none: a system that does not answer gives "
                        "no reasons, so the caller gets UNAVAILABLE as it is" % reason)
    elif status == "MISCONFIGURED":
        report.warn(at, "gives the reason “%s” with a refused sign-in, which takes none: the caller is told the "
                        "connection's settings need fixing, as it is" % reason)
    elif not any(r.get("status") == status and r.get("reason") == reason for r in listed):
        report.warn(at, "refuses “%s” with the reason “%s”, which the description does not name under %s, so the "
                        "connections' program drops it and the caller gets %s as it is. Name it under refuses of the "
                        "action (it names: %s)" % (operation, reason, status, status, refusals_said(listed)))


def _a_page(description, address, at, report):
    """A route that answers requests from outside: only a connection that says serves: http has a web server."""
    path = "/" + address.split(":", 1)[1].lstrip("/")
    if not serves_pages(description):
        report.problem(at, "starts at %s, but the description does not say serves: http, so the connection's program is "
                           "started without a web server and nothing reaches the route. Add serves: http to the "
                           "description: the route then answers %s%s of the installation's address"
                           % (address, served_path(description), path.lstrip("/")))
    elif path.startswith("/connections/"):
        report.warn(at, "starts at %s: the installation adds %s itself, so this route answers %s%s. Start it at the path "
                        "after the prefix" % (address, served_path(description), served_path(description), path.lstrip("/")))


def _settings_said(text):
    """Why the connection's program cannot put the settings into a text, as Camel (4.14) reads {{ and }}; None when it can.

    A text with no {{ is left as it is. Otherwise each }} closes the nearest {{ before it, and a }} or {{ left over stops
    the routes from starting ("Missing {{", "Missing }}"). A }} or {{ between double quotes, as "}}", is left alone, and
    so is \\{{, which opens nothing."""
    if "{{" not in text:
        return None
    rest = text
    while True:
        close = _unquoted(rest, "}}", lambda t, at: t.find("}}", at + 1), -1)
        if close == -1:
            if _unquoted(rest, "{{", lambda t, at: t.rfind("{{", 0, at) if at > 0 else -1, len(rest)) != -1:
                return ("“%s” opens a setting with {{ and never closes it with }}, so the connection's program cannot start "
                        "its routes. Name a setting as {{name}}" % text)
            return None
        start = _unquoted(rest, "{{", lambda t, at: t.rfind("{{", 0, at) if at > 0 else -1, close)
        if start == -1:
            return ("“%s” has }} that closes no setting, so the connection's program cannot start its routes: in a text that "
                    "names a setting with {{...}}, every }} is read as the end of one. Write the other closing braces apart, "
                    "as } }, or give the text without a setting in it" % text)
        rest = rest[:start] + "\u0000" + rest[close + 2:]


def _unquoted(text, token, step, start):
    """The place of the next token that is not between double quotes ("}}"), searching with step from start; -1 if none."""
    at = step(text, start)
    while at > 0 and (text[at - 1] == '"' and text[at + len(token):at + len(token) + 1] == '"' or token == "{{" and text[at - 1] == "\\"):
        at = step(text, at)
    return at


def _condition(body, at, report):
    """A condition in simple that Camel cannot read: a ! it does not take, which stops the routes from starting."""
    said = body.get("simple") if isinstance(body, dict) else None
    if said is None and isinstance(body, dict) and isinstance(body.get("expression"), dict):
        said = body["expression"].get("simple")
    if isinstance(said, dict):
        said = said.get("expression")
    if not isinstance(said, str):
        return
    outside = re.sub(r"\$\{[^}]*\}|'[^']*'|\"[^\"]*\"", lambda m: " " * len(m.group(0)), said)
    for sign in re.finditer("!", outside):
        if not _a_not_operator(outside, sign.start()):
            report.problem(at, "The condition “%s” cannot be read by the connection's program, so its routes cannot start: "
                               "simple has no ! before a value or a condition. Compare instead, such as "
                               "${header.found} == false or ${header.status} != 'DONE'; the operators that may begin "
                               "with ! are !=, !=~, !contains, !~~, !regex, !in, !is and !range, with a space before" % said)
            return


def _a_not_operator(text, at):
    return at > 0 and text[at - 1].isspace() and NOT_OPERATOR.match(text, at) is not None


def _texts(value, at):
    if isinstance(value, str):
        yield at, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _texts(v, "%s.%s" % (at, k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _texts(v, "%s[%d]" % (at, i))


def _alternatives(schema, name):
    try:
        return (schema.file("camel/components/%s.json" % name).get("alternativeSchemes") or "").split(",")
    except LookupError:
        return []
