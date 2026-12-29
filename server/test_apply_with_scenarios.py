"""A draft made live together with the scenarios a person approves: what is shown, what is sent and what is refused."""
import os
import unittest
from unittest import mock

import agentric_os_mcp as server

PAID = {"name": "Paid", "situation": {"event": {"type": "order.paid"}}, "expect": {"ends": "done"}}
LATE = {"name": "Late", "situation": {"event": {"type": "order.late"}}, "expect": {"ends": "person"}}
WORDS = " Yes, I approve “Paid” and want it live "


class ApplyWithScenariosTest(unittest.TestCase):
    def setUp(self):
        self.asked, self.applies, self.live = [], None, False
        self.obliged, self.results, self.callers = None, [], []
        self.drafts = {"c1": {"id": "c1", "kind": "new-workflow", "target": "thanks", "status": "DRAFT", "after": {"name": "Thanks"}},
                       "s1": {"id": "s1", "kind": "workflow-scenarios", "target": "thanks", "status": "DRAFT",
                              "after": {"scenarios": [PAID, LATE]}}}
        self.told = {"workflows": [{"workflow": "thanks", "workflowName": "Thanks", "scenariosDraft": "s1", "state": "passed",
                                    "toApprove": [{"name": "Paid", "digest": "d-paid", "what": "new"},
                                                  {"name": "Late", "digest": "d-late", "what": "new"}]}]}
        for patched in (mock.patch.dict(server.SHOWN_ON_DRAFT, clear=True), mock.patch.dict(server.SHOWN_WORDING, clear=True),
                        mock.patch.dict(os.environ, {"AGENTRIC_OS_URL": "https://ops.example.com", "AGENTRIC_OS_TOKEN": "aos_test"}),
                        mock.patch.object(server, "call", side_effect=self.call)):
            patched.start()
            self.addCleanup(patched.stop)

    def call(self, method, path, body=None, query=None, timeout=None):
        self.asked.append((method, path, body))
        if method == "POST":
            if isinstance(self.applies, Exception):
                raise self.applies
            self.live = True
            self.drafts["c1"]["status"] = "APPLIED"
            return {"applied": ["c1", "s1"], "approved": list(body["approve"]), "warnings": ["Nothing checks the way “late”"]}
        if path.startswith("/api/changes/") and path.endswith("/scenarios"):
            return self.told
        if path.startswith("/api/changes/") and path.count("/") == 3:
            return dict(self.drafts[path.rsplit("/", 1)[1]])
        if path.endswith("/obligations") and self.obliged:
            return {"workflows": [self.obliged] + self.callers}
        if path == "/api/scenario-runs/r1/result":
            return next(one for one in self.results if one["name"] == query["name"])
        if path == "/api/case-types/thanks/scenarios" and self.live:
            return {"workflow": "thanks", "scenarios": [PAID, LATE],
                    "each": [{"name": "Paid", "approval": "approved"}, {"name": "Late", "approval": "not approved"}]}
        raise server.Refused("There is no workflow “thanks”", 404, {})

    def posted(self):
        return [(path, body) for method, path, body in self.asked if method == "POST"]

    def refusal(self, **asked):
        with self.assertRaises(server.Refused) as refused:
            server.apply_change(dict({"id": "c1", "approve": ["Paid"], "userWords": WORDS}, **asked))
        return str(refused.exception)

    def test_the_draft_shows_its_scenarios_in_full_and_goes_live_with_the_ones_approved(self):
        shown = server.get_scenarios({"changeId": "c1", "names": ["Paid", "Nobody"]})
        self.assertEqual(shown["scenarios"], [PAID])
        self.assertIn("“Nobody”", shown["notThere"])
        self.assertIn("apply_change", shown["toApprove"])
        said = server.apply_change({"id": "c1", "approve": ["Paid"], "userWords": WORDS})
        self.assertEqual(self.posted(), [("/api/changes/c1/scenarios/apply", {"approve": {"Paid": "d-paid"}, "userWords": WORDS.strip()})])
        self.assertEqual((said["status"], said["approved"], said["appliedTogether"]), ("APPLIED", ["Paid"], ["c1", "s1"]))
        self.assertEqual(said["tellTheUser"], ["Nothing checks the way “late”"])
        self.assertIn("“Late”", said["notApproved"])
        with self.assertRaises(server.Refused) as refused:
            server.get_scenarios({"changeId": "c1", "names": ["Late"]})
        self.assertIn("not a draft any more", str(refused.exception))

    def test_a_draft_of_scenarios_shows_its_own(self):
        self.told["workflows"][0].pop("scenariosDraft")
        self.assertEqual(server.get_scenarios({"changeId": "s1", "names": ["Late"]})["scenarios"], [LATE])
        self.assertEqual(server.SHOWN_ON_DRAFT, {"s1": {"Late": {"digest": "d-late", "checks": True}}})

    def open_places(self, **counts):
        self.told["workflows"][0]["lastRun"] = {"id": "r1", "state": "done", "passed": True}
        self.results = [{"name": "Paid", "passed": True, "covers": ["thanks/paid"]}, {"name": "Late", "passed": True, "covers": ["thanks/late"]}]
        self.obliged = {"workflow": "thanks", "workflowName": "Thanks", "counts": dict({"holding": 2, "open": 2, "checked": 0}, **counts),
                        "obligations": [{"id": "thanks/paid", "said": "The way “paid”", "state": "not checked"},
                                        {"id": "thanks/late", "said": "The way “late”", "state": "not checked"}]}

    def test_what_stays_open_is_said_before_the_person_answers_and_again_before_applying(self):
        self.open_places(noticed=1)
        shown = server.get_scenarios({"changeId": "c1", "names": ["Paid"]})
        self.assertIn("1 of the 2 situations", shown["stillOpen"])
        self.assertIn("not which", shown["notShown"])
        self.assertIn("“Late”", shown["alsoLiveNotApproved"])
        asked = {"id": "c1", "approve": ["Paid"], "userWords": WORDS}
        said = server.apply_change(asked)
        self.assertTrue(said["applied"].startswith("not applied, and nothing approved"))
        self.assertEqual([o["id"] for o in said["obligations"][0]["notChecked"]], ["thanks/late"])
        self.assertEqual(self.posted(), [])
        said = server.apply_change(dict(asked, uncheckedAgreed=True))
        self.assertEqual(said["status"], "APPLIED")
        self.assertIn("1 of the 2 situations", said["notChecked"])
        self.assertIn("not which", said["appliedIsNotProven"][0])

    def test_scenarios_that_settle_everything_need_no_other_word(self):
        self.open_places()
        shown = server.get_scenarios({"changeId": "c1", "names": ["Paid", "Late"]})
        self.assertNotIn("stillOpen", shown)
        self.assertNotIn("alsoLiveNotApproved", shown)
        self.assertEqual(server.apply_change({"id": "c1", "approve": ["Paid", "Late"], "userWords": WORDS})["status"], "APPLIED")

    def test_what_is_open_in_a_workflow_that_runs_it_stays_open_whatever_its_scenarios_are_called(self):
        self.open_places()
        # the scenario of the same name, passed there too, is not the one approved; nor does a missing run silence it
        self.callers = [{"workflow": "orders", "workflowName": "Orders", "counts": {"holding": 1, "open": 1},
                         "obligations": [{"id": "thanks/paid", "said": "The way “paid”", "state": "not checked"}]}]
        for run in ({"id": "r1"}, None):
            self.told["workflows"] = self.told["workflows"][:1] + [{"workflow": "orders", "lastRun": run}]
            shown = server.get_scenarios({"changeId": "c1", "names": ["Paid", "Late"]})
            self.assertIn("“Orders”", shown["stillOpen"])
            self.assertNotIn("“Thanks”", shown["stillOpen"])
            said = server.apply_change({"id": "c1", "approve": ["Paid", "Late"], "userWords": WORDS})
            self.assertTrue(said["applied"].startswith("not applied, and nothing approved"))
        self.told["workflows"][0].pop("lastRun")
        self.assertIn("“Orders”", server.get_scenarios({"changeId": "c1", "names": ["Paid"]})["stillOpen"])
        self.assertEqual(self.posted(), [])

    def test_one_that_failed_or_does_not_say_how_the_case_ends_settles_nothing(self):
        self.open_places()
        self.results[0]["passed"] = False
        self.drafts["s1"]["after"]["scenarios"] = [PAID, dict(LATE, expect={"words": []})]
        shown = server.get_scenarios({"changeId": "c1", "names": ["Paid", "Late"]})
        self.assertIn("2 of the 2 situations", shown["stillOpen"])

    def test_taking_scenarios_away_and_going_live_are_said(self):
        self.told["workflows"][0].update(goesLive=True, criteria={"added": ["Paid"], "reworded": [], "removed": ["Old"]})
        shown = server.get_scenarios({"changeId": "c1", "names": ["Paid"]})
        self.assertIn("“Old”", shown["takenAway"])
        self.assertIn("sent for real", shown["goesLive"])

    def test_why_scenarios_cannot_be_shown_with_a_draft_is_said_as_it_is(self):
        self.told = {"workflows": [], "unknown": "The agent “writer” is gone"}
        for draft, words in (({}, "“writer” is gone"), ({"tenantId": "t1"}, "one tenant's own version"), ({}, "nothing its scenarios are tried on")):
            self.drafts["c1"].update(draft)
            with self.assertRaises(server.Refused) as refused:
                server.get_scenarios({"changeId": "c1", "names": ["Paid"]})
            self.assertIn(words, str(refused.exception))
            self.told.pop("unknown", None)
            if draft:
                self.drafts["c1"].pop("tenantId")

    def test_only_a_draft_that_can_take_an_approval_is_told_of_it(self):
        self.open_places()
        self.assertIn("`approve`", server.apply_change({"id": "c1"})["applied"])
        self.drafts["c1"]["kind"] = "rules"
        self.assertNotIn("`approve`", server.apply_change({"id": "c1"})["applied"])

    def test_a_broken_draft_a_new_wording_and_no_answer_each_say_what_to_do(self):
        for refused, words, never in ((server.Refused("Not accepted, what is wrong: There is no agent “writer”", 422, {}), "update_change", "anyway"),
                                      (server.Refused("Refused (400): worded otherwise since", 400, {}), "show them to the user", "anyway"),
                                      (server.Refused("The installation did not answer within 60 seconds."), "get_change", "Nothing was applied")):
            server.get_scenarios({"changeId": "c1", "names": ["Paid"]})
            self.applies = refused
            said = self.refusal()
            self.assertIn(words, said)
            self.assertNotIn(never, said)
            self.assertNotIn("(400)", said)

    def test_a_draft_of_something_else_shows_none(self):
        self.drafts["c1"]["kind"] = "rules"
        with self.assertRaises(server.Refused):
            server.get_scenarios({"changeId": "c1", "names": ["Paid"]})
        self.assertEqual(server.SHOWN_ON_DRAFT, {})

    def test_nothing_is_sent_for_a_scenario_not_shown_or_without_the_persons_words(self):
        self.assertIn("not read in full here", self.refusal())
        server.get_scenarios({"changeId": "c1"})
        self.assertIn("not read in full here", self.refusal())
        server.get_scenarios({"changeId": "c1", "names": ["Late"]})
        self.assertIn("not read in full here", self.refusal())
        server.get_scenarios({"changeId": "c1", "names": ["Paid"]})
        for words in (None, "", "  ", True):
            self.assertIn("user's own words", self.refusal(userWords=words))
        self.assertIn("by name", self.refusal(approve=[]))
        self.assertIn("by name", self.refusal(approve="Paid"))
        self.assertIn("Only a person", self.refusal(despite="we agreed"))
        self.assertIn("askAgain", self.refusal(askAgain=True))
        self.assertEqual(self.posted(), [])

    def test_the_wording_shown_is_what_is_approved_not_the_one_since(self):
        server.get_scenarios({"changeId": "c1", "names": ["Paid"]})
        self.told["workflows"][0]["toApprove"][0]["digest"] = "d-reworded"
        server.apply_change({"id": "c1", "approve": ["Paid"], "userWords": WORDS})
        self.assertEqual(self.posted()[0][1]["approve"], {"Paid": "d-paid"})

    def test_what_holds_the_draft_is_said_and_nothing_counts_as_approved(self):
        server.get_scenarios({"changeId": "c1", "names": ["Paid"]})
        self.applies = server.Refused("Held: “Paid” was not run on it", 422, {"held": True, "mayOverride": False})
        said = self.refusal(uncheckedAgreed=True)
        self.assertIn("Nothing was applied and nothing approved", said)
        self.assertIn("It stays a draft", said)

    def test_an_access_that_may_not_approve_gets_the_link_to_the_draft(self):
        server.get_scenarios({"changeId": "c1", "names": ["Paid"]})
        self.applies = server.Refused("this access may not approve scenarios", 403, {"approveAt": "/workflows/thanks?approve=Paid"})
        said = self.refusal()
        self.assertIn("https://ops.example.com/changes/c1", said)
        self.assertNotIn("/workflows/thanks", said)

    def test_scenarios_of_a_workflow_not_live_yet_are_said_to_go_live_with_it(self):
        self.drafts["s1"]["problems"] = ["There is no workflow thanks"]
        self.assertIn("same step as the draft of the workflow", server.change(self.drafts["s1"])["canBeApplied"])
        self.drafts["s1"]["problems"].append("Two scenarios are called “Paid”")
        self.assertIn("fix the problems first", server.change(self.drafts["s1"])["canBeApplied"])

    def test_approving_on_a_workflow_that_is_still_a_draft_says_the_way(self):
        with self.assertRaises(server.Refused) as refused:
            server.approve_scenarios({"workflow": "thanks", "approve": ["Paid"], "userWords": WORDS})
        self.assertIn("apply_change with `approve`", str(refused.exception))
        self.assertEqual(self.posted(), [])


if __name__ == "__main__":
    unittest.main()
