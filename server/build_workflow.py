"""Builds a workflow (a BPMN file of the platform) from a plan made of the blocks the schema describes, and checks it the
way the installation will, and further: a value used before any step worked it out, a way that leads nowhere, an
error caught that the step never ends with.

A plan is data: the workflow's key and name, the step it starts at, and its steps; a workflow other workflows run says
what it is handed ("given": [names], as the running step's give names them). A step is one of
    {"id", "name", "block": <a block of blocks.json>, "fields": {...}, "next", "onError": {CODE: step}, "timer": ...}
    {"id", "name", "choose": [{"when": "${...}", "to": step}, ..., {"otherwise": true, "to": step}]}
    {"id", "name", "set": {"variable": "${expression}"}, "next"}
    {"id", "name", "approval": true, "next", "timer": ...}         a person decides; the case gets `approved`
    {"id", "name", "run": <a workflow's key or "${...}">, "give": {name there: name here | "${...}"},
     "takeBack": {name here: name there}, "next", "onError": {CODE: step}, "timer": ...}
                                                                   another published workflow runs inside the case
    {"id", "name", "end": true}
and may say what it is worth: "byHandMinutes", "byHandRole", "brings"; a step that may hand its case to people may say
what a person does then: "forPeople", one sentence that starts with a verb. A timer is {"after": "PT24H" | "at": "${...}",
"to": step}: the step is left that way once the time comes. The BPMN is written from the plan, never by hand.

An onError of UNAVAILABLE is for a system that did not answer, where nothing was done; NOT_VERIFIED for an action that may
have been done, which nobody can confirm; "*" catches any other error, and never UNAVAILABLE.

A fixed value that takes the place of a missing one, however it is written, is a problem of the plan unless the step where
it happens says that it is meant, in the words of the person who wants it so:
    "meantToReplace": [{"from": <the step that gives the value, or start>, "value": "weight", "with": 0, "why": "..."}]
"""
import re
from xml.sax.saxutils import escape, quoteattr

import drawing
import judged_values
import missing_values
import unanswered

ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
EXPRESSION = re.compile(r"\$\{(.*?)\}", re.S)
PLACE = re.compile(r"\{\{\s*workflow\.([A-Za-z_][A-Za-z0-9_]*)")
WORD = re.compile(r"(?<![\w.'\"])([A-Za-z_][A-Za-z0-9_]*)")
STRINGS = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
JUEL_WORDS = {"true", "false", "null", "empty", "not", "and", "or", "eq", "ne", "lt", "gt", "le", "ge", "div", "mod",
              "instanceof", "execution"}
HELPERS = {"time", "history", "memory", "files", "settings", "dates", "values", "connections", "options", "connector"}
KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
WORKFLOW = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
DEFAULT = re.compile(r"Default:\s*([A-Za-z_][A-Za-z0-9_]*)")
ESTIMATE = ("byHandMinutes", "byHandRole", "brings", "forPeople")
# a read asked about first, values.none(x) or values.any(x): the installation does not judge it
GUARDED = re.compile(r"values\.(?:none|any)\(\s*([A-Za-z_][A-Za-z0-9_]*)")
# a connection's value named in an expression or a text: connector.<connection>.<thing>
NAMED_READ = re.compile(r"(?<![\w.])connector\.([A-Za-z0-9_-]+)\.([A-Za-z0-9_]+)")
# a refusal the connection names, caught by its own code (workflow.json, errorCodes.refusalWithReason)
REFUSAL_WITH_REASON = re.compile(r"^(NOT_FOUND|REJECTED)_([A-Z][A-Z0-9_]*)$")


class Report:
    """What a check found: problems, which stop it being written or proposed; what is left open, which does not stop it
    and has to be settled before it is ready to work, each with what to do; and what is worth knowing."""

    def __init__(self):
        self.problems, self.left, self.warnings = [], [], []

    def problem(self, where, what, **more):
        self.problems.append(dict({"where": where, "what": what}, **more))

    def leave(self, where, what, to_do):
        self.left.append({"where": where, "what": what, "toDo": to_do})

    def warn(self, where, what):
        self.warnings.append({"where": where, "what": what})

    def answer(self, **more):
        """Whether it can be proposed, never whether it is ready: that shows only once nothing is left open."""
        result = {"canBeProposed": not self.problems, "problems": self.problems}
        if self.left:
            result["left"] = self.left
        result["worthKnowing"] = self.warnings
        result.update(more)
        return result


def check(schema, plan, known=None):
    """What is wrong with a plan. known: what the installation or the solution offers, to check names against:
    {"connections": {name: {operation: kind}}, "agents": set, "texts": set, "rules": set, "calculations": set,
    "claims": {agent: [values it must give] or None when it gives none}, "operations": {name: {operation: its
    declaration in the connection's description}}, "workflows": set of the keys of published
    workflows (and of the solution's), "processes": {workflow key: its processKey}, "calls": {workflow key: set of the
    workflows it runs}} (each left out when not known). A step runs a workflow by its key, which a solution may give
    apart from its processKey; a plan's key is its processKey."""
    report = Report()
    known = known or {}
    blocks = {b["key"]: b for b in schema.file("blocks.json")}
    workflow = schema.file("workflow.json")
    if not isinstance(plan, dict):
        report.problem("plan", "has to be the plan as an object: {key, name, start, steps}")
        return report
    key = plan.get("key")
    if not isinstance(key, str) or not KEY.match(key):
        report.problem("key", "The workflow needs a key of letters and digits starting with a letter, such as orderPaid: it is the process's id")
    if not plan.get("name"):
        report.problem("name", "The workflow needs a name people read, such as “Thank a customer for an order”")
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        report.problem("steps", "The workflow has no steps")
        return report
    by_id = {}
    for i, step in enumerate(steps):
        where = "steps[%d]" % i
        if not isinstance(step, dict) or not isinstance(step.get("id"), str) or not ID.match(step["id"]):
            report.problem(where, "Each step needs an id of letters and digits, such as readOrder")
            continue
        if step["id"] in by_id or step["id"] == "start":
            report.problem(where, "The id “%s” is used twice (or is start, which the workflow's beginning has)" % step["id"])
        by_id[step["id"]] = step
    given = plan.get("given")
    if given is not None and (not isinstance(given, list) or not all(isinstance(g, str) and ID.match(g) for g in given)):
        report.problem("given", "says what this workflow is handed by the step that runs it: a list of names, such as [\"valuation\"]")
    elif given:
        for name in given:
            if name in workflow["variables"]["atStart"]:
                report.problem("given", "“%s” is what every case starts with: the workflow has it without being handed it" % name)
    if plan.get("start") not in by_id:
        report.problem("start", "Say at which step the workflow starts: start is the id of one of its steps")
    for step in by_id.values():
        _check_step(step, by_id, blocks, known, report, key, workflow)
    if report.problems:
        return report
    _check_ways(plan, by_id, report)
    if report.problems:
        return report
    _check_values(plan, by_id, blocks, workflow, report)
    _check_other_system(by_id, known, report)
    _check_details(by_id, blocks, known, report)
    _check_approval_ways(by_id, known, report)
    _check_claims(by_id, blocks, known, report)
    _check_silences(schema, plan, by_id, known, report)
    if not any(step.get("byHandMinutes") or _kind_of(step) == "run" for step in by_id.values()) and not plan.get("byHandMinutes"):
        report.warn("plan", "Nothing says how long a person would take to do this work (byHandMinutes, byHandRole), so "
                            "the installation counts no saving for it. Say it on the steps that do a person's work, honestly")
    return report


MEANT_KEYS = {"from", "value", "with", "why"}


def _check_meant(step, by_id, report):
    """What a step says is meant to be replaced when it is missing: which value, with what, and why."""
    where = "steps[%s].meantToReplace" % step["id"]
    meant = step["meantToReplace"]
    if not isinstance(meant, list):
        report.problem(where, "lists what is replaced on purpose: [{from: the step that gives the value, value, with, why}]")
        return
    for i, one in enumerate(meant):
        at = "%s[%d]" % (where, i)
        if not isinstance(one, dict) or set(one) - MEANT_KEYS or not {"from", "value", "with"} <= set(one) \
                or not isinstance(one["value"], str) or isinstance(one["with"], (dict, list)) or one["with"] is None:
            report.problem(at, "says from (the step that gives the value, or start for what opened the case), value (its "
                               "detail, such as weight; empty for all it gives), with (what is taken instead) and why")
        elif one["from"] != "start" and one["from"] not in by_id:
            report.problem(at, "says the value comes from “%s”, which is not a step of this workflow" % one["from"])
        elif not str(one.get("why") or "").strip():
            report.problem(at, "does not say why “%s” is taken when “%s” is missing: ask the person and write their reason "
                               "in their words. Never make one up" % (one["with"], one["value"] or "it"))


def _check_silences(schema, plan, by_id, known, report):
    """What the workflow would do without a word: go on with a fixed value where one is missing, or on from a system that
    did not answer. Read from the drawing the plan makes, with what is known beside it."""
    try:
        model = drawing.Model(bpmn(schema, plan))
    except ValueError as error:
        report.problem("steps", "The workflow cannot be written: %s" % error)
        return
    world = (known.get("world") or drawing.World(workflows=known.get("processes"), kinds=known.get("connections"),
                                                       read=known.get("read"))).beside(plan["key"], model)
    meant = {(step["id"], one["from"], one["value"], drawing.as_written(one["with"])): one["why"]
             for step in by_id.values() for one in step.get("meantToReplace") or []}
    say_silences(plan["key"], model, world, meant, known, report, lambda step: "steps[%s]" % step.id if step else "plan")
    judged_values.say(schema, plan["key"], world, known.get("reach") or (), report, lambda step: "steps[%s]" % step.id)


def say_silences(key, model, world, meant, known, report, where):
    """The same for any drawing: meant: {(step, giver, value, with): why}; where: the place a step has in the report."""
    left = dict(meant)
    for at, giver, detail, value, found in missing_values.grouped(missing_values.find(key, world)):
        step = drawing.step_of(model, at)
        said = missing_values.said(model, at, giver, detail, value, found)
        why = left.pop((step.id, giver.id, detail, value), None)
        if why is None:
            kept = giver.fields.get("resultVariable") or missing_values.KEPT_AS.get(giver.block) or ("event" if giver.kind == "startEvent" else "")
            report.problem(where(step), said, waysOut=missing_values.ways_out(giver, kept.strip(), detail), ifMeant=(
                "Only if the person, told this, says it is meant: {\"from\": \"%s\", \"value\": \"%s\", \"with\": %s, \"why\": their reason in their "
                "words} under meantToReplace of the step “%s”. Ask them; never write the reason for them" % (
                    giver.id, detail, value if missing_values.is_number(value) else '"%s"' % value, step.id)))
        else:
            report.leave(where(step), "%s. The plan says it is meant: %s" % (said, why),
                         "the installation asks about it all the same and holds the change back until a person with the right says "
                         "in the Control Center that it is as intended, and why; an access token cannot")
    if left and not world.unseen:
        for step, giver, detail, value in left:
            report.warn(where(model.elements.get(step)), "meantToReplace says “%s” of “%s” is replaced by %s, and nothing here "
                                                         "does that any more: take it out" % (detail or "all", giver, value))
    for one in unanswered.find(key, model, world, known.get("operations"), known.get("takes")):
        report.leave(where(one["step"]), one["said"], one["toDo"])
    unseen = drawing.unseen_said(world)
    if unseen:
        report.leave(where(None), "Whether a missing value is replaced without a word, or an unanswered action is taken for one not "
                                  "done, could not be followed everywhere here, as these are not known: %s" % unseen,
                     "the installation follows them too and asks about what it finds once the workflow is proposed: read "
                     "get_obligations with the draft's changeId")


NOT_SEEN_HERE = (
    "Not seen from here: a 0 or an empty text an agent answers by itself instead of saying that it found nothing, and fixed "
    "numbers inside a calculation's own formulas or its Excel model. The installation looks into the formulas once the "
    "calculation is there; what an agent does shows only in a case it is asked in for real")


def _kind_of(step):
    for kind in ("block", "choose", "set", "approval", "run", "end"):
        if kind in step and step[kind] not in (None, False):
            return kind
    return None


def _check_step(step, by_id, blocks, known, report, key=None, workflow=None):
    where = "steps[%s]" % step["id"]
    kind = _kind_of(step)
    if kind is None:
        report.problem(where, "says neither block, choose, set, approval, run nor end: it is not known what it does")
        return
    if step.get("meantToReplace") is not None:
        _check_meant(step, by_id, report)
    if kind != "end" and not step.get("name"):
        report.problem(where, "needs a name people read, such as “Read the order”")
    targets = []
    if kind in ("block", "set", "approval", "run"):
        targets.append(("next", step.get("next")))
    for code, target in (step.get("onError") or {}).items():
        targets.append(("onError." + code, target))
    if isinstance(step.get("timer"), dict):
        targets.append(("timer.to", step["timer"].get("to")))
    if kind == "choose":
        ways = step["choose"]
        if not isinstance(ways, list) or len(ways) < 2:
            report.problem(where, "A choice needs at least two ways: [{when, to}, ..., {otherwise: true, to}]")
            ways = []
        otherwise = [w for w in ways if isinstance(w, dict) and w.get("otherwise")]
        if len(otherwise) > 1:
            report.problem(where, "has more than one otherwise way")
        if not otherwise:
            report.warn(where, "has no otherwise way: a case none of the ways fit stops here with an error")
        for i, way in enumerate(ways):
            if not isinstance(way, dict):
                continue
            if not way.get("otherwise") and not (isinstance(way.get("when"), str) and way["when"].strip().startswith("${")):
                report.problem("%s.choose[%d]" % (where, i), "needs when: a condition written ${...}, or otherwise: true")
            targets.append(("choose[%d].to" % i, way.get("to")))
    for name, target in targets:
        if target not in by_id:
            report.problem("%s.%s" % (where, name), "leads to “%s”, which is not a step of this workflow" % target)
    if kind == "block":
        block = blocks.get(step["block"])
        if block is None:
            report.problem(where, "“%s” is not a block. The blocks are: %s" % (step["block"], ", ".join(blocks)))
            return
        if block.get("attachment") == "category":
            report.problem(where, "is an approval: write it as approval: true")
            return
        fields = step.get("fields") or {}
        described = {f["name"]: f for f in block["fields"]}
        groups = {f["name"] for f in block["fields"] if f["kind"] == "group"}
        for name in fields:
            if name not in described and name.split(".", 1)[0] not in groups:
                report.problem("%s.fields.%s" % (where, name), "is not a field of “%s”. Its fields: %s" % (block["name"], ", ".join(described)))
        for f in block["fields"]:
            if f.get("required") and f["kind"] != "group" and fields.get(f["name"]) in (None, ""):
                report.problem(where, "“%s” needs %s (%s): %s" % (block["name"], f["name"], f["label"], f["description"]))
        for code in step.get("onError") or {}:
            if code != "*" and REFUSAL_WITH_REASON.match(code) and _refusal_named(code, step, block, fields, known, report):
                continue
            if code != "*" and code not in (block.get("errors") or []):
                report.problem("%s.onError.%s" % (where, code), "“%s” never ends with %s. It can end with: %s"
                               % (block["name"], code, ", ".join(block.get("errors") or []) or "nothing that can be caught"))
        if "*" in (step.get("onError") or {}) and "UNAVAILABLE" in (block.get("errors") or []) and "UNAVAILABLE" not in step["onError"]:
            report.warn("%s.onError.*" % where, "catches any error but one: when the system does not answer at all (UNAVAILABLE) the "
                                                "case stops here. Catch UNAVAILABLE by its name to go on from there")
        if step.get("timer") is not None and block.get("element") != "bpmn:ReceiveTask":
            report.warn(where, "has a timer: the step is cut short when the time comes")
        _check_names(step, block, fields, known, report)
        _offer_refusals(step, fields, known, report)
    if kind == "set":
        if not isinstance(step["set"], dict) or not step["set"]:
            report.problem(where, "set: says which values to work out, {name: \"${...}\"}")
        else:
            for name, value in step["set"].items():
                if not ID.match(str(name)) or not (isinstance(value, str) and value.strip().startswith("${") and value.strip().endswith("}")):
                    report.problem("%s.set.%s" % (where, name), "is worked out by one expression written ${...}")
    if step.get("timer") is not None:
        timer = step["timer"]
        if not isinstance(timer, dict) or bool(timer.get("after")) == bool(timer.get("at")):
            report.problem(where + ".timer", "says after (a duration such as PT24H, P3D) or at (a moment, ${...}), one of them")
    if kind not in ("block", "approval", "run") and step.get("timer") is not None:
        report.problem(where + ".timer", "Only a step that does something or waits can have a timer")
    if kind == "run":
        _check_run(step, key, known, report, set((workflow or {}).get("variables", {}).get("atStart") or ()))


def _is_expression(value):
    return isinstance(value, str) and value.strip().startswith("${") and value.strip().endswith("}")


def _check_run(step, key, known, report, carried=frozenset()):
    """A step that runs another published workflow inside the same case: which one, what it is handed, what comes back."""
    where = "steps[%s]" % step["id"]
    called = step["run"].strip() if isinstance(step["run"], str) else step["run"]
    workflows = known.get("workflows")
    if isinstance(called, str) and called.count("${") > 1:
        report.problem(where + ".run", "works out the workflow to run with one expression written ${...}, not several "
                                       "joined: work the key out in an earlier step (set) and name that value here")
    elif _is_expression(called):
        report.warn(where + ".run", "The workflow to run is worked out when the case gets here (%s): every value it can "
                                    "take has to be the key of a published workflow, or the case stops at this step "
                                    "until that workflow is there" % called.strip())
    elif not isinstance(called, str) or not WORKFLOW.match(called):
        report.problem(where + ".run", "says which workflow to run: its key, such as value-by-earnings, or an expression "
                                       "giving it, such as ${decision.method}")
    else:
        processes = known.get("processes") or {}

        def is_this(name):
            return bool(key) and (name == key or processes.get(name) == key)

        if is_this(called):
            report.problem(where + ".run", "runs this workflow itself: a workflow cannot run itself")
        elif workflows is not None and called not in workflows:
            report.problem(where + ".run", "There is no published workflow “%s”. The workflows: %s"
                           % (called, ", ".join(sorted(w for w in workflows if w)) or "none yet"))
        circle = [] if is_this(called) else runs_again(called, is_this, known.get("calls") or {})
        if circle:
            report.problem(where + ".run", "“%s” runs this workflow again (%s): workflows cannot run one another in a "
                                           "circle" % (called, " → ".join([key] + circle)))
    give = step.get("give")
    if give is not None and not isinstance(give, dict):
        report.problem(where + ".give", "says what the workflow it runs is handed: {its name for it: a value here by its name, or \"${...}\"}")
        give = {}
    for there in sorted(set(give or {}) & set(carried)):
        report.problem("%s.give.%s" % (where, there), "The workflow it runs is given the case's own %s already: it "
                                                      "belongs to the same case and cannot be handed another" % there)
    for there, value in (give or {}).items():
        if not ID.match(str(there)) or not (_is_expression(value) or (isinstance(value, str) and ID.match(value))):
            report.problem("%s.give.%s" % (where, there), "is handed a value here by its name, such as figures, or "
                                                         "worked out by one expression written ${...}")
    back = step.get("takeBack")
    if back is not None and not isinstance(back, dict):
        report.problem(where + ".takeBack", "says what comes back: {its name here: its name in the workflow run}")
        back = {}
    for here in sorted(set(back or {}) & set(carried)):
        report.problem("%s.takeBack.%s" % (where, here), "is what makes this case the case (%s): nothing the workflow "
                                                         "it runs works out may take its place" % here)
    for here, there in (back or {}).items():
        if not ID.match(str(here)) or not (isinstance(there, str) and ID.match(there)):
            report.problem("%s.takeBack.%s" % (where, here), "takes back a value of the workflow run by its name there, "
                                                             "such as valuation")
    if not back:
        report.warn(where, "takes nothing back (takeBack): what the workflow it runs works out stays there, and the steps "
                           "after this one see none of it")
    for said in ESTIMATE:
        if step.get(said) not in (None, ""):
            report.warn(where, "says %s: what the work is worth is said on the steps of the workflow it runs, and counts "
                               "for the case from there" % said)
            break


def runs_again(called, is_this, calls, seen=None):
    """The workflows along which the workflow called runs this one again (is_this tells it by its key), ending with
    this one's key as the step names it, or [] when it never does."""
    seen = seen if seen is not None else set()
    if called in seen:
        return []
    seen.add(called)
    for further in sorted(calls.get(called) or ()):
        if is_this(further):
            return [called, further]
        way = runs_again(further, is_this, calls, seen)
        if way:
            return [called] + way
    return []


def _named_refusals(fields, known):
    """The refusals the operation a step calls names ([{status, reason, when}]), or None when that cannot be told: the
    connection or operation is worked out when the case runs, or its description is not known."""
    connection, operation = fields.get("connector"), fields.get("operation")
    if not all(isinstance(v, str) and v and "${" not in v for v in (connection, operation)):
        return None
    described = (known.get("refuses") or {}).get(connection)
    if described is None:
        return None
    return described.get(operation) or []


def _said(listed):
    return ", ".join("%s_%s%s" % (r.get("status"), r.get("reason"), " (%s)" % r["when"] if r.get("when") else "")
                     for r in listed)


def _refusal_named(code, step, block, fields, known, report):
    """A way out of a step for one of the refusals its operation names, <STATUS>_<REASON>: only callConnector ends with
    one, and only with a reason the operation names under that status. True when the code is taken (or warned about),
    False to say it as any code the block never ends with."""
    status, reason = REFUSAL_WITH_REASON.match(code).groups()
    if block.get("key") != "callConnector":
        return False
    where = "steps[%s].onError.%s" % (step["id"], code)
    listed = _named_refusals(fields, known)
    called = "%s.%s" % (fields.get("connector"), fields.get("operation"))
    if listed is None:
        report.warn(where, "is caught as a refusal “%s” names, which cannot be told here: a reason its description does "
                           "not name under %s never comes, and the step ends with %s as it is" % (called, status, status))
    elif not any(r.get("status") == status and r.get("reason") == reason for r in listed):
        report.problem(where, "“%s” never refuses with the reason %s under %s: %s. Catch %s for any such refusal"
                       % (called, reason, status,
                          "the refusals it names are " + _said(listed) if listed else "it names no refusals of its own",
                          status))
    return True


def _offer_refusals(step, fields, known, report):
    """The ways out a step may take for the refusals its operation names, when it does not catch them by their codes:
    each then ends where its status does, or stops the case when nothing catches that either."""
    listed = _named_refusals(fields, known)
    if not listed:
        return
    caught = set(step.get("onError") or {})
    left = [r for r in listed if "%s_%s" % (r.get("status"), r.get("reason")) not in caught]
    if not left:
        return
    report.warn("steps[%s]" % step["id"],
                "calls “%s.%s”, which names refusals of its own: %s. Catch one by its code under onError to handle it "
                "apart; one not caught so ends where its status does (%s), or stops the case when nothing catches that"
                % (fields.get("connector"), fields.get("operation"), _said(left),
                   ", ".join(sorted({r.get("status") for r in left}))))


def _check_names(step, block, fields, known, report):
    where = "steps[%s]" % step["id"]
    connections = known.get("connections")
    for f in block["fields"]:
        value = fields.get(f["name"])
        if not isinstance(value, str) or "${" in value:
            continue
        if f["kind"] == "connector" and connections is not None and value not in connections:
            report.problem(where, "There is no connection “%s”. The connections: %s" % (value, ", ".join(sorted(connections)) or "none yet"))
        if f["kind"] == "operation" and connections is not None:
            offered = connections.get(fields.get("connector"))
            if offered is not None and value not in offered:
                report.problem(where, "The connection “%s” offers no “%s”. It offers: %s" % (fields.get("connector"), value, ", ".join(sorted(offered))))
        if f["kind"] == "agent" and known.get("agents") is not None and value not in known["agents"]:
            report.problem(where, "There is no agent “%s”. The agents: %s" % (value, ", ".join(sorted(known["agents"])) or "none yet"))
        if f["name"] == "template" and known.get("texts") is not None and value not in known["texts"]:
            report.problem(where, "There is no text “%s”. The texts: %s" % (value, ", ".join(sorted(known["texts"])) or "none yet"))
        if f["name"] == "rules" and known.get("rules") is not None:
            for rules in value.split(","):
                if rules.strip() not in known["rules"]:
                    report.problem(where, "There are no rules “%s”. The tables of rules: %s" % (rules.strip(), ", ".join(sorted(known["rules"])) or "none yet"))
        if f["kind"] == "calculation" and known.get("calculations") is not None and value not in known["calculations"]:
            report.problem(where, "There is no calculation “%s”. The calculations: %s" % (value, ", ".join(sorted(known["calculations"])) or "none yet"))


def _after(step):
    """The steps a step may lead to."""
    kind = _kind_of(step)
    nexts = []
    if kind in ("block", "set", "approval", "run") and step.get("next"):
        nexts.append(step["next"])
    if kind == "choose":
        nexts += [w.get("to") for w in step["choose"] if isinstance(w, dict)]
    nexts += list((step.get("onError") or {}).values())
    if isinstance(step.get("timer"), dict):
        nexts.append(step["timer"].get("to"))
    return [n for n in nexts if n]


def _check_ways(plan, by_id, report):
    seen, todo = set(), [plan["start"]]
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        todo += _after(by_id[current])
    for step_id in by_id:
        if step_id not in seen:
            report.problem("steps[%s]" % step_id, "Nothing leads to this step")
    ends = {s for s, step in by_id.items() if _kind_of(step) == "end"}
    if not ends:
        report.problem("steps", "The workflow has no end: add a step {id, end: true}")
        return
    for step_id, step in by_id.items():
        if _kind_of(step) in ("block", "set", "approval", "run") and not step.get("next"):
            report.problem("steps[%s]" % step_id, "says nothing about what comes next (next)")
    # every step can still reach an end
    reaches = set(ends)
    changed = True
    while changed:
        changed = False
        for step_id, step in by_id.items():
            if step_id not in reaches and any(n in reaches for n in _after(step)):
                reaches.add(step_id)
                changed = True
    for step_id in by_id:
        if step_id not in reaches:
            report.problem("steps[%s]" % step_id, "From here the workflow never comes to an end")


def _sets(step, blocks):
    """The variables a step leaves set once it is done."""
    kind = _kind_of(step)
    if kind == "set":
        return set(step["set"])
    if kind == "approval":
        return {"approved"}
    if kind == "run":
        return set(step.get("takeBack") or {}) if isinstance(step.get("takeBack"), dict) else set()
    if kind != "block":
        return set()
    block = blocks[step["block"]]
    fields = step.get("fields") or {}
    for f in block["fields"]:
        if f["name"] == "resultVariable":
            if fields.get("resultVariable"):
                return {fields["resultVariable"]}
            default = DEFAULT.search(f.get("description") or "")
            return {default.group(1)} if default else set()
    return set()


def _used(value):
    """The variables a field's value names: in ${...} and as {{workflow.x}} places of a text."""
    names = set()
    if not isinstance(value, str):
        return names
    for expression in EXPRESSION.findall(value):
        bare = STRINGS.sub("''", expression)
        for word in WORD.findall(bare):
            names.add(word)
    names.update(PLACE.findall(value))
    return names


def _check_values(plan, by_id, blocks, workflow, report):
    known_at_start = set(workflow["variables"]["atStart"]) | set(workflow["variables"]["setByTheWorkflow"])
    known_at_start |= {g for g in plan.get("given") or [] if isinstance(g, str)} if isinstance(plan.get("given"), list) else set()
    # what is surely set when a step begins: what all the ways into it set, worked out until nothing changes
    every = set().union(*(_sets(s, blocks) for s in by_id.values())) | known_at_start
    into = {s: [] for s in by_id}
    for step_id, step in by_id.items():
        if _kind_of(step) not in ("block", "run"):
            for n in _after(step):
                into[n].append((step_id, True))
            continue
        # a step left by an error or a timer did not finish: what it would have set is not set that way, also when
        # that way leads where next does
        if step.get("next"):
            into[step["next"]].append((step_id, True))
        left = list((step.get("onError") or {}).values())
        if isinstance(step.get("timer"), dict):
            left.append(step["timer"].get("to"))
        for n in left:
            if n:
                into[n].append((step_id, False))
    # what may be set when a step begins: what any way into it sets
    maybe = {s: set(known_at_start) for s in by_id}
    grown = True
    while grown:
        grown = False
        for step_id in by_id:
            now = set(maybe[step_id])
            for source, finished in into[step_id]:
                now |= maybe[source] | (_sets(by_id[source], blocks) if finished else set())
            if now != maybe[step_id]:
                maybe[step_id] = now
                grown = True
    surely = {s: set(every) for s in by_id}
    surely[plan["start"]] = set(known_at_start)
    changed = True
    while changed:
        changed = False
        for step_id in by_id:
            if step_id == plan["start"]:
                incoming = [set(known_at_start)]
            else:
                incoming = []
            for source, finished in into[step_id]:
                incoming.append(surely[source] | (_sets(by_id[source], blocks) if finished else set()))
            now = set.intersection(*incoming) if incoming else set(known_at_start)
            if now != surely[step_id]:
                surely[step_id] = now
                changed = True
    for step_id, step in by_id.items():
        values = []
        values += list((step.get("fields") or {}).values())
        values += list((step.get("set") or {}).values()) if isinstance(step.get("set"), dict) else []
        values += [w.get("when") for w in step.get("choose") or [] if isinstance(w, dict)]
        if isinstance(step.get("timer"), dict):
            values.append(step["timer"].get("at"))
        values += _run_values(step)
        used, guarded = set(), set()
        for value in values:
            used |= _used(value)
            guarded |= set(GUARDED.findall(value)) if isinstance(value, str) else set()
            # the engine's expression language joins no texts with += (nor any other assignment): it refuses the
            # whole workflow when it is published, so it is said here, at the step
            for expression in EXPRESSION.findall(value) if isinstance(value, str) else []:
                bare = STRINGS.sub("''", expression)
                if re.search(r"(?<![=!<>])=(?!=)|\+=", bare):
                    report.problem("steps[%s]" % step_id, "“%s” cannot be read by the engine: texts are not joined with += and nothing is assigned with =; "
                                   "write the text with places for values in a text step, or use concat" % expression)
        for name in sorted(used - JUEL_WORDS - HELPERS):
            if name in surely[step_id]:
                continue
            if name not in every:
                report.problem("steps[%s]" % step_id, "uses “%s”, which no step of the workflow sets and a case does not start with" % name)
            elif name in guarded:
                # read only after asking whether it is there (values.none, values.any): not judged, as the installation
                continue
            elif name in maybe[step_id]:
                report.warn("steps[%s]" % step_id, "uses “%s”, which is worked out on some ways to this step and not on "
                            "others, so on those the step would stop the case. The installation holds a change of the "
                            "workflow back on this question until the drawing changes or a person says it is as intended: "
                            "set it on every way, or ask first whether it is there (values.none)" % name)
            else:
                report.problem("steps[%s]" % step_id, "uses “%s” before anything sets it: on no way to this step has a "
                               "step worked it out yet, so the step would stop the case and the installation refuses the "
                               "workflow. Work it out first, or take another way" % name)


def entity_of(operation, declared=None):
    """What a connection's operation reads, as connector.<connection>.<thing> names it: the operation's entity, or its
    name without .get, the words joined (order.get → order, order.lines.get → orderLines)."""
    if isinstance(declared, dict) and declared.get("entity"):
        return declared["entity"]
    name = operation[:-4] if operation.endswith(".get") and len(operation) > 4 else operation
    word, upper = "", False
    for c in name:
        if not c.isalnum():
            upper = bool(word)
        else:
            word += c.upper() if upper else c
            upper = False
    return word


def _texts_of(step):
    """Every text of a step that may name a value: its fields, what it works out, its conditions and timer."""
    texts = [v for v in (step.get("fields") or {}).values() if isinstance(v, str)]
    texts += [v for v in (step.get("set") or {}).values() if isinstance(v, str)] if isinstance(step.get("set"), dict) else []
    texts += [w.get("when") for w in step.get("choose") or [] if isinstance(w, dict) and isinstance(w.get("when"), str)]
    if isinstance(step.get("timer"), dict) and isinstance(step["timer"].get("at"), str):
        texts.append(step["timer"]["at"])
    return texts + [v for v in _run_values(step) if isinstance(v, str)]


def _check_other_system(by_id, known, report):
    """A connection's value (connector.<connection>.<thing>) put in where no step of the workflow reads that thing:
    always empty, so the installation refuses the workflow."""
    described = known.get("operations") or {}
    read = set()
    for step in by_id.values():
        if step.get("block") != "callConnector":
            continue
        fields = step.get("fields") or {}
        connection, operation = fields.get("connector"), fields.get("operation")
        if not all(isinstance(v, str) and v and "${" not in v for v in (connection, operation)):
            return  # a step that works out what it reads as the case goes may read anything
        read.add("%s.%s" % (connection, entity_of(operation, (described.get(connection) or {}).get(operation))))
    for step_id, step in by_id.items():
        said = set()
        for text in _texts_of(step):
            for connection, thing in NAMED_READ.findall(text):
                if "%s.%s" % (connection, thing) in read or (connection, thing) in said:
                    continue
                said.add((connection, thing))
                report.problem("steps[%s]" % step_id, "puts in “%s” of the connection “%s”, and no step of this workflow "
                               "reads it, so it is always empty and the installation refuses the workflow. Read it in a "
                               "step first, or take the value from what the workflow does read" % (thing, connection))


def _check_details(by_id, blocks, known, report):
    """A detail of a value that no step setting it gives: every step that sets it reads an operation whose declared
    answer has no such detail, so it is always empty and the installation refuses the workflow."""
    described = known.get("operations")
    if not described:
        return
    details, givers, any_detail = {}, {}, set()
    for step in by_id.values():
        for name in _sets(step, blocks):
            has = _details_of(step, described, known)
            if has is None:
                any_detail.add(name)
            else:
                details.setdefault(name, set()).update(has)
                givers.setdefault(name, []).append(step.get("name") or step["id"])
    for name in any_detail:
        details.pop(name, None)
    if not details:
        return
    for step_id, step in by_id.items():
        said = set()
        for text in _texts_of(step):
            for expression in EXPRESSION.findall(text) + ["{{workflow.%s}}" % p for p in PLACE_DETAIL.findall(text)]:
                bare = STRINGS.sub("''", expression)
                for name, detail in DETAIL.findall(bare):
                    has = details.get(name)
                    if has is None or detail in has or (name, detail) in said:
                        continue
                    said.add((name, detail))
                    report.problem("steps[%s]" % step_id, "looks at “%s” of what %s gave as “%s”, and it has no such "
                                   "detail, so it is always empty and the installation refuses the workflow. It has: %s"
                                   % (detail, " and ".join("“%s”" % g for g in givers[name]), name, ", ".join(sorted(has))))


DETAIL = re.compile(r"(?<![\w.'\"])([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)(?![\w(])")
PLACE_DETAIL = re.compile(r"\{\{\s*workflow\.([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)")


def _details_of(step, described, known):
    """The details a step's result has: a read's declared answer; None when any may be there."""
    if step.get("block") != "callConnector":
        return None
    fields = step.get("fields") or {}
    connection, operation = fields.get("connector"), fields.get("operation")
    if not all(isinstance(v, str) and v and "${" not in v for v in (connection, operation)):
        return None
    declared = (described.get(connection) or {}).get(operation)
    if not isinstance(declared, dict) or declared.get("kind") != "read":
        return None
    result = declared.get("result")
    return set(result) if isinstance(result, dict) and result else None


def _check_approval_ways(by_id, known, report):
    """A way for "needs approval" (APPROVAL_REQUIRED, or * of a step that calls a connection) leads, past choices, only to
    an approval step: anywhere else the case goes on without the person and the action is never carried out."""
    for step_id, step in by_id.items():
        if _kind_of(step) != "block" or step["block"] != "callConnector":
            continue
        fields = step.get("fields") or {}
        operations = (known.get("connections") or {}).get(fields.get("connector")) or {}
        if operations.get(fields.get("operation")) == "read":
            continue  # a read never waits for approval
        for code, target in (step.get("onError") or {}).items():
            if code not in ("APPROVAL_REQUIRED", "*"):
                continue
            elsewhere = _past_choices(target, by_id)
            if elsewhere:
                report.warn("steps[%s].onError.%s" % (step_id, code),
                            "When the approval rules want a person to approve what this step does, the case goes on to “%s” "
                            "instead of asking them: nobody's decision moves it on and the action is never carried out, as if "
                            "declined. Lead it to an approval step that goes back to this one once approved, or leave "
                            "APPROVAL_REQUIRED out (and use named codes instead of *): the step then waits for the decision itself"
                            % (by_id[elsewhere].get("name") or elsewhere))


def _past_choices(target, by_id, seen=None):
    """The first step, past choices, a way reaches that is not an approval step; None when every way reaches one."""
    seen = seen if seen is not None else set()
    if target in seen or target not in by_id:
        return None
    seen.add(target)
    step = by_id[target]
    kind = _kind_of(step)
    if kind == "approval":
        return None
    if kind == "choose":
        for way in step["choose"]:
            found = _past_choices(way.get("to"), by_id, seen) if isinstance(way, dict) else None
            if found:
                return found
        return None
    return target


def _run_values(step):
    """What a step that runs another workflow reads here: the expression naming it and what it hands over (a value
    handed by its name is read as ${name})."""
    if _kind_of(step) != "run":
        return []
    values = [step["run"]] if _is_expression(step["run"]) else []
    for value in (step.get("give") or {}).values() if isinstance(step.get("give"), dict) else []:
        if isinstance(value, str):
            values.append(value if "${" in value else "${%s}" % value)
    return values


CLAIMED = re.compile(r"(?<![A-Za-z0-9_.])([A-Za-z_][A-Za-z0-9_]*)\.claimed\.([A-Za-z_][A-Za-z0-9_]*)")


def _check_claims(by_id, blocks, known, report):
    """A read of <result>.claimed.<name> names a value the agent of that step gives: with no claims at all it is always
    empty (refused by the installation), and a name it is not told to give may be empty (warned)."""
    claims = known.get("claims")
    if claims is None:
        return
    results = {}
    for step in by_id.values():
        if _kind_of(step) != "block" or step["block"] != "runAgent":
            continue
        fields = step.get("fields") or {}
        agent, result = fields.get("agent"), fields.get("resultVariable") or "decision"
        if not isinstance(agent, str) or "${" in agent or agent not in claims or "${" in str(result):
            results.setdefault(result, []).append(None)  # not known: nothing is said about it
            continue
        values = claims[agent]
        names = {v.split(".", 1)[0] for v in values or []}
        # a step that has the agent fill in a table asks for claims of its lines, which are not known here
        results.setdefault(result, []).append((agent, names, values is not None or bool(fields.get("table")), bool(fields.get("table"))))
    if not results:
        return
    for step_id, step in by_id.items():
        texts = [v for v in (step.get("fields") or {}).values() if isinstance(v, str)]
        texts += [v for v in (step.get("set") or {}).values() if isinstance(v, str)] if isinstance(step.get("set"), dict) else []
        texts += [w.get("when") for w in step.get("choose") or [] if isinstance(w, dict) and isinstance(w.get("when"), str)]
        texts += _run_values(step)
        said = set()
        for text in texts:
            for result, value in CLAIMED.findall(text):
                givers = results.get(result)
                if not givers or (result, value) in said:
                    continue
                said.add((result, value))
                if any(g is None or g[3] or value in g[1] for g in givers):
                    continue
                agents = " or ".join("“%s”" % g[0] for g in givers)
                if any(g[2] for g in givers):
                    report.warn("steps[%s]" % step_id, "reads “%s” of what the agent %s claimed, and the agent is not told to give it, "
                                "so it may be empty. Name “%s” among the values the agent's profile gives as claims (claims.values)"
                                % (value, agents, value))
                else:
                    report.problem("steps[%s]" % step_id, "reads “%s” of what the agent %s claimed, but the agent gives no claims, so it "
                                   "would always be empty and the installation refuses it. Have the agent give claims with “%s” among "
                                   "claims.values (apply that change of the agent first), or read the value from elsewhere"
                                   % (value, agents, value))


# --- writing ---------------------------------------------------------------------------------------------------

def bpmn(schema, plan, solution=None):
    """The workflow as BPMN XML, from a plan check() passed."""
    blocks = {b["key"]: b for b in schema.file("blocks.json")}
    namespaces = schema.file("workflow.json")["document"]["namespaces"]
    steps = {s["id"]: s for s in plan["steps"]}
    errors = sorted({code for s in plan["steps"] for code in (s.get("onError") or {}) if code != "*"})
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<definitions xmlns=%s xmlns:flowable=%s xmlns:agentric=%s targetNamespace=%s>'
           % (quoteattr(namespaces["bpmn"]), quoteattr(namespaces["flowable"]), quoteattr(namespaces["agentric"]),
              quoteattr("aglium.agentricos." + (solution or "workflows")))]
    for code in errors:
        out.append('  <error id="error_%s" name="%s" errorCode="%s"/>' % (code.lower(), code, code))
    if plan.get("about"):
        out.append("  <!-- %s -->" % escape(plan["about"]).replace("--", "-"))
    out.append('  <process id=%s name=%s isExecutable="true"%s>' % (quoteattr(plan["key"]), quoteattr(plan["name"]), _worth(plan)))
    out.append('    <startEvent id="start"/>')
    flows = [("start", plan["start"], None, False)]
    for step in plan["steps"]:
        out += ["    " + drawing.meant_comment(step["id"], one) for one in step.get("meantToReplace") or []]
        out += _element(step, blocks)
        kind = _kind_of(step)
        if kind in ("block", "set", "approval", "run"):
            flows.append((step["id"], step["next"], None, False))
        if kind == "choose":
            for way in step["choose"]:
                flows.append((step["id"], way["to"], way.get("when"), bool(way.get("otherwise"))))
        for code, target in (step.get("onError") or {}).items():
            boundary = "%s_%s" % (step["id"], "error" if code == "*" else code.lower())
            ref = "" if code == "*" else ' errorRef="error_%s"' % code.lower()
            out.append('    <boundaryEvent id="%s" attachedToRef="%s"><errorEventDefinition%s/></boundaryEvent>' % (boundary, step["id"], ref))
            flows.append((boundary, target, None, False))
        if isinstance(step.get("timer"), dict):
            timer = step["timer"]
            boundary = step["id"] + "_time"
            definition = ("<timeDuration>%s</timeDuration>" % escape(timer["after"])) if timer.get("after") else ("<timeDate>%s</timeDate>" % escape(timer["at"]))
            out.append('    <boundaryEvent id="%s" attachedToRef="%s"><timerEventDefinition>%s</timerEventDefinition></boundaryEvent>' % (boundary, step["id"], definition))
            flows.append((boundary, timer["to"], None, False))
    for n, (source, target, condition, otherwise) in enumerate(flows, 1):
        flow_id = "f%d" % n
        if otherwise:
            out = [line.replace('<exclusiveGateway id="%s"' % source, '<exclusiveGateway id="%s" default="%s"' % (source, flow_id)) for line in out]
        if condition:
            out.append('    <sequenceFlow id="%s" sourceRef="%s" targetRef="%s"><conditionExpression><![CDATA[%s]]></conditionExpression></sequenceFlow>'
                       % (flow_id, source, target, _cdata(condition)))
        else:
            out.append('    <sequenceFlow id="%s" sourceRef="%s" targetRef="%s"/>' % (flow_id, source, target))
    out.append("  </process>")
    out.append("</definitions>")
    return "\n".join(out) + "\n"


def _worth(item):
    return "".join(" agentric:%s=%s" % (k, quoteattr(str(item[k]))) for k in ESTIMATE if item.get(k) not in (None, ""))


def _cdata(text):
    return str(text).replace("]]>", "]]]]><![CDATA[>")


def _field(name, value):
    value = "" if value is None else value
    if isinstance(value, (bool, int, float)):
        value = str(value).lower() if isinstance(value, bool) else str(value)
    if isinstance(value, (dict, list)):
        raise ValueError("field %s: a value is a text or an expression" % name)
    kind = "expression" if "${" in value else "string"
    return '<flowable:field name=%s><flowable:%s><![CDATA[%s]]></flowable:%s></flowable:field>' % (quoteattr(name), kind, _cdata(value), kind)


def _element(step, blocks):
    kind = _kind_of(step)
    sid, name = step["id"], quoteattr(step.get("name") or step["id"])
    if kind == "end":
        return ['    <endEvent id="%s"/>' % sid]
    if kind == "choose":
        return ['    <exclusiveGateway id="%s" name=%s/>' % (sid, name)]
    if kind == "approval":
        return ['    <userTask id="%s" name=%s flowable:category="approval"%s/>' % (sid, name, _worth(step))]
    if kind == "run":
        lines = ['    <callActivity id="%s" name=%s calledElement=%s>' % (sid, name, quoteattr(step["run"].strip()))]
        give, back = step.get("give") or {}, step.get("takeBack") or {}
        if give or back:
            lines.append('      <extensionElements>')
            for there, value in give.items():
                value = value.strip()
                source = ("sourceExpression=%s" % quoteattr(value)) if "${" in value else ("source=%s" % quoteattr(value))
                lines.append('        <flowable:in %s target=%s/>' % (source, quoteattr(there)))
            for here, there in back.items():
                lines.append('        <flowable:out source=%s target=%s/>' % (quoteattr(there), quoteattr(here)))
            lines.append('      </extensionElements>')
        lines.append('    </callActivity>')
        return lines
    if kind == "set":
        script = "".join("${execution.setVariable('%s', %s)}" % (k, v.strip()[2:-1].strip()) for k, v in step["set"].items())
        return ['    <scriptTask id="%s" name=%s scriptFormat="juel" flowable:autoStoreVariables="false"%s>' % (sid, name, _worth(step)),
                '      <script><![CDATA[%s]]></script>' % _cdata(script), '    </scriptTask>']
    block = blocks[step["block"]]
    fields = step.get("fields") or {}
    lines = []
    if block["attachment"] == "listener":
        lines.append('    <receiveTask id="%s" name=%s%s>' % (sid, name, _worth(step)))
        lines.append('      <extensionElements>')
        lines.append('        <flowable:executionListener event="start" delegateExpression="%s">' % block["expression"])
        lines += ["          " + _field(k, v) for k, v in fields.items()]
        lines.append('        </flowable:executionListener>')
        lines.append('        <flowable:executionListener event="end" delegateExpression="%s"/>' % block["expression"])
        lines.append('      </extensionElements>')
        lines.append('    </receiveTask>')
        return lines
    asynchronous = ' flowable:async="true"' if block.get("async") or step.get("async") else ""
    lines.append('    <serviceTask id="%s" name=%s%s%s flowable:delegateExpression="%s">' % (sid, name, asynchronous, _worth(step), block["expression"]))
    if fields:
        lines.append('      <extensionElements>')
        lines += ["        " + _field(k, v) for k, v in fields.items()]
        lines.append('      </extensionElements>')
    lines.append('    </serviceTask>')
    return lines
