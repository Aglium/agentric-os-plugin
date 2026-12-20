"""What a workflow does when a value one of its steps gives is missing, read from the drawing and never run: where a fixed
number or word takes the value's place, and which calculation, choice, table of rules or action it reaches from there,
through the values worked out of it and the workflows it runs.

A place is not told when the case is openly marked because the value is missing (words about it reach a person and the
case ends another way than usual) or goes to a person: that is looked for in what the workflow does, never in what it
says of itself. This follows the installation's own derivation (its question “quietlyReplaced”), so that the two say
the same. What the installation knows and the plugin was not given (a table of rules, a calculation, a workflow, a text)
is not guessed: it is listed under World.unseen, and what depends on it is the installation's to say.
"""
import re
from collections import namedtuple

import expressions
from drawing import SUB_PROCESSES, rules_of, spoken, step_of
from expressions import PART, Used, is_number

GIVERS = {"callConnector", "runAgent", "decide", "calculate", "transcribe"}
KEPT_AS = {"runAgent": "decision", "decide": "decision", "calculate": "calculation", "transcribe": "call"}
CASE_OWN = {"caseId", "caseType", "tenantId", "subjectType", "subjectId", "eventType", "event"}
BY_THE_MODEL = "the model's own number"
MOST_RUN = 60


# --- what is found ----------------------------------------------------------------------------------------------

# at: the element the value is replaced at, in the workflow looked at; giver: the element that gives it; detail: which
# detail of what it gave, empty for the whole; value: what takes its place; counted: the language counts it so, with
# nothing written for it; reaches: calculation, choice, rules or action; to: the element it reaches; name: the rules
Found = namedtuple("Found", "at giver detail value counted reaches to name lines")
Step = namedtuple("Step", "scope id leaving")
Way = namedtuple("Way", "to drawn error")
Setter = namedtuple("Setter", "at key reads worked same given")


class State:
    """What is known of one value kept in the case while another is missing."""

    def __init__(self, lacking=()):
        self.lacking, self.used, self.told, self.known, self.stands = set(lacking), set(), False, None, None

    def take(self, value, there):
        # only what is missing because the value is, not for a reason of its own
        before = len(self.lacking), len(self.used)
        if value.nothing and (not there.nothing or (value.surely_nothing() and not there.surely_nothing())):
            self.lacking.add("")
        self.lacking |= value.without - there.without
        self.used |= value.used
        return before != (len(self.lacking), len(self.used))


class Scope:
    def __init__(self, number, process, model, caller):
        self.number, self.process, self.model, self.caller = number, process, model, caller

    def root(self):
        return self if self.caller is None else self.caller.root()


def find(process, world):
    """Where the workflow with this process key replaces a missing value by a fixed one and a case goes on as if nothing
    were missing, as a list of Found."""
    found = {}
    for root in roots(process, world):
        one = _Case(world, process)
        if not one.lay(root):
            continue
        for each in one.look():
            same = (each.at.id, each.giver.id, each.detail, each.value, each.reaches, each.to.id, each.name)
            found[same] = each if same not in found else found[same]._replace(lines=found[same].lines | each.lines)
    return list(found.values())


def roots(process, world):
    """The workflows a case that comes to this one begins with: itself, or those known here that run it."""
    # what these others may not know is theirs, and not said of the one looked at
    unseen, run_by = {what: set(keys) for what, keys in world.unseen.items()}, {}
    for key, model in list(world.processes.items()):
        if model is None:
            continue
        tables = [t for e in model.elements.values() if e.block == "decide" for t in rules_of(e)]
        for element in model.elements.values():
            if element.kind == "callActivity":
                for called in world.called(element, tables):
                    run_by.setdefault(world.workflows.get(called, called), []).append(key)
    world.unseen = unseen
    seen, todo, first = {process}, [process], []
    while todo:
        one = todo.pop(0)
        if not run_by.get(one):
            first.append(one)
        for by in run_by.get(one) or []:
            if by not in seen:
                seen.add(by)
                todo.append(by)
    return first or [process]


class _Knows:
    def __init__(self, case, scope, states, missing):
        self.case, self.scope, self.states, self.missing = case, scope, states, missing

    def read(self, chain):
        state = self.states.get(self.case.key(self.scope, chain[0]))
        if state is None:
            return expressions.OTHER
        path, deeper = chain[1], set()
        for lacks in state.lacking:
            if not lacks or path == lacks or path.startswith(lacks + "."):
                return expressions.NOTHING.also(frozenset(state.used)) if self.missing else expressions.KNOWN
            if not path or lacks.startswith(path + "."):
                deeper.add(lacks[len(path) + 1:] if path else lacks)
        used = frozenset(state.used)
        if not self.missing:
            return expressions.KNOWN if deeper else expressions.OTHER
        if state.told:
            return expressions.constant(state.known[0]) if state.known else expressions.TELLING.also(used)
        if deeper:
            lacking = expressions.OTHER._replace(without=frozenset(deeper))
            return lacking.also(used) if deeper == {PART} else lacking
        if state.stands and not path:
            return expressions.constant(state.stands[0]).also(used)
        return expressions.holding(used)

    def concerns(self, chain):
        state = self.states.get(self.case.key(self.scope, chain[0]))
        return state is not None and any(lacks != PART for lacks in state.lacking)


class _Case:
    """A case laid out whole, with the workflows it runs in their places, and looked at with each value missing."""

    def __init__(self, world, looked):
        self.world, self.looked = world, looked
        self.scopes, self.ways, self.into, self.setters = [], {}, {}, []
        self.start = self.giving = None
        self._parsed, self._chains, self._inputs = {}, {}, {}

    # --- laying it out

    def lay(self, root):
        model = self.world.process(root)
        if model is None or model.main_start() is None:
            return False
        scope = self._scope(root, model, None)
        self.start = Step(scope.number, model.main_start().id, False)
        self.setters_of, self.readers_of = {}, {}
        for setter in self.setters:
            self.setters_of.setdefault(setter.key, []).append(setter)
            reads = self.chains(setter.worked) if setter.worked is not None else [setter.same] if setter.same else []
            for key in {self.key(setter.reads, chain[0]) for chain in reads}:
                self.readers_of.setdefault(key, []).append(setter)
        for step, on in self.ways.items():
            for way in on:
                self.into.setdefault(way.to, []).append(step)
        return True

    def _scope(self, process, model, caller):
        scope = Scope(len(self.scopes), process, model, caller)
        self.scopes.append(scope)
        tables = [t for e in model.elements.values() if e.block == "decide" for t in rules_of(e)]
        for element in list(model.elements.values()):
            if element.kind != "sequenceFlow" and not element.by_event and not (element.parent and element.parent.by_event):
                self._lay(scope, element, tables)
        return scope

    def _lay(self, scope, element, tables):
        enter = leave = Step(scope.number, element.id, False)
        on = self.ways.setdefault(enter, [])
        if element.kind in SUB_PROCESSES:
            leave = Step(scope.number, element.id, True)
            for inner in scope.model.elements.values():
                if inner.parent is element and inner.kind == "startEvent":
                    on.append(Way(Step(scope.number, inner.id, False), None, None))
                elif inner.parent is element and inner.kind == "endEvent":
                    self.ways.setdefault(Step(scope.number, inner.id, False), []).append(Way(leave, None, None))
            if element.one_by_one:
                on.append(Way(leave, None, None))
        elif element.kind == "callActivity":
            leave = Step(scope.number, element.id, True)
            run = False
            for key in self.world.called(element, tables):
                model = self.world.process(key)
                process = self.world.workflows.get(key, key)
                if model is None or self._runs(scope, process) or len(self.scopes) > MOST_RUN:
                    continue
                run = True
                inner = self._scope(process, model, scope)
                for one in model.elements.values():
                    if one.parent is None and one.kind == "startEvent":
                        on.append(Way(Step(inner.number, one.id, False), None, None))
                    elif one.parent is None and one.kind == "endEvent":
                        self.ways.setdefault(Step(inner.number, one.id, False), []).append(Way(leave, None, None))
                for value in element.hands:
                    self._handed(enter, value, scope, inner)
                for value in element.takes:
                    self._handed(leave, value, inner, scope)
            if not run:
                on.append(Way(leave, None, None))
        for boundary in scope.model.boundaries(element.id):
            code = "" if boundary.error is None else "any" if boundary.error == "*" else boundary.error
            on.append(Way(Step(scope.number, boundary.id, False), None, code))
        # the case ends where it is concluded, and is a person's once it is handed over
        if element.block not in ("conclude", "escalate"):
            out = self.ways.setdefault(leave, [])
            for way in element.out:
                if way.target in scope.model.elements:
                    out.append(Way(Step(scope.number, way.target, False), way, None))
        self._set_by(scope, element, enter)

    @staticmethod
    def _runs(scope, process):
        while scope is not None:
            if scope.process == process:
                return True
            scope = scope.caller
        return False

    def _handed(self, at, value, here, there):
        source, worked, target = value
        if not (target or "").strip():
            return
        key = self.key(there, target.strip())
        if (source or "").strip():
            self.setters.append(Setter(at, key, here, None, (source.strip(), ""), False))
        else:
            node = self.parse(worked)
            if node is not None:
                self.setters.append(Setter(at, key, here, node, expressions.only(node), False))

    def _set_by(self, scope, element, at):
        if element.kind == "scriptTask":
            node = self.parse(element.script)
            for name, to in expressions.sets(node) if node is not None else []:
                self.setters.append(Setter(at, self.key(scope, name), scope, to, expressions.only(to), False))
        elif element.kind == "serviceTask" and element.block in GIVERS:
            kept = (element.fields.get("resultVariable") or "").strip() or KEPT_AS.get(element.block)
            if kept and "${" not in kept:
                self.setters.append(Setter(at, self.key(scope, kept), scope, None, None, True))
        if element.loop:
            over, each = element.loop
            node = self.parse(over if "${" in over else "${%s}" % over)
            of = expressions.only(node) if node is not None else None
            if of:
                self.setters.append(Setter(at, self.key(scope, each), scope, None, of, False))

    # --- reading it

    def key(self, scope, name):
        return (scope.root().number if name in CASE_OWN else scope.number), name

    def parse(self, text):
        if text not in self._parsed:
            self._parsed[text] = expressions.parse(text)
        return self._parsed[text]

    def chains(self, node):
        if id(node) not in self._chains:
            self._chains[id(node)] = expressions.chains(node), node
        return self._chains[id(node)][0]

    def element(self, step):
        return self.scopes[step.scope].model.elements[step.id]

    def reader(self, at, scope, states):
        return expressions.Missing(_Knows(self, scope, states, True), _Knows(self, scope, states, False), at)

    def concerned(self, node, scope, states):
        return node is not None and any(self.key(scope, chain[0]) in states for chain in self.chains(node))

    def looks_at(self, element):
        """What the rules a step decides by look at: [(table's key, the cells of its rows, the expression read)]."""
        if id(element) not in self._inputs:
            found = []
            for key in rules_of(element):
                table = self.world.table(key)
                for expression, cells in table.looks_at() if table else []:
                    node = self.parse(expression if "${" in expression else "${%s}" % expression)
                    if node is not None:
                        found.append((key, cells, node))
            self._inputs[id(element)] = found
        return self._inputs[id(element)]

    def _expressions_of(self, element):
        texts = []
        if element.kind == "serviceTask":
            texts = list(element.fields.values())
        elif element.kind == "sequenceFlow":
            texts = [element.condition]
        elif element.kind == "scriptTask":
            texts = [element.script]
        elif element.kind == "callActivity":
            texts = [element.called] + [worked for _, worked, _ in element.hands]
        nodes = [node for node in map(self.parse, texts) if node is not None]
        if element.block == "decide":
            nodes += [node for _, _, node in self.looks_at(element)]
        return nodes

    # --- which values may be missing

    def origins(self):
        """Every value a step gives that something of the workflow reads: [(the step, the key it is kept under, detail)]."""
        found = []
        for scope in self.scopes:
            for element in scope.model.elements.values():
                for node in self._expressions_of(element):
                    for name, path in self.chains(node):
                        self._origins(self.key(scope, name), path, set(), found)
        return found

    def _origins(self, key, path, seen, found):
        if (key, path) in seen:
            return
        seen.add((key, path))
        if key == (self.start.scope, "event") and path:
            if (self.start, key, path) not in found:
                found.append((self.start, key, path))
            return
        for setter in self.setters_of.get(key, []):
            if setter.given:
                element = self.element(setter.at)
                tables = [self.world.table(t) for t in rules_of(element)] if element.block == "decide" else []
                if any(t.always_gives(path) for t in tables if t):
                    continue
                if (setter.at, key, path) not in found:
                    found.append((setter.at, key, path))
            elif setter.same:
                name, of = setter.same
                self._origins(self.key(setter.reads, name), ".".join(p for p in (of, path) if p), seen, found)
            elif not path:
                # worked out of others: missing itself when one of them is
                for name, of in self.chains(setter.worked):
                    whole = self.key(setter.reads, name)
                    reads = self.reader(setter.at, setter.reads, {whole: State([of])})
                    if reads.missing(setter.worked).nothing and not reads.there(setter.worked).nothing:
                        self._origins(whole, of, seen, found)

    # --- one value missing

    def look(self):
        found = []
        for origin in self.origins():
            self._follow(origin, found)
        return found

    def _follow(self, origin, found):
        giver, _, detail = origin
        states = self._states_without(origin)
        reached = self._reached(states)
        if not reached:
            return
        missing = self._passed(states, True)
        only = missing - self._passed(states, False)
        marks = self._tell(states, missing, only)
        told = bool(marks) and self._reaches_person(states, missing)
        hidden = {}
        for used, reaches, to, name, lines in reached:
            at = used.at
            first, last = self._node_of(at), self._node_of(to)
            if self.scopes[at.scope].process != self.looked or first not in missing or last not in missing \
                    or (first != last and last not in self._onwards([first], set(), states)):
                continue
            if last not in hidden:
                hidden[last] = self._hidden(last, states, only, marks, told)
            if hidden[last]:
                found.append(Found(self.element(at), self.element(giver), detail, used.value, used.by_language, reaches,
                                   self.element(to), name, frozenset(lines)))

    def _states_without(self, origin):
        """What every value of the workflow is known to be while one is missing."""
        giver, key, path = origin
        self.giving = giver
        states, changed, rounds = {key: State([path])}, [key], 0
        while changed and rounds < 5000:
            rounds += 1
            for setter in self.readers_of.get(changed.pop(0), []):
                held = states.setdefault(setter.key, State())
                value = self._value_of(setter, states, True)
                stands = value.single() if len(self.setters_of[setter.key]) == 1 and value.used else None
                other = held.stands != stands
                held.stands = stands
                if held.take(value, self._value_of(setter, states, False)) or other:
                    changed.append(setter.key)
        return states

    def _value_of(self, setter, states, missing):
        if setter.worked is not None:
            reads = self.reader(setter.at, setter.reads, states)
            return reads.missing(setter.worked) if missing else reads.there(setter.worked)
        return _Knows(self, setter.reads, states, missing).read(setter.same)

    def _node_of(self, step):
        """A way is decided on at the choice it leaves."""
        element = self.element(step)
        return Step(step.scope, element.source, False) if element.kind == "sequenceFlow" else step

    # --- what it reaches

    def _reached(self, states):
        found = []
        for scope in self.scopes:
            for element in scope.model.elements.values():
                at = Step(scope.number, element.id, False)

                def used(node):
                    return sorted(self.reader(at, scope, states).missing(node).used) if self.concerned(node, scope, states) else []

                if element.kind in ("sequenceFlow", "callActivity"):
                    node = self.parse(element.condition if element.kind == "sequenceFlow" else element.called)
                    found += [(one, "choice", at, None, ()) for one in used(node)]
                elif element.block == "calculate":
                    self._given(element, at, scope, states, found)
                elif element.block == "decide":
                    for table, cells, node in self.looks_at(element):
                        if self.concerned(node, scope, states) and not self._told_apart(table, element, at, scope, states):
                            found += [(one, "rules", at, table, ()) for one in used(node) if not _named(cells, one)]
                elif element.block == "callConnector" and self._acts(element):
                    for text in element.fields.values():
                        found += [(one, "action", at, None, ()) for one in used(self.parse(text)) if is_number(one.value)]
        return found

    def _told_apart(self, table, element, at, scope, states):
        """Whether a row of the rules is for a case without the value: it names what another thing they look at is only then."""
        reads = self.reader(at, scope, states)
        for key, cells, node in self.looks_at(element):
            if key != table or not self.concerned(node, scope, states):
                continue
            missing = reads.missing(node)
            single = missing.single()
            if single and isinstance(single[0], bool) and all(not used.value.strip() for used in missing.used) \
                    and not reads.there(node).surely(single[0]) and expressions.written(single[0]) in cells:
                return True
        return False

    def _calculation(self, element):
        key = element.fields.get("calculation")
        return None if not key or "${" in key else self.world.calculation(key.strip())

    def _given(self, element, at, scope, states, found):
        lines = self._calculation(element)
        for name, text in element.fields.items():
            node = self.parse(text) if name.startswith("in.") else None
            if not self.concerned(node, scope, states):
                continue
            line = next((one for one in lines or [] if one.get("key") == name[3:]), {})
            if line.get("type") == "text":
                # words the calculation shows
                continue
            value = self.reader(at, scope, states).missing(node)
            for used in sorted(value.used):
                # words given to a calculation not known here may be words it only shows
                if used.value.strip() and (lines is not None or is_number(used.value)):
                    found.append((used, "calculation", at, None, (name[3:],)))
            if line.get("assumption") and (value.nothing or any(not used.value.strip() for used in value.used)):
                found.append((Used(BY_THE_MODEL, False, at), "calculation", at, None, (name[3:],)))

    # --- the ways a case takes

    def _passed(self, states, missing):
        """The steps a case may pass while the value is missing (or there)."""
        return self._along([self.start], set(), states, missing, None)

    def _onwards(self, first, without, states, before=None):
        """The steps a case may come to from some, passing none of without. Where ways drawn side by side meet, every
        one of them is passed. before: the steps it may have passed on the ways beside, before it got there."""
        return self._along(first, without, states, True, before)

    def _along(self, first, without, states, missing, before):
        passed, todo = set(first), list(first)
        while todo:
            for way in self._on(todo.pop(0), states, missing):
                to = way.to
                if to in passed or to in without:
                    continue
                if without and self.element(to).kind == "parallelGateway" and any(
                        one not in passed and (before is None or one not in before) for one in self.into.get(to, [])):
                    # looked at again when the last of its ways gets there
                    continue
                passed.add(to)
                todo.append(to)
        return passed

    def _on(self, step, states, missing):
        """The ways on from a step that may be taken."""
        every, element, scope = self.ways.get(step, []), self.element(step), self.scopes[step.scope]
        if not missing and step == self.giving:
            # it gave the value, so it did not end in an error
            return [way for way in every if way.error is None]
        if element.kind in ("exclusiveGateway", "inclusiveGateway"):
            taken, otherwise = [], None
            for way in every:
                if way.drawn is not None and way.drawn.id == element.default:
                    otherwise = way
                    continue
                node = self.parse(way.drawn.condition) if way.drawn is not None else None
                if self.concerned(node, scope, states):
                    reads = self.reader(step, scope, states)
                    decides = reads.missing(node) if missing else reads.there(node)
                    if decides.surely(False) or decides.surely_nothing():
                        continue
                    taken.append(way)
                    if decides.surely(True) and element.kind == "exclusiveGateway":
                        return taken
                    continue
                taken.append(way)
            return taken + [otherwise] if otherwise else taken
        if missing and element.kind == "scriptTask":
            node = self.parse(element.script)
            if self.concerned(node, scope, states) and any(
                    self.reader(step, scope, states).missing(to).surely_fails() for _, to in expressions.sets(node)):
                # the step stops there, and a person is told
                return []
        if missing and element.block == "calculate" and self._not_given(element, step, scope, states):
            return [way for way in every if way.error in ("NOT_CALCULATED", "any")]
        return every

    def _not_given(self, element, step, scope, states):
        """A calculation a value it needs is not given to stops."""
        lines = self._calculation(element)
        if not lines or (element.fields.get("check") or "").strip().lower() in ("person", "true"):
            return False
        for line in lines:
            if not line.get("given") and "given" not in (line.get("groups") or {}).values():
                continue
            node = self.parse(element.fields.get("in.%s" % line.get("key")))
            if self.concerned(node, scope, states):
                value = self.reader(step, scope, states).missing(node)
                if value.surely_nothing() or value.surely_fails() or value.surely_blank():
                    return True
        return False

    # --- what tells of it

    def _tell(self, states, passed, only):
        """Marks the values that hold words (or a sign) only a case without the value has; the steps that set them."""
        marks, changed, rounds = set(), True, 0
        while changed and rounds < 50:
            changed, rounds = False, rounds + 1
            for setter in self.setters:
                if setter.given or setter.at not in passed:
                    continue
                held = states.get(setter.key)
                if setter.same:
                    source = states.get(self.key(setter.reads, setter.same[0]))
                    if source and source.told and not (held and held.told) and not setter.same[1]:
                        to = states.setdefault(setter.key, State())
                        to.told, to.known, changed = True, source.known, True
                    continue
                here = setter.at in only
                if not here and not self.concerned(setter.worked, setter.reads, states):
                    continue
                reads = self.reader(setter.at, setter.reads, states)
                missing, there = reads.missing(setter.worked), reads.there(setter.worked)
                known = missing.single() if not missing.used else None
                words = {said for said in (missing.sure if here else missing.sure - there.sure)
                         if said != expressions.THERE and any(c.isalpha() for c in said)
                         and all(used.value != said for used in missing.used)}
                sign = bool(known) and bool(expressions.written(known[0]).strip()) and (here or not there.surely(known[0]))
                if words or sign:
                    marks.add(setter.at)
                elif not missing.told:
                    continue
                to = states.setdefault(setter.key, State())
                if not to.told:
                    to.told, to.known, changed = True, known if sign else None, True
        return marks

    def _reaches_person(self, states, passed):
        """Whether what says that the value is missing comes to where a person sees it: what the case ends with or is
        handed over with, or what an action carries. A text only kept, or a detail a read is asked with, is seen by nobody."""
        told = {key for key, state in states.items() if state.told}
        before = -1
        while told and before != len(told):
            before = len(told)
            for step in passed:
                element = self.element(step)
                if element.block == "writeText" and self._says(step, element, told) and (element.fields.get("resultVariable") or "").strip():
                    told.add(self.key(self.scopes[step.scope], element.fields["resultVariable"].strip()))
            for setter in self.setters:
                if not setter.given and setter.at in passed and setter.key not in states:
                    reads = [setter.same] if setter.worked is None else self.chains(setter.worked)
                    if any(self.key(setter.reads, chain[0]) in told for chain in reads):
                        told.add(setter.key)
        return any((element.block in ("conclude", "escalate") or self._acts(element, True)) and self._says(step, element, told)
                   for step, element in ((step, self.element(step)) for step in passed))

    def _acts(self, element, unknown=False):
        """Whether a step changes something in another system; unknown: what is said where that is not known here."""
        if element.block != "callConnector":
            return False
        command = self.world.command(element.fields.get("connector"), element.fields.get("operation"))
        return unknown if command is None else command

    def _says(self, step, element, told):
        names = [name for text in element.fields.values() for name, _ in expressions.places(text)]
        template = element.fields.get("template")
        if template and "${" not in template:
            names += [name for name, _ in expressions.places(self.world.text(template.strip()))]
        for field, text in element.fields.items():
            node = self.parse(text) if field != "outcome" else None
            names += [name for name, _ in self.chains(node)] if node is not None else []
        return any(self.key(self.scopes[step.scope], name) in told for name in names)

    # --- whether a case may end as any other does

    def _hidden(self, first, states, only, marks, told):
        if any(self._ends(end) and not self._marked(end, states, only, told) for end in self._onwards([first], set(), states)):
            return True
        # every end may be marked, yet a case come to it by ways that set no mark
        unmarked = set(marks) | {step for step in only if self.element(step).kind == "userTask"}
        before = self._onwards([self.start], unmarked, states)
        if first not in before:
            return False
        return any(self._ends(end) and end not in only and self.element(end).block != "escalate"
                   for end in self._onwards([first], unmarked, states, before))

    def _ends(self, step):
        element = self.element(step)
        return element.block in ("conclude", "escalate") or (element.kind == "endEvent" and not self.ways.get(step))

    def _marked(self, end, states, only, told):
        element = self.element(end)
        if end in only or element.block == "escalate":
            return True
        if element.kind != "serviceTask" or not told:
            return False
        outcome = self.parse(element.fields.get("outcome"))
        if outcome is None:
            return False
        reads = self.reader(end, self.scopes[end.scope], states)
        missing = reads.missing(outcome)
        return bool(missing.single()) and not missing.used and not reads.there(outcome).surely(missing.single()[0])


def _named(cells, used):
    """Whether a row names the word that stands for the missing value, so that the rules treat it openly."""
    return not is_number(used.value) and any('"%s"' % used.value in c or "'%s'" % used.value in c for c in cells)


# --- in words ---------------------------------------------------------------------------------------------------

def grouped(found):
    """What is found, each value once for what takes its place at a step: [(at, giver, detail, value, [Found])]."""
    groups = {}
    for one in found:
        groups.setdefault((one.at.id, one.giver.id, one.detail, one.value), []).append(one)
    return [(of[0].at, of[0].giver, of[0].detail, of[0].value, of) for of in groups.values()]


def said(model, at, giver, detail, value, of):
    """One quiet replacement in the words the installation asks about it."""
    here = step_of(model, at)
    name = re.sub(r"^claimed(\.|$)", "", detail)
    gave = "what opened the case" if giver.kind == "startEvent" else "what “%s” gave" % giver.shown()
    what = "“%s” of %s is missing" % (spoken(name.replace(".", " ")), gave) if name else gave + " is missing"
    goes = []
    for one in of:
        if one.reaches == "rules":
            where = "the rules “%s”" % one.name
        elif one.to is at:
            continue
        elif one.reaches == "choice":
            where = "the choice at “%s”" % (one.to.name if one.to.kind == "sequenceFlow" and one.to.name else spoken(one.to.source or one.to.id))
        else:
            where = "the %s “%s”" % ("action" if one.reaches == "action" else "calculation at", one.to.shown())
        if where not in goes:
            goes.append(where)
    taken = value if value == BY_THE_MODEL or is_number(value) else "“%s”" % value.strip() if value.strip() else "an empty text"
    return "At “%s”, when %s, %s is used%s%s, and the case can end as if nothing were missing" % (
        here.shown(), what, taken, ", as a sum counts what is missing as 0" if all(one.counted for one in of) else "",
        " and goes to " + ", ".join(goes) if goes else "")


def ways_out(giver, variable, detail):
    """The ways to treat a missing value honestly, each as something to change in the workflow."""
    value = ".".join(p for p in (variable, detail) if p)
    return ["A way of its own: a choice on ${values.none(%s)} before the value is used, for the case without it" % value,
            "A person: on that way ask for the value, or hand the case over with what is missing said",
            "Said in the result: go on without it, keep words that say it is missing only when it is, put them into what "
            "the case ends with, and end it with an outcome of its own"]
