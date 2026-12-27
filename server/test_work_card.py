"""Work done once and accepted, on a card: checked and shown before anything goes, and only what was shown goes."""

import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agentric_os_mcp as server  # noqa: E402
import work_card  # noqa: E402

CARD = {
    "work": "The monthly report and invoice of contractor A to customer B",
    "when": "on the 1st of every month, for the month before",
    "doneWhen": "there is a report by working day and an invoice whose number and period agree",
    "sources": [{"what": "the task tracker", "connection": "tracker", "reads": ["tasks.done"]},
                {"what": "the calendar"}],
    "notToTake": ["tasks of other customers"], "ask": ["the amount", "days with nothing found"],
    "alone": ["put the documents together"], "withApproval": ["send them to customer B"],
    "never": ["change payment details", "invent work for an empty day"],
    "checks": ["the number and the period are the same in both"], "corrections": ["holidays are left out"],
    "accepted": [{"at": "2026-12-01", "origin": "made with an assistant in December", "acceptedBy": "customer B",
                  "answer": {"result": "Report for November. Pay to DE89 3704 0044 0532 0130 00, questions to ann@example.com"}}],
}
CONNECTIONS = [{"name": "tracker", "manifest": {"label": "Tasks", "operations": [{"name": "tasks.done", "kind": "query"}]}}]


class Card(unittest.TestCase):
    def installation(self, connections=CONNECTIONS):
        self.sent = []

        def call(method, path, body=None, query=None, timeout=None):
            if method == "POST":
                self.sent.append((path, body))
                return {"id": "l1", "status": "making"}
            if connections is None:
                raise server.Refused("not reached")
            return connections
        return mock.patch.object(server, "call", side_effect=call)

    def test_it_is_shown_whole_and_nothing_goes_before_the_yes(self):
        with self.installation():
            checked = server.check_work_card({"card": CARD})
            self.assertEqual([], self.sent)
            for said in ("on the 1st of every month", "tasks of other customers", "invent work for an empty day", "Report for November",
                         "accepted by customer B", "the calendar: **no connection covers it"):
                self.assertIn(said, checked["show"])
            self.assertEqual(["the calendar"], [one["what"] for one in checked["notCovered"]])
            self.assertEqual({"DE89 3704 0044 0532 0130 00", "ann@example.com"}, {one["text"] for one in checked["privateData"]})
            self.assertIn("Say first which sources", checked["tellTheUser"][0])
            self.assertTrue(any("neither right nor wrong" in line for line in checked["tellTheUser"]))
            server.make_workflow_from_card({"card": CARD, "shown": checked["shown"]})
        path, body = self.sent[0]
        self.assertEqual("/api/workflow-launches", path)
        self.assertEqual(CARD, body["card"])
        self.assertIn("the calendar: no connection covers it, so ask a person", body["description"])
        self.assertIn("tracker (tasks.done)", body["description"])
        # what was accepted is an example, not a part of what the workflow is made from
        self.assertNotIn("DE89", body["description"])

    def test_a_card_changed_since_it_was_shown_does_not_go(self):
        with self.installation():
            checked = server.check_work_card({"card": CARD, "byHandMinutes": 90})
            changed = copy.deepcopy(CARD)
            changed["alone"].append("send them to customer B")
            for given in ({"card": changed, "byHandMinutes": 90}, {"card": CARD, "byHandMinutes": 900}):
                with self.assertRaises(server.Refused) as refused:
                    server.make_workflow_from_card(dict(given, shown=checked["shown"]))
                self.assertIn("not the card the user saw", str(refused.exception))
        self.assertEqual([], self.sent)

    def test_what_is_not_said_is_asked_for(self):
        with self.installation():
            checked = server.check_work_card({"card": {"work": "A report", "accepted": []}})
            self.assertFalse(checked["canBeSent"])
            self.assertNotIn("shown", checked)
            self.assertEqual(2, len(checked["problems"]))
            with self.assertRaises(server.Refused):
                server.make_workflow_from_card({"card": {"work": "A report"}, "shown": "x"})
            with self.assertRaises(server.Refused):
                server.check_work_card({})
        self.assertEqual([], self.sent)

    def test_a_card_with_nothing_private_and_no_results_says_so(self):
        card = {"work": "Water the plants", "when": "every Monday", "doneWhen": "they are watered"}
        with self.installation(None):
            checked = server.check_work_card({"card": card})
        self.assertEqual([], checked["privateData"])
        self.assertIn("could not be read", checked["tellTheUser"][0])
        self.assertTrue(any("nothing to be compared with" in line for line in checked["tellTheUser"]))
        self.assertTrue(any("found nothing, which does not mean there is none" in line and "read all of it themself" in line
                            for line in checked["tellTheUser"]))
        self.assertNotIn("was found in it", " ".join(checked["tellTheUser"]))

    def test_dates_and_periods_are_not_private_and_numbers_of_accounts_are(self):
        found = work_card.private_data(dict(CARD, accepted=[], work="From 2026-12-01 to 2026-12-31, on 01-12-2026 and 01.12.2026 at 09:00, "
                                            "2026-12-01 2026-12-31, call +49 30 1234 5678, card 4111 1111 1111 1111"))
        self.assertEqual(["+49 30 1234 5678", "4111 1111 1111 1111"], sorted(one["text"] for one in found))

    def private(self, text):
        return work_card.private_in([("The work", text)])

    def test_phones_are_found_the_way_people_write_them(self):
        for phone in ("8 916 123-45-67", "8 (916) 123-45-67", "89161234567", "030 12345678", "(030) 12345678", "+7 916 123-45-67", "212-555-0142"):
            self.assertEqual([("a phone number", phone)], [(one["kind"], one["text"].strip()) for one in self.private("Call %s before noon" % phone)], phone)

    def test_passwords_and_keys_are_found_however_they_are_said_and_never_go(self):
        for said in ("the password is hunter2", "the password is swordfish", "password: abc", "пароль qwerty123", "пароль: лето", "Пароль — зима24",
                     "client_secret=Zx81kk", '"client_secret": "Zx81kk"', "clientSecret: Zx81kk", "Authorization: Bearer abcDEF123456.xyz",
                     "use aos_4f9aK2mm01", "-----BEGIN PRIVATE KEY-----\nMIIE\n-----END PRIVATE KEY-----", "https://ann:s3cret@files.example.com/x",
                     "api key: 12ab34cd", "token 9f8a7b6c5d"):
            found = self.private(said)
            self.assertEqual([work_card.SECRET], [one["kind"] for one in found], said)
            self.assertTrue(found[0]["text"].endswith("…"), said)
            with self.installation():
                checked = server.check_work_card({"card": dict(CARD, work="The report; " + said)})
                self.assertFalse(checked["canBeSent"], said)
                self.assertNotIn("shown", checked)
                self.assertIn("never sent", checked["problems"][0])
                with self.assertRaises(server.Refused):
                    server.make_workflow_from_card({"card": dict(CARD, work="The report; " + said), "shown": "x"})
            self.assertEqual([], self.sent)

    def test_ordinary_words_about_passwords_do_not_stop_a_card(self):
        for said in ("ask Ann for the password", "the password is not written down", "bearer certificates", "the key question", "token economy",
                     "пароль спросить у Анны", "пароль от почты", "basic information", "a secret report"):
            self.assertNotIn(work_card.SECRET, [one["kind"] for one in self.private(said)], said)

    def test_the_name_of_a_field_says_what_is_in_it(self):
        found = work_card.private_in([("Accepted results", {"clientSecret": "plain", "Password": "one", "contact": {"phone": "12-34", "lastName": "Smith"},
                                                            "bank": {"accountNumber": 1234}, "hours": 152, "inputTokens": 12, "name": "Report"})])
        self.assertEqual({("clientSecret", work_card.SECRET), ("Password", work_card.SECRET), ("phone", "a phone number"),
                          ("lastName", "a person's name"), ("accountNumber", "bank details")}, {(one["field"], one["kind"]) for one in found})

    def test_everything_that_goes_is_shown(self):
        card = copy.deepcopy(CARD)
        card["sources"].append({"what": "the archive", "connection": "nobody", "reads": ["old.list"]})
        card["accepted"][0].update({"why": "it was paid", "event": {"type": "month.ended", "payload": {"month": 11}}, "answers": ["leave Friday out"],
                                    "reads": [{"connector": "tracker", "operation": "tasks.done", "arguments": {"month": 11}, "result": {"total": 152}}],
                                    "files": [{"name": "hours.csv", "pages": ["one page"]}]})
        card["accepted"][0]["answer"]["actions"] = [{"connector": "mail", "operation": "message.send", "values": {"to": "customer B"}}]
        with self.installation():
            show = server.check_work_card({"card": card, "byHandMinutes": 90, "byHandRole": "accountant"})["show"]

        def leaves(value):
            for one in value.values() if isinstance(value, dict) else value if isinstance(value, list) else []:
                yield from leaves(one)
            if not isinstance(value, (dict, list)):
                yield str(value)
        for said in list(leaves(card)) + ["90 minutes", "accountant", work_card.ADDED]:
            self.assertIn(said, show)

    def test_a_part_no_card_has_is_refused_inside_a_source_and_a_result_too(self):
        for spoil in (lambda c: c["sources"][0].update(note="secretly"), lambda c: c["accepted"][0].update(note="secretly"),
                      lambda c: c["accepted"][0]["answer"].update(note="secretly"),
                      lambda c: c["accepted"][0].update(reads=[{"connector": "tracker", "operation": "tasks.done", "result": 1, "note": "secretly"}]),
                      lambda c: c["accepted"][0]["answer"].update(actions=[{"connector": "a", "operation": "b", "note": "secretly"}])):
            card = copy.deepcopy(CARD)
            spoil(card)
            with self.installation():
                checked = server.check_work_card({"card": card})
            self.assertFalse(checked["canBeSent"])
            self.assertIn("“note”", checked["problems"][0])

    def test_a_result_of_a_later_time_goes_as_an_example_only_as_it_was_shown(self):
        one = {"key": "monthly-report", "at": "2027-01-01", "origin": "by hand", "answer": {"result": "152 hours, call 030 12345678"}}
        with self.installation():
            checked = server.check_outside_example(one)
            self.assertEqual([], self.sent)
            for said in ("monthly-report", "2027-01-01", "by hand", "152 hours"):
                self.assertIn(said, checked["show"])
            self.assertEqual(["030 12345678"], [found["text"] for found in checked["privateData"]])
            for given in (dict(one, shown="x"), dict(one, origin="by Ann", shown=checked["shown"]), dict(one, key="other", shown=checked["shown"])):
                with self.assertRaises(server.Refused) as refused:
                    server.add_outside_example(given)
                self.assertIn("not what the user saw", str(refused.exception))
            with self.assertRaises(server.Refused):
                server.add_outside_example(dict(one, answer={"password": "x"}, shown=checked["shown"]))
            self.assertFalse(server.check_outside_example(dict(one, answer={"result": "the password is hunter2"}))["canBeSent"])
            self.assertEqual([], self.sent)
            server.add_outside_example(dict(one, shown=checked["shown"]))
        self.assertEqual([("/api/examples/outside", one)], self.sent)

    def test_an_exam_says_what_could_not_be_checked_apart(self):
        said = server.exam({"status": "done", "done": 2, "examples": 2, "before": {"right": 1, "of": 1}, "after": {"right": 1, "of": 1},
                            "verdict": "same", "notChecked": 1})
        self.assertEqual("same: right in 1 of 1, it was 1", said["result"])
        self.assertIn("neither right nor wrong", said["notCheckedExamples"])
        said = server.exam({"status": "done", "done": 1, "examples": 1, "after": {"right": 0, "of": 0}, "notChecked": 1})
        self.assertIn("on none of the examples", said["result"])


class FinalFile(unittest.TestCase):
    def installation(self, statuses, closed=True):
        self.calls = []
        left = list(statuses)

        def call(method, path, body=None, query=None, timeout=None):
            self.calls.append((method, path, body))
            if method == "GET" and not path.endswith("/files"):
                return {"opsCase": {"closed": closed}}
            if method == "GET":
                return [{"id": "f9", "name": "Final.docx", "status": left.pop(0) if len(left) > 1 else left[0]}]
            return {"id": "x1", "toDecide": 1}
        return mock.patch.multiple(server, call=mock.Mock(side_effect=call), send_file=mock.Mock(return_value={"id": "f9"}))

    def test_it_is_given_read_and_compared(self):
        with self.installation(["reading", "read"]), mock.patch.object(server.time, "sleep"):
            self.assertEqual("x1", server.compare_final_file({"caseId": "c1", "path": "/x/Final.docx"})["id"])
        self.assertEqual(("POST", "/api/cases/c1/final-files", {"file": "f9"}), self.calls[-1])

    def test_one_that_is_read_for_long_is_not_given_twice(self):
        with self.installation(["reading"]), mock.patch.object(server, "FINAL_FILE_SECONDS", -1):
            answer = server.compare_final_file({"caseId": "c1", "path": "/x/Final.docx"})
        self.assertEqual("f9", answer["file"])
        self.assertIn("with `file` instead of `path`", answer["said"])
        self.assertNotIn("POST", [method for method, _, _ in self.calls])
        with self.assertRaises(server.Refused):
            server.compare_final_file({"caseId": "c1"})

    def test_nothing_is_given_to_a_case_that_goes_on(self):
        with self.installation(["read"], closed=False):
            with self.assertRaises(server.Refused) as refused:
                server.compare_final_file({"caseId": "c1", "path": "/x/Final.docx"})
            server.send_file.assert_not_called()
        self.assertIn("has not ended yet", str(refused.exception))

    def test_only_what_the_user_answered_goes(self):
        with self.installation(["read"]):
            server.decide_final_file({"caseId": "c1", "comparison": "x1", "differences": [{"n": 2, "rule": False}]})
        self.assertEqual([("POST", "/api/cases/c1/final-files/x1/decisions", {"differences": [{"n": 2, "rule": False}]})], self.calls)


if __name__ == "__main__":
    unittest.main()
