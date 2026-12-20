"""Checks of finding where a workflow replaces a missing value by a fixed one, the same cases the installation's own
derivation is checked with, so that the plugin says while building what the installation says later.

Standard library only, like the server: python3 -m unittest discover -s server -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import drawing  # noqa: E402
import expressions  # noqa: E402
import missing_values  # noqa: E402


def task(ident, block, name=None, **fields):
    said = "".join('<flowable:field name="%s"><flowable:expression><![CDATA[%s]]></flowable:expression></flowable:field>'
                   % (k.replace("__", "."), v) for k, v in fields.items())
    return ('<serviceTask id="%s" name="%s" flowable:delegateExpression="${%s}"><extensionElements>%s</extensionElements>'
            '</serviceTask>\n' % (ident, name or ident, block, said))


LOOK = task("look", "callConnector", "Look at the parcel", connector="sys", operation="parcel.get", resultVariable="parcel")


def script(ident, name, worked):
    return '<scriptTask id="%s" scriptFormat="juel"><script><![CDATA[${execution.setVariable(\'%s\', %s)}]]></script></scriptTask>\n' % (
        ident, name, worked)


def calculate(line, value):
    return task("work", "calculate", "Work the cost out", calculation="cost", resultVariable="cost", **{"in__" + line: value})


def decide(key):
    return task(key, "decide", rules=key, resultVariable=key)


def conclude(ident, outcome, reason):
    return task(ident, "conclude", outcome=outcome, reason=reason)


END = conclude("done", "SENT", "Sent")
COST = [{"key": "weight", "given": True}, {"key": "total", "formula": "weight * 2"}]
KINDS = {"sys": {"parcel.get": "read", "parcel.find": "read", "van.book": "command"}}


def table(looks_at, *cells):
    return drawing.Table([looks_at], ["answer"], [([cell], ["1"]) for cell in cells])


def workflow(key, steps, *in_order):
    ways, before = "", "start"
    for i, step in enumerate(in_order):
        ways += '<sequenceFlow id="way%d" sourceRef="%s" targetRef="%s"/>\n' % (i, before, step)
        before = step
    return drawing.Model(
        '<?xml version="1.0" encoding="UTF-8"?>\n<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" '
        'xmlns:flowable="http://flowable.org/bpmn" targetNamespace="t"><process id="%s"><startEvent id="start"/>%s%s'
        '</process></definitions>' % (key, steps, ways))


class MissingValues(unittest.TestCase):
    def setUp(self):
        self.tables, self.calculations, self.workflows = {}, {"cost": COST}, {}

    def world(self):
        return drawing.World(self.workflows, {k: k for k in self.workflows}, self.tables, self.calculations, {}, KINDS)

    def found(self, steps, *in_order):
        in_order = in_order or (("look",) if 'sourceRef="look"' in steps else ("look", "work", "done"))
        self.workflows["p"] = workflow("p", steps, *in_order)
        return missing_values.find("p", self.world())

    def test_a_number_in_place_of_a_missing_value_is_found_however_it_is_written(self):
        for written, number in (
                ("values.none(parcel.weight) ? 0 : parcel.weight", "0"),
                ("values.any(parcel.weight) ? parcel.weight : 0", "0"),
                ("!values.none(parcel.weight) ? parcel.weight : 0", "0"),
                ("not values.any(parcel.weight) ? 0 : parcel.weight", "0"),
                ("parcel.weight == null ? 0 : parcel.weight", "0"),
                ("null == parcel.weight ? 0 : parcel.weight", "0"),
                ("parcel.weight != null ? parcel.weight : 0", "0"),
                ("parcel.weight eq null ? 0 : parcel.weight", "0"),
                ("empty parcel.weight ? 1.5 : parcel.weight", "1.5"),
                ("!empty parcel.weight ? parcel.weight : -1", "-1"),
                ("parcel['weight'] == null ? 0 : parcel['weight']", "0"),
                ("values.none(parcel) or values.none(parcel.weight) ? 0 : parcel.weight", "0"),
                ("values.none(parcel.size) || values.none(parcel.weight) || parcel.size == 'none' ? 0 : parcel.weight", "0"),
                ("values.any(parcel) && values.any(parcel.weight) ? parcel.weight : 0", "0"),
                ("values.none(parcel.weight) ? (values.none(parcel.size) ? 0 : parcel.size) : parcel.weight", "0"),
                ("(values.none(parcel.weight) ? 0 : parcel.weight) * 2 + 1", "0"),
                ("values.none(parcel.weight) ? 0 : parcel.weight / 1000", "0"),
                ("values.join('{\"2024\": ', values.join(values.none(parcel.weight) ? 0 : parcel.weight, '}'))", "0"),
                ("parcel.weight / 1000", "0"),
                ("parcel.weight + 5", "0")):
            with self.subTest(written):
                found = [one for one in self.found(LOOK + calculate("weight", "${%s}" % written) + END) if one.detail == "weight"]
                self.assertEqual([(number, "calculation", "look", "work", {"weight"})],
                                 [(one.value, one.reaches, one.giver.id, one.at.id, one.lines) for one in found])

    def test_what_is_missing_and_stays_missing_is_not_told(self):
        for written in ("parcel.weight", "values.none(parcel.weight) ? null : parcel.weight",
                        "values.none(parcel.weight) ? values.nothing() : parcel.weight * 1",
                        "values.none(parcel.weight) ? '' : parcel.weight", "5", "other.count > 3 ? 1 : 0",
                        "values.any(parcel.weight) ? 1 : 2",
                        "values.none(parcel.weight) ? settings.get(tenantId, 'usualWeight') : parcel.weight"):
            with self.subTest(written):
                self.assertEqual([], self.found(LOOK + calculate("weight", "${%s}" % written) + END))

    def test_it_is_followed_through_the_values_worked_out_of_it_to_a_choice(self):
        found = self.found(
            LOOK + script("take", "weight", "values.none(parcel.weight) ? 0 : parcel.weight") + script("grams", "inGrams", "weight * 1000")
            + script("copy", "heavyBy", "inGrams") + '<exclusiveGateway id="which" default="light"/>'
            '<sequenceFlow id="heavy" sourceRef="which" targetRef="van"><conditionExpression>${heavyBy &gt; 5000}</conditionExpression></sequenceFlow>'
            '<sequenceFlow id="light" sourceRef="which" targetRef="van"/>' + conclude("van", "SENT", "Sent"), "look", "take", "grams", "copy", "which")
        self.assertEqual([("take", "choice", "heavy")], [(one.at.id, one.reaches, one.to.id) for one in found])

    def test_what_only_goes_into_words_is_not_told(self):
        self.assertEqual([], self.found(LOOK + script("take", "weight", "values.none(parcel.weight) ? 0 : parcel.weight")
                                        + conclude("done", "SENT", "It weighs ${weight}"), "look", "take", "done"))

    def test_a_word_in_its_place_is_told_when_no_row_of_the_rules_names_it(self):
        drawn = LOOK + script("take", "kind", "values.none(parcel.kind) ? 'unknown' : parcel.kind") + decide("route") + END
        self.tables["route"] = table("kind", '"glass"', "-")
        found = self.found(drawn, "look", "take", "route", "done")
        self.assertEqual([("unknown", "rules", "route")], [(one.value, one.reaches, one.name) for one in found])
        self.tables["route"] = table("kind", '"glass"', '"unknown"', "-")
        self.assertEqual([], self.found(drawn, "look", "take", "route", "done"))

    def test_a_number_sent_by_an_action_is_told(self):
        book = task("book", "callConnector", connector="sys", operation="van.book", arg__weight="${values.none(parcel.weight) ? 0 : parcel.weight}")
        self.assertEqual(["action"], [one.reaches for one in self.found(LOOK + book + END, "look", "book", "done")])

    def test_what_rules_and_calculations_give_is_looked_at_too(self):
        drawn = LOOK + decide("route") + calculate("weight", "${values.none(route.answer) ? 0 : route.answer}") + END
        self.tables["route"] = table("parcel.kind", '"glass"')
        self.assertEqual(["route"], [one.giver.id for one in self.found(drawn, "look", "route", "work", "done")])
        # rules with a row for every case always answer
        self.tables["route"] = table("parcel.kind", '"glass"', "-")
        self.assertEqual([], self.found(drawn, "look", "route", "work", "done"))

    def test_it_is_followed_into_the_workflows_a_case_runs(self):
        self.workflows["inner"] = workflow("inner", calculate("weight", "${mass}") + END, "work", "done")
        call = ('<callActivity id="run" name="Work the cost out" calledElement="inner"><extensionElements>'
                '<flowable:in source="weight" target="mass"/></extensionElements></callActivity>')
        found = self.found(LOOK + script("take", "weight", "values.none(parcel.weight) ? 0 : parcel.weight") + call, "look", "take", "run")
        self.assertEqual([("take", "work")], [(one.at.id, one.to.id) for one in found])
        # told where it is replaced, not again in the workflow it goes into
        self.assertEqual([], missing_values.find("inner", self.world()))

    def test_a_replacement_a_person_is_told_of_and_that_ends_the_case_another_way_is_telling_not_hiding(self):
        told = LOOK + script("note", "attention", "values.none(parcel.weight) ? 'The weight is not known.' : ''") \
            + calculate("weight", "${values.none(parcel.weight) ? 0 : parcel.weight}")
        apart = "${attention == '' ? 'SENT' : 'SENT_TO_CHECK'}"
        for outcome, reason, times in ((apart, "Sent. ${attention}", 0),
                                       ("SENT", "Sent. ${attention}", 1),     # told, but the case ends as any other
                                       (apart, "Sent", 1)):                   # ends another way, but nobody reads why
            with self.subTest(outcome=outcome, reason=reason):
                self.assertEqual(times, len(self.found(told + conclude("done", outcome, reason), "look", "note", "work", "done")))

    def test_a_mark_counts_only_where_a_person_sees_it(self):
        told = LOOK + script("note", "attention", "values.none(parcel.weight) ? 'The weight is not known.' : ''") \
            + calculate("weight", "${values.none(parcel.weight) ? 0 : parcel.weight}") \
            + task("write", "writeText", template="About the parcel. ${attention}", resultVariable="letter")
        outcome = "${attention == '' ? 'SENT' : 'SENT_TO_CHECK'}"
        self.assertEqual(1, len(self.found(told + conclude("done", outcome, "Sent"), "look", "note", "work", "write", "done")))
        self.assertEqual(0, len(self.found(told + conclude("done", outcome, "${letter}"), "look", "note", "work", "write", "done")))
        for operation, times in (("parcel.find", 1), ("van.book", 0)):
            sent = task("send", "callConnector", connector="sys", operation=operation, arg__note="${attention}")
            self.assertEqual(times, len(self.found(told + sent + conclude("done", outcome, "Sent"), "look", "note", "work", "send", "done")))

    def test_a_way_of_its_own_that_hands_the_case_over_is_open_too(self):
        drawn = LOOK + ('<sequenceFlow id="s1" sourceRef="look" targetRef="there"/><exclusiveGateway id="there" default="yes"/>'
                        '<sequenceFlow id="no" sourceRef="there" targetRef="hand"><conditionExpression>${values.none(parcel.weight)}</conditionExpression></sequenceFlow>'
                        '<sequenceFlow id="yes" sourceRef="there" targetRef="work"/><sequenceFlow id="s2" sourceRef="work" targetRef="done"/>') \
            + task("hand", "escalate") + calculate("weight", "${values.none(parcel.weight) ? 0 : parcel.weight}") + END
        self.assertEqual([], self.found(drawn))
        # nor does it help when the way is taken for something else
        self.assertEqual(1, len(self.found(drawn.replace("{values.none(parcel.weight)}", "{values.none(parcel.size)}"))))

    def test_an_assumption_not_given_takes_the_number_of_the_model(self):
        self.calculations["cost"] = [{"key": "rate", "assumption": True}]
        self.assertEqual([missing_values.BY_THE_MODEL], [one.value for one in self.found(LOOK + calculate("rate", "${parcel.rate}") + END)])

    def test_what_is_not_known_here_is_listed_and_not_guessed(self):
        self.calculations, world = {}, None
        self.workflows["p"] = workflow("p", LOOK + calculate("name", "${values.none(parcel.name) ? 'no name' : parcel.name}") + decide("route") + END,
                                       "look", "work", "route", "done")
        world = self.world()
        # words given to a calculation that may only show them
        self.assertEqual([], missing_values.find("p", world))
        self.assertEqual({"calculation": {"cost"}, "rules": {"route"}}, world.unseen)
        self.assertIn("the calculation “cost”", drawing.unseen_said(world))

    def test_what_is_found_is_said_in_the_installations_words(self):
        found = self.found(LOOK + script("take", "weight", "values.none(parcel.weight) ? 0 : parcel.weight") + calculate("weight", "${weight}") + END,
                           "look", "take", "work", "done")
        self.assertEqual("At “take”, when “weight” of what “Look at the parcel” gave is missing, 0 is used and goes to the calculation at "
                         "“Work the cost out”, and the case can end as if nothing were missing",
                         missing_values.said(self.workflows["p"], *missing_values.grouped(found)[0]))


class Reading(unittest.TestCase):
    def test_an_expression_that_cannot_be_read_is_none(self):
        for text in (None, "plain words", "${", "${a ? b}", "${a b}", "${'open}"):
            self.assertIsNone(expressions.parse(text), text)

    def test_the_values_an_expression_reads(self):
        node = expressions.parse("${values.any(order.lines['first'].price) ? order.total.toString() : settings.get(tenantId, 'x')} and #{note}")
        self.assertEqual([("order", "lines.first.price"), ("order", "total"), ("tenantId", ""), ("note", "")], expressions.chains(node))

    def test_braces_and_quotes_inside_an_expression_do_not_end_it(self):
        self.assertEqual([(True, "values.join('{', a, '}')"), (False, " x")], expressions.split("${values.join('{', a, '}')} x"))


if __name__ == "__main__":
    unittest.main()
