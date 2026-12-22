"""Building a connection that tells of events: how its system hands out many at once is in its stand-in, or it is said
in plain words what is missing.

CHAT is a connection that pulls messages with a cursor. It is the one put through the connections' program's own
contract check (contract <folder>) when what the plugin builds is tried on it: write_connection writes the folder.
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
import build_batch  # noqa: E402
import build_connection  # noqa: E402
import schema_files  # noqa: E402

SCHEMA = schema_files.Schema()

CHAT = {
    "connector": "desk-chat", "label": "Desk chat", "description": "The chat on the shop's site",
    "configuration": ["desk-chat.base-url", "desk-chat.token"],
    "eventSources": [{"name": "desk-chat", "operation": "messages.poll", "events": ["message.received"],
                      "leavesOut": {"joined": "That somebody opened the chat, without writing"}}],
    "events": [{"type": "message.received", "about": "the chat", "label": "Somebody wrote",
                "description": "A visitor wrote in the chat", "fields": {"name": "who wrote", "text": "what they wrote"}}],
}

# every message of the answer, oldest first, and the place right after the last update of it
ALL = """. as $said | ($said.updates // []) as $all | {
  events: [ $all[] | select(.kind == "message") | {eventId: ("desk-chat:" + (.id | tostring)), type: "message.received",
            subjectType: "chat", subjectId: (.chat | tostring), occurredAt: .at, payload: {name: .name, text: .text}} ],
  nextCursor: (if ($all | length) > 0 then ($all[-1].id + 1 | tostring) else (property("deskCursor") // "") end),
  hasMore: false}"""
LAST_ONLY = ALL.replace("events: [ $all[] |", "events: [ $all[-1:][] |")


def routes(shape=ALL):
    return [{"route": {"id": "desk-chat.messages.poll", "from": {"uri": "direct:desk-chat.messages.poll", "steps": [
        {"setProperty": {"id": "desk-chat.poll.cursor", "name": "deskCursor", "simple": "${body[cursor]}"}},
        {"setHeader": {"id": "desk-chat.poll.query", "name": "CamelHttpQuery",
                       "simple": "limit=${body[limit]}&offset=${body[cursor]}"}},
        {"setHeader": {"id": "desk-chat.poll.key", "name": "Authorization", "simple": "Bearer {{desk-chat.token}}"}},
        {"setHeader": {"id": "desk-chat.poll.method", "name": "CamelHttpMethod", "constant": "GET"}},
        {"setBody": {"id": "desk-chat.poll.no-body", "simple": "${null}"}},
        {"toD": {"id": "desk-chat.poll.ask", "uri": "{{desk-chat.base-url}}/updates"}},
        {"setBody": {"id": "desk-chat.poll.answer", "jq": shape}}]}}}]


def update(number, chat, name, text, at):
    return {"status": 200, "body": {"updates": [
        {"id": number, "kind": "message", "chat": chat, "name": name, "text": text, "at": at}]}}


def message(number, chat, name, text):
    return {"type": "message.received", "eventId": "desk-chat:%d" % number, "subjectType": "chat", "subjectId": str(chat),
            "payload": {"name": name, "text": text}}


STAND_IN = {
    "address": "desk-chat.base-url",
    "operations": {"messages.poll": {"answer": update(41, 700, "Ann", "Is it in stock?", "2026-01-15T10:01:00Z")}},
    "events": {"desk-chat": {
        "asked": {"request": {"method": "GET", "path": "/updates"}, "nothing": {"status": 200, "body": {"updates": []}}},
        "ordinary": [
            {"said": "A visitor writes", "answer": update(41, 700, "Ann", "Is it in stock?", "2026-01-15T10:01:00Z"),
             "gives": message(41, 700, "Ann", "Is it in stock?")},
            {"said": "They write again", "answer": update(42, 700, "Ann", "And in blue?", "2026-01-15T10:02:00Z"),
             "gives": message(42, 700, "Ann", "And in blue?")},
            {"said": "Somebody else writes the same", "answer": update(43, 701, "Bob", "And in blue?", "2026-01-15T10:02:00Z"),
             "gives": message(43, 701, "Bob", "And in blue?")}],
        "unsupported": [{"said": "Somebody opens the chat", "leftOut": "joined", "answer": {"status": 200, "body": {"updates": [
            {"id": 44, "kind": "joined", "chat": 700, "name": "Ann", "at": "2026-01-15T10:03:00Z"}]}}}]}}}

# what a system's documentation says and no example shows: from which place it gives events, and how many at once
HANDS_OUT = {"from": {"query": "offset", "first": "${41+n}", "forgets": True}, "limit": {"query": "limit", "most": 100}}


def stand_in(batch=None):
    given = copy.deepcopy(STAND_IN)
    if batch is not None:
        given["events"]["desk-chat"]["batch"] = batch
    return given


def left_said(report):
    return " / ".join("%s %s: %s" % (x["where"], x["what"], x["toDo"]) for x in report.left)


class Asked(unittest.TestCase):

    def test_the_word_that_the_system_always_sends_a_detail_names_one_an_example_has_and_where_it_is_known_from(self):
        given, _ = build_batch.with_batches(SCHEMA, stand_in(HANDS_OUT))
        given["events"]["desk-chat"]["alwaysSent"] = {"updates[].name": "the system's guide, page Updates: every update names who wrote"}
        report = build_connection.check(SCHEMA, CHAT, routes(), given)
        self.assertEqual(report.problems, [])
        given["events"]["desk-chat"]["alwaysSent"] = {"updates[].nick": "the guide", "updates[].text": " "}
        said = json.dumps(build_connection.check(SCHEMA, CHAT, routes(), given).problems)
        self.assertIn("updates[].nick", said)
        self.assertIn("no ordinary example has it", said)
        self.assertIn("such as updates[].at, updates[].chat, updates[].id, updates[].kind, updates[].name, updates[].text", said)
        self.assertIn("say where it is known from", said)
        written = build_connection.files(CHAT, routes(), given)["stand-in.yaml"]
        self.assertIn("      updates[].nick: the guide", written)

    def test_the_batch_is_written_once_it_is_said_how_the_system_hands_events_out(self):
        whole, written = build_batch.with_batches(SCHEMA, stand_in(HANDS_OUT))
        batch = whole["events"]["desk-chat"]["batch"]
        self.assertEqual(batch["event"], {"id": "${41+n}", "kind": "message", "chat": 700, "name": "Ann",
                                          "text": "Is it in stock? ${n}", "at": "2026-01-15T10:0${n}:00Z"})
        self.assertEqual(batch["answer"], {"status": 200, "body": {"updates": "${events}"}})
        self.assertEqual(batch["gives"], {"type": "message.received", "subjectType": "chat", "subjectId": "700",
                                          "payload": {"name": "Ann", "text": "Is it in stock? ${n}"}})
        self.assertEqual(batch["from"], HANDS_OUT["from"])
        self.assertEqual(len(written), 1)
        report = build_connection.check(SCHEMA, CHAT, routes(), whole)
        self.assertEqual((report.problems, report.left), ([], []))
        told = build_connection.contract_set(SCHEMA, CHAT, whole)
        self.assertIn("Many events at once all arrive", json.dumps(told))
        self.assertNotIn("willFail", json.dumps(told))

    def test_how_a_system_hands_events_out_is_asked_for_never_guessed(self):
        same, written = build_batch.with_batches(SCHEMA, stand_in())
        self.assertEqual(written, [])
        self.assertNotIn("batch", same["events"]["desk-chat"])
        report = build_connection.check(SCHEMA, CHAT, routes(), same)
        self.assertEqual(report.problems, [])
        said = left_said(report)
        self.assertIn("does not pass its check", said)
        self.assertIn("“${41+n}”", said)
        self.assertIn("documentation", said)
        told = build_connection.contract_set(SCHEMA, CHAT, same)
        self.assertIn("2 will fail", told["said"])

    def test_a_connection_with_events_and_no_stand_in_or_a_source_it_does_not_name_is_said_to_fail(self):
        self.assertIn("no stand-in is given", left_said(build_connection.check(SCHEMA, CHAT, routes())))
        self.assertIn("does not say how the system gives", left_said(
            build_connection.check(SCHEMA, CHAT, routes(), {"address": "desk-chat.base-url"})))
        self.assertIn("it does not pass", build_connection.contract_set(SCHEMA, CHAT, {"checkedBy": "ATest.java"})["said"])

    def test_a_batch_that_would_hide_a_loss_is_said(self):
        whole = build_batch.with_batches(SCHEMA, stand_in(HANDS_OUT))[0]["events"]["desk-chat"]["batch"]

        def said(**changed):
            batch = {k: v for k, v in dict(whole, **changed).items() if v is not None}
            report = build_connection.check(SCHEMA, CHAT, routes(), stand_in(batch))
            return " / ".join(x["what"] for x in report.problems + report.warnings)
        self.assertIn("gives every event each time", said(**{"from": None}))
        self.assertIn("one and the same", said(event={"id": 1}))
        self.assertIn("is in no value of the event", said(**{"from": {"query": "offset", "first": "${900+n}"}}))
        self.assertIn("does not tell of", said(gives={"type": "message.lost"}))
        self.assertIn("says nowhere where the events stand", said(answer={"status": 200, "body": {"updates": []}}))
        self.assertIn("says only a part", said(gives=None))

    def test_what_the_examples_lack_is_said(self):
        lone = stand_in(HANDS_OUT)
        del lone["events"]["desk-chat"]["ordinary"][1:]
        self.assertIn("add a second ordinary event", left_said(build_connection.check(SCHEMA, CHAT, routes(), lone)))

    def test_an_installation_that_does_not_play_it_is_not_told_of_it(self):
        with mock.patch.object(build_batch, "needed", return_value=False):
            self.assertEqual(build_connection.check(SCHEMA, CHAT, routes(), stand_in()).left, [])
            self.assertEqual(build_batch.with_batches(SCHEMA, stand_in(HANDS_OUT)), (stand_in(HANDS_OUT), []))

    def test_the_files_written_carry_the_batch(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        with mock.patch.object(server, "SCHEMA", SCHEMA):  # the plugin's own copy, whatever installation is set up here
            said = server.write_connection({"folder": folder, "description": CHAT, "routes": routes(), "standIn": stand_in(HANDS_OUT)})
        self.assertTrue(said["written"])
        self.assertEqual(said["batchWritten"][0]["events"], "desk-chat")
        with open(os.path.join(folder, "stand-in.yaml"), encoding="utf-8") as f:
            self.assertIn("batch:", f.read())


class Called(unittest.TestCase):

    def source(self, *bodies):
        return {"called": {"path": "/in", "signature": "none"}, "ordinary": [
            {"request": {"body": b}, "gives": {"type": "a.b", "eventId": i, "subjectId": "7", "occurredAt": 5}} for b, i in bodies]}

    def test_a_system_that_calls_gets_its_batch_from_the_examples(self):
        def body(number, stamp):
            return {"entry": [{"id": "W-1", "messages": [{"id": "in.%d" % number, "from": "7", "at": stamp, "text": "Hello there"}]}]}
        given = {"events": {"s": self.source((body(1, "1766150000"), "in.1"), (body(2, "1766150060"), "in.2"))}}
        batch = build_batch.with_batches(SCHEMA, given)[0]["events"]["s"]["batch"]
        self.assertEqual(batch["request"]["body"], {"entry": [{"id": "W-1", "messages": "${events}"}]})
        self.assertEqual(batch["event"], {"id": "in.${n}", "from": "7", "at": "176615000${n}", "text": "Hello there"})
        self.assertEqual(batch["gives"], {"type": "a.b", "eventId": "in.${n}", "subjectId": "7", "occurredAt": 5})
        self.assertNotIn("batch", given["events"]["s"])

    def test_one_event_in_a_call_and_an_event_that_tells_nothing_apart(self):
        made = build_batch.from_examples(self.source(({"id": "x-1"}, "x-1"), ({"id": "x-2"}, "x-2")))
        self.assertEqual((made["request"]["body"], made["event"]), ("${event}", {"id": "x-${n}"}))
        with self.assertRaises(build_batch.Unsaid):
            build_batch.from_examples(self.source(({"id": "x"}, "x"), ({"id": "x"}, "x")))


if __name__ == "__main__":
    unittest.main()
