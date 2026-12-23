"""Checks of where the server takes the installation's address and the access token from.

Standard library only, like the server: python3 -m unittest discover -s server -v
"""

import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agentric_os_mcp as server  # noqa: E402


class Settings(unittest.TestCase):
    """Each test has a home folder of its own and an environment that names nothing."""

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.file = os.path.join(home.name, ".config", "agentric-os", "config.json")
        clean = {k: v for k, v in os.environ.items() if not k.startswith("AGENTRIC_OS_")}
        clean.update(HOME=home.name, USERPROFILE=home.name)
        environment = mock.patch.dict(os.environ, clean, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def keep(self, kept, mode=0o600):
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        with open(self.file, "w", encoding="utf-8") as file:
            file.write(kept if isinstance(kept, str) else json.dumps(kept))
        os.chmod(self.file, mode)

    def refusal(self):
        with self.assertRaises(server.Refused) as refused:
            server.where_and_token()
        return str(refused.exception)

    def test_the_file_is_used_when_the_environment_says_nothing(self):
        self.keep({"url": "https://file.example.com/", "token": "aos_from_file"})
        self.assertEqual(server.where_and_token(), ("https://file.example.com", "aos_from_file"))

    def test_the_environment_comes_before_the_file(self):
        self.keep({"url": "https://file.example.com", "token": "aos_from_file"})
        os.environ["AGENTRIC_OS_URL"] = "https://env.example.com/"
        os.environ["AGENTRIC_OS_TOKEN"] = "aos_from_env"
        self.assertEqual(server.where_and_token(), ("https://env.example.com", "aos_from_env"))

    def test_each_value_is_taken_on_its_own(self):
        self.keep({"url": "https://file.example.com", "token": "aos_from_file"})
        os.environ["AGENTRIC_OS_URL"] = "https://env.example.com"
        self.assertEqual(server.where_and_token(), ("https://env.example.com", "aos_from_file"))

    def test_a_placeholder_nobody_filled_in_counts_as_not_set(self):
        self.keep({"url": "https://file.example.com", "token": "aos_from_file"})
        os.environ["AGENTRIC_OS_URL"] = "${user_config.url}"
        os.environ["AGENTRIC_OS_TOKEN"] = "${user_config.token}"
        self.assertEqual(server.where_and_token(), ("https://file.example.com", "aos_from_file"))

    def test_the_file_is_not_needed_when_the_environment_has_both(self):
        self.keep({"url": "https://file.example.com", "token": "aos_from_file"}, mode=0o644)
        os.environ["AGENTRIC_OS_URL"] = "https://env.example.com"
        os.environ["AGENTRIC_OS_TOKEN"] = "aos_from_env"
        self.assertEqual(server.where_and_token(), ("https://env.example.com", "aos_from_env"))

    @unittest.skipIf(os.name == "nt", "file rights are not told this way on Windows")
    def test_a_file_only_its_owner_can_read_is_used(self):
        self.keep({"url": "https://file.example.com", "token": "aos_from_file"}, mode=0o600)
        self.assertEqual(server.where_and_token()[1], "aos_from_file")

    @unittest.skipIf(os.name == "nt", "file rights are not told this way on Windows")
    def test_a_file_others_can_read_is_refused_and_says_what_to_do(self):
        self.keep({"url": "https://file.example.com", "token": "aos_from_file"}, mode=0o644)
        said = self.refusal()
        self.assertIn("other people on this computer can read it", said)
        self.assertIn("chmod 600", said)
        self.assertNotIn("aos_from_file", said)

    def test_nothing_set_says_what_is_missing_and_where_to_enter_it(self):
        said = self.refusal()
        self.assertIn("It is not known where the installation is", said)
        self.assertIn("/plugin configure agentric-os@agentric-os", said)
        self.assertIn("config.json", said)

    def test_an_address_without_a_token_asks_for_the_token(self):
        os.environ["AGENTRIC_OS_URL"] = "https://env.example.com"
        said = self.refusal()
        self.assertIn("There is no access token", said)
        self.assertIn("AI agent access", said)
        self.assertIn("/plugin configure agentric-os@agentric-os", said)

    def test_a_file_that_is_not_understood_says_how_it_should_read(self):
        self.keep("not json")
        self.assertIn("is not understood", self.refusal())
        self.keep(["a", "list"])
        self.assertIn("is not understood", self.refusal())

    def test_a_refusal_never_reads_like_a_crash(self):
        said = self.refusal()
        for word in ("Traceback", "KeyError", "Errno", "None"):
            self.assertNotIn(word, said)

    def test_a_tool_called_before_anything_is_set_answers_in_words(self):
        answer = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": "overview", "arguments": {}}})
        text = json.dumps(answer)
        self.assertIn("It is not known where the installation is", text)
        self.assertNotIn("Traceback", text)


class Exams(unittest.TestCase):
    """An exam is read with what matters first, and a tool asked without what it needs says so in words."""

    def test_an_exam_of_a_draft_leads_with_better_or_worse_and_what_it_cost(self):
        said = server.exam({"status": "done", "name": "Refund writer", "done": 7, "examples": 7, "spent": 0.21, "limit": 2.0,
                            "verdict": "worse", "before": {"right": 3, "of": 7}, "after": {"right": 2, "of": 7}, "worse": []})
        self.assertEqual(list(said)[:6], ["exam", "name", "examplesDone", "spent", "limit", "result"])
        self.assertEqual(said["result"], "worse: right in 2 of 7, it was 3")
        self.assertEqual(said["exam"], "finished")

    def test_an_exam_still_running_says_when_to_ask_again(self):
        said = server.exam({"status": "running", "done": 2, "examples": 7, "after": {"right": 0, "of": 0}})
        self.assertIn("ask again", said["exam"])
        self.assertEqual(said["examplesDone"], "2 of 7")
        self.assertEqual(said["result"], "not known yet: no example is finished")

    def test_an_exam_asked_to_stop_says_it_is_stopping(self):
        said = server.exam({"status": "running", "stopping": True, "done": 1, "examples": 7, "after": {"right": 1, "of": 1}})
        self.assertTrue(said["exam"].startswith("stopping after the example it is on"))

    def test_a_check_of_a_draft_says_how_each_side_came_out_and_what_it_is_worth(self):
        said = server.exam({"status": "done", "done": 8, "examples": 8, "verdict": "better", "before": {"right": 0, "of": 8}, "after": {"right": 5, "of": 8},
                            "beforeBy": {"right": 0, "partly": 3, "wrong": 2, "nothing": 3, "couldNot": 0},
                            "afterBy": {"right": 5, "partly": 1, "wrong": 1, "nothing": 1, "couldNot": 0},
                            "afterWorth": {"aiPerCase": 0.22, "minutesSaved": 60, "saved": None, "rateMissing": True},
                            "beforeWorth": {"aiPerCase": 0.19, "minutesSaved": None, "saved": None, "rateMissing": False}, "readLive": 2})
        self.assertEqual(said["cameOut"]["live"], "right 0, partly 3, wrong 2, did nothing 3, could not decide 0")
        self.assertTrue(said["cameOut"]["draft"].startswith("right 5"))
        self.assertIn("hour", said["worth"]["draft"]["saved"])
        self.assertIn("2 example(s)", said["readNow"])

    def test_run_exam_passes_the_cases_and_sources_chosen(self):
        with mock.patch.object(server, "call", return_value={"status": "running", "after": {}}) as called:
            server.run_exam({"changeId": "c1", "latest": 5, "sources": "live"})
        self.assertEqual(called.call_args.args, ("POST", "/api/changes/c1/exam", {"latest": 5, "sources": "live"}))

    def test_get_exam_without_a_draft_or_an_exam_says_what_it_needs(self):
        answer = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_exam", "arguments": {}}})
        text = json.dumps(answer)
        self.assertIn("Say which draft", text)
        self.assertNotIn("Traceback", text)


class ConnectionPrograms(unittest.TestCase):
    """Applying a change of a connection says what became of its program, so nobody has to go and look."""

    def answers(self, program):
        def call(method, path, body=None, query=None):
            if path.endswith("/apply"):
                return {"id": "c1", "kind": "connection", "target": "ops", "status": "APPLIED"}
            if path.endswith("/obligations"):
                return {"changeId": "c1", "workflows": []}
            if path.endswith("/reach"):
                return {"workflows": []}
            self.assertEqual(path, "/api/connectors/ops/program")
            return program
        with mock.patch.object(server, "call", side_effect=call):
            return server.apply_change({"id": "c1"})

    def test_a_program_started_again_says_the_change_works_now(self):
        self.assertIn("works now", self.answers({"ours": True, "state": "running", "changed": False})["program"])

    def test_a_stopped_program_says_a_person_starts_it(self):
        self.assertIn("a person starts it", self.answers({"ours": True, "state": "stopped", "changed": True})["program"])

    def test_a_program_that_did_not_come_up_says_the_change_is_made(self):
        said = self.answers({"ours": True, "state": "failed", "changed": False})["program"]
        self.assertIn("did not come up", said)
        self.assertIn("revert_change", said)

    def test_a_connection_that_serves_pages_says_where_they_are(self):
        program = {"ours": True, "state": "running", "changed": False, "served": {"path": "/connections/portal/", "port": 4703}}
        with mock.patch.dict(os.environ, {"AGENTRIC_OS_URL": "https://ops.example.com", "AGENTRIC_OS_TOKEN": "aos_" + "x" * 20}):
            answer = self.answers(program)
        self.assertEqual("Its pages and webhooks are at https://ops.example.com/connections/portal/.", answer["pagesAt"])
        self.assertNotIn("4703", json.dumps(answer))

    def test_pages_of_a_stopped_program_are_there_once_it_runs(self):
        program = {"ours": True, "state": "stopped", "changed": True, "served": {"path": "/connections/portal/", "port": None}}
        with mock.patch.dict(os.environ, {"AGENTRIC_OS_URL": "https://ops.example.com", "AGENTRIC_OS_TOKEN": "aos_" + "x" * 20}):
            self.assertIn("once its program runs", self.answers(program)["pagesAt"])

    def test_a_connection_that_serves_no_pages_says_nothing_of_them(self):
        self.assertNotIn("pagesAt", self.answers({"ours": True, "state": "running", "changed": False, "served": None}))

    def test_a_change_of_something_else_is_answered_as_before(self):
        with mock.patch.object(server, "call", return_value={"id": "c2", "kind": "text", "target": "t", "status": "APPLIED"}):
            self.assertNotIn("program", server.apply_change({"id": "c2"}))


RUN = {"id": "r1", "workflow": "orderThanks", "workflowName": "Thank a customer", "version": "v4", "state": "done",
       "passed": False, "scenarios": 2, "done": 2, "failed": 1, "spent": 0.04, "estimate": 0.05, "limit": 2.0,
       "said": "1 of 2 scenarios did not come out as expected", "runBy": "agent", "runAt": "2026-12-16T10:00:00Z",
       "results": [{"name": "A paid order is thanked for", "approved": True, "passed": True, "ends": "done",
                    "said": "came out as expected", "differences": [], "steps": [], "cost": 0.0},
                   {"steps": [{"kind": "action", "operation": "orders.order.cancel"}], "name": "An order not found",
                    "approved": True, "passed": False, "ends": "done", "said": "did not come out as expected",
                    "differences": ["Expected it to be handed to people but it closed by itself"], "cost": 0.04}]}


def started(run):
    return dict(run, state="running", done=0, passed=False, results=[], spent=0)


class Scenarios(unittest.TestCase):
    """Scenarios are run in the background and followed, read in the installation's words with what did not pass first
    and the cost said before, approved only by a person, and a change they hold back names who may apply it anyway."""

    def setUp(self):
        sleeping = mock.patch.object(server.time, "sleep")
        sleeping.start()
        self.addCleanup(sleeping.stop)

    def test_a_run_leads_with_its_words_and_the_scenarios_that_did_not_pass(self):
        said = server.scenario_run(copy.deepcopy(RUN))
        self.assertEqual(list(said)[:6], ["run", "passed", "workflow", "version", "spent", "cost"])
        self.assertEqual(said["run"], "1 of 2 scenarios did not come out as expected")
        self.assertIn("about $0.05", said["cost"])
        self.assertIn("stops at $2.00", said["cost"])
        self.assertEqual([r["name"] for r in said["notAsExpected"]], ["An order not found"])
        self.assertEqual(list(said["notAsExpected"][0])[:5], ["name", "passed", "approved", "said", "differences"])
        self.assertNotIn("steps", said["notAsExpected"][0])
        self.assertEqual(said["wentAsExpected"], {"count": 1, "approvedByAPerson": ["A paid order is thanked for"]})
        self.assertEqual(said["runBy"], "agent")

    def installation(self, answers, estimate=0.0, told=None, rights=None):
        """A stand-in installation: what it tells before a run (the estimate and more), the runs as they go (answers, in
        turn), who holds the rights of scenarios."""
        posted, gotten, self.queries = [], [], []

        def call(method, path, body=None, query=None, timeout=None):
            if path.endswith("/obligations"):
                return {"workflows": []}
            if path.endswith("/data"):
                return {"workflows": []} if path.startswith("/api/changes/") else {"workflow": "orderThanks", "ready": False,
                                                                                    "said": "Nothing is said about its data yet", "lines": [], "rules": []}
            if path.endswith("/reach"):
                return {"workflows": []} if path.startswith("/api/changes/") else {"workflow": "orderThanks", "ready": True, "calculations": []}
            if path == "/api/scenario-rights":
                if rights is None:
                    raise server.Refused("not there", 404, {})
                return rights
            if method == "GET" and path.endswith("/scenarios"):
                return dict({"estimate": estimate, "limit": 2.0, "workflows": [{"workflow": "orderThanks"}]}, **(told or {}))
            (posted if method == "POST" else gotten).append(path)
            self.queries.append(query)
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.posted, self.gotten = posted, gotten
        return mock.patch.object(server, "call", side_effect=call)

    def test_a_run_started_in_the_background_is_followed_to_its_end(self):
        with self.installation([started(RUN), started(RUN), copy.deepcopy(RUN)]):
            said = server.run_scenarios({"workflow": "orderThanks"})
        self.assertEqual(self.posted, ["/api/case-types/orderThanks/scenarios/run"])
        self.assertEqual(self.gotten[-1], "/api/scenario-runs/r1")
        self.assertEqual(said["state"], "done")
        self.assertFalse(said["passed"])
        self.assertNotIn("criteria", said)

    def test_a_run_that_costs_money_or_an_unknown_amount_waits_for_the_users_word(self):
        for estimate in (0.3, None):
            with self.installation([copy.deepcopy(RUN)], estimate=estimate):
                said = server.run_scenarios({"workflow": "orderThanks"})
            self.assertEqual(self.posted, [], estimate)
            self.assertTrue(said["run"].startswith("not started"))
            self.assertIn("costAgreed", said["run"])
        self.assertIn("not known beforehand", said["run"])
        with self.installation([copy.deepcopy(RUN)], estimate=0.3):
            said = server.run_scenarios({"workflow": "orderThanks", "costAgreed": True})
        self.assertEqual(self.posted, ["/api/case-types/orderThanks/scenarios/run"])

    def test_a_run_still_going_says_how_far_it_got_and_how_to_follow_it(self):
        with mock.patch.object(server, "FOLLOW_SECONDS", 0), self.installation([dict(started(RUN), done=1)]):
            said = server.run_scenarios({"workflow": "orderThanks"})
        self.assertIn("running: 1 of 2 scenarios done, 1 of them not as expected", said["run"])
        self.assertIn("get_scenario_run with id r1", said["run"])
        self.assertIn("stop_scenario_run", said["run"])

    def test_a_refusal_while_following_leaves_the_run_and_says_how_to_follow_it(self):
        with self.installation([started(RUN), server.Refused("The installation did not answer within 60 seconds.")]):
            said = server.run_scenarios({"workflow": "orderThanks"})
        self.assertEqual(said["state"], "running")
        self.assertEqual(said["id"], "r1")
        self.assertIn("did not answer", said["following"])
        self.assertIn("get_scenario_run with id r1", said["following"])

    def test_a_stopped_run_passes_nothing(self):
        with mock.patch.object(server, "call", return_value=dict(RUN, state="stopped", said="stopped at the limit")) as called:
            said = server.stop_scenario_run({"id": "r1"})
        self.assertEqual(called.call_args.args, ("POST", "/api/scenario-runs/r1/stop", {}))
        self.assertIn("passes nothing", said["run"])

    def test_a_run_on_a_draft_follows_each_workflow_and_says_how_the_criteria_change(self):
        answers = [{"changeId": "c1", "workflows": [started(RUN)], "passed": False, "spent": 0, "said": "started"},
                   copy.deepcopy(RUN)]
        told = {"workflows": [{"workflow": "orderThanks", "workflowName": "Thank a customer", "scenariosDraft": "s7",
                               "criteria": {"added": ["A refund"], "reworded": ["A paid order is thanked for"]},
                               "goesLive": True}]}
        with self.installation(answers, told=told):
            said = server.run_scenarios({"changeId": "c1"})
        self.assertEqual(self.posted, ["/api/changes/c1/scenarios/run"])
        self.assertFalse(said["passed"])
        self.assertTrue(said["run"].startswith("did not pass: Thank a customer"))
        self.assertEqual(said["workflows"][0]["notAsExpected"][0]["name"], "An order not found")
        criteria = " ".join(said["criteria"])
        self.assertIn("from Test run to Live", criteria)
        self.assertIn("(s7) waiting beside is run with it", criteria)
        self.assertIn("added “A refund”; reworded “A paid order is thanked for”", criteria)
        self.assertIn("only once it is applied and a person approves it", criteria)
        with self.installation([{"changeId": "c1", "workflows": []}]):
            self.assertIn("nothing to run", server.run_scenarios({"changeId": "c1"})["run"])

    def test_a_run_on_what_is_live_says_a_scenarios_draft_is_not_in_it(self):
        with self.installation([copy.deepcopy(RUN)], told={"scenariosDraft": "s7", "workflowName": "Thank a customer"}):
            said = server.run_scenarios({"workflow": "orderThanks"})
        self.assertIn("does not take it", said["criteria"][0])

    def test_a_tenants_own_version_is_run_for_that_tenant(self):
        with self.installation([copy.deepcopy(RUN)], told={"tenants": [{"tenantId": "t1", "estimate": 0}]}):
            server.run_scenarios({"workflow": "orderThanks", "tenantId": "t1"})
        self.assertEqual(self.queries[0], {"tenantId": "t1"})

    def test_the_installations_details_and_the_solutions_are_known_to_scenarios(self):
        def call(method, path, body=None, query=None):
            if path == "/api/settings":
                return [{"key": "fallbackRate", "value": "0.05"}, {"key": "region", "value": None}]
            raise server.Refused("not there", 404, {})
        with mock.patch.object(server, "call", side_effect=call):
            known = server.scenarios_known({"solution": {"settings": [{"key": "company.name"}]}})
        self.assertEqual(known["settings"], {"fallbackRate", "region", "company.name"})
        with mock.patch.object(server, "call", side_effect=server.Refused("not for this token", 403, {})):
            self.assertNotIn("settings", server.scenarios_known({}), "what cannot be read is not checked against")

    def test_the_refusals_connections_name_are_known_to_scenarios(self):
        signed_out = {"status": "REJECTED", "reason": "SIGNED_OUT", "when": "the account was signed out"}

        def call(method, path, body=None, query=None):
            if path == "/api/connectors":
                return [{"name": "orders", "manifest": {"operations": [
                    {"name": "order.get", "kind": "read", "refuses": [signed_out]}, {"name": "order.cancel"}]}}]
            if path in ("/api/agents", "/api/texts", "/api/decisions", "/api/calculation-sheets", "/api/settings"):
                return []
            raise server.Refused("not there", 404, {})
        mine = {"connector": "shop", "operations": [{"name": "cart.get", "kind": "read"}]}
        with mock.patch.object(server, "call", side_effect=call):
            known = server.scenarios_known({"connections": [mine]})
        self.assertEqual(known["refuses"], {"orders": {"order.get": [signed_out]}, "shop": {}})

    def test_the_reads_a_case_made_come_with_each_result(self):
        result = {"steps": [], "reads": [{"operation": "orders.order.get", "arguments": {"id": "7"}}], "name": "x",
                  "passed": True, "cost": 0, "actionsDone": []}
        said = server.scenario_result(result)
        self.assertEqual(list(said)[-1], "steps")
        self.assertEqual(said["reads"], result["reads"])

    def test_what_a_scenario_went_through_comes_with_it(self):
        said = server.scenario_result({"name": "x", "passed": True, "differences": [], "steps": [],
                                       "covers": ["orderThanks/done/end"], "facts": [{"kind": "outcome"}]})
        self.assertEqual(list(said)[:5], ["name", "passed", "differences", "covers", "steps"])

    def test_an_event_that_opened_no_case_says_why(self):
        said = server.scenario_result({"name": "x", "passed": True, "ends": "not opened",
                                       "said": "the workflow does not start on order.refunded"})
        self.assertEqual(said["said"], "the event opened no case, so nothing ran: the workflow does not start on order.refunded")

    def test_the_ways_taken_are_said_in_one_line_each(self):
        def way(n, to="check", workflow="p1"):
            return {"kind": "way", "workflow": workflow, "id": "f%d" % n, "name": "paid" if to == "cancel" else None,
                    "from": "start", "fromName": "Order paid", "to": to, "toName": to.capitalize()}
        steps = [{"kind": "step", "step": "start"}, way(1, "cancel"), {"kind": "step", "step": "cancel"},
                 {"kind": "action", "operation": "orders.order.cancel", "said": "recorded"}]
        said = server.scenario_result({"name": "x", "passed": True, "steps": steps})["steps"]
        self.assertEqual(said[1], {"way": "Order paid → Cancel (paid)"})
        self.assertEqual(said[3]["kind"], "action")
        said = server.steps_said([way(1), way(2, workflow="p2")])
        self.assertEqual(said[1], {"way": "p2: Order paid → Check"}, "the workflow is said when there are several")
        said = server.steps_said([way(1), way(2)])
        self.assertEqual(said, [{"way": "Order paid → Check", "times": 2}])
        many = []
        for n in range(60):
            many += [way(n, "a%d" % n), {"kind": "step", "step": "a%d" % n}]
        many.append({"kind": "agent", "agent": "x", "said": "done"})
        said = server.steps_said(many)
        ways = [e["way"] for e in said if "way" in e]
        self.assertEqual(len(ways), 2 * server.WAYS_SHOWN + 1)
        self.assertIn("… 20 more ways taken …", ways)
        self.assertEqual(said[-1]["kind"], "agent", "what the case met is kept")

    def test_a_scenario_that_could_not_be_run_is_said_to_fail(self):
        said = server.scenario_result({"name": "x", "passed": False, "ends": "not run", "said": "the spending limit was reached"})
        self.assertIn("could not be run fails", said["said"])

    def test_a_workflow_that_cannot_be_run_says_why_and_how_on(self):
        with self.installation([server.Refused("it has no scenarios", 409, {})]):
            with self.assertRaises(server.Refused) as refused:
                server.run_scenarios({"workflow": "orderThanks"})
        self.assertIn("it has no scenarios", str(refused.exception))
        self.assertIn("propose_scenarios", str(refused.exception))
        answer = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "run_scenarios", "arguments": {}}})
        self.assertIn("Say which draft", json.dumps(answer))

    def test_where_a_workflow_stands_is_said_with_its_approvals_and_cost(self):
        answer = {"workflow": "w", "state": "out of date", "scenarios": [{}, {}], "approved": 0,
                  "unchecked": "No scenario is approved: nothing checks a change of it", "estimate": None, "limit": 2.0,
                  "each": [{"name": "a", "approval": "not approved"}, {"name": "b", "approval": "not approved"}]}
        with mock.patch.object(server, "call", return_value=answer):
            said = server.get_scenarios({"workflow": "w"})
        self.assertEqual(list(said)[:3], ["workflow", "state", "said"])
        self.assertIn("run_scenarios", said["said"])
        self.assertIn("nothing checks", said["unchecked"])
        self.assertTrue(said["approved"].startswith("0 of 2"))
        self.assertIn("not known beforehand", said["run"])

    def test_what_a_run_on_a_draft_would_take_is_said_before(self):
        with mock.patch.object(server, "call", return_value={"workflows": [], "estimate": 0.3, "limit": 2}) as called:
            said = server.get_scenarios({"changeId": "c1"})
        self.assertEqual(called.call_args.args, ("GET", "/api/changes/c1/scenarios"))
        self.assertIn("about $0.30", said["run"])

    def test_one_run_is_read(self):
        with mock.patch.object(server, "call", return_value=copy.deepcopy(RUN)) as called:
            self.assertFalse(server.get_scenario_run({"id": "r1"})["passed"])
        self.assertEqual(called.call_args.args, ("GET", "/api/scenario-runs/r1"))

    def test_a_large_run_is_said_shortly_whatever_the_installation_sends(self):
        out = [{"operation": "files.compose", "arguments": {"figures": {"f%d" % n: "a figure" for n in range(500)}}}]
        results = [{"name": "Number %d" % n, "approved": n % 2 == 0, "passed": n != 3, "ends": "done", "said": "It ended",
                    "differences": [] if n != 3 else ["Expected done but it waits"], "cost": 0, "actionsDone": out,
                    "answers": out, "covers": ["w/s%d/way:x" % c for c in range(40)]} for n in range(116)]
        run = dict(RUN, state="running", scenarios=116, done=115, results=results, doing="“Number 0” is being tried again")
        with mock.patch.object(server, "call", return_value=run):
            said = server.get_scenario_run({"id": "r1"})
        self.assertLess(len(json.dumps(said)), 6000)
        self.assertEqual(said["doingNow"], "“Number 0” is being tried again")
        self.assertEqual(said["notAsExpected"][0]["differences"], ["Expected done but it waits"])
        self.assertEqual(said["wentAsExpected"]["count"], 115)
        self.assertNotIn("results", said)

    def test_scenarios_are_given_in_full_only_by_name(self):
        answer = {"workflow": "w", "state": "passed", "approved": 1, "scenarios": [{"name": "a", "world": {"x": 1}}, {"name": "b", "world": {}}],
                  "each": [{"name": "a", "digest": "d-a", "about": "One", "tried": {"runId": "r1"}}, {"name": "b", "digest": "d-b"}]}
        with mock.patch.dict(server.SHOWN_WORDING, clear=True), mock.patch.object(server, "call", return_value=answer) as called:
            said = server.get_scenarios({"workflow": "w"})
            self.assertEqual(called.call_args.kwargs, {"query": {"brief": "true"}})
            self.assertNotIn("scenarios", said)
            self.assertEqual(said["each"][0], {"name": "a", "about": "One"})
            self.assertIn("names", said["inFull"])
            self.assertEqual(server.SHOWN_WORDING["w"], {}, "a name is not the wording")
            said = server.get_scenarios({"workflow": "w", "names": ["a", "c"]})
            self.assertEqual(called.call_args.kwargs, {"query": {"brief": "true", "name": ["a", "c"]}})
            self.assertEqual(said["scenarios"], [{"name": "a", "world": {"x": 1}}])
            self.assertEqual(said["each"][0]["tried"], {"runId": "r1"})
            self.assertIn("“c”", said["notThere"])
            self.assertTrue(said["approved"].startswith("1 of 2"))
            self.assertEqual(server.SHOWN_WORDING["w"], {"a": "d-a"})

    def test_one_scenario_of_a_run_is_read_whole_on_its_own(self):
        whole = {"name": "An order not found", "passed": False, "differences": ["Expected done but it went to a person"],
                 "steps": [{"kind": "step", "step": "Look"}], "actionsDone": [], "reads": [], "cost": 0}
        with mock.patch.object(server, "call", return_value=whole) as called:
            said = server.get_scenario_result({"id": "r1", "name": "An order not found"})
        self.assertEqual(called.call_args.args, ("GET", "/api/scenario-runs/r1/result"))
        self.assertEqual(called.call_args.kwargs, {"query": {"name": "An order not found"}})
        self.assertEqual(list(said)[:3], ["name", "passed", "differences"])
        self.assertEqual(said["steps"], [{"kind": "step", "step": "Look"}])
        with mock.patch.object(server, "call", return_value=whole) as called:
            server.get_scenario_result({"id": "r1", "name": "x", "brief": True})
        self.assertEqual(called.call_args.kwargs, {"query": {"name": "x", "brief": "true"}})

    def test_following_a_run_never_waits_longer_than_it_follows(self):
        timeouts = []

        def call(method, path, body=None, query=None, timeout=None):
            if method == "GET" and path.startswith("/api/scenario-runs/"):
                timeouts.append(timeout)
                return copy.deepcopy(RUN)
            if path.endswith("/obligations"):
                return {"workflows": []}
            if method == "GET":
                return {"estimate": 0, "limit": 2.0}
            return started(RUN)
        with mock.patch.object(server, "call", side_effect=call):
            server.run_scenarios({"workflow": "orderThanks"})
        self.assertTrue(timeouts)
        self.assertTrue(all(t is not None and t <= server.FOLLOW_SECONDS + 10 for t in timeouts), timeouts)

    def test_scenarios_and_a_payload_are_given_as_a_file(self):
        scenarios = {"scenarios": [{"name": "Paid", "situation": {"event": {"type": "order.paid"}}, "expect": {"ends": "done"}}]}
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "scenarios.json")
        with open(path, "w", encoding="utf-8") as file:
            json.dump(scenarios, file)

        def call(method, path, body=None, query=None):
            if method == "POST":
                return {"id": "d1", "status": "DRAFT", "kind": body["kind"], "target": body["target"]}
            raise server.Refused("no installation")
        with mock.patch.object(server, "call", side_effect=call) as called, \
                mock.patch.object(server, "schema_said", side_effect=lambda x: x):
            said = server.propose_scenarios({"workflow": "orderThanks", "scenariosFile": path, "note": "criteria agreed"})
        self.assertEqual(said["draft"]["id"], "d1")
        posted = [c.args for c in called.call_args_list if c.args[0] == "POST"]
        self.assertEqual(posted[0][2]["payload"], scenarios)
        with self.assertRaises(server.Refused) as refused:
            server.propose_scenarios({"workflow": "orderThanks", "scenarios": scenarios, "scenariosFile": path, "note": "x"})
        self.assertIn("not both", str(refused.exception))
        with self.assertRaises(server.Refused) as refused:
            server.check_scenarios({})
        self.assertIn("scenariosFile", str(refused.exception))
        broken = os.path.join(folder, "broken.json")
        with open(broken, "w", encoding="utf-8") as file:
            file.write("{not json")
        with self.assertRaises(server.Refused) as refused:
            server.propose_scenarios({"workflow": "orderThanks", "scenariosFile": broken, "note": "x"})
        self.assertIn("does not hold the scenarios as JSON", str(refused.exception))
        payload = os.path.join(folder, "payload.json")
        with open(payload, "w", encoding="utf-8") as file:
            json.dump({"shadow": True}, file)
        with mock.patch.object(server, "call", return_value={"id": "c1", "status": "DRAFT"}) as called, \
                mock.patch.object(server, "with_obligations", side_effect=lambda x: x):
            server.propose_change({"kind": "workflow", "target": "w", "note": "why", "payloadFile": payload})
        self.assertEqual(called.call_args.args[2]["payload"], {"shadow": True})

    def test_approving_passes_on_the_persons_words_and_the_wording_they_were_shown(self):
        wording = {"a": "d-a", "b": "d-b"}

        def call(method, path, body=None, query=None):
            if method == "GET":
                return {"workflow": "w", "scenarios": [{"name": n} for n in wording],
                        "each": [{"name": n, "digest": d} for n, d in wording.items()]}
            return {"a": {"by": "Ann"}}
        asked = {"workflow": "w", "approve": ["a"], "userWords": " Yes, I approve “a” "}
        with mock.patch.dict(server.SHOWN_WORDING, clear=True), mock.patch.object(server, "call", side_effect=call) as called:
            for before in ({}, {"names": ["b"]}):
                server.get_scenarios(dict({"workflow": "w"}, **before))
                with self.assertRaises(server.Refused) as refused:
                    server.approve_scenarios(asked)
                self.assertIn("“a” was not read in full here", str(refused.exception))
            server.get_scenarios({"workflow": "w", "names": ["a"]})
            server.approve_scenarios(asked)
            self.assertEqual(called.call_args.args, ("POST", "/api/case-types/w/scenarios/approval",
                                                     {"approve": ["a"], "seen": {"a": "d-a"},
                                                      "userWords": "Yes, I approve “a”"}))
            server.get_scenarios({"workflow": "w", "names": ["a"]})
            wording["a"] = "d-a-reworded"
            server.approve_scenarios(asked)
            self.assertEqual(called.call_args.args[2]["seen"], {"a": "d-a"}, "the wording shown, not the one since")
            with self.assertRaises(server.Refused) as refused:
                server.approve_scenarios({"workflow": "w", "approve": ["c"], "userWords": "yes"})
        self.assertIn("no scenario called “c”", str(refused.exception))
        with self.assertRaises(server.Refused):
            server.approve_scenarios({"workflow": "w", "userWords": "yes"})

    def test_nothing_is_approved_without_the_persons_words(self):
        with mock.patch.object(server, "call") as called:
            for words in (None, "", "  ", True):
                with self.assertRaises(server.Refused) as refused:
                    server.approve_scenarios({"workflow": "w", "approve": ["a"], "userWords": words})
                self.assertIn("user's own words", str(refused.exception))
            said = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "approve_scenarios", "arguments": {"workflow": "w", "approve": ["a"]}}})
        self.assertTrue(said["isError"])
        self.assertIn("userWords", said["content"][0]["text"])
        called.assert_not_called()

    def test_a_token_that_may_not_approve_gets_the_link_for_the_person(self):
        rights = {"approve": {"role": "Approves scenarios", "people": ["Ann Lee"], "said": "Ann Lee"},
                  "applyDespite": {"role": "Applies changes despite scenarios", "people": [],
                                   "said": "anybody who sets the installation up"}}

        def refusal(answer, asked):
            refused_with = server.Refused("this access may not approve scenarios", 403, answer)
            with mock.patch.dict(os.environ, {"AGENTRIC_OS_URL": "https://ops.example.com/", "AGENTRIC_OS_TOKEN": "aos_test"}), \
                    mock.patch.dict(server.SHOWN_WORDING, {"w": {"a": "d-a"}}), \
                    self.installation([refused_with], rights=rights, told={"each": [{"name": "a", "digest": "d-a"}]}):
                with self.assertRaises(server.Refused) as refused:
                    server.approve_scenarios(dict({"workflow": "w", "userWords": "Yes, approve a"}, **asked))
            return str(refused.exception)
        said = refusal({"approveAt": "/workflows/w?approve=a%20b"}, {"approve": ["a"]})
        self.assertIn("Nothing was approved", said)
        self.assertIn(" https://ops.example.com/workflows/w?approve=a%20b;", said)
        self.assertIn("Ann Lee may", said)
        self.assertIn("An administrator of the installation may instead give this access the right", said)
        self.assertIn("The installation said: this access may not approve scenarios", said)
        for elsewhere in (None, "//evil.example.com/x", "https://evil.example.com/x", ".evil.example.com/x", "/\\evil.example.com"):
            said = refusal({"approveAt": elsewhere}, {"approve": ["a"]})
            self.assertNotIn("http", said)
            self.assertIn("in the Control Center on the workflow's scenarios; Ann Lee may", said)
        said = refusal({}, {"withdraw": ["a"], "reason": "the rule changed"})
        self.assertIn("only a person can take an approval back, in the Control Center", said)
        self.assertIn("anybody who sets the installation up may", said)
        self.assertNotIn("Nobody", said)
        said = refusal({}, {"approve": ["a"], "withdraw": ["b"], "reason": "the rule changed"})
        self.assertIn("send the approvals on their own", said)

    def test_taking_an_approval_back_needs_a_reason(self):
        with mock.patch.object(server, "call", return_value={}) as called:
            with self.assertRaises(server.Refused) as refused:
                server.approve_scenarios({"workflow": "w", "withdraw": ["a"]})
            self.assertIn("needs the reason", str(refused.exception))
            server.approve_scenarios({"workflow": "w", "withdraw": ["a"], "reason": " the rule changed "})
        self.assertEqual(called.call_args.args[2], {"withdraw": ["a"], "reason": "the rule changed"})

    def test_scenarios_are_proposed_as_a_draft_of_their_own_kind(self):
        scenarios = {"scenarios": [{"name": "Paid", "situation": {"event": {"type": "order.paid"}}, "expect": {"ends": "done"}}]}

        def call(method, path, body=None, query=None):
            if method == "POST":
                return {"id": "d1", "status": "DRAFT", "kind": body["kind"], "target": body["target"]}
            raise server.Refused("no installation")
        with mock.patch.object(server, "call", side_effect=call) as called, \
                mock.patch.object(server, "schema_said", side_effect=lambda x: x):
            said = server.propose_scenarios({"workflow": "orderThanks", "scenarios": scenarios, "note": "criteria agreed"})
        posted = [c.args for c in called.call_args_list if c.args[0] == "POST"]
        self.assertEqual(posted, [("POST", "/api/changes", {"kind": "workflow-scenarios", "target": "orderThanks",
                                                             "payload": scenarios, "note": "criteria agreed"})])
        self.assertEqual(said["draft"]["id"], "d1")
        with mock.patch.object(server, "call", side_effect=call) as called, \
                mock.patch.object(server, "schema_said", side_effect=lambda x: x):
            said = server.propose_scenarios({"workflow": "orderThanks", "scenarios": {"scenarios": []}, "note": "x"})
        self.assertFalse(said["canBeProposed"])
        self.assertFalse([c for c in called.call_args_list if c.args[0] == "POST"])

    def test_applying_despite_passes_the_reason_and_a_token_is_told_a_person_must(self):
        with mock.patch.object(server, "call", return_value={"id": "c1", "kind": "rules", "status": "APPLIED"}) as called:
            server.apply_change({"id": "c1", "despite": " the supplier is down until Monday "})
        self.assertEqual(called.call_args.args[2], {"askAgain": False, "despite": "the supplier is down until Monday"})
        rights = {"applyDespite": {"role": "Applies changes despite scenarios", "people": ["Ann Lee"], "said": "Ann Lee"}}
        with self.installation([server.Refused("only people may override", 403, {})], rights=rights):
            with self.assertRaises(server.Refused) as refused:
                server.apply_change({"id": "c1", "despite": "because"})
        said = str(refused.exception)
        self.assertIn("never an access token's", said)
        self.assertIn("Control Center", said)
        self.assertIn("Ann Lee may apply it anyway", said)
        with self.assertRaises(server.Refused) as refused:
            server.apply_change({"id": "c1", "despite": "  "})
        self.assertIn("needs the reason", str(refused.exception))

    def test_a_change_held_back_names_who_may_apply_it_anyway(self):
        held = server.Refused("Not accepted, what is wrong: “An order not found” has not passed on this version", 422,
                              {"held": True, "mayOverride": False, "whoMayOverride": ["Ann Lee", "Bo Chen"]})
        with self.installation([held]):
            with self.assertRaises(server.Refused) as refused:
                server.apply_change({"id": "c1"})
        said = str(refused.exception)
        self.assertIn("run_scenarios with changeId c1", said)
        self.assertIn("Ann Lee or Bo Chen may apply it anyway", said)
        self.assertIn("user's decision", said)
        # nobody given the role: anybody who sets the installation up may, never "nobody"
        everybody = {"applyDespite": {"role": "Applies changes despite scenarios", "people": [],
                                      "said": "anybody who sets the installation up"}}
        nobody_named = server.Refused("held", 422, {"held": True, "mayOverride": False, "whoMayOverride": []})
        with self.installation([nobody_named], rights=everybody):
            with self.assertRaises(server.Refused) as refused:
                server.apply_change({"id": "c1"})
        self.assertIn("Anybody who sets the installation up may apply it anyway", str(refused.exception))
        self.assertNotIn("Nobody", str(refused.exception))
        with self.installation([nobody_named]):
            with self.assertRaises(server.Refused) as refused:
                server.apply_change({"id": "c1"})
        self.assertIn("Only a person with the right may apply it anyway", str(refused.exception))
        kept = server.Refused("held", 422, {"held": True, "changeId": "d9", "whoMayOverride": ["Ann Lee"]})
        self.assertIn("run_scenarios with changeId d9", server.held_said(kept))
        held_by = server.Refused("held", 422, {"held": True, "whoMayOverride": ["Ann Lee"], "heldBy": [
            {"workflow": "orderThanks", "workflowName": "Thank a customer", "scenarios": False, "situations": 2, "questions": 1},
            {"workflow": "orderThanks", "workflowName": "Thank a customer", "tenantId": "t1", "scenarios": True,
             "situations": 0, "questions": 0}]})
        said = server.held_said(held_by, "c1")
        self.assertIn("Not ready to go live: “Thank a customer” is held back by 2 situations it is obliged to have "
                      "checked and no approved scenario checks and 1 question about how it is drawn still open", said)
        self.assertIn("change the drawing so they no longer arise", said)
        self.assertIn("“Thank a customer (the tenant t1's own)” is held back by its scenarios", said)
        self.assertIn("run_scenarios with changeId c1", said)
        self.assertEqual(1, said.count("run_scenarios"), "only the workflow its scenarios hold is sent to run them")

    def test_a_change_nothing_checks_goes_live_with_the_warning_told(self):
        warned = ["Nothing checks this change of the workflow “Thank a customer” before it goes live: it has no approved scenarios."]
        with mock.patch.object(server, "call", return_value={"id": "c1", "kind": "rules", "status": "APPLIED", "warnings": warned}):
            said = server.apply_change({"id": "c1"})
        self.assertEqual(list(said)[0], "tellTheUser")
        self.assertEqual(said["tellTheUser"], warned)


OBLIGATIONS = {
    "workflow": "orderThanks", "workflowName": "Thank a customer", "version": "v4",
    "said": "9 of the 11 situations it is obliged to have checked are not checked, such as: the order is gone",
    "counts": {"total": 13, "holding": 11, "checked": 1, "liveOnly": 1, "open": 9, "shown": 2, "verified": False,
               "said": "9 of the 11 situations it is obliged to have checked are not checked"},
    "obligations": [
        {"id": "orderThanks/read/refused", "step": "read", "stepName": "Read the order", "kind": "refused",
         "said": "the order is gone", "holds": True, "state": "not checked"},
        {"id": "orderThanks/approve/approval:declined", "step": "approve", "kind": "approval",
         "said": "the thanks are declined", "holds": True, "state": "not checked"},
        {"id": "orderThanks/done/end", "step": "done", "kind": "end", "said": "it ends", "holds": True, "state": "checked"},
        {"id": "orderThanks/read/unavailable", "step": "read", "kind": "unavailable", "said": "the shop is down",
         "holds": True, "state": "only live", "liveOnly": {"why": "only the real shop goes down", "by": "Ann Lee"}},
        {"id": "orderThanks/big/rules:row1", "kind": "rules", "said": "row 1", "holds": False, "state": "shown"},
        {"id": "orderThanks/ask/agentRead:helper:orders.order.get:unavailable", "step": "ask", "stepName": "Ask what to add",
         "kind": "agentRead", "said": "the shop does not answer the agent", "holds": True, "state": "not checked"},
        {"id": "orderThanks/ask/agentRead:helper:orders.order.get:refused", "step": "ask", "stepName": "Ask what to add",
         "kind": "agentRead", "said": "the shop refuses the agent", "holds": True, "state": "not checked"},
        {"id": "orderThanks/ask/agentRead:helper:orders.order.get:refused:SIGNED_OUT", "step": "ask",
         "stepName": "Ask what to add", "kind": "agentRead", "said": "the shop refuses the agent: the account was signed out",
         "holds": True, "state": "not checked"},
        {"id": "orderThanks/read/refused:REJECTED_SIGNED_OUT", "step": "read", "stepName": "Read the order",
         "kind": "refused", "said": "“Read the order” refused because the account was signed out, which nothing in the "
                                   "workflow catches, so the case stops", "holds": True, "state": "not checked"},
        {"id": "orderThanks/ask/agentAction:orders.order.cancel:declined", "step": "ask", "stepName": "Ask what to add",
         "kind": "agentAction", "said": "a cancel the agent asks is declined", "holds": True, "state": "not checked"},
        {"id": "orderThanks/ask/agentRead:checker:orders.customer.get:refused", "step": "ask", "kind": "agentRead",
         "agent": "checker", "operation": "orders.customer.get", "said": "the shop refuses the checker", "holds": True,
         "state": "not checked"},
        {"id": "orderThanks/sum/stopped:NOT_BALANCED", "step": "sum", "kind": "stopped", "said": "the sums do not balance",
         "holds": True, "state": "not checked"},
        {"id": "orderThanks/big/rules:row2", "kind": "rules", "said": "row 2", "holds": False, "state": "shown"}],
    "findings": [], "mayMark": False,
    "marksGone": [{"id": "orderThanks/old/end", "said": "the old ending", "why": "only the real post office returns it",
                   "by": "Ann Lee", "at": "2026-12-01T10:00:00Z"}]}


class Obligations(unittest.TestCase):
    """What a workflow is obliged to have checked leads with what is not checked; nothing is presented as ready, or
    applied, while a situation that holds a change back is not checked, unless the user still wants it after seeing them."""

    def installation(self, obligations=OBLIGATIONS, applied=None, rights=None, refused=None):
        self.posted = []

        def call(method, path, body=None, query=None):
            if path == "/api/scenario-rights":
                if rights is None:
                    raise server.Refused("not there", 404, {})
                return rights
            if path.endswith("/obligations"):
                if refused:
                    raise refused
                if path.startswith("/api/changes/"):
                    return {"changeId": "c1", "workflows": [obligations] if obligations else [], "mayMark": False}
                return obligations
            if method == "POST":
                self.posted.append((path, body))
                return applied or {"id": "c1", "kind": "workflow", "target": "orderThanks", "status": "DRAFT"}
            if path.endswith("/scenarios"):
                return {"workflows": [{"workflow": "orderThanks", "coverage": dict(OBLIGATIONS["counts"], openSaid=["the order is gone"])}],
                        "coverage": dict(OBLIGATIONS["counts"], openSaid=["the order is gone"])}
            raise server.Refused("not there", 404, {})
        return mock.patch.object(server, "call", side_effect=call)

    def test_what_is_not_checked_comes_first_and_what_is_only_shown_is_summed_up(self):
        rights = {"applyDespite": {"people": ["Ann Lee"], "said": "Ann Lee"}}
        with self.installation(rights=rights):
            said = server.get_obligations({"workflow": "orderThanks"})
        self.assertEqual(list(said)[:4], ["notReady", "workflow", "said", "notChecked"])
        self.assertIn("9 of the 11 situations the workflow “Thank a customer” is obliged to have checked are not checked", said["notReady"])
        self.assertIn("Ann Lee, in the Control Center, saying why", said["notReady"])
        self.assertIn("never by an access token", said["notReady"])
        self.assertEqual(said["said"], OBLIGATIONS["said"], "in the installation's own words")
        self.assertIn("(of them, 4 what 2 agents read by themselves, once for each agent and read; 1 what an agent does "
                      "by itself at a step)", said["notReady"])
        self.assertEqual([o["id"] for o in said["notChecked"]], ["orderThanks/read/refused", "orderThanks/approve/approval:declined",
                                                                 "orderThanks/read/refused:REJECTED_SIGNED_OUT",
                                                                 "orderThanks/sum/stopped:NOT_BALANCED"])
        self.assertIn("refused because the account was signed out", said["notChecked"][2]["said"], "in the installation's words")
        self.assertEqual(said["notCheckedOfAgents"], [
            {"agent": "helper", "said": "what the agent “helper” reads by itself, at any step that asks it", "situations": 3,
             "reads": {"orders.order.get": ["orderThanks/ask/agentRead:helper:orders.order.get:unavailable",
                                            "orderThanks/ask/agentRead:helper:orders.order.get:refused",
                                            "orderThanks/ask/agentRead:helper:orders.order.get:refused:SIGNED_OUT"]}},
            {"agent": "checker", "said": "what the agent “checker” reads by itself, at any step that asks it", "situations": 1,
             "reads": {"orders.customer.get": ["orderThanks/ask/agentRead:checker:orders.customer.get:refused"]}},
            {"step": "Ask what to add", "said": "what an agent does by itself at “Ask what to add”", "situations": 1,
             "actions": ["orderThanks/ask/agentAction:orders.order.cancel:declined"]}])
        self.assertEqual(said["marksGone"], ["“the old ending” was marked as one only a live run can show, because only "
                                             "the real post office returns it (Ann Lee); the workflow no longer has it, "
                                             "so the mark is gone"])
        self.assertEqual(said["notChecked"][0]["step"], "Read the order")
        self.assertEqual(said["onlyLive"][0]["why"], "only the real shop goes down")
        self.assertEqual(said["shownOnly"], "2 more are only shown and never hold a change back: rules 2")
        self.assertNotIn("obligations", said)
        with self.installation():
            said = server.get_obligations({"changeId": "c1"})
        self.assertIn("Not ready to go live", said["said"])
        self.assertEqual(said["workflows"][0]["workflow"], "Thank a customer")
        done = dict(OBLIGATIONS, counts=dict(OBLIGATIONS["counts"], open=0),
                    obligations=[o for o in OBLIGATIONS["obligations"] if o["state"] != "not checked"])
        with self.installation(obligations=done):
            self.assertNotIn("notReady", server.get_obligations({"workflow": "orderThanks"}))
        with self.assertRaises(server.Refused):
            server.get_obligations({})

    def test_a_draft_is_not_applied_while_situations_are_not_checked_unless_the_user_still_wants_it(self):
        applied = {"id": "c1", "kind": "workflow", "target": "orderThanks", "status": "APPLIED"}
        with self.installation(applied=applied):
            said = server.apply_change({"id": "c1"})
        self.assertEqual(self.posted, [], "nothing is applied")
        self.assertTrue(said["applied"].startswith("not applied: Not ready to go live: 9 of the 11 situations"))
        self.assertIn("uncheckedAgreed", said["applied"])
        self.assertEqual(len(said["obligations"][0]["notChecked"]), 4)
        self.assertEqual([a.get("agent") for a in said["obligations"][0]["notCheckedOfAgents"]], ["helper", "checker", None])
        with self.installation(applied=applied):
            said = server.apply_change({"id": "c1", "uncheckedAgreed": True})
        self.assertEqual([p for p, _ in self.posted], ["/api/changes/c1/apply"])
        self.assertIn("9 of the 11 situations", said["notChecked"])
        with self.installation(applied=applied, obligations=None):
            said = server.apply_change({"id": "c1"})
        self.assertEqual(said["status"], "APPLIED", "a draft that changes no workflow goes on as before")
        with self.installation(applied=applied, refused=server.Refused("not there", 404, {})):
            said = server.apply_change({"id": "c1"})
        self.assertEqual(said["status"], "APPLIED")
        self.assertIn("could not be read", said["obligations"])

    QUESTIONED = dict(OBLIGATIONS, counts=dict(OBLIGATIONS["counts"], open=0, questions={"total": 5, "open": 1,
                                                                                        "intended": 1, "shown": 2}),
                      obligations=[o for o in OBLIGATIONS["obligations"] if o["state"] != "not checked"],
                      questions=[
                          {"id": "orderThanks/read/question:refusalGoesOn:REJECTED", "step": "read",
                           "stepName": "Read the order", "kind": "refusalGoesOn", "effect": "held", "state": "open",
                           "about": ["orderThanks/read/caught:REJECTED"],
                           "said": "If the shop refuses “Read the order”, the case goes on to “Write the thanks”, "
                                   "exactly as if it had read it."},
                          {"id": "orderThanks/write/question:otherSystem:crm.customer", "step": "write",
                           "kind": "otherSystem", "effect": "refused", "state": "open",
                           "said": "“Write the thanks” puts in “customer” of the connection “crm”, and no step reads it"},
                          {"id": "orderThanks/big/question:unused:extra", "step": "big", "kind": "unused",
                           "effect": "held", "state": "as intended", "said": "“extra” is never used",
                           "intended": {"why": "kept for the report", "by": "Ann Lee"}},
                          {"id": "orderThanks/orderThanks/question:mostSpend", "kind": "mostSpend", "effect": "shown",
                           "step": "orderThanks", "stepName": "", "spend": {"most": 2.5, "currency": "USD"},
                           "state": "shown", "said": "One case can spend up to $2.50 on AI"},
                          {"id": "orderThanks/late/question:unlimitedWait", "kind": "unlimitedWait", "effect": "shown",
                           "state": "shown", "said": "Nothing limits how long a handover waits"}],
                      questionsGone=[{"id": "orderThanks/old/question:unused:x", "said": "“x” is never used",
                                      "why": "a log", "by": "Ann Lee"}])

    def test_questions_about_how_it_is_drawn_lead_with_what_refuses_and_what_holds(self):
        rights = {"applyDespite": {"people": ["Ann Lee"], "said": "Ann Lee"}}
        with self.installation(obligations=self.QUESTIONED, rights=rights):
            said = server.get_obligations({"workflow": "orderThanks"})
        self.assertEqual(list(said)[:6], ["notReady", "workflow", "said", "notChecked", "refusesPublishing", "questionsOpen"])
        self.assertIn("1 question about how the workflow “Thank a customer” is drawn is open, such as: If the shop "
                      "refuses “Read the order”", said["notReady"])
        self.assertIn("answered by changing the workflow so that it no longer arises", said["notReady"])
        self.assertIn("Ann Lee, in the Control Center, never an access token. A scenario does not answer it", said["notReady"])
        self.assertNotIn("Only a live run would show", said["notReady"], "no situation is left not checked")
        self.assertEqual(said["questionsOpen"][0]["situations"], ["orderThanks/read/caught:REJECTED"])
        self.assertEqual(said["questionsOpen"][0]["step"], "Read the order")
        self.assertIn("no step reads it", said["refusesPublishing"][0]["said"])
        self.assertEqual(said["questionsIntended"][0]["why"], "kept for the report")
        self.assertEqual(said["questionsShown"], ["One case can spend up to $2.50 on AI",
                                                  "Nothing limits how long a handover waits"])
        self.assertEqual(said["mostSpend"], "One case may spend up to $2.50 on AI")
        whole = server.questions_said({"questions": [dict(self.QUESTIONED["questions"][3], effect="held", state="open")]})
        self.assertNotIn("step", whole["questionsOpen"][0], "a question about the workflow as a whole names no step")
        self.assertIn("was said to be as intended, because a log (Ann Lee); the workflow no longer has that question",
                      said["questionsGone"][0])
        self.assertNotIn("questions", said)

    def test_a_draft_is_not_applied_while_a_question_is_open_unless_the_user_still_wants_it(self):
        applied = {"id": "c1", "kind": "workflow", "target": "orderThanks", "status": "APPLIED"}
        with self.installation(obligations=self.QUESTIONED, applied=applied):
            said = server.apply_change({"id": "c1"})
        self.assertEqual(self.posted, [], "nothing is applied")
        self.assertIn("1 question about how", said["applied"])
        self.assertIn("the questions open", said["applied"])
        with self.installation(obligations=self.QUESTIONED, applied=applied):
            said = server.apply_change({"id": "c1", "uncheckedAgreed": True})
        self.assertEqual([p for p, _ in self.posted], ["/api/changes/c1/apply"])
        self.assertIn("1 question about how", said["notChecked"])

    def test_the_installations_reading_of_a_drawing_is_said_in_groups(self):
        def asked(kind, effect, state):
            return {"id": "orderThanks/x/question:" + kind, "kind": kind, "effect": effect, "state": state}
        found = [{"error": True, "elementId": "write", "message": "“Write the thanks” puts in “customer” of “crm”",
                  "question": asked("otherSystem", "refused", "open")},
                 {"error": False, "elementId": "read", "message": "If the shop refuses “Read the order”, the case goes on",
                  "question": asked("refusalGoesOn", "held", "open")},
                 {"error": False, "elementId": "big", "message": "“extra” is never used",
                  "question": asked("unused", "held", "as intended")},
                 {"error": False, "elementId": "orderThanks", "message": "One case can spend up to $2.50 on AI",
                  "question": asked("mostSpend", "shown", "shown")},
                 {"error": False, "elementId": "ask", "message": "has no limit", "question": None}]
        def call(method, path, body=None, query=None):
            if path == "/api/scenario-rights":
                return {"applyDespite": {"people": ["Ann Lee"], "said": "Ann Lee"}}
            return found
        with mock.patch.object(server, "call", side_effect=call):
            said = server.check_workflow({"processKey": "orderThanks", "bpmnXml": "<definitions/>"})
        self.assertIn("Ann Lee says it is as intended in the Control Center", said["said"])
        self.assertFalse(said["canBePublished"])
        self.assertIn("Publishing it is refused: 1 thing cannot work as drawn", said["said"])
        self.assertIn("1 question about how it is drawn is open: while open, it holds a change of it back", said["said"])
        self.assertIn("1 a person said is as intended. 1 is only shown", said["said"])
        self.assertNotIn("get_obligations", said["said"])
        self.assertEqual(said["refusesPublishing"], [{"said": found[0]["message"], "step": "write"}])
        self.assertEqual([q["step"] for q in said["questionsOpen"]], ["read"])
        self.assertEqual([q["step"] for q in said["questionsIntended"]], ["big"])
        self.assertEqual([q["said"] for q in said["questionsShown"]], ["One case can spend up to $2.50 on AI"])
        self.assertEqual([w["step"] for w in said["warnings"]], ["ask"])
        with mock.patch.object(server, "call", return_value=[]):
            said = server.check_workflow({"processKey": "orderThanks", "bpmnXml": "<definitions/>"})
        self.assertEqual(said, {"canBePublished": True, "said": "Nothing refuses publishing it."})

    def test_a_plan_is_read_by_the_installation_too(self):
        plan = {"key": "orderThanks", "name": "Thank", "start": "done", "byHandMinutes": 1,
                "steps": [{"id": "done", "end": True}]}

        def call(method, path, body=None, query=None):
            if path == "/api/case-types/validate":
                self.assertIn("orderThanks", body["bpmnXml"])
                return [{"error": True, "elementId": "done", "message": "it cannot work"}]
            if path in ("/api/connectors", "/api/agents", "/api/texts", "/api/decisions", "/api/calculation-sheets",
                        "/api/case-types"):
                return []
            raise server.Refused("not there", 404, {})
        with mock.patch.object(server, "call", side_effect=call):
            said = server.check_workflow_plan({"plan": plan})
        self.assertFalse(said["canBeProposed"])
        self.assertEqual(said["installationSays"]["refusesPublishing"][0]["said"], "it cannot work")
        with mock.patch.object(server, "call", side_effect=server.Refused("not reached", 503, {})):
            said = server.check_workflow_plan({"plan": plan})
        self.assertTrue(said["canBeProposed"])
        self.assertNotIn("installationSays", said, "offline the plan alone is checked")

    def test_a_proposed_workflow_is_not_presented_as_ready(self):
        with self.installation():
            draft = server.propose_change({"kind": "workflow", "target": "orderThanks", "payload": {}, "note": "x"})
        self.assertEqual(list(draft)[0], "notReady")
        self.assertIn("Offer the user to write scenarios", draft["notReady"])
        self.assertEqual(draft["obligations"][0]["notChecked"][0]["id"], "orderThanks/read/refused")
        with self.installation(applied={"id": "c2", "kind": "text", "target": "t", "status": "DRAFT"}, obligations=None):
            draft = server.propose_change({"kind": "text", "target": "t", "payload": {}, "note": "x"})
        self.assertNotIn("notReady", draft)
        self.assertNotIn("obligations", draft)

    def test_coverage_comes_with_the_scenarios_and_after_a_run(self):
        with self.installation():
            said = server.get_scenarios({"workflow": "orderThanks"})
        self.assertEqual(said["coverage"]["said"], OBLIGATIONS["counts"]["said"])
        self.assertEqual(said["coverage"]["notChecked"], ["the order is gone"])
        with self.installation():
            said = server.get_scenarios({"changeId": "c1"})
        self.assertEqual(said["coverage"][0]["workflow"], "orderThanks")
        with self.installation():
            self.assertEqual(server.coverage_after({"workflow": "orderThanks"})["notChecked"], ["the order is gone"])
            self.assertEqual(server.coverage_after({"changeId": "c1"})[0]["notChecked"], ["the order is gone"])

    def test_a_solution_built_here_is_told_its_obligations_come_once_proposed(self):
        with mock.patch.object(server, "call", side_effect=server.Refused("not there", 404, {})), \
                mock.patch.object(server, "schema_said", side_effect=lambda x: x), \
                mock.patch.object(server.build_solution, "check", return_value=server.build_workflow.Report()):
            said = server.check_solution({"folder": "/nowhere", "solution": {"caseTypes": [{"key": "orderThanks"}]}})
        self.assertIn("once the solution is proposed", said["obligations"])

    def test_the_situations_a_scenario_is_meant_to_check_are_checked_against_the_workflows(self):
        with self.installation():
            known = server.scenarios_known({"workflow": "orderThanks"})
        self.assertIn("orderThanks/read/refused", known["obligations"])
        with self.installation(refused=server.Refused("no such workflow", 404, {})):
            self.assertNotIn("obligations", server.scenarios_known({"workflow": "newOne"}))


class CasesOfASubject(unittest.TestCase):
    """The cases of one subject are asked for by its type and id, as they are."""

    def test_the_subject_is_passed_on_exactly(self):
        with mock.patch.object(server, "call", return_value=[]) as call:
            server.list_cases({"subjectType": "company", "subjectId": "ann/r-1"})
        method, path = call.call_args[0][:2]
        query = call.call_args[1]["query"]
        self.assertEqual(("GET", "/api/cases"), (method, path))
        self.assertEqual(("company", "ann/r-1"), (query["subjectType"], query["subjectId"]))

    def test_a_slash_in_an_id_is_sent_encoded(self):
        sent = {}

        def urlopen(request, timeout=None):
            sent["url"] = request.full_url
            raise server.urllib.error.URLError("not here")
        with mock.patch.dict(os.environ, {"AGENTRIC_OS_URL": "https://ops.example.com", "AGENTRIC_OS_TOKEN": "aos_" + "x" * 20}), \
                mock.patch.object(server.urllib.request, "urlopen", side_effect=urlopen):
            with self.assertRaises(server.Refused):
                server.list_cases({"subjectId": "ann/r-1"})
        self.assertIn("subjectId=ann%2Fr-1", sent["url"])
        self.assertNotIn("subjectType", sent["url"])


class CalculationWritten(unittest.TestCase):
    """A calculation with a line of words is checked and written without an installation."""

    CALCULATION = {"name": "Worth", "lines": [
        {"key": "company", "name": "Company", "given": True, "type": "text", "example": "Example Ltd"},
        {"key": "profit", "name": "Profit", "given": True, "type": "money", "example": 100},
        {"key": "worth", "name": "Worth", "type": "money", "formula": "profit * 8"}]}

    def setUp(self):
        # the schema the plugin carries: no installation is asked
        patcher = mock.patch.object(server, "SCHEMA", server.schema_files.Schema())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_it_is_written_into_the_solution_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            answer = server.write_calculation({"key": "worth", "calculation": self.CALCULATION, "folder": folder})
            self.assertTrue(answer["canBeProposed"], answer)
            self.assertEqual({"calculations": [{"key": "worth", "file": "calculations/worth.yaml", "name": "Worth"}]},
                             answer["forSolutionYaml"])
            with open(os.path.join(folder, "calculations", "worth.yaml"), encoding="utf-8") as f:
                self.assertIn("type: text", f.read())

    def test_nothing_is_written_while_it_has_problems(self):
        wrong = json.loads(json.dumps(self.CALCULATION))
        wrong["lines"][0]["given"] = False
        with tempfile.TemporaryDirectory() as folder:
            answer = server.write_calculation({"key": "worth", "calculation": wrong, "folder": folder})
            self.assertFalse(answer["canBeProposed"])
            self.assertEqual([], os.listdir(folder))


class SolutionProposed(unittest.TestCase):
    """A solution proposed again gets drafts only for what it changes, and a workflow the installation has keeps its run."""

    def test_what_the_installation_has_exactly_so_gets_no_draft(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "texts"))
            os.makedirs(os.path.join(folder, "workflows"))
            with open(os.path.join(folder, "texts", "hello.txt"), "w") as f:
                f.write("Hello\n")
            with open(os.path.join(folder, "workflows", "w.bpmn20.xml"), "w") as f:
                f.write("<definitions/>")
            solution = {"solution": "s", "texts": [{"key": "hello", "name": "Hello", "file": "texts/hello.txt"},
                                                   {"key": "bye", "name": "Bye", "file": "texts/hello.txt"}],
                        "caseTypes": [{"key": "here", "processKey": "w", "process": "workflows/w.bpmn20.xml"},
                                      {"key": "new", "processKey": "w", "process": "workflows/w.bpmn20.xml"}]}
            posted = []

            def call(method, path, body=None, query=None):
                if path == "/api/case-types":
                    return [{"key": "here", "tenantId": None}]
                if method == "POST" and path == "/api/changes":
                    posted.append(body)
                    if body["target"] in ("hello", "here"):
                        raise server.Refused("already exactly as this draft says", 409, {"unchanged": True})
                    return {"id": "d-" + body["target"]}
                if path == "/api/changes/d-new/obligations":
                    return {"workflows": [dict(OBLIGATIONS, workflow="new", workflowName="New")]}
                return []

            check = mock.patch.object(server.build_solution, "check", return_value=mock.Mock(problems=[], left=[]))
            with check, mock.patch.object(server, "call", side_effect=call), mock.patch.object(server, "schema_said", side_effect=lambda x: x):
                said = server.propose_solution({"folder": folder, "solution": solution, "note": "why"})
            self.assertEqual(["the text hello", "the workflow here"], said["unchanged"])
            self.assertEqual(["the text bye", "the workflow new, in Test run"], said["applyInThisOrder"])
            self.assertEqual(list(said)[0], "notReady", "a solution whose workflows are not checked is not presented as ready")
            self.assertIn("9 of the 11 situations the workflow “New” is obliged to have checked are not checked", said["notReady"])
            self.assertEqual(said["obligations"][0]["workflow"], "New")
            self.assertNotIn("workflow", said["drafts"][0])
            workflows = {b["target"]: b["payload"] for b in posted if b["kind"] == "workflow"}
            self.assertNotIn("shadow", workflows["here"])
            self.assertTrue(workflows["new"]["shadow"])

    def test_a_workflows_scenarios_are_proposed_with_it_and_yaml_ones_are_said_to_be_left(self):
        scenarios = {"scenarios": [{"name": "Paid", "situation": {"event": {"type": "order.paid"}}, "expect": {"ends": "done"}}]}
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "workflows"))
            os.makedirs(os.path.join(folder, "scenarios"))
            with open(os.path.join(folder, "workflows", "w.bpmn20.xml"), "w") as f:
                f.write("<definitions/>")
            with open(os.path.join(folder, "scenarios", "paid.json"), "w") as f:
                json.dump(scenarios, f)
            with open(os.path.join(folder, "scenarios", "old.yaml"), "w") as f:
                f.write("scenarios:\n  - name: Paid\n")
            solution = {"solution": "s", "caseTypes": [
                {"key": "paid", "processKey": "w", "process": "workflows/w.bpmn20.xml", "scenarios": "scenarios/paid.json", "tenantId": "t1"},
                {"key": "old", "processKey": "w", "process": "workflows/w.bpmn20.xml", "scenarios": "scenarios/old.yaml"}]}
            posted = []

            def call(method, path, body=None, query=None):
                if method == "POST" and path == "/api/changes":
                    posted.append(body)
                    return {"id": "d%d" % len(posted)}
                return []

            check = mock.patch.object(server.build_solution, "check", return_value=mock.Mock(problems=[], left=[]))
            with check, mock.patch.object(server, "call", side_effect=call), mock.patch.object(server, "schema_said", side_effect=lambda x: x):
                said = server.propose_solution({"folder": folder, "solution": solution, "note": "why"})
        self.assertEqual([(b["kind"], b["target"]) for b in posted],
                         [("workflow", "paid"), ("workflow-scenarios", "paid"), ("workflow", "old")])
        self.assertEqual(posted[1]["payload"], scenarios)
        self.assertEqual(posted[1]["tenantId"], "t1")
        self.assertIn("the scenarios of the workflow paid", said["applyInThisOrder"])
        self.assertIn("old.yaml", json.dumps(said["notProposed"]))
        self.assertIn("propose_scenarios", json.dumps(said["notProposed"]))

    def test_a_scenarios_file_that_cannot_be_read_is_said_not_proposed_and_why(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "workflows"))
            os.makedirs(os.path.join(folder, "scenarios"))
            with open(os.path.join(folder, "workflows", "w.bpmn20.xml"), "w") as f:
                f.write("<definitions/>")
            with open(os.path.join(folder, "scenarios", "empty.json"), "w") as f:
                f.write("")
            solution = {"solution": "s", "caseTypes": [
                {"key": "gone", "processKey": "w", "process": "workflows/w.bpmn20.xml", "scenarios": "scenarios/gone.json"},
                {"key": "empty", "processKey": "w", "process": "workflows/w.bpmn20.xml", "scenarios": "scenarios/empty.json"}]}
            posted = []

            def call(method, path, body=None, query=None):
                if method == "POST":
                    posted.append(body)
                    return {"id": "d%d" % len(posted)}
                return []

            check = mock.patch.object(server.build_solution, "check", return_value=mock.Mock(problems=[], left=[]))
            with check, mock.patch.object(server, "call", side_effect=call), mock.patch.object(server, "schema_said", side_effect=lambda x: x):
                said = server.propose_solution({"folder": folder, "solution": solution, "note": "why"})
        self.assertEqual([b["kind"] for b in posted], ["workflow", "workflow"])
        not_proposed = json.dumps(said["notProposed"], ensure_ascii=False)
        self.assertIn("gone.json, which are not in", not_proposed)
        self.assertIn("empty.json are empty", not_proposed)
        self.assertNotIn("YAML", not_proposed)

    def test_a_conflict_that_is_not_about_sameness_is_still_said(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "texts"))
            with open(os.path.join(folder, "texts", "hello.txt"), "w") as f:
                f.write("Hello\n")
            solution = {"solution": "s", "texts": [{"key": "hello", "file": "texts/hello.txt"}]}

            def call(method, path, body=None, query=None):
                if method == "POST":
                    raise server.Refused("Refused because things changed meanwhile", 409, {"message": "other"})
                return []

            check = mock.patch.object(server.build_solution, "check", return_value=mock.Mock(problems=[], left=[]))
            with check, mock.patch.object(server, "call", side_effect=call), mock.patch.object(server, "schema_said", side_effect=lambda x: x):
                with self.assertRaises(server.Refused):
                    server.propose_solution({"folder": folder, "solution": solution, "note": "why"})


class WorkflowsAWorkflowMayRun(unittest.TestCase):
    """A step may run a published workflow or one of the solution being built; nothing is checked when the installation
    cannot say which it has."""

    def test_published_workflows_and_the_solutions_count(self):
        def call(method, path, body=None, query=None):
            if path == "/api/case-types":
                return [{"key": "value-by-earnings", "processKey": "valueByEarnings"}, {"key": "value-by-earnings", "tenantId": "t1"},
                        {"key": "only-a-tenants", "processKey": "onlyATenants", "tenantId": "t1"}]
            return []

        solution = {"caseTypes": [{"key": "report", "processKey": "writeValuationReport", "process": "missing.xml"}]}
        with mock.patch.object(server, "call", side_effect=call):
            known = server.known_here(solution)
        self.assertEqual({"value-by-earnings", "report"}, known["workflows"])
        self.assertEqual({"value-by-earnings": "valueByEarnings", "report": "writeValuationReport"}, known["processes"])

    def test_not_known_when_the_installation_does_not_answer(self):
        def call(method, path, body=None, query=None):
            raise server.Refused("not reached", 503, {})

        with mock.patch.object(server, "call", side_effect=call):
            self.assertNotIn("workflows", server.known_here({"caseTypes": []}))


class WorkflowProposed(unittest.TestCase):
    """A fix of a workflow the installation has keeps it Live and keeps the events that open its cases."""

    def propose(self, key, here, **more):
        posted = []

        def call(method, path, body=None, query=None):
            if path == "/api/case-types":
                if isinstance(here, Exception):
                    raise here
                return [k if isinstance(k, dict) else {"key": k} for k in here]
            if method == "POST" and path == "/api/changes":
                posted.append(body)
                return {"id": "d1"}
            return {}

        plan = {"key": key, "name": "W"}
        ok = mock.Mock(problems=[], left=[], answer=lambda **kw: kw)
        with mock.patch.object(server.build_workflow, "check", return_value=ok), \
                mock.patch.object(server.build_workflow, "bpmn", return_value="<definitions/>"), \
                mock.patch.object(server, "known_here", return_value={}), \
                mock.patch.object(server, "call", side_effect=call), \
                mock.patch.object(server, "schema_said", side_effect=lambda x: x):
            server.propose_workflow(dict({"plan": plan, "note": "why"}, **more))
        return posted[0]["payload"]

    def test_a_workflow_the_installation_has_keeps_its_run_and_its_events(self):
        payload = self.propose("w", ["w"])
        self.assertNotIn("shadow", payload)
        self.assertNotIn("startOn", payload)

    def test_events_given_for_a_workflow_it_has_are_proposed(self):
        self.assertEqual(["e"], self.propose("w", ["w"], startOn=["e"])["startOn"])

    def test_a_new_workflow_comes_in_test_run(self):
        payload = self.propose("w", [])
        self.assertTrue(payload["shadow"])
        self.assertEqual([], payload["startOn"])

    def test_a_workflow_only_a_tenant_has_is_new_for_everybody(self):
        self.assertTrue(self.propose("w", [{"key": "w", "tenantId": "t1"}])["shadow"])

    def test_nothing_is_proposed_when_the_workflows_cannot_be_read(self):
        with self.assertRaises(server.Refused) as said:
            self.propose("w", server.Refused("The installation did not answer"))
        self.assertIn("Nothing was proposed", str(said.exception))


class Problems(unittest.TestCase):
    """A draft names the problem it is about, and the problems, situations and Test run can be read."""

    def setUp(self):
        self.calls = []
        self.real = server.call
        server.call = lambda method, path, body=None, query=None: self.calls.append((method, path, body, query)) or {}

    def tearDown(self):
        server.call = self.real

    def run_tool(self, name, arguments):
        tool = next(t for t in server.TOOLS if t["name"] == name)
        return tool["run"](arguments)

    def test_a_draft_about_a_problem_says_which(self):
        self.run_tool("propose_change", {"kind": "agent", "target": "helper", "payload": {}, "note": "why", "problem": 7})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/changes", {"kind": "agent", "target": "helper", "payload": {}, "note": "why", "problem": 7}))

    def test_problems_situations_and_test_runs_are_read_where_the_installation_keeps_them(self):
        self.run_tool("list_problems", {"gone": True})
        self.assertEqual(self.calls[-1][1], "/api/problems")
        self.assertEqual(self.calls[-1][3]["gone"], "true")
        self.run_tool("get_problem", {"id": 3})
        self.assertEqual(self.calls[-1][1], "/api/problems/3")
        self.run_tool("list_repeating_situations", {})
        self.assertEqual(self.calls[-1][1], "/api/situations/repeating")
        self.run_tool("close_situation", {"key": "k", "way": "instruct", "text": "do so"})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/situations/close", {"key": "k", "way": "instruct", "text": "do so"}))
        self.run_tool("test_run", {"workflow": "answers"})
        self.assertEqual(self.calls[-1][1], "/api/case-types/answers/test-run")
        self.run_tool("test_run", {})
        self.assertEqual(self.calls[-1][1], "/api/test-runs/waiting")

    def test_an_approval_with_changed_values_says_why_and_repeated_changes_are_read(self):
        self.run_tool("decide_approval", {"commandId": "c1", "approved": True})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/approvals/c1", {"approved": True}))
        self.run_tool("decide_approval", {"commandId": "c1", "approved": True, "arguments": {"amount": 300}, "reason": "A discount"})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/approvals/c1", {"approved": True, "arguments": {"amount": 300}, "reason": "A discount"}))
        self.run_tool("list_repeated_changes", {"days": 7})
        self.assertEqual(self.calls[-1][1], "/api/approvals/repeated-changes")
        self.assertEqual(self.calls[-1][3]["days"], 7)

    def test_a_value_is_explained_and_the_weak_ones_listed_where_the_installation_keeps_them(self):
        self.run_tool("explain_value", {"caseId": "c1", "name": "decision.claimed.revenue"})
        self.assertEqual(self.calls[-1][:2], ("GET", "/api/cases/c1/values/explain"))
        self.assertEqual(self.calls[-1][3], {"name": "decision.claimed.revenue", "action": None})
        self.run_tool("explain_value", {"caseId": "c1", "name": "amount", "action": "a1"})
        self.assertEqual(self.calls[-1][3]["action"], "a1")
        self.run_tool("list_weak_values", {"caseId": "c1"})
        self.assertEqual(self.calls[-1][1], "/api/cases/c1/values")
        self.run_tool("get_kept_answer", {"caseId": "c1", "read": 42})
        self.assertEqual(self.calls[-1][1], "/api/cases/c1/reads/42")
        self.run_tool("get_case_decisions", {"caseId": "c1"})
        self.assertEqual(self.calls[-1][1], "/api/cases/c1/decisions")
        self.run_tool("get_agent_claims", {"agent": "invoice-receiver"})
        self.assertEqual(self.calls[-1][1], "/api/agents/invoice-receiver/claims")

    def test_calculations_are_listed_and_tried_without_changing_anything(self):
        self.run_tool("list_calculations", {})
        self.assertEqual(self.calls[-1][:2], ("GET", "/api/calculation-sheets"))
        self.run_tool("get_calculation", {"key": "deal-value"})
        self.assertEqual(self.calls[-1][1], "/api/calculation-sheets/deal-value")
        self.run_tool("try_calculation", {"calculation": "deal-value", "values": {"price": 10}})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/calculation-sheets/try", {"values": {"price": 10}, "calculation": "deal-value"}))
        self.run_tool("try_calculation_on_past_cases", {"calculation": "deal-value"})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/calculation-sheets/past", {"calculation": "deal-value", "limit": 20}))
        self.run_tool("try_calculation", {"lines": [{"key": "a"}], "values": {}})
        self.assertEqual(self.calls[-1][2], {"values": {}, "lines": [{"key": "a"}]})
        self.run_tool("try_calculation", {"lines": [{"key": "a", "columns": True}], "columns": [{"key": "2024"}], "values": {"a": [1]}})
        self.assertEqual(self.calls[-1][2], {"values": {"a": [1]}, "lines": [{"key": "a", "columns": True}], "columns": [{"key": "2024"}]})

    def test_a_value_said_to_be_wrong_is_corrected_on_its_case_and_corrections_are_read(self):
        self.run_tool("report_correction", {"caseId": "c1", "name": "decision.claimed.amount", "value": "1150", "reason": "discount not taken off"})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/cases/c1/corrections",
                                              {"name": "decision.claimed.amount", "value": "1150", "reason": "discount not taken off"}))
        self.run_tool("report_correction", {"caseId": "c1", "name": "to", "action": "a1", "value": "orders@example.com", "wrongIn": "step"})
        self.assertEqual(self.calls[-1][2], {"name": "to", "value": "orders@example.com", "action": "a1", "wrongIn": "step"})
        self.run_tool("list_corrections", {"caseId": "c1"})
        self.assertEqual(self.calls[-1][:2], ("GET", "/api/cases/c1/corrections"))
        self.run_tool("list_corrections", {})
        self.assertEqual(self.calls[-1][:2], ("GET", "/api/corrections/mine"))

    def test_a_case_is_done_again_from_a_step_after_its_plan_is_read(self):
        self.run_tool("get_redo_plan", {"caseId": "c1"})
        self.assertEqual(self.calls[-1][:2], ("GET", "/api/cases/c1/redo"))
        self.run_tool("get_redo_plan", {"caseId": "c1", "from": "book"})
        self.assertEqual(self.calls[-1][3], {"from": "book"})
        self.run_tool("redo_case", {"caseId": "c1", "from": "book", "sendAgain": ["m1"], "reason": "the discount"})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/cases/c1/redo", {"from": "book", "sendAgain": ["m1"], "reason": "the discount"}))
        self.run_tool("redo_case", {"caseId": "c1", "from": "book"})
        self.assertEqual(self.calls[-1][2], {"from": "book", "sendAgain": []})

    def test_questions_of_agents_are_read_and_answered_where_the_installation_keeps_them(self):
        self.run_tool("list_questions", {})
        self.assertEqual(self.calls[-1][1], "/api/questions")
        self.run_tool("answer_question", {"caseId": "c1", "questionId": "q1", "answer": "It was unplugged"})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/cases/c1/questions/q1", {"answer": "It was unplugged"}))

    def test_a_workflow_is_drafted_from_a_description_and_its_launch_read(self):
        self.run_tool("draft_workflow_from_description", {"description": "Record supplier invoices", "byHandMinutes": 12})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/workflow-launches", {"description": "Record supplier invoices", "byHandMinutes": 12}))
        self.run_tool("get_workflow_launch", {"id": "l1"})
        self.assertEqual(self.calls[-1][1], "/api/workflow-launches/l1")
        self.run_tool("get_workflow_launch", {"workflow": "invoices"})
        self.assertEqual(self.calls[-1][1], "/api/case-types/invoices/launch")
        self.run_tool("try_workflow_draft", {"id": "l1"})
        self.assertEqual(self.calls[-1][:2], ("POST", "/api/workflow-launches/l1/try"))
        self.run_tool("set_workflow_draft_senders", {"id": "l1", "senderDomains": ["@acme.test"]})
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/workflow-launches/l1/routing", {"senderDomains": ["@acme.test"], "senders": []}))
        self.run_tool("set_workflow_draft_senders", {"id": "l1", "remove": True})
        self.assertEqual(self.calls[-1][:2], ("POST", "/api/workflow-launches/l1/routing/remove"))


class CaseFiles(unittest.TestCase):
    """The files of a case are listed, given, read again, removed and searched where the installation keeps them."""

    def setUp(self):
        self.calls = []
        self.sent = []
        self.real = (server.call, server.send)
        server.call = lambda method, path, body=None, query=None: self.calls.append((method, path, body, query)) or {}
        server.send = lambda method, path, data, content_type, query=None: self.sent.append((method, path, data, content_type)) or {}

    def tearDown(self):
        server.call, server.send = self.real

    def run_tool(self, name, arguments):
        tool = next(t for t in server.TOOLS if t["name"] == name)
        return tool["run"](arguments)

    def test_files_are_read_searched_and_quoted_where_the_installation_keeps_them(self):
        self.run_tool("list_case_files", {"caseId": "c1"})
        self.assertEqual(self.calls[-1][:2], ("GET", "/api/cases/c1/files"))
        self.run_tool("search_case_files", {"caseId": "c1", "query": "what it owes", "limit": 3})
        self.assertEqual(self.calls[-1][1], "/api/cases/c1/files/search")
        self.assertEqual(self.calls[-1][3]["query"], "what it owes")
        self.assertEqual(self.calls[-1][3]["limit"], 3)
        self.run_tool("read_case_file_page", {"caseId": "c1", "file": "f1", "page": 4})
        self.assertEqual(self.calls[-1][:2], ("GET", "/api/cases/c1/files/f1/pages/4"))
        self.run_tool("read_case_file_again", {"caseId": "c1", "file": "f1"})
        self.assertEqual(self.calls[-1][:2], ("POST", "/api/cases/c1/files/f1/read"))
        self.run_tool("remove_case_file", {"caseId": "c1", "file": "f1"})
        self.assertEqual(self.calls[-1][:2], ("DELETE", "/api/cases/c1/files/f1"))
        removing = next(t for t in server.TOOLS if t["name"] == "remove_case_file")
        self.assertTrue(removing["annotations"]["destructiveHint"])

    def test_an_excel_model_is_read_into_lines_and_sent_with_its_calculation(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "valuation.xlsx")
        with open(path, "wb") as file:
            file.write(b"PK\x03\x04model")
        self.run_tool("read_calculation_workbook", {"path": path, "calculation": "valuation"})
        method, where, data, kind = self.sent[-1]
        self.assertEqual((method, where, data, kind), ("POST", "/api/calculation-sheets/read-workbook", b"PK\x03\x04model", "application/octet-stream"))
        self.run_tool("propose_change", {"kind": "calculation", "target": "valuation", "note": "the firm's model", "payload": {"lines": []},
                                         "workbookPath": path})
        self.assertEqual(self.calls[-1][2]["payload"], {"lines": [], "workbook": "UEsDBG1vZGVs"})
        self.run_tool("try_calculation", {"calculation": "valuation", "lines": [{"key": "a", "cell": "S!A1"}], "values": {}, "workbookPath": path})
        self.assertEqual(self.calls[-1][2]["workbook"], "UEsDBG1vZGVs")
        self.assertEqual(self.calls[-1][2]["calculation"], "valuation")

    def test_a_file_of_this_computer_is_given_as_it_is(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "report 2025.pdf")
        with open(path, "wb") as file:
            file.write(b"%PDF-1.7 \x00\xff")
        self.run_tool("give_case_file", {"caseId": "c1", "path": path})
        method, where, data, kind = self.sent[-1]
        self.assertEqual((method, where), ("POST", "/api/cases/c1/files"))
        self.assertTrue(kind.startswith("multipart/form-data; boundary="))
        self.assertIn(b'filename="report 2025.pdf"', data)
        self.assertIn(b"Content-Type: application/pdf", data)
        self.assertIn(b"%PDF-1.7 \x00\xff", data)

    def test_a_file_that_is_not_there_is_said_in_words(self):
        with self.assertRaises(server.Refused) as refused:
            self.run_tool("give_case_file", {"caseId": "c1", "path": "/nowhere/report.pdf"})
        self.assertIn("There is no file at /nowhere/report.pdf", str(refused.exception))
        self.assertEqual(self.sent, [])


class Address(unittest.TestCase):
    """The address and the token are two settings; a refusal about either never shows the token back."""

    setUp, keep, refusal = Settings.setUp, Settings.keep, Settings.refusal

    TOKEN = "aos_AbCdEf0123456789secret"

    def refused_with(self, url, token=TOKEN):
        os.environ["AGENTRIC_OS_URL"] = url
        os.environ["AGENTRIC_OS_TOKEN"] = token
        said = self.refusal()
        self.assertNotIn(token, said)
        self.assertNotIn("0123456789secret", said)
        return said

    def test_a_token_glued_to_the_address_is_refused_without_showing_it(self):
        for url in ("https://ops.example.com" + self.TOKEN, "https://ops.example.com " + self.TOKEN,
                    "https://ops.example.com/" + self.TOKEN, "https://ops.example.com\n" + self.TOKEN,
                    "https://ops.example.com?token=" + self.TOKEN):
            self.assertIn("two separate settings", self.refused_with(url))

    def test_an_address_glued_to_a_token_it_does_not_know_is_refused_without_showing_it(self):
        said = self.refused_with("https://ops.example.comaos_ZZZZZZZZ0123456789", token="aos_other123456")
        self.assertNotIn("ZZZZZZZZ", said)

    def test_an_address_that_is_not_a_plain_web_address_is_refused(self):
        for url in ("ops.example.com", "ftp://ops.example.com", "https://", "https://user:pw@ops.example.com",
                    "https://ops.example.com/#x", "https://ops_example.com", "https://ops.example.com:port",
                    "http://ops.example.com", "http://10.0.0.5:4580", "http://[fd00::1]"):
            self.assertIn("The installation's address is not usable", self.refused_with(url), url)

    def test_a_plain_address_is_taken(self):
        os.environ["AGENTRIC_OS_TOKEN"] = self.TOKEN
        for url, expected in (("https://ops.example.com/", "https://ops.example.com"),
                              ("https://ops.example.com:8443/base", "https://ops.example.com:8443/base"),
                              ("http://127.0.0.1:4580", "http://127.0.0.1:4580"),
                              ("http://localhost:4480", "http://localhost:4480"),
                              ("https://[fd00::1]:8443", "https://[fd00::1]:8443"), ("http://127.0.0.2:4580", "http://127.0.0.2:4580"),
                              ("http://[::1]:4480", "http://[::1]:4480"), ("https://ops.example.com/aos_api", "https://ops.example.com/aos_api")):
            os.environ["AGENTRIC_OS_URL"] = url
            self.assertEqual(server.where_and_token(), (expected, self.TOKEN))

    def test_an_address_glued_into_the_token_is_refused_without_showing_it(self):
        said = self.refused_with("https://ops.example.com", token=self.TOKEN + " https://ops.example.com")
        self.assertIn("The access token is not usable", said)

    def test_no_error_a_call_can_end_in_shows_the_token(self):
        os.environ["AGENTRIC_OS_URL"] = "https://ops.example.com"
        os.environ["AGENTRIC_OS_TOKEN"] = self.TOKEN
        for error in (ValueError("unknown url type: https://x" + self.TOKEN), RuntimeError("Bearer " + self.TOKEN)):
            with mock.patch.object(server, "send", side_effect=error):
                out = run_server([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": "overview", "arguments": {}}}])
            self.assertNotIn("0123456789secret", out)
            self.assertIn("[the access token]", out)
        with mock.patch.object(server, "send", side_effect=server.Refused("at " + self.TOKEN)):
            answer = server.handle({"method": "tools/call", "params": {"name": "overview", "arguments": {}}})
        self.assertNotIn("0123456789secret", json.dumps(answer))

    def test_a_settings_file_saved_with_a_byte_order_mark_is_read(self):
        self.keep("\ufeff" + json.dumps({"url": "https://file.example.com", "token": "aos_from_file"}))
        self.assertEqual(server.where_and_token(), ("https://file.example.com", "aos_from_file"))


def run_server(messages):
    """Runs the server's loop on bytes, as a client's pipe gives them, and answers the bytes it wrote as text."""
    import io
    given = io.BytesIO("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages).encode("utf-8"))
    taken = io.BytesIO()
    taken.close = lambda: None  # the loop's wrapper closes what it wraps when it goes
    server.main(given, taken)
    return taken.getvalue().decode("utf-8")


class Encoding(unittest.TestCase):
    """Messages are UTF-8 whatever the computer's code page; on Windows it is cp1252 or cp1251, not UTF-8."""

    # "с" is the bytes d1 81, and 0x81 is no character of cp1252: read with the code page, the line breaks
    MESSAGES = [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "сервис-ü-€", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 2, "method": "ping"}]
    # sent as \u escapes the line is plain ASCII, but the answer holds Cyrillic, which cp1252 cannot write
    ESCAPED = json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                          "params": {"name": "сервис", "arguments": {}}}) + "\n"

    def test_text_beyond_ascii_comes_in_and_goes_out_as_utf8(self):
        out = run_server(self.MESSAGES)
        lines = [json.loads(line) for line in out.splitlines()]
        self.assertIn("сервис-ü-€", lines[0]["error"]["message"])
        self.assertEqual(lines[1], {"jsonrpc": "2.0", "id": 2, "result": {}})
        self.assertNotIn("\r", out)

    def test_the_server_runs_under_a_windows_code_page(self):
        import subprocess
        environment = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8",)}
        environment.update(PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agentric_os_mcp.py")
        for given, said in (("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in self.MESSAGES), "сервис-ü-€"),
                            (self.ESCAPED, "сервис")):
            done = subprocess.run([sys.executable, script], input=given.encode("utf-8"), capture_output=True,
                                  env=environment, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            lines = [json.loads(line) for line in done.stdout.decode("utf-8").splitlines()]
            self.assertIn(said, lines[0]["error"]["message"])


class Versions(unittest.TestCase):
    def test_the_server_and_the_plugin_say_the_same_version(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as file:
            self.assertEqual(json.load(file)["version"], server.VERSION)


STAND_IN_FAILED = {
    "connection": "orders", "change": "d7", "state": "done", "outcome": "failed", "holdsBack": True, "standIn": True,
    "counts": {"passed": 5, "failed": 2, "unchecked": 1},
    "situations": [
        {"key": "answers", "said": "It answers", "outcome": "passed", "passed": 2, "failed": [], "unchecked": []},
        {"key": "refuses", "said": "It refuses", "outcome": "failed", "passed": 0,
         "failed": [{"operation": "order.cancel", "operationSaid": "Cancel an order", "variant": "status-400",
                     "status": "FAILED", "words": "java.lang.IllegalStateException", "wrong": ["clean-words"],
                     "toDo": "Say the refusal in words a person can read.",
                     "toDoInRoutes": "Throw Refusal$Rejected with the words of the answer."},
                    {"operation": "order.get", "operationSaid": "Read an order", "variant": "status-400",
                     "status": "FAILED", "toDo": "Refuse it as rejected.", "toDoInRoutes": None}],
         "unchecked": []},
        {"key": "repeated", "said": "The same command twice", "outcome": "unchecked", "passed": 0, "failed": [],
         "unchecked": [{"operation": "order.cancel", "operationSaid": "Cancel an order",
                        "toDo": "Say in the stand-in what it answers the second time."}]}]}


class StandInChecks(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.dirname(__file__))
        import test_building
        self.description, self.routes = test_building.DESCRIPTION, test_building.ROUTES
        self.stand_in = test_building.Connection.STAND_IN

    def test_a_check_leads_with_what_failed_in_words_and_keeps_the_routes_apart(self):
        said = server.stand_in_check_said(STAND_IN_FAILED)
        self.assertEqual(list(said)[0], "said")
        self.assertIn("The draft d7 did not pass a situation against a stand-in of its system: “It refuses” for "
                      "“Cancel an order”, “Read an order”", said["said"])
        self.assertNotIn("order.cancel", said["said"])
        self.assertEqual({"situation": "It refuses", "operation": "Cancel an order", "cameBack": "java.lang.IllegalStateException",
                          "wrong": ["clean-words"], "toDo": "Say the refusal in words a person can read."}, said["failed"][0])
        self.assertEqual("Cancel an order", said["unchecked"][0]["operation"])
        self.assertEqual([{"situation": "refuses", "operation": "order.cancel", "variant": "status-400",
                           "toDoInRoutes": "Throw Refusal$Rejected with the words of the answer."}], said["forTheRoutes"])
        self.assertTrue(said["holdsBack"])

    def test_each_state_of_a_check_is_said(self):
        self.assertIn("being checked", server.stand_in_check_said({"state": "checking"})["said"])
        self.assertIn("have not been checked", server.stand_in_check_said({"state": "never"})["said"])
        self.assertIn("started by somebody else", server.stand_in_check_said({"state": "nothing"})["said"])
        refused = server.stand_in_check_said({"state": "refused", "said": "the routes could not be read"})
        self.assertIn("could not be checked at all against a stand-in of its system: the routes could not be read. Fix its files", refused["said"])
        passed = server.stand_in_check_said({"state": "done", "outcome": "passed", "situations": []})
        self.assertIn("passed every situation", passed["said"])
        bare = server.stand_in_check_said({"state": "done", "outcome": "unchecked", "standIn": False,
                                           "situations": [STAND_IN_FAILED["situations"][2]]})
        self.assertIn("it has no stand-in, so only how it fails was checked", bare["said"])

    def test_the_list_of_connections_says_how_each_check_came_out(self):
        listed = [{"name": "orders", "standInCheck": {"state": "done", "outcome": "failed", "failed": 2, "unchecked": 0}},
                  {"name": "mail", "standInCheck": None},
                  {"name": "shop", "standInCheck": {"state": "checking"}}]
        with mock.patch.object(server, "call", return_value=listed):
            said = server.list_connections({})
        self.assertIn("Failed 2 tries against a stand-in of its system: a change of its files is held back", said[0]["standInChecked"])
        self.assertIn("started by somebody else", said[1]["standInChecked"])
        self.assertIn("Being checked", said[2]["standInChecked"])
        self.assertEqual("orders", said[0]["name"])

    def test_check_connection_passes_on_the_installations_check(self):
        asked = []

        def call(method, path, body=None, query=None):
            asked.append((method, path, query))
            return STAND_IN_FAILED
        with mock.patch.object(server, "call", side_effect=call):
            said = server.check_connection({"description": self.description, "routes": self.routes, "changeId": "d7"})
        self.assertEqual([("GET", "/api/connectors/orders/stand-in-check", {"change": "d7"})], asked)
        self.assertIn("did not pass a situation", said["standInCheck"]["said"])
        with mock.patch.object(server, "call", side_effect=server.Refused("no such connection", 404, {})):
            said = server.check_connection({"description": self.description, "routes": self.routes})
        self.assertIn("does not have this connection yet", said["standInCheck"]["said"])

    def propose(self, **more):
        sent = {}

        def call(method, path, body=None, query=None):
            if path == "/api/changes":
                sent.update(body)
                return {"id": "d7", "kind": "connection", "target": "orders", "status": "DRAFT"}
            if path.endswith("/stand-in-check"):
                return {"state": "checking", "change": query.get("change")}
            return {}
        with mock.patch.object(server, "call", side_effect=call):
            said = server.propose_connection(dict({"description": self.description, "routes": self.routes,
                                                   "note": "orders"}, **more))
        return sent, said

    def test_a_proposed_connection_carries_its_stand_in_and_never_wipes_it_by_accident(self):
        sent, said = self.propose(standIn=self.stand_in)
        self.assertIn("address: orders.base-url", sent["payload"]["standIn"])
        self.assertIn("are being checked against a stand-in", said["standInCheck"]["said"])
        sent, said = self.propose()
        self.assertNotIn("standIn", sent["payload"])
        self.assertIn("keeps the stand-in", said["standIn"])
        sent, said = self.propose(removeStandIn=True)
        self.assertEqual("", sent["payload"]["standIn"])
        sent, said = self.propose(removeStandIn=True, standIn=self.stand_in)
        self.assertEqual({}, sent)
        self.assertIn("not both", said["said"])

    def test_a_change_held_by_a_connections_check_says_why_and_what_to_do(self):
        for state, failed, words in (("checking", 0, "is still being checked against a stand-in of its system"),
                                     ("refused", 0, "could not be checked against a stand-in of its system at all"),
                                     ("done", 2, "did not pass the check against a stand-in of its system (2 tries failed)")):
            held = server.Refused("held", 422, {"held": True, "changeId": "d7", "whoMayOverride": ["Ann Lee"],
                                                "heldBy": [{"connection": "orders", "standInCheck": state, "failed": failed}]})
            said = server.held_said(held, "c1")
            self.assertIn("Not ready to go live: The connection “orders” " + words, said)
            self.assertIn("check_connection with changeId d7", said)
            self.assertNotIn("run_scenarios", said)
            self.assertIn("Ann Lee may apply it anyway", said)


if __name__ == "__main__":
    unittest.main()
