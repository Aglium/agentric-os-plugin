"""What the owner says about a workflow's data (data.schema.json): for each value it works from, what is right when it is
missing. Checked here against the schema and for what the schema cannot say; whether a line holds only the installation
tells, from the runs of the scenarios. An AI agent may propose lines; only a person confirms them, on the screen."""

import json

import schema_check
from build_workflow import Report

ANSWERS = {"required": "without it nothing is given out: the case stops or goes to a person, who is told it is missing",
           "mayBeReplaced": "something else may stand in its place, and the result says that it is missing",
           "doesNotMatter": "it does not matter: it is neither tried nor asked about"}


def data_of(given):
    """The lines as the file holds them, {data: [...]}, from that or from the list alone."""
    if isinstance(given, list):
        return {"data": given}
    return given


def data_json(given):
    return json.dumps(data_of(given), ensure_ascii=False, indent=2) + "\n"


def check(schema, given, workflow=None):
    """What is wrong with a workflow's lines about its data and what is left for the owner, as a report. workflow: its
    process key, to check that each step named is one of it or of a workflow it runs."""
    report = Report()
    data = data_of(given)
    if not isinstance(data, dict):
        report.problem("data", "has to be the workflow's lines as {data: [...]}, each with a name, the values it is about "
                               "(by the step that gives them) and, once the owner said it, an answer")
        return report
    # said here in the plugin's words, before the schema's own, which cannot say it as plainly
    plain = set()
    for i, line in enumerate(data.get("data") if isinstance(data.get("data"), list) else []):
        if not isinstance(line, dict):
            continue
        answer, where = line.get("answer"), "data[%d]" % i
        if answer == "mayBeReplaced" and not isinstance(line.get("by"), dict):
            report.problem(where, "may be replaced, but does not say by what: give by, with the owner's words and one of "
                                  "value (a fixed one), from (another value, as <workflow>/<step>/<value>) and leftOut")
            plain.add(where)
        elif answer in ("required", "doesNotMatter") and "by" in line:
            report.problem(where, "is %s, so nothing takes the value's place: leave by out, or make it mayBeReplaced"
                           % answer)
            plain.add(where)
    for where, what in schema_check.problems(schema.file("data.schema.json"), data):
        if where in plain:
            continue
        if where.endswith(".by") and "not" in what and "written in a way" in what:
            what = "says more than one thing stands in the value's place: say one of value, from and leftOut"
        report.problem(where or "data", what)
    if report.problems:
        return report
    names, values = {}, {}
    for i, line in enumerate(data["data"]):
        name = line["name"].strip()
        where = "data[%s]" % name
        if name.lower() in names:
            report.problem(where, "has the same name as another line: each line is told apart by its name")
        names[name.lower()] = i
        for of in line["values"]:
            for value in of["values"]:
                key = (of["step"], value)
                if key in values and values[key] != name:
                    report.problem(where, "is about “%s” of %s, which the line “%s” is about already: a value is in one "
                                          "line only" % (value, of["step"], values[key]))
                values[key] = name
        answer, by = line.get("answer"), line.get("by") or {}
        if answer is None:
            report.leave(where, "has no answer: what is right without these values is undecided",
                         "propose an answer (required, mayBeReplaced and by what, or doesNotMatter) for the owner to "
                         "confirm or change, or ask them; a line without one is proposed as undecided")
        elif answer == "mayBeReplaced" and not any(k in by for k in ("value", "from", "leftOut")):
            report.leave(where, "says only in words what may take the place (%s): such a line can be seen broken, never "
                                "shown to hold, so the workflow is not ready while it stays so" % by.get("words"),
                         "ask the owner what exactly stands there: a fixed value, another value (from) or nothing "
                         "(leftOut); or make it required")
        if workflow and any(not of["step"].startswith(workflow + "/") for of in line["values"]):
            report.warn(where, "names a step of another workflow (%s): that is right only for a workflow this one runs"
                               % ", ".join(sorted({of["step"] for of in line["values"]
                                                   if not of["step"].startswith(workflow + "/")})))
    report.leave("data", "Nobody has confirmed these lines: proposed by an agent, they are only a proposal, and only a "
                         "person's confirmation lets a line hold a change back",
                 "after proposing, show the owner each line and its answer, and tell them to confirm those they agree "
                 "with in the Control Center, on the workflow's data: no access token can confirm, not even on their word")
    return report


def answer_said(line):
    """A line's answer in words."""
    answer = line.get("answer")
    if answer is None:
        return "undecided: nobody has said what is right without it"
    said = ANSWERS.get(answer, answer)
    by = line.get("by") or {}
    if answer == "mayBeReplaced":
        if "value" in by:
            said += ": by %s" % json.dumps(by["value"], ensure_ascii=False)
        elif "from" in by:
            said += ": by %s" % by["from"]
        elif by.get("leftOut"):
            said += ": the part is left out"
        if by.get("words"):
            said += " (%s)" % by["words"]
    return said
