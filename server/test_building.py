"""Checks of building configurations from the schema the plugin carries: connections, workflows and solutions.

Standard library only, like the server: python3 -m unittest discover -s server -v
"""

import copy
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_calculation  # noqa: E402
import build_connection  # noqa: E402
import build_rules  # noqa: E402
import build_scenarios  # noqa: E402
import build_solution  # noqa: E402
import build_workflow  # noqa: E402
import schema_files  # noqa: E402
import yaml_out  # noqa: E402

SCHEMA = schema_files.Schema()

DESCRIPTION = {
    "connector": "orders",
    "label": "Order system",
    "description": "The shop's order system",
    "configuration": ["orders.base-url", "orders.api-key"],
    "operations": [
        {"name": "order.get", "kind": "read", "label": "Read an order", "arguments": {"id": "the order's id"},
         "result": {"id": None, "status": None, "total": None, "email": None}},
        {"name": "order.cancel", "kind": "command", "label": "Cancel an order", "arguments": {"id": "the order's id"},
         "result": {"id": None, "status": None}, "redo": "sets",
         "verify": {"operation": "order.get", "arguments": {"id": "${result.id}"}, "expect": "${verified.status == 'CANCELLED'}"}},
    ],
}


def route(operation, steps):
    return {"route": {"id": "orders.%s" % operation, "from": {"uri": "direct:orders.%s" % operation, "steps": steps}}}


ROUTES = [
    route("order.get", [
        {"setHeader": {"id": "orders.get.key", "name": "Authorization", "simple": "Bearer {{orders.api-key}}"}},
        {"toD": {"id": "orders.get.call", "uri": "{{orders.base-url}}/orders/${body[id]}"}},
        {"setBody": {"id": "orders.get.shape", "jq": "{id: .id, status: .state, total: .amount, email: .customer.email}"}},
    ]),
    route("order.cancel", [
        {"setHeader": {"id": "orders.cancel.key", "name": "Authorization", "simple": "Bearer {{orders.api-key}}"}},
        {"setHeader": {"id": "orders.cancel.method", "name": "CamelHttpMethod", "constant": "POST"}},
        {"toD": {"id": "orders.cancel.call", "uri": "{{orders.base-url}}/orders/${body[id]}/cancel"}},
    ]),
]


class Yaml(unittest.TestCase):
    def test_words_yaml_would_misread_are_quoted(self):
        written = yaml_out.dump({"outcomes": ["YES", "NO", "on", "007", "x: y", "plain words"]})
        self.assertIn('"NO"', written)
        self.assertIn('"on"', written)
        self.assertIn('"007"', written)
        self.assertIn('"x: y"', written)
        self.assertIn("- plain words", written)

    def test_text_of_several_lines_is_a_block(self):
        self.assertIn("instructions: |\n  one\n  two", yaml_out.dump({"instructions": "one\ntwo\n"}))


class Connection(unittest.TestCase):
    def test_a_well_made_connection_is_ready(self):
        report = build_connection.check(SCHEMA, DESCRIPTION, ROUTES)
        self.assertEqual([], report.problems, report.problems)
        files = build_connection.files(DESCRIPTION, ROUTES)
        self.assertEqual({"connector.yaml", "routes/orders.camel.yaml"}, set(files))

    def problems(self, description, routes):
        return " / ".join(p["what"] for p in build_connection.check(SCHEMA, description, routes).problems)

    def test_an_operation_without_a_route(self):
        self.assertIn("no route carries it out", self.problems(DESCRIPTION, ROUTES[:1]))

    def test_a_setting_the_description_does_not_list(self):
        routes = copy.deepcopy(ROUTES)
        routes[0]["route"]["from"]["steps"][0]["setHeader"]["simple"] = "Bearer {{orders.token}}"
        self.assertIn("orders.token", self.problems(DESCRIPTION, routes))

    def test_a_step_camel_does_not_have(self):
        routes = copy.deepcopy(ROUTES)
        routes[0]["route"]["from"]["steps"].append({"setHeaderz": {"name": "x", "constant": "y"}})
        self.assertIn("setHeaderz", json.dumps(build_connection.check(SCHEMA, DESCRIPTION, routes).problems))

    def test_an_option_the_component_does_not_have(self):
        routes = copy.deepcopy(ROUTES)
        routes[0]["route"]["from"]["steps"].append({"to": {"id": "x", "uri": "sql:select 1", "parameters": {"outputTyp": "SelectOne"}}})
        self.assertIn("not an option of sql", self.problems(DESCRIPTION, routes))

    def test_code_in_a_route(self):
        routes = copy.deepcopy(ROUTES)
        routes[0]["route"]["from"]["steps"].append({"setBody": {"id": "x", "groovy": "body.toString()"}})
        self.assertIn("carry no code", self.problems(DESCRIPTION, routes))

    def test_a_check_that_is_not_a_read(self):
        description = dict(DESCRIPTION, check={"operation": "order.cancel"})
        self.assertIn("not one of its reads", self.problems(description, ROUTES))

    def test_a_refusal_the_platform_does_not_know(self):
        routes = copy.deepcopy(ROUTES)
        routes[0]["route"]["from"]["steps"].append({"throwException": {"id": "x", "exceptionType": "java.lang.RuntimeException", "message": "no"}})
        self.assertIn("refuses with one of", self.problems(DESCRIPTION, routes))

    # what Camel 4.14 (the connections' program) does with these texts, tried on it: True, the routes start
    SETTINGS_SAID = {
        '{"a":{"b":1}}': True, "x }} y": True, "{{orders.api-key}}/orders": True, "{{?orders.api-key}}": True,
        '{{orders.api-key}} "}}"': True, "{{{orders.api-key}}}": True, "{{orders.api-key}}}": True,
        '{"a": {"b": "{{orders.api-key}}"} }': True,
        '{"a":"{{orders.api-key}}"}}': False, '{"a":{"b":{{orders.api-key}}}}': False, "{{orders.api-key}}}}": False,
        '{{orders.api-key}} {"a":{"b":1}}': False, '{"a":{"b":1}} {{orders.api-key}}': False, "{{orders.api-key}/orders": False,
        "{{orders.api-key}} {{": False, "\\{{orders.api-key}}": False,
    }
    CONDITIONS = {
        "${header.x} != null": True, "${header.a} !contains 'x'": True, "${header.a} !in 'x,y'": True,
        "${header.a} !regex 'x'": True, "${header.x} !=~ 'a'": True, "${header.x} !is 'java.lang.String'": True,
        "${header.x} !range '1..2'": True, "${header.x} !~~ 'a'": True, "${header.x} == '!a'": True,
        "${header.x} == 'a' && ${body} contains '!'": True,
        "!${header.x}": False, "!${header.x} == 'a'": False, "${header.x} != null && !${header.y}": False,
        "${header.x} == 'a' || !${header.y}": False, "${header.x}!=null": False, "${header.x} !== 'a'": False,
        "${header.x} ! contains 'a'": False, "${header.x} !startsWith 'a'": False, "!true": False, "${!header.x}": False,
    }

    def test_braces_around_settings_as_the_connections_program_reads_them(self):
        for text, starts in self.SETTINGS_SAID.items():
            routes = copy.deepcopy(ROUTES)
            routes[0]["route"]["from"]["steps"].append({"setBody": {"id": "orders.get.body", "constant": text}})
            said = self.problems(DESCRIPTION, routes)
            self.assertEqual(starts, "cannot start its routes" not in said, "%s: %s" % (text, said))

    def test_a_condition_with_a_not_sign_simple_does_not_take(self):
        for condition, starts in self.CONDITIONS.items():
            for shape in ({"filter": {"id": "orders.get.only", "simple": condition, "steps": []}},
                          {"choice": {"id": "orders.get.which", "when": [{"simple": condition, "steps": []}], "otherwise": {"steps": []}}},
                          {"filter": {"id": "orders.get.only", "expression": {"simple": {"expression": condition}}, "steps": []}}):
                routes = copy.deepcopy(ROUTES)
                routes[0]["route"]["from"]["steps"].append(shape)
                said = self.problems(DESCRIPTION, routes)
                self.assertEqual(starts, "cannot" not in said, "%s in %s: %s" % (condition, shape, said))

    def test_a_not_sign_in_a_value_that_is_not_a_condition_is_only_text(self):
        routes = copy.deepcopy(ROUTES)
        routes[0]["route"]["from"]["steps"].append({"setBody": {"id": "orders.get.body", "simple": "Hello ${header.name}!"}})
        self.assertEqual("", self.problems(DESCRIPTION, routes))


    def page_routes(self, path="/orders"):
        routes = copy.deepcopy(ROUTES)
        routes.append({"route": {"id": "orders.page", "from": {"uri": "platform-http:" + path, "steps": [
            {"setBody": {"id": "orders.page.body", "simple": "<a href=\"${header.X-Forwarded-Prefix}/orders\">Orders</a>"}}]}}})
        return routes

    def test_a_page_of_a_connection_that_serves_http_is_ready_and_says_where_it_is(self):
        report = build_connection.check(SCHEMA, dict(DESCRIPTION, serves="http"), self.page_routes())
        self.assertEqual([], report.problems, report.problems)
        self.assertIn("/connections/orders/", json.dumps(report.warnings))
        self.assertIn("serves: http", build_connection.files(dict(DESCRIPTION, serves="http"), ROUTES)["connector.yaml"])

    def test_a_page_of_a_connection_that_does_not_say_it_serves_http(self):
        said = self.problems(DESCRIPTION, self.page_routes())
        self.assertIn("does not say serves: http", said)
        self.assertIn("/connections/orders/orders", said)

    def test_serving_http_with_no_route_that_answers(self):
        warned = json.dumps(build_connection.check(SCHEMA, dict(DESCRIPTION, serves="http"), ROUTES).warnings)
        self.assertIn("no route starts at platform-http", warned)

    def test_a_page_that_names_the_prefix_the_installation_adds(self):
        warned = json.dumps(build_connection.check(SCHEMA, dict(DESCRIPTION, serves="http"), self.page_routes("/connections/orders/x")).warnings)
        self.assertIn("adds /connections/orders/ itself", warned)

    def test_serving_anything_but_http_is_refused_by_the_schema(self):
        self.assertIn("serves", json.dumps(build_connection.check(SCHEMA, dict(DESCRIPTION, serves="ftp"), ROUTES).problems))

    def test_the_helpers_of_the_program_are_used_without_a_warning(self):
        routes = copy.deepcopy(ROUTES)
        routes[0]["route"]["from"]["steps"] += [
            {"bean": {"id": "orders.get.compose", "ref": "documentComposer", "method": "compose(${body})"}},
            {"bean": {"id": "orders.get.rows", "ref": "workbook", "method": "rows(${body}, ${exchangeProperty.sheet})"}},
            {"bean": {"id": "orders.get.page", "ref": "webPage", "method": "read(${body}, ${header.Content-Type})"}}]
        warned = json.dumps(build_connection.check(SCHEMA, DESCRIPTION, routes).warnings)
        for helper in ("documentComposer", "workbook", "webPage"):
            self.assertNotIn(helper, warned)

    def test_a_reader_of_documents_may_compose(self):
        kinds = {k["key"]: k for k in SCHEMA.file("connection-kinds.json")}
        self.assertIn("documents.compose", kinds["documents"]["may"])

    def test_an_answer_may_bring_files_and_say_what_the_call_cost(self):
        contract = SCHEMA.file("connector-contract.json")
        self.assertIn("costUsd", contract["usage"]["shape"]["usage"])
        self.assertEqual({"name", "contentType", "content", "url"}, set(contract["files"]["shape"]["files"][0]))


    def test_an_action_names_its_refusals_once_each_in_words(self):
        description = copy.deepcopy(DESCRIPTION)
        description["operations"][1]["refuses"] = [
            {"status": "REJECTED", "reason": "SIGNED_OUT", "when": "the account was signed out of the shop"},
            {"status": "NOT_FOUND", "reason": "SIGNED_OUT", "when": " "},
            {"status": "UNAVAILABLE", "reason": "DOWN", "when": "the shop is down"}]
        said = " / ".join(p["what"] for p in build_connection.check(SCHEMA, description, ROUTES).problems)
        self.assertIn("names the refusal “SIGNED_OUT” twice", said)
        self.assertIn("says nothing of when the system refuses with “SIGNED_OUT”", said)
        self.assertIn("UNAVAILABLE", said, "UNAVAILABLE has no reasons")
        description["operations"][1]["refuses"] = [
            {"status": "REJECTED", "reason": "SIGNED_OUT", "when": "the account was signed out of the shop"},
            {"status": "REJECTED", "reason": "CHANGED", "when": "the order changed meanwhile"}]
        self.assertEqual([], build_connection.check(SCHEMA, description, ROUTES).problems)
        self.assertEqual({"order.cancel": description["operations"][1]["refuses"]}, build_connection.refusals(description))
        self.assertIn("refuses:", build_connection.files(description, ROUTES)["connector.yaml"])

    def test_a_route_gives_only_a_reason_its_action_names(self):
        description = copy.deepcopy(DESCRIPTION)
        description["operations"][1]["refuses"] = [
            {"status": "REJECTED", "reason": "SIGNED_OUT", "when": "the account was signed out of the shop"}]
        refusing = "com.aglium.agentricos.runner.Refusal$"
        routes = copy.deepcopy(ROUTES)
        routes[1]["route"]["from"]["steps"] += [
            {"throwException": {"id": "orders.cancel.out", "exceptionType": refusing + "Rejected",
                                "message": "SIGNED_OUT: the shop signed the account out"}},
            {"throwException": {"id": "orders.cancel.late", "exceptionType": refusing + "Rejected",
                                "message": "LATE: the order has shipped"}},
            {"throwException": {"id": "orders.cancel.down", "exceptionType": refusing + "Unavailable",
                                "message": "DOWN: the shop does not answer"}}]
        warned = " / ".join(w["what"] for w in build_connection.check(SCHEMA, description, routes).warnings)
        self.assertNotIn("“SIGNED_OUT”", warned)
        self.assertIn("refuses “order.cancel” with the reason “LATE”, which the description does not name under REJECTED", warned)
        self.assertIn("it names: REJECTED_SIGNED_OUT (the account was signed out of the shop)", warned)
        self.assertIn("gives the reason “DOWN” with UNAVAILABLE, which takes none", warned)

    STAND_IN = {"address": "orders.base-url",
                "operations": {"order.get": {"arguments": {"id": "A-1"},
                                             "answer": {"status": 200, "body": {"id": "A-1", "state": "PAID", "amount": 12}}},
                               "order.cancel": {"answer": {"status": 200, "body": {"id": "A-1", "state": "CANCELLED"}},
                                                "twice": {"status": 409, "body": {"error": "already cancelled"}}}}}

    def test_a_stand_in_is_checked_against_its_schema_and_the_description(self):
        self.assertEqual([], build_connection.check(SCHEMA, DESCRIPTION, ROUTES, self.STAND_IN).problems)
        written = build_connection.files(DESCRIPTION, ROUTES, self.STAND_IN)
        self.assertIn("stand-in.yaml", written)
        self.assertIn("already cancelled", written["stand-in.yaml"])
        self.assertNotIn("stand-in.yaml", build_connection.files(DESCRIPTION, ROUTES))
        wrong = copy.deepcopy(self.STAND_IN)
        wrong["address"] = "orders.url"
        wrong["operations"]["order.refund"] = {"answer": {"status": 200}}
        wrong["operations"]["order.cancel"]["refuses"] = [{"reason": "SHIPPED", "status": 409}]
        wrong["operations"]["order.get"]["answer"]["bodyFile"] = "answers/order.json"
        wrong["operations"]["order.get"]["twice"] = {"status": 200}
        report = build_connection.check(SCHEMA, DESCRIPTION, ROUTES, wrong)
        said = " / ".join(p["where"] + ": " + p["what"] for p in report.problems)
        self.assertIn("puts the stand-in's address into “orders.url”", said)
        self.assertIn("standIn.operations[order.refund]: is not an action the description offers", said)
        self.assertIn("answers the refusal “SHIPPED”, which the description does not name for “order.cancel”", said)
        self.assertIn("standIn.operations.order.get.answer", said, "a body given whole and as a file is refused")
        self.assertIn("only reads, so a repeat is never judged", " / ".join(w["what"] for w in report.warnings))

    def test_which_situations_will_run_is_said_without_running_anything(self):
        description = copy.deepcopy(DESCRIPTION)
        description["operations"][1]["refuses"] = [
            {"status": "REJECTED", "reason": "SHIPPED", "when": "the order has shipped"}]
        told = build_connection.contract_set(SCHEMA, description)
        self.assertIn("Not run yet: 10 situations will be run", told["said"])
        self.assertIn("and 6 will stay unchecked", told["said"])
        self.assertIn("There is no stand-in", told["said"])
        cancel = told["operations"][1]
        self.assertEqual("Cancel an order", cancel["operation"])
        self.assertIn("The sign-in is refused", cancel["willRun"])
        self.assertEqual(["All is well", "What was asked for reaches the system", "A command is repeated with the same idempotency key",
                          "A refusal the connection names comes through: the order has shipped"],
                         [u["said"] for u in cancel["unchecked"]])
        stand_in = copy.deepcopy(self.STAND_IN)
        stand_in["operations"]["order.cancel"]["refuses"] = [{"reason": "SHIPPED", "status": 409, "body": {"error": "shipped"}}]
        told = build_connection.contract_set(SCHEMA, description, stand_in)
        self.assertEqual("Not run yet: all 16 situations will be run against a stand-in of the system when the "
                         "installation takes the connection.", told["said"])
        self.assertIn("checked by the test", build_connection.contract_set(
            SCHEMA, description, {"checkedBy": "tests/MailTest.java"})["said"].lower())

    def test_a_refused_sign_in_is_a_refusal_of_its_own(self):
        routes = copy.deepcopy(ROUTES)
        routes[0]["route"]["from"]["steps"].append(
            {"throwException": {"id": "orders.get.signed-out", "exceptionType": "com.aglium.agentricos.runner.Refusal$NotLetIn",
                                "message": "The shop did not accept the API key; enter it again on the connection's page"}})
        report = build_connection.check(SCHEMA, DESCRIPTION, routes)
        self.assertEqual([], report.problems)
        routes[0]["route"]["from"]["steps"][-1]["throwException"]["message"] = "SIGNED_OUT: enter the key again"
        self.assertIn("gives the reason “SIGNED_OUT” with a refused sign-in, which takes none",
                      " / ".join(w["what"] for w in build_connection.check(SCHEMA, DESCRIPTION, routes).warnings))

CALCULATION = {
    "name": "What a company is worth",
    "lines": [
        {"key": "company", "name": "Company", "given": True, "type": "text", "example": "Example Ltd"},
        {"key": "profit", "name": "Profit", "given": True, "type": "money", "example": 100},
        {"key": "multiple", "name": "Multiple", "given": True, "type": "times", "example": 8},
        {"key": "worth", "name": "Worth", "type": "money", "formula": "profit * multiple"},
    ],
}


class Calculation(unittest.TestCase):
    def problems(self, calculation):
        return " / ".join(p["what"] for p in build_calculation.check(SCHEMA, calculation).problems)

    def test_a_calculation_with_a_line_of_words_is_ready(self):
        self.assertEqual("", self.problems(CALCULATION))
        self.assertIn("type: text", build_calculation.calculation_yaml(CALCULATION))

    def test_a_line_of_words_is_given_with_one_value(self):
        for change in ({"given": False, "formula": "profit"}, {"columns": True}, {"check": True}, {"assumption": True}):
            calculation = copy.deepcopy(CALCULATION)
            calculation["columns"] = [{"key": 2025}]
            calculation["lines"][0].update(change)
            self.assertIn("holds words", self.problems(calculation), change)

    def test_a_type_the_schema_does_not_know(self):
        calculation = copy.deepcopy(CALCULATION)
        calculation["lines"][0]["type"] = "words"
        self.assertIn("lines[0]", json.dumps(build_calculation.check(SCHEMA, calculation).problems))

    def test_lines_named_twice_and_nothing_worked_out(self):
        calculation = copy.deepcopy(CALCULATION)
        calculation["lines"][3] = dict(calculation["lines"][2])
        said = self.problems(calculation)
        self.assertIn("Two lines are called multiple", said)
        self.assertIn("No line is worked out", said)

    def test_a_line_of_a_model_names_its_cell(self):
        calculation = {"name": "Model", "workbook": "model.xlsx",
                       "lines": [{"key": "company", "name": "Company", "given": True, "type": "text", "cell": "Inputs!C3"},
                                 {"key": "worth", "name": "Worth", "type": "money"}]}
        self.assertIn("names no cell", self.problems(calculation))


PLAN = {
    "key": "orderThanks", "name": "Thank a customer for a paid order", "start": "read",
    "steps": [
        {"id": "read", "name": "Read the order", "block": "callConnector",
         "fields": {"connector": "orders", "operation": "order.get", "arg.id": "${subjectId}", "resultVariable": "order"},
         "next": "big", "onError": {"NOT_FOUND": "gone"}, "byHandMinutes": 1},
        {"id": "big", "name": "Is it a big order?", "choose": [{"when": "${order.total > 100}", "to": "ask"}, {"otherwise": True, "to": "write"}]},
        {"id": "ask", "name": "Ask what to add", "block": "runAgent", "fields": {"agent": "order-reader", "input.order": "${order}"}, "next": "write"},
        {"id": "write", "name": "Write the thanks", "block": "writeText", "fields": {"template": "order-thanks", "resultVariable": "letter"},
         "next": "approve", "byHandMinutes": 3},
        {"id": "approve", "name": "Send the thanks?", "approval": True, "next": "done", "timer": {"after": "P2D", "to": "late"}},
        {"id": "late", "name": "Nobody decided", "block": "escalate", "fields": {"reason": "Nobody decided whether to thank them"}, "next": "done"},
        {"id": "gone", "name": "The order is gone", "block": "conclude", "fields": {"outcome": "SKIPPED", "reason": "The order could not be read"}, "next": "done"},
        {"id": "done", "end": True},
    ],
}


class Workflow(unittest.TestCase):
    def test_files_an_event_or_a_connection_brought_are_read_by_the_workflow(self):
        plan = copy.deepcopy(PLAN)
        plan["steps"][0]["fields"]["arg.report"] = "${event.files[0].id}"
        plan["steps"][2]["fields"]["input.file"] = "${order.files[0].id}"
        self.assertEqual([], build_workflow.check(SCHEMA, plan).problems)

    def test_a_well_made_plan_becomes_one_process(self):
        report = build_workflow.check(SCHEMA, PLAN)
        self.assertEqual([], report.problems, report.problems)
        xml = build_workflow.bpmn(SCHEMA, PLAN, "orders-care")
        root = ElementTree.fromstring(xml)
        processes = list(root.iter("{http://www.omg.org/spec/BPMN/20100524/MODEL}process"))
        self.assertEqual(["orderThanks"], [p.get("id") for p in processes])
        self.assertIn('flowable:async="true"', xml)
        self.assertIn('default="f', xml)

    def test_a_step_says_what_a_person_does_when_its_case_goes_to_people(self):
        plan = copy.deepcopy(PLAN)
        plan["steps"][2]["forPeople"] = "Ask the customer what to add & write it into the order"
        xml = build_workflow.bpmn(SCHEMA, plan, "orders-care")
        self.assertIn('agentric:forPeople="Ask the customer what to add &amp; write it into the order"', xml)
        ElementTree.fromstring(xml)

    def problems(self, plan, known=None):
        return " / ".join(p["what"] for p in build_workflow.check(SCHEMA, plan, known).problems)

    def test_a_value_used_before_it_is_worked_out_on_every_way(self):
        plan = copy.deepcopy(PLAN)
        plan["steps"][3]["fields"]["text"] = "{{workflow.decision.summary}}"
        report = build_workflow.check(SCHEMA, plan)
        self.assertEqual([], report.problems, "set on some ways: a question the installation holds a change back on")
        self.assertIn("uses “decision”, which is worked out on some ways to this step and not on others",
                      " / ".join(w["what"] for w in report.warnings))
        plan["steps"][3]["fields"]["text"] = "${values.none(decision) ? 'none' : decision.summary}"
        self.assertNotIn("“decision”", " / ".join(w["what"] for w in build_workflow.check(SCHEMA, plan).warnings),
                         "a read asked about first is not judged")
        plan = copy.deepcopy(PLAN)
        plan["steps"][0]["fields"]["arg.note"] = "${letter}"
        self.assertIn("uses “letter” before anything sets it: on no way to this step", self.problems(plan))

    def test_a_connections_value_no_step_reads_and_a_detail_the_answer_does_not_have_are_refused(self):
        known = {"operations": {"orders": {"order.get": {"name": "order.get", "kind": "read",
                                                        "result": {"id": None, "status": None, "total": None}}},
                                "crm": {"customer.get": {"name": "customer.get", "kind": "read"}}}}
        plan = copy.deepcopy(PLAN)
        self.assertEqual("", self.problems(plan, known))
        plan["steps"][3]["fields"]["text"] = "Thanks for {{connector.orders.order.id}}, {{connector.crm.customer.name}}"
        said = self.problems(plan, known)
        self.assertIn("puts in “customer” of the connection “crm”, and no step of this workflow reads it", said)
        self.assertNotIn("“order” of the connection “orders”", said, "what a step reads may be put in")
        plan = copy.deepcopy(PLAN)
        plan["steps"][1]["choose"][0]["when"] = "${order.amount > 100}"
        self.assertIn("looks at “amount” of what “Read the order” gave as “order”, and it has no such detail, so it is "
                      "always empty and the installation refuses the workflow. It has: id, status, total",
                      self.problems(plan, known))
        self.assertEqual("", self.problems(plan), "without the description it cannot be told")
        plan["steps"][1]["choose"][0]["when"] = "${order.total.intValue() > 100}"
        self.assertEqual("", self.problems(plan, known), "a method of a detail is no detail")
        self.assertEqual("orderLines", build_workflow.entity_of("order.lines.get"))

    def test_an_error_the_step_never_ends_with(self):
        plan = copy.deepcopy(PLAN)
        plan["steps"][3]["onError"] = {"NOT_FOUND": "gone"}
        self.assertIn("never ends with NOT_FOUND", self.problems(plan))

    def test_a_required_field_left_out(self):
        plan = copy.deepcopy(PLAN)
        del plan["steps"][0]["fields"]["operation"]
        self.assertIn("needs operation", self.problems(plan))

    def test_a_step_nothing_leads_to(self):
        plan = copy.deepcopy(PLAN)
        plan["steps"].append({"id": "lost", "name": "Lost", "block": "escalate", "next": "done"})
        self.assertIn("Nothing leads to this step", self.problems(plan))

    def test_an_expression_the_engine_cannot_read(self):
        plan = copy.deepcopy(PLAN)
        plan["steps"][0]["fields"]["reason"] = "${'order ' += subjectId}"
        self.assertIn("texts are not joined with +=", self.problems(plan))
        plan["steps"][0]["fields"]["reason"] = "${subjectId == 'a' && subjectId != 'b'}"
        self.assertNotIn("cannot be read by the engine", self.problems(plan))

    def test_names_the_installation_does_not_have(self):
        known = {"connections": {"orders": {"order.get": "read"}}, "agents": set(), "texts": {"order-thanks"}}
        self.assertIn("There is no agent “order-reader”", self.problems(PLAN, known))

    def warnings(self, plan, known=None):
        return " / ".join(p["what"] for p in build_workflow.check(SCHEMA, plan, known).warnings)

    def sending(self, on_error):
        plan = copy.deepcopy(PLAN)
        plan["steps"][4]["next"] = "send"
        plan["steps"].insert(5, {"id": "send", "name": "Send the thanks", "block": "callConnector",
                                 "fields": {"connector": "mail", "operation": "message.send", "arg.to": "${subjectId}"},
                                 "next": "done", "onError": on_error})
        return plan

    def test_needs_approval_led_anywhere_but_to_an_approval_step_is_warned_about(self):
        for on_error in ({"APPROVAL_REQUIRED": "late", "DENIED": "late"}, {"*": "late"}):
            self.assertIn("the action is never carried out", self.warnings(self.sending(on_error)), on_error)
        for on_error in ({"APPROVAL_REQUIRED": "approve"}, {"DENIED": "late"}):
            self.assertNotIn("never carried out", self.warnings(self.sending(on_error)), on_error)
        # a read never waits for approval, so its way for every error is left alone
        plan = self.sending({"*": "late"})
        self.assertNotIn("never carried out", self.warnings(plan, {"connections": {"mail": {"message.send": "read"}}}))

    def reading_claims(self, read):
        plan = copy.deepcopy(PLAN)
        next(s for s in plan["steps"] if s["id"] == "late")["fields"]["reason"] = read
        return plan

    def test_a_claim_the_agent_never_gives_is_refused_and_one_it_is_not_told_to_give_is_warned_about(self):
        read = "${decision.claimed.total}"
        self.assertIn("gives no claims", self.problems(self.reading_claims(read), {"claims": {"order-reader": None}}))
        self.assertIn("may be empty", self.warnings(self.reading_claims(read), {"claims": {"order-reader": ["discount"]}}))
        self.assertNotIn("claimed", self.warnings(self.reading_claims(read), {"claims": {"order-reader": ["total"]}}))
        # an agent not known, or one filling in a table, is not judged here
        self.assertNotIn("claimed", self.problems(self.reading_claims(read), {"claims": {}}))
        plan = self.reading_claims(read)
        plan["steps"][2]["fields"]["table"] = "order-lines"
        self.assertNotIn("claimed", self.problems(plan, {"claims": {"order-reader": None}}))


    REFUSING = {"connections": {"orders": {"order.get": "read", "order.cancel": "command"}},
                "refuses": {"orders": {"order.get": [
                    {"status": "NOT_FOUND", "reason": "ARCHIVED", "when": "the order was archived"},
                    {"status": "REJECTED", "reason": "SIGNED_OUT", "when": "the account was signed out"}]}}}

    def test_a_refusal_the_connection_names_is_a_way_out_of_its_own(self):
        plan = copy.deepcopy(PLAN)
        report = build_workflow.check(SCHEMA, plan, self.REFUSING)
        self.assertEqual([], report.problems)
        offered = " / ".join(w["what"] for w in report.warnings)
        self.assertIn("calls “orders.order.get”, which names refusals of its own: NOT_FOUND_ARCHIVED (the order was "
                      "archived), REJECTED_SIGNED_OUT (the account was signed out)", offered)
        plan["steps"][0]["onError"].update({"NOT_FOUND_ARCHIVED": "gone", "REJECTED_SIGNED_OUT": "late"})
        report = build_workflow.check(SCHEMA, plan, self.REFUSING)
        self.assertEqual([], report.problems)
        self.assertNotIn("names refusals of its own", " / ".join(w["what"] for w in report.warnings))
        xml = build_workflow.bpmn(SCHEMA, plan, "orders-care")
        self.assertIn('errorCode="REJECTED_SIGNED_OUT"', xml)
        ElementTree.fromstring(xml)

    def test_a_refusal_the_connection_does_not_name_is_refused(self):
        plan = copy.deepcopy(PLAN)
        plan["steps"][0]["onError"]["REJECTED_ARCHIVED"] = "gone"
        said = self.problems(plan, self.REFUSING)
        self.assertIn("“orders.order.get” never refuses with the reason ARCHIVED under REJECTED: the refusals it names "
                      "are NOT_FOUND_ARCHIVED (the order was archived), REJECTED_SIGNED_OUT", said)
        self.assertIn("Catch REJECTED for any such refusal", said)
        known = dict(self.REFUSING, refuses={"orders": {}})
        self.assertIn("it names no refusals of its own", self.problems(plan, known))
        report = build_workflow.check(SCHEMA, plan)
        self.assertEqual([], report.problems, "without the connection's description it cannot be told")
        self.assertIn("cannot be told here", " / ".join(w["what"] for w in report.warnings))
        plan["steps"][2]["onError"] = {"REJECTED_SIGNED_OUT": "gone"}
        self.assertIn("never ends with REJECTED_SIGNED_OUT", self.problems(plan), "only a call of a connection ends so")

VALUING = {
    "key": "valueCompany", "name": "Value a company", "start": "choose",
    "steps": [
        {"id": "choose", "name": "Choose the method", "block": "decide", "fields": {"rules": "valuationMethod"},
         "next": "value"},
        {"id": "value", "name": "Value the company", "run": "${decision.method}",
         "give": {"figures": "subjectId", "amount": "${event.amount}"}, "takeBack": {"valuation": "valuation"},
         "next": "report", "onError": {"*": "stuck"}},
        {"id": "report", "name": "Report the value", "run": "valuation-report", "give": {"valuation": "valuation"},
         "takeBack": {"report": "report"}, "next": "done"},
        {"id": "stuck", "name": "Could not value it", "block": "escalate", "fields": {"reason": "The valuation did not finish"},
         "next": "done"},
        {"id": "done", "end": True},
    ],
}
BPMN_NS = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
FLOWABLE_NS = "{http://flowable.org/bpmn}"


class WorkflowThatRunsAnother(unittest.TestCase):
    KNOWN = {"workflows": {"value-by-earnings", "value-by-assets", "valuation-report", "value-company"},
             "processes": {"valuation-report": "writeValuationReport", "value-company": "valueCompany"}}

    def check(self, plan, known=None):
        return build_workflow.check(SCHEMA, plan, self.KNOWN if known is None else known)

    def said(self, items):
        return " / ".join(i["what"] for i in items)

    def test_a_step_that_runs_another_workflow_is_written_as_the_schema_says(self):
        report = self.check(VALUING)
        self.assertEqual([], report.problems, report.problems)
        self.assertIn("worked out when the case gets here", self.said(report.warnings))
        root = ElementTree.fromstring(build_workflow.bpmn(SCHEMA, VALUING, "valuation"))
        calls = {c.get("id"): c for c in root.iter(BPMN_NS + "callActivity")}
        self.assertEqual("${decision.method}", calls["value"].get("calledElement"))
        self.assertEqual("valuation-report", calls["report"].get("calledElement"))
        given = [(i.get("source"), i.get("sourceExpression"), i.get("target")) for i in calls["value"].iter(FLOWABLE_NS + "in")]
        self.assertEqual([("subjectId", None, "figures"), (None, "${event.amount}", "amount")], given)
        back = [(o.get("source"), o.get("target")) for o in calls["value"].iter(FLOWABLE_NS + "out")]
        self.assertEqual([("valuation", "valuation")], back)
        boundaries = [b.get("attachedToRef") for b in root.iter(BPMN_NS + "boundaryEvent")]
        self.assertEqual(["value"], boundaries)
        self.assertEqual(set(), {e.tag for e in root.iter() if e.tag == BPMN_NS + "serviceTask" and e.get("id") in calls})

    def test_what_comes_back_is_known_to_the_steps_after_and_nothing_else(self):
        plan = copy.deepcopy(VALUING)
        plan["steps"][2]["give"] = {"valuation": "valuation", "notes": "${notes}"}
        self.assertIn("uses “notes”, which no step of the workflow sets", self.said(self.check(plan).problems))
        plan = copy.deepcopy(VALUING)
        plan["steps"][3]["fields"]["reason"] = "${valuation}"  # reached when the run did not finish
        self.assertIn("uses “valuation” before anything sets it", self.said(self.check(plan).problems))

    def test_a_workflow_that_is_not_published_itself_or_a_circle_is_refused(self):
        plan = copy.deepcopy(VALUING)
        plan["steps"][2]["run"] = "write-report"
        self.assertIn("There is no published workflow “write-report”", self.said(self.check(plan).problems))
        for itself in ("valueCompany", "value-company"):  # by its process or by its key as a workflow
            plan["steps"][2]["run"] = itself
            self.assertIn("a workflow cannot run itself", self.said(self.check(plan).problems))
        plan["steps"][2]["run"] = "valuation-report"
        known = dict(self.KNOWN, calls={"valuation-report": {"send-report"}, "send-report": {"value-company"}})
        self.assertIn("valueCompany → valuation-report → send-report → value-company", self.said(self.check(plan, known).problems))
        plan["steps"][2]["run"] = "not a key"
        self.assertIn("says which workflow to run", self.said(self.check(plan).problems))

    def test_nothing_taken_back_is_worth_knowing_and_values_are_handed_by_name_or_expression(self):
        plan = copy.deepcopy(VALUING)
        del plan["steps"][2]["takeBack"]
        self.assertIn("takes nothing back", self.said(self.check(plan).warnings))
        plan["steps"][2]["give"] = {"valuation": "the valuation"}
        self.assertIn("is handed a value here by its name", self.said(self.check(plan).problems))

    def test_a_workflow_that_is_run_reads_what_it_is_handed_and_nothing_else(self):
        plan = {"key": "writeValuationReport", "name": "Write the report", "start": "write", "given": ["valuation"],
                "steps": [{"id": "write", "name": "Write it", "set": {"report": "${valuation} ${figures}"}, "next": "done"},
                          {"id": "done", "end": True}]}
        problems = self.said(self.check(plan).problems)
        self.assertNotIn("“valuation”", problems)
        self.assertIn("uses “figures”, which no step of the workflow sets", problems)
        plan["given"] = ["valuation", "subjectId"]
        self.assertIn("is what every case starts with", self.said(self.check(plan).problems))
        plan["given"] = "valuation"
        self.assertIn("a list of names", self.said(self.check(plan).problems))

    def test_what_makes_the_case_the_case_is_neither_handed_nor_taken_back(self):
        plan = copy.deepcopy(VALUING)
        plan["steps"][2]["give"] = {"valuation": "valuation", "caseId": "${'another'}"}
        plan["steps"][2]["takeBack"] = {"subjectId": "report"}
        problems = self.said(self.check(plan).problems)
        self.assertIn("given the case's own caseId already", problems)
        self.assertIn("is what makes this case the case (subjectId)", problems)

    def test_a_workflow_named_by_several_expressions_is_refused(self):
        plan = copy.deepcopy(VALUING)
        plan["steps"][1]["run"] = "${decision.method}${'-v2'}"
        self.assertIn("one expression written ${...}, not several", self.said(self.check(plan).problems))
        plan["steps"][1]["run"] = " value-by-earnings "  # spaces around a key are taken away, as the core does
        self.assertEqual([], self.check(plan).problems)
        self.assertIn('calledElement="value-by-earnings"', build_workflow.bpmn(SCHEMA, plan))

    def test_an_error_way_to_the_next_step_takes_nothing_back(self):
        plan = copy.deepcopy(VALUING)
        plan["steps"][1]["onError"] = {"*": "report"}
        del plan["steps"][3]
        self.assertIn("uses “valuation”, which is worked out on some ways to this step and not on others",
                      self.said(self.check(plan).warnings))

    def test_a_step_that_runs_itself_is_still_checked_for_what_it_hands_over(self):
        plan = copy.deepcopy(VALUING)
        plan["steps"][2]["run"] = "valueCompany"
        plan["steps"][2]["give"] = {"valuation": "the valuation"}
        problems = self.said(self.check(plan).problems)
        self.assertIn("a workflow cannot run itself", problems)
        self.assertIn("is handed a value here by its name", problems)

    def test_names_are_not_checked_when_the_installation_could_not_say_its_workflows(self):
        self.assertEqual([], self.check(VALUING, {}).problems)

    def test_a_solution_runs_its_parts_in_order_and_a_part_needs_no_event(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "workflows"))
            report_plan = {"key": "writeValuationReport", "name": "Write the report", "start": "write", "given": ["valuation"],
                           "steps": [{"id": "write", "name": "Write it", "set": {"report": "${valuation}"}, "next": "done"},
                                     {"id": "done", "end": True}]}
            self.assertEqual([], build_workflow.check(SCHEMA, report_plan).problems)
            caller = copy.deepcopy(VALUING)
            caller["steps"][1]["run"] = "valuation-report"
            for plan in (caller, report_plan):
                with open(os.path.join(folder, "workflows", plan["key"] + ".bpmn20.xml"), "w") as f:
                    f.write(build_workflow.bpmn(SCHEMA, plan, "valuation"))
            solution = {"solution": "valuation", "caseTypes": [
                {"key": "value-company", "name": "Value a company", "process": "workflows/valueCompany.bpmn20.xml",
                 "processKey": "valueCompany", "startOn": ["company.asked"], "shadow": True},
                {"key": "valuation-report", "name": "Write a valuation report", "process": "workflows/writeValuationReport.bpmn20.xml",
                 "processKey": "writeValuationReport", "shadow": True}]}
            report = build_solution.check(SCHEMA, folder, solution, {"workflows": set(), "rules": {"valuationMethod"}})
            self.assertEqual([], report.problems, report.problems)
            self.assertNotIn("nothing will open a case", json.dumps(report.warnings))
            calls = build_solution.solution_calls(folder, solution)
            self.assertEqual({"value-company": {"valuation-report"}, "valuation-report": set()}, calls)
            ordered = build_solution.workflows_in_order(solution["caseTypes"], calls)
            self.assertEqual(["valuation-report", "value-company"], [c["key"] for c in ordered])

            solution["caseTypes"].pop()
            problems = json.dumps(build_solution.check(SCHEMA, folder, solution, {"workflows": set(), "rules": {"valuationMethod"}}).problems, ensure_ascii=False)
            self.assertIn("runs the workflow “valuation-report”, which neither the solution nor the installation has", problems)

            calls = {"value-company": {"valuation-report"}, "valuation-report": {"value-company"}}
            cases = [{"key": "value-company"}, {"key": "valuation-report"}]
            self.assertEqual(2, len(build_solution.workflows_in_order(cases, calls)))


POLICY = {"key": "ordersPolicy", "name": "Orders: what may be done without asking", "about": "What goes out by itself", "policy": True,
          "inputs": [{"label": "Operation", "looksAt": "operation"}, {"label": "Amount", "looksAt": "order.total", "type": "number"}],
          "rows": [{"when": ["message.send", {"compare": "> 100"}], "then": ["NEEDS_APPROVAL"], "why": "Big orders are looked at"},
                   {"when": ["message.send", None], "then": ["AUTO"], "why": "Small thanks go by themselves"}]}


class Rules(unittest.TestCase):
    def test_a_policy_becomes_one_decision(self):
        plan = copy.deepcopy(POLICY)
        self.assertEqual([], build_rules.check(SCHEMA, plan).problems)
        root = ElementTree.fromstring(build_rules.dmn(plan))
        decisions = [e.get("id") for e in root.iter() if e.tag.endswith("}decision")]
        self.assertEqual(["ordersPolicy"], decisions)

    def problems(self, plan):
        return " / ".join(p["what"] for p in build_rules.check(SCHEMA, plan).problems)

    def test_several_values_in_one_cell(self):
        plan = copy.deepcopy(POLICY)
        plan["rows"][0]["when"][1] = {"compare": "\"a\",\"b\""}
        self.assertIn("give each value a row of its own", self.problems(plan))

    def test_a_verdict_a_policy_does_not_have(self):
        plan = copy.deepcopy(POLICY)
        plan["rows"][1]["then"] = ["SEND"]
        self.assertIn("NEEDS_APPROVAL", self.problems(plan))

    def test_a_row_with_too_few_cells(self):
        plan = copy.deepcopy(POLICY)
        plan["rows"][1]["when"] = ["message.send"]
        self.assertIn("1 cells under when, for 2 columns", self.problems(plan))


class AgentOrder(unittest.TestCase):
    def test_an_agent_comes_after_the_agents_it_names(self):
        agents = [{"key": "lead", "helpers": [{"agent": "reader"}, "finder"], "whenStuck": {"senior": "senior"}},
                  {"key": "checker", "helpers": [{"agent": "reader"}]},
                  {"key": "reader"}, {"key": "finder"}, {"key": "senior", "checker": "checker"}]
        order = [a["key"] for a in build_solution.agents_in_order(agents)]
        for before, after in (("reader", "lead"), ("finder", "lead"), ("senior", "lead"), ("reader", "checker"), ("checker", "senior")):
            self.assertLess(order.index(before), order.index(after), order)
        self.assertEqual(sorted(order), sorted(a["key"] for a in agents))

    def test_a_circle_keeps_every_agent_once(self):
        agents = [{"key": "a", "helpers": ["b"]}, {"key": "b", "helpers": ["a"]}]
        self.assertEqual(["b", "a"], [a["key"] for a in build_solution.agents_in_order(agents)])


class Solution(unittest.TestCase):
    def test_a_solution_and_its_files(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "workflows"))
            os.makedirs(os.path.join(folder, "texts"))
            os.makedirs(os.path.join(folder, "rules"))
            with open(os.path.join(folder, "workflows", "orderThanks.bpmn20.xml"), "w") as f:
                f.write(build_workflow.bpmn(SCHEMA, PLAN, "orders-care"))
            with open(os.path.join(folder, "texts", "order-thanks.txt"), "w") as f:
                f.write("Thank you for your order.\n")
            with open(os.path.join(folder, "rules", "policy.dmn"), "w") as f:
                f.write('<definitions xmlns="https://www.omg.org/spec/DMN/20191111/MODEL/" id="d" name="d" namespace="x">'
                        '<decision id="ordersPolicy" name="Orders policy"/></definitions>')
            solution = {
                "solution": "orders-care", "decisions": ["rules/policy.dmn"],
                "agents": [{"key": "order-reader", "instructions": "Decide.", "tools": ["orders.order.get"], "outcomes": ["ADD", "NOTHING"]}],
                "caseTypes": [{"key": "order-thanks", "name": "Thank a customer", "process": "workflows/orderThanks.bpmn20.xml",
                               "processKey": "orderThanks", "startOn": ["order.paid"], "policy": "ordersPolicy", "shadow": True}],
                "texts": [{"key": "order-thanks", "name": "Thanks for an order", "file": "texts/order-thanks.txt"}],
            }
            known = {"connections": {"orders": {"order.get": "read", "order.cancel": "command"}}}
            report = build_solution.check(SCHEMA, folder, solution, known)
            self.assertEqual([], report.problems, report.problems)

            wrong = copy.deepcopy(solution)
            wrong["agents"][0]["tools"] = ["orders.order.cancel"]
            wrong["agents"][0]["outcomes"] = ["ADD", False]
            wrong["caseTypes"][0]["processKey"] = "orderThank"
            problems = json.dumps(build_solution.check(SCHEMA, folder, wrong, known).problems, ensure_ascii=False)
            self.assertIn("outcomes[1]", problems)

    def test_a_calculation_of_a_solution_is_a_file_of_lines_or_a_model(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "calculations"))
            with open(os.path.join(folder, "calculations", "worth.yaml"), "w") as f:
                f.write(build_calculation.calculation_yaml(CALCULATION))
            solution = {"solution": "worth", "calculations": [{"key": "worth", "file": "calculations/worth.yaml"}]}
            self.assertEqual([], build_solution.check(SCHEMA, folder, solution, {}).problems)
            solution["calculations"][0]["file"] = "calculations/worth.txt"
            self.assertIn("written line by line", json.dumps(build_solution.check(SCHEMA, folder, solution, {}).problems))

    def test_a_workflow_of_a_solution_carries_its_scenarios(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "workflows"))
            with open(os.path.join(folder, "workflows", "orderThanks.bpmn20.xml"), "w") as f:
                f.write(build_workflow.bpmn(SCHEMA, PLAN, "orders-care"))
            case_type = {"key": "order-thanks", "process": "workflows/orderThanks.bpmn20.xml", "processKey": "orderThanks",
                         "startOn": ["order.paid"], "shadow": True}
            solution = {"solution": "orders-care", "caseTypes": [case_type]}
            here = {"agents": {"order-reader"}, "texts": {"order-thanks"}}
            self.assertIn("has no scenarios", json.dumps(build_solution.check(SCHEMA, folder, solution, here).warnings))

            case_type["scenarios"] = "scenarios/order-thanks.json"
            self.assertIn("are not in", json.dumps(build_solution.check(SCHEMA, folder, solution, here).problems))
            os.makedirs(os.path.join(folder, "scenarios"))
            with open(os.path.join(folder, "scenarios", "order-thanks.json"), "w") as f:
                f.write(build_scenarios.scenarios_json(SCENARIOS))
            report = build_solution.check(SCHEMA, folder, solution, here)
            self.assertEqual([], report.problems, report.problems)
            self.assertNotIn("scenario", json.dumps(report.warnings))

            # a JSON file is checked whole, against what the installation has
            wrong = copy.deepcopy(SCENARIOS)
            wrong["scenarios"][0]["world"]["connections"][0]["operation"] = "shop.order.get"
            with open(os.path.join(folder, "scenarios", "order-thanks.json"), "w") as f:
                json.dump(wrong, f)
            known = dict(here, connections={"orders": {"order.get": "read", "order.cancel": "command"}})
            self.assertIn("“shop”, which is not there", json.dumps(build_solution.check(SCHEMA, folder, solution, known).problems,
                                                                    ensure_ascii=False))
            with open(os.path.join(folder, "scenarios", "order-thanks.json"), "w") as f:
                f.write("scenarios:\n  - name: x\n")
            self.assertIn("not readable JSON", json.dumps(build_solution.check(SCHEMA, folder, solution, here).problems))

            # a YAML file is taken as it is, only checked for being there, and said to be proposed on its own
            with open(os.path.join(folder, "scenarios", "order-thanks.yaml"), "w") as f:
                f.write("scenarios:\n  - name: A paid order is thanked for\n")
            case_type["scenarios"] = "scenarios/order-thanks.yaml"
            report = build_solution.check(SCHEMA, folder, solution, here)
            self.assertEqual([], report.problems, report.problems)
            self.assertIn("propose_scenarios", json.dumps(report.warnings))

            # a tenant's own version of a workflow carries none
            case_type["tenantId"] = "t1"
            self.assertIn("carries no scenarios", json.dumps(build_solution.check(SCHEMA, folder, solution, here).problems))

SCENARIOS = {"scenarios": [
    {"name": "A paid order is thanked for",
     "situation": {"event": {"type": "order.paid", "subjectType": "order", "subjectId": "7", "payload": {"orderId": "7"}}},
     "world": {"connections": [{"operation": "orders.order.get", "answer": {"id": "7", "status": "PAID"}}],
               "agents": {"order-reader": {"decides": {"outcome": "ADD"}}}},
     "expect": {"ends": "done", "neverDone": ["orders.order.cancel"]}},
    {"name": "An order the shop cannot find is left to a person",
     "situation": {"event": {"type": "order.paid", "subjectId": "8"}},
     "world": {"connections": [{"operation": "orders.order.get", "refused": {"status": "NOT_FOUND", "message": "No order 8"}}]},
     "expect": {"ends": "person"}},
]}


class Scenarios(unittest.TestCase):
    KNOWN = {"connections": {"orders": {"order.get": "read", "order.cancel": "command"}}, "agents": {"order-reader"}}

    def problems(self, scenarios, known=None, plan=None):
        return " / ".join(p["what"] for p in build_scenarios.check(SCHEMA, scenarios, known, plan).problems)

    def warnings(self, scenarios, known=None, plan=None):
        return " / ".join(p["what"] for p in build_scenarios.check(SCHEMA, scenarios, known, plan).warnings)

    def test_well_made_scenarios_are_ready_with_or_without_the_installation(self):
        self.assertEqual("", self.problems(SCENARIOS))
        self.assertEqual("", self.problems(SCENARIOS, self.KNOWN))
        self.assertEqual("", self.problems(SCENARIOS["scenarios"]), "a list alone is taken as the scenarios")

    def test_the_schema_is_checked(self):
        wrong = copy.deepcopy(SCENARIOS)
        wrong["scenarios"][0]["expect"]["ends"] = "finished"
        del wrong["scenarios"][1]["situation"]
        said = self.problems(wrong)
        self.assertIn("one of: done, person, waiting, failed", said)
        self.assertIn("situation", said)
        self.assertTrue(self.problems({"scenarios": []}), "a workflow's scenarios are at least one")

    def test_names_are_unique(self):
        wrong = copy.deepcopy(SCENARIOS)
        wrong["scenarios"][1]["name"] = "a paid order is thanked for "
        self.assertIn("Two scenarios are called", self.problems(wrong))

    def test_a_refusal_with_a_reason_is_one_the_operation_names_under_that_status(self):
        known = dict(self.KNOWN, refuses={"orders": {"order.get": [
            {"status": "NOT_FOUND", "reason": "ARCHIVED", "when": "the order was archived"},
            {"status": "REJECTED", "reason": "SIGNED_OUT", "when": "the account was signed out"}]}})
        given = copy.deepcopy(SCENARIOS)
        refused = given["scenarios"][1]["world"]["connections"][0]["refused"]
        refused["reason"] = "ARCHIVED"
        self.assertEqual("", self.problems(given, known))
        refused["reason"] = "SIGNED_OUT"
        self.assertIn("has “orders.order.get” refused NOT_FOUND with the reason SIGNED_OUT, which it does not name under "
                      "NOT_FOUND: the reasons it names under NOT_FOUND are ARCHIVED", self.problems(given, known))
        refused.update(status="REJECTED", reason="LATE")
        self.assertIn("the reasons it names under REJECTED are SIGNED_OUT", self.problems(given, known))
        self.assertIn("it names no reasons", self.problems(given, dict(known, refuses={"orders": {}})))
        self.assertEqual("", self.problems(given, self.KNOWN), "without the descriptions the installation checks it")
        refused.update(status="UNAVAILABLE", reason="DOWN")
        self.assertTrue(self.problems(given), "UNAVAILABLE takes no reason")
        refused.update(status="NOT_FOUND", reason="archived")
        self.assertTrue(self.problems(given), "a reason is written in capitals")

    def test_a_scenario_says_what_it_has_to_come_to(self):
        wrong = copy.deepcopy(SCENARIOS)
        wrong["scenarios"][1]["expect"] = {}
        self.assertIn("says nothing the case has to come to", self.problems(wrong))
        wrong["scenarios"][1]["expect"] = {"actionsDone": []}
        self.assertIn("says nothing the case has to come to", self.problems(wrong))
        wrong["scenarios"][1]["expect"] = {"mostCost": 0.5}
        said = self.problems(wrong)
        self.assertIn("mostCost alone checks nothing", said)
        self.assertNotIn("lacks", said)

    def test_an_operation_answers_or_refuses_not_both(self):
        wrong = copy.deepcopy(SCENARIOS)
        wrong["scenarios"][1]["world"]["connections"][0]["answer"] = {"id": "8"}
        self.assertIn("both what it answers and that it refuses", self.problems(wrong))

    def test_nothing_has_to_be_done_and_never_done(self):
        wrong = copy.deepcopy(SCENARIOS)
        wrong["scenarios"][0]["expect"]["actionsDone"] = [{"operation": "orders.order.cancel"}]
        self.assertIn("has to be done and must never be done", self.problems(wrong))

    def test_names_are_checked_against_what_is_there(self):
        wrong = copy.deepcopy(SCENARIOS)
        wrong["scenarios"][0]["world"]["connections"][0]["operation"] = "orders.order.find"
        wrong["scenarios"][0]["world"]["agents"] = {"order-writer": {"real": True}}
        said = self.problems(wrong, self.KNOWN)
        self.assertIn("“orders” does not offer", said)
        self.assertIn("the agent “order-writer”, which is not there", said)
        self.assertEqual("", self.problems(wrong), "nothing is known: names are left to the installation")

    PLAN = {"key": "orderThanks", "steps": [
        {"id": "read", "block": "runAgent", "fields": {"agent": "order-reader"}},
        {"id": "handle", "block": "handleCase", "fields": {"agent": "case-handler", "checker": "goal-checker"}}]}

    def named(self):
        named = copy.deepcopy(SCENARIOS)
        for scenario in named["scenarios"]:
            scenario.setdefault("world", {})["agents"] = {
                "order-reader": {"decides": {"outcome": "ADD"}},
                "case-handler": {"moves": [{"reads": [{"operation": "orders.order.get", "arguments": {"id": "7"}}],
                                            "action": {"operation": "orders.order.cancel", "arguments": {"id": "7"}}},
                                           {"done": "the order is cancelled", "why": "the shop said so"}]},
                "goal-checker": {"checks": {"accepts": True}}}
        return named

    def test_every_agent_the_workflow_asks_is_named(self):
        said = self.problems(SCENARIOS, plan=self.PLAN)
        self.assertIn("does not say how the agent “case-handler” behaves", said)
        self.assertIn("as written (moves)", said)
        self.assertIn("“goal-checker” behaves, which the workflow asks to check", said)
        self.assertIn("would fail there instead of asking it", said)
        self.assertIn("“order-reader” behaves", said, "the second scenario names no agent at all")
        self.assertEqual("", self.problems(self.named(), plan=self.PLAN))
        self.assertEqual("", self.problems(self.named(), self.KNOWN, plan=self.PLAN))

    def test_each_agent_is_played_the_way_the_workflow_asks_it(self):
        wrong = self.named()
        agents = wrong["scenarios"][0]["world"]["agents"]
        agents["case-handler"] = {"decides": {"outcome": "DONE"}}
        agents["order-reader"] = {"moves": [{"done": "x"}]}
        agents["goal-checker"] = {"decides": {"outcome": "OK"}}
        agents["stranger"] = {"real": True}
        said = self.problems(wrong, plan=self.PLAN)
        self.assertIn("writes what it decides for the agent “case-handler”, but in this workflow it handles the case", said)
        self.assertIn("writes its moves for the agent “order-reader”, but in this workflow a step asks it to decide", said)
        self.assertIn("for the agent “goal-checker”, but in this workflow it checks a step", said)
        self.assertIn("“stranger”, which the workflow does not ask", said)
        wrong = self.named()
        wrong["scenarios"][0]["world"]["agents"]["order-reader"] = {"checks": {"accepts": True}}
        self.assertIn("writes what it says when it checks for the agent “order-reader”", self.problems(wrong, plan=self.PLAN))

    def test_an_agent_handling_the_case_through_blocks_is_asked_for_real(self):
        plan = copy.deepcopy(self.PLAN)
        plan["steps"][1]["fields"]["blocks"] = ["orders.order.cancel"]
        self.assertIn("cannot be written move by move", self.problems(self.named(), plan=plan))
        real = self.named()
        for scenario in real["scenarios"]:
            scenario["world"]["agents"]["case-handler"] = {"real": True}
        self.assertEqual("", self.problems(real, plan=plan))

    def test_agents_of_a_workflow_it_runs_are_not_refused(self):
        plan = copy.deepcopy(self.PLAN)
        plan["steps"].append({"id": "part", "run": "valuation"})
        named = self.named()
        named["scenarios"][0]["world"]["agents"]["valuer"] = {"real": True}
        named["scenarios"][0]["expect"]["mostCost"] = 0.5
        self.assertEqual("", self.problems(named, plan=plan))

    def test_moves_reads_and_new_expectations_are_checked(self):
        named = self.named()
        named["scenarios"][0]["situation"]["given"] = {"company": {"name": "Acme"}}
        named["scenarios"][0]["expect"] = {"actionsDone": [{"operation": "orders.order.get"}, {"operation": "orders.order.cancel"}],
                                           "inOrder": True, "neverAsked": ["any"],
                                           "readsDone": [{"operation": "orders.order.get", "arguments": {"id": "7"}, "times": 1}]}
        self.assertEqual("", self.problems(named, plan=self.PLAN))
        wrong = copy.deepcopy(named)
        wrong["scenarios"][0]["world"]["agents"]["case-handler"]["moves"][0]["reads"][0]["operation"] = "orders.order.find"
        wrong["scenarios"][0]["expect"]["readsDone"][0]["operation"] = "shop.order.get"
        said = self.problems(wrong, self.KNOWN, plan=self.PLAN)
        self.assertIn("“order.find”, which “orders” does not offer", said)
        self.assertIn("“shop”, which is not there", said)
        wrong = copy.deepcopy(named)
        wrong["scenarios"][0]["expect"]["approvalsAsked"] = ["orders.order.cancel"]
        self.assertIn("nobody is asked to approve anything (neverAsked: any), and lists approvals asked", self.problems(wrong))
        wrong["scenarios"][0]["expect"]["neverAsked"] = ["orders.order.cancel"]
        self.assertIn("has to be asked to approve “orders.order.cancel” and must never be", self.problems(wrong))
        wrong = copy.deepcopy(named)
        wrong["scenarios"][0]["expect"] = {"inOrder": True, "ends": "done"}
        self.assertIn("inOrder goes only with actionsDone", self.problems(wrong))
        only = copy.deepcopy(named)
        only["scenarios"][0]["expect"] = {"readsDone": [{"operation": "orders.order.get", "times": 0}]}
        self.assertEqual("", self.problems(only, plan=self.PLAN), "a read never made is something expected")

    def test_moves_that_run_out_are_warned_about(self):
        named = self.named()
        named["scenarios"][0]["world"]["agents"]["case-handler"]["moves"] = [{"write": "We look into it"}]
        self.assertIn("asked for one more, the scenario fails there", self.warnings(named, plan=self.PLAN))
        named["scenarios"][0]["world"]["agents"]["case-handler"]["moves"] = [{"ask": "Which year?"}]
        named["scenarios"][0]["world"]["people"] = {"answers": [{"takesOver": True}]}
        self.assertNotIn("asked for one more", self.warnings(named, plan=self.PLAN), "the person takes the case over")

    def test_files_are_read_one_way_each(self):
        files = copy.deepcopy(SCENARIOS)
        files["scenarios"][0]["situation"]["files"] = [
            {"name": "report.pdf", "contentType": "application/pdf", "pages": ["Revenue 2025: 1.2m"], "unreadPages": [2]},
            {"name": "scan.png", "failed": "The scan is too blurred to read"}, {"name": "big.pdf", "neverRead": True},
            {"name": "photo.jpg"}]
        files["scenarios"][0]["world"]["files"] = [{"name": "summary.docx"}]
        files["scenarios"][0]["world"]["settings"] = {"fallbackRate": 0.05, "region": "EU", "strict": True}
        self.assertEqual("", self.problems(files))
        wrong = copy.deepcopy(files)
        wrong["scenarios"][0]["situation"]["files"][1]["pages"] = ["x"]
        said = self.problems(wrong)
        self.assertIn("The file “scan.png” says what reading it gives and that reading it failed: say one of them", said)
        self.assertNotIn("cannot be", said, "said once, in plain words")
        wrong = copy.deepcopy(files)
        wrong["scenarios"][0]["world"]["files"][0]["unreadPages"] = [1]
        self.assertIn("unreadPages goes only with pages", self.problems(wrong))
        wrong["scenarios"][0]["world"]["files"][0] = {"name": "summary.docx", "unreadPages": [1], "neverRead": True}
        self.assertIn("unreadPages goes only with pages", self.problems(wrong))
        wrong = copy.deepcopy(files)
        wrong["scenarios"][0]["world"]["settings"] = {"rate": [1]}
        self.assertTrue(self.problems(wrong), "a detail is a text, a number or yes/no")
        wrong = copy.deepcopy(files)
        wrong["scenarios"][0]["situation"]["files"].append({"name": "report.pdf"})
        self.assertIn("names the file “report.pdf” twice in situation.files", self.warnings(wrong))

    def test_an_event_that_opens_no_case_expects_nothing_of_one(self):
        given = copy.deepcopy(SCENARIOS)
        given["scenarios"][1]["expect"] = {"opens": False}
        self.assertEqual("", self.problems(given), "opens alone is something expected")
        given["scenarios"][1]["expect"] = {"opens": False, "neverDone": ["orders.order.cancel"], "mostCost": 0}
        self.assertEqual("", self.problems(given))
        given["scenarios"][1]["expect"] = {"opens": True, "ends": "person"}
        self.assertEqual("", self.problems(given))
        given["scenarios"][1]["expect"] = {"opens": False, "ends": "person", "inOrder": True}
        said = self.problems(given)
        self.assertIn("expects the event to open no case (opens: false), so nothing runs, yet says what the case does "
                      "(ends, inOrder): beside opens: false only neverDone, mostCost and covers may be said", said)
        self.assertEqual(1, len(build_scenarios.check(SCHEMA, given).problems), "said once, in plain words")

    def test_a_person_may_change_values_while_approving_and_take_the_case_over(self):
        given = copy.deepcopy(SCENARIOS)
        given["scenarios"][0]["world"]["people"] = {
            "approvals": {"orders.order.cancel": {"approve": {"changes": {"reason": "late", "refund.amount": 450},
                                                              "reason": "Half is fair"}},
                          "orders.order.get": "approve"},
            "answers": ["Yes", {"takesOver": True}], "takesOver": True}
        self.assertEqual("", self.problems(given, self.KNOWN))
        wrong = copy.deepcopy(given)
        wrong["scenarios"][0]["world"]["people"]["approvals"]["orders.order.cancel"] = {"approve": {"reason": "x"}}
        self.assertIn("or {approve: {changes: {name: value}, reason}}", self.problems(wrong))
        wrong["scenarios"][0]["world"]["people"] = {"answers": [{"takesOver": False}]}
        self.assertIn("is only ever true", self.problems(wrong))
        cancels = {"steps": [{"id": "a", "block": "runAgent", "fields": {"agent": "order-reader"}},
                             {"id": "c", "block": "callConnector", "fields": {"connector": "orders", "operation": "order.cancel",
                                                                             "arg.refund.amount": "${amount}"}}]}
        warned = self.warnings(given, plan=cancels)
        self.assertIn("change “reason” of “orders.order.cancel” while approving, but the workflow gives that action no "
                      "such value (refund)", warned)
        self.assertNotIn("refund.amount", warned)
        for unknown in ({"steps": [{"id": "c", "block": "callConnector", "fields": {"connector": "orders", "operation": "order.cancel", "arguments": "${cmd}"}}]},
                        {"steps": [{"id": "a", "block": "handleCase", "fields": {"agent": "order-reader"}}]},
                        {"steps": [{"id": "a", "block": "runAgent", "fields": {"agent": "order-reader"}}]}):
            self.assertNotIn("while approving", self.warnings(given, plan=unknown), "what it takes cannot be told")
        nobody = {"steps": [{"id": "c", "block": "callConnector", "fields": {"connector": "orders", "operation": "order.get"}}]}
        self.assertIn("the workflow asks no agent: there is nothing to take over from", self.warnings(given, plan=nobody))
        self.assertNotIn("take the case over", self.warnings(given, plan=cancels))

    def test_what_a_scenario_is_meant_to_check_is_one_of_the_workflows_situations(self):
        given = copy.deepcopy(SCENARIOS)
        given["scenarios"][1]["expect"]["covers"] = ["orderThanks/read/refused"]
        self.assertEqual("", self.problems(given))
        self.assertEqual("", self.warnings(given, {"obligations": {"orderThanks/read/refused"}}))
        self.assertIn("“orderThanks/read/refused”, which is not among the situations the workflow is obliged to have "
                      "checked: the run fails it", self.warnings(given, {"obligations": {"orderThanks/done/end"}}))
        wrong = copy.deepcopy(given)
        wrong["scenarios"][1]["expect"]["covers"] = ["the order is gone"]
        said = self.problems(wrong)
        self.assertIn("“the order is gone” is not the id of a situation the workflow is obliged to have checked", said)
        wrong["scenarios"][1]["expect"] = {"covers": ["orderThanks/read/refused"]}
        self.assertIn("(covers alone checks nothing of what the case does)", self.problems(wrong))
        alone = copy.deepcopy(given)
        alone["scenarios"][1]["expect"] = {"covers": ["orderThanks/read/refused"], "neverDone": ["orders.order.cancel"]}
        self.assertIn("only a scenario that says one of them counts as checking a situation", self.warnings(alone))
        alone["scenarios"][1]["expect"] = {"opens": False, "covers": ["orderThanks/start/notOpened"]}
        self.assertEqual("", self.problems(alone) + self.warnings(alone), "covers goes with opens: false")

    def test_details_the_workflow_does_not_read_are_warned_about(self):
        given = copy.deepcopy(SCENARIOS)
        given["scenarios"][0]["world"]["settings"] = {"fallbackRate": 0.05, "company.name": "Acme"}
        reads = {"steps": [{"id": "a", "fields": {"rate": "${settings.get(tenantId, 'fallbackRate')}",
                                                   "text": "{{settings.company.name}}"}}]}
        self.assertEqual("", self.warnings(given, plan=reads))
        self.assertEqual("", self.warnings(given, {"settings": {"fallbackRate", "company.name"}}, plan=reads))
        other = {"steps": [{"id": "a", "fields": {"rate": "${settings.fx}"}}]}
        warned = self.warnings(given, {"settings": {"fallbackRate"}}, plan=other)
        self.assertIn("“fallbackRate”, which the workflow does not read: it changes nothing in the run, unless a text", warned)
        self.assertIn("“company.name”, which the workflow does not read and the installation does not have", warned)
        self.assertIn("installation does not have: check its key",
                      self.warnings(given, {"settings": {"fallbackRate"}}),
                      "without the plan, only the installation's details tell")
        self.assertNotIn("does not read", self.warnings(given, {"settings": {"fallbackRate"}}))
        self.assertEqual("", self.warnings(given), "nothing to tell by")
        for unknown in ({"steps": [{"id": "a", "fields": {"rate": "${settings.get(tenantId, key)}"}}]},
                        {"steps": [{"id": "a", "run": "other"}]}):
            self.assertEqual("", self.warnings(given, plan=unknown), "what it reads cannot be told")

    def test_what_is_worth_knowing(self):
        said = copy.deepcopy(SCENARIOS)
        said["scenarios"][0]["world"]["agents"] = {"order-reader": {"real": True}}
        said["scenarios"][0]["world"]["connections"].append({"operation": "orders.order.get", "answer": {"id": "x"}})
        said["scenarios"][0]["expect"]["actionsDone"] = [{"operation": "orders.order.get"}]
        warned = self.warnings(said, self.KNOWN)
        self.assertIn("mostCost", warned)
        self.assertIn("only the first of them is ever taken", warned)
        self.assertIn("only reads", warned)

    def test_written_as_json_that_reads_back_as_given(self):
        written = build_scenarios.scenarios_json(SCENARIOS)
        self.assertEqual(SCENARIOS, json.loads(written))
        self.assertEqual(SCENARIOS, json.loads(build_scenarios.scenarios_json(SCENARIOS["scenarios"])))

if __name__ == "__main__":
    unittest.main()
