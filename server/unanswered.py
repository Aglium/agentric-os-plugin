"""What a workflow does when a system does not answer, read from the drawing and never run.

No answer means two things. UNAVAILABLE: the action was certainly not done, as the system could not be reached. For a
read that is all there is to it. NOT_VERIFIED: the action may have been done, and nobody can confirm it. Only a way out
drawn for exactly UNAVAILABLE catches the first; a way out for any error does not. What goes on from the second as if
nothing had been done may do the thing twice, or tell somebody it was not done when it was. This follows what the
installation asks about the same (unansweredStops, refusedNotCaught for NOT_VERIFIED, unknownTakenForNotDone).
"""
from drawing import SUB_PROCESSES

UNAVAILABLE, NOT_VERIFIED = "UNAVAILABLE", "NOT_VERIFIED"
GATEWAYS = {"exclusiveGateway", "inclusiveGateway", "parallelGateway", "eventBasedGateway", "complexGateway"}
WAITS = {"userTask", "receiveTask"}


def caught(model, element, code):
    """How an error of this code at a step is caught, scope by scope outwards: ("exact" | "any", what catches it), or
    (None, None). A catch of the code comes before one of any error."""
    def best(catchers):
        for how, wanted in (("exact", code), ("any", "*")):
            for catcher in catchers:
                if catcher.error == wanted:
                    return how, catcher
        return None

    found, scope = best(model.boundaries(element.id)), element.parent
    while not found:
        # the event sub-processes drawn in this scope, then the ways out drawn on the sub-process it is
        found = best([e for e in model.elements.values() if e.kind == "startEvent" and e.parent and e.parent.by_event
                      and e.parent.parent is scope])
        if scope is None:
            break
        found, scope = found or best(model.boundaries(scope.id)), scope.parent
    return found or (None, None)


def _literal(value):
    value = (value or "").strip()
    return value if value and "${" not in value else None


def _asks(element):
    return _literal(element.fields.get("connector")), _literal(element.fields.get("operation"))


class _Drawing:
    def __init__(self, model, world, operations, agents):
        self.model, self.world, self.operations, self.agents = model, world, operations or {}, agents or {}

    def command(self, element):
        """Whether a step that calls a connection changes something; None when that is not known here."""
        return self.world.command(*(said or "" for said in _asks(element)))

    def declared(self, element):
        connection, operation = _asks(element)
        return (self.operations.get(connection) or {}).get(operation) or {}

    def ways(self, element):
        return [self.model.elements[way.target] for way in element.out if way.target in self.model.elements]

    def after(self, element):
        """What comes next: into a sub-process by its start, out of it by its end."""
        if element.kind in SUB_PROCESSES and not element.by_event:
            return [e for e in self.model.elements.values() if e.parent is element and e.kind == "startEvent"]
        if element.kind == "endEvent" and element.parent is not None:
            return [] if element.error else self.ways(element.parent)
        return self.ways(element)

    def leads_to(self, element):
        """The steps a way out leads to first, through choices."""
        first, passed, todo = [], set(), list(self.after(element))
        while todo:
            step = todo.pop(0)
            if step.id in passed:
                continue
            passed.add(step.id)
            if step.kind in GATEWAYS:
                todo += self.after(step)
            else:
                first.append(step.id)
        return set(first)

    def before_anybody_looks(self, element, connection, late):
        """Every step the case may come to from here before a person has it, news comes to it or it reads from this
        connection; late: also by the time limit of a person or of news, as nobody looked then."""
        found, passed, todo = [], set(), list(self.after(element))
        while todo:
            step = todo.pop(0)
            if step.id in passed:
                continue
            passed.add(step.id)
            if step.kind in WAITS:
                for boundary in self.model.boundaries(step.id) if late else []:
                    todo += self.ways(boundary) if boundary.timer else []
                continue
            if step.block == "escalate" or (step.block == "callConnector" and connection and _asks(step)[0] == connection
                                            and self.command(step) is False):
                continue
            if not (step.kind == "endEvent" and step.parent is not None):
                found.append(step)
            todo += self.after(step)
        return found

    def makes(self, step, action):
        """Whether a step may take the same action as another: the step itself, one that asks for the same with the same
        values, or an agent handling the case that may. The same operation given other values is another action."""
        if step is action:
            return True
        connection, operation = _asks(action)
        if not connection or not operation:
            return False

        def given(element):
            return {k: v.strip() for k, v in element.fields.items() if k in ("connector", "operation") or k.startswith("arg")}

        if step.block == "callConnector":
            return given(step) == given(action)
        return step.block == "handleCase" and "%s.%s" % (connection, operation) in (self.agents.get(_literal(step.fields.get("agent"))) or ())

    def tells(self, step):
        """Whether a step says or does something on the strength of how things stand."""
        return step.block in ("writeText", "conclude", "remember", "handleCase") or (
            step.block == "callConnector" and self.command(step) is not False)


def _callers(world, key):
    return [(model, element) for model in world.processes.values() if model is not None for element in model.elements.values()
            if element.kind == "callActivity" and (element.called or "").strip()
            and world.workflows.get(element.called.strip(), element.called.strip()) == key]


def find(key, model, world, operations=None, agents=None):
    """What a workflow does wrongly when a system does not answer: [{"step": element, "kind", "said", "toDo"}]. operations:
    {connection: {operation: its declaration}}; agents: {agent: the actions it may take by itself}."""
    drawing, found = _Drawing(model, world, operations, agents), []
    callers = _callers(world, key)

    def exactly(element, code):
        how, _ = caught(model, element, code)
        return how == "exact" or (how is None and bool(callers) and all(caught(m, e, code)[0] == "exact" for m, e in callers))

    for step in [e for e in model.elements.values() if e.block == "callConnector"]:
        name, command, declared = "“%s”" % step.shown(), drawing.command(step), drawing.declared(step)
        not_done = exactly(step, UNAVAILABLE)
        if command and not_done and not exactly(step, NOT_VERIFIED):
            found.append({"step": step, "kind": "noAnswerTakenForNotDone",
                          "said": "If no answer comes to %s, it may have been done all the same. The way out for “did not answer” "
                                  "(%s) is only for what was certainly not done, and without one for “not known whether it was "
                                  "done” (%s) the case stops there" % (name, UNAVAILABLE, NOT_VERIFIED),
                          "toDo": "lead %s to a person, or to a look in the same system that tells whether it was done" % NOT_VERIFIED})
        if command is False and not not_done and _goes_on(drawing, step):
            found.append({"step": step, "kind": "unansweredStops",
                          "said": "When the system refuses %s the workflow goes on without it, and when it does not answer at all the "
                                  "case stops instead%s" % (name, ": a way out for any error does not cover that" if any(
                                      b.error == "*" for b in model.boundaries(step.id)) else ""),
                          "toDo": "draw a way out for “did not answer” too (%s). A scenario does not settle this, only the way out does" % UNAVAILABLE})
        if command is False:
            continue
        how, catcher = caught(model, step, NOT_VERIFIED)
        may = command and (declared.get("verify") or declared.get("repeatable") is False)
        if catcher is None or (how == "any" and not may):
            # nothing says this action may end so, and no way is drawn for it
            continue
        connection, redo = _asks(step)[0], declared.get("redo")
        harmless = (redo.get("kind") if isinstance(redo, dict) else redo) == "sets"
        again = None if harmless else next((s for s in drawing.before_anybody_looks(catcher, connection, True) if drawing.makes(s, step)), None)
        if again is not None:
            found.append({"step": step, "kind": "unknownTakenForNotDone",
                          "said": "When nobody can confirm that %s was done, the case goes on to %s, and it may have been done already"
                                  % (name, "do it again" if again is step else "“%s”, which may do the same again" % again.shown()),
                          "toDo": "look in the system first, or let a person look"})
            continue
        other = caught(model, step, UNAVAILABLE)
        first = drawing.leads_to(catcher)
        if other[0] != "exact" or not first or not (other[1] is catcher or first == drawing.leads_to(other[1])):
            continue
        told = next((s for s in drawing.before_anybody_looks(catcher, connection, False) if s.kind == "endEvent" or drawing.tells(s)), None)
        if told is not None:
            found.append({"step": step, "kind": "unknownTakenForNotDone",
                          "said": "When nobody can confirm that %s was done, the case goes the same way as when it was certainly not "
                                  "done, and comes to “%s” before anybody looks" % (name, told.shown()),
                          "toDo": "give it a way of its own (%s), or let a person look first" % NOT_VERIFIED})
    return found


def _goes_on(drawing, step):
    """Whether a refusal of a read is handled and the workflow goes on without it: not where a refusal stops the case too."""
    boundaries = [b for b in drawing.model.boundaries(step.id) if b.error]
    codes = {b.error for b in boundaries}
    if "*" not in codes and not {"NOT_FOUND", "REJECTED"} <= codes:
        return False
    return any(to.kind != "endEvent" and to.block != "escalate" for b in boundaries for to in drawing.ways(b))
