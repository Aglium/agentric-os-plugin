"""Checks a workflow's scenarios (scenarios/<workflow>.json of a solution) the way the installation will, and writes them.

Scenarios are what a workflow has to do, written as situations it is tried on: what starts a case, what the connected
systems, the agents and the people answer in it, and what the case has to come to. They are given as data shaped like
scenarios.schema.json, {scenarios: [...]}, and checked against the schema and for what the schema says only in words:
every scenario has a name of its own and says at least one thing the case has to come to, an operation answers or
refuses but not both, and nothing has to be done and never done at once. When the installation's connections and agents
are known, every operation and agent named has to be one of them. The installation checks them again when they are
proposed, and runs them (run_scenarios); nothing here runs a workflow. They are written as JSON, which the installation
reads as it reads YAML and the plugin can read back, so a solution's scenarios are checked and proposed with it.
"""
import json

import schema_check
from build_workflow import Report


def scenarios_of(given):
    """The scenarios as the file holds them, {scenarios: [...]}, from that or from the list alone."""
    if isinstance(given, list):
        return {"scenarios": given}
    return given


def check(schema, given, known=None):
    """What is wrong with a workflow's scenarios and what is worth knowing, as a report. known: what the installation
    or the solution offers ({"connections": {name: {operation: kind}}, "agents": set}, each left out when unknown)."""
    report = Report()
    known = known or {}
    scenarios = scenarios_of(given)
    if not isinstance(scenarios, dict):
        report.problem("scenarios", "have to be the workflow's scenarios as {scenarios: [...]}, each with a name, a "
                                    "situation and what it has to come to (expect)")
        return report
    for where, what in schema_check.problems(schema.file("scenarios.schema.json"), scenarios):
        report.problem(where or "scenarios", what)
    if report.problems:
        return report

    connections = known.get("connections")
    agents = known.get("agents")

    def operation(ref, at, called, action=False):
        if connections is None:
            return
        connection, name = ref.split(".", 1)
        if connection not in connections:
            report.problem(at, "%s names the connection “%s”, which is not there. The connections: %s"
                           % (called, connection, ", ".join(sorted(connections)) or "none yet"))
        elif name not in connections[connection]:
            report.problem(at, "%s names “%s”, which “%s” does not offer" % (called, name, connection))
        elif action and connections[connection][name] == "read":
            report.warn(at, "%s names “%s” of “%s” as an action, but it only reads: a read is never an action taken"
                        % (called, name, connection))

    seen = {}
    for i, scenario in enumerate(scenarios["scenarios"]):
        name = str(scenario.get("name") or "").strip()
        at = "scenarios[%s]" % (name or i)
        called = "The scenario “%s”" % name if name else "Scenario %d" % (i + 1)
        if not name:
            report.problem(at, "%s needs a name saying what happens, such as The customer was not found" % called)
        elif name.lower() in seen:
            report.problem(at, "Two scenarios are called “%s”: each needs a name of its own, people tell them apart by it" % name)
        seen[name.lower()] = True

        expect = scenario.get("expect") or {}
        if not any(v not in (None, [], {}, "") for v in expect.values()):
            report.problem(at, "%s says nothing the case has to come to: say at least one thing under expect, such as "
                               "ends, outcome or actionsDone" % called)
        world = scenario.get("world") or {}
        answers = []
        for j, entry in enumerate(world.get("connections") or []):
            where = "%s.world.connections[%d]" % (at, j)
            if "answer" in entry and "refused" in entry:
                report.problem(where, "%s says “%s” both answers and refuses: say one of them" % (called, entry["operation"]))
            operation(entry["operation"], where, called)
            if entry.get("afterAction"):
                operation(entry["afterAction"], where, called, action=True)
            same = (entry["operation"], json.dumps(entry.get("when"), sort_keys=True), entry.get("afterAction"))
            if same in answers:
                report.warn(where, "%s answers “%s” twice for the same calls: only the first of them is ever taken"
                            % (called, entry["operation"]))
            answers.append(same)
        for key, play in (world.get("agents") or {}).items():
            where = "%s.world.agents[%s]" % (at, key)
            if agents is not None and key not in agents:
                report.problem(where, "%s names the agent “%s”, which is not there" % (called, key))
            if play.get("real") and expect.get("mostCost") is None:
                report.warn(where, "%s asks the agent “%s” for real, at what it costs: say what the case may cost at "
                                   "most (expect.mostCost, in dollars)" % (called, key))
            decides = play.get("decides")
            for decision in decides if isinstance(decides, list) else [decides] if decides else []:
                for command in decision.get("commands") or []:
                    operation(command["operation"], where, called, action=True)
        for ref in ((world.get("people") or {}).get("approvals") or {}):
            where = "%s.world.people.approvals" % at
            if "." not in ref:
                report.problem(where, "%s names “%s” for a person to approve: name the action as connection.operation"
                               % (called, ref))
            else:
                operation(ref, where, called, action=True)

        done = [a["operation"] for a in expect.get("actionsDone") or []]
        for ref in done:
            operation(ref, "%s.expect.actionsDone" % at, called, action=True)
        for ref in expect.get("neverDone") or []:
            operation(ref, "%s.expect.neverDone" % at, called, action=True)
            if ref in done:
                report.problem("%s.expect" % at, "%s says “%s” has to be done and must never be done" % (called, ref))
        for ref in expect.get("approvalsAsked") or []:
            operation(ref, "%s.expect.approvalsAsked" % at, called, action=True)
    return report


def scenarios_json(given):
    return json.dumps(scenarios_of(given), ensure_ascii=False, indent=2) + "\n"
