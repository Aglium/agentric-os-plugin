"""What the owner says about a workflow's data, the five rules every case keeps, and an action asked for again: checked
offline, and shown as the installation gives them."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agentric_os_mcp as server  # noqa: E402
import build_data  # noqa: E402
import build_solution  # noqa: E402
import build_workflow  # noqa: E402
import schema_files  # noqa: E402

SCHEMA = schema_files.Schema(lambda: None)

WEIGHT = {"name": "Weight of the parcel", "answer": "required", "values": [{"step": "sendParcel/look", "values": ["weight"]}]}
NOTE = {"name": "Delivery note", "answer": "mayBeReplaced", "by": {"words": "a plain line that there is none", "value": "none given"},
        "values": [{"step": "sendParcel/look", "values": ["note"]}]}


class Lines(unittest.TestCase):

    def check(self, *lines, workflow=None):
        return build_data.check(SCHEMA, {"data": list(lines)}, workflow)

    def test_right_lines_can_be_proposed_and_are_not_confirmed(self):
        report = self.check(WEIGHT, NOTE)
        self.assertEqual(report.problems, [])
        self.assertEqual([l["where"] for l in report.left], ["data"])
        self.assertIn("no access token can confirm", report.left[0]["toDo"])

    def test_a_value_is_in_one_line_only(self):
        twice = dict(NOTE, values=[{"step": "sendParcel/look", "values": ["weight"]}])
        self.assertIn("a value is in one line only", self.check(WEIGHT, twice).problems[0]["what"])

    def test_names_are_told_apart(self):
        self.assertIn("same name", self.check(WEIGHT, dict(NOTE, name="weight of the parcel")).problems[0]["what"])

    def test_a_replacement_without_what_and_a_required_line_with_one_are_said_plainly(self):
        problems = self.check({k: v for k, v in NOTE.items() if k != "by"},
                              dict(WEIGHT, by={"words": "1"})).problems
        self.assertIn("does not say by what", problems[0]["what"])
        self.assertIn("leave by out", problems[1]["what"])
        self.assertEqual(len(problems), 2)

    def test_more_than_one_replacement_is_said_plainly(self):
        both = dict(NOTE, by={"words": "x", "value": 1, "leftOut": True})
        self.assertIn("say one of value, from and leftOut", self.check(both).problems[0]["what"])

    def test_a_line_without_an_answer_or_with_words_alone_is_left_for_the_owner(self):
        report = self.check({k: v for k, v in WEIGHT.items() if k != "answer"},
                            dict(NOTE, by={"words": "the rate of the day before"}))
        self.assertEqual(report.problems, [])
        said = " ".join(l["what"] for l in report.left)
        self.assertIn("undecided", said)
        self.assertIn("never shown to hold", said)
        self.assertIn("propose an answer", report.left[0]["toDo"])

    def test_a_step_of_another_workflow_is_worth_knowing(self):
        other = dict(NOTE, values=[{"step": "quote/rates", "values": ["rate"]}])
        self.assertIn("another workflow", self.check(WEIGHT, other, workflow="sendParcel").warnings[0]["what"])

    def test_an_answer_in_words(self):
        self.assertEqual(build_data.answer_said(NOTE), "something else may stand in its place, and the result says that it "
                                                       "is missing: by \"none given\" (a plain line that there is none)")
        self.assertIn("undecided", build_data.answer_said({"name": "x"}))


RULES = [{"rule": "notLost", "name": "No request is lost", "verdict": "holds"},
         {"rule": "oneAnswer", "name": "At most one answer to a request", "verdict": "does not apply"},
         {"rule": "toAsker", "name": "The answer goes to whoever asked", "verdict": "broken",
          "said": "“Send the reply” answered “555”, where the message came from “Leo”", "scenario": "A question"},
         {"rule": "confirmed", "name": "“Done” is said only after confirmation", "verdict": "not shown",
          "said": "no action went out"},
         {"rule": "approved", "name": "Nothing goes out without the approval it needs", "verdict": "holds"}]

VIEW = {"workflow": "sendParcel", "workflowName": "Send a parcel", "ready": False, "at": "2026-12-20T10:00:00Z",
        "said": "1 line is broken", "mayConfirm": False, "total": 2, "broken": 1, "holds": 1,
        "lines": [dict(NOTE, verdict="holds", digest="d1", confirmed={"name": "Delivery note", "by": "Ann"}),
                  dict(WEIGHT, verdict="broken", digest="d2", confirmed=None, answerSaid="required",
                       why="the case went on without “weight”, with 1 in its place",
                       shown=[{"name": "weight", "stepName": "Look at the parcel", "verdict": "broken", "said": "went on",
                               "scenario": "A parcel is sent"}])],
        "undecidedValues": [{"step": "sendParcel/look", "stepName": "Look at the parcel", "value": "size", "name": "size"},
                            {"step": "sendParcel/look", "stepName": "Look at the parcel", "value": "colour", "name": "colour"}],
        "rules": RULES}


class Shown(unittest.TestCase):

    def test_the_rules_lead_with_what_is_broken(self):
        said = server.rules_said(RULES)
        self.assertEqual(list(said), ["broken", "notShown", "holds", "doesNotApply"])
        self.assertEqual(said["broken"][0], {"rule": "The answer goes to whoever asked", "why": RULES[2]["said"],
                                             "scenario": "A question"})
        self.assertTrue(said["holds"].startswith("2 of 5"))
        self.assertIsNone(server.rules_said([]))

    def test_the_data_view_leads_with_broken_lines_and_groups_undecided_values(self):
        said = server.data_said(VIEW)
        self.assertEqual([l["name"] for l in said["lines"]], ["Weight of the parcel", "Delivery note"])
        self.assertEqual(said["lines"][0]["confirmed"], "no: a person confirms it in the Control Center")
        self.assertEqual(said["lines"][1]["confirmed"], "by Ann")
        self.assertEqual(said["lines"][0]["values"][0]["scenario"], "A parcel is sent")
        self.assertNotIn("values", said["lines"][1])
        self.assertEqual(said["undecidedValues"], [{"step": "Look at the parcel", "values": ["size", "colour"]}])
        self.assertIn("broken", said["rules"])

    UNSEEN = dict(VIEW, broken=0, notShown=1, cannotBeChecked=1, lines=[
        dict(NOTE, verdict="holds", checkable=True, confirmed=None, shown=[
            {"name": "note", "stepName": "Look at the parcel", "verdict": "holds", "checkable": True, "inPlace": "none given",
             "givenTo": ["Write the label"]}]),
        dict(WEIGHT, verdict="not shown", checkable=False, confirmed=None, why="the workflow uses no “mass” of that step", shown=[
            {"name": "mass", "stepName": "Look at the parcel", "verdict": "not shown", "checkable": False, "scenario": None,
             "inPlace": None, "givenTo": [], "usedValues": ["weight", "note"]}])])

    def test_a_line_that_cannot_be_checked_is_told_apart_with_the_names_to_use(self):
        said = server.data_said(self.UNSEEN)
        self.assertIn("1 of its lines cannot be checked", said["notReadyBecause"])
        first, second = said["lines"]
        self.assertEqual((first["verdict"], first["why"]), (server.CANNOT_BE_CHECKED, "the workflow uses no “mass” of that step"))
        self.assertIn("correct the line", first["toDo"])
        self.assertEqual(first["values"][0]["theWorkflowUses"], ["weight", "note"])
        self.assertNotIn("goesTo", first["values"][0])
        self.assertEqual((second["values"][0]["inItsPlace"], second["values"][0]["goesTo"]), ("none given", ["Write the label"]))
        self.assertEqual(said["counts"]["cannotBeChecked"], 1)

    def test_a_value_broken_by_the_drawing_needs_no_scenario(self):
        said = server.value_said({"name": "weight", "verdict": "broken", "said": "written by hand", "scenario": None,
                                  "checkable": True, "inPlace": "1", "givenTo": []})
        self.assertIn("drawn", said["shownBy"])
        self.assertIn("choose a way", said["goesTo"])

    def test_a_line_whose_value_comes_from_another_source_is_to_be_confirmed_again(self):
        moved = "“note” comes from “Look at the box”, not from “Look at the parcel”"
        said = server.data_said(dict(VIEW, lines=[dict(NOTE, moved=moved, confirmed=None)]))["lines"][0]
        self.assertEqual(said["movedToAnotherSource"], moved)
        self.assertIn("confirms it again", said["confirmed"])

    def test_a_value_that_comes_cut_or_is_not_compared_says_so_also_where_the_line_holds(self):
        one = {"name": "note", "stepName": "Look at the parcel", "verdict": "holds", "checkable": True}
        said = server.data_said(dict(VIEW, lines=[dict(NOTE, shown=[dict(one, lost="only its beginning gets there"),
                                                                    dict(one, notCompared="it is told in other words")])]))["lines"][0]
        self.assertEqual(said["values"][0]["lostOnTheWay"], "only its beginning gets there")
        self.assertEqual(said["values"][1]["notKnownWhetherWhole"], "it is told in other words")

    def test_a_run_says_once_what_it_could_not_follow_and_is_not_called_ready(self):
        unseen = [{"line": "Weight of the parcel", "step": "sendParcel/look", "value": "mass", "said": "it cannot be checked"}]
        run = server.scenario_run({"state": "done", "passed": True, "scenarios": 2, "results": [
            {"name": "a", "passed": True, "dataNotChecked": unseen}, {"name": "b", "passed": True, "dataNotChecked": unseen}]})
        self.assertIn("not ready", run["dataNotChecked"]["said"])
        self.assertEqual(run["dataNotChecked"]["values"][0]["line"], "Weight of the parcel")
        self.assertEqual(run["wentAsExpected"]["count"], 2)
        once = server.scenario_run({"state": "done", "passed": True, "scenarios": 1, "dataNotChecked": unseen, "results": [{"name": "a", "passed": True}]})
        self.assertEqual(once["dataNotChecked"], run["dataNotChecked"])
        self.assertIn("dataNotChecked", server.scenario_result({"name": "a", "dataNotChecked": unseen}))
        with mock.patch.object(server, "call", return_value=self.UNSEEN):
            said = server.after_run_said(None, server.data_brief({"workflow": "sendParcel"}))
        self.assertIn("lines that cannot be checked, which no scenario settles: “Weight of the parcel”", said["stillOpen"])

    def test_without_a_run_it_says_to_run_the_scenarios(self):
        said = server.data_said(dict(VIEW, at=None, rules=[]))
        self.assertIn("not run", said["run"])
        self.assertIn("Run the scenarios", said["rules"])

    def test_get_data_says_only_a_person_confirms_and_what_the_rules_cannot_see(self):
        with mock.patch.object(server, "call", return_value=VIEW) as call:
            said = server.get_data({"workflow": "sendParcel"})
        call.assert_called_once_with("GET", "/api/case-types/sendParcel/data")
        self.assertIn("an access token never can", said["confirming"])
        self.assertEqual(len(said["rulesCannotSee"]), 4)

    def test_lines_are_proposed_as_a_draft_and_never_confirmed(self):
        sent = []

        def call(method, path, body=None, **_):
            if method == "POST":
                sent.append((method, path, body))
            if path.endswith("/obligations"):
                return {"workflows": []}
            return {"id": "c1", "status": "DRAFT", "problems": []}
        with mock.patch.object(server, "call", side_effect=call):
            said = server.propose_data({"workflow": "sendParcel", "data": [WEIGHT], "note": "what the owner said"})
        self.assertEqual(sent[0][:2], ("POST", "/api/changes"))
        self.assertEqual(sent[0][2]["kind"], "workflow-data")
        self.assertEqual(sent[0][2]["payload"], {"data": [WEIGHT]})
        self.assertEqual(len(sent), 1)
        self.assertIn("never can", said["confirming"])

    def test_lines_with_problems_are_not_proposed(self):
        with mock.patch.object(server, "call") as call:
            said = server.propose_data({"workflow": "sendParcel", "data": [WEIGHT, WEIGHT], "note": "x"})
        call.assert_not_called()
        self.assertFalse(said["canBeProposed"])

    def test_no_tool_confirms_lines(self):
        names = [x["name"] for x in server.TOOLS]
        self.assertIn("get_data", names)
        self.assertFalse(any("confirm" in name for name in names))

    def test_a_run_says_what_it_showed_broken_first(self):
        brief = [{"workflow": "Send a parcel", "ready": False, "said": "1 line is broken", "linesBroken": ["Weight of the parcel"],
                  "rulesBroken": server.rules_said(RULES)["broken"]}]
        said = server.after_run_said({"workflow": "Send a parcel", "open": 0}, brief)
        self.assertEqual(list(said)[0], "broken")
        self.assertIn("“Weight of the parcel”", said["broken"])
        self.assertIn("breaks “The answer goes to whoever asked”", said["broken"])
        self.assertIn("Passing is not being ready", said["stillOpen"])
        self.assertEqual(server.after_run_said(None, None), {})

    def test_a_change_held_by_a_line_names_it_and_where_a_person_confirms(self):
        said = server.held_by_said([{"workflow": "sendParcel", "workflowName": "Send a parcel", "data": ["Weight of the parcel"]}], "c1")
        self.assertIn("“Weight of the parcel”", said)
        self.assertIn("get_data with changeId c1", said)
        said = server.held_by_said([{"workflow": "sendParcel", "workflowName": "Send a parcel", "data": []}], "c1")
        self.assertIn("a rule every case keeps", said)


class AskedAgain(unittest.TestCase):

    def test_what_went_out_before_is_said_first(self):
        approval = {"commandId": "x", "operation": "depot.van.book", "before": {
            "approvedBy": "bob", "approvedByName": "Bob", "changes": [{"name": "amount", "from": 1250, "to": 1150, "byName": "Ann",
                                                                         "reason": "a discount was left out"}],
            "went": [{"action": "a1", "was": "not known", "approvedByName": "Bob"}],
            "wentWords": "It went out before with “Amount” 1250, approved by Bob. It is not known whether it was done."}}
        said = server.approval_said(approval)
        self.assertEqual(list(said)[0], "asked before")
        self.assertTrue(said["asked before"].startswith("It went out before"))
        self.assertIn("“amount” 1250 → 1150, corrected by Ann (a discount was left out)", said["asked before"])
        self.assertIn("Bob had approved it as it was; it did not go out.", said["asked before"])
        self.assertEqual(said["before"], approval["before"])

    def test_one_read_again_is_not_said_corrected_and_one_with_nothing_before_is_left_as_it_is(self):
        said = server.approval_said({"before": {"changes": [{"name": "amount", "from": 1, "to": 2}]}})
        self.assertIn("as it is now", said["asked before"])
        self.assertNotIn("corrected", said["asked before"])
        self.assertEqual(server.approval_said({"commandId": "y"}), {"commandId": "y"})

    def test_the_files_that_go_are_said_in_words_and_what_is_wrong_with_them_first(self):
        report = {"id": "0b7c", "name": "Report.pdf", "contentType": "application/pdf", "size": 1572864, "there": True}
        said = server.approval_said({"commandId": "y", "files": {"list": [report], "speaksOfMore": False}})
        self.assertEqual("Report.pdf (1.5 MB)", said["files that go"])
        self.assertNotIn("look first", said)
        self.assertEqual(said["files"]["list"], [report])
        gone = server.approval_said({"commandId": "y", "files": {"list": [report, dict(report, name="Plan.pdf", there=False)], "speaksOfMore": True}})
        self.assertEqual("look first", list(gone)[0])
        self.assertIn("Plan.pdf is no longer in the case, so the action will be refused, not done without it", gone["look first"])
        self.assertIn("speaks of a file that does not go with it", gone["look first"])
        none = server.approval_said({"commandId": "y", "files": {"list": [], "speaksOfMore": False}})
        self.assertEqual("none", none["files that go"])
        text = "".join(t["description"] for t in server.TOOLS if t["name"] in ("list_approvals", "decide_approval"))
        for word in ("files that go", "look first", "files cannot be changed"):
            self.assertIn(word, text)

    def test_files_changed_since_are_said_by_name_and_size(self):
        def change(a, b):
            return server.approval_said({"before": {"changes": [{"name": "files", "from": a, "to": b}]}})["asked before"]
        one = [{"caseFile": True, "id": "0b7c", "name": "Report.pdf", "contentType": "application/pdf", "size": 2048}]
        other = [{"caseFile": True, "id": "9f1d", "name": "Plan.pdf", "contentType": "application/pdf", "size": 900}]
        self.assertIn("“files” Report.pdf (2 KB) → Plan.pdf (900 bytes)", change(one, other))
        self.assertNotIn("0b7c", change(one, other))
        self.assertIn("another file of the same name", change(one, [dict(one[0], id="77aa")]))
        self.assertIn("“files” none → Plan.pdf", change([], other))
        self.assertIn("“amounts” [1, 2] → []", server.approval_said({"before": {"changes": [{"name": "amounts", "from": [1, 2], "to": []}]}})["asked before"])

    def test_list_approvals_passes_each_on(self):
        with mock.patch.object(server, "call", return_value=[{"commandId": "y", "before": {"wentWords": "It was done already."}}]):
            said = server.list_approvals({})
        self.assertEqual(said[0]["asked before"], "It was done already.")


class InASolution(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.folder, "data"))
        self.addCleanup(shutil.rmtree, self.folder)

    def write(self, name, data):
        with open(os.path.join(self.folder, *name.split("/")), "w", encoding="utf-8") as f:
            f.write(json.dumps(data))

    def test_a_data_file_is_read_and_checked(self):
        self.write("data/sendParcel.json", {"data": [WEIGHT, dict(NOTE, values=WEIGHT["values"])]})
        report = build_workflow.Report()
        build_solution.check_data_file(SCHEMA, report, self.folder, {"key": "sendParcel", "data": "data/sendParcel.json"})
        self.assertTrue(any("one line only" in p["what"] for p in report.problems))
        self.assertEqual(build_solution.read_data(self.folder, "data/none.json")[0], None)

    def test_what_is_left_says_the_lines_are_not_confirmed_and_that_none_means_undecided(self):
        left = build_solution.what_is_left({"caseTypes": [{"key": "a", "data": "data/a.json"}, {"key": "b"}]})
        said = " ".join(l["what"] for l in left)
        self.assertIn("proposed, not confirmed", said)
        self.assertIn("every such value is undecided", said)
        self.assertTrue(any("arrive confirmed" in l["toDo"] for l in left))


if __name__ == "__main__":
    unittest.main()
