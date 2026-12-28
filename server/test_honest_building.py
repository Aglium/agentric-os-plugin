"""Checks that what the plugin builds hides no missing value and takes no unanswered action for one not done, and that
nothing is called ready while something is open.

Standard library only, like the server: python3 -m unittest discover -s server -v
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agentric_os_mcp as server  # noqa: E402
import build_calculation  # noqa: E402
import build_connection  # noqa: E402
import build_scenarios  # noqa: E402
import build_solution  # noqa: E402
import build_workflow  # noqa: E402
import drawing  # noqa: E402
import schema_files  # noqa: E402
import unanswered  # noqa: E402
import yaml_out  # noqa: E402

SCHEMA = schema_files.Schema()

# what a parcel costs to send: its weight is read, the cost worked out, a van booked
CONNECTION = {
    "connector": "depot", "label": "The depot",
    "operations": [
        {"name": "parcel.get", "label": "Look at a parcel", "kind": "read", "arguments": {"id": "The parcel's number"},
         "result": {"id": "Its number", "weight": "Its weight"}},
        {"name": "van.book", "label": "Book a van", "kind": "command", "arguments": {"parcel": "The parcel's number", "cost": "What it costs"},
         "repeatable": False, "redo": "creates"}]}
KNOWN = {"connections": {"depot": {"parcel.get": "read", "van.book": "command"}},
         "operations": {"depot": build_connection.operations(CONNECTION)}, "calculations": {"cost"}}
COST = {"name": "What sending costs", "lines": [{"key": "weight", "name": "Weight", "given": True, "example": 2},
                                                {"key": "total", "name": "Cost", "formula": "weight * 3"}]}


def look(**more):
    return dict({"id": "look", "name": "Look at the parcel", "block": "callConnector", "next": "cost", "byHandMinutes": 1,
                 "fields": {"connector": "depot", "operation": "parcel.get", "arg.id": "${event.id}", "resultVariable": "parcel"}}, **more)


def cost(weight="${values.none(parcel.weight) ? 0 : parcel.weight}", **more):
    return dict({"id": "cost", "name": "Work out the cost", "block": "calculate", "next": "book",
                 "fields": {"calculation": "cost", "in.weight": weight, "resultVariable": "cost"}}, **more)


def book(**more):
    return dict({"id": "book", "name": "Book the van", "block": "callConnector", "next": "done",
                 "fields": {"connector": "depot", "operation": "van.book", "arg.parcel": "${event.id}", "arg.cost": "${cost.total}"}}, **more)


def person():
    return {"id": "person", "name": "Let a person look", "block": "escalate", "fields": {"reason": "Look whether the van is booked"}, "next": "done"}


def plan(*steps):
    return {"key": "sendParcel", "name": "Send a parcel", "start": steps[0]["id"], "steps": list(steps) + [{"id": "done", "end": True}]}


def check(*steps, **known):
    return build_workflow.check(SCHEMA, plan(*steps), dict(KNOWN, **known))


class HiddenReplacement(unittest.TestCase):
    def test_a_fixed_value_for_a_missing_one_is_a_problem_however_it_is_written(self):
        for written in ("${values.none(parcel.weight) ? 0 : parcel.weight}", "${values.any(parcel.weight) ? parcel.weight : 0}",
                        "${parcel.weight == null ? 0 : parcel.weight}", "${empty parcel.weight ? 0 : parcel.weight}",
                        "${parcel.weight + 0}"):
            report = check(look(), cost(written), book())
            found = [p for p in report.problems if p.get("waysOut")]
            self.assertEqual(1, len(found), (written, report.problems))
            self.assertEqual("steps[cost]", found[0]["where"])
            self.assertIn("weight", found[0]["what"])
            self.assertIn("0", found[0]["what"])
            self.assertEqual(3, len(found[0]["waysOut"]), "a branch, a person, or saying it in the result")
            self.assertIn("never write the reason for them", found[0]["ifMeant"])
            self.assertFalse(report.answer()["canBeProposed"])

    def test_a_value_given_as_it_is_hides_nothing(self):
        self.assertEqual([], check(look(), cost("${parcel.weight}"), book()).problems)

    def test_it_is_meant_only_with_the_persons_reason(self):
        meant = {"from": "look", "value": "weight", "with": 0, "why": "Letters have no weight, and cost nothing"}
        report = check(look(), cost(meantToReplace=[meant]), book())
        self.assertEqual([], report.problems)
        said = next(x for x in report.left if "The plan says it is meant" in x["what"])
        self.assertIn("Letters have no weight", said["what"])
        self.assertIn("an access token cannot", said["toDo"])
        for why in ("", "  ", None):
            report = check(look(), cost(meantToReplace=[dict(meant, why=why)]), book())
            self.assertIn("Never make one up", json.dumps(report.problems))
        report = check(look(), cost(meantToReplace=[dict(meant, **{"with": 5})]), book())
        self.assertTrue([p for p in report.problems if p.get("waysOut")], "another value in its place is another thing")
        report = check(look(), cost("${parcel.weight}", meantToReplace=[meant]), book(),
                       read=lambda what, key: COST["lines"] if what == "calculation" else None)
        self.assertIn("take it out", json.dumps(report.warnings))
        self.assertIn("is not a step of this workflow", json.dumps(
            check(look(), cost(meantToReplace=[dict(meant, **{"from": "nowhere"})]), book()).problems))

    def test_what_is_meant_is_kept_in_the_drawing_and_read_back(self):
        why = "Letters weigh -- say they -- nothing & cost \"0\""
        xml = build_workflow.bpmn(SCHEMA, plan(look(), cost(meantToReplace=[{"from": "look", "value": "weight", "with": 0, "why": why}]), book()))
        self.assertEqual({("cost", "look", "weight", "0"): why}, drawing.meant_in(xml))

    def test_what_is_not_known_here_is_said(self):
        decided = {"id": "decided", "name": "Decide", "block": "decide", "next": "done", "fields": {"rules": "away", "resultVariable": "answer"}}
        report = check(look(next="decided"), decided)
        self.assertIn("away", json.dumps([x for x in report.left if "are not known" in x["what"]]))


class NoAnswer(unittest.TestCase):
    def kinds(self, *steps):
        p = plan(*steps)
        model = drawing.Model(build_workflow.bpmn(SCHEMA, p))
        world = drawing.World({p["key"]: model}, kinds=KNOWN["connections"])
        return [(f["step"].id, f["kind"]) for f in unanswered.find(p["key"], model, world, KNOWN["operations"])]

    def booked(self, **on_error):
        return look(), cost("${parcel.weight}"), book(onError=on_error), person()

    def test_no_answer_is_not_the_same_as_not_done(self):
        self.assertEqual([("book", "noAnswerTakenForNotDone")], self.kinds(*self.booked(UNAVAILABLE="person")))
        self.assertEqual([], self.kinds(*self.booked(UNAVAILABLE="person", NOT_VERIFIED="person")))
        report = check(*self.booked(UNAVAILABLE="person"))
        self.assertEqual([], report.problems, "it is said before proposing, and stops nothing here")
        self.assertIn("may have been done all the same", json.dumps(report.left))

    def test_doing_again_what_may_have_been_done(self):
        self.assertEqual([("book", "unknownTakenForNotDone")], self.kinds(*self.booked(UNAVAILABLE="person", NOT_VERIFIED="book")))
        # a look in the same system comes first: that tells whether it was done
        self.assertEqual([], self.kinds(*self.booked(UNAVAILABLE="person", NOT_VERIFIED="look")))

    def test_told_as_not_done_before_anybody_looks(self):
        said = {"id": "said", "name": "Say it was not booked", "block": "conclude", "fields": {"outcome": "NOT_BOOKED", "reason": "Not booked"}, "next": "done"}
        steps = self.booked(UNAVAILABLE="said", NOT_VERIFIED="said") + (said,)
        self.assertEqual([("book", "unknownTakenForNotDone")], self.kinds(*steps))

    def test_any_error_does_not_cover_a_system_that_does_not_answer(self):
        steps = look(onError={"*": "cost"}), cost("${event.weight}"), book()
        self.assertEqual([("look", "unansweredStops")], self.kinds(*steps))
        report = check(*steps)
        self.assertIn("does not cover that", json.dumps(report.left))
        self.assertIn("catches any error but one", json.dumps(report.warnings))
        steps = look(onError={"*": "cost", "UNAVAILABLE": "cost"}), cost("${event.weight}"), book()
        self.assertEqual([], self.kinds(*steps))

    def test_an_action_nobody_answered_stopping_is_not_asked_about(self):
        self.assertEqual([], self.kinds(look(), cost("${parcel.weight}"), book()))


class WhatIsLeft(unittest.TestCase):
    def folder(self, *steps):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        for name, text in (("workflows/sendParcel.bpmn20.xml", build_workflow.bpmn(SCHEMA, plan(*steps))),
                           ("calculations/cost.yaml", build_calculation.calculation_yaml(COST))):
            os.makedirs(os.path.dirname(os.path.join(folder, name)), exist_ok=True)
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write(text)
        return folder

    SOLUTION = {"solution": "parcels", "calculations": [{"key": "cost", "file": "calculations/cost.yaml"}],
                "caseTypes": [{"key": "send-parcel", "name": "Send a parcel", "process": "workflows/sendParcel.bpmn20.xml",
                               "processKey": "sendParcel", "startOn": ["parcel.ready"], "shadow": True}]}

    def checked(self, *steps):
        with mock.patch.object(server, "call", side_effect=server.Refused("not reached", 503, {})), \
                mock.patch.object(server, "SCHEMA", SCHEMA):
            return server.check_solution({"folder": self.folder(*steps), "solution": copy.deepcopy(self.SOLUTION), "connections": [CONNECTION]})

    def test_a_solution_with_a_hidden_replacement_and_an_unanswered_action(self):
        said = self.checked(look(), cost(), book(onError={"UNAVAILABLE": "person"}), person())
        self.assertFalse(said["canBeProposed"])
        self.assertIn("It cannot be proposed yet: 1 thing to fix first", said["said"])
        self.assertEqual("caseTypes[send-parcel].steps[cost]", said["problems"][0]["where"])
        self.assertIn("may have been done all the same", json.dumps(said["left"]))

    def test_nothing_is_called_ready(self):
        said = self.checked(look(), cost("${parcel.weight}"), book())
        self.assertTrue(said["canBeProposed"], said["problems"])
        self.assertNotIn("ready", said)
        self.assertIn("That does not make it ready", said["said"])
        left = json.dumps(said["left"])
        for what in ("has no scenarios", "only in a live run", "not proposed with the solution", "has not been tried"):
            self.assertIn(what, left)
        self.assertTrue(all(x["toDo"] for x in said["left"]))
        self.assertEqual("said", list(said)[0], "how it stands comes first")

    def test_a_reason_written_in_the_drawing_is_read_from_the_file(self):
        meant = [{"from": "look", "value": "weight", "with": 0, "why": "Letters weigh nothing"}]
        said = self.checked(look(), cost(meantToReplace=meant), book())
        self.assertTrue(said["canBeProposed"], said["problems"])
        self.assertIn("Letters weigh nothing", json.dumps(said["left"]))

    def test_the_lines_of_the_calculation_are_read_from_the_folder(self):
        world = build_solution.world_of(self.folder(look(), cost(), book()), self.SOLUTION, KNOWN)
        self.assertEqual(COST["lines"], world.calculation("cost"))

    def test_a_draft_held_back_is_not_said_to_be_applicable(self):
        workflow = {"workflow": "w", "workflowName": "W", "obligations": [{"id": "w/look/missing:decision", "kind": "missing", "state": "not checked",
                                                                            "holds": True, "said": "a weight not being there"}],
                    "questions": [], "counts": {"notChecked": 1}}
        with mock.patch.object(server, "draft_obligations", return_value=([workflow], server.unchecked_said([workflow]), True)):
            draft = server.with_obligations({"id": "c1", "kind": "workflow", "status": "DRAFT", "canBeApplied": "yes; nothing is live until it is applied"})
        self.assertTrue(draft["canBeApplied"].startswith("not yet"), draft)
        self.assertIn("never write a scenario with the value missing", draft["notReady"])

    def test_a_draft_its_check_holds_back_is_not_said_to_be_applicable(self):
        draft = {"id": "c1", "kind": "connection", "status": "DRAFT", "problems": []}
        held = server.change(dict(draft, check={"state": "held", "said": "It did not pass a situation."}))["canBeApplied"]
        self.assertTrue(held.startswith("not yet") and held.endswith("It did not pass a situation."), held)
        self.assertTrue(server.change(dict(draft, check={"state": "to see", "said": None}))["canBeApplied"].startswith("not known"))
        # nothing checks it, or an installation from before `check`
        self.assertTrue(server.change(dict(draft, check=None))["canBeApplied"].startswith("yes"))
        self.assertTrue(server.change(draft)["canBeApplied"].startswith("yes"))

    def test_what_holds_nothing_back_and_is_not_shown_is_said(self):
        said = server.unsettled_said([{"workflowName": "W", "counts": {"noticed": 1, "cannotTell": 2}}])
        self.assertIn("at 1 place, the case says something is wrong", said)
        self.assertIn("at 2 places, no scenario can tell", said)
        self.assertIsNone(server.unsettled_said([{"workflowName": "W", "counts": {"checked": 3}}]))

    def test_a_run_that_passed_says_what_is_still_open(self):
        said = server.still_open_said([{"workflow": "W", "open": 3, "cannotTell": 1, "questions": {"open": 1}}])
        self.assertIn("Passing is not being ready: “W”: 3 not checked by approved scenarios, 1 open about how it is drawn, 1 the", said)
        self.assertIsNone(server.still_open_said({"open": 0, "questions": {"open": 0}}))

    def test_what_came_of_each_value_is_grouped_the_open_first(self):
        said = server.without_said([
            {"value": "weight", "state": "told", "said": "It stops"},
            {"value": "colour", "state": "changed", "open": True, "size": 0.1, "changes": [{"name": "total", "before": 6, "after": 5}]},
            {"value": "height", "state": "changed", "open": True, "size": 0.9}])
        self.assertEqual(["height", "colour"], [v["value"] for v in said[0]["shown"]])
        self.assertTrue(said[0]["open"])
        self.assertNotIn("open", [k for k, v in said[1].items() if v is True])


class ScenariosAndStandIn(unittest.TestCase):
    def scenario(self, status, **expect):
        return {"scenarios": [{"name": "The depot does not answer", "situation": {"event": {"type": "parcel.ready", "subjectId": "1"}},
                               "world": {"connections": [{"operation": status[0], "refused": {"status": status[1]}}]},
                               "expect": dict({"ends": "person"}, **expect)}]}

    def said(self, scenarios, known=KNOWN, of=None):
        report = build_scenarios.check(SCHEMA, scenarios, known, of)
        return " / ".join(p["what"] for p in report.problems)

    def test_only_an_action_that_may_end_so_is_not_confirmed(self):
        self.assertEqual("", self.said(self.scenario(("depot.van.book", "NOT_VERIFIED"))))
        self.assertIn("only reads", self.said(self.scenario(("depot.parcel.get", "NOT_VERIFIED"))))
        self.assertIn("counts as done", self.said(self.scenario(("depot.van.book", "NOT_VERIFIED"), neverDone=["depot.van.book"])))
        harmless = copy.deepcopy(KNOWN)
        del harmless["operations"]["depot"]["van.book"]["repeatable"]
        steps = look(), cost("${parcel.weight}"), book(), person()
        self.assertIn("never is here", self.said(self.scenario(("depot.van.book", "NOT_VERIFIED")), harmless, plan(*steps)))
        steps = look(), cost("${parcel.weight}"), book(onError={"UNAVAILABLE": "person", "NOT_VERIFIED": "person"}), person()
        self.assertEqual("", self.said(self.scenario(("depot.van.book", "NOT_VERIFIED")), harmless, plan(*steps)))

    def test_the_words_that_go_out_are_looked_at(self):
        words = self.scenario(("depot.parcel.get", "UNAVAILABLE"), words=[{"operation": "depot.van.book", "argument": "cost", "contains": ["6"]}])
        self.assertEqual("", self.said(words))
        words["scenarios"][0]["expect"] = {"words": [{"operation": "depot.van.book", "contains": ["Six"], "doesNotContain": ["six"]}]}
        self.assertIn("must not be", self.said(words))

    def test_undo_belongs_inside_redo(self):
        wrong = copy.deepcopy(CONNECTION)
        wrong["operations"][1]["undo"] = {"operation": "van.cancel"}
        self.assertIn("beside redo, where it is not read", json.dumps(build_connection.check(SCHEMA, wrong, None).problems))

    def test_an_action_that_changes_nothing_outside_sends_nothing(self):
        said = copy.deepcopy(CONNECTION)
        said["operations"][1]["changesOutside"] = False
        self.assertNotIn("changesOutside", json.dumps(build_connection.check(SCHEMA, said, None).problems))
        said["operations"][1]["redo"] = "sends"
        self.assertIn("take changesOutside: false away", json.dumps(build_connection.check(SCHEMA, said, None).problems))
        said["operations"][0]["changesOutside"] = False
        self.assertIn("so changesOutside says nothing for it", json.dumps(build_connection.check(SCHEMA, said, None).warnings))

    def test_an_action_says_which_of_its_arguments_takes_files(self):
        def problems(description):
            return json.dumps(build_connection.check(SCHEMA, description, None).problems, ensure_ascii=False)

        said = copy.deepcopy(CONNECTION)
        said["operations"][1]["takesFiles"] = {"files": {"mostMb": 10, "setting": "depot.files-mb"}}
        self.assertIn("takes files as “files”", problems(said))
        self.assertIn("the setting “depot.files-mb”", problems(said))
        said["operations"][1]["arguments"]["files"] = "Files of the case that go with it"
        said["optionalConfiguration"] = ["depot.files-mb"]
        self.assertNotIn("takesFiles", problems(said))
        said["operations"][0]["takesFiles"] = {"id": {}}
        self.assertIn("only looks something up, and only an action", problems(said))

    TAKES = {"connector": "archive", "label": "The archive", "configuration": ["archive.base-url"], "optionalConfiguration": ["archive.files-mb"],
             "operations": [{"name": "papers.add", "label": "Put papers with an order", "kind": "command", "redo": "creates", "takes": "3m",
                             "arguments": {"order": "The order's number", "files": "Files of the case that go there"},
                             "takesFiles": {"files": {"mostMb": 10, "setting": "archive.files-mb"}}}]}

    def example(self):
        """The route of the schema that reads each file by its path; the runner's own test runs the same one."""
        said = SCHEMA.file("connector-contract.json")["takesFiles"]["example"]
        return [json.loads(json.dumps(r)) for r in yaml_out.read(said)]

    def test_the_schemas_route_that_reads_files_passes_and_its_setting_counts_as_used(self):
        report = build_connection.check(SCHEMA, self.TAKES, self.example())
        self.assertEqual([], report.problems)
        self.assertNotIn("archive.files-mb", json.dumps(report.warnings))
        unused = copy.deepcopy(self.TAKES)
        unused["optionalConfiguration"].append("archive.region")
        self.assertIn("archive.region", json.dumps(build_connection.check(SCHEMA, unused, self.example()).warnings))

    def test_files_without_time_for_them_or_never_read_are_warned_of(self):
        said = copy.deepcopy(self.TAKES)
        del said["operations"][0]["takes"]
        self.assertIn("takes: 3m", json.dumps(build_connection.check(SCHEMA, said, self.example()).warnings))
        routes = json.loads(json.dumps(self.example()).replace(".files", ".papers").replace("/files", "/papers"))
        self.assertIn("no route reads “files”", json.dumps(build_connection.check(SCHEMA, self.TAKES, routes).warnings, ensure_ascii=False))
        self.assertNotIn("no route reads", json.dumps(build_connection.check(SCHEMA, self.TAKES, self.example()).warnings))

    def test_a_description_written_the_wrong_way_is_answered_in_words(self):
        for key, value in (("optionalConfiguration", "archive.files-mb"), ("configuration", "archive.base-url"), ("configuration", 5)):
            self.assertIn("has to be a list", json.dumps(build_connection.check(SCHEMA, dict(copy.deepcopy(self.TAKES), **{key: value}), None).problems), key)
        said = copy.deepcopy(self.TAKES)
        said["operations"][0]["arguments"] = 5
        self.assertTrue(build_connection.check(SCHEMA, said, None).problems)

    def test_files_are_not_said_in_the_stand_ins_request(self):
        def stand_in(**request):
            return {"operations": {"papers.add": {"arguments": {"order": "A-1", "files": [{"name": "Report.pdf"}]},
                                                  "request": dict({"method": "PUT", "path": "/orders/${arg.order}/files"}, **request), "answer": {"status": 200, "body": {}}}}}
        self.assertIn("looked for in what was sent", json.dumps(build_connection.check(SCHEMA, self.TAKES, self.example(), stand_in(query={"f": "${arg.files}"})).warnings))
        self.assertNotIn("looked for in what was sent", json.dumps(build_connection.check(SCHEMA, self.TAKES, self.example(), stand_in()).warnings))
        self.assertIn("never the files", json.dumps(build_connection.contract_set(SCHEMA, self.TAKES)))

    def test_the_contract_set_says_what_runs_for_events_and_one_time_actions(self):
        description = copy.deepcopy(CONNECTION)
        description["eventSources"] = [{"name": "parcels", "events": ["parcel.ready"]}]
        told = build_connection.contract_set(SCHEMA, description)
        self.assertNotIn("A command is repeated", json.dumps(told["operations"][1]), "it says a repeat is not harmless")
        events = told["operations"][2]
        self.assertEqual("parcels", events["events"])
        self.assertIn("An event arrives whole: parcel.ready", [u["said"] for u in events["unchecked"]])
        stand_in = {"events": {"parcels": {"ordinary": [{"gives": {"type": "parcel.ready"}}, {"gives": {"type": "parcel.ready"}}],
                                           "unsupported": [{"leftOut": "edits"}]}}}
        self.assertNotIn("unchecked", build_connection.contract_set(SCHEMA, description, stand_in)["operations"][2])
        self.assertIn("does not name under leavesOut", json.dumps(build_connection.check(SCHEMA, description, None, stand_in).problems))


class ReadingBack(unittest.TestCase):
    def test_what_is_written_reads_back(self):
        value = {"name": "Cost: a", "lines": [{"key": "weight", "example": 4.5, "note": "a\nb\n"}, {"groups": {"past": "given"}}],
                 "x": {}, "z": [], "n": None, "w": ["yes", "- a", "", "#b", "a #b"], "deep": [["a", ["b"]], {"k": [{"m": 1}]}]}
        self.assertEqual(value, yaml_out.read(yaml_out.dump(value)))
        self.assertEqual({"a": [1, {"b": "c d"}]}, yaml_out.read("a: [1, {b: c d}] # said"))

    def test_more_of_yaml_than_that_is_refused_not_guessed_at(self):
        for text in ("a: &x 1", "a: >\n  x", "a: *x", "a: [1", "a: !t 1"):
            with self.assertRaises(ValueError):
                yaml_out.read(text)


if __name__ == "__main__":
    unittest.main()
