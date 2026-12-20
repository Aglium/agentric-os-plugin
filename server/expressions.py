"""What an expression of a workflow comes to when one value is missing, read from the expression and never run: whether it
comes to nothing, stops, or a fixed number or word takes the value's place. Everything else an expression reads is left
unknown, so what it may come to is a set.

The installation works this out the same way before a change goes live (its question “quietlyReplaced”); this follows its
derivation rule by rule, so that what is said while building is what the installation would say. An expression is read
as the workflow engine reads it: ${...} and #{...} parts in a text, with choices (a ? b : c), comparisons, arithmetic,
empty, and calls such as values.none(x).
"""
import re
from collections import namedtuple
from decimal import Decimal, DivisionByZero, InvalidOperation, localcontext

# what stands first in an expression and is no value of the case
NOT_VALUES = {"values", "files", "settings", "dates", "time", "memory", "history", "execution", "people", "inboxFeed",
              "calledWorkflows", "callConnector", "runAgent", "handleCase", "decide", "calculate", "writeText",
              "remember", "conclude", "escalate", "waitForEvent", "transcribe", "task", "authenticatedUserId",
              "variableContainer", "true", "false", "null", "empty", "not", "and", "or", "eq", "ne", "lt", "gt", "le",
              "ge", "div", "mod", "instanceof"}
NUMBER = re.compile(r"-?\d+(\.\d+)?\Z")
# a number written into a text as a value, such as the 0 of {"2024": 0}
NUMBER_IN_TEXT = re.compile(r"[:=]\s*\"?(-?\d+(?:\.\d+)?)")
PLACE = re.compile(r"\{\{\{?\s*[#^/&]?\s*([A-Za-z_][\w.-]*)")

# stands among the details missing for a text, or whatever else is made of several things, one of which is missing
PART = "\0part"
# the mark of a value known to be there, though not what it is
THERE = "\0there"


# --- reading an expression --------------------------------------------------------------------------------------

class Node:
    """A part of an expression. kind: join (a text with parts), nested, null, number, text, truth, not, minus, empty,
    binary, choice, method, dot, bracket, name, other."""
    __slots__ = ("kind", "kids", "value")

    def __init__(self, kind, kids=(), value=None):
        self.kind, self.kids, self.value = kind, list(kids), value


TOKEN = re.compile(r"\s*(?:(?P<number>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)|(?P<name>[A-Za-z_$][\w$]*)"
                   r"|(?P<text>'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")"
                   r"|(?P<sign>==|!=|<=|>=|&&|\|\||[-+*/%<>!?:.,()\[\]]))", re.S)
WORDS = {"and": "&&", "or": "||", "eq": "==", "ne": "!=", "lt": "<", "gt": ">", "le": "<=", "ge": ">=", "div": "/",
         "mod": "%", "not": "!"}
LEVELS = [("||",), ("&&",), ("==", "!="), ("<", "<=", ">", ">="), ("+", "-"), ("*", "/", "%")]


class Unreadable(ValueError):
    pass


class _Reader:
    def __init__(self, text):
        self.tokens, at = [], 0
        while text[at:].strip():
            found = TOKEN.match(text, at)
            if not found:
                raise Unreadable(text[at:])
            kind = found.lastgroup
            value = found.group(kind)
            if kind == "name" and value in WORDS:
                kind, value = "sign", WORDS[value]
            self.tokens.append((kind, value))
            at = found.end()
        self.at = 0

    def peek(self):
        return self.tokens[self.at] if self.at < len(self.tokens) else (None, None)

    def sign(self, *wanted):
        kind, value = self.peek()
        if kind == "sign" and value in wanted:
            self.at += 1
            return value
        return None

    def need(self, wanted):
        if not self.sign(wanted):
            raise Unreadable(wanted)

    def name(self):
        kind, value = self.peek()
        if kind != "name":
            # a detail may be called by a word of the language, such as “mod”
            raise Unreadable("a name")
        self.at += 1
        return value

    def whole(self):
        node = self.expression()
        if self.at != len(self.tokens):
            raise Unreadable("more")
        return node

    def expression(self):
        asked = self.level(0)
        if not self.sign("?"):
            return asked
        yes = self.expression()
        self.need(":")
        return Node("choice", [asked, yes, self.expression()])

    def level(self, n):
        if n == len(LEVELS):
            return self.unary()
        left = self.level(n + 1)
        while True:
            sign = self.sign(*LEVELS[n])
            if not sign:
                return left
            left = Node("binary", [left, self.level(n + 1)], sign)

    def unary(self):
        if self.sign("!"):
            return Node("not", [self.unary()])
        if self.sign("-"):
            return Node("minus", [self.unary()])
        if self.peek() == ("name", "empty"):
            self.at += 1
            return Node("empty", [self.unary()])
        return self.value()

    def given(self):
        given = []
        if self.sign(")"):
            return given
        while True:
            given.append(self.expression())
            if self.sign(")"):
                return given
            self.need(",")

    def value(self):
        kind, value = self.peek()
        self.at += 1
        if kind == "number":
            node = Node("number", value=plain(Decimal(value)))
        elif kind == "text":
            node = Node("text", value=re.sub(r"\\(.)", r"\1", value[1:-1], flags=re.S))
        elif kind == "name" and value in ("true", "false"):
            node = Node("truth", value=value == "true")
        elif kind == "name" and value == "null":
            node = Node("null")
        elif kind == "name":
            node = Node("other", self.given(), value) if self.sign("(") else Node("name", value=value)
        elif (kind, value) == ("sign", "("):
            node = Node("nested", [self.expression()])
            self.need(")")
        else:
            raise Unreadable(value)
        while True:
            if self.sign("."):
                name = self.name()
                node = Node("method", [node] + self.given(), name) if self.sign("(") else Node("dot", [node], name)
            elif self.sign("["):
                node = Node("bracket", [node, self.expression()])
                self.need("]")
            else:
                return node


def split(text):
    """A text as its parts: (False, words) and (True, what stands in ${...} or #{...}), braces and quotes inside told apart."""
    parts, at = [], 0
    while True:
        starts = [i for i in (text.find("${", at), text.find("#{", at)) if i >= 0]
        if not starts:
            break
        start = min(starts)
        depth, quote, end = 0, None, start + 1
        while end < len(text):
            c = text[end]
            if quote:
                if c == "\\":
                    end += 1
                elif c == quote:
                    quote = None
            elif c in "'\"":
                quote = c
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
            end += 1
        if end >= len(text):
            raise Unreadable("}")
        if start > at:
            parts.append((False, text[at:start]))
        parts.append((True, text[start + 2:end]))
        at = end + 1
    if at < len(text):
        parts.append((False, text[at:]))
    return parts


def parse(text):
    """The expression a text holds, or None when it holds none or cannot be read."""
    if not isinstance(text, str) or ("${" not in text and "#{" not in text):
        return None
    try:
        parts = [_Reader(said).whole() if worked else Node("text", value=said) for worked, said in split(text)]
    except (Unreadable, InvalidOperation, RecursionError):
        return None
    return parts[0] if len(parts) == 1 else Node("join", parts)


def walk(node):
    yield node
    for kid in node.kids:
        for one in walk(kid):
            yield one


def sets(node):
    """What a script sets by execution.setVariable('name', ...), in order: [(name, what it is set to)]."""
    return [(one.kids[1].value, one.kids[2]) for one in walk(node)
            if one.kind == "method" and one.value == "setVariable" and len(one.kids) >= 3 and one.kids[1].kind == "text"]


def chain_of(node):
    """The value a part of an expression is, as (the name it is kept under, the details after it with dots), or None."""
    if node.kind == "name":
        return node.value, ""
    if node.kind == "dot":
        of = chain_of(node.kids[0])
        return of and (of[0], of[1] + "." + node.value if of[1] else node.value)
    if node.kind == "bracket" and node.kids[1].kind in ("text", "number"):
        of = chain_of(node.kids[0])
        detail = written(node.kids[1].value)
        return of and (of[0], of[1] + "." + detail if of[1] else detail)
    if node.kind == "method" and node.value == "getVariable" and node.kids[0].kind == "name" \
            and node.kids[0].value == "execution" and len(node.kids) == 2 and node.kids[1].kind == "text":
        return node.kids[1].value, ""
    if node.kind == "nested":
        return chain_of(node.kids[0])
    return None


def chains(node):
    """Every value an expression reads, or looks whether it is there."""
    found = []

    def look(one):
        chain = chain_of(one)
        if chain:
            if chain[0] not in NOT_VALUES and chain not in found:
                found.append(chain)
            return
        for kid in one.kids:
            look(kid)

    look(node)
    return found


def only(node):
    """The one value an expression is, whole, or None when it is worked out of anything more."""
    while node.kind == "nested":
        node = node.kids[0]
    chain = chain_of(node)
    return chain if chain and chain[0] not in NOT_VALUES else None


def places(text):
    """The values the {{places}} of a text name, by their name in the case: [(name, the details after it)]."""
    found = []
    for path in PLACE.findall(text if isinstance(text, str) else ""):
        if path.startswith("workflow."):
            path = path[len("workflow."):]
        elif path.startswith(("settings.", "options.", "connector.")):
            continue
        name, _, rest = path.partition(".")
        if name:
            found.append((name, rest.strip(".")))
    return found


# --- what it may come to ----------------------------------------------------------------------------------------

def plain(number):
    """A number without zeros that say nothing, as people write it."""
    number = number.normalize() + 0
    return number.quantize(Decimal(1)) if number.as_tuple().exponent > 0 else number


def written(constant):
    if isinstance(constant, bool):
        return "true" if constant else "false"
    return format(constant, "f") if isinstance(constant, Decimal) else str(constant)


def _tag(constant):
    # true and 1 are two constants
    return type(constant).__name__, constant


# what takes a missing value's place: the number or word as written, whether the language counts it so, and where
Used = namedtuple("Used", "value by_language at")


def is_number(value):
    return bool(NUMBER.match(value))


NONE = frozenset()


class Val(namedtuple("Val", "nothing other fails fixed used sure maybe told without")):
    """What an expression may come to: nothing (it may be missing itself), other (a value not known here), fails (it may
    stop the step), fixed (the constants it may be), used (what took the missing value's place in it), sure and maybe
    (the words it holds), told (it holds what a value that tells of the missing one holds), without (details missing)."""
    __slots__ = ()

    def constants(self):
        return [constant for _, constant in self.fixed]

    def surely_nothing(self):
        return self.nothing and not self.other and not self.fails and not self.fixed

    def surely_fails(self):
        return self.fails and not self.nothing and not self.other and not self.fixed

    def surely_blank(self):
        return not self.other and not self.fails and (self.nothing or bool(self.fixed)) \
            and all(not written(c).strip() for c in self.constants())

    def single(self):
        """The one constant it is, as (constant,), or None when it may be anything else."""
        return (self.constants()[0],) if not self.nothing and not self.other and not self.fails and len(self.fixed) == 1 else None

    def surely(self, constant):
        return self.single() is not None and _tag(constant) in self.fixed

    def may(self, answer):
        return self.other or _tag(answer) in self.fixed or (self.nothing and not answer)

    def either(self, other):
        return Val(self.nothing or other.nothing, self.other or other.other, self.fails or other.fails,
                   self.fixed | other.fixed, self.used | other.used, self.sure & other.sure, self.maybe | other.maybe,
                   self.told or other.told, self.without | other.without)

    def also(self, used):
        return self._replace(used=self.used | used) if used else self


NOTHING = Val(True, False, False, NONE, NONE, NONE, NONE, False, NONE)
OTHER = Val(False, True, False, NONE, NONE, NONE, NONE, False, NONE)
FAILS = Val(False, False, True, NONE, NONE, NONE, NONE, False, NONE)
TELLING = OTHER._replace(told=True)
KNOWN = OTHER._replace(sure=frozenset([THERE]), maybe=frozenset([THERE]))


def constant(value):
    words = frozenset([value]) if isinstance(value, str) and value.strip() else NONE
    return Val(False, False, False, frozenset([_tag(value)]), NONE, words, words, False, NONE)


def holding(used):
    return OTHER.also(used)


class Missing:
    """Works out what expressions come to. missing and there: what is known with the value missing, and with it there,
    each with read(chain) -> Val and concerns(chain) -> bool; at: where the expression stands."""

    def __init__(self, missing, there, at):
        self._missing, self._there, self.at = missing, there, at

    def missing(self, node):
        """What it comes to with the value missing, with only what took a place it would not take with the value there."""
        found = self._eval(node, self._missing)
        return found._replace(used=found.used - self._eval(node, self._there).used) if found.used else found

    def there(self, node):
        return self._eval(node, self._there)

    def _eval(self, node, known):
        chain = chain_of(node)
        if chain:
            return OTHER if chain[0] in NOT_VALUES else known.read(chain)
        if node.kind == "nested":
            return self._eval(node.kids[0], known)
        if node.kind == "join":
            return _joined([self._eval(kid, known) for kid in node.kids])
        if node.kind == "null":
            return NOTHING
        if node.kind in ("number", "text", "truth"):
            return constant(node.value)
        if node.kind in ("not", "minus", "empty"):
            return self._unary(node, known)
        if node.kind == "binary":
            return self._binary(node, known)
        if node.kind == "choice":
            return self._choice(node, known)
        if node.kind == "method":
            return self._method(node, known)
        return holding(frozenset().union(*(self._eval(kid, known).used for kid in node.kids)))

    def _unary(self, node, known):
        of = self._eval(node.kids[0], known)
        if node.kind == "empty":
            return _blank(of, True)
        if of.surely_fails():
            return of
        if node.kind == "not":
            if of.surely(True):
                return constant(False).also(of.used)
            return constant(True).also(of.used) if of.surely(False) or of.surely_nothing() else holding(of.used)
        return self._worked([of], "-")

    def _binary(self, node, known):
        left, sign = self._eval(node.kids[0], known), node.value
        if left.surely_fails():
            return left
        if sign in ("&&", "||"):
            decides = sign == "||"
            if left.surely(decides) or (not decides and left.surely_nothing()):
                return constant(decides).also(left.used)
            right = self._eval(node.kids[1], known)
            if right.surely(decides):
                return constant(decides).also(right.used)
            if left.surely(not decides):
                return right.also(left.used)
            return holding(left.used | right.used)
        right = self._eval(node.kids[1], known)
        if right.surely_fails():
            return right
        if sign in ("==", "!="):
            return _same(left, right, sign == "==")
        if sign in ("+", "-", "*", "/", "%"):
            return self._worked([left, right], sign)
        # a comparison with what is missing never holds, as the engine takes it
        if left.surely_nothing() or right.surely_nothing():
            return constant(False)
        one, other = left.single(), right.single()
        if one and other and isinstance(one[0], Decimal) and isinstance(other[0], Decimal):
            holds = {">": one[0] > other[0], ">=": one[0] >= other[0], "<": one[0] < other[0], "<=": one[0] <= other[0]}[sign]
            return constant(holds).also(left.used | right.used)
        return holding(left.used | right.used)

    def _worked(self, parts, sign):
        """Arithmetic: the engine counts what is missing as 0."""
        used = frozenset().union(*(part.used for part in parts))
        if any(part.nothing for part in parts):
            used |= {Used("0", True, self.at)}
        if all(part.single() for part in parts):
            try:
                with localcontext() as context:
                    context.prec = 34
                    numbers = [Decimal(written(part.single()[0]).strip()) for part in parts]
                    if len(numbers) == 1:
                        return constant(plain(-numbers[0])).also(used)
                    one, other = numbers
                    result = {"+": lambda: one + other, "-": lambda: one - other, "*": lambda: one * other,
                              "/": lambda: one / other, "%": lambda: one % other}[sign]()
                    return constant(plain(result)).also(used)
            except (InvalidOperation, DivisionByZero, ArithmeticError, ValueError):
                return holding(used)
        return holding(used)

    def _choice(self, node, known):
        asked = self._eval(node.kids[0], known)
        if asked.surely_fails():
            return asked
        may = {True: asked.may(True), False: asked.may(False)}
        result = None
        for way in (True, False):
            if not may[way]:
                continue
            value = self._eval(node.kids[1 if way else 2], known)
            if known is self._missing:
                otherwise = self._eval(node.kids[0], self._there)
                only_missing = not otherwise.may(way)
                always_missing = not may[not way] and otherwise.may(not way)
                if (only_missing or always_missing) and self._reads(node.kids[2 if way else 1]):
                    value = self._in_place(value)
            result = value if result is None else result.either(value)
        return (OTHER if result is None else result).also(asked.used)

    def _in_place(self, value):
        """What a way taken because the value is missing gives where the other way gives something worked out of it."""
        used = {Used(written(c), False, self.at) for c in value.constants() if not isinstance(c, bool)}
        if not value.fixed:
            used |= {Used(number, False, self.at) for words in value.maybe for number in NUMBER_IN_TEXT.findall(words)}
        return value.also(frozenset(used))

    def _reads(self, node):
        """Whether a part of an expression uses the missing value, and does not only look whether it is there."""
        chain = chain_of(node)
        if chain:
            return chain[0] not in NOT_VALUES and self._missing.concerns(chain)
        if node.kind == "empty" or (node.kind == "method" and node.value in ("none", "any") and _of_values(node)):
            return False
        if node.kind == "binary" and node.value in ("==", "!=") and "null" in [kid.kind for kid in node.kids]:
            return False
        return any(self._reads(kid) for kid in node.kids)

    def _method(self, node, known):
        given = [self._eval(kid, known) for kid in node.kids[1:]]
        for one in given:
            if one.surely_fails():
                return one
        if _of_values(node):
            if node.value in ("none", "any"):
                return _blank(given[0], node.value == "none") if given else OTHER
            if node.value == "nothing":
                return NOTHING
            if node.value == "join":
                return _joined(given)
        base = self._eval(node.kids[0], known)
        if base.surely_nothing() or base.surely_fails():
            # asked something of what is not there: the step stops
            return FAILS
        used = frozenset().union(base.used, *(one.used for one in given))
        on = base.single()
        if on and isinstance(on[0], str) and all(one.single() for one in given):
            comes = _of_words(on[0], node.value, [one.single()[0] for one in given])
            if comes is not None:
                return constant(comes).also(used)
        return Val(False, True, base.nothing or base.fails, NONE, used, base.sure, base.maybe, base.told,
                   frozenset([PART]) if _lacks_any(given + [base]) else NONE)


def _of_values(node):
    return node.kids[0].kind == "name" and node.kids[0].value == "values"


def _of_words(text, asked, given):
    """What is asked of words written in the workflow, such as whether an empty text holds an @."""
    if not given:
        of = {"trim": lambda: text.strip(), "strip": lambda: text.strip(), "toLowerCase": lambda: text.lower(),
              "toUpperCase": lambda: text.upper(), "length": lambda: Decimal(len(text)), "isEmpty": lambda: not text,
              "isBlank": lambda: not text.strip()}.get(asked)
        return of() if of else None
    if len(given) != 1 or not isinstance(given[0], str):
        return None
    word = given[0]
    of = {"indexOf": lambda: Decimal(text.find(word)), "contains": lambda: word in text,
          "startsWith": lambda: text.startswith(word), "endsWith": lambda: text.endswith(word),
          "equals": lambda: text == word, "equalsIgnoreCase": lambda: text.lower() == word.lower()}.get(asked)
    return of() if of else None


def _same(left, right, wanted):
    for one, to in ((left, right), (right, left)):
        if to.surely_nothing():
            # looked at whether it is there
            if one.surely_nothing():
                return constant(wanted)
            if one.nothing or (one.other and not one.used and not one.told and not one.fixed and THERE not in one.sure):
                return OTHER
            return constant(not wanted)
    for one, to in ((left, right), (right, left)):
        if to.other or to.nothing or len(to.fixed) != 1:
            continue
        looked = to.constants()[0]
        if one.told and not written(looked).strip():
            return constant(not wanted)
        # a word that stands for a missing value, looked for by that very word, is treated openly
        if one.used and isinstance(looked, str) and all(not is_number(u.value) and u.value == looked for u in one.used):
            return constant(wanted)
        if one.single():
            return constant((written(one.single()[0]) == written(looked)) == wanted).also(one.used | to.used)
    return holding(left.used | right.used)


def _blank(value, wanted):
    if value.surely_fails():
        return value
    if value.told or THERE in value.sure or PART in value.without or any(words.strip() for words in value.sure):
        return constant(not wanted)
    if value.used and not value.nothing and not value.fixed:
        # what took the missing value's place is there itself, unless it is a blank
        blanks = [not used.value.strip() for used in value.used]
        return constant(wanted) if all(blanks) else OTHER if any(blanks) else constant(not wanted)
    if value.surely_blank():
        return constant(wanted)
    if not value.other and not value.nothing and value.fixed and all(written(c).strip() for c in value.constants()):
        return constant(not wanted)
    return OTHER


def _joined(parts):
    if len(parts) == 1:
        return parts[0]
    if all(part.surely_blank() for part in parts):
        return constant("")
    for part in parts:
        if part.surely_fails():
            return part
    # a blank in a text takes nobody's place
    return Val(False, True, any(part.fails for part in parts), NONE,
               frozenset(used for part in parts for used in part.used if used.value.strip()),
               frozenset().union(*(part.sure for part in parts)) - {THERE},
               frozenset().union(*(part.maybe for part in parts)) - {THERE},
               any(part.told for part in parts), frozenset([PART]) if _lacks_any(parts) else NONE)


def _lacks_any(parts):
    return any(part.surely_nothing() or PART in part.without for part in parts)
