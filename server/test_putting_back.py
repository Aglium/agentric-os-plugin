"""Putting a change back writes a draft and undoes nothing by itself; a refusal is passed on in the installation's words."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agentric_os_mcp as server  # noqa: E402

NEXT = ("A draft that puts the change back was written. Nothing has been put back yet: what is live stays as it is "
        "until this draft is applied. Apply it, or ask somebody who may apply changes to")
LATER = ("The workflow “Orders” has been changed again since this change, by Ann on 12 December. Putting back what "
         "was there before this change would undo that later change as well, so no draft was written. Put back the "
         "later changes first, newest first, and then this one; or write a draft from what is live now that takes "
         "out only what this change did")


class PuttingBack(unittest.TestCase):

    def draft(self, **more):
        answer = {"id": "d1", "kind": "WORKFLOW", "target": "orders", "status": "DRAFT", "problems": [],
                  "warnings": [], "reverts": "c1", "before": {}, "after": {}}
        answer.update(more)
        return answer

    def test_the_answer_leads_with_what_is_still_to_do_and_never_says_it_was_undone(self):
        with mock.patch.object(server, "call", return_value=self.draft(nextStep=NEXT)):
            said = server.revert_change({"id": "c1"})
        keys = list(said)
        self.assertEqual("putBack", keys[0])
        self.assertIn("not yet", said["putBack"])
        self.assertEqual(NEXT, said["nextStep"])
        self.assertLess(keys.index("nextStep"), keys.index("before"))
        self.assertNotIn("undone", repr(said).lower())

    def test_an_installation_without_next_step_is_still_said_to_have_put_nothing_back(self):
        with mock.patch.object(server, "call", return_value=self.draft()):
            said = server.revert_change({"id": "c1"})
        self.assertIn("Nothing has been put back yet", said["nextStep"])

    def test_every_draft_says_its_next_step(self):
        said = server.change({"id": "d2", "status": "DRAFT", "problems": [], "nextStep": "Nothing has changed yet."})
        self.assertEqual("Nothing has changed yet.", said["nextStep"])
        applied = server.change({"id": "d3", "status": "APPLIED", "nextStep": None})
        self.assertNotIn("nextStep", applied)

    def test_a_refusal_because_of_a_later_change_is_passed_on_in_the_installations_words(self):
        refusal = server.Refused("Refused because things changed meanwhile: " + LATER, 409, {"detail": LATER})
        with mock.patch.object(server, "call", side_effect=refusal):
            with self.assertRaises(server.Refused) as caught:
                server.revert_change({"id": "c1"})
        self.assertEqual(LATER, str(caught.exception))
        self.assertEqual(409, caught.exception.status)

    def test_the_description_says_it_undoes_nothing_by_itself(self):
        described = next(t for t in server.TOOLS if t["name"] == "revert_change")["description"]
        self.assertIn("undoes nothing by itself", described)
        self.assertIn("never tell the user the change was undone", described)


class RuleWords(unittest.TestCase):

    def test_whoever_wrote_is_passed_on_as_the_installation_says_it(self):
        why = "the same answer went to whoever wrote twice, both by “Reply”"
        said = server.rules_said([{"rule": "oneAnswer", "name": "At most one answer", "verdict": "broken",
                                   "said": why, "scenario": "Two replies"}])
        self.assertEqual(why, said["broken"][0]["why"])


if __name__ == "__main__":
    unittest.main()
