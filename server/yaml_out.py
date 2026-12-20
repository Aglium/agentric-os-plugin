"""Writes values as YAML, with the standard library only, and reads back what it wrote.

The plugin builds configurations as data and writes them out at the end. What it writes reads back as exactly the value
it was given: a text that YAML would take for something else (yes, no, on, 007, 1e3, null, a colon followed by a
space...) is quoted, a text of several lines is a literal block. read() takes the same plain part of YAML and no more:
a file somebody wrote with more of YAML than that is not guessed at, it is refused (ValueError).
"""
import json
import re

PLAIN = re.compile(r"^[A-Za-z_/$][A-Za-z0-9_ ./()$'{}\[\]-]*$")
# words YAML 1.1 (which Camel and the platform read with) takes for something other than a text
RESERVED = {"y", "n", "yes", "no", "true", "false", "on", "off", "null", "~"}


def dump(value):
    """The value as a YAML document."""
    lines = []
    _write(value, 0, lines, None)
    return "\n".join(lines) + "\n"


def _write(value, indent, lines, prefix):
    pad = " " * indent
    if isinstance(value, dict):
        if not value:
            _line(lines, prefix, pad, "{}")
            return
        first = True
        for key, item in value.items():
            head = (prefix if first and prefix is not None else pad) + _scalar(str(key)) + ":"
            first = False
            if isinstance(item, (dict, list)) and item:
                lines.append(head)
                _write(item, indent + 2, lines, None)
            else:
                lines.append(head + " " + _inline(item, indent + 2))
        return
    if isinstance(value, list):
        if not value:
            _line(lines, prefix, pad, "[]")
            return
        first = True
        for item in value:
            lead = (prefix if first and prefix is not None else pad) + "- "
            first = False
            if isinstance(item, dict) and item:
                _write(item, indent + 2, lines, lead)
            elif isinstance(item, list) and item:
                lines.append(lead.rstrip())
                _write(item, indent + 2, lines, None)
            else:
                lines.append(lead + _inline(item, indent + 2))
        return
    _line(lines, prefix, pad, _inline(value, indent))


def _line(lines, prefix, pad, text):
    lines.append((prefix if prefix is not None else pad) + text)


def _inline(value, indent):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, dict) and not value:
        return "{}"
    if isinstance(value, list) and not value:
        return "[]"
    text = str(value)
    if "\n" in text and "\r" not in text and "\t" not in text and not text.startswith((" ", "\n")) \
            and all(line == line.rstrip() for line in text.split("\n")):
        if text.endswith("\n\n"):
            keep, body = "+", text[:-1]
        elif text.endswith("\n"):
            keep, body = "", text[:-1]
        else:
            keep, body = "-", text
        inner = " " * indent
        return "|" + keep + "\n" + "\n".join(inner + line if line else "" for line in body.split("\n"))
    return _scalar(text)


def _scalar(text):
    if (PLAIN.match(text) and text.lower() not in RESERVED and not _looks_like_number(text)
            and not text.endswith((" ", ":")) and ": " not in text and " #" not in text and not text.startswith("- ")):
        return text
    return json.dumps(text, ensure_ascii=False)


def _looks_like_number(text):
    return bool(re.match(r"^[-+]?(\.[0-9]|[0-9])", text)) or text.lower() in (".inf", "-.inf", ".nan")


# --- reading back -----------------------------------------------------------------------------------------------

KEY = re.compile(r"(\"(?:[^\"\\]|\\.)*\"|[^\s\"'\[\]{}#&*!|>%@`,-][^:#\"']*?|-(?=\S)[^:#\"']*?):(?:\s+(.*))?$")
# the parts of a list or mapping written in a line: brackets, commas, the colon after a key, quoted and plain words, a comment
FLOW = re.compile(r"\s*(?:[\[\]{},]|:(?=\s|$)|\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'|(?<=\s)#.*$|[^\s\[\]{},\"'](?:[^\[\]{},:]|:(?=\S))*)\s*")
NUMBER = re.compile(r"[-+]?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?$")


def read(text):
    """The value a YAML document of the kind dump() writes holds; ValueError for anything beyond that."""
    lines = []
    for number, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        lines.append((len(line) - len(line.lstrip(" ")), line.strip(), line, number))
    reader = _Reading(lines)
    reader.skip()
    if reader.at < len(lines) and lines[reader.at][1] == "---":
        reader.at += 1
        reader.skip()
    if reader.at >= len(lines):
        return None
    value = reader.block(lines[reader.at][0])
    reader.skip()
    if reader.at < len(lines):
        reader.refuse()
    return value


class _Reading:
    def __init__(self, lines):
        self.lines, self.at = lines, 0

    def refuse(self):
        raise ValueError("line %d is written in a way the plugin does not read" % self.lines[min(self.at, len(self.lines) - 1)][3])

    def skip(self):
        while self.at < len(self.lines) and (not self.lines[self.at][1] or self.lines[self.at][1].startswith("#")):
            self.at += 1

    def block(self, indent):
        said = self.lines[self.at][1]
        if said == "-" or said.startswith("- "):
            return self.listed(indent)
        if KEY.match(said):
            return self.mapped(indent)
        self.at += 1
        return self.value(said, indent)

    def listed(self, indent):
        found = []
        while True:
            self.skip()
            if self.at >= len(self.lines) or self.lines[self.at][0] < indent:
                return found
            at, said, line, number = self.lines[self.at]
            if at != indent or not (said == "-" or said.startswith("- ")):
                if at == indent and KEY.match(said):
                    return found
                self.refuse()
            rest = said[1:].strip()
            if not rest:
                self.at += 1
                found.append(self.nested(indent))
            elif KEY.match(rest) or rest.startswith("- "):
                # what stands after the dash is the first line of the item
                inner = indent + len(said) - len(rest)
                self.lines[self.at] = (inner, rest, " " * inner + rest, number)
                found.append(self.block(inner))
            else:
                self.at += 1
                found.append(self.value(rest, indent))

    def mapped(self, indent):
        found = {}
        while True:
            self.skip()
            if self.at >= len(self.lines) or self.lines[self.at][0] < indent:
                return found
            at, said = self.lines[self.at][:2]
            pair = KEY.match(said)
            if at != indent or not pair or said.startswith("- "):
                self.refuse()
            key = self.scalar(pair.group(1).strip())
            if not isinstance(key, (str, int)) or key in found:
                self.refuse()
            rest = (pair.group(2) or "").strip()
            self.at += 1
            found[str(key)] = self.value(rest, indent) if rest and not rest.startswith("#") else self.nested(indent, True)

    def nested(self, indent, under_key=False):
        self.skip()
        if self.at >= len(self.lines):
            return None
        at, said = self.lines[self.at][:2]
        if at > indent or (under_key and at == indent and (said == "-" or said.startswith("- "))):
            return self.block(at)
        return None

    def value(self, said, indent):
        if said[0] in "[{":
            return self.flow(said)
        if said[0] not in "|>":
            return self.scalar(said)
        if said not in ("|", "|-", "|+"):
            self.refuse()
        taken, inner = [], None
        while self.at < len(self.lines) and (not self.lines[self.at][1] or self.lines[self.at][0] > indent):
            at, stripped, line, _ = self.lines[self.at]
            if stripped and inner is None:
                inner = at
            taken.append(line[inner:] if stripped else "")
            self.at += 1
        text = "\n".join(taken)
        body = text.rstrip("\n")
        return body if said == "|-" else body + "\n" if said == "|" else text

    def flow(self, said):
        """A list [...] or a mapping {...} written in a line, or over several until its brackets close."""
        while True:
            parts = FLOW.findall(said)
            if "".join(parts) != said:
                self.refuse()
            parts = [p.strip() for p in parts if p.strip() and not p.strip().startswith("#")]
            if sum(p in "[{" for p in parts) <= sum(p in "]}" for p in parts):
                break
            if self.at >= len(self.lines):
                self.refuse()
            said += " " + self.lines[self.at][1]
            self.at += 1

        def one():
            if not parts:
                self.refuse()
            part = parts.pop(0)
            if part == "[":
                found = []
                while parts and parts[0] != "]":
                    found.append(one())
                    if parts and parts[0] == ",":
                        parts.pop(0)
                    elif not parts or parts[0] != "]":
                        self.refuse()
                parts[:1] = []
                return found
            if part == "{":
                found = {}
                while parts and parts[0] != "}":
                    key = parts.pop(0)
                    if not parts or parts.pop(0) != ":":
                        self.refuse()
                    found[str(self.scalar(key))] = None if parts and parts[0] in ",}" else one()
                    if parts and parts[0] == ",":
                        parts.pop(0)
                    elif not parts or parts[0] != "}":
                        self.refuse()
                parts[:1] = []
                return found
            if part in "]},:":
                self.refuse()
            return self.scalar(part)

        value = one()
        if parts:
            self.refuse()
        return value

    def scalar(self, said):
        if said[0] == '"':
            try:
                return json.loads(said)
            except ValueError:
                self.refuse()
        if said[0] == "'":
            if not re.match(r"'(?:[^']|'')*'$", said):
                self.refuse()
            return said[1:-1].replace("''", "'")
        said = re.split(r"\s#", said, maxsplit=1)[0].rstrip()
        if said == "{}":
            return {}
        if said == "[]":
            return []
        if said[0] in "[{&*!|>%@`?" or ": " in said:
            self.refuse()
        if said in ("null", "~"):
            return None
        if said in ("true", "false"):
            return said == "true"
        if NUMBER.match(said):
            return json.loads(said.lstrip("+"))
        return said
