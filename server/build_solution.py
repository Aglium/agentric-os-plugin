"""Checks a solution (solution.yaml and the files it names, in one folder) the way the installation will install it,
and writes solution.yaml from it.

The solution is given as data shaped like solution.yaml; its workflows, rules and texts are files of the folder
(workflows written by write_workflow, their scenarios by write_scenarios, in JSON). Everything it names has to be there: a file, the process of the key it says,
a table of rules its policy names, an agent, a text or a connection's operation a workflow or an agent uses.
"""
import json
import os
import re
import xml.etree.ElementTree as ElementTree

import schema_check
import build_data
import build_reach
import build_scenarios
import build_workflow
import drawing
import judged_values
import yaml_out
from build_workflow import Report, runs_again

BPMN = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
FLOWABLE = "{http://flowable.org/bpmn}"
DMN = re.compile(r"\{https://www\.omg\.org/spec/DMN/[^}]*\}")


def decisions_in(path):
    """The keys (ids) of the decisions a DMN file defines."""
    root = ElementTree.parse(path).getroot()
    return [element.get("id") for element in root.iter() if element.tag.endswith("}decision") and element.get("id")]


def process_of(path):
    """The process a BPMN file holds: its id, and what its steps name ({field: [values]} of the blocks' fields)."""
    root = ElementTree.parse(path).getroot()
    processes = [p for p in root.iter(BPMN + "process")]
    named = {}
    for field in root.iter(FLOWABLE + "field"):
        texts = [t.text or "" for t in field if t.tag in (FLOWABLE + "string",)]
        if texts:
            named.setdefault(field.get("name"), []).append(texts[0].strip())
    return [p.get("id") for p in processes], named


def calls_in(path):
    """The workflows a BPMN file's steps run (calledElement of its callActivity steps), expressions left out."""
    root = ElementTree.parse(path).getroot()
    return {c.get("calledElement").strip() for c in root.iter(BPMN + "callActivity")
            if c.get("calledElement") and "${" not in c.get("calledElement")}


def solution_calls(folder, solution):
    """{workflow key: the workflows it runs, by their keys} of the solution's workflows whose files can be read."""
    calls = {}
    for case_type in (solution or {}).get("caseTypes") or []:
        if not isinstance(case_type, dict) or not case_type.get("key") or not case_type.get("process"):
            continue
        path = os.path.join(os.path.abspath(os.path.expanduser(folder)), *str(case_type["process"]).split("/"))
        try:
            calls[case_type["key"]] = calls_in(path)
        except (OSError, ElementTree.ParseError):
            pass
    return calls


def world_of(folder, solution, known=None, read=None):
    """What the solution's files say beside one workflow: its other workflows, tables of rules, calculations and texts. What
    a file does not give is asked of the installation through read (see drawing.World); a file that cannot be read is left
    out here, as check() says it."""
    known, solution = known or {}, solution if isinstance(solution, dict) else {}
    folder = os.path.abspath(os.path.expanduser(folder)) if folder else None

    def text(name):
        with open(os.path.join(folder, *str(name).split("/")), encoding="utf-8-sig") as f:
            return f.read()

    def each(items, read_one):
        for item in solution.get(items) or [] if folder else []:
            try:
                read_one(item)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, ElementTree.ParseError):
                continue

    processes, workflows, tables, calculations, texts = {}, dict(known.get("processes") or {}), {}, {}, {}

    def workflow(item):
        workflows[item["key"]] = item["processKey"]
        processes[item["processKey"]] = drawing.Model(text(item["process"]))

    def calculation(item):
        lines = yaml_out.read(text(item["file"]))["lines"]
        if all(isinstance(line, dict) for line in lines):
            calculations[item["key"]] = lines

    each("caseTypes", workflow)
    each("decisions", lambda name: tables.update(drawing.tables_in(text(name))))
    each("calculations", lambda item: calculation(item) if str(item["file"]).lower().endswith((".yaml", ".yml")) else None)
    each("texts", lambda item: texts.update({item["key"]: text(item["file"])}))
    return drawing.World(processes, workflows, tables, calculations, texts, known.get("connections"), read)


def workflows_in_order(case_types, calls):
    """The solution's workflows, each after the workflows it runs, so that every draft applied in this order finds the
    workflows it runs already published. A circle is kept in the order given (and refused by check)."""
    case_types = [c for c in case_types or [] if isinstance(c, dict)]
    by_key = {c.get("key"): c for c in case_types}
    ordered, placed, visiting = [], set(), set()

    def place(case_type):
        mark = id(case_type)
        if mark in placed or mark in visiting:
            return
        visiting.add(mark)
        for called in sorted(calls.get(case_type.get("key")) or ()):
            if called in by_key and called != case_type.get("key"):
                place(by_key[called])
        visiting.discard(mark)
        placed.add(mark)
        ordered.append(case_type)

    for case_type in case_types:
        place(case_type)
    return ordered


def check(schema, folder, solution, known=None):
    """What is wrong with a solution in a folder. known: what the installation offers ({"connections": {name:
    {operation: kind}}, "agents": set, "texts": set, "rules": set, "calculations": set, "world": what there is beside a
    workflow (world_of)}, each left out when unknown)."""
    report = Report()
    known = known or {}
    folder = os.path.abspath(os.path.expanduser(folder))
    if not isinstance(solution, dict):
        report.problem("solution", "has to be the solution as an object, shaped like solution.yaml")
        return report
    for where, what in schema_check.problems(schema.file("solution.schema.json"), solution):
        if where.endswith("].reach") and "not something this can have" in what:
            what = ("is not taken by this installation, which is of an earlier version and cannot tell how far agents move a result: leave "
                    "reach out of solution.yaml until the installation is up to date, and tell the user that nothing holds it there")
        report.problem(where or "solution", what)
    if report.problems:
        return report

    def exists(name, where):
        path = os.path.join(folder, *str(name).split("/"))
        if not os.path.isfile(path):
            report.problem(where, "names %s, which is not in %s" % (name, folder))
            return None
        return path

    rules = set(known.get("rules") or set())
    for i, name in enumerate(solution.get("decisions") or []):
        path = exists(name, "decisions[%d]" % i)
        if path:
            try:
                found = decisions_in(path)
            except ElementTree.ParseError as error:
                report.problem("decisions[%d]" % i, "%s is not a readable DMN document: %s" % (name, error))
                continue
            if not found:
                report.problem("decisions[%d]" % i, "%s defines no decision" % name)
            rules.update(found)
    texts = set(known.get("texts") or set()) | {t["key"] for t in solution.get("texts") or []}
    for i, text in enumerate(solution.get("texts") or []):
        exists(text["file"], "texts[%d]" % i)
    calculations = set(known.get("calculations") or set()) | {c["key"] for c in solution.get("calculations") or []}
    for i, calculation in enumerate(solution.get("calculations") or []):
        if not re.search(r"\.(ya?ml|xlsx)$", str(calculation["file"]), re.I):
            report.problem("calculations[%d]" % i, "names %s: a calculation is a file written line by line (.yaml, "
                                                   "write_calculation) or the business's own Excel model (.xlsx)" % calculation["file"])
        exists(calculation["file"], "calculations[%d]" % i)
    agents = set(known.get("agents") or set()) | {a["key"] for a in solution.get("agents") or []}
    connections = known.get("connections")

    for i, agent in enumerate(solution.get("agents") or []):
        where = "agents[%s]" % agent["key"]
        for list_name in ("tools", "commands"):
            for ref in agent.get(list_name) or []:
                connection, operation = ref.split(".", 1)
                if connections is None:
                    continue
                if connection not in connections:
                    report.problem(where, "%s names the connection “%s”, which is not there. The connections: %s"
                                   % (list_name, connection, ", ".join(sorted(connections)) or "none yet"))
                elif operation not in connections[connection]:
                    report.problem(where, "%s names “%s”, which “%s” does not offer" % (list_name, operation, connection))
                elif list_name == "tools" and connections[connection][operation] != "read":
                    report.problem(where, "tools are reads, but “%s” of “%s” changes something: list it under commands" % (operation, connection))
        for helper in agent.get("helpers") or []:
            other = helper if isinstance(helper, str) else helper.get("agent")
            if other not in agents:
                report.problem(where, "asks the agent “%s” for help, which is not there" % other)
        for other in (agent.get("checker"), (agent.get("whenStuck") or {}).get("senior")):
            if other and other not in agents:
                report.problem(where, "names the agent “%s”, which is not there" % other)

    calls = solution_calls(folder, solution)
    world = known.get("world") or world_of(folder, solution, known, known.get("read"))
    run_by_others = set().union(*calls.values()) if calls else set()
    workflows = None if known.get("workflows") is None else set(known["workflows"])
    if workflows is not None:
        workflows |= {c["key"] for c in solution.get("caseTypes") or []}
    process_keys = dict(known.get("processes") or {})
    process_keys.update({c["key"]: c["processKey"] for c in solution.get("caseTypes") or []})
    keys = [c["key"] for c in solution.get("caseTypes") or []]
    for key in set(k for k in keys if keys.count(k) > 1):
        report.problem("caseTypes", "Two workflows have the key “%s”" % key)
    for case_type in solution.get("caseTypes") or []:
        where = "caseTypes[%s]" % case_type["key"]
        path = exists(case_type["process"], where)
        if case_type.get("policy") and case_type["policy"] not in rules:
            report.problem(where, "is judged by the rules “%s”, which no DMN file of the solution defines%s"
                           % (case_type["policy"], "" if known.get("rules") is None else " and the installation does not have"))
        if not case_type.get("shadow"):
            report.warn(where, "is not in Test run (shadow: true): a new workflow starts there, and goes Live as its own later change")
        if case_type.get("scenarios") and case_type.get("tenantId"):
            report.problem(where, "is a tenant's own version of a workflow, which carries no scenarios: scenarios are kept "
                                  "only for the workflow every tenant shares")
        elif case_type.get("scenarios"):
            check_scenarios_file(schema, report, folder, case_type,
                                 {"connections": connections, "agents": agents if known.get("agents") is not None else None,
                                  "refuses": known.get("refuses"), "operations": known.get("operations")})
        else:
            report.warn(where, "has no scenarios: nothing shows that a change of it still does what it must. Write the "
                               "situations it has to handle (write_scenarios) and name the file under scenarios")
        if case_type.get("data") and case_type.get("tenantId"):
            report.problem(where, "is a tenant's own version of a workflow, which carries no lines about its data: they are "
                                  "kept only for the workflow every tenant shares")
        elif case_type.get("data"):
            check_data_file(schema, report, folder, case_type)
        if case_type.get("reach") and case_type.get("tenantId"):
            report.problem(where, "is a tenant's own version of a workflow, which carries no lines about how far agents may move its "
                                  "results: they are kept only for the workflow every tenant shares")
        if not case_type.get("startOn") and not case_type.get("schedule") and case_type["key"] not in run_by_others:
            report.warn(where, "starts on no event and at no time, and no workflow of the solution runs it: nothing will "
                               "open a case of it")
        if not path:
            continue
        try:
            processes, named = process_of(path)
        except ElementTree.ParseError as error:
            report.problem(where, "%s is not a readable BPMN document: %s" % (case_type["process"], error))
            continue
        if processes != [case_type["processKey"]]:
            report.problem(where, "%s holds the process %s, not “%s” (processKey)" % (case_type["process"], ", ".join(processes) or "none", case_type["processKey"]))
        for agent in named.get("agent", []) + named.get("checker", []):
            if agent not in agents:
                report.problem(where, "a step asks the agent “%s”, which neither the solution nor the installation has" % agent)
        for text in named.get("template", []):
            if text not in texts:
                report.problem(where, "a step writes from the text “%s”, which neither the solution nor the installation has" % text)
        for said in named.get("rules", []):
            for table in said.split(","):
                if table.strip() not in rules:
                    report.problem(where, "a step asks the rules “%s”, which neither the solution nor the installation has" % table.strip())
        for calculation in named.get("calculation", []):
            if calculation not in calculations:
                report.problem(where, "a step works out the calculation “%s”, which neither the solution nor the installation has" % calculation)
        def is_this(name, case_type=case_type):
            return name == case_type["key"] or process_keys.get(name) == case_type["processKey"] or name == case_type["processKey"]

        for called in sorted(calls.get(case_type["key"]) or ()):
            if is_this(called):
                report.problem(where, "a step runs this workflow itself: a workflow cannot run itself")
            elif workflows is not None and called not in workflows:
                report.problem(where, "a step runs the workflow “%s”, which neither the solution nor the installation has" % called)
            else:
                way = runs_again(called, is_this, calls)
                if way:
                    report.problem(where, "a step runs “%s”, which runs this workflow again (%s): workflows cannot run "
                                          "one another in a circle" % (called, " → ".join([case_type["key"]] + way)))
        if connections is not None:
            for connection in named.get("connector", []):
                if connection not in connections:
                    report.problem(where, "a step calls the connection “%s”, which is not there" % connection)
        _check_silences(schema, folder, path, case_type, world, known, report)
    return report


def _check_silences(schema, folder, path, case_type, world, known, report):
    """What a workflow of the solution would do without a word, as build_workflow says it of a plan, read from its file."""
    with open(path, encoding="utf-8-sig") as f:
        xml = f.read()
    model = drawing.Model(xml)
    build_workflow.say_silences(case_type["processKey"], model, world.beside(case_type["processKey"], model), drawing.meant_in(xml),
                                known, report, lambda step: "caseTypes[%s]%s" % (case_type["key"], ".steps[%s]" % step.id if step else ""))
    beside, named = world.beside(case_type["processKey"], model), set()
    if case_type.get("reach") and not case_type.get("tenantId"):
        named = check_reach_file(schema, report, folder, case_type, reach_steps(case_type["processKey"], model, beside))
    if not case_type.get("tenantId"):
        judged_values.say(schema, case_type["processKey"], beside, named, report,
                          lambda step: "caseTypes[%s].steps[%s]" % (case_type["key"], step.id))


def reach_steps(process, model, world):
    """The steps that work out a calculation in a workflow and in those it runs, as far as they are known here."""
    found, seen, todo = {}, set(), [(process, model)]
    while todo:
        key, one = todo.pop()
        if one is None or key in seen:
            continue
        seen.add(key)
        found.update(judged_values.calculating_steps(one, world))
        tables = [t for e in one.elements.values() if e.block == "decide" for t in drawing.rules_of(e)]
        for element in one.elements.values():
            if element.kind == "callActivity":
                todo += [(world.workflows.get(called, called), world.process(called)) for called in world.called(element, tables)]
    return found


def what_is_left(solution, connections=None):
    """What stands between a solution nothing stops from being proposed and one that is ready to work, each with what to
    do: what only its scenarios, the installation, a person or a live run settles."""
    left = []

    def leave(where, what, to_do):
        left.append({"where": where, "what": what, "toDo": to_do})

    for c in connections or []:
        name = c.get("connector") if isinstance(c, dict) else None
        if name:
            leave("the connection %s" % name, "It has not been tried: how its routes take a refusal, no answer or an answer that "
                  "cannot be read shows against a stand-in of its system, which the installation runs on the draft",
                  "propose it, then read check_connection with the draft's changeId until everything there passed")
    for c in solution.get("calculations") or []:
        leave("the calculation %s" % c["key"], "It is not proposed with the solution, and nothing has worked it out yet",
              "propose it with propose_change (kind calculation), and try it on values whose result the person knows "
              "(try_calculation)")
    for c in solution.get("caseTypes") or []:
        named = "the workflow %s" % c["key"]
        if c.get("tenantId"):
            leave(named, "It is a tenant's own version, which carries no scenarios of its own",
                  "read get_obligations with its draft's changeId: what is open there holds it back")
        elif c.get("scenarios"):
            leave(named, "Its scenarios are written, not run: nobody has seen yet what the workflow does in them",
                  "once proposed, run them on the draft (run_scenarios with its changeId), show the person what each came to and have "
                  "them approved; then read get_obligations with the changeId: every situation and question still open there, the "
                  "values nobody has tried it without included, is left too")
        else:
            leave(named, "It has no scenarios, so nothing shows what it does in any situation",
                  "write the situations it has to handle with the person (write_scenarios), a system that refuses and one that does "
                  "not answer among them. A value that is missing needs none: the installation tries that itself beside each "
                  "scenario that passes")
        if c.get("data") and not c.get("tenantId"):
            leave(named, "What its data file says is proposed, not confirmed: no line holds a change back until a person "
                         "confirmed it, and whether each holds shows only in runs of its scenarios",
                  "once proposed and applied, run the scenarios and read get_data; show the owner each line and have them "
                  "confirm it in the Control Center, on the workflow's data. Installed from the folder as a solution, the "
                  "lines arrive confirmed, so whoever installs it answers for them: only once the owner has read each")
        elif not c.get("tenantId"):
            leave(named, "Nobody has said what is right when a value it works from is missing: every such value is undecided",
                  "after a run of its scenarios, get_data lists the values it depends on: propose lines about them with the "
                  "owner (check_data, write_data or propose_data), and have the owner confirm them on the screen")
        if c.get("reach") and not c.get("tenantId"):
            leave(named, "What its reach file says is proposed, not confirmed: how far agents may move a result holds nothing until a "
                         "person confirmed it, and how far they can move it now shows only once it is proposed",
                  "once proposed, read get_reach with the draft's changeId, show the owner the figures and each line, and have them "
                  "confirm it in the Control Center. Installed from the folder as a solution, the lines arrive confirmed, so whoever "
                  "installs it answers for them: only once the owner has named each number")
        leave(named, "How the real systems answer and what the agents decide on real cases shows only in a live run",
              "apply it in Test run, where it records what it would do and sends nothing, and look at real cases with the person "
              "before it goes Live")
    return left


def standing_said(report, left):
    """How a checked solution stands, in a sentence that never says more than is known."""
    if report.problems:
        return "It cannot be proposed yet: %d thing%s to fix first." % (len(report.problems), "" if len(report.problems) == 1 else "s")
    return ("Nothing found here stops it being proposed. That does not make it ready to work: %d thing%s left, each with what to do. "
            "Tell the person what is left; do not call it ready." % (left, " is" if left == 1 else "s are"))


def read_scenarios(folder, name):
    """A workflow's scenarios file of a solution: (its scenarios, None) when it is JSON, (None, None) when it is YAML,
    which the plugin does not read, or (None, what is wrong) when it is missing, unreadable or empty."""
    path = os.path.join(os.path.abspath(os.path.expanduser(folder)), *str(name).split("/"))
    if not os.path.isfile(path):
        return None, "names the scenarios %s, which are not in %s" % (name, folder)
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as error:
        return None, "the scenarios %s cannot be read: %s" % (name, error)
    if not text.strip():
        return None, "the scenarios %s are empty" % name
    try:
        return json.loads(text), None
    except ValueError:
        if str(name).lower().endswith(".json"):
            return None, "the scenarios %s are not readable JSON: write them again with write_scenarios" % name
        return None, None


def read_data(folder, name, what="data", tool="write_data"):
    """A workflow's data file of a solution (or its reach file): (its lines, None) when it is JSON or the plain YAML the
    plugin reads, or (None, what is wrong)."""
    path = os.path.join(os.path.abspath(os.path.expanduser(folder)), *str(name).split("/"))
    if not os.path.isfile(path):
        return None, "names the %s file %s, which is not in %s" % (what, name, folder)
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as error:
        return None, "the %s file %s cannot be read: %s" % (what, name, error)
    try:
        return json.loads(text), None
    except ValueError:
        pass
    try:
        return yaml_out.read(text), None
    except ValueError as error:
        return None, "the %s file %s cannot be read here (%s): write it again with %s" % (what, name, error, tool)


def check_data_file(schema, report, folder, case_type):
    """The data file a workflow of the solution names: there, and right."""
    where = "caseTypes[%s].data" % case_type["key"]
    data, wrong = read_data(folder, case_type["data"])
    if wrong:
        report.problem(where, wrong)
        return
    found = build_data.check(schema, data)
    for p in found.problems:
        report.problem("%s: %s" % (where, p["where"]), p["what"])
    for w in found.warnings:
        report.warn("%s: %s" % (where, w["where"]), w["what"])
    for l in found.left:
        if l["where"] != "data":
            report.leave("%s: %s" % (where, l["where"]), l["what"], l["toDo"])


def read_reach(folder, name):
    """A workflow's file about how far agents may move its results, read as read_data reads one."""
    return read_data(folder, name, "reach", "write_reach")


def check_reach_file(schema, report, folder, case_type, steps):
    """The reach file a workflow of the solution names: there, and right. Gives the steps its lines are about."""
    where = "caseTypes[%s].reach" % case_type["key"]
    lines, wrong = read_reach(folder, case_type["reach"])
    if wrong:
        report.problem(where, wrong)
        return set()
    found = build_reach.check(schema, lines, case_type["processKey"], steps)
    for p in found.problems:
        report.problem("%s: %s" % (where, p["where"]), p["what"])
    for w in found.warnings:
        report.warn("%s: %s" % (where, w["where"]), w["what"])
    for l in found.left:
        if l["where"] != "reach":
            report.leave("%s: %s" % (where, l["where"]), l["what"], l["toDo"])
    said = build_reach.lines_of(lines)
    said = said.get("reach") if isinstance(said, dict) else None
    return {line["step"] for line in said or [] if isinstance(line, dict) and isinstance(line.get("step"), str)}


def check_scenarios_file(schema, report, folder, case_type, known):
    """The scenarios file a workflow of the solution names: there, and right. One in JSON (write_scenarios) is checked
    whole; one in YAML only for being there, as the plugin does not read YAML: the installation checks it."""
    where = "caseTypes[%s]" % case_type["key"]
    name = str(case_type["scenarios"])
    scenarios, wrong = read_scenarios(folder, name)
    if wrong:
        report.problem(where, wrong)
        return
    if scenarios is None:
        report.warn(where, "the scenarios %s are YAML, which the plugin does not read: they are checked by the "
                           "installation, and not proposed with the solution; propose them with propose_scenarios, "
                           "or write them again as JSON with write_scenarios" % name)
        return
    found = build_scenarios.check(schema, scenarios, {k: v for k, v in known.items() if v is not None})
    for problem in found.problems:
        report.problem(where, "the scenarios %s: %s (%s)" % (name, problem["what"], problem["where"]))


def agents_in_order(agents):
    """The solution's agents, each after the agents it names (its helpers, its checker, its senior), so that every
    draft applied in this order finds the agents it names already there. A circle is kept in the order given."""
    agents = [a for a in agents or [] if isinstance(a, dict) and a.get("key")]
    keys = {a["key"] for a in agents}

    def named(agent):
        names = [h.get("agent") if isinstance(h, dict) else h for h in agent.get("helpers") or []]
        names += [agent.get("checker"), (agent.get("whenStuck") or {}).get("senior")]
        return [n for n in names if n in keys and n != agent["key"]]

    ordered, placed, visiting = [], set(), set()

    def place(agent):
        if agent["key"] in placed or agent["key"] in visiting:
            return
        visiting.add(agent["key"])
        for n in named(agent):
            place(next(a for a in agents if a["key"] == n))
        visiting.discard(agent["key"])
        placed.add(agent["key"])
        ordered.append(agent)

    for agent in agents:
        place(agent)
    return ordered


def solution_yaml(solution):
    return "# What this solution consists of. Built with the agentric-os plugin.\n" + yaml_out.dump(solution)
