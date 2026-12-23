"""Which numbers a workflow's calculations are given by an agent, read from the drawing without running it, and whether
the calculation says that whoever gives them judges them. How far they can move a result, and what holds them on the way,
only the installation works out; here it is only said what nobody has marked, before it is proposed."""

from missing_values import _Case, roots

SHOWN = 8


def given_by_agents(process, world):
    """[(the step that calculates, [the calculation's lines an agent gives a number for])] of the workflow with this process
    key; a step where a person is shown the values first is left out, as is a calculation not known here."""
    found = {}
    for root in roots(process, world):
        case = _Case(world, process)
        if not case.lay(root):
            continue
        for scope in case.scopes:
            if scope.process != process:
                continue
            for element in scope.model.elements.values():
                if element.block != "calculate" or (element.fields.get("check") or "").strip().lower() in ("person", "true"):
                    continue
                lines = {one.get("key"): one for one in case._calculation(element) or [] if isinstance(one, dict)}
                for field, text in element.fields.items():
                    line = lines.get(field[3:]) if field.startswith("in.") else None
                    if line is None or line.get("type") == "text":
                        continue
                    node = case.parse(text)
                    if node is not None and _by_agent(case, node, scope, set()):
                        found.setdefault(element.id, (element, {}))[1][line["key"]] = line
    return [(element, list(given.values())) for element, given in found.values()]


def _by_agent(case, node, scope, seen):
    """Whether an expression is, or is worked out of, something an agent gives; what is only looked at to choose is not."""
    if node.kind == "choice":
        return any(_by_agent(case, kid, scope, seen) for kid in node.kids[1:])
    if node.kind == "nested" or _has_choice(node):
        return any(_by_agent(case, kid, scope, seen) for kid in node.kids)
    return any(_traced(case, case.key(scope, name), seen) for name, _ in case.chains(node))


def _has_choice(node):
    return any(kid.kind == "choice" or _has_choice(kid) for kid in node.kids)


def _traced(case, key, seen):
    if key in seen:
        return False
    seen.add(key)
    for setter in case.setters_of.get(key, []):
        if setter.given:
            if case.element(setter.at).block == "runAgent":
                return True
        elif setter.same:
            if _traced(case, case.key(setter.reads, setter.same[0]), seen):
                return True
        elif setter.worked is not None and _by_agent(case, setter.worked, setter.reads, seen):
            return True
    return False


def judged(line):
    """Whether a calculation's line says that whoever gives it judges it: said of it, or an assumption of a workbook."""
    return bool(line.get("judged") or line.get("assumption"))


def undecided(line):
    """Whether nothing is said of it either way: judged: false says that it is read."""
    return not judged(line) and line.get("judged") is None


def names(lines):
    said = ["“%s”" % (line.get("name") or line.get("key")) for line in lines]
    return ", ".join(said[:SHOWN]) + (" and %d more" % (len(said) - SHOWN) if len(said) > SHOWN else "")


def calculating_steps(model, world):
    """{"<workflow>/<step>": the calculation's lines, or None when they are not known here} of a drawing."""
    found = {}
    for element in model.elements.values():
        if element.block == "calculate":
            key = (element.fields.get("calculation") or "").strip()
            found["%s/%s" % (model.key, element.id)] = None if not key or "${" in key else world.calculation(key)
    return found


def can_be_told(schema):
    """Whether what is built for has a word for it: an installation from before does not."""
    try:
        line = schema.file("calculation.schema.json")["properties"]["lines"]["items"]
        if "$ref" in line:
            line = schema.file("calculation.schema.json")["$defs"][line["$ref"].rpartition("/")[2]]
        return "judged" in line["properties"]
    except (KeyError, TypeError):
        return False


OLDER = ("This installation is of an earlier version and cannot tell how far an agent moves what a calculation works out: nothing there "
         "shows it, and nothing holds it")


def say(schema, key, world, named, report, where):
    """What is open about the numbers agents give a workflow's calculations, into a report. named: the steps a line about how
    far agents may move the result is written for ("<workflow>/<step>")."""
    given = given_by_agents(key, world)
    if given and not can_be_told(schema):
        report.leave(where(given[0][0]), "An agent gives numbers to a calculation here (%s). %s" % (names(given[0][1]), OLDER),
                     "tell the user; have a person look at those numbers before they are worked with (check: person on the step), or "
                     "bring the installation up to date")
        return
    for element, lines in given:
        silent, marked = [x for x in lines if undecided(x)], [x for x in lines if judged(x)]
        one = len(silent) == 1
        said = "At “%s” an agent gives %s, and the calculation does not say whether it judges %s: %s taken as read, and how far %s move%s the " \
               "result is held against nothing" % (element.shown(), names(silent), "it" if one else "them", "it is" if one else "they are",
                                                   "it" if one else "they", "s" if one else "")
        ask = ("ask the user which of them the agent judges, such as an estimate or a rate it proposes, and which it reads somewhere; "
               "mark the judged lines of the calculation judged: true (in a workbook, a number the business keeps in its model is "
               "assumption: true) and the others judged: false")
        if silent and len(silent) == len(lines):
            report.leave(where(element), said, ask)
        elif silent:
            report.warn(where(element), said + ". If any of them is judged, mark it")
        if marked and "%s/%s" % (key, element.id) not in named:
            report.leave(where(element), "At “%s” an agent judges %s, and nobody has said how far that may move what comes out" % (
                element.shown(), names(marked)),
                "ask the owner which results matter and how far they may move (never make the number up); then check_reach, and "
                "write_reach or propose_reach. Once proposed, get_reach says how far they can move now; a person confirms the line "
                "in the Control Center")
