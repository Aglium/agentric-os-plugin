"""How far agents may move what a workflow works out: read in few words, proposed and never confirmed, and what is built
says which numbers nobody has marked. Standard library only, like the server: python3 -m unittest discover -s server -v"""

import copy
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agentric_os_mcp as server  # noqa: E402
import build_calculation  # noqa: E402
import build_reach  # noqa: E402
import build_workflow  # noqa: E402
import reach_said  # noqa: E402
import schema_files  # noqa: E402

SCHEMA = schema_files.Schema()
STEP = "crateQuote/price"
LINE = {"name": "Price of the crate", "step": STEP, "results": ["total"], "within": {"share": 0.1}}
CONFIRMED = dict(LINE, digest="d1", withinSaid="at most 10%", confirmed={"by": "ann", "at": "2026-12-24T10:00:00Z"}, verdict="holds", why=None)


def moved(low, high, share):
    return {"low": {"total": low}, "high": {"total": high}, "share": share, "amount": high - 33}


def markup(**more):
    return dict({"name": "Markup", "type": "share", "lines": ["markup"], "givenAt": ["Look the crate over"], "point": moved(32.7, 33.3, 0.00909),
                 "rises": "up", "workedOutAt": None, "low": 0.05, "high": 0.15, "noted": None, "stopsAt": ["Hand it over"], "person": False,
                 "followed": True, "held": "from 5% to 15%, outside of it the case stops at “Hand it over”", "unlimited": False,
                 "bounds": moved(31.5, 34.5, 0.04545), "steady": True, "fails": False}, **more)


def price(**more):
    return dict({"step": STEP, "stepName": "Work the price out", "calculation": "crate-quote", "calculationName": "What a crate costs",
                 "checkedByPerson": False, "given": {"agentJudged": 1, "agentRead": 1}, "mayBeNamed": [{"key": "total", "name": "Total", "type": "money"}],
                 "line": copy.deepcopy(CONFIRMED), "verdict": "holds", "ready": True, "why": None, "waysOut": [], "accepted": None,
                 "results": [{"key": "total", "name": "Total", "type": "money"}], "cannot": None, "example": {"total": 33.0},
                 "together": moved(31.5, 34.5, 0.04545), "unlimited": False, "steady": True, "fails": False, "judged": [markup()],
                 "read": [{"name": "Weight", "type": "number", "lines": ["weight"], "point": moved(29.7, 36.3, 0.1), "rises": "up"}],
                 "readMovingNothing": 0, "takenAsRead": {"values": 1, "names": ["Weight"], "said": "…"},
                 "restsOn": "Every figure starts from the one example the calculation has"}, **more)


def exceeded(**more):
    line = dict(copy.deepcopy(CONFIRMED), verdict="exceeded", why="by 45% all together, where at most 10% is agreed")
    return price(**dict({"line": line, "verdict": "exceeded", "ready": False, "why": line["why"], "together": moved(31.5, 48, 0.4545),
                         "waysOut": [{"way": "rule", "said": "…"}], "judged": [markup(high=0.6, bounds=moved(31.5, 48, 0.4545))]}, **more))


def workflow(*calculations, **more):
    ready = all(c["ready"] for c in calculations)
    return dict({"workflow": "crate", "workflowName": "Quote crates", "ready": ready, "said": "Ready" if ready else "Not ready: 1 result",
                 "calculations": list(calculations), "gone": [], "notChecked": []}, **more)


class Installation:
    """A stand-in installation: how far its workflow's results move, its schema (None: of an earlier version), and what was sent to it."""

    def __init__(self, live=None, draft=None, knows=True, refuses=None):
        self.live, self.draft, self.knows, self.refuses, self.sent, self.asked = live or workflow(price()), draft, knows, refuses or {}, [], []

    def __call__(self, method, path, body=None, query=None, timeout=None):
        self.asked.append((method, path, query))
        if (method, path) in self.refuses:
            raise self.refuses[(method, path)]
        if path == "/api/schema":
            return {"files": dict({"blocks.json": "…"}, **({"reach.schema.json": "…"} if self.knows else {}))}
        if path.endswith("/reach"):
            if not self.knows:
                raise server.Refused("Not found: %s" % path, 404, {})
            return {"workflows": [self.draft] if self.draft else []} if path.startswith("/api/changes/") else self.live
        if method == "POST" and path == "/api/changes":
            self.sent.append(body)
            return dict(body, id="c1", status="DRAFT", problems=[])
        raise server.Refused("Not found: %s" % path, 404, {})

    def running(self):
        return mock.patch.object(server, "call", side_effect=self)


class Reading(unittest.TestCase):
    def test_what_matters_is_said_in_words(self):
        with Installation().running():
            said = server.get_reach({"workflow": "crate"})
        one = said["calculations"][0]
        self.assertTrue(said["ready"])
        self.assertEqual({"name": "Price of the crate", "agreed": "at most 10%", "confirmed": "by ann"}, one["line"])
        self.assertEqual("by at most 4.5%: “Total” from 31.5 to 34.5 where the example comes to 33", one["allJudgementsTogether"])
        self.assertIn("from 5% to 15%", one["judged"][0]["bounds"])
        self.assertEqual("yes, at “Hand it over”", one["judged"][0]["caseStopsOutside"])
        self.assertIn("a point more raises the result by 0.9%", one["judged"][0]["aLittleOfIt"])
        self.assertEqual(["“Weight”: read wrong by a tenth, it moves the result by 10%"], one["aMistakeInReadingCostsMost"])
        self.assertIn("“Weight”. Unless the user said so already, ask", one["takenAsRead"])
        self.assertIn("one example", one["restsOn"])
        self.assertIn("Only a person confirms", said["confirming"])
        self.assertIn("Control Center", said["confirming"])
        self.assertNotIn("waysOut", said)

    def test_whether_the_case_really_stops_is_told_apart(self):
        for more, words in ((dict(stopsAt=[], low=None, high=None, noted={"low": 0.05, "high": 0.15}), "only remarked on, and the case goes on"),
                            (dict(stopsAt=[], low=None, high=None, unlimited=True), "nothing stops it"),
                            (dict(person=True, stopsAt=[]), "a person looks at it"),
                            (dict(followed=False, stopsAt=[], low=None, high=None), "could not be followed"),
                            (dict(low=None), "nothing holds it from below"), (dict(high=None), "nothing holds it from above"),
                            (dict(stopsAt=[]), "kept within the bounds")):
            self.assertIn(words, reach_said.judged_said(markup(**more), [])["caseStopsOutside"], more)

    def test_a_figure_nobody_proved_or_that_comes_to_nothing_is_not_passed_off(self):
        self.assertIn("not proven", reach_said.calculation_said(price(steady=False))["allJudgementsTogether"])
        self.assertIn("no number", reach_said.calculation_said(price(fails=True))["allJudgementsTogether"])
        self.assertIn("without limit", reach_said.calculation_said(price(unlimited=True))["allJudgementsTogether"])
        self.assertIn("by at most 1.5", reach_said.calculation_said(price(together=moved(31.5, 34.5, None)))["allJudgementsTogether"])

    def test_choices_nothing_checks_are_named_the_open_ones_first(self):
        choices = [{"question": "a", "stepName": "Choose", "said": "The agent chooses the packing", "accepted": {"why": "Both do", "by": "ann"}},
                   {"question": "b", "stepName": "Choose", "said": "The agent chooses the route", "accepted": None}]
        with Installation(workflow(price(), ready=False, notChecked=choices)).running():
            said = server.get_reach({"workflow": "crate"})
        self.assertEqual(["The agent chooses the route", "The agent chooses the packing (left so by ann, saying: Both do)"], said["choicesNotChecked"])
        self.assertIn("not checked", said["aboutTheChoices"])

    def test_a_draft_that_goes_further_says_so_first_with_the_ways_out(self):
        with Installation(draft=workflow(exceeded())).running():
            said = server.get_reach({"changeId": "c1"})
        self.assertEqual("held", next(iter(said)))
        self.assertIn("by 45% all together", said["held"])
        ways = said["workflows"][0]["waysOut"]
        for words in ("by a rule", "a real stop", "a person look", "never do or suggest them"):
            self.assertIn(words, ways)

    def test_results_are_looked_at_before_a_line_names_them(self):
        there = Installation()
        with there.running():
            server.get_reach({"workflow": "crate", "step": STEP, "results": ["total"]})
            self.assertIn(("GET", "/api/case-types/crate/reach", {"step": STEP, "results": ["total"]}), there.asked)
            for wrong in ({"workflow": "crate", "results": ["total"]}, {"changeId": "c1", "step": STEP, "results": ["total"]}, {}):
                self.assertRaises(server.Refused, server.get_reach, wrong)

    def test_what_the_agent_judges_is_not_offered_as_a_result(self):
        rates = [{"key": "rate%d" % i, "name": "Growth %d" % i, "type": "share"} for i in range(20)]
        results = [{"key": "low", "name": "Low end", "type": "money"}, {"key": "high", "name": "High end", "type": "money"}]
        model = price(line=None, verdict="undecided", ready=False, results=[], mayBeNamed=rates + results,
                      judged=[markup(name="Growth", lines=[r["key"] for r in rates])])
        self.assertEqual({"step": STEP, "results": {"low": "Low end", "high": "High end"}}, reach_said.calculation_said(model)["toPropose"])
        found = reach_said.calculation_said(model, "growth")["toPropose"]
        self.assertEqual({}, found["results"])
        self.assertIn("none of the 2", found["more"])
        self.assertIn("what the agent itself judges, not a result", found["more"])
        # nothing but the agent's own is left to name: that is said, not kept quiet
        self.assertIn("all that a line could name here is what the agent itself judges",
                      reach_said.calculation_said(dict(model, mayBeNamed=rates))["toPropose"]["more"])

    def test_more_names_than_shown_sends_to_the_owner(self):
        names = [{"key": "r%d" % i, "name": "Result %d" % i, "type": "money"} for i in range(30)]
        said = reach_said.calculation_said(price(line=None, mayBeNamed=names))["toPropose"]
        self.assertEqual(12, len(said["results"]))
        for words in ("18 more are not shown", "ask the owner what the result that matters to them is called", "`find`"):
            self.assertIn(words, said["more"])

    def test_the_answer_stays_short_however_large_the_workflow(self):
        many = [markup(name="Rate %d" % i, lines=["r%d_%d" % (i, n) for n in range(40)], unlimited=i > 50) for i in range(80)]
        names = [{"key": "result%d" % i, "name": "Result %d" % i, "type": "money"} for i in range(400)]
        reads = [{"name": "Figure %d" % i, "point": moved(1, 2, 0.1)} for i in range(500)]
        calculations = [price(step="crateQuote/p%d" % i, stepName="Step %d" % i, line=None, verdict="undecided", ready=False, why="nobody has said how far",
                              mayBeNamed=names, judged=many, read=reads, takenAsRead={"values": 900, "names": ["Figure %d" % n for n in range(300)]})
                        for i in range(60)] + [exceeded(step="crateQuote/worst", stepName="The worst")]
        large = workflow(*calculations, notChecked=[{"said": "Choice %d" % i, "accepted": None} for i in range(90)],
                         gone=[{"name": "Line %d" % i, "why": "gone"} for i in range(90)])
        self.assertGreater(len(json.dumps(large)), 1000000)
        with Installation(large).running():
            said = server.get_reach({"workflow": "crate"})
            self.assertLess(len(json.dumps(said, ensure_ascii=False)), 20000)
            self.assertEqual("The worst", said["calculations"][0]["at"], "what was moved too far comes first")
            self.assertIn("and 45 more, 45 of them not ready", said["moreOfThem"])
            self.assertIn("74 more kinds of value", said["calculations"][1]["judgedToo"])
            self.assertIn("for 29 of them the case does not stop outside", said["calculations"][1]["judgedToo"])
            self.assertIn("and 84 more, 84 of them open", said["choicesNotChecked"][-1])
            self.assertIn("388 more are not shown", said["calculations"][1]["toPropose"]["more"])
            one = server.get_reach({"workflow": "crate", "step": "crateQuote/p7", "find": "result 39"})
            self.assertEqual(["Step 7"], [c["at"] for c in one["calculations"]])
            self.assertEqual("Result 39", one["calculations"][0]["toPropose"]["results"]["result39"])
            self.assertEqual(11, len(one["calculations"][0]["toPropose"]["results"]))
            self.assertIn("No calculation", server.get_reach({"workflow": "crate", "step": "crateQuote/none"})["notFound"])


class EarlierInstallation(unittest.TestCase):
    def test_it_is_said_plainly_that_it_cannot_tell(self):
        there = Installation(knows=False)
        with there.running():
            for asked in ({"workflow": "crate"}, {"changeId": "c1"}):
                said = server.get_reach(asked)
                self.assertEqual(["cannotTell"], list(said))
                self.assertIn("earlier version and cannot tell", said["cannotTell"])
            said = server.propose_reach({"workflow": "crate", "reach": [LINE], "note": "x"})
            self.assertFalse(said["proposed"])
            self.assertIn("cannot tell", said["cannotTell"])
            self.assertIsNone(server.reach_brief({"workflow": "crate"}))
            self.assertEqual({"id": "c1"}, server.with_reach({"id": "c1"}))
        self.assertEqual([], there.sent)

    def test_a_workflow_that_is_not_there_is_still_a_refusal(self):
        missing = server.Refused("There is no workflow crate", 404, {})
        with Installation(refuses={("GET", "/api/case-types/crate/reach"): missing}).running():
            with self.assertRaises(server.Refused) as refused:
                server.get_reach({"workflow": "crate"})
        self.assertIn("There is no workflow", str(refused.exception))

    def test_what_is_built_for_it_says_so(self):
        old = schema_files.Schema()
        lines = copy.deepcopy(old.file("calculation.schema.json"))
        text = json.loads(json.dumps(lines))

        def drop(node):
            if isinstance(node, dict):
                if isinstance(node.get("properties"), dict):
                    node["properties"].pop("judged", None)
                for value in node.values():
                    drop(value)
            elif isinstance(node, list):
                for value in node:
                    drop(value)
        drop(text)
        old.files["calculation.schema.json"] = text
        report = build_calculation.check(old, calculation(judged=True))
        self.assertIn("of an earlier version and cannot tell", json.dumps(report.problems))
        self.assertEqual([], build_calculation.check(old, calculation()).left)
        with mock.patch.object(server, "SCHEMA", old):
            self.assertIn("cannot tell", server.check_reach({"reach": [LINE]})["cannotTell"])
            self.assertEqual([], server.write_reach({"workflow": "crate", "reach": [LINE], "folder": "/nowhere"})["written"])


class Proposing(unittest.TestCase):
    def check(self, *lines, **more):
        return build_reach.check(SCHEMA, {"reach": list(lines)}, "crateQuote", more.get("steps", {STEP: calculation()["lines"]}))

    def test_a_right_line_is_the_owners_number_and_not_confirmed(self):
        report = self.check(LINE)
        self.assertEqual([], report.problems)
        said = json.dumps(report.left, ensure_ascii=False)
        self.assertIn("only if the owner named it", said)
        self.assertIn("no access token can confirm", said)

    def test_a_line_without_a_tolerance_asks_the_owner(self):
        report = self.check({k: v for k, v in LINE.items() if k != "within"})
        self.assertEqual([], report.problems)
        self.assertIn("never make the number up", json.dumps(report.left))

    def test_what_is_wrong_is_said_in_words(self):
        for change, words in ((dict(within={"share": 0.1, "amount": 5}), "one thing"), (dict(within={}), "one thing"),
                              (dict(step="crateQuote/look"), "works out no calculation"), (dict(results=["weight"]), "is given to the calculation"),
                              (dict(results=["nothing"]), "does not have")):
            self.assertIn(words, json.dumps(self.check(dict(LINE, **change)).problems), change)
        self.assertIn("same step", json.dumps(self.check(LINE, dict(LINE, name="Again")).problems))
        self.assertIn("same name", json.dumps(self.check(LINE, dict(LINE, step="crateQuote/other"), steps=None).problems))
        self.assertIn("0.1 is 10%", json.dumps(self.check(dict(LINE, within={"share": 10})).warnings))

    def test_it_is_proposed_as_a_draft(self):
        there = Installation(workflow(price(line=None)))
        with there.running():
            said = server.propose_reach({"workflow": "crate", "reach": {"reach": [LINE]}, "note": "The owner said a tenth"})
        self.assertEqual([{"kind": "workflow-reach", "target": "crate", "payload": {"reach": [LINE]}, "note": "The owner said a tenth"}], there.sent)
        self.assertIn("Only a person confirms", said["confirming"])
        self.assertIn("does not confirm it", said["next"])
        self.assertNotIn("changesWhatWasConfirmed", said)

    def test_loosening_or_taking_away_what_a_person_confirmed_is_said_first(self):
        for lines, words in (([dict(LINE, within={"share": 0.5})], "loosens “Price of the crate” from at most 10% to at most 50%"),
                             ([{k: v for k, v in LINE.items() if k != "within"}], "to undecided"),
                             ([dict(LINE, within={"amount": 5})], "loosens"), ([dict(LINE, name="Another")], "takes away “Price of the crate”")):
            with Installation().running():
                said = server.propose_reach({"workflow": "crate", "reach": lines, "note": "x"})
            self.assertIn(words, said["changesWhatWasConfirmed"])
            self.assertIn("the owner's decision", said["changesWhatWasConfirmed"])
        with Installation().running():
            self.assertIn("narrows", server.propose_reach({"workflow": "crate", "reach": [dict(LINE, within={"share": 0.05})], "note": "x"})["changesWhatWasConfirmed"])

    def test_nothing_here_confirms(self):
        there = Installation()
        with there.running():
            for run in (lambda: server.get_reach({"workflow": "crate"}), lambda: server.propose_reach({"workflow": "crate", "reach": [LINE], "note": "x"})):
                run()
        self.assertFalse([asked for asked in there.asked if "confirmation" in asked[1]])
        with open(server.__file__, encoding="utf-8") as f:
            self.assertNotIn("reach/confirmation", f.read())
        self.assertFalse([t["name"] for t in server.TOOLS if "confirm" in t["name"]])

    def test_a_token_refused_on_confirming_is_told_so_in_the_installations_words(self):
        words = "Only a person confirms how far agents may move what a workflow works out, in the Control Center"
        self.assertEqual(words, server.explain(403, json.dumps({"status": 403, "message": words}), "POST", "/api/case-types/crate/reach/confirmation"))
        # and a draft of the recorded kind is no way round it
        refused = server.Refused(words, 403, {})
        with Installation(refuses={("POST", "/api/changes"): refused}).running():
            with self.assertRaises(server.Refused) as said:
                server.propose_change({"kind": "reach-confirmation", "target": "crate", "payload": {}, "note": "x"})
        self.assertEqual(words, str(said.exception))


class Held(unittest.TestCase):
    def test_a_draft_that_goes_further_is_not_said_to_be_ready(self):
        with Installation(draft=workflow(exceeded())).running():
            said = server.with_reach({"id": "c1", "status": "DRAFT", "canBeApplied": "yes; nothing is live until it is applied"})
        self.assertTrue(said["canBeApplied"].startswith("not yet"))
        self.assertIn("further than a person confirmed", said["reachHeld"])
        self.assertIn("by 45%", json.dumps(said["howFarAgentsMoveResults"]))

    OPEN = {"workflow": "crate", "workflowName": "Quote crates", "counts": {"open": 7, "holding": 7}, "obligations": [], "questions": []}

    def applying(self, there, open_ones=(OPEN,), **more):
        def call(method, path, body=None, query=None, timeout=None):
            if path.endswith("/obligations"):
                return {"workflows": list(open_ones)}
            if path.endswith("/apply"):
                there.sent.append(path)
                return {"id": "c1", "kind": "rules", "status": "APPLIED"}
            return there(method, path, body, query, timeout)
        with mock.patch.object(server, "call", side_effect=call):
            return server.apply_change(dict({"id": "c1"}, **more))

    def test_applying_says_first_that_a_result_is_moved_too_far(self):
        there = Installation(draft=workflow(exceeded()))
        said = self.applying(there)["applied"]
        self.assertEqual([], there.sent)
        self.assertTrue(said.startswith("not applied: how far agents may move a result"), said)
        self.assertLess(said.index("“Price of the crate”: by 45%"), said.index("7 of the 7 situations"))
        for words in ("by a rule", "a real stop", "does not settle this", "do not ask them for that yet"):
            self.assertIn(words, said)
        self.assertNotIn("apply it with uncheckedAgreed", said)

    def test_applying_says_so_of_a_confirmed_line_whose_step_is_gone(self):
        gone = dict(copy.deepcopy(CONFIRMED), verdict="gone", why="the step it is about works out no calculation any more")
        said = self.applying(Installation(draft=workflow(ready=False, gone=[gone])))["applied"]
        self.assertIn("works out no calculation any more", said)
        self.assertNotIn("The ways out", said, "nothing is moved too far there")

    def test_applying_goes_on_as_before_where_it_holds_or_cannot_be_told(self):
        for there in (Installation(draft=workflow(price())), Installation(), Installation(knows=False)):
            said = self.applying(there)
            self.assertTrue(said["applied"].startswith("not applied: Not ready to go live: 7 of the 7"))
            self.assertIn("apply it with uncheckedAgreed: true only if", said["applied"])
            self.assertEqual(["applied", "obligations"], list(said))

    def test_applying_does_not_promise_that_agreeing_is_enough(self):
        waiting = price(ready=False, why="how far agents may move it waits for a person to confirm it", line=dict(LINE, confirmed=None, verdict="holds"))
        self.assertIn("does not settle it", self.applying(Installation(draft=workflow(waiting)))["applied"])
        unread = Installation(refuses={("GET", "/api/changes/c1/reach"): server.Refused("The installation did not answer within 60 seconds.")})
        said = self.applying(unread)["applied"]
        self.assertIn("could not be read", said)
        self.assertIn("did not answer", said)

    def test_both_are_asked_for_at_once_and_only_until_the_user_agreed(self):
        both = threading.Barrier(2, timeout=5)

        def call(method, path, body=None, query=None, timeout=None):
            if not path.endswith(("/obligations", "/reach")):
                raise server.Refused("not there", 404, {})
            both.wait()
            return {"workflows": [self.OPEN] if path.endswith("/obligations") else [workflow(exceeded())]}
        with mock.patch.object(server, "call", side_effect=call), mock.patch.object(server, "who_holds", return_value="Ann"):
            self.assertIn("does not hold", server.apply_change({"id": "c1"})["applied"])
        there = Installation(draft=workflow(exceeded()))
        self.applying(there, uncheckedAgreed=True)
        self.assertEqual(["/api/changes/c1/apply"], there.sent, "the installation says itself what it refuses it for")
        self.assertFalse([asked for asked in there.asked if asked[1].endswith("/reach")])

    def test_a_refusal_names_the_line_and_the_ways_out(self):
        refused = server.Refused("Not accepted", 422, {"held": True, "whoMayOverride": ["Ann"], "heldBy": [
            {"workflow": "crate", "workflowName": "Quote crates", "scenarios": False, "situations": 0, "questions": 0, "data": [], "reach": ["Price of the crate"]}]})
        said = server.held_said(refused, "c1")
        for words in ("“Price of the crate”", "get_reach with changeId c1", "by a rule", "a real stop", "never do or suggest them", "no access token can"):
            self.assertIn(words, said)
        self.assertNotIn("run its scenarios", said)
        self.assertNotIn("a rule every case keeps", said)

    def test_a_run_that_passed_does_not_make_it_ready(self):
        with Installation(workflow(exceeded())).running():
            self.assertIn("no scenario shows or settles it", server.reach_after_run({"workflow": "crate"})["scenariosDoNotShow"])
        with Installation().running():
            self.assertEqual({}, server.reach_after_run({"workflow": "crate"}))

    def test_open_questions_say_what_answers_them(self):
        asked = [{"id": "crate/price/question:reachNotNamed:crate-quote", "effect": "held", "state": "open", "said": "Nobody has said how far"},
                 {"id": "crate/pick/question:choiceNotChecked:way", "effect": "held", "state": "open", "said": "The agent chooses"}]
        with mock.patch.object(server, "who_holds", return_value="Ann"):
            said = server.unchecked_said([{"workflow": "crate", "workflowName": "Quote crates", "questions": asked, "obligations": []}])
        self.assertIn("propose_reach", said)
        self.assertIn("checked by nothing", said)


def calculation(**mark):
    return {"name": "What a crate costs", "lines": [
        {"key": "weight", "name": "Weight", "given": True, "type": "number", "example": 10},
        dict({"key": "markup", "name": "Markup", "given": True, "type": "share", "example": 0.1}, **mark),
        {"key": "total", "name": "Total", "type": "money", "formula": "weight * 3 * (1 + markup)"}]}


def plan(**fields):
    return {"key": "crateQuote", "name": "Quote crates", "start": "look", "steps": [
        {"id": "look", "name": "Look the crate over", "block": "runAgent", "next": "price", "fields": {"agent": "crateLooker", "resultVariable": "read"}},
        {"id": "price", "name": "Work the price out", "block": "calculate", "next": "done", "fields": dict({
            "calculation": "crate-quote", "in.weight": "${read.claimed.weight}", "in.markup": "${read.claimed.markup}", "resultVariable": "cost"}, **fields)},
        {"id": "done", "end": True}]}


class Building(unittest.TestCase):
    def check(self, made, given, **known):
        return build_workflow.check(SCHEMA, made, dict({"agents": {"crateLooker"}, "claims": {"crateLooker": ["weight", "markup"]}, "calculations": {"crate-quote"},
                                                        "read": lambda what, key: given["lines"] if what == "calculation" else None}, **known))

    def left(self, *given, **known):
        return " ".join(x["what"] + " " + x["toDo"] for x in self.check(*given, **known).left)

    def test_a_number_an_agent_gives_with_no_mark_is_asked_about(self):
        said = self.left(plan(), calculation())
        self.assertIn("“Weight”, “Markup”", said)
        self.assertIn("taken as read", said)
        self.assertIn("ask the user which of them the agent judges", said)

    def test_a_judged_number_needs_a_line_until_there_is_one(self):
        self.assertIn("nobody has said how far that may move", self.left(plan(), calculation(judged=True)))
        self.assertNotIn("nobody has said how far", self.left(plan(), calculation(judged=True), reach={STEP}))

    def test_what_is_read_or_looked_at_by_a_person_is_not_asked_about(self):
        read = calculation(judged=False)
        read["lines"][0]["judged"] = False
        self.assertNotIn("an agent gives", self.left(plan(), read))
        self.assertNotIn("an agent gives", self.left(plan(check="person"), calculation()))

    def test_a_calculation_lists_what_nobody_marked(self):
        said = json.dumps(build_calculation.check(SCHEMA, calculation()).left, ensure_ascii=False)
        self.assertIn("“Weight”, “Markup”", said)
        said = json.dumps(build_calculation.check(SCHEMA, calculation(judged=True)).left, ensure_ascii=False)
        self.assertNotIn("Markup", said)
        wrong = calculation()
        wrong["lines"][2]["judged"] = True
        self.assertIn("worked out, so nobody judges it", json.dumps(build_calculation.check(SCHEMA, wrong).problems))
        self.assertIn("judged: true", build_calculation.calculation_yaml(calculation(judged=True)))

    def test_a_line_there_already_is_known_when_a_workflow_is_built_again(self):
        there = Installation()

        def call(method, path, *more, **named):
            return [{"key": "crate", "processKey": "crateQuote"}] if path == "/api/case-types" else there(method, path, *more, **named)
        with mock.patch.object(server, "call", side_effect=call):
            self.assertEqual({"reach": {STEP}}, server.reach_named(plan()))
            self.assertEqual({}, server.reach_named({"key": "crateQuote", "steps": []}))


class ASolution(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        self.solution = {"solution": "crates",
                         "agents": [{"key": "crateLooker", "name": "Crate looker", "instructions": "You look crates over.", "outcomes": ["READ"],
                                     "claims": {"values": ["weight", "markup"], "unconfirmed": "mark"}}],
                         "calculations": [{"key": "crate-quote", "file": "calculations/crate-quote.yaml"}],
                         "caseTypes": [{"key": "crate", "name": "Quote crates", "processKey": "crateQuote", "process": "workflows/crateQuote.bpmn20.xml",
                                        "startOn": ["crate.came"], "reach": "reach/crate.json"}]}
        self.write("calculations/crate-quote.yaml", build_calculation.calculation_yaml(calculation(judged=True)))
        self.write("workflows/crateQuote.bpmn20.xml", build_workflow.bpmn(SCHEMA, plan()))
        self.there = Installation(knows=True)

    def write(self, name, text):
        path = os.path.join(self.folder, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def test_its_reach_file_is_written_checked_and_proposed_not_confirmed(self):
        with mock.patch.object(server, "SCHEMA", schema_files.Schema()), self.there.running():
            written = server.write_reach({"workflow": "crate", "reach": [LINE], "folder": self.folder})
            self.assertEqual({"caseTypes": [{"key": "crate", "reach": "reach/crate.json"}]}, written["forSolutionYaml"])
            checked = server.check_solution({"folder": self.folder, "solution": self.solution})
            self.assertEqual([], checked["problems"])
            self.assertIn("proposed, not confirmed", json.dumps(checked["left"]))
            proposed = server.propose_solution({"folder": self.folder, "solution": self.solution, "note": "Crates"})
        self.assertEqual(["agent", "workflow", "workflow-reach"], [b["kind"] for b in self.there.sent])
        self.assertEqual({"reach": [LINE]}, self.there.sent[-1]["payload"])
        self.assertIn("how far agents may move the results of the workflow crate (not confirmed)", proposed["applyInThisOrder"])

    def test_a_reach_file_that_is_missing_or_wrong_stops_it(self):
        with mock.patch.object(server, "SCHEMA", schema_files.Schema()), self.there.running():
            self.assertIn("is not in", json.dumps(server.check_solution({"folder": self.folder, "solution": self.solution})["problems"]))
            self.write("reach/crate.json", json.dumps({"reach": [dict(LINE, results=["weight"])]}))
            self.assertIn("is given to the calculation", json.dumps(server.check_solution({"folder": self.folder, "solution": self.solution})["problems"]))
            left = dict(self.solution, caseTypes=[{k: v for k, v in self.solution["caseTypes"][0].items() if k != "reach"}])
            self.assertIn("nobody has said how far", json.dumps(server.check_solution({"folder": self.folder, "solution": left})["left"]))


if __name__ == "__main__":
    unittest.main()
