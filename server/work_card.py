"""The card of work a person did once and accepted, which a permanent workflow is made from.

The card is put together in the conversation, shown whole, and sent only as it was shown: what is shown has a stamp,
and sending asks for that stamp, so nothing goes that the person did not see. The installation makes its workflow from
the description written here and keeps the card beside it as where the workflow came from. Standard library only.
"""

import hashlib
import json
import re

TEXTS = [("work", "The work"), ("when", "When"), ("doneWhen", "Done when")]
LISTS = [("sources", "Where it takes things from"), ("notToTake", "What not to take"), ("ask", "What to ask a person"),
         ("alone", "May do alone"), ("withApproval", "Only with a person's approval"), ("never", "Never"),
         ("checks", "Checks before it is done"), ("corrections", "What was corrected on the way")]
NAMES = dict(TEXTS + LISTS + [("accepted", "Accepted results")])
MOST_ACCEPTED = 12
LONGEST_DESCRIPTION = 8000

TEXT = {"type": "string"}
SCHEMA = {
    "type": "object",
    "description": "The card: only what the user said, did or accepted in this conversation, in their words. Leave out "
                   "what is not known and ask; never fill it in.",
    "properties": {
        "work": dict(TEXT, description="what the work is, in a sentence or two; for a document made from a template, also where "
                                       "the template is and what its places and tables are called, exactly as it names them"),
        "when": dict(TEXT, description="when it starts: by time (“on the 1st of every month, for the month before”) or "
                                       "by what comes in"),
        "doneWhen": dict(TEXT, description="what is there when it is done and right"),
        "sources": {"type": "array", "description": "where the work takes things from", "items": {
            "type": "object", "properties": {
                "what": dict(TEXT, description="in the user's words, such as “the task tracker”"),
                "connection": dict(TEXT, description="the connection of the installation that covers it, from "
                                                     "list_connections; leave out when none does"),
                "reads": {"type": "array", "items": TEXT, "description": "its reads that cover it"}},
            "required": ["what"], "additionalProperties": False}},
        "notToTake": {"type": "array", "items": TEXT},
        "ask": {"type": "array", "items": TEXT, "description": "what a person is asked each time, and who"},
        "alone": {"type": "array", "items": TEXT, "description": "what may be done without asking"},
        "withApproval": {"type": "array", "items": TEXT, "description": "what waits for a person's approval"},
        "never": {"type": "array", "items": TEXT},
        "checks": {"type": "array", "items": TEXT, "description": "what has to agree before it is done"},
        "corrections": {"type": "array", "items": TEXT, "description": "what the user corrected, as a rule for next time"},
        "accepted": {"type": "array", "description": "results the user accepted, kept as examples of the workflow", "items": {
            "type": "object", "properties": {
                "at": dict(TEXT, description="the day the work would have started, 2026-12-01, for work done by time"),
                "event": {"type": "object", "description": "for work that starts when something comes in: "
                                                           "{type, subjectType, subjectId, payload}, a type of list_connections"},
                "origin": dict(TEXT, description="where it was done, such as “made with an assistant in November”"),
                "acceptedBy": dict(TEXT, description="who accepted it"),
                "answer": {"type": "object", "description": "what of it matters: {result: its text} and, when known, "
                                                            "{actions: [{connector, operation, values}], values}"},
                "reads": {"type": "array", "items": {"type": "object"},
                          "description": "what the systems said then, only when it is known: [{connector, operation, "
                                         "arguments?, result}]. Without it the example cannot be counted as right"},
                "answers": {"type": "array", "items": TEXT, "description": "what people answered then, in order"},
                "files": {"type": "array", "items": {"type": "object"}, "description": "[{name, pages: [text]}]"},
                "why": dict(TEXT, description="why it is right")},
            "required": ["origin", "answer"], "additionalProperties": False}}},
    "required": ["work", "when", "doneWhen"], "additionalProperties": False}

# what is looked for before anything is sent; a name or an address of a place is not found this way, and is said not to be
PRIVATE = [
    ("an email address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w")),
    ("an account number (IBAN)", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")),
    ("a phone number", re.compile(r"(?<![\w])\+\d(?:[ ()-]*\d){8,14}(?!\w)")),
    ("a long number (an account, a card or a document)", re.compile(r"(?<![\w-])\d(?:[ -]?\d){11,29}(?![\w-])")),
    ("a key or a password", re.compile(r"(?i)\b(?:password|passwd|api[ _-]?key|secret|token|пароль|ключ)\s*[:=]\s*\S+")),
]


def _texts(value, where):
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, (int, float)):
        yield where, str(value)
    elif isinstance(value, dict):
        for name, one in value.items():
            for found in _texts(one, where):
                yield found
    elif isinstance(value, list):
        for one in value:
            for found in _texts(one, where):
                yield found


def problems(card):
    """What stands in the way of sending the card, in words."""
    found = []
    if not isinstance(card, dict):
        return ["The card has to be an object with its parts by name"]
    for name in card:
        if name not in NAMES:
            found.append("A card has no “%s”" % name)
    for name, title in TEXTS:
        if not isinstance(card.get(name), str) or not card[name].strip():
            found.append("“%s” is not said: ask the user" % title)
    for name, title in LISTS + [("accepted", NAMES["accepted"])]:
        if card.get(name) is not None and not isinstance(card[name], list):
            found.append("“%s” has to be a list" % title)
    if found:
        return found
    for one in card.get("sources") or []:
        if not isinstance(one, dict) or not str(one.get("what") or "").strip():
            found.append("Say of every source what it is")
    accepted = card.get("accepted") or []
    if len(accepted) > MOST_ACCEPTED:
        found.append("Give at most %d accepted results: those that differ most say most" % MOST_ACCEPTED)
    for number, one in enumerate(accepted, 1):
        if not isinstance(one, dict):
            found.append("Accepted result %d is not written as one" % number)
            continue
        if not one.get("at") and not one.get("event"):
            found.append("Accepted result %d does not say which day the work was for, or what came in" % number)
        if not str(one.get("origin") or "").strip():
            found.append("Accepted result %d does not say where it was made" % number)
        if not isinstance(one.get("answer"), dict) or not one["answer"]:
            found.append("Accepted result %d does not say what the result was" % number)
    if not found and len(description(card)) > LONGEST_DESCRIPTION:
        found.append("The card says more than a workflow can be made from (about %d characters without the accepted "
                     "results): keep what matters every time" % LONGEST_DESCRIPTION)
    return found


def not_covered(card, connections):
    """The sources no connection covers now, each with why; None when the connections could not be read."""
    if connections is None:
        return None
    by_name = {c.get("name"): c for c in connections if isinstance(c, dict)}
    missing = []
    for source in card.get("sources") or []:
        name = source.get("connection")
        if not name:
            missing.append({"what": source["what"], "why": "no connection covers it"})
        elif name not in by_name:
            missing.append({"what": source["what"], "why": "the installation has no connection “%s”" % name})
        else:
            says = by_name[name].get("manifest")
            says = says if isinstance(says, dict) else {}
            label = says.get("label") or name
            reads = {o.get("name") for o in says.get("operations") or [] if isinstance(o, dict)}
            unknown = [r for r in source.get("reads") or [] if r not in reads]
            if unknown:
                missing.append({"what": source["what"], "why": "the connection “%s” has no %s"
                                % (label, ", ".join("“%s”" % r for r in unknown))})
    return missing


def private_data(card):
    """What of the card looks like private data, each with the part it is in."""
    found, seen = [], set()
    for name in list(NAMES):
        for where, text in _texts(card.get(name), NAMES[name]):
            taken = []
            for kind, pattern in PRIVATE:
                for match in pattern.finditer(text):
                    if any(match.start() < end and start < match.end() for start, end in taken):
                        continue
                    taken.append((match.start(), match.end()))
                    if (where, match.group()) not in seen:
                        seen.add((where, match.group()))
                        found.append({"kind": kind, "text": match.group(), "in": where})
    return found


def _lines(card, name):
    for one in card.get(name) or []:
        yield one["what"] if isinstance(one, dict) and "what" in one else str(one)


def description(card, missing=()):
    """The work in words, as the installation's assistant is given it. No accepted result is in it."""
    uncovered = {one["what"]: one["why"] for one in missing or ()}
    parts = [card["work"].strip(), "When: " + card["when"].strip(), "Done when: " + card["doneWhen"].strip()]
    sources = []
    for source in card.get("sources") or []:
        if source["what"] in uncovered or not source.get("connection"):
            sources.append("%s: no connection covers it, so ask a person for it each time" % source["what"])
        else:
            reads = ", ".join(source.get("reads") or [])
            sources.append("%s: from the connection %s%s" % (source["what"], source["connection"], " (%s)" % reads if reads else ""))
    said = [("Takes things from", sources), ("Do not take", list(_lines(card, "notToTake"))),
            ("Ask a person", list(_lines(card, "ask"))), ("May do without asking", list(_lines(card, "alone"))),
            ("Only after a person's approval", list(_lines(card, "withApproval"))), ("Never", list(_lines(card, "never"))),
            ("Before it is done, check", list(_lines(card, "checks"))),
            ("Learned when it was done by hand", list(_lines(card, "corrections")))]
    for title, lines in said:
        if lines:
            parts.append(title + ":\n" + "\n".join("- " + line for line in lines))
    parts.append("Anything that sends or changes something outside waits for a person's approval, unless it is named "
                 "above as what may be done without asking.")
    return "\n\n".join(parts)


def shown(card, missing=()):
    """The whole card as the person reads it before it goes."""
    uncovered = {one["what"]: one["why"] for one in missing or ()}
    out = []
    for name, title in TEXTS:
        out.append("**%s.** %s" % (title, card[name].strip()))
    for name, title in LISTS:
        lines = []
        for one in card.get(name) or []:
            if name == "sources":
                why = uncovered.get(one["what"]) or (None if one.get("connection") else "no connection covers it")
                lines.append(one["what"] + (": **%s; a person will be asked for it each time**" % why if why
                                            else " (connection “%s”)" % one["connection"]))
            else:
                lines.append(str(one))
        if lines:
            out.append("**%s**\n%s" % (title, "\n".join("- " + line for line in lines)))
    for number, one in enumerate(card.get("accepted") or [], 1):
        rest = {k: v for k, v in one.items() if k not in ("at", "origin", "acceptedBy", "answer", "why")}
        answer = dict(one["answer"])
        text = answer.pop("result", None)
        lines = ["**Accepted result %d%s.** %s%s" % (number, " (for %s)" % one["at"] if one.get("at") else "", one["origin"],
                                                    ", accepted by %s" % one["acceptedBy"] if one.get("acceptedBy") else "")]
        if one.get("why"):
            lines.append("Why it is right: " + one["why"])
        if text:
            lines.append(str(text))
        for more in (answer, rest):
            if more:
                lines.append("```json\n%s\n```" % json.dumps(more, ensure_ascii=False, indent=1))
        if not one.get("reads"):
            lines.append("_What the systems said then is not given, so a check that reads them cannot count this one as right._")
        out.append("\n".join(lines))
    return "\n\n".join(out)


def stamp(card, said, minutes=None, role=None):
    """Of exactly what goes; another card, or the same one with a word changed, has another."""
    whole = json.dumps([card, said, minutes, role], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(whole.encode("utf-8")).hexdigest()[:16]
