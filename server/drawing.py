"""Reads a workflow as it is drawn: its steps, ways and ways out, from a BPMN file, and what there is beside it: the tables
of rules it asks, the calculations it works out, the texts it writes from, the workflows it runs and what the actions of
its connections do. What is asked for and not at hand is never guessed: World keeps it under unseen, to be said.
"""
import json
import re
import xml.etree.ElementTree as ElementTree

import expressions

BPMN = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
FLOWABLE = "{http://flowable.org/bpmn}"
SUB_PROCESSES = {"subProcess", "transaction", "adHocSubProcess"}
BLOCK = re.compile(r"\$\{\s*(\w+)\s*\}\Z")
# what a plan says is meant, kept beside the step in the BPMN as a comment the installation does not read
MEANT = re.compile(r"<!--\s*meantToReplace (\{.*?\})\s*-->", re.S)


class Element:
    """One element of a drawing: a step, a way (sequenceFlow), a way out drawn on a step (boundaryEvent)."""

    def __init__(self, kind, ident, name, parent):
        self.kind, self.id, self.parent = kind, ident, parent
        self.name = (name or "").strip()
        self.fields, self.out, self.hands, self.takes = {}, [], [], []
        self.block = self.script = self.condition = self.source = self.target = self.attached = None
        self.error = self.default = self.called = self.loop = None
        self.timer = self.by_event = self.one_by_one = False

    def shown(self):
        return self.name or spoken(self.id)


class Model:
    """A process of a BPMN file, read: its elements by id, in the order drawn."""

    def __init__(self, xml):
        root = ElementTree.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
        self.errors = {e.get("id"): e.get("errorCode") or e.get("id") for e in root.iter(BPMN + "error")}
        process = next(iter(root.iter(BPMN + "process")), None)
        self.key = process.get("id") if process is not None else None
        self.elements = {}
        if process is not None:
            self._read(process, None)
        for element in self.elements.values():
            if element.kind == "sequenceFlow" and element.source in self.elements:
                self.elements[element.source].out.append(element)

    def _read(self, container, parent):
        for item in container:
            kind = item.tag[len(BPMN):] if isinstance(item.tag, str) and item.tag.startswith(BPMN) else None
            ident = item.get("id")
            if kind is None or not (kind.endswith(("Task", "task", "Event", "Gateway", "Activity"))
                                    or kind in SUB_PROCESSES or kind == "sequenceFlow"):
                continue
            element = Element(kind, ident or "element%d" % len(self.elements), item.get("name"), parent)
            self.elements[element.id] = element
            block = BLOCK.match((item.get(FLOWABLE + "delegateExpression") or "").strip())
            element.block = block.group(1) if block else None
            for field in item.findall("%sextensionElements/%sfield" % (BPMN, FLOWABLE)):
                said = next((t.text or "" for t in field if t.tag in (FLOWABLE + "string", FLOWABLE + "expression")), None)
                if said is None:
                    said = field.get("stringValue") or field.get("expression") or ""
                element.fields[field.get("name")] = said
            element.source, element.target = item.get("sourceRef"), item.get("targetRef")
            condition = item.find(BPMN + "conditionExpression")
            element.condition = condition.text if condition is not None else None
            script = item.find(BPMN + "script")
            element.script = script.text if script is not None else None
            element.attached, element.default = item.get("attachedToRef"), item.get("default")
            element.called = item.get("calledElement")
            element.by_event = item.get("triggeredByEvent") == "true"
            element.timer = item.find(BPMN + "timerEventDefinition") is not None
            error = item.find(BPMN + "errorEventDefinition")
            if error is not None:
                ref = error.get("errorRef")
                element.error = self.errors.get(ref, ref) if ref else "*"
            loop = item.find(BPMN + "multiInstanceLoopCharacteristics")
            if loop is not None:
                element.one_by_one = True
                over = loop.findtext(BPMN + "loopDataInputRef") or loop.get(FLOWABLE + "collection")
                each = loop.get(FLOWABLE + "elementVariable")
                if over and each:
                    element.loop = (over.strip(), each.strip())
            for way, kept in (("in", element.hands), ("out", element.takes)):
                for value in item.findall("%sextensionElements/%s%s" % (BPMN, FLOWABLE, way)):
                    kept.append((value.get("source"), value.get("sourceExpression"), value.get("target")))
            if kind in SUB_PROCESSES:
                self._read(item, element)

    def main_start(self):
        return next((e for e in self.elements.values() if e.kind == "startEvent" and e.parent is None), None)

    def boundaries(self, ident):
        return [e for e in self.elements.values() if e.kind == "boundaryEvent" and e.attached == ident]


def meant_in(xml):
    """What the plan a drawing was written from says is meant to be replaced: {(step, giver, value, with): why}."""
    found = {}
    for said in MEANT.findall(xml if isinstance(xml, str) else xml.decode("utf-8", "replace")):
        try:
            one = json.loads(said)
            found[(one["at"], one["from"], one["value"], one["with"])] = one["why"]
        except (ValueError, KeyError, TypeError):
            continue
    return found


def meant_comment(at, one):
    """The comment that keeps beside a step what the plan says is meant: two dashes never stand in a comment."""
    said = json.dumps({"at": at, "from": one["from"], "value": one["value"], "with": as_written(one["with"]),
                       "why": str(one["why"]).strip()}, ensure_ascii=False)
    return "<!-- meantToReplace %s -->" % said.replace("--", "-\\u002d").replace(">", "\\u003e")


def as_written(value):
    """What takes a value's place, as the finding says it: 0 and "0" are the same, 1.50 is 1.5."""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if expressions.is_number(text.strip()):
        return expressions.written(expressions.plain(expressions.Decimal(text.strip())))
    return text


class Table:
    """A table of rules: what it looks at with the cells of its rows there, and what it answers."""

    def __init__(self, inputs, outputs, rows):
        self.inputs, self.outputs, self.rows = inputs, outputs, rows

    def looks_at(self):
        """[(expression, the cells of its rows)], without what no row looks at."""
        looked = []
        for i, expression in enumerate(self.inputs):
            cells = [row[0][i].strip() for row in self.rows if i < len(row[0])]
            if expression.strip() and any(cell and cell != "-" for cell in cells):
                looked.append((expression.strip(), cells))
        return looked

    def always_gives(self, detail):
        """Whether it answers this detail whatever it looks at: a row for every case, and each row says it."""
        if detail and detail not in self.outputs:
            return False
        if not any(all(cell.strip() in ("", "-") for cell in row[0]) for row in self.rows):
            return False
        return not detail or all(dict(zip(self.outputs, row[1])).get(detail, "").replace('"', "").strip() for row in self.rows)


def tables_in(xml):
    """The tables of rules a DMN document defines, by key."""
    root = ElementTree.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)

    def named(item, name):
        return [kid for kid in item if isinstance(kid.tag, str) and kid.tag.rpartition("}")[2] == name]

    def text(item):
        return "".join(t.text or "" for t in named(item, "text"))

    found = {}
    for decision in root.iter():
        if not isinstance(decision.tag, str) or decision.tag.rpartition("}")[2] != "decision" or not decision.get("id"):
            continue
        for table in named(decision, "decisionTable"):
            inputs = ["".join(text(e) for e in named(i, "inputExpression")) for i in named(table, "input")]
            outputs = [o.get("name") or "" for o in named(table, "output")]
            rows = [([text(e) for e in named(r, "inputEntry")], [text(e) for e in named(r, "outputEntry")]) for r in named(table, "rule")]
            found[decision.get("id")] = Table(inputs, outputs, rows)
    return found


class World:
    """What there is beside the drawing looked at. processes: {process key: Model}; workflows: {workflow key: process
    key}; tables: {key: Table}; calculations: {key: its lines}; texts: {key: text}; kinds: {connection: {operation: read
    or command}}. read: a function (what, key) -> the same of the installation, or None; what neither has is kept in
    unseen, {what: set of keys}."""

    def __init__(self, processes=None, workflows=None, tables=None, calculations=None, texts=None, kinds=None, read=None):
        self.processes, self.workflows = dict(processes or {}), dict(workflows or {})
        self._kept = {"rules": dict(tables or {}), "calculation": dict(calculations or {}), "text": dict(texts or {})}
        self.kinds, self._read, self.unseen = kinds, read, {}

    def beside(self, key, model):
        """The same with this workflow as it is drawn now, whatever was drawn before; what is not seen is kept anew."""
        world = World(dict(self.processes, **{key: model}), dict(self.workflows), kinds=self.kinds, read=self._read)
        world.workflows.setdefault(key, key)
        world._kept = self._kept
        return world

    def _get(self, what, key):
        kept = self._kept[what]
        if key not in kept:
            kept[key] = self._read(what, key) if self._read else None
        if kept[key] is None:
            self.unseen.setdefault(what, set()).add(key)
        return kept[key]

    def table(self, key):
        return self._get("rules", key)

    def calculation(self, key):
        return self._get("calculation", key)

    def text(self, key):
        return self._get("text", key)

    def process(self, key):
        process = self.workflows.get(key, key)
        if process not in self.processes:
            self.processes[process] = self._read("workflow", key) if self._read else None
        found = self.processes[process]
        if found is None:
            self.unseen.setdefault("workflow", set()).add(key)
        return found

    def command(self, connection, operation):
        """Whether an operation changes something; None when that is not known here."""
        if not connection or not operation or "${" in connection or "${" in operation:
            return None
        offered = (self.kinds or {}).get(connection.strip())
        if offered is None or operation.strip() not in offered:
            self.unseen.setdefault("action", set()).add("%s.%s" % (connection.strip(), operation.strip()))
            return None
        return offered[operation.strip()] != "read"

    def called(self, step, tables):
        """The workflows a step that runs one may run, by key."""
        named = (step.called or "").strip()
        if named and "${" not in named:
            return [named]
        keys = []
        for key in tables:
            table = self.table(key)
            for row in table.rows if table else []:
                for said in row[1]:
                    said = said.strip().strip('"')
                    if said in self.workflows and said not in keys:
                        keys.append(said)
        if not keys:
            self.unseen.setdefault("workflow", set()).add(named or step.id)
        return keys


def rules_of(element):
    said = element.fields.get("rules") or ""
    return [] if "${" in said else [key.strip() for key in said.split(",") if key.strip()]


def spoken(ident):
    """An id in words, as the installation shows it: readOrder is read order."""
    return re.sub(r"[._\-]+", " ", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", ident)).strip().lower() or ident


def step_of(model, element):
    """The step an element belongs to: a way between two steps is decided on at the choice it leaves."""
    return model.elements.get(element.source, element) if element.kind == "sequenceFlow" else element


def unseen_said(world):
    """What could not be looked at here, in words, or None."""
    named = {"rules": "the rules", "calculation": "the calculation", "text": "the text", "workflow": "the workflow", "action": "what the action does:"}
    listed = ["%s %s" % (named[what], ", ".join("“%s”" % key for key in sorted(keys))) for what, keys in sorted(world.unseen.items()) if keys]
    return "; ".join(listed) or None
