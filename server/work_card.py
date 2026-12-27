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

# the parts of a source and of an accepted result, with what each is; anything else is not a part of a card
SOURCE_PARTS = {"what": "text", "connection": "text", "reads": "texts"}
RESULT_PARTS = {"at": "text", "event": "object", "origin": "text", "acceptedBy": "text", "answer": "object", "reads": "objects",
                "answers": "texts", "files": "objects", "why": "text"}
INSIDE = {"event": ("type", "tenantId", "subjectType", "subjectId", "occurredAt", "payload"),
          "answer": ("result", "outcome", "actions", "values"), "actions": ("connector", "operation", "values"),
          "reads": ("connector", "operation", "arguments", "result"), "files": ("name", "contentType", "pages")}
KINDS = {"text": ("a text", lambda v: isinstance(v, str)), "object": ("an object", lambda v: isinstance(v, dict)),
         "texts": ("a list of texts", lambda v: isinstance(v, list) and all(isinstance(one, str) for one in v)),
         "objects": ("a list of objects", lambda v: isinstance(v, list) and all(isinstance(one, dict) for one in v))}

# what is looked for before anything is sent; a name or an address of a place is not found this way, and is said not to be
SECRET = "a password or a key"
MAYBE_SECRET = "perhaps a password or a key"
_START = r"(?<![^\W_])"
_STRONG = (r"(?:passwords?|passwd|pwd|passphrase|pass[ _-]?code|client[ _-]?secret|(?:api|access|private|secret)[ _-]?key|"
           r"парол[ьяюе]|паролем)")
_WEAK = r"(?:secret|token|key|pin(?:[ _-]?code)?|секрет|токен|ключ|пин(?:[ _-]?код)?)"
_SET = r"[\"'”»]?\s*(?:[:=]|(?:is|was|это)\b|[—–])\s*[\"'“«]?"
_VALUE = r"(?P<value>[^\s\"'”»,;]+)"
# a value of one of these is a password or a key however it looks, unless an ordinary word follows
SAID_STRONG = re.compile(r"(?i)" + _START + _STRONG + _SET + _VALUE)
SAID_WEAK = re.compile(r"(?i)" + _START + _WEAK + _SET + _VALUE)
SAID_BESIDE = re.compile(r"(?i)" + _START + r"(?:" + _STRONG + r"|" + _WEAK + r")\s+[\"'“«]?" + _VALUE)
ORDINARY = set("""a an the not no never only ask asked asks kept keep in on at to of from by for with and or set stored changed change given
    sent known unknown required needed missing expired wrong right correct empty none null true false there here his her their our your my
    не нет никогда только спросить спросите спрашивать у в на от для и или по к с из хранится лежит нужен нужна неизвестен меняется""".split())
KEYS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----(?:.*?-----END [A-Z ]*PRIVATE KEY-----)?", re.S),
    re.compile(r"\b[A-Za-z][\w+.-]*://[^\s/:@]*:[^\s/@]+@[^\s/]+"),
    re.compile(r"\b(?:aos_[\w-]{6,}|sk-[\w-]{16,}|gh[pousr]_\w{16,}|github_pat_\w{16,}|glpat-[\w-]{12,}|xox[a-z]-[\w-]{10,}|"
               r"AKIA[A-Z0-9]{12,}|AIza[\w-]{20,}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*)"),
]
SIGNED_IN = re.compile(r"(?i)\b(?:bearer|basic)\s+(?P<value>[A-Za-z0-9._~+/=-]{8,})")
PRIVATE = [
    ("an email address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w")),
    ("an account number (IBAN)", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")),
    ("a phone number", re.compile(r"(?<![\w])\+\d(?:[ ()-]*\d){8,14}(?!\w)")),
    ("a phone number", re.compile(r"(?<![\w.,-])8[ -]?\(?\d{3}\)?[ -]?\d{3}[ -]?\d{2}[ -]?\d{2}(?![\w-])")),
    ("a long number (an account, a card or a document)", re.compile(r"(?<![\w-])\d(?:[ -]?\d){11,29}(?![\w-])")),
    ("a phone number", re.compile(r"(?<![\w.,:/-])(?!\d{1,2}[ ./-]\d{1,2}[ ./-]\d{2,4}\b)\(?0\d{1,4}\)?[ /-]?\d(?:[ /-]?\d){5,9}(?![\w-])")),
    ("a phone number", re.compile(r"(?<![\w.,-])\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\w-])")),
]
DATES = re.compile(r"(?:\d{4}-\d\d-\d\d[ -]*)+")
# what a field's name says its value is, by the words the name is made of
SECRET_FIELDS = re.compile(r"(?:^| )(?:passwords?|passwd|pwd|passphrase|passcode|secret|token|credentials?|authorization|cvv|cvc|pin|pin code|"
                           r"(?:api|access|private|secret) ?key|apikey|пароль|секрет|токен|пин ?код)$")
PRIVATE_FIELDS = [
    ("a phone number", re.compile(r"(?:^| )(?:phone|phones|mobile|telephone|tel|телефон|мобильный)(?: number| номер)?$")),
    ("an email address", re.compile(r"(?:^| )(?:email|e mail|почта)(?: address)?$")),
    ("bank details", re.compile(r"(?:^| )(?:iban|bic|swift|(?:bank )?account(?: number| no)?|card(?: number| no)|расч[её]тный сч[её]т|номер карты|номер сч[её]та)$")),
    ("a number of a document", re.compile(r"(?:^| )(?:passport(?: number| no)?|ssn|social security number|tax (?:id|number)|паспорт|снилс|инн)$")),
    ("a date of birth", re.compile(r"(?:^| )(?:birth ?date|birthday|date of birth|dob|дата рождения)$")),
    ("a home or postal address", re.compile(r"(?:^| )(?:(?:home|postal|street|billing|delivery) ?address|адрес)$")),
    ("a person's name", re.compile(r"(?:^| )(?:(?:first|last|full|middle) ?name|surname|фио|фамилия)$")),
]


def _words_of(name):
    """A field's name as words: clientSecret, client_secret and client-secret are the same."""
    return " ".join(re.sub(r"[_\W]+", " ", re.sub(r"(?<=[a-zа-я0-9])(?=[A-ZА-Я])", " ", str(name))).lower().split())


def _texts(value, where, field=None):
    """Every text and number of a part, with the part and the name of the field it is in; the names of fields too."""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, str):
        yield where, field, value
    elif isinstance(value, (int, float)):
        yield where, field, str(value)
    elif isinstance(value, dict):
        for name, one in value.items():
            yield where, None, str(name)
            for found in _texts(one, where, name):
                yield found
    elif isinstance(value, list):
        for one in value:
            for found in _texts(one, where, field):
                yield found


def _made_up(value):
    """Whether a word looks like a password or a key rather than a word people write."""
    value = value.strip(".…)")
    letters, digits = any(c.isalpha() for c in value), any(c.isdigit() for c in value)
    inside = any(c.isupper() for c in value[1:]) and any(c.islower() for c in value)
    return len(value) >= 6 and (letters and digits or inside or bool(re.search(r"[!@#$%^&*+=~]", value)))


def _secrets_in(text):
    """What of a text is a password or a key, or perhaps one: its place, whether it is plain, and its words."""
    for pattern in KEYS:
        for match in pattern.finditer(text):
            yield match.start(), match.end(), True
    for match in SIGNED_IN.finditer(text):
        if _made_up(match.group("value")):
            yield match.start(), match.end(), True
    for match in SAID_STRONG.finditer(text):
        yield match.start(), match.end(), match.group("value").strip(".").lower() not in ORDINARY
    for match in SAID_WEAK.finditer(text):
        if _made_up(match.group("value")) or re.search(r"[:=]", match.group()):
            yield match.start(), match.end(), _made_up(match.group("value"))
    for match in SAID_BESIDE.finditer(text):
        value, name = match.group("value"), match.group()[:match.start("value") - match.start()]
        if _made_up(value):
            yield match.start(), match.end(), True
        elif re.search("[а-яё]", name.lower()) and re.fullmatch(r"[A-Za-z0-9._-]{4,}", value):
            yield match.start(), match.end(), False


def _hidden(text):
    """Enough of a password or a key to find it by, and no more."""
    text = " ".join(text.split())
    return text[:max(4, len(text) // 3)][:24] + "…"


def _wrong_parts(one, parts, of):
    """What a source or an accepted result has that no such thing has, or has written another way."""
    for name, value in one.items():
        if name not in parts:
            yield "%s has a part “%s” no card has: take it out, or say it in a part there is (%s)" % (of, name, ", ".join(parts))
        elif not KINDS[parts[name]][1](value):
            yield "“%s” of %s has to be %s" % (name, of[0].lower() + of[1:], KINDS[parts[name]][0])
        elif name in INSIDE and parts[name] != "texts":
            for inner in value if isinstance(value, list) else [value]:
                for unknown in [n for n in inner if n not in INSIDE[name]]:
                    yield "“%s” of %s has a part “%s” it cannot have (%s)" % (name, of[0].lower() + of[1:], unknown, ", ".join(INSIDE[name]))
    actions = one["answer"].get("actions") if isinstance(one.get("answer"), dict) else None
    if actions is not None:
        if not KINDS["objects"][1](actions):
            yield "“actions” of %s has to be a list of objects" % (of[0].lower() + of[1:])
        else:
            for unknown in [n for action in actions for n in action if n not in INSIDE["actions"]]:
                yield "An action of %s has a part “%s” it cannot have (%s)" % (of[0].lower() + of[1:], unknown, ", ".join(INSIDE["actions"]))


def result_problems(one, of):
    """What stands in the way of sending an accepted result, in words."""
    if not isinstance(one, dict):
        return ["%s is not written as one" % of]
    found = list(_wrong_parts(one, RESULT_PARTS, of))
    if not one.get("at") and not one.get("event"):
        found.append("%s does not say which day the work was for, or what came in" % of)
    if not str(one.get("origin") or "").strip():
        found.append("%s does not say where it was made" % of)
    if not isinstance(one.get("answer"), dict) or not one["answer"]:
        found.append("%s does not say what the result was" % of)
    return found


def secrets(parts):
    """The passwords and keys among what would go, each as a reason it cannot; parts: [(what it is, its value)]."""
    return ["%s in “%s” (%s): it is never sent. Take it out; a system's password is entered in the settings of its connection"
            % (SECRET[0].upper() + SECRET[1:], one["in"], one["text"]) for one in private_in(parts) if one["kind"] == SECRET]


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
            continue
        for one in card.get(name) or [] if name not in ("sources", "accepted") else []:
            if not isinstance(one, str) or not one.strip():
                found.append("Every line of “%s” has to be a text" % title)
    if found:
        return found
    for number, one in enumerate(card.get("sources") or [], 1):
        if not isinstance(one, dict) or not str(one.get("what") or "").strip():
            found.append("Say of every source what it is")
        else:
            found.extend(_wrong_parts(one, SOURCE_PARTS, "Source %d" % number))
    accepted = card.get("accepted") or []
    if len(accepted) > MOST_ACCEPTED:
        found.append("Give at most %d accepted results: those that differ most say most" % MOST_ACCEPTED)
    for number, one in enumerate(accepted, 1):
        found.extend(result_problems(one, "Accepted result %d" % number))
    found.extend(secrets(_parts(card)))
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


def _parts(card):
    return [(NAMES[name], card.get(name)) for name in NAMES]


def private_data(card):
    """What of the card looks like private data, each with the part it is in."""
    return private_in(_parts(card))


def private_in(parts):
    """What looks like private data, by how it is written and by the name of the field it is in; parts: [(what it is, its value)]."""
    found, seen = [], set()

    def add(kind, text, where, field=None):
        if (where, text) in seen:
            return
        seen.add((where, text))
        found.append(dict({"kind": kind, "text": _hidden(text) if kind == SECRET else text, "in": where},
                          **({"field": field} if field else {})))

    for part, value in parts:
        for where, field, text in _texts(value, part):
            if not text.strip():
                continue
            named = _words_of(field) if field is not None else ""
            if SECRET_FIELDS.search(named):
                sure = re.search(r"pass|pwd|key$|secret|credential|authorization|cv[vc]|парол", named) or _made_up(text)
                add(SECRET if sure else MAYBE_SECRET, text, where, str(field))
                continue
            taken = []
            for start, end, sure in _secrets_in(text):
                if not any(start < e and s < end for s, e in taken):
                    taken.append((start, end))
                    add(SECRET if sure else MAYBE_SECRET, text[start:end], where, field)
            for kind, pattern in PRIVATE:
                for match in pattern.finditer(text):
                    if any(match.start() < e and s < match.end() for s, e in taken) or DATES.fullmatch(match.group()):
                        continue
                    taken.append((match.start(), match.end()))
                    add(kind, match.group(), where, field)
            if not taken:
                for kind, pattern in PRIVATE_FIELDS:
                    if pattern.search(named):
                        add(kind, text, where, str(field))
                        break
    return found


def looked_for(private):
    """What to tell the user about the search for private data: it never says that there is none."""
    return (("The search found what looks like private data (privateData): show each and ask whether it goes or is taken out."
             if private else "The search for private data found nothing, which does not mean there is none.")
            + " It knows only how emails, phones, account numbers, passwords and keys are usually written: names, places, amounts and "
              "anything written another way it does not see. The user has to read all of it themself before saying yes.")


def _lines(card, name):
    for one in card.get(name) or []:
        yield one["what"] if isinstance(one, dict) and "what" in one else str(one)


# the one rule the description has that the card does not say
ADDED = ("Anything that sends or changes something outside waits for a person's approval, unless it is named above as what may be "
         "done without asking.")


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
    parts.append(ADDED)
    return "\n\n".join(parts)


def _source_shown(one, why):
    said = one["what"]
    if one.get("connection"):
        said += " (connection “%s”" % one["connection"] + (", its reads: %s" % ", ".join(one["reads"]) if one.get("reads") else "") + ")"
    elif one.get("reads"):
        said += " (reads: %s)" % ", ".join(one["reads"])
    why = why or (None if one.get("connection") else "no connection covers it")
    return said + (": **%s; a person will be asked for it each time**" % why if why else "")


def result_shown(one, title):
    """An accepted result as the person reads it before it goes: every part of it."""
    rest = {k: v for k, v in one.items() if k not in ("at", "origin", "acceptedBy", "answer", "why")}
    answer = dict(one["answer"])
    text = answer.pop("result", None)
    lines = ["**%s%s.** %s%s" % (title, " (for %s)" % one["at"] if one.get("at") else "", one["origin"],
                                 ", accepted by %s" % one["acceptedBy"] if one.get("acceptedBy") else "")]
    if one.get("why"):
        lines.append("Why it is right: " + one["why"])
    if text is not None:
        lines.append(text if isinstance(text, str) else json.dumps(text, ensure_ascii=False))
    for more in (answer, rest):
        if more:
            lines.append("```json\n%s\n```" % json.dumps(more, ensure_ascii=False, indent=1))
    if not one.get("reads"):
        lines.append("_What the systems said then is not given, so a check that reads them cannot tell whether it is right on this one._")
    return "\n".join(lines)


def shown(card, missing=(), minutes=None, role=None):
    """The whole card as the person reads it before it goes, with everything that goes beside it."""
    uncovered = {one["what"]: one["why"] for one in missing or ()}
    out = []
    for name, title in TEXTS:
        out.append("**%s.** %s" % (title, card[name].strip()))
    for name, title in LISTS:
        lines = [_source_shown(one, uncovered.get(one["what"])) if name == "sources" else one for one in card.get(name) or []]
        if lines:
            out.append("**%s**\n%s" % (title, "\n".join("- " + line for line in lines)))
    for number, one in enumerate(card.get("accepted") or [], 1):
        out.append(result_shown(one, "Accepted result %d" % number))
    beside = ["- The same in words, for the workflow to be made from, with this added: “%s”" % ADDED]
    if minutes is not None:
        beside.append("- How long it takes a person today: %s minutes" % minutes)
    if role is not None:
        beside.append("- Whose work it is: %s" % role)
    out.append("**What goes beside the card**\n" + "\n".join(beside))
    return "\n\n".join(out)


def stamp(card, said, minutes=None, role=None):
    """Of exactly what goes; another card, or the same one with a word changed, has another."""
    return _stamp([card, said, minutes, role])


def result_stamp(key, one):
    """Of exactly the accepted result that goes, and the workflow it is an example of."""
    return _stamp(["example", key, one])


def _stamp(what):
    whole = json.dumps(what, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(whole.encode("utf-8")).hexdigest()[:16]
