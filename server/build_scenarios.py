"""Checks a workflow's scenarios (scenarios/<workflow>.json of a solution) the way the installation will, and writes them.

Scenarios are what a workflow has to do, written as situations it is tried on: what starts a case, what the connected
systems, the agents and the people answer in it, and what the case has to come to. They are given as data shaped like
scenarios.schema.json, {scenarios: [...]}, and checked against the schema and for what the schema says only in words:
every scenario has a name of its own and says at least one thing the case has to come to besides what it may cost, an
operation answers or refuses but not both, and nothing has to be done and never done at once. A system that does not
answer is refused: UNAVAILABLE (nothing was done) or, for an action only, NOT_VERIFIED (it was sent, and nobody can confirm
it was done). No scenario is written for a value that is missing: the installation tries that by itself after each scenario
that passes. When the installation's
connections and agents are known, every operation and agent named has to be one of them. When the workflow's plan is
given, every agent it asks has to be named in every scenario: one not named is a gap, and the scenario fails instead
of asking it, so that no scenario spends money or changes its result by forgetting one. The installation checks them again when they are
proposed, and runs them (run_scenarios); nothing here runs a workflow. They are written as JSON, which the installation
reads as it reads YAML and the plugin can read back, so a solution's scenarios are checked and proposed with it.
"""
import json
import re

import schema_check
from build_workflow import Report


def scenarios_of(given):
    """The scenarios as the file holds them, {scenarios: [...]}, from that or from the list alone."""
    if isinstance(given, list):
        return {"scenarios": given}
    return given


EXPECTED = ("opens", "ends", "outcome", "actionsDone", "neverDone", "approvalsAsked", "neverAsked", "readsDone", "values", "words")


# how a scenario may play an agent, by how the workflow asks it
PLAYS = {"decides": "decides", "moves": "handles", "checks": "checks"}


def agents_asked(plan):
    """The agents a workflow's plan asks, by key, each with how it is asked: decides (a step asks it, runAgent),
    handles (it handles the case, handleCase), handlesByBlocks (it handles the case through blocks the step describes,
    so it cannot be scripted move by move), checks (it checks such a step). Agents named by an expression are left out."""
    asked = {}

    def add(agent, role):
        if isinstance(agent, str) and agent and "${" not in agent:
            asked.setdefault(agent, set()).add(role)

    for step in (plan or {}).get("steps") or []:
        if not isinstance(step, dict):
            continue
        fields = step.get("fields") or {}
        if step.get("block") == "runAgent":
            add(fields.get("agent"), "decides")
        elif step.get("block") == "handleCase":
            add(fields.get("agent"), "handlesByBlocks" if fields.get("blocks") else "handles")
            add(fields.get("checker"), "checks")
    return asked


def runs_others(plan):
    """Whether a step of the plan runs another workflow, whose agents the plan does not show."""
    return any(isinstance(step, dict) and step.get("run") for step in (plan or {}).get("steps") or [])


READINGS = ("pages", "failed", "neverRead")


def file_said(file):
    """What is wrong in how a file is read, in plain words, or None: it holds at most one of pages, failed and
    neverRead, and unreadPages only with pages."""
    if not isinstance(file, dict):
        return None
    said = [k for k in READINGS if k in file]
    name = "The file “%s”" % file["name"] if isinstance(file.get("name"), str) and file["name"].strip() else "A file"
    if len(said) > 1:
        return ("%s says %s: say one of them, what reading it gives (pages), why reading it failed (failed) or that "
                "reading it never finishes (neverRead)" % (name, " and ".join(
                    {"pages": "what reading it gives", "failed": "that reading it failed",
                     "neverRead": "that reading it never finishes"}[k] for k in said)))
    if "unreadPages" in file and "pages" not in file:
        return ("%s names pages that could not be read (unreadPages) but gives no pages that were: unreadPages goes "
                "only with pages, for a file read in part" % name)
    return None


def files_of(scenario):
    """Where a scenario lists files: (path inside the scenario, the list)."""
    if not isinstance(scenario, dict):
        return []
    found = []
    for part in ("situation", "world"):
        files = (scenario.get(part) or {}).get("files") if isinstance(scenario.get(part), dict) else None
        if isinstance(files, list):
            found.append(("%s.files" % part, files))
    return found


def settings_read(plan):
    """The installation's details a plan reads, by key, or None when it reads one by a key it works out."""
    text = json.dumps(plan, ensure_ascii=False)
    if re.search(r"settings\.get\([^,()]*,\s*(?![\s'\"\\])", text) or re.search(r"settings\[", text):
        return None
    keys = set(re.findall(r"settings\.get\([^,()]*,\s*\\?['\"]([A-Za-z][A-Za-z0-9_.-]*)\\?['\"]", text))
    keys |= set(re.findall(r"settings\.([A-Za-z][A-Za-z0-9_.-]*)", text)) - {"get"}
    return keys


def reads_setting(read, key):
    return key in read or any(k.startswith(key + ".") or key.startswith(k + ".") for k in read)


def arguments_taken(plan, ref):
    """The arguments the action ref (connection.operation) is given by the steps of a plan that take it, by their first
    name, or None when that cannot be told: no step takes it, one gives it all its arguments at once, an agent handles
    the case (and may take any action with any arguments), or the plan runs other workflows."""
    if not plan or runs_others(plan) or "." not in ref:
        return None
    connection, operation = ref.split(".", 1)
    taken, found = set(), False
    for step in plan.get("steps") or []:
        if not isinstance(step, dict):
            continue
        fields = step.get("fields") or {}
        if step.get("block") == "handleCase":
            return None
        if step.get("block") == "callConnector" and fields.get("connector") == connection \
                and fields.get("operation") == operation:
            if fields.get("arguments"):
                return None
            found = True
            taken |= {name[4:].split(".", 1)[0] for name in fields if name.startswith("arg.")}
    return taken if found else None


def catches_unanswered(plan, ref):
    """Whether a step of the plan that takes the action ref has a way out for exactly UNAVAILABLE; None when the plan does
    not show it: there is none, no step takes the action, or another workflow or an agent may take it."""
    if not plan or runs_others(plan) or "." not in ref:
        return None
    connection, operation = ref.split(".", 1)
    steps = [s for s in plan.get("steps") or [] if isinstance(s, dict)]
    taking = [s for s in steps if s.get("block") == "callConnector" and (s.get("fields") or {}).get("connector") == connection
              and (s.get("fields") or {}).get("operation") == operation]
    if not taking or any(s.get("block") == "handleCase" for s in steps):
        return None
    return any("UNAVAILABLE" in (s.get("onError") or {}) for s in taking)


def check(schema, given, known=None, plan=None):
    """What is wrong with a workflow's scenarios and what is worth knowing, as a report. known: what the installation
    or the solution offers ({"connections": {name: {operation: kind}}, "agents": set, "refuses": {name: {operation:
    [{status, reason, when}]}}, "operations": {name: {operation: its declaration}}, each left out when unknown);
    plan: the workflow's plan, to check that every agent it asks is named."""
    report = Report()
    known = known or {}
    scenarios = scenarios_of(given)
    if not isinstance(scenarios, dict):
        report.problem("scenarios", "have to be the workflow's scenarios as {scenarios: [...]}, each with a name, a "
                                    "situation and what it has to come to (expect)")
        return report
    # said here in the plugin's words, before the schema's own, which cannot say it as plainly
    nothing = set()
    for i, scenario in enumerate(scenarios.get("scenarios") if isinstance(scenarios.get("scenarios"), list) else []):
        expect = scenario.get("expect") if isinstance(scenario, dict) else None
        if isinstance(expect, dict) and expect.get("opens") is False:
            beside = [k for k in expect if k not in ("opens", "neverDone", "mostCost", "covers")]
            if beside:
                name = str(scenario.get("name") or "").strip()
                report.problem("scenarios[%s].expect" % (name or i), "%s expects the event to open no case (opens: "
                               "false), so nothing runs, yet says what the case does (%s): beside opens: false only "
                               "neverDone, mostCost and covers may be said. Drop them, or write the case that opens as a "
                               "scenario of its own" % ("The scenario “%s”" % name if name else "Scenario %d" % (i + 1),
                                                        ", ".join(beside)))
                nothing.add("scenarios[%d].expect" % i)
        if isinstance(expect, dict) and not any(expect.get(k) not in (None, [], {}, "") for k in EXPECTED):
            name = str(scenario.get("name") or "").strip()
            alone = [k for k in ("mostCost", "covers") if expect.get(k) not in (None, [])]
            report.problem("scenarios[%s]" % (name or i), "%s says nothing the case has to come to%s: say at least one "
                           "of opens, ends, outcome, actionsDone, neverDone, approvalsAsked, neverAsked, readsDone, values or words"
                           % ("The scenario “%s”" % name if name else "Scenario %d" % (i + 1),
                              " (%s alone check%s nothing of what the case does)" % (" and ".join(alone), "" if len(alone) > 1 else "s")
                              if alone else ""))
            nothing.add("scenarios[%d].expect" % i)
        for part, files in files_of(scenario):
            for j, file in enumerate(files):
                said = file_said(file)
                if said:
                    report.problem("scenarios[%s].%s[%d]" % (str(scenario.get("name") or "").strip() or i, part, j), said)
                    nothing.add("scenarios[%d].%s[%d]" % (i, part, j))
    for where, what in schema_check.problems(schema.file("scenarios.schema.json"), scenarios):
        if any(where == n or where.startswith(n + ".") for n in nothing):
            continue
        if "never both" in what:
            what = "says both what it answers and that it refuses: say one of them"
        elif where.endswith(".expect") and what.startswith("is written in a way it cannot be"):
            what = "says the actions are taken in order (inOrder) but lists none: inOrder goes only with actionsDone"
        elif ".world.people.approvals." in where and what.endswith("it can be one of: approve, decline"):
            what = ("has to be approve, decline, or {approve: {changes: {name: value}, reason}} for a person who changes "
                    "some of the action's values while approving")
        elif ".expect.covers[" in where and "is not written as it should be" in what:
            what = ("%s is not the id of a situation the workflow is obliged to have checked: take it as get_obligations "
                    "gives it, <workflow>/<step>/<kind>[:<detail>], such as orderThanks/send/approval:declined"
                    % what.split(" is not written", 1)[0])
        elif where.endswith(".refused") and what.startswith("is written in a way it cannot be"):
            what = "gives a reason with UNAVAILABLE or NOT_VERIFIED: a system that does not answer gives no reasons, leave it out"
        elif what == "has to be “True”":
            what = "is only ever true: leave it out otherwise"
        report.problem(where or "scenarios", what)
    if report.problems:
        return report
    asked = agents_asked(plan) if plan else None
    # the agents of the workflows it runs are not in the plan: a key not found there may be one of theirs
    all_known = asked is not None and not runs_others(plan)

    connections = known.get("connections")
    agents = known.get("agents")
    details = known.get("settings")
    # the details the workflow reads, when that can be told: it runs no other workflow and works out no key itself
    read_details = settings_read(plan) if plan and not runs_others(plan) else None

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

    named_refusals = known.get("refuses")

    def refusal_reason(entry, at, called):
        """A refusal answered with a reason: one the operation names under that status, as the installation checks."""
        refused = entry.get("refused") if isinstance(entry.get("refused"), dict) else {}
        reason, status = refused.get("reason"), refused.get("status")
        if not reason or named_refusals is None or "." not in str(entry.get("operation")):
            return
        connection, name = entry["operation"].split(".", 1)
        if connection not in named_refusals:
            return
        listed = named_refusals[connection].get(name) or []
        if any(r.get("status") == status and r.get("reason") == reason for r in listed):
            return
        under = [r.get("reason") for r in listed if r.get("status") == status]
        report.problem(at, "%s has “%s” refused %s with the reason %s, which it does not name under %s: %s. Leave the "
                           "reason out for a plain refusal" % (
                               called, entry["operation"], status, reason, status,
                               ("the reasons it names under %s are %s" % (status, ", ".join(under))) if under else
                               ("it names %s" % ", ".join("%s under %s" % (r.get("reason"), r.get("status")) for r in listed)
                                if listed else "it names no reasons")))

    def not_confirmed(entry, at, called):
        """An action nobody can confirm (NOT_VERIFIED): only one that may end so, as the installation checks."""
        if (entry.get("refused") or {}).get("status") != "NOT_VERIFIED":
            return
        ref = entry["operation"]
        connection, name = ref.split(".", 1)
        if ((connections or {}).get(connection) or {}).get(name) == "read":
            report.problem(at, "%s has “%s” not confirmed (NOT_VERIFIED), but it only reads, so nothing was done that could need "
                               "confirming: a read nobody answers is UNAVAILABLE" % (called, ref))
            return
        declared = ((known.get("operations") or {}).get(connection) or {}).get(name)
        if declared is not None and not declared.get("verify") and declared.get("repeatable") is not False \
                and catches_unanswered(plan, ref) is False:
            report.problem(at, "%s has “%s” not confirmed (NOT_VERIFIED), which it never is here: its connection neither says how to "
                               "read it back (verify) nor that a repeat of it is not harmless (repeatable: false), and the workflow "
                               "has no way out for exactly UNAVAILABLE at it. Use UNAVAILABLE, or draw that way out" % (called, ref))
        elif ref in ((scenario.get("expect") or {}).get("neverDone") or []):
            report.problem(at, "%s has “%s” not confirmed (NOT_VERIFIED) and says it must never be done: sent and not confirmed, it "
                               "counts as done. When nothing was done, the system is UNAVAILABLE" % (called, ref))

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
        world = scenario.get("world") or {}
        people = world.get("people") or {}
        # a person who takes the case over when asked ends the agent's moves there
        taken_over = people.get("takesOver") or any(isinstance(a, dict) and a.get("takesOver")
                                                    for a in people.get("answers") or [])
        answers = []
        for j, entry in enumerate(world.get("connections") or []):
            where = "%s.world.connections[%d]" % (at, j)
            operation(entry["operation"], where, called)
            refusal_reason(entry, where, called)
            not_confirmed(entry, where, called)
            if entry.get("afterAction"):
                operation(entry["afterAction"], where, called, action=True)
            same = (entry["operation"], json.dumps(entry.get("when"), sort_keys=True), entry.get("afterAction"))
            if same in answers:
                report.warn(where, "%s answers “%s” twice for the same calls: only the first of them is ever taken"
                            % (called, entry["operation"]))
            answers.append(same)
        for key, play in (world.get("agents") or {}).items():
            where = "%s.world.agents[%s]" % (at, key)
            roles = (asked or {}).get(key)
            if all_known and roles is None:
                report.problem(where, "%s names the agent “%s”, which the workflow does not ask" % (called, key))
            elif agents is not None and key not in agents and roles is None:
                report.problem(where, "%s names the agent “%s”, which is not there" % (called, key))
            if roles:
                written = next((k for k in PLAYS if k in play), None)
                if written == "moves" and "handlesByBlocks" in roles:
                    report.problem(where, "%s writes the moves of the agent “%s”, but it handles the case through the "
                                          "blocks its step describes, which cannot be written move by move: ask it for "
                                          "real (real: true)" % (called, key))
                elif written and PLAYS[written] not in roles and not (written == "moves" and "handlesByBlocks" in roles):
                    how = {"decides": "a step asks it to decide (decides)", "handles": "it handles the case (moves)",
                           "handlesByBlocks": "it handles the case through blocks (real: true only)",
                           "checks": "it checks a step where an agent handles the case (checks)"}
                    report.problem(where, "%s writes %s for the agent “%s”, but in this workflow %s"
                                   % (called, {"decides": "what it decides", "moves": "its moves",
                                               "checks": "what it says when it checks"}[written], key,
                                      " and ".join(how[r] for r in sorted(roles))))
            if play.get("real") and expect.get("mostCost") is None:
                report.warn(where, "%s asks the agent “%s” for real, at what it costs: say what the case may cost at "
                                   "most (expect.mostCost, in dollars)" % (called, key))
            decides = play.get("decides")
            for decision in decides if isinstance(decides, list) else [decides] if decides else []:
                if decision.get("situation") is not None and decision.get("outcome") != "SITUATION":
                    report.problem(where, "%s describes an unusual situation the agent “%s” met, but not the outcome SITUATION it "
                                          "then gives: say both, or neither" % (called, key))
                for command in decision.get("commands") or []:
                    operation(command["operation"], where, called, action=True)
            checks = play.get("checks")
            for move in (play.get("moves") or []) + (checks if isinstance(checks, list) else [checks] if checks else []):
                for read in move.get("reads") or []:
                    operation(read["operation"], where, called)
                if move.get("action"):
                    operation(move["action"]["operation"], where, called, action=True)
            moves = play.get("moves") or []
            if moves and not any(k in moves[-1] for k in ("done", "handOver", "wait")) \
                    and not ("ask" in moves[-1] and taken_over):
                report.warn(where, "%s gives the agent “%s” %d move%s, the last neither done, handOver nor wait: asked "
                                   "for one more, the scenario fails there" % (called, key, len(moves), "" if len(moves) == 1 else "s"))
        for key in sorted(set(asked or {}) - set(world.get("agents") or {})):
            roles = asked[key]
            way = ("moves" if "handles" in roles else "checks" if roles == {"checks"} else
                   "real: true" if "handlesByBlocks" in roles else "decides")
            report.problem("%s.world.agents" % at, "%s does not say how the agent “%s” behaves, which the workflow asks%s: "
                                                   "the scenario would fail there instead of asking it. Name it, as "
                                                   "written (%s) or asked for real (real: true)"
                           % (called, key, " to check" if roles == {"checks"} else "", way))
        for part, files in files_of(scenario):
            names = set()
            for j, file in enumerate(files):
                where = "%s.%s[%d]" % (at, part, j)
                if file["name"] in names:
                    report.warn(where, "%s names the file “%s” twice in %s: only the first is taken"
                                % (called, file["name"], "situation.files" if part.startswith("situation") else "world.files"))
                names.add(file["name"])
        for key in (world.get("settings") or {}):
            where = "%s.world.settings[%s]" % (at, key)
            missing = details is not None and key not in details
            if read_details is not None and not reads_setting(read_details, key):
                report.warn(where, "%s gives the detail “%s”, which the workflow does not read%s: it changes nothing "
                                   "in the run%s" % (called, key, " and the installation does not have" if missing else "",
                                                     "" if missing else ", unless a text the workflow sends uses it"))
            elif missing and read_details is None:
                report.warn(where, "%s gives the detail “%s”, which the installation does not have: check its key "
                                   "(get_settings)" % (called, key))
        for ref, said in (people.get("approvals") or {}).items():
            where = "%s.world.people.approvals" % at
            if "." not in ref:
                report.problem(where, "%s names “%s” for a person to approve: name the action as connection.operation"
                               % (called, ref))
                continue
            operation(ref, where, called, action=True)
            changes = said.get("approve", {}).get("changes") if isinstance(said, dict) else None
            taken = arguments_taken(plan, ref) if changes else None
            if taken is not None:
                for value in sorted(changes):
                    if value.split(".", 1)[0] not in taken:
                        report.warn(where, "%s has the person change “%s” of “%s” while approving, but the workflow "
                                           "gives that action no such value (%s): the scenario fails there"
                                    % (called, value, ref, ", ".join(sorted(taken)) or "it takes none"))
        if taken_over and all_known and not asked:
            report.warn("%s.world.people" % at, "%s has a person take the case over, but the workflow asks no agent: "
                                                "there is nothing to take over from" % called)

        obligations = known.get("obligations")
        for ref in expect.get("covers") or []:
            if obligations is not None and ref not in obligations:
                report.warn("%s.expect.covers" % at, "%s is meant to check “%s”, which is not among the situations the "
                                                     "workflow is obliged to have checked: the run fails it. Take the ids "
                                                     "from get_obligations" % (called, ref))
        if expect.get("covers") and not any(expect.get(k) is not None for k in ("ends", "outcome", "opens")):
            report.warn("%s.expect" % at, "%s names what it is meant to check (covers) but not how the case ends (ends "
                                          "or outcome) or whether it opens (opens): only a scenario that says one of "
                                          "them counts as checking a situation" % called)
        if expect.get("inOrder") and len(expect.get("actionsDone") or []) < 2:
            report.warn("%s.expect" % at, "%s says the actions are in order, but lists fewer than two" % called)
        for ref in expect.get("neverAsked") or []:
            if ref != "any":
                operation(ref, "%s.expect.neverAsked" % at, called, action=True)
                if ref in (expect.get("approvalsAsked") or []):
                    report.problem("%s.expect" % at, "%s says a person has to be asked to approve “%s” and must never be"
                                   % (called, ref))
            elif expect.get("approvalsAsked"):
                report.problem("%s.expect" % at, "%s says nobody is asked to approve anything (neverAsked: any), and "
                                                 "lists approvals asked" % called)
        for j, words in enumerate(expect.get("words") or []):
            where = "%s.expect.words[%d]" % (at, j)
            agent = words.get("agent")
            if words.get("operation"):
                operation(words["operation"], where, called, action=True)
            elif words.get("argument"):
                report.problem(where, "%s looks at the value “%s” of an agent's words: a value is one of an action (operation), an "
                                      "agent's words are looked at whole" % (called, words["argument"]))
            if agent and all_known and agent not in asked:
                report.problem(where, "%s looks at the words of the agent “%s”, which the workflow does not ask" % (called, agent))
            elif agent in (world.get("agents") or {}) and not world["agents"][agent].get("real"):
                report.warn(where, "%s looks at the words of the agent “%s”, which the scenario itself writes: that checks the scenario, "
                                   "not the agent. Ask it for real (real: true, with mostCost) to check what it writes" % (called, agent))
            either = {w.lower() for w in words.get("contains") or [] if isinstance(w, str)} & {
                w.lower() for w in words.get("doesNotContain") or []}
            if either:
                report.problem(where, "%s says “%s” has to be in the words and must not be" % (called, sorted(either)[0]))
        for read in expect.get("readsDone") or []:
            operation(read["operation"], "%s.expect.readsDone" % at, called)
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
