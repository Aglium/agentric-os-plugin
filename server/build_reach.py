"""How far agents may move what a workflow works out, as the owner says it (reach.schema.json): for a calculation that works
with values an agent judges, the results that matter and the most all those values may together move any of them. Checked
here against the schema and, where the drawing is at hand, against the step and the calculation a line names; how far
agents can move a result only the installation works out. An AI agent may propose lines; only a person confirms them, on
the screen."""

import json

import schema_check
from build_workflow import Report


def lines_of(given):
    """The lines as the file holds them, {reach: [...]}, from that or from the list alone."""
    return {"reach": given} if isinstance(given, list) else given


def reach_json(given):
    return json.dumps(lines_of(given), ensure_ascii=False, indent=2) + "\n"


def percent(share):
    """A part as people write it: 0.083 is 8.3%."""
    return "%s%%" % number(share * 100)


def number(value):
    """A number short enough to be read: whole when it is large, three figures that say something when it is small."""
    if value != value or value in (float("inf"), float("-inf")):
        return "no number"
    if value == int(value) or abs(value) >= 1000:
        return "{:,}".format(int(round(value)))
    said = ("%.2f" % value) if abs(value) >= 1 else ("%.3g" % value if abs(value) >= 1e-4 else "%.1e" % value)
    return said.rstrip("0").rstrip(".") if "." in said and "e" not in said else said


def within_said(within):
    """How far a line lets agents move a result, in words; None while nobody said."""
    if not isinstance(within, dict):
        return None
    if isinstance(within.get("share"), (int, float)):
        return "at most %s" % percent(within["share"])
    return "at most %s" % number(within["amount"]) if isinstance(within.get("amount"), (int, float)) else None


def check(schema, given, workflow=None, steps=None):
    """What is wrong with a workflow's lines about how far agents may move its results and what is left for the owner, as a
    report. workflow: its process key; steps: the steps that work out a calculation, {"<workflow>/<step>": its lines, or None
    when they are not known here}, left out when the drawing is not at hand."""
    report = Report()
    said = lines_of(given)
    if not isinstance(said, dict):
        report.problem("reach", "has to be the workflow's lines as {reach: [...]}, each with a name, the step that works out the "
                                "calculation, the results that matter and, once the owner said it, how far they may move")
        return report
    plain = set()
    for i, line in enumerate(said["reach"] if isinstance(said.get("reach"), list) else []):
        within = line.get("within") if isinstance(line, dict) else None
        if within is not None and (not isinstance(within, dict) or len([k for k in ("share", "amount") if k in within]) != 1):
            where = "reach[%d].within" % i
            report.problem(where, "says how far as one thing: a share of the result, such as {\"share\": 0.1} for 10%, or an amount in its "
                                  "own unit, such as {\"amount\": 500}; left out while the owner has not said")
            plain.add(where)
    for where, what in schema_check.problems(schema.file("reach.schema.json"), said):
        if not any(where == p or where.startswith(p + ".") for p in plain):
            report.problem(where or "reach", what)
    if report.problems:
        return report
    names, at = set(), {}
    for line in said["reach"]:
        name, step, within = line["name"].strip(), line["step"], line.get("within")
        where = "reach[%s]" % name
        if name.lower() in names:
            report.problem(where, "has the same name as another line: each line is told apart by its name")
        names.add(name.lower())
        if step in at:
            report.problem(where, "is about the same step as the line “%s”: name all the results of a step in one line" % at[step])
        at.setdefault(step, name)
        if steps is not None:
            _check_step(report, where, line, workflow, steps)
        if within is None:
            report.leave(where, "does not say how far the results may move: nobody has decided",
                         "ask the owner how far all that agents judge may together move them, as a share or an amount; never make "
                         "the number up")
        else:
            report.leave(where, "lets agents move the results by %s: that number is the owner's to say" % within_said(within),
                         "propose it only if the owner named it; otherwise leave it out and ask them")
            if within.get("share", 0) >= 1:
                report.warn(where, "a share is a part of the result, so 0.1 is 10%% and this is %s: it lets agents double the "
                                   "result or more" % percent(within["share"]))
        if workflow and not step.startswith(workflow + "/") and (steps is None or step in steps):
            report.warn(where, "names a step of another workflow (%s): that is right only for a workflow this one runs" % step)
    report.leave("reach", "Nobody has confirmed these lines: proposed by an agent, they are only a proposal, and a result is held to "
                          "a line only once a person confirmed it",
                 "after proposing, show the owner each line, how far agents can move its results now (get_reach) and where the "
                 "figures start from, and tell them to confirm those they agree with in the Control Center, on the workflow's "
                 "checks: no access token can confirm, not even on their word")
    return report


def _check_step(report, where, line, workflow, steps):
    step = line["step"]
    if step not in steps:
        # a step of a workflow this one runs may not be known here
        if not workflow or step.startswith(workflow + "/"):
            report.problem(where, "names the step %s, which works out no calculation in this workflow. Those that do: %s"
                           % (step, ", ".join(sorted(steps)) or "none"))
        return
    lines = steps[step]
    if lines is None:
        return
    by_key = {one.get("key"): one for one in lines if isinstance(one, dict)}
    for result in line["results"]:
        one = by_key.get(result)
        if one is None:
            named = [k for k, x in by_key.items() if not x.get("given") and x.get("type") != "text" and not x.get("check")]
            report.problem(where, "names the result “%s”, which the calculation does not have. What it works out: %s"
                           % (result, ", ".join(named[:20]) + (" and %d more" % (len(named) - 20) if len(named) > 20 else "")))
        elif one.get("given") or one.get("type") == "text" or one.get("check"):
            report.problem(where, "names “%s” as a result, but it is %s: name what the calculation works out" % (
                one.get("name") or result, "given to the calculation" if one.get("given") else
                "words" if one.get("type") == "text" else "a check that has to come to zero"))


def loosened(before, after):
    """What of the lines a person confirmed a new wording takes away or changes, in words. before: the lines as the
    installation gives them, with who confirmed each; after: the lines proposed."""
    said = []
    now = {line["name"].strip(): line for line in after}
    for line in before:
        if not isinstance(line, dict) or not isinstance(line.get("confirmed"), dict):
            continue
        name = str(line.get("name") or "").strip()
        new = now.get(name)
        if new is None:
            said.append("takes away “%s” (%s), which a person confirmed" % (name, within_said(line.get("within"))))
            continue
        was, becomes = line.get("within") or {}, new.get("within")
        if was != becomes:
            kind = next(iter(was), None)
            wider = becomes is None or kind not in becomes or becomes[kind] > was[kind]
            said.append("%s “%s” from %s to %s" % ("loosens" if wider else "narrows", name, within_said(was),
                                                  within_said(becomes) or "undecided"))
        elif new.get("step") != line.get("step") or sorted(new.get("results") or []) != sorted(line.get("results") or []):
            said.append("changes what “%s” is about" % name)
    return said
