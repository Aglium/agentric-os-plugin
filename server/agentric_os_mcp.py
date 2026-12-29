#!/usr/bin/env python3
"""MCP server for an installed Agentric OS.

Lets a local AI agent (Claude Code, Cursor, Codex, ...) look at an installation and propose changes to it through
the installation's HTTP API, with an access token the installation issued (Control Center, "AI agent access").

Only the Python standard library is used, so nothing has to be installed besides Python 3.9+. It speaks MCP over
stdio: one JSON-RPC message per line.

Where the installation is and the access token are taken, each on its own, from the first place that has them:

    1. the environment: AGENTRIC_OS_URL (e.g. https://ops.example.com) and AGENTRIC_OS_TOKEN (aos_...). Claude Code
       fills these in from what it asked for and keeps (`/plugin configure agentric-os@agentric-os`).
    2. the file ~/.config/agentric-os/config.json: {"url": "https://ops.example.com", "token": "aos_..."}. It holds a
       secret, so it is read only when nobody but its owner can read it (chmod 600).

What the agent may do is decided by the installation, not here: a token that may only look cannot propose, and a
token without the right to apply cannot make a draft live. Every change is a draft first; nothing an agent
proposes runs until it is applied.
"""

import base64
import concurrent.futures
import io
import ipaddress
import json
import mimetypes
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ElementTree

VERSION = "0.4.8"
PROTOCOL_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"]
TIMEOUT = float(os.environ.get("AGENTRIC_OS_TIMEOUT", "60"))


class Refused(Exception):
    """An answer the agent should read as what went wrong, not as a crash."""

    def __init__(self, message, status=None, answer=None):
        super().__init__(message)
        self.status = status
        self.answer = answer if isinstance(answer, dict) else {}


# --- the installation's HTTP API -------------------------------------------------------------------------------

CONFIG_FILE = os.path.join("~", ".config", "agentric-os", "config.json")
HOW_TO_SET = ("In Claude Code type `/plugin configure agentric-os@agentric-os` and paste them when asked. For any other "
              "assistant put {\"url\": \"https://...\", \"token\": \"aos_...\"} into %s and run `chmod 600` on it."
              % CONFIG_FILE)


def from_environment(name):
    """A value of the environment; one whose placeholder nobody filled in ("${...}") counts as not there."""
    value = os.environ.get(name, "").strip()
    return "" if "${" in value else value


def from_file():
    """What the settings file says, or nothing when there is no file. Refuses a file others can read."""
    path = os.path.expanduser(CONFIG_FILE)
    try:
        # utf-8-sig: a file saved by Notepad on Windows starts with a byte-order mark
        with open(path, encoding="utf-8-sig") as file:
            # the rights that matter are those of the file that was opened, not of a name that can change
            if os.name != "nt" and os.fstat(file.fileno()).st_mode & 0o077:
                raise Refused("The file %s holds the access token but other people on this computer can read it, "
                              "so it is not used. Make it yours alone: chmod 600 %s" % (CONFIG_FILE, CONFIG_FILE))
            kept = json.load(file)
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise Refused("The file %s cannot be read (%s)." % (CONFIG_FILE, error.strerror or error))
    except ValueError:
        raise Refused("The file %s is not understood. It should read: "
                      "{\"url\": \"https://ops.example.com\", \"token\": \"aos_...\"}" % CONFIG_FILE)
    if not isinstance(kept, dict):
        raise Refused("The file %s is not understood. It should read: "
                      "{\"url\": \"https://ops.example.com\", \"token\": \"aos_...\"}" % CONFIG_FILE)
    return kept


def where_and_token():
    """The installation's address and the access token: the environment first, then the settings file."""
    base = from_environment("AGENTRIC_OS_URL")
    token = from_environment("AGENTRIC_OS_TOKEN")
    if not base or not token:
        kept = from_file()
        base = base or str(kept.get("url") or "").strip()
        token = token or str(kept.get("token") or "").strip()
    if not base:
        raise Refused("It is not known where the installation is (its address, e.g. https://ops.example.com). "
                      + HOW_TO_SET)
    if not token:
        raise Refused("There is no access token. Create an access in the Control Center under 'AI agent access'. "
                      + HOW_TO_SET)
    return checked_address(base, token), checked_token(token)


LOOPBACK = ("localhost", "127.0.0.1", "::1")
HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$")
TOKEN_LIKE = re.compile(r"aos_[A-Za-z0-9_-]{8,}")


def checked_address(base, token):
    """The installation's address as a plain web address, or a refusal that never repeats what was given: a token
    pasted into the same field would otherwise be shown back in the error."""
    why = None
    if token in base or TOKEN_LIKE.search(base):
        why = ("It seems to hold the access token as well. The address and the token are two separate settings: "
               "the address alone, e.g. https://ops.example.com, and the token (aos_...) on its own.")
    elif any(c.isspace() or ord(c) < 32 for c in base):
        why = "It has spaces or line breaks in it, so it may hold something besides the address."
    else:
        try:
            parts = urllib.parse.urlsplit(base)
            host = parts.hostname or ""
            parts.port  # a port that is not a number is refused here
        except ValueError:
            parts, host = None, ""
        if parts is None or parts.scheme not in ("https", "http") or not host:
            why = "It should start with https:// followed by the installation's name, e.g. https://ops.example.com."
        elif parts.username is not None or parts.password is not None or parts.query or parts.fragment:
            why = "It should be the address alone, with no name, password, ? or # in it."
        elif not (HOST.match(host) or ip_address(host)):
            why = "The name after https:// holds characters a web address cannot have."
        elif parts.scheme == "http" and not (host in LOOPBACK or host.endswith(".localhost")
                                             or (ip_address(host) and ip_address(host).is_loopback)):
            why = "It should start with https://, so that the token is not sent unprotected over the network."
    if why:
        raise Refused("The installation's address is not usable. " + why + " " + HOW_TO_SET)
    return base.rstrip("/")


def ip_address(host):
    """The host as an IP address (an IPv6 one is written in brackets in an address), or None when it is a name."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def checked_token(token):
    if any(c.isspace() or ord(c) < 32 for c in token) or "://" in token:
        raise Refused("The access token is not usable: it has spaces, line breaks or an address in it. It should be "
                      "the token alone, as the Control Center gave it (aos_...). " + HOW_TO_SET)
    return token


def without_secrets(text):
    """Text that leaves the server with any access token taken out, whatever path it came by."""
    text = str(text)
    for name in ("AGENTRIC_OS_TOKEN",):
        secret = os.environ.get(name, "").strip()
        if len(secret) >= 8:
            text = text.replace(secret, "[the access token]")
    try:
        secret = str(from_file().get("token") or "").strip()
        if len(secret) >= 8:
            text = text.replace(secret, "[the access token]")
    except Refused:
        pass
    return TOKEN_LIKE.sub("[the access token]", text)


def call(method, path, body=None, query=None, timeout=None):
    return send(method, path, json.dumps(body).encode("utf-8") if body is not None else None, "application/json", query,
                timeout)


def json_file(local_path, what):
    """A JSON file of this computer, read: for something too large to pass in a tool's arguments."""
    name, content = local_file(local_path)
    try:
        return json.loads(content.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as error:
        raise Refused("The file %s does not hold %s as JSON (%s). Write it as JSON, the same as the tool's argument "
                      "would be." % (name, what, error))


def read_in(a, key, file_key, what):
    """The arguments with `key` read from the file `file_key` names, when it names one: either, never both."""
    if a.get(file_key):
        if a.get(key) is not None:
            raise Refused("Give %s either in `%s` or as a file in `%s`, not both." % (what, key, file_key))
        a = dict(a)
        a[key] = json_file(a[file_key], what)
    return a


def local_file(local_path):
    """A file of this computer, read from disk as it is: (its name, its bytes)."""
    local_path = os.path.expanduser(str(local_path or "").strip())
    if not local_path:
        raise Refused("Say which file to give: its path on this computer.")
    if not os.path.isfile(local_path):
        raise Refused("There is no file at %s on this computer. Give the path of an existing file." % local_path)
    try:
        with open(local_path, "rb") as file:
            return os.path.basename(local_path), file.read()
    except OSError as error:
        raise Refused("The file %s cannot be read (%s)." % (local_path, error.strerror or error))


def send_file(path, local_path):
    """Sends a file of this computer to the installation as a form with one part, `file`, read from disk as it is."""
    name, content = local_file(local_path)
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    boundary = "agentric-os-" + uuid.uuid4().hex
    head = ('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
            % (boundary, name.replace('"', "'"), kind)).encode("utf-8")
    data = head + content + ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    return send("POST", path, data, "multipart/form-data; boundary=" + boundary)


def send(method, path, data, content_type, query=None, timeout=None):
    base, token = where_and_token()
    url = base + path
    if query:
        query = {k: v for k, v in query.items() if v is not None and v != ""}
        if query:
            url += "?" + urllib.parse.urlencode(query, doseq=True)
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Authorization", "Bearer " + token)
    request.add_header("Accept", "application/json")
    request.add_header("User-Agent", "agentric-os-mcp/" + VERSION)
    if data is not None:
        request.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(request, timeout=timeout or TIMEOUT) as response:
            text = response.read().decode("utf-8")
            if not text.strip():
                return {"done": True}
            try:
                return json.loads(text)
            except ValueError:
                return {"text": text}
    except urllib.error.HTTPError as error:
        text = error.read().decode("utf-8", "replace")
        try:
            answer = json.loads(text)
        except ValueError:
            answer = None
        raise Refused(explain(error.code, text, method, path), error.code, answer)
    except urllib.error.URLError as error:
        # only the name of the installation is said: whatever else was pasted into the address stays unsaid
        raise Refused("The installation at %s cannot be reached (%s). Check the address and the network."
                      % (urllib.parse.urlsplit(base).hostname or "the address set", error.reason))
    except (TimeoutError, socket.timeout):
        raise Refused("The installation did not answer within %d seconds." % (timeout or TIMEOUT))


def explain(status, text, method, path):
    """The installation says in words why it refused; that is what the agent and its user should read."""
    detail = text.strip()
    try:
        parsed = json.loads(detail)
        if isinstance(parsed, dict):
            detail = parsed.get("detail") or parsed.get("message") or parsed.get("problems") or ""
            if not isinstance(detail, str):
                detail = json.dumps(detail, ensure_ascii=False)
    except ValueError:
        pass
    # what the web server answers when the installation itself said nothing, e.g. "404 NOT_FOUND"
    if detail.upper().replace(" ", "_") in ("%d_%s" % (status, word) for word in
                                            ("NOT_FOUND", "FORBIDDEN", "UNAUTHORIZED", "CONFLICT")):
        detail = ""
    detail = detail[:2000]
    if status == 401:
        return detail or ("The installation does not accept this token: it is wrong, expired or was revoked. "
                          "Ask an administrator of the installation for a new one.")
    if status == 403:
        return detail or ("This access is not allowed to do that (%s %s). What it may do is set on the access in "
                          "the Control Center; a person with more rights can do it there instead." % (method, path))
    if status == 404:
        return (detail or "Not found: %s" % path) + ". Check the name or key with the matching list tool."
    if status == 405:
        return "There is nothing to %s at %s." % ("read" if method == "GET" else "do", path)
    if status == 409:
        if "already exactly as this draft says" in detail:
            return detail
        return "Refused because things changed meanwhile: %s" % detail
    if status == 422:
        return "Not accepted, what is wrong: %s" % detail
    if status >= 500:
        return "The installation failed to answer (%d): %s" % (status, detail)
    return "Refused (%d): %s" % (status, detail)


def quote(value):
    return urllib.parse.quote(str(value), safe="")


# --- tools -----------------------------------------------------------------------------------------------------

TOOLS = []


def tool(name, description, properties=None, required=None, read_only=True, destructive=False):
    def register(function):
        TOOLS.append({
            "name": name,
            "description": description,
            "inputSchema": {"type": "object", "properties": properties or {}, "required": required or [],
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive, "openWorldHint": False},
            "run": function,
        })
        return function
    return register


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import work_card  # noqa: E402

S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}


@tool("overview",
      "Start here. What the installation is doing and what it is worth: cases waiting for a person, in progress and "
      "done today, and the money of the last `days` days (spent on models, saved in people's time, earned), all "
      "workflows together and each one.",
      {"days": dict(I, description="period for the money, default 30")})
def overview(a):
    return {"now": call("GET", "/api/overview"),
            "results": call("GET", "/api/results", query={"days": a.get("days", 30)})}


@tool("list_workflows", "Workflows (case types): what starts each, whether it runs in Test run or Live, whether it is "
      "on, its tags, and the versions per tenant.")
def list_workflows(a):
    return call("GET", "/api/case-types")


@tool("get_workflow",
      "One workflow with its process (BPMN XML) and its published versions, and `older`: the open cases still on "
      "earlier versions, by version and step (`stepGone`: the current version has no such step). Read this before "
      "proposing a change to it.",
      {"key": S, "tenantId": S, "version": dict(I, description="an earlier published version")}, ["key"])
def get_workflow(a):
    return call("GET", "/api/case-types/%s/definition" % quote(a["key"]),
                query={"tenantId": a.get("tenantId"), "version": a.get("version")})


@tool("restart_older_cases",
      "Starts the open cases a workflow still runs on earlier versions again on its current version, each from the "
      "latest step it reached that the current version has; what it did in other systems is not done twice. A case "
      "somebody took over, one with an action waiting for approval, and one whose redo cannot be done so are left as "
      "they are, each with why. `expect` is how many cases get_workflow's `older.cases` said (nothing is done when it "
      "differs); at most 50 are tried in one call, `remaining` says how many are still on earlier versions. Only on "
      "the user's word, with their reason.",
      {"key": S, "expect": I, "reason": S, "version": dict(I, description="only the cases of this earlier version")},
      ["key", "expect", "reason"], read_only=False, destructive=True)
def restart_older_cases(a):
    return call("POST", "/api/case-types/%s/older-cases/restart" % quote(a["key"]),
                {"expect": a["expect"], "reason": a["reason"], "version": a.get("version")})


@tool("list_blocks",
      "What a workflow's process may be built from: each block with its BPMN element, fields and the errors it can "
      "end with. Read before writing or changing a process.")
def list_blocks(a):
    return call("GET", "/api/blocks")


@tool("check_workflow",
      "Check a process before proposing it, as the installation reads its drawing: what refuses publishing (a step "
      "that can never work, such as a value read before anything sets it, a connection's value no step reads, a "
      "detail an answer does not have); the questions about how it is drawn that are open, which hold a change back "
      "until the drawing changes or a person says they are as intended; those a person said are as intended; those "
      "only shown; and other warnings. Changes nothing.",
      {"processKey": S, "bpmnXml": S}, ["processKey", "bpmnXml"])
def check_workflow(a):
    return checked_said(call("POST", "/api/case-types/validate", {"processKey": a["processKey"], "bpmnXml": a["bpmnXml"]}))


def checked_said(problems):
    """What the installation says of a drawing, each at its step and in its words: what refuses publishing first, then
    the questions about how it is drawn that hold a change back while open, those a person said are as intended, those
    only shown, and the other warnings. Anything else it answers is passed on as it is."""
    if not isinstance(problems, list):
        return problems

    def one(p):
        told = {"said": p.get("message")}
        if p.get("elementId"):
            told["step"] = p["elementId"]
        return told

    def question(p):
        return p.get("question") if isinstance(p.get("question"), dict) else {}

    rows = [p for p in problems if isinstance(p, dict)]
    refused = [one(p) for p in rows if p.get("error")]
    groups = {"questionsOpen": [], "questionsIntended": [], "questionsShown": [], "warnings": []}
    for p in rows:
        if p.get("error"):
            continue
        q = question(p)
        if q.get("state") == "as intended":
            groups["questionsIntended"].append(one(p))
        elif q.get("effect") == "shown" or q.get("state") == "shown":
            groups["questionsShown"].append(one(p))
        elif q.get("effect") == "held":
            groups["questionsOpen"].append(one(p))
        else:
            groups["warnings"].append(one(p))
    said = {"canBePublished": not refused}
    words = [("Publishing it is refused: %d thing%s cannot work as drawn. Change the drawing." % (
        len(refused), "" if len(refused) == 1 else "s")) if refused else "Nothing refuses publishing it."]
    held = len(groups["questionsOpen"])
    if held:
        who = who_holds("applyDespite")
        words.append("%d question%s about how it is drawn %s open: while open, %s a change of it back like a situation "
                     "not checked. Offer the user the change of the drawing that answers each; if they say it is right "
                     "as it is, %s says it is as intended in the Control Center, saying why, never an access token."
                     % (held, "" if held == 1 else "s", "is" if held == 1 else "are", "it holds" if held == 1 else "they hold",
                        who if who else "somebody with the right “Applies changes despite scenarios”"))
    if groups["questionsIntended"]:
        words.append("%d a person said %s as intended." % (len(groups["questionsIntended"]),
                                                          "is" if len(groups["questionsIntended"]) == 1 else "are"))
    if groups["questionsShown"]:
        words.append("%d %s only shown and never hold%s anything back." % (
            len(groups["questionsShown"]), "is" if len(groups["questionsShown"]) == 1 else "are",
            "s" if len(groups["questionsShown"]) == 1 else ""))
    said["said"] = " ".join(words)
    if refused:
        said["refusesPublishing"] = refused
    said.update({k: v for k, v in groups.items() if v})
    return said


@tool("list_rules", "Tables of rules (DMN decisions) workflows ask, including the policies that decide which actions "
      "need a person's approval.")
def list_rules(a):
    return call("GET", "/api/decisions")


@tool("get_rules", "One table of rules with its DMN XML.", {"key": S}, ["key"])
def get_rules(a):
    return call("GET", "/api/decisions/%s" % quote(a["key"]))


@tool("list_texts", "The shared library of texts workflows write from: each with the values it has places for and "
      "the workflows and texts using it.")
def list_texts(a):
    return call("GET", "/api/texts")


@tool("get_text", "One text of the library.", {"key": S}, ["key"])
def get_text(a):
    return call("GET", "/api/texts/%s" % quote(a["key"]))


@tool("list_calculations", "Calculations: numbers workflows work out by formulas, line by line, never by AI (a price after "
      "a discount, a commission, a valuation). Each with its lines (given by the step, or worked out by a formula over the "
      "lines above, said in words), the lines worked out with the examples, the workflows working it out, and how often it "
      "was worked out in the last 30 days and the work by hand that saved. One worked out by the business's own Excel "
      "model (byWorkbook) names a cell of the model for each line instead of a formula. A case's calculated lines are "
      "explained by explain_value (their name is the step's result and the line, such as model.total).")
def list_calculations(a):
    return call("GET", "/api/calculation-sheets")


@tool("get_calculation", "One calculation with its versions.", {"key": S}, ["key"])
def get_calculation(a):
    return call("GET", "/api/calculation-sheets/%s" % quote(a["key"]))


@tool("try_calculation", "Works a calculation out on values without changing anything: a kept one by its key, or the "
      "lines of one being written (as a change of kind calculation carries them). Answers every line with its value and "
      "its formula with the numbers put in, or what stopped it in words. A calculation with columns (such as years) "
      "answers a line by columns with each cell; a check line that does not come to zero is named with its column.",
      {"calculation": S, "lines": {"type": "array", "items": {"type": "object"}, "description": "lines of one being written, instead of a key"},
       "columns": {"type": "array", "items": {"type": "object"}, "description": "columns of one being written: [{key, name, group}]"},
       "values": {"type": "object", "description": "the given lines by key, as numbers: 0.15 for 15%; a line by columns "
                  "as a list in the order of the columns it is given in, or {column: number}"},
       "workbookPath": dict(S, description="the Excel model on this computer the lines being written name cells of; "
                                           "none: the model of `calculation`, if it has one")}, ["values"])
def try_calculation(a):
    body = {"values": a.get("values") or {}}
    if a.get("lines"):
        body["lines"] = a["lines"]
        if a.get("columns"):
            body["columns"] = a["columns"]
        if a.get("calculation"):
            body["calculation"] = a["calculation"]
        if a.get("workbookPath"):
            body["workbook"] = base64.b64encode(local_file(a["workbookPath"])[1]).decode("ascii")
    else:
        body["calculation"] = a.get("calculation")
    return call("POST", "/api/calculation-sheets/try", body)


@tool("read_calculation_workbook",
      "Read a business's own Excel model (an .xlsx on this computer) into the lines of a calculation worked out by it, "
      "instead of writing its formulas again: the installation proposes lines from the model's labels and formulas (each "
      "number formulas use is given, each formula nothing uses is a result), checked against the model and worked out with "
      "its numbers. No AI is asked there and nothing is paid. Answers {name, description, columns, lines (each with its "
      "cell), problems, warnings, note}; nothing is kept. Read the model yourself to give the lines the names the business "
      "uses, mark assumptions and checks, set columns for a model by periods, and keep the keys a calculation's workflows "
      "already give. A cell the model holds words in (a company's name, a country, a ticker) that a case gives is a line "
      "of type text: given, one value, neither a check nor an assumption. Check the lines with check_calculation; then "
      "propose_change kind calculation with the lines as payload and workbookPath, the same file. "
      "Needs the right to propose changes.",
      {"path": dict(S, description="the model's path on this computer")}, ["path"], read_only=False)
def read_calculation_workbook(a):
    name, content = local_file(a["path"])
    return send("POST", "/api/calculation-sheets/read-workbook", content, "application/octet-stream",
                {"name": name})


@tool("try_calculation_on_past_cases", "Works the latest cases a calculation worked out (20 unless `limit` says) out "
      "again with the values each was given then, and the lines as kept or as given in `lines` (a change being written), "
      "and says for each what came out then and now, the change as a share, or why it could not be worked out again. "
      "Use it before proposing a change of a calculation, to say what it would do. Changes nothing.",
      {"calculation": S, "lines": {"type": "array", "items": {"type": "object"}}, "limit": I}, ["calculation"])
def try_calculation_on_past_cases(a):
    body = {"calculation": a["calculation"], "limit": a.get("limit", 20)}
    if a.get("lines"):
        body["lines"] = a["lines"]
    return call("POST", "/api/calculation-sheets/past", body)


@tool("list_agents", "AI agent profiles: instructions, model, the reads they may use, the actions they may propose.")
def list_agents(a):
    return call("GET", "/api/agents")


@tool("get_agent_claims",
      "How an agent's values with quotes went lately (an agent told to give its values with the exact words of their "
      "source, `claims` of its profile): how many values the platform could not confirm and why (words not found, "
      "words saying another value, a value given without words), how many cases went to a person because of it and "
      "what their time cost, what decisions with quotes cost on AI next to those without, and the value most often not "
      "confirmed. Switching it on or changing it is a `agent` change with `claims: {values, unconfirmed: mark|person}`.",
      {"agent": dict(S, description="the agent's key, as list_agents gives it"),
       "days": dict(I, description="how far back, 30 unless said")}, ["agent"])
def get_agent_claims(a):
    return call("GET", "/api/agents/%s/claims" % quote(a["agent"]), query={"days": a.get("days")})


@tool("list_connections",
      "Connected systems: each with its events, operations (reads and actions), whether it is online and how its files "
      "came out when checked against a stand-in of its system (`standInChecked`, in words; check_connection says which "
      "situations failed and what to do).")
def list_connections(a):
    connections = call("GET", "/api/connectors")
    if not isinstance(connections, list):
        return connections
    return [dict(c, standInChecked=stand_in_summary_said(c.get("standInCheck"))) if isinstance(c, dict) else c
            for c in connections]


@tool("get_settings", "Values of this installation that workflows refer to (addresses, time zone, ...).")
def get_settings(a):
    return call("GET", "/api/settings")


@tool("get_prices", "Prices and rates: what each model costs per million tokens, and what an hour of each role costs. "
      "Savings are counted with these.")
def get_prices(a):
    return call("GET", "/api/costs")


@tool("list_knowledge", "Places where the business's knowledge is kept: reachable or not, writable or not, how often "
      "used, what finding cost.")
def list_knowledge(a):
    return call("GET", "/api/knowledge")


@tool("search_knowledge", "What a workflow or an agent would be given for this question from one place of knowledge.",
      {"place": S, "query": S, "limit": I}, ["place", "query"])
def search_knowledge(a):
    return call("POST", "/api/knowledge/%s/search" % quote(a["place"]),
                {"query": a["query"], "limit": a.get("limit", 5)})


@tool("list_cases", "Cases (runs of workflows), newest first. With subjectType and subjectId: the cases of one subject "
      "(an order, a company, a claim), open and finished alike, matched exactly as the event that opened them said it.",
      {"status": dict(S, description="e.g. STUCK, ESCALATED, AWAITING_APPROVAL, RESOLVED"),
       "attention": dict(B, description="only those waiting for a person"),
       "subjectType": dict(S, description="only the cases of a subject of this type, exactly as said, such as order"),
       "subjectId": dict(S, description="only the cases of the subject with exactly this id; it may hold slashes"),
       "limit": I})
def list_cases(a):
    return call("GET", "/api/cases", query={"status": a.get("status"),
                                            "attention": str(a["attention"]).lower() if "attention" in a else None,
                                            "subjectType": a.get("subjectType"), "subjectId": a.get("subjectId"),
                                            "limit": a.get("limit", 20)})


@tool("get_case", "One case: its log, the actions it asked for and why, agent runs, and what started it. Each agent run has "
                  "`knowledge`: what the agent looked up (each search with its query, the entries it was given with how close "
                  "each was and a few lines of it, and what the search cost; on the step's own run, what the whole decision "
                  "looked up) and which of those entries it says its decision rests on (`applied`, with `why` in its words). "
                  "`appliedRecorded: false` means the decision was made before agents said this: what it was given is known, "
                  "what it relied on is not. `removed`: the entry was removed since; what is shown is what the agent was given. "
                  "A step where an agent handles the case towards a goal is under `leads`: the goal, the agent and its checker, "
                  "where it stands (`state`, `waitingFor` in words), its limits and what was used of them (`moves` of `maxMoves`, "
                  "`spent` of `spendLimit`, `deadline`), why it went to a person (`handedWhy`, `handedLimit`), and its `journal`: "
                  "each move with its number, kind, the agent's reason (`why`), what came of it (`result`, `bad`) and its cost, "
                  "with the news that came, people's answers and what the checker said.",
      {"id": S}, ["id"])
def get_case(a):
    return call("GET", "/api/cases/%s" % quote(a["id"]))


@tool("list_questions", "Questions agents that handle cases asked employees and that wait for an answer, oldest first: the "
      "case, the agent and its goal, the question and why it asks, whom it is for, and whether this access may answer it.")
def list_questions(a):
    return call("GET", "/api/questions")


@tool("answer_question",
      "Answer a question an agent that handles a case asked: the agent goes on with the answer. Only with the user's own "
      "answer, on their explicit word. Needs the right to work with cases.",
      {"caseId": S, "questionId": S, "answer": S}, ["caseId", "questionId", "answer"], read_only=False)
def answer_question(a):
    return call("POST", "/api/cases/%s/questions/%s" % (quote(a["caseId"]), quote(a["questionId"])), {"answer": a["answer"]})


@tool("draft_workflow_from_description",
      "Make a new workflow from a description in plain words: the installation's own assistant plans it from what the "
      "connections already offer, the installation checks the plan and keeps everything new (the workflow in test run, its "
      "agents, its approval rules) as one draft under Changes. Nothing is live until a person applies it. Answers at once "
      "with `status: making`; read it with get_workflow_launch until it is ready (`made`: what it holds in words), needs one "
      "thing (`missing`: an action no connection offers, which a person is asked to do meanwhile) or could not be made "
      "(`error`). Needs the right to propose changes.",
      {"description": S, "byHandMinutes": dict(I, description="how long the work takes a person today"),
       "byHandRole": dict(S, description="whose work it is, a role of the price list (get_prices); leave out for the usual one")},
      ["description"], read_only=False)
def draft_workflow_from_description(a):
    return call("POST", "/api/workflow-launches", {k: a[k] for k in ("description", "byHandMinutes", "byHandRole") if k in a})


# how long a final file is waited for while it is read
FINAL_FILE_SECONDS = 90

CARD_MINUTES = {"byHandMinutes": dict(I, description="how long the work takes a person today, as the user says it"),
                "byHandRole": dict(S, description="whose work it is, a role of the price list (get_prices)")}


def card_connections():
    """The connections as they are now; None when they could not be read."""
    try:
        connections = call("GET", "/api/connectors")
    except Refused:
        return None
    return connections if isinstance(connections, list) else None


def card_in(a):
    a = read_in(a, "card", "cardPath", "the card")
    if a.get("card") is None:
        raise Refused("Give the card in `card`, or as a JSON file in `cardPath`")
    return a


@tool("check_work_card",
      "Work done once in this conversation and accepted is to be done again and again: puts it on a card and checks it, "
      "sending nothing. Answers with the card as the user has to see it (`show`, give it whole and word for word), the "
      "sources no connection covers, which people will be asked for each time (`notCovered`), what looks like private data "
      "in it (`privateData`), and `shown`, the stamp make_workflow_from_card asks for. A password or a key is never sent: with one, "
      "or with a part no card has, it says what to take out (`problems`). The card holds only what the user "
      "said, did or accepted: ask for what is missing, never make it up.",
      dict({"card": work_card.SCHEMA, "cardPath": dict(S, description="instead of card: a JSON file on this computer holding it")},
           **CARD_MINUTES))
def check_work_card(a):
    a = card_in(a)
    card = a["card"]
    wrong = work_card.problems(card)
    if wrong:
        return {"canBeSent": False, "problems": wrong}
    connections = card_connections()
    missing = work_card.not_covered(card, connections)
    said = work_card.description(card, missing)
    private = work_card.private_data(card)
    answer = {"canBeSent": True, "show": work_card.shown(card, missing, a.get("byHandMinutes"), a.get("byHandRole")), "notCovered": missing or [],
              "privateData": private, "shown": work_card.stamp(card, said, a.get("byHandMinutes"), a.get("byHandRole")),
              "tellTheUser": [
                  "Nothing has been sent. The whole card goes to the installation and is kept there with the workflow's "
                  "draft; the description made of it is read by the installation's AI model, and the accepted results are "
                  "kept as examples, which its AI model reads when changes are checked on them.",
                  work_card.looked_for(private),
                  "After the user's yes: make_workflow_from_card with this same card and `shown`."]}
    if connections is None:
        answer["tellTheUser"].insert(0, "The installation's connections could not be read, so it is not known which sources they cover.")
    elif missing:
        answer["tellTheUser"].insert(0, "Say first which sources no connection covers: a person will be asked for them each time, "
                                        "until a connection offers them.")
    without = [n for n, one in enumerate(card.get("accepted") or [], 1) if not one.get("reads")]
    if without:
        answer["tellTheUser"].append("For accepted results %s nobody said what the systems answered then. Checks on them will say "
                                     "“not checked” wherever the workflow reads a system, and count them neither right nor wrong."
                                     % ", ".join(str(n) for n in without))
    if not card.get("accepted"):
        answer["tellTheUser"].append("There is no accepted result on the card: the workflow will have nothing to be compared with.")
    return answer


@tool("make_workflow_from_card",
      "Make a permanent workflow from a card the user has seen and said yes to: as draft_workflow_from_description, with "
      "the card kept beside it as where the workflow came from and its accepted results as examples once it is applied. "
      "Only on the user's explicit yes to the card check_work_card showed; `shown` is the stamp it gave, and a card changed "
      "since is refused. Nothing is live until a person applies the draft. Follow it with get_workflow_launch. Needs the "
      "right to propose changes.",
      dict({"card": work_card.SCHEMA, "cardPath": dict(S, description="instead of card: the same JSON file"),
            "shown": dict(S, description="the stamp check_work_card gave for exactly this card")}, **CARD_MINUTES),
      ["shown"], read_only=False)
def make_workflow_from_card(a):
    a = card_in(a)
    card = a["card"]
    wrong = work_card.problems(card)
    if wrong:
        raise Refused("The card cannot be sent: " + "; ".join(wrong))
    said = work_card.description(card, work_card.not_covered(card, card_connections()))
    if a["shown"] != work_card.stamp(card, said, a.get("byHandMinutes"), a.get("byHandRole")):
        raise Refused("This is not the card the user saw: it, or what the connections cover, has changed since. Nothing was "
                      "sent. Run check_work_card again, show the card and ask once more")
    body = {k: a[k] for k in ("byHandMinutes", "byHandRole") if a.get(k) is not None}
    return call("POST", "/api/workflow-launches", dict(body, description=said, card=card))


@tool("get_workflow_launch",
      "Where a workflow made from a description got to: the draft and what it holds, what is missing, how trying it on "
      "examples went (`trial`, `tried`, `asExpected`), and when it was described, drafted, tried and put in test run; for one "
      "made from a card, the card and which accepted results became examples (`acceptedKept`, with `whyNot`). With "
      "workflow instead of id: how long that workflow took to launch and the changes made to it since.",
      {"id": S, "workflow": S})
def get_workflow_launch(a):
    if a.get("workflow"):
        return call("GET", "/api/case-types/%s/launch" % quote(a["workflow"]))
    if not a.get("id"):
        raise Refused("Say which: the id draft_workflow_from_description answered with, or the workflow's key")
    return call("GET", "/api/workflow-launches/%s" % quote(a["id"]))


@tool("try_workflow_draft",
      "Try a workflow made from a description on examples before it is applied: the latest events that would start it, "
      "each run with every action recorded and nothing sent, nothing kept. Read the outcome with get_workflow_launch. "
      "Needs the right to propose changes.",
      {"id": S}, ["id"], read_only=False)
def try_workflow_draft(a):
    return call("POST", "/api/workflow-launches/%s/try" % quote(a["id"]))


@tool("set_workflow_draft_senders",
      "Say which messages a workflow made from a description takes, where other workflows take messages of its "
      "connection too (`routing` of get_workflow_launch): the senders' domains or addresses. The draft brings rows of "
      "Who takes new messages that send these messages to it, applied with the rest of the draft on top of the rows "
      "there are. With `remove`, the rows are taken out of the draft instead. Use the user's own words for the senders; "
      "never make one up. Needs the right to propose changes.",
      {"id": S, "senderDomains": {"type": "array", "items": S, "description": "domains, \"@example.com\" or \"example.com\""},
       "senders": {"type": "array", "items": S, "description": "addresses"},
       "remove": dict(B, description="take the rows out of the draft")}, ["id"], read_only=False)
def set_workflow_draft_senders(a):
    if a.get("remove"):
        return call("POST", "/api/workflow-launches/%s/routing/remove" % quote(a["id"]))
    return call("POST", "/api/workflow-launches/%s/routing" % quote(a["id"]),
                {"senderDomains": a.get("senderDomains") or [], "senders": a.get("senders") or []})


@tool("explain_value",
      "Why a value of a case is what it is: its whole chain back to its sources, as a tree read from the top. Each "
      "node says in words where the node above came from (`says`, `detail`), when, at which step, what it cost "
      "(`cost`), and links to what it rests on: the answer a connected system gave then (`link.kind: read`, read it "
      "with get_kept_answer), the rules and the row that decided, the agent's run and the knowledge it relied on, the "
      "person who changed it and why (`reason`), the exact words an agent quoted and whether the platform found them "
      "(`quote`). `weak` marks a weak source. Take the value's name (and `commandId` as `action` for a value of an "
      "action) from list_weak_values or the case's values.",
      {"caseId": S, "name": dict(S, description="the value's name, as the case's values give it; a part of one such as order.customer.email is followed too"),
       "action": dict(S, description="the action the value is of (commandId); absent: a value of the case")},
      ["caseId", "name"])
def explain_value(a):
    return call("GET", "/api/cases/%s/values/explain" % quote(a["caseId"]), query={"name": a["name"], "action": a.get("action")})


@tool("list_weak_values",
      "The values of a case, each with where it came from in a few words, and apart in `weak` those whose source is "
      "weak: words an agent quoted that the platform did not find or that do not say the value (`quote`), a value a "
      "person changed without saying why (`reason`), an answer that was not kept (`source`). `kept: false` means the "
      "case ran before the platform kept where values came from. Use it to check a case value by value, then "
      "explain_value for any that matters.",
      {"caseId": S}, ["caseId"])
def list_weak_values(a):
    return call("GET", "/api/cases/%s/values" % quote(a["caseId"]))


@tool("get_kept_answer",
      "What a connected system answered to one read of a case, as it was then (the case's snapshot of its source): "
      "the connection, what was read and with what, when, and the answer. The id is a `read` link of explain_value.",
      {"caseId": S, "read": I}, ["caseId", "read"])
def get_kept_answer(a):
    return call("GET", "/api/cases/%s/reads/%s" % (quote(a["caseId"]), quote(a["read"])))


@tool("get_case_decisions",
      "What the rules decided in a case, each time a table was asked: what it saw and where each of those values came "
      "from, the table as it was with the row that decided (`row`, null when none fitted), what it said, and who "
      "last changed the table and why.",
      {"caseId": S}, ["caseId"])
def get_case_decisions(a):
    return call("GET", "/api/cases/%s/decisions" % quote(a["caseId"]))


@tool("report_correction",
      "Say a value of a case is wrong and how it should be, as a person would with “This is wrong” on the case: "
      "`name` as the case's values give it (and `action`, its commandId, for a value of an action), `value` how it "
      "should be, `reason` why in one line, `wrongIn` where it went wrong if known (agent, rules, knowledge, step, "
      "source for the other system itself, unknown; absent: where its chain says it came from). In the case it is "
      "used where it still can be: an action waiting for approval goes with it and still waits for whoever decides, a "
      "case still running goes on with it, a case that has gone further is kept as an example with it as the right "
      "answer; nothing done in another system is changed. Corrections of the same value in the same place become "
      "one problem for the Improver to draft a fix for. The answer says in `words` what it did. Only on the user's "
      "explicit word, with the value they gave. Needs the right to work with cases.",
      {"caseId": S, "name": dict(S, description="the value's name, as the case's values give it"),
       "action": dict(S, description="the action the value is of (commandId); absent: a value of the case"),
       "value": dict(S, description="how it should be, as the user said it"),
       "reason": dict(S, description="why, one line of up to 300 characters"),
       "wrongIn": dict(S, description="where it went wrong: agent, rules, knowledge, step, source or unknown")},
      ["caseId", "name", "value"], read_only=False, destructive=True)
def report_correction(a):
    body = {"name": a["name"], "value": a["value"]}
    for key in ("action", "reason", "wrongIn"):
        if a.get(key):
            body[key] = a[key]
    return call("POST", "/api/cases/%s/corrections" % quote(a["caseId"]), body)


@tool("compare_final_file",
      "The final file of a finished case, as the user really handed it over, next to the file the case made: gives the file "
      "from this computer to the case, waits until it is read, and answers what differs in the text and the tables, each "
      "difference with its number. With `file` instead of `path`: a file the case has already. Changes nothing else. Ask the "
      "user about every difference whether it has to be so from now on or was so this once, and send their answers with "
      "decide_final_file. Pictures, fonts and the look of the pages are not compared: say so. Only on the user's word. Needs "
      "the right to work with cases.",
      {"caseId": S, "path": dict(S, description="the final file on this computer"),
       "file": dict(S, description="or the id of a file of the case, from list_case_files"),
       "made": dict(S, description="the file the case made, by its id; needed when it made several")},
      ["caseId"], read_only=False)
def compare_final_file(a):
    if bool(a.get("path")) == bool(a.get("file")):
        raise Refused("Give the final file either as `path` on this computer or as `file`, one the case has already")
    case = quote(a["caseId"])
    if not a.get("file") and not (call("GET", "/api/cases/%s" % case).get("opsCase") or {}).get("closed", True):
        # said before the file is given, which would otherwise stay with a case it cannot be compared in
        raise Refused("The case has not ended yet, so the file was not given to it. Compare the final file once it has ended; "
                      "a value of a case that goes on is corrected in the case itself")
    file = a.get("file") or send_file("/api/cases/%s/files" % case, a["path"])["id"]
    body = {"file": file}
    if a.get("made"):
        body["made"] = a["made"]
    until = time.time() + FINAL_FILE_SECONDS
    while True:
        listed = call("GET", "/api/cases/%s/files" % case)
        reading = [f["name"] for f in listed if f.get("status") in ("waiting", "reading") and f.get("id") in (file, a.get("made"))]
        if not reading:
            break
        if time.time() > until:
            return {"file": file, "status": "reading", "said": "“%s” is still being read. Ask again in a minute with `file` "
                                                               "instead of `path`, so that it is not given twice" % reading[0]}
        time.sleep(2)
    return call("POST", "/api/cases/%s/final-files" % case, body)


@tool("decide_final_file",
      "What the user said of the differences compare_final_file showed: each a rule from now on (`rule: true`) or so this "
      "once (`rule: false`), with why in a line. A rule becomes a correction of the value the document was made from: the case "
      "is kept as an example with it and a change is looked for, which a person applies. Where `words` says nothing is drafted "
      "by itself, offer to propose the change of the workflow or the template. Only with the user's own answer for each "
      "difference; leave out those they did not answer. A difference is decided once. Needs the right to work with cases.",
      {"caseId": S, "comparison": dict(S, description="the id compare_final_file answered with"),
       "differences": {"type": "array", "items": {"type": "object", "properties": {
           "n": dict(I, description="the difference's number"), "rule": B,
           "why": dict(S, description="why, one line of up to 300 characters")}, "required": ["n", "rule"], "additionalProperties": False}}},
      ["caseId", "comparison", "differences"], read_only=False)
def decide_final_file(a):
    return call("POST", "/api/cases/%s/final-files/%s/decisions" % (quote(a["caseId"]), quote(a["comparison"])),
                {"differences": a["differences"]})


@tool("list_corrections",
      "Values people said were wrong and how they should be, with what each did in the case (`used`) and how far "
      "fixing it went (`status`: OPEN nothing drafted yet, DRAFTED a change waits, FIXED applied, DECLINED the change "
      "was declined, NO_FIX the Improver found no change, SOURCE to be fixed in the other system), with the change "
      "(`changeId`) and the problem (`problemId`). With `caseId`, those of one case; without, the ones made with this "
      "access.",
      {"caseId": dict(S, description="the case; absent: the corrections made with this access")})
def list_corrections(a):
    if a.get("caseId"):
        return call("GET", "/api/cases/%s/corrections" % quote(a["caseId"]))
    return call("GET", "/api/corrections/mine")


@tool("get_redo_plan",
      "What doing a case again from one of its steps would do, with the values people corrected, on the version of its "
      "workflow chosen: the steps it went through that that version has (`left`: those it does not), and for each action "
      "done after the step in another system what redoing does with it as its connection says (`does`: again; "
      "cancel-first, with the action that cancels it in `undo`; ask, sent again only when the user says so; stops, the "
      "redo cannot be done from there). `can` and `says` say whether and why not; `from` absent: right after the step "
      "that worked out the latest corrected value, or for a case that had not ended the latest step it reached. A case "
      "that has not ended is offered when it stopped, or with `anyway`: where it is is stopped first (`stopsFirst`). "
      "`ranOn`, `on` and `latest` are versions of the workflow. `aiThen` is what those steps spent on AI the first time.",
      {"caseId": S, "from": dict(S, description="the step to do it again from, as `steps` names it"),
       "version": dict(I, description="the version of the workflow to start it on; absent: an ended case on the one it ran on, "
                                      "one that had not ended on the latest"),
       "anyway": dict(B, description="also a case still going that has not stopped")},
      ["caseId"])
def get_redo_plan(a):
    path = "/api/cases/%s/redo" % quote(a["caseId"])
    query = {"from": a.get("from"), "version": a.get("version"), "anyway": "true" if a.get("anyway") else None}
    return call("GET", path, query={k: v for k, v in query.items() if v is not None} or None)


@tool("redo_case",
      "Do a case again from a step, as get_redo_plan says: a case that had not ended is stopped where it is first; what "
      "is to be cancelled is cancelled in the other system, then the case runs again from the step, on the version "
      "chosen, with the values people corrected. What was sent goes out again only for the actions in `sendAgain` "
      "(their `command` from the plan). It acts in other systems for real: tell the user first what is cancelled and "
      "what is sent again, and do it only on their explicit word. `reason` is required for a case that had not ended. "
      "Needs the right to work with cases.",
      {"caseId": S, "from": dict(S, description="the step to do it again from"),
       "sendAgain": {"type": "array", "items": S, "description": "actions sent before that are to go out again; absent: none"},
       "reason": dict(S, description="why, one line of up to 300 characters"),
       "version": dict(I, description="the version of the workflow to start it on, as for get_redo_plan"),
       "anyway": dict(B, description="also a case still going that has not stopped")},
      ["caseId", "from"], read_only=False, destructive=True)
def redo_case(a):
    body = {"from": a["from"], "sendAgain": list(a.get("sendAgain") or [])}
    for key in ("reason", "version"):
        if a.get(key) is not None:
            body[key] = a[key]
    if a.get("anyway"):
        body["anyway"] = True
    return call("POST", "/api/cases/%s/redo" % quote(a["caseId"]), body)


@tool("close_case",
      "Close a case without going on: one that stopped (a step failed, or it waits at a step nobody is asked to do), "
      "or, with `anyway`, any open case the automation still runs that the user says is not to go on. Nothing more of "
      "it runs and nothing is sent anywhere; it ends as cancelled, with the reason in its history. It cannot be undone. "
      "Only on the user's explicit word. Needs the right to work with cases.",
      {"caseId": S, "reason": dict(S, description="why it is closed, in the user's words; required with `anyway`"),
       "anyway": dict(B, description="also a case the automation still runs")},
      ["caseId"], read_only=False, destructive=True)
def close_case(a):
    body = {"reason": a.get("reason")}
    if a.get("anyway"):
        body["anyway"] = True
    return call("POST", "/api/cases/%s/close-without-retry" % quote(a["caseId"]), body)


@tool("take_over_case",
      "Take over a case to finish it by hand: one that stopped, or, with `anyway`, any open case the automation still "
      "runs. The case becomes the caller's and the automation does nothing more in it; once they say it is dealt with "
      "on its page, its workflow ends and the case closes with them. Only on the user's explicit word. Needs the right "
      "to work with cases.",
      {"caseId": S, "reason": dict(S, description="why, in the user's words; required with `anyway`"),
       "anyway": dict(B, description="also a case the automation still runs")},
      ["caseId"], read_only=False)
def take_over_case(a):
    body = {"reason": a.get("reason")}
    if a.get("anyway"):
        body["anyway"] = True
    return call("POST", "/api/cases/%s/take-over" % quote(a["caseId"]), body)


@tool("list_approvals",
      "Actions in connected systems waiting for a person's decision, each with the reason given. One asked for again "
      "(its case started again from a step, its step tried again, or a value corrected) says first what came before "
      "(`asked before`): whether the same step's action went out already, done or not known whether done, so that "
      "approving this one may do it twice (tell the user that whole, before anything else, and to look in the other "
      "system first); which values were corrected since, by whom and why; and who had approved the one that never "
      "went out. An action that takes files of the case (a letter's attachments) says which go with it (`files that go`, by "
      "name and size; `files.list` has each with its id): exactly those go, or the action is refused, so name them to the "
      "user before asking for a yes. `look first` says what is wrong with them, a file no longer in the case or a text that "
      "speaks of an attachment that does not go: tell the user that before anything else.")
def list_approvals(a):
    answer = call("GET", "/api/approvals")
    if not isinstance(answer, list):
        return answer
    return [approval_said(x) for x in answer]


def _size_said(size):
    if not isinstance(size, (int, float)):
        return None
    for unit, bytes_ in (("MB", 1024 * 1024), ("KB", 1024)):
        if size >= bytes_:
            return "%s %s" % (("%.1f" % (size / bytes_)).replace(".0", ""), unit)
    return "%d bytes" % size


def _files_said(files):
    """Files of a case as a person names them: by name and size."""
    return ", ".join(f["name"] + (" (%s)" % _size_said(f["size"]) if _size_said(f.get("size")) else "") for f in files) or "none"


def _from_to(was, now):
    """What a value was and is: files of the case by name and size, anything else as it is."""
    def files(value):
        return isinstance(value, list) and all(isinstance(f, dict) and f.get("caseFile") is True and f.get("name") for f in value)
    if not ((was or now) and files(was or []) and files(now or [])):
        return "%s → %s" % (json.dumps(was, ensure_ascii=False), json.dumps(now, ensure_ascii=False))
    said = "%s → %s" % (_files_said(was or []), _files_said(now or []))
    ids = {f["name"]: f.get("id") for f in was or []}
    other = [f["name"] for f in now or [] if f["name"] in ids and ids[f["name"]] != f.get("id")]
    return said + (" (%s: another file of the same name)" % ", ".join(other) if other else "")


def _with_files_said(approval):
    """The files that go with an action in words, and first what is wrong with them."""
    files = approval.get("files")
    if not isinstance(files, dict):
        return approval
    going = [f for f in files.get("list") or [] if isinstance(f, dict) and f.get("name")]
    wrong = ["%s is no longer in the case, so the action will be refused, not done without it." % f["name"] for f in going if f.get("there") is False]
    if files.get("speaksOfMore"):
        wrong.append("Its text speaks of a file that does not go with it.")
    return dict({"look first": " ".join(wrong)} if wrong else {}, **dict({"files that go": _files_said(going)}, **approval))


def approval_said(approval):
    """One action waiting for a decision, with what came before it (before) said first: what may be done twice, then
    what changed since it was last asked and who had approved it."""
    if not isinstance(approval, dict):
        return approval
    approval = _with_files_said(approval)
    before = approval.get("before")
    if not isinstance(before, dict):
        return approval
    said = []
    if before.get("wentWords"):
        said.append(before["wentWords"])
    elif before.get("went"):
        said.append("An action of the same step went out before: it may be done twice; look in the other system first.")
    changes = [c for c in before.get("changes") or [] if isinstance(c, dict)]
    if changes:
        parts = []
        for c in changes:
            one = "“%s” %s" % (c.get("name"), _from_to(c.get("from"), c.get("to")))
            if c.get("byName") or c.get("by"):
                one += ", corrected by %s" % (c.get("byName") or c.get("by")) + (" (%s)" % c["reason"] if c.get("reason") else "")
            else:
                one += ", as it is now"
            parts.append(one)
        said.append("Since it was last asked: " + "; ".join(parts) + ".")
    if before.get("approvedByName") or before.get("approvedBy"):
        said.append("%s had approved it as it was; it did not go out." % (before.get("approvedByName") or before["approvedBy"]))
        if not changes:
            said.append("Its values are the same: the rules now ask somebody else to decide it.")
    return dict({"asked before": " ".join(said)}, **approval) if said else approval


@tool("list_case_files",
      "The files given to a case (a report, a scan, a book of figures), newest first: each with how far reading it went "
      "(`status`: waiting, reading, read, partly when some pages could not be read, failed, kept when nothing reads "
      "documents or when a step made it and it is not a kind that is read, which is no problem), how many `pages` and how they were read (`reading.readBy`: as text, as tables, by a model that reads "
      "pictures; `reading.unreadPages`), why in words (`problem`), what reading it cost (`cost.dollars`; `cost.unpriced` "
      "when a model it used has no price) and how many of its pages agents quoted for values of the case (`quotedPages`).",
      {"caseId": S}, ["caseId"])
def list_case_files(a):
    return call("GET", "/api/cases/%s/files" % quote(a["caseId"]))


@tool("give_case_file",
      "Give a case a file from this computer (a PDF, a scan, an Excel or Word file, a text; up to the installation's "
      "largest file, 100 MB unless it says otherwise). The connection that reads documents then reads it page by page; "
      "reading scanned pages with a model costs money, counted with the case. A workflow waiting for its documents goes on "
      "once the file is read. Only on the user's word. Needs the right to work with cases.",
      {"caseId": S, "path": dict(S, description="the file's path on this computer")}, ["caseId", "path"], read_only=False)
def give_case_file(a):
    return send_file("/api/cases/%s/files" % quote(a["caseId"]), a["path"])


@tool("read_case_file_again",
      "Have a file of a case read again: after it failed or was only partly read, or once a connection that reads "
      "documents has been added. Reading again costs again what reading cost. Needs the right to work with cases.",
      {"caseId": S, "file": dict(S, description="the file's id, from list_case_files")}, ["caseId", "file"], read_only=False)
def read_case_file_again(a):
    return call("POST", "/api/cases/%s/files/%s/read" % (quote(a["caseId"]), quote(a["file"])))


@tool("remove_case_file",
      "Remove a file from a case and from what the connection that read it remembers: agents can no longer find in it; "
      "values already quoted from it keep their quote. It cannot be undone (give the file again to have it back). Only on "
      "the user's explicit word. Needs the right to work with cases.",
      {"caseId": S, "file": dict(S, description="the file's id, from list_case_files")}, ["caseId", "file"], read_only=False,
      destructive=True)
def remove_case_file(a):
    return call("DELETE", "/api/cases/%s/files/%s" % (quote(a["caseId"]), quote(a["file"])))


@tool("search_case_files",
      "Find in the files of a case the pages that have what is asked, best first, as the case's agents find them: by "
      "their words and, where the installation is set up for it, by what they mean. Each page found has its file, number, "
      "the lines around what was found and the page's whole text, so it can be quoted with its page; `cost` is what "
      "finding cost, counted with the case.",
      {"caseId": S, "query": dict(S, description="what to look for, in plain words or the document's own"),
       "limit": dict(I, description="how many pages at most, default 5, at most 20"),
       "file": dict(S, description="only in this file of the case, by its id")}, ["caseId", "query"])
def search_case_files(a):
    return call("GET", "/api/cases/%s/files/search" % quote(a["caseId"]),
                query={"query": a["query"], "limit": a.get("limit"), "file": a.get("file")})


@tool("read_case_file_page",
      "One page of a file of a case, its whole text (tables as rows between bars), how it was read and, when it could not "
      "be, why.",
      {"caseId": S, "file": dict(S, description="the file's id, from list_case_files"), "page": I}, ["caseId", "file", "page"])
def read_case_file_page(a):
    return call("GET", "/api/cases/%s/files/%s/pages/%s" % (quote(a["caseId"]), quote(a["file"]), quote(a["page"])))


@tool("retry_case", "Send a stuck case on its way again: its failed step is tried once more. A case that waits at a "
      "step nobody is asked to do (`stopped.deadEnd` in get_case) cannot be retried: start it again from a step "
      "(redo_case), take it over or close it. Needs the right to work with cases.", {"id": S}, ["id"], read_only=False)
def retry_case(a):
    return call("POST", "/api/cases/%s/retry" % quote(a["id"]))


@tool("decide_approval",
      "Approve or decline an action waiting for a decision. Approving lets it act in the connected system for real. "
      "To approve with some of its values changed, give them in `arguments` (only values the action has; the files cannot be changed "
      "here: decline it, or have the case say other ones; the "
      "approval rules judge it again) and say why in `reason`, one line: it is kept with the case and with each value "
      "changed. Only on the user's explicit word. When list_approvals says it was asked before and the same step's "
      "action went out already, tell the user that first: approving may do it twice. Approving one that was open while "
      "a value was corrected does not send it; the one asked in its place appears in a few seconds. Needs the right to "
      "work with cases.",
      {"commandId": S, "approved": B,
       "arguments": {"type": "object", "description": "values of the action changed before approving, by name"},
       "reason": dict(S, description="why the values were changed, one line of up to 300 characters")},
      ["commandId", "approved"], read_only=False, destructive=True)
def decide_approval(a):
    body = {"approved": bool(a["approved"])}
    if a.get("arguments"):
        body["arguments"] = a["arguments"]
    if a.get("reason"):
        body["reason"] = a["reason"]
    return call("POST", "/api/approvals/%s" % quote(a["commandId"]), body)


@tool("list_repeated_changes",
      "Values people keep changing at the same step of the same workflow before they approve its action, the most "
      "changed first: how many times (`changes`), in how many cases, how many said why (`withReason`), and the latest "
      "changes from what to what, by whom and why. A correction people make again and again is a rule, an entry of "
      "the knowledge or an agent's instructions to put right: propose that change as a draft.",
      {"days": dict(I, description="how far back to look, 1 to 365; 30 unless said"),
       "least": dict(I, description="how many changes make a value repeated, at least 2")})
def list_repeated_changes(a):
    return call("GET", "/api/approvals/repeated-changes", query={"days": a.get("days"), "least": a.get("least")})


# problems: what is wrong with the installation or works badly in it, what it costs, and what was drafted about it

@tool("list_problems",
      "What is wrong with the installation or works badly in it now, the latest found first. Each problem says what "
      "is wrong (`what`), why (`cause`), what it costs (`worth`: work standing still, `perDay`, `perMonth`: work "
      "people do again or that is not saved, `overUsual`: AI spent above a usual day; `unpriced` when nobody said "
      "what the work is worth), where (`where`: workflow, step, agent, connection), what a person can open "
      "(`actions`), the drafts already made about it (`changes`, `draftWaiting`, each declined one with "
      "`declinedBecause`) and what the installation's own agent found in the cases behind it (`findings`, newest "
      "first: `common`, the `cases` it rests on, `missing`, `next` (change, new workflow or nothing), `change`, "
      "`newWorkflow` (name, startsOn, steps, the agents, rules, texts and connections it needs, handsToPerson), "
      "`saves` and `risks`). A finding is the starting point for changing a workflow or building a new one. Kinds include steps that keep failing, "
      "connections gone silent, AI spending far above usual, unusual situations that keep coming back, agents "
      "people often correct and workflows that hand many cases to people. Before drafting a change about one, look "
      "at its `changes`: somebody may be on it already.",
      {"gone": dict(B, description="also the problems that went away, after those there are now"), "limit": I})
def list_problems(a):
    return call("GET", "/api/problems", query={"gone": str(a["gone"]).lower() if "gone" in a else None,
                                               "limit": a.get("limit", 50)})


@tool("get_problem", "One problem as list_problems gives it, as it is now; `present: false` when it went away.",
      {"id": I}, ["id"])
def get_problem(a):
    return call("GET", "/api/problems/%s" % quote(a["id"]))


@tool("list_repeating_situations",
      "Unusual situations agents keep meeting since they last changed, the most frequent first: what blocked the "
      "agent (`blockers`), how many cases and how often, what it cost in AI and in people's time (`monthly`: by the "
      "month), the ways it can be closed for good (`ways`), and a draft already waiting (`draft`).")
def list_repeating_situations(a):
    return call("GET", "/api/situations/repeating")


@tool("close_situation",
      "Close a repeating situation for good in one of its `ways`: allow (the agent may do what it needed), permit (a "
      "person allows it once each time), wait (wait and ask again), instruct (tell the agent what to do; `text` "
      "required), knowledge (the question goes to the knowledge, `text` optional). Except for knowledge it writes a "
      "draft of the agent under Changes, made about the problem the situation is; nothing takes effect before the "
      "draft is applied.",
      {"key": dict(S, description="the situation's key from list_repeating_situations"),
       "way": {"type": "string", "enum": ["allow", "permit", "wait", "instruct", "knowledge"]},
       "text": S},
      ["key", "way"], read_only=False)
def close_situation(a):
    return call("POST", "/api/situations/close", {k: a[k] for k in ("key", "way", "text") if k in a})


@tool("test_run",
      "How a workflow in Test run is doing: how many of its cases a person compared with what they would have done "
      "and found the same, different or not needed, and whether switching it to Live would be asked about first. "
      "Without `workflow`: the test run cases waiting for a person to compare them.",
      {"workflow": dict(S, description="workflow key"), "limit": I})
def test_run(a):
    if a.get("workflow"):
        return call("GET", "/api/case-types/%s/test-run" % quote(a["workflow"]))
    return call("GET", "/api/test-runs/waiting", query={"limit": a.get("limit", 20)})


# drafts

def change(answer):
    """One change, with what must not be missed (can it be applied?) ahead of the long before and after."""
    if not isinstance(answer, dict) or "status" not in answer:
        return answer
    first = ("id", "kind", "target", "tenantId", "status", "nextStep", "problems", "warnings", "liveChanged", "note")
    lead = {k: answer[k] for k in first if k in answer and not (k == "nextStep" and answer[k] is None)}
    if answer.get("status") == "DRAFT":
        if not answer.get("nextStep"):
            # an installation from before `nextStep` says nothing of it; the draft is still only a draft
            lead["nextStep"] = (REVERT_NOT_YET if answer.get("reverts") else
                                "Nothing has changed yet: this is a draft. It becomes live when it is applied by "
                                "somebody who may apply changes")
        if answer.get("kind") == "workflow-scenarios" and answer.get("problems") and \
                all(str(said).startswith("There is no workflow ") for said in answer["problems"]):
            lead["canBeApplied"] = ("not on its own: its workflow is not live yet. It goes live in the same step as the draft of the workflow: "
                                    "apply_change of that draft with `approve`")
        elif answer.get("problems"):
            lead["canBeApplied"] = "no: fix the problems first (update_change)"
        elif answer.get("liveChanged"):
            lead["canBeApplied"] = "no: what is live changed since; propose it again from what is live now"
        elif isinstance(answer.get("check"), dict) and answer["check"].get("state") == "held":
            lead["canBeApplied"] = "not yet: its check holds it back. " + str(answer["check"].get("said") or "")
        elif isinstance(answer.get("check"), dict):
            lead["canBeApplied"] = "not known here: its checks may hold it back; nothing is live until it is applied"
        else:
            lead["canBeApplied"] = "yes; nothing is live until it is applied"
    lead.update({k: v for k, v in answer.items() if k not in lead and not (k == "nextStep" and v is None)})
    return lead


@tool("list_change_kinds",
      "What can be changed through drafts: each kind with what it targets and what its payload carries. Read before "
      "the first propose_change.")
def list_change_kinds(a):
    return call("GET", "/api/changes/kinds")


@tool("propose_change",
      "Propose a change as a draft. Nothing live changes until the draft is applied. The draft is checked at once; "
      "its problems come back in the answer and it cannot be applied until they are fixed. Kinds and their payloads: "
      "list_change_kinds. `payload` is the same body the installation's own editor saves. For a workflow, fields left "
      "out are taken from what is live, so {shadow: true} alone switches it to Test run (actions recorded, not sent) "
      "and {shadow: false} makes it Live. The answer says how many situations the workflows the draft changes are "
      "obliged to have checked are not checked by approved scenarios (`notReady`), and lists them.",
      {"kind": dict(S, description="from list_change_kinds, e.g. workflow, rules, text, agent, connection, settings, "
                                   "prices, knowledge"),
       "target": dict(S, description="what is changed: workflow key, rules key, text key, agent key, connection "
                                     "name; for knowledge the place (new entry) or place/entryId"),
       "tenantId": S,
       "payload": {"type": "object"},
       "remove": B,
       "note": dict(S, description="why, in words the person who applies it will read"),
       "problem": dict(I, description="the problem the draft is about (id from list_problems): the draft then says "
                                      "why it was made, and the problem lists it"),
       "workbookPath": dict(S, description="for a calculation worked out by an Excel model: the model's path on this "
                                           "computer, sent as the payload's workbook"),
       "payloadFile": dict(S, description="instead of `payload`: the path on this computer of a JSON file holding it; "
                                          "for a large one")},
      ["kind", "note"], read_only=False)
def propose_change(a):
    a = read_in(a, "payload", "payloadFile", "the payload")
    body = {k: a[k] for k in ("kind", "target", "tenantId", "payload", "remove", "note", "problem") if k in a}
    if a.get("workbookPath"):
        body["payload"] = dict(body.get("payload") or {})
        body["payload"]["workbook"] = base64.b64encode(local_file(a["workbookPath"])[1]).decode("ascii")
    return with_obligations(change(call("POST", "/api/changes", body)))


@tool("update_change", "Change a draft that is not applied yet (e.g. to fix its problems). Only drafts this access "
      "wrote.", {"id": S, "payload": {"type": "object"}, "remove": B, "note": S,
                 "payloadFile": dict(S, description="instead of `payload`: the path on this computer of a JSON file "
                                                    "holding it; for a large one")}, ["id"], read_only=False)
def update_change(a):
    a = read_in(a, "payload", "payloadFile", "the payload")
    body = {k: a[k] for k in ("payload", "remove", "note") if k in a}
    return change(call("PUT", "/api/changes/%s" % quote(a["id"]), body))


@tool("list_changes", "Drafts waiting to be applied, and the history of applied changes (by people and by agents). "
      "Each says the problem it was made about (`because`), when one was named.",
      {"status": {"type": "string", "enum": ["DRAFT", "APPLIED", "DISCARDED"]}, "kind": S, "target": S,
       "problem": dict(I, description="only the changes made about this problem"), "limit": I})
def list_changes(a):
    return call("GET", "/api/changes", query={k: a.get(k) for k in ("status", "kind", "target", "problem", "limit")})


@tool("get_change", "One change: what was live (before), what it makes (after), its problems and warnings, who made "
      "it and why, and liveChanged: true when what is live changed since, so applying would be refused.",
      {"id": S}, ["id"])
def get_change(a):
    return change(call("GET", "/api/changes/%s" % quote(a["id"])))


@tool("apply_change",
      "Make a draft live. Only with the user's explicit word for this draft, and only after showing them what it "
      "changes. Needs an access with the right to apply; without it, a person applies it in the Control Center. "
      "Refused while the draft has problems or when what is live changed since the draft was made. For a change of an "
      "agent, `askAgain` puts the cases it handed to people, still waiting, to it again once applied (it only decides; "
      "a person does what it says on each case); read how many and what it costs first with `GET "
      "/api/changes/{id}/ask-again` (read_api). For a change of a connection's files, a program of it that was "
      "running is started again on the new files by itself; `program` in the answer says what became of it and what, "
      "if anything, a person has to do. A draft of a workflow that has scenarios (or of the rules, texts, agents, "
      "calculations or connections it names) is refused until its scenarios have passed on exactly what it would make "
      "live: run_scenarios with its changeId first; the refusal names who may apply it anyway. `despite` applies it "
      "anyway, with the reason kept in history: only on the user's explicit word for this draft after they saw what "
      "failed, and only a person with the right may do it (an access token never can). A change of a workflow whose "
      "scenarios nobody approved goes live with a warning that nothing checked it: tell the user (`tellTheUser`). "
      "Before applying, it reads what the workflows the draft changes are obliged to have checked: while situations "
      "that hold a change back are not checked, or questions about how a workflow is drawn are open, nothing is applied "
      "and they are listed; where the draft lets agents move a result further than a person confirmed, that is said first, and "
      "agreeing to what is not checked does not settle it; offer the user scenarios for the situations and a change of the drawing for the questions, "
      "and pass `uncheckedAgreed` only once the user, having seen them, still wants it live. "
      "To have a new workflow and its scenarios go live together, or to approve scenarios with any draft of a workflow or of scenarios, "
      "give `approve` and `userWords`: the draft, the draft of its scenarios waiting beside it and the approval take effect in one step, all "
      "of it or nothing. The same holds as for approve_scenarios: show the user each of them in full first (get_scenarios with "
      "changeId and `names`), ask plainly whether they approve these and want the draft live, and quote their clear yes to both; an AI never "
      "approves its own criteria. They have to have passed on this draft (run_scenarios), and the approval makes the check stricter: "
      "situations none of them checks hold the draft back. Whether it is then applied is "
      "the installation's to say.",
      {"id": S, "askAgain": B,
       "uncheckedAgreed": dict(B, description="the user saw the situations not checked and the questions about how it is "
                                              "drawn still open, as this tool listed them, and still wants the draft applied"),
       "despite": dict(S, description="only on the user's explicit word: why it is applied although its scenarios did "
                                      "not pass, in their words; kept in history"),
       "approve": {"type": "array", "items": S, "description": "names of the scenarios the user approves with this draft, each shown to them "
                                                               "in full with get_scenarios (changeId, names)"},
       "userWords": dict(S, description="with `approve`: the user's own words, quoted as they wrote them, approving exactly these scenarios "
                                        "and wanting the draft live; never your summary and never words you wrote for them; kept in history")},
      ["id"], read_only=False, destructive=True)
def apply_change(a):
    if a.get("approve") is not None:
        return apply_approving(a)
    if a.get("uncheckedAgreed"):
        workflows, unchecked, open_ones = draft_obligations(a["id"])
    else:
        # each may take a while on a large workflow, so both are asked for at once
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as beside:
            reach = beside.submit(reach_of_draft, a["id"])
            workflows, unchecked, open_ones = draft_obligations(a["id"])
            moved, unread = reach.result()
        if open_ones:
            try:
                kind = (call("GET", "/api/changes/%s" % quote(a["id"])) or {}).get("kind")
            except Refused:
                kind = None
            return not_applied(workflows, unchecked, moved, unread, kind)
    body = {"askAgain": bool(a.get("askAgain"))}
    if a.get("despite") is not None:
        if not str(a["despite"]).strip():
            raise Refused("Nothing was applied: applying despite scenarios that did not pass needs the reason, in the "
                          "user's words; it is kept in history.")
        body["despite"] = str(a["despite"]).strip()
    try:
        applied = change(call("POST", "/api/changes/%s/apply" % quote(a["id"]), body))
    except Refused as refused:
        if refused.answer.get("held") or (refused.status == 403 and body.get("despite")) \
                or (refused.status == 422 and "scenario" in str(refused).lower()):
            raise Refused(held_said(refused, a["id"]), refused.status, refused.answer)
        raise
    if isinstance(applied, dict) and applied.get("status") == "APPLIED" and applied.get("warnings"):
        applied = dict({"tellTheUser": applied["warnings"]}, **applied)
    if isinstance(applied, dict) and open_ones:
        applied = dict({"notChecked": unchecked}, **applied)
    elif isinstance(applied, dict) and workflows is None and unchecked:
        applied["obligations"] = unchecked
    return after_applying(applied, workflows)


def apply_approving(a):
    """Makes a draft live together with the draft of its scenarios and passes on the person's approval of them, in one step
    of the installation, which checks the draft as if they were approved. What it lets through all the same, such as a place
    that was open before the draft, is said first here, as when a draft is applied without approving."""
    names = [str(n) for n in a["approve"]] if isinstance(a["approve"], list) else []
    if not names:
        raise Refused("Nothing was applied: say by name which scenarios the user approves with the draft (approve), or leave `approve` out to "
                      "apply it without approving any.")
    words = a.get("userWords")
    if not isinstance(words, str) or not words.strip():
        raise Refused("Nothing was applied and nothing approved: approving needs the user's own words (userWords). Show them each of these "
                      "scenarios in full (get_scenarios with changeId and names), ask whether they approve them and want the draft live, and "
                      "pass on their answer as they wrote it.")
    if a.get("despite") is not None:
        raise Refused("Nothing was applied: approving scenarios and applying a draft despite what holds it back do not go together here. Only a "
                      "person does that, in the Control Center under Changes.")
    if a.get("askAgain"):
        raise Refused("Nothing was applied: `askAgain` is for a change of an agent, and scenarios are approved with a draft of their workflow. "
                      "Leave one of them out.")
    shown = SHOWN_ON_DRAFT.get(a["id"], {})
    unseen = [n for n in names if not shown.get(n)]
    if unseen:
        raise Refused("Nothing was applied and nothing approved: not read in full here as this draft would make them live, or approved already as "
                      "they are worded: %s. Read them with get_scenarios (changeId and names), show the user those not approved yet, and ask."
                      % ", ".join("“%s”" % n for n in unseen))
    try:
        told = call("GET", "/api/changes/%s/scenarios" % quote(a["id"]))
        target = (call("GET", "/api/changes/%s" % quote(a["id"])) or {}).get("target")
    except Refused as refused:
        raise Refused("Nothing was applied and nothing approved: the draft could not be read first. %s" % refused, refused.status, refused.answer)
    workflows, unchecked, open_ones = left_open(a["id"], target, told, names)
    if open_ones and not a.get("uncheckedAgreed"):
        return {"applied": "not applied, and nothing approved: with these scenarios approved this would still be open. %s Tell the user, and send "
                           "it again with uncheckedAgreed: true only if they still want it live once they saw it. The installation may hold "
                           "it back for that all the same." % unchecked,
                "obligations": [obligations_said(w) for w in workflows if holding_count(w)]}
    try:
        done = call("POST", "/api/changes/%s/scenarios/apply" % quote(a["id"]),
                    {"approve": {n: shown[n]["digest"] for n in names}, "userWords": words.strip()})
    except Refused as refused:
        if refused.answer.get("held"):
            raise Refused("Nothing was applied and nothing approved. " + held_said(refused, a["id"]), refused.status, refused.answer)
        if refused.status == 422:
            raise Refused("Nothing was applied and nothing approved. %s. It stays a draft: correct it with update_change, then run its scenarios "
                          "and show them again." % str(refused).rstrip(". "), refused.status, refused.answer)
        if refused.status == 400:
            SHOWN_ON_DRAFT.pop(a["id"], None)
            raise Refused("Nothing was applied and nothing approved. %s. Read the scenarios again with get_scenarios (changeId and names), show "
                          "them to the user as they are now, and ask again." % str(refused).replace("Refused (400): ", "").rstrip(". "), refused.status, refused.answer)
        if refused.status is None or refused.status >= 500:
            raise Refused("%s It is not known whether the draft went live and its scenarios were approved: look with get_change before anything "
                          "else, and do not send it again until you did." % refused, refused.status, refused.answer)
        if refused.status == 403 and refused.answer.get("approveAt"):
            who = who_holds("approve")
            # the workflow may not be live yet, so its own page may not be there: the draft's page is
            raise Refused("Nothing was applied and nothing approved: this access may not approve scenarios, so a person approves them and applies "
                          "the draft in the Control Center, at %s%s. Give the user this link. An administrator of the installation may instead "
                          "give this access the right to approve scenarios on a person's word. The installation said: %s"
                          % (control_center_link("/changes/" + quote(a["id"])), "; %s may" % who if who else "", refused), refused.status, refused.answer)
        raise
    SHOWN_ON_DRAFT.pop(a["id"], None)
    done = done if isinstance(done, dict) else {}
    lead = {"approved": done.get("approved") or names, "appliedTogether": done.get("applied") or [a["id"]]}
    if done.get("warnings"):
        lead["tellTheUser"] = done["warnings"]
    if open_ones:
        lead["notChecked"] = unchecked
    elif workflows is None:
        lead["obligations"] = unchecked
    try:
        applied = change(call("GET", "/api/changes/%s" % quote(a["id"])))
    except Refused as refused:
        return dict(lead, status="APPLIED", couldNotBeRead="It is applied, but could not be read again: %s" % refused)
    try:
        each = (call("GET", "/api/case-types/%s/scenarios" % quote(applied["target"]), query=BRIEF) or {}).get("each") or []
        left = [e.get("name") for e in each if isinstance(e, dict) and e.get("approval") != "approved"]
        if left:
            lead["notApproved"] = "Live, but not approved, so they hold nothing back: %s" % ", ".join("“%s”" % n for n in left)
    except Refused:
        pass
    return after_applying(dict(lead, **{k: v for k, v in applied.items() if k not in lead}), workflows)


def after_applying(applied, workflows):
    """A draft just applied, with what is left to a person or shows only in life."""
    if isinstance(applied, dict) and applied.get("status") == "APPLIED" and not applied.get("removes"):
        left = [unsettled_said(workflows)] if workflows and unsettled_said(workflows) else []
        if applied.get("kind") in ("workflow", "new-workflow"):
            left.append("How the real systems answer and what the agents decide shows only in cases run on it: look at the first "
                        "ones with the user (list_cases), in Test run before it goes Live")
        if applied.get("kind") == "connection":
            left.append("The real system has not answered yet: a person starts its program, enters its settings and tries it on the "
                        "connection's page")
        if left:
            applied = dict({"appliedIsNotProven": left}, **applied)
    if isinstance(applied, dict) and applied.get("kind") == "connection" and applied.get("status") == "APPLIED" \
            and not applied.get("removes"):
        try:
            program = call("GET", "/api/connectors/%s/program" % quote(applied["target"]))
            applied["program"] = program_after_change(program)
            if pages_at(program):
                applied["pagesAt"] = pages_at(program)
        except Refused as refused:
            applied["program"] = "What became of the connection's program could not be read: %s" % refused
    if isinstance(applied, dict) and applied.get("kind") == "workflow" and applied.get("status") == "APPLIED":
        try:
            older = (call("GET", "/api/case-types/%s/definition" % quote(applied["target"])) or {}).get("older")
            if older and older.get("cases"):
                applied["olderCases"] = dict(older, said=older_said(older))
        except Refused:
            pass
    return applied


# the kinds of draft scenarios are approved with, in one step
WITH_SCENARIOS = ("workflow", "new-workflow", "workflow-scenarios")


def reach_of_draft(change_id):
    """How far a draft lets agents move what its workflows work out: (the workflows, None), or ([], why it could not be read)."""
    try:
        return read_reach({"changeId": change_id}) or [], None
    except Refused as refused:
        return [], str(refused)


def not_applied(workflows, unchecked, moved, unread, kind=None):
    """Why a draft with something not checked was not applied. What a person confirmed about how far agents may move a result and
    the draft does not keep to comes first: agreeing to what is not checked does not settle it."""
    agree = ("Tell the user, and apply it with uncheckedAgreed: true only if they still want it live once they saw what is not checked "
             "and the questions open.")
    if kind in WITH_SCENARIOS:
        agree += (" Where its scenarios passed on this draft and settle them, the user may instead approve those scenarios in the same step: show "
                  "each in full, then apply it with `approve` and `userWords`.")
    held = [line for w in moved for line in reach_said.held_lines(w)]
    if held:
        said = ("how far agents may move a result, as a person confirmed it, does not hold on this draft: %s The user agreeing to what is not checked "
                "(uncheckedAgreed) does not settle this, so do not ask them for that yet: show them this first, and change the draft as they "
                "choose. Also open: %s" % (reach_said.held_said(held), unchecked))
        answer = {"applied": "not applied: " + said}
    else:
        answer = {"applied": "not applied: %s %s" % (unchecked, agree)}
        brief = [b for b in map(reach_said.brief_of, moved) if b and b.get("ready") is False]
        if brief:
            answer["howFarAgentsMoveResults"] = brief
            answer["applied"] += (" How far agents may move a result is not ready either (howFarAgentsMoveResults): say so too, as that "
                                  "agreement does not settle it.")
        if unread:
            answer["applied"] += (" Whether it keeps to how far agents may move a result could not be read, so it may be held back for that "
                                  "all the same: %s" % unread)
    answer["obligations"] = [obligations_said(w) for w in workflows if holding_count(w)]
    return answer


def who_holds(right, names=None):
    """Who holds a right of scenarios (approve, applyDespite), in words: the names given, else as the installation's
    rights say it (its `said`, such as "anybody who sets the installation up" while nobody is given the role), else
    None when that cannot be read. An empty list of names never means nobody: while nobody is given the role, anybody
    who sets the installation up holds it."""
    if names:
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]
    try:
        held = (call("GET", "/api/scenario-rights") or {}).get(right) or {}
    except Refused:
        return None
    if held.get("said"):
        return held["said"]
    people = held.get("people") or []
    if people:
        return who_holds(right, people)
    return "anybody who sets the installation up"


def connection_held_said(h, change_id=None):
    """What holds a connection's change back, as the installation says it in heldBy, and what to do."""
    name, state = h["connection"], h.get("standInCheck")
    look = "check_connection with changeId %s" % change_id if change_id else "check_connection with the draft's changeId"
    if state == "checking":
        return ("The connection “%s” is still being checked against a stand-in of its system, which takes a minute or "
                "two: apply it again once the check has ended (%s says how it went)" % (name, look))
    if state == "refused":
        return ("The connection “%s” could not be checked against a stand-in of its system at all: %s says why; fix its "
                "files and propose them again" % (name, look))
    failed = h.get("failed") or 0
    return ("The connection “%s” did not pass the check against a stand-in of its system (%s failed): %s says what "
            "failed and what to change in its routes; fix them and propose them again" % (name, tries(failed), look))


def held_by_said(held_by, change_id=None):
    """What holds each workflow of a change back, as the installation says it (heldBy), and what to do for each."""
    parts = []
    for h in held_by:
        if h.get("connection") and not h.get("workflow"):
            parts.append(connection_held_said(h, change_id))
            continue
        name = h.get("workflowName") or h.get("workflow")
        if h.get("tenantId"):
            name = "%s (the tenant %s's own)" % (name, h["tenantId"])
        why, todo = [], []
        if h.get("scenarios"):
            why.append("its scenarios (not run on the draft, failed, or approvals lost)")
            todo.append("run its scenarios on the draft (run_scenarios with changeId %s) and fix the workflow until they "
                        "pass, never the scenarios a person approved" % (change_id or "of the draft"))
        situations, questions = h.get("situations") or 0, h.get("questions") or 0
        if situations:
            why.append("%d situation%s it is obliged to have checked and no approved scenario checks"
                       % (situations, "" if situations == 1 else "s"))
            todo.append("write scenarios that go through them (get_obligations with the changeId lists them)")
        if questions:
            why.append("%d question%s about how it is drawn still open" % (questions, "" if questions == 1 else "s"))
            todo.append("change the drawing so they no longer arise, or have a person with the right say in the "
                        "Control Center that they are as intended, and why")
        lines = [str(n) for n in h.get("data") or []]
        if lines:
            why.append("what a person confirmed about its data (%s), which the change breaks, or takes away or rewords "
                       "without a person's confirmation" % ", ".join("“%s”" % n for n in lines))
            todo.append("get_data with changeId %s says how each line stands: change the workflow so that the case does "
                        "what the line says, or, for a line reworded or taken away, a person confirms that in the Control "
                        "Center, on the workflow's data (no access token can)" % (change_id or "of the draft"))
        moved = [str(n) for n in h.get("reach") or []]
        if moved:
            why.append("what a person confirmed about how far agents may move its results (%s), which the change lets them move further, "
                       "leaves not to be told, or takes away or rewords without a person's confirmation" % reach_said.some(moved))
            todo.append("get_reach with changeId %s says by how much and through which values. %s. For a line reworded or taken away, a "
                        "person confirms that in the Control Center, on the workflow's checks (no access token can)"
                        % (change_id or "of the draft", reach_said.WAYS_OUT))
        if why:
            parts.append("“%s” is held back by %s: %s" % (name, " and ".join(why), "; ".join(todo)))
        else:
            parts.append("“%s” is held back as the installation says above, such as by a rule every case keeps that the "
                         "change breaks: get_data with changeId %s shows the rules and the lines about its data, each with "
                         "why; change the workflow so that they hold" % (name, change_id or "of the draft"))
    return "Not ready to go live: " + ". ".join(parts) if parts else ""


def tries(n):
    return "%d tr%s" % (n, "y" if n == 1 else "ies")


def stand_in_summary_said(s):
    """How a connection's files came out against a stand-in of its system (standInCheck of the list), in words."""
    if not isinstance(s, dict):
        return "Its program is started by somebody else, so there is nothing here to check against a stand-in of its system."
    state, outcome = s.get("state"), s.get("outcome")
    failed, unchecked = s.get("failed") or 0, s.get("unchecked") or 0
    if state == "checking":
        return "Being checked against a stand-in of its system now; that takes a minute or two."
    if state == "never":
        return "Its files have not been checked against a stand-in of its system yet."
    if state == "not_checked":
        return "Not checked against a stand-in of its system here; check_connection says why."
    if state == "refused":
        return "Its files could not be checked against a stand-in of its system at all; check_connection says why."
    if outcome == "failed":
        said = "Failed %s against a stand-in of its system: a change of its files is held back until they pass" % tries(failed)
    elif outcome == "unchecked":
        said = "Nothing failed against a stand-in of its system, but %s could not be made" % tries(unchecked)
    else:
        return "Passed every situation it was checked in against a stand-in of its system."
    return said + "; check_connection says which and what to do."


def stand_in_operations_said(situations, which):
    """Each operation of a stand-in check that failed or could not be tried, in words, situation by situation."""
    said = []
    for situation in situations:
        for one in situation.get(which) or []:
            if not isinstance(one, dict):
                continue
            row = {"situation": situation.get("said") or situation.get("key"),
                   "operation": one.get("operationSaid") or "an operation"}
            for field, key in (("cameBack", "words"), ("wrong", "wrong"), ("toDo", "toDo")):
                if one.get(key):
                    row[field] = one[key]
            said.append(row)
    return said


def stand_in_check_said(view):
    """A connection's stand-in check (StandInCheckView) as people read it: what failed first, in words, then what could
    not be tried, and apart from them what to change in the routes, for whoever writes them."""
    if not isinstance(view, dict):
        return view
    whose = "the draft %s" % view["change"] if view.get("change") else "the files the connection has now"
    Whose = whose[0].upper() + whose[1:]
    state, outcome = view.get("state"), view.get("outcome")
    situations = [s for s in view.get("situations") or [] if isinstance(s, dict)]
    answer = {}
    if view.get("unavailable"):
        answer["said"] = "Connections cannot be checked against a stand-in on this installation: %s." % \
                         str(view["unavailable"]).rstrip(".")
    elif state == "nothing":
        answer["said"] = "Its program is started by somebody else, so there is nothing here to check."
    elif state == "checking":
        answer["said"] = ("%s are being checked against a stand-in of its system now; that takes a minute or two. Ask "
                          "again in a while." % Whose)
    elif state == "never":
        answer["said"] = "%s have not been checked against a stand-in of its system yet." % Whose
    elif state in ("not_checked", "refused"):
        answer["said"] = "%s %s against a stand-in of its system%s" % (
            Whose,
            "were not checked" if state == "not_checked" else "could not be checked at all",
            ": %s." % str(view["said"]).rstrip(".") if view.get("said") else ".")
        if state == "refused":
            answer["said"] += " Fix its files and propose them again."
    else:
        failed = [s for s in situations if s.get("failed")]
        unchecked = [s for s in situations if s.get("unchecked")]
        if failed:
            names = []
            for s in failed:
                ops = []
                for one in s["failed"]:
                    op = one.get("operationSaid") if isinstance(one, dict) else None
                    if op and "“%s”" % op not in ops:
                        ops.append("“%s”" % op)
                names.append("“%s” for %s" % (s.get("said") or s.get("key"), ", ".join(ops) or "an operation"))
            answer["said"] = ("%s did not pass %s against a stand-in of its system: %s. A change of these files is held "
                              "back until they pass: fix the routes as each says and propose them again."
                              % (Whose, "a situation" if len(failed) == 1 else
                                 "%d situations" % len(failed), "; ".join(names)))
        elif unchecked:
            answer["said"] = ("Nothing of %s failed against a stand-in of its system, but some could not be tried%s."
                              % (whose, "" if view.get("standIn", True) else
                                 ": it has no stand-in, so only how it fails was checked; give it one to check the rest"))
        else:
            answer["said"] = "%s passed every situation they were checked in against a stand-in of its system." % Whose
        if failed:
            answer["failed"] = stand_in_operations_said(failed, "failed")
        if unchecked:
            answer["unchecked"] = stand_in_operations_said(unchecked, "unchecked")
        routes = [{"situation": s.get("key"), "operation": one.get("operation"), "variant": one.get("variant"),
                   "toDoInRoutes": one["toDoInRoutes"]}
                  for s in failed for one in s["failed"] if isinstance(one, dict) and one.get("toDoInRoutes")]
        if routes:
            answer["forTheRoutes"] = routes
    if view.get("holdsBack") is not None:
        answer["holdsBack"] = bool(view["holdsBack"])
    for key in ("counts", "finishedAt"):
        if view.get(key) is not None:
            answer[key] = view[key]
    return answer


def held_said(refused, change_id=None):
    """A change held back by a workflow's scenarios, or refused to be applied anyway, in words: why, what to do, and who
    may apply it anyway."""
    said = str(refused).rstrip(". ")
    who = who_holds("applyDespite", refused.answer.get("whoMayOverride"))
    if refused.status == 403:
        said = ("Nothing was applied. Applying a change although its scenarios did not pass is a person's decision, "
                "never an access token's: a person with the right applies it in the Control Center under Changes, with "
                "the reason. The installation said: %s" % said)
    else:
        said += ". It stays a draft"
        if refused.answer.get("changeId"):
            change_id = refused.answer["changeId"]
            said += " (%s)" % change_id
        held_by = [h for h in refused.answer.get("heldBy") or [] if isinstance(h, dict)]
        if held_by:
            said += ". " + held_by_said(held_by, change_id)
        else:
            said += (": run its scenarios on it (run_scenarios with changeId %s) and fix the workflow until they pass, "
                     "never the scenarios a person approved" % (change_id or "of the draft"))
    said += ". %s may apply it anyway, in the Control Center under Changes, with the reason; whether to ask for that is " \
            "the user's decision" % (who[0].upper() + who[1:] if who else "Only a person with the right")
    return said + "."


def older_said(older):
    """What the open cases left on earlier versions of a workflow mean for a person, in words."""
    n = older["cases"]
    gone = sum(w["cases"] for w in older.get("waiting", []) if w.get("stepGone"))
    said = "%d open case%s still run%s on earlier versions of the workflow and finish%s as %s started; new cases " \
           "start on version %d." % (n, "" if n == 1 else "s", "s" if n == 1 else "", "es" if n == 1 else "",
                                     "it" if n == 1 else "they", older["latest"])
    if gone:
        said += " %d wait%s at a step the current version no longer has and may never go on." % (gone, "s" if gone == 1 else "")
    return said + " restart_older_cases starts them again on the current version, with a reason."


def pages_at(p):
    """Where people reach the pages and webhooks of a connection that serves them (served of its program), in words; None
    for one that does not."""
    served = p.get("served") if isinstance(p, dict) else None
    if not isinstance(served, dict) or not served.get("path"):
        return None
    try:
        base = where_and_token()[0]
    except Refused:
        base = "the installation's address"
    said = "Its pages and webhooks are at %s%s" % (base, served["path"])
    if p.get("state") in ("running", "silent"):
        return said + "."
    return said + ", once its program runs."


def program_after_change(p):
    """What became of a connection's program once a change of its files was applied, in the words a person reads."""
    if not isinstance(p, dict) or not p.get("ours"):
        return "Its program is not started by the installation: whoever runs it starts it again with the new files."
    if p.get("unavailable"):
        return "Programs are not started from this installation: whoever looks after it starts this one again with " \
               "the new files. " + p["unavailable"]
    state = p.get("state")
    if state == "failed":
        return "The program did not come up on the new files, so steps that use the connection fail; the change is " \
               "made. A person sees why on the connection's Program tab in the Control Center; put the change back " \
               "(revert_change) if the files are wrong."
    if state in ("stopped", "none"):
        return "The program is %s, so the new files take effect once a person starts it on the connection's Program " \
               "tab in the Control Center." % ("not started yet" if state == "none" else "stopped")
    if p.get("changed"):
        return "The program still runs on the earlier files: a person starts it again on the connection's Program tab " \
               "in the Control Center."
    if state == "starting":
        return "The program is starting again on the new files; it is running within a minute."
    return "The program runs on the new files: what the change adds works now."


@tool("discard_change", "Drop a draft that is not applied. `note` says why; it is kept with the draft, and whoever drafts "
      "the same thing next (a person or the installation's own agent) reads it.",
      {"id": S, "note": S}, ["id"], read_only=False)
def discard_change(a):
    return change(call("POST", "/api/changes/%s/discard" % quote(a["id"]), {"note": a["note"]} if a.get("note") else {}))


REVERT_NOT_YET = ("A draft that puts the change back was written. Nothing has been put back yet: what is live stays "
                  "as it is until this draft is applied. Apply it, or ask somebody who may apply changes to")


@tool("revert_change", "Write a draft that would put back what was live before an applied change. It undoes nothing by "
      "itself: nothing is put back until that draft is applied (apply_change, on the user's word), and the answer's "
      "`nextStep` says so; never tell the user the change was undone. Refused when the same thing was changed again "
      "since that change: the refusal says by whom and when and what to do instead (put back the later changes first, "
      "newest first, or write a draft from what is live now).", {"id": S, "note": S}, ["id"], read_only=False)
def revert_change(a):
    try:
        written = call("POST", "/api/changes/%s/revert" % quote(a["id"]), {"note": a["note"]} if a.get("note") else {})
    except Refused as refused:
        if refused.status == 409:
            # the installation's own words say by whom and when, and what to do instead; nothing was written
            words = refused.answer.get("detail") or refused.answer.get("message")
            words = words.strip()[:2000] if isinstance(words, str) and words.strip() else str(refused)
            raise Refused(words, refused.status, refused.answer)
        raise
    said = change(written)
    if isinstance(said, dict) and said.get("status") == "DRAFT":
        said = dict({"putBack": "not yet: only a draft was written"}, **said)
    return said


# examples and exams: a change tried on cases with a known right answer before it is applied

def exam(answer):
    """An exam with what matters first: how far it is, better or worse, what it cost; the long lists after."""
    if not isinstance(answer, dict) or "status" not in answer:
        return answer
    status = answer.get("status")
    said = {"running": "stopping after the example it is on; ask again with get_exam in a minute" if answer.get("stopping")
            else "still running: ask again with get_exam in a minute",
            "done": "finished", "stopped": "stopped before the end; what it found so far is below",
            "limit": "stopped at its spending limit; what it found so far is below",
            "failed": "could not be run: " + str(answer.get("error") or "")}.get(status, status)
    lead = {"exam": said, "name": answer.get("name"), "examplesDone": "%s of %s" % (answer.get("done"), answer.get("examples")),
            "spent": answer.get("spent"), "limit": answer.get("limit")}
    before, after = answer.get("before"), answer.get("after") or {}
    unchecked = answer.get("notChecked") or 0
    if not after.get("of"):
        lead["result"] = ("not known: on none of the examples tried can it be told whether it is right" if unchecked
                          else "not known yet: no example is finished")
    elif before:
        lead["result"] = "%s: right in %s of %s, it was %s" % (answer.get("verdict") or "not known yet", after.get("right"), after.get("of"),
                                                               before.get("right"))
    else:
        lead["result"] = "right in %s of %s, on what is live now" % (after.get("right"), after.get("of"))
    if unchecked:
        lead["notCheckedExamples"] = ("%s example(s) of work done outside cannot tell whether it is right: they are in no number here, "
                                      "neither right nor wrong; `unchecked` says why of each" % unchecked)
    counts = lambda c: ("right %s, partly %s, wrong %s, did nothing %s, could not decide %s"
                        % (c.get("right"), c.get("partly"), c.get("wrong"), c.get("nothing"), c.get("couldNot"))) if isinstance(c, dict) else None
    if answer.get("afterBy"):
        lead["cameOut"] = {"draft" if before else "live": counts(answer.get("afterBy"))}
        if answer.get("beforeBy"):
            lead["cameOut"]["live"] = counts(answer.get("beforeBy"))
    def worth(w):
        if not isinstance(w, dict):
            return None
        said = {"aiPerCase": w.get("aiPerCase"), "minutesOfPeopleSaved": w.get("minutesSaved"), "saved": w.get("saved")}
        if w.get("rateMissing"):
            said["saved"] = "not known: nobody set what an hour of this work costs (Prices and rates)"
        return said
    if answer.get("afterWorth"):
        lead["worth"] = {"draft" if before else "live": worth(answer.get("afterWorth"))}
        if answer.get("beforeWorth"):
            lead["worth"]["live"] = worth(answer.get("beforeWorth"))
    if answer.get("readLive"):
        lead["readNow"] = ("%s example(s) read a connected system as it is now, not as the case found it then: a difference there may "
                           "come from the system, not the change" % answer.get("readLive"))
    if answer.get("outdated"):
        lead["outOfDate"] = "the draft, what is live or the examples changed since; run it again to see how it does now"
    lead.update({k: v for k, v in answer.items() if k not in lead})
    return lead


@tool("list_examples",
      "The examples of an agent or a workflow: finished cases with a known right answer, which every change to it is "
      "tried on before it is applied. Also how its last exam went, how often the judge agrees with people, how many "
      "cases are worth adding, and what an exam would cost.",
      {"of": {"type": "string", "enum": ["agent", "workflow"]}, "key": dict(S, description="the agent's or workflow's key")},
      ["of", "key"])
def list_examples(a):
    return call("GET", "/api/examples", query={"of": a["of"], "key": a["key"]})


@tool("case_examples",
      "What a finished case can be an example of (each agent that decided in it, and its workflow), with what came in "
      "and the right answer taken from what a person approved, changed or declined; or why it cannot be one.",
      {"caseId": S}, ["caseId"])
def case_examples(a):
    return call("GET", "/api/cases/%s/examples" % quote(a["caseId"]))


@tool("add_example",
      "Keep a finished case as an example of an agent or a workflow. Its right answer is what a person made of it; "
      "say why it is right in `why` when it helps the judge. Needs an access that may propose changes.",
      {"caseId": S, "of": {"type": "string", "enum": ["agent", "workflow"]}, "key": S,
       "why": dict(S, description="optional: why the right answer is right, read by the judge")},
      ["caseId", "of", "key"], read_only=False)
def add_example(a):
    return call("POST", "/api/examples", {k: a.get(k) for k in ("caseId", "of", "key", "why")})


OUTSIDE = dict({"key": dict(S, description="the workflow's key")}, **work_card.SCHEMA["properties"]["accepted"]["items"]["properties"])


def outside_in(a):
    """The accepted result and what stands in the way of sending it."""
    one = {k: v for k, v in a.items() if k not in ("key", "shown") and v is not None}
    title = "The accepted result"
    return one, work_card.result_problems(one, title) + work_card.secrets([(title, one)])


@tool("check_outside_example",
      "Work done outside the installation, whose result somebody accepted, is to be kept as an example of a workflow that is "
      "live or in test run: checks it and sends nothing. Say what is known and nothing more: the day it was for (`at`) or what "
      "came in (`event`), what the systems answered then (`reads`), what people answered, and of the result what matters. "
      "Answers with everything that goes as the user has to see it (`show`, give it whole and word for word), what looks like "
      "private data in it (`privateData`), and `shown`, the stamp add_outside_example asks for. A password or a key is never "
      "sent (`problems`).",
      OUTSIDE, ["key", "origin", "answer"])
def check_outside_example(a):
    one, wrong = outside_in(a)
    if wrong:
        return {"canBeSent": False, "problems": wrong}
    private = work_card.private_in([("The accepted result", one)])
    answer = {"canBeSent": True, "show": work_card.result_shown(one, "Example of the workflow “%s”" % a["key"]), "privateData": private,
              "shown": work_card.result_stamp(a["key"], one),
              "tellTheUser": ["Nothing has been sent. All of it goes to the installation and is kept there as an example of the workflow, "
                              "which its AI model reads when changes are checked on it.",
                              work_card.looked_for(private),
                              "After the user's yes: add_outside_example with exactly this and `shown`."]}
    if not one.get("reads"):
        answer["tellTheUser"].append("Nobody said what the systems answered then. A check on it will say “not checked” wherever the "
                                     "workflow reads a system, and count it neither right nor wrong.")
    return answer


@tool("add_outside_example",
      "Keep work done outside the installation, whose result somebody accepted, as an example of a workflow. Only on the user's "
      "explicit yes to what check_outside_example showed; `shown` is the stamp it gave, and anything changed since is refused. "
      "The answer says what the example cannot check (`cannotCheck`): tell the user. Where that cannot be known, a check counts "
      "it neither right nor wrong (`not-checked`). Needs an access that may propose changes.",
      dict(OUTSIDE, shown=dict(S, description="the stamp check_outside_example gave for exactly this")),
      ["key", "origin", "answer", "shown"], read_only=False)
def add_outside_example(a):
    one, wrong = outside_in(a)
    if wrong:
        raise Refused("It cannot be sent: " + "; ".join(wrong))
    if a["shown"] != work_card.result_stamp(a["key"], one):
        raise Refused("This is not what the user saw: it has changed since. Nothing was sent. Run check_outside_example again, show it "
                      "and ask once more")
    return call("POST", "/api/examples/outside", dict(one, key=a["key"]))


@tool("mark_reference_example",
      "Make an example a reference one, which every check of a draft of its agent or workflow takes, or no longer "
      "(`reference: false`). Needs an access that may propose changes.",
      {"id": dict(S, description="the example's id, from list_examples"), "reference": B}, ["id", "reference"], read_only=False)
def mark_reference_example(a):
    return call("POST", "/api/examples/%s/reference" % quote(a["id"]), {"reference": bool(a["reference"])})


@tool("compare_case",
      "Say how a finished test run case compares with what people really did: `same`, `not-needed`, or `different`. "
      "For `different`, give what was done instead as `answer` ({outcome?, actions: [{connector, operation, values}], "
      "values?}) so the case can be kept as an example; `note` says it in words. A case handed to people that waits is "
      "dealt with by saying so. Only on the user's word: it is their judgement of the case.",
      {"caseId": S, "mark": {"type": "string", "enum": ["same", "different", "not-needed"]}, "note": S,
       "answer": {"type": "object", "description": "what was done instead, for `different`"}}, ["caseId", "mark"], read_only=False)
def compare_case(a):
    body = {"mark": a["mark"], "note": a.get("note")}
    if a.get("answer") is not None:
        body["answer"] = a["answer"]
    return call("POST", "/api/cases/%s/comparison" % quote(a["caseId"]), body)


@tool("remove_example",
      "Take an example away: changes are no longer tried on it. The case itself stays. Only on the user's word.",
      {"id": dict(S, description="the example's id, from list_examples")}, ["id"], read_only=False, destructive=True)
def remove_example(a):
    return call("DELETE", "/api/examples/%s" % quote(a["id"]))


@tool("run_exam",
      "Check a change on past cases before it is applied: with `changeId`, a draft of an agent or a workflow next to "
      "what is live; with `of` and `key`, what is live alone. A draft is checked on every reference example and the "
      "20 latest others, unless `latest` says how many of the latest or `examples` names them (to check one case "
      "again; then the reference ones are not added). `sources`: `recorded` (default), what each case read back then; "
      "`live`, the systems as they are now. `examples`, `latest` and `sources` are for a draft (`changeId`) only. "
      "A workflow with a step that runs another workflow is not tried on examples yet (the installation says so): "
      "try each workflow it runs on its own. "
      "Nothing is sent anywhere; it costs money on AI, about what get_exam's estimate says, and stops at the "
      "installation's limit for one exam. A draft with 5 or more examples is checked by itself when it is saved. "
      "Needs an access that may propose changes.",
      {"changeId": S, "of": {"type": "string", "enum": ["agent", "workflow"]}, "key": S,
       "examples": {"type": "array", "items": S, "description": "only these examples, by id (list_examples)"},
       "latest": dict(I, description="how many of the latest examples besides the reference ones, 0 to 200"),
       "sources": {"type": "string", "enum": ["recorded", "live"]}}, read_only=False)
def run_exam(a):
    if a.get("changeId"):
        body = {k: a[k] for k in ("examples", "latest", "sources") if a.get(k) is not None}
        return exam(call("POST", "/api/changes/%s/exam" % quote(a["changeId"]), body))
    if not a.get("of") or not a.get("key"):
        raise Refused("Say which draft to try (changeId), or which agent or workflow to try as it is live (of and key).")
    if any(a.get(k) is not None for k in ("examples", "latest", "sources")):
        raise Refused("Choosing the cases and what they read is for checking a draft: give its changeId.")
    return exam(call("POST", "/api/exams", {"of": a["of"], "key": a["key"]}))


@tool("get_exam",
      "How an exam went: with `changeId`, the latest exam of that draft, what one would cost and why it cannot run "
      "yet if it cannot; with `id`, one exam. Better or worse than what is live, right in how many examples, what got "
      "worse and better with the right answer beside it, and what it cost. Tell the user before they apply a draft.",
      {"changeId": S, "id": S})
def get_exam(a):
    if a.get("changeId"):
        answer = call("GET", "/api/changes/%s/exam" % quote(a["changeId"]))
        if isinstance(answer, dict) and isinstance(answer.get("exam"), dict):
            answer["exam"] = exam(answer["exam"])
        return answer
    if a.get("id"):
        return exam(call("GET", "/api/exams/%s" % quote(a["id"])))
    raise Refused("Say which draft (changeId) or which exam (id).")


@tool("stop_exam", "Stop a running exam after the example it is on; what it found so far stays.",
      {"id": S}, ["id"], read_only=False)
def stop_exam(a):
    return exam(call("POST", "/api/exams/%s/stop" % quote(a["id"])))


# scenarios: what a workflow has to do, as situations it is tried on; a draft of it is applied only once they pass

SCENARIO_STATES = {
    "none": "has no scenarios: nothing shows that a change of it still does what it must; write them first "
            "(propose_scenarios), and a person approves them",
    "running": "its scenarios are being run now: get_scenario_run follows the run",
    "not run": "has scenarios that were never run on what is live: run_scenarios",
    "out of date": "was changed, or its scenarios were, since they were last run: run_scenarios to know where it stands",
    "passed": "does what its scenarios say, on the version that is live",
    "failed": "does not do what its scenarios say on the version that is live: read the run (get_scenario_run)",
}

# how long run_scenarios follows a run before it says how far it got
FOLLOW_SECONDS = float(os.environ.get("AGENTRIC_OS_SCENARIO_WAIT", "50"))


def money(value):
    return "$%.2f" % value if isinstance(value, (int, float)) else None


def cost_said(estimate, limit):
    """What a run should cost on AI, in words, before it is started."""
    if isinstance(estimate, (int, float)):
        said = "should cost about %s on AI" % money(estimate) if estimate else "should cost nothing on AI: every agent is scripted"
    else:
        said = "what it costs on AI is not known beforehand (nothing tells what its agents cost of late)"
    if isinstance(limit, (int, float)):
        said += "; a run stops at %s" % money(limit)
    return said


def scenario_result(result):
    """One scenario of a run with what a person reads first: whether it came out as expected, what was said and how it
    differs, what it cost; the steps the case went through after."""
    if not isinstance(result, dict):
        return result
    first = ("name", "passed", "approved", "said", "differences", "covers", "ends", "outcome", "cost", "actionsDone", "reads")
    lead = {k: result[k] for k in first if k in result}
    if result.get("ends") == "not run":
        lead["said"] = (result.get("said") or "it could not be run") + "; a scenario that could not be run fails"
    elif result.get("ends") == "not opened":
        lead["said"] = "the event opened no case, so nothing ran" + (": " + result["said"] if result.get("said") else "")
    lead.update({k: v for k, v in result.items() if k not in lead})
    if isinstance(result.get("steps"), list):
        lead["steps"] = steps_said(result["steps"])
    if isinstance(result.get("without"), list):
        lead["withoutAValue"] = without_said(lead.pop("without"))
    if isinstance(result.get("rules"), list):
        lead["rules"] = rules_said(result["rules"])
    if result.get("dataNotChecked"):
        lead["dataNotChecked"] = not_checked_said(result["dataNotChecked"])
    return lead


def not_checked_said(values):
    """The values of the lines about the data a run could not follow, each with its line and why, in words."""
    return [{"line": v.get("line"), "value": v.get("value"), "ofStep": v.get("step"), "said": v.get("said")}
            for v in values if isinstance(v, dict)]


# what came of a case run again without one value, in words, what matters most first
WITHOUT = (("changed", "the result changes and nothing says why"),
           ("saidInAction", "said only in what goes out, not in how the case ends"),
           ("quiet", "missing from what goes out, without a word"),
           ("notTold", "could not be tried"),
           ("notTried", "not tried: no scenario that passed gives it and uses it"),
           ("noticed", "noticed: the case says something is wrong, not that this is missing"),
           ("cannotTell", "this scenario cannot tell: one that gives another value is needed"),
           ("unchanged", "nothing the case ends with or sends out changes"),
           ("told", "told: the case stops, goes to a person or says it is missing"))
VALUES_SHOWN = 10


def without_said(values):
    """What a case came to without each value, grouped by what came of it: the groups that leave the situation open first,
    in each the largest change first, with what changed; of a long group the first ten values and how many more."""
    values = [v for v in values if isinstance(v, dict)]
    words = dict(WITHOUT)
    order = [state for state, _ in WITHOUT] + sorted({str(v.get("state")) for v in values} - set(words))
    said = []
    for state in order:
        of = sorted((v for v in values if v.get("state") == state), key=lambda v: -(v.get("size") or 0))
        if not of:
            continue
        group = {"cameTo": words.get(state, state), "open": any(v.get("open") for v in of), "values": len(of), "shown": []}
        for v in of[:VALUES_SHOWN]:
            one = {"value": v.get("value"), "said": v.get("said")}
            for key in ("words", "changes"):
                if v.get(key) and state not in ("told", "unchanged"):
                    one[key] = v[key]
            group["shown"].append(one)
        if len(of) > VALUES_SHOWN:
            group["more"] = len(of) - VALUES_SHOWN
        said.append(group)
    return said


def way_said(way, workflows):
    """A way a case took between two steps, in one line: from → to, with its name and, when the case went through
    several workflows, the workflow's."""
    said = "%s → %s" % (way.get("fromName") or way.get("from") or "?", way.get("toName") or way.get("to") or "?")
    if way.get("name"):
        said += " (%s)" % way["name"]
    if workflows > 1 and way.get("workflow"):
        said = "%s: %s" % (way["workflow"], said)
    return said


WAYS_SHOWN = 20


def steps_said(steps):
    """What a run went through, with each way taken said in one line, the same way taken again right after said once
    with how many times, and of a long way through only the first and the last ways, with how many lie between."""
    workflows = len({s.get("workflow") for s in steps if isinstance(s, dict) and s.get("kind") == "way"})
    said = []
    for entry in steps:
        if isinstance(entry, dict) and entry.get("kind") == "way":
            way = way_said(entry, workflows)
            last = said[-1] if said else None
            if isinstance(last, dict) and last.get("way") == way:
                last["times"] = last.get("times", 1) + 1
            else:
                said.append({"way": way})
        else:
            said.append(entry)
    ways = [i for i, entry in enumerate(said) if isinstance(entry, dict) and "way" in entry]
    if len(ways) <= 2 * WAYS_SHOWN:
        return said
    first, last = ways[WAYS_SHOWN - 1], ways[-WAYS_SHOWN]
    between = len(ways) - 2 * WAYS_SHOWN
    # the steps and ways between are left out; what the case met in the world and what moved it on stay
    kept = [e for e in said[first + 1:last] if not (isinstance(e, dict) and ("way" in e or e.get("kind") == "step"))]
    return said[:first + 1] + [{"way": "… %d more ways taken …" % between}] + kept + said[last:]


# what a run says of a scenario that did not go as expected; the rest of it is read on its own (get_scenario_result)
OF_A_RUN = ("name", "passed", "approved", "ends", "outcome", "said", "differences", "cost", "mostCost")


def went_as_expected(results):
    """The scenarios of a run that went as expected, by name: nothing more is needed of them, however many there are."""
    said = {"count": len(results)}
    for key, approved in (("approvedByAPerson", True), ("notApproved", False)):
        names = [r.get("name") for r in results if bool(r.get("approved")) == approved]
        if names:
            said[key] = names
    return said


def scenario_run(answer):
    """A run of a workflow's scenarios with what matters first: how far it is, passed or not, in the installation's words,
    what it cost; why each scenario that did not come out as expected did not, and the names of those that did. Short
    however many scenarios there are."""
    if not isinstance(answer, dict) or ("results" not in answer and "state" not in answer):
        return answer
    n, failed, state = answer.get("scenarios"), answer.get("failed"), answer.get("state")
    if state == "running":
        said = "running: %s of %s scenarios done%s%s; get_scenario_run with id %s follows it, stop_scenario_run stops it" % (
            answer.get("done") or 0, n, ", %s of them not as expected" % failed if failed else "",
            ", stopping after the one it is on" if answer.get("stopping") else "", answer.get("id"))
    elif state == "stopped":
        said = "stopped before the end, so it passes nothing%s" % (": " + answer["said"] if answer.get("said") else "")
    else:
        said = answer.get("said") or ("passed: all %s scenarios came out as expected" % n if answer.get("passed")
                                      else "did not pass: %s of %s scenarios did not come out as expected" % (failed, n))
    lead = {"run": said, "passed": answer.get("passed"), "workflow": answer.get("workflowName") or answer.get("workflow"),
            "version": answer.get("version"), "spent": answer.get("spent")}
    if state == "running" and answer.get("doing"):
        lead["doingNow"] = answer["doing"]
    if "estimate" in answer or "limit" in answer:
        lead["cost"] = "it " + cost_said(answer.get("estimate"), answer.get("limit"))
    if answer.get("changeId"):
        lead["onDraft"] = answer["changeId"]
    results = [r for r in answer.get("results") or [] if isinstance(r, dict)]
    # the same for every scenario of a run: said once, ahead of the results; an earlier installation says it in each
    unseen = not_checked_said(answer.get("dataNotChecked") or next((r["dataNotChecked"] for r in results if r.get("dataNotChecked")), []))
    if unseen:
        lead["dataNotChecked"] = {"said": "Lines about the data that cannot be checked, whatever the scenarios came to: the workflow "
                                          "is not ready until they are corrected (get_data says which names it uses).",
                                  "values": unseen}
    # an earlier installation gives with each scenario all that would have gone out, which may be megabytes
    lead["notAsExpected"] = [scenario_result({k: r[k] for k in OF_A_RUN if k in r}) for r in results if not r.get("passed")]
    if any(r.get("passed") for r in results):
        lead["wentAsExpected"] = went_as_expected([r for r in results if r.get("passed")])
    if results:
        lead["details"] = "get_scenario_result with this run's id and a scenario's name says what happened in it"
    lead.update({k: v for k, v in answer.items() if k not in lead and k not in ("said", "results", "doing", "dataNotChecked")})
    return lead


def follow(runs):
    """Follows runs started in the background until each has ended or the time to wait is up: (the runs as they last
    were, what stopped the following or None). A refusal while following leaves the runs going on in the background."""
    deadline = time.monotonic() + FOLLOW_SECONDS
    runs = list(runs)
    while any(isinstance(r, dict) and r.get("state") == "running" and r.get("id") for r in runs) \
            and time.monotonic() < deadline:
        time.sleep(2)
        try:
            # each look is short, and none outlasts the time to follow by much: the tool answers in time whatever the
            # installation is doing
            runs = [call("GET", "/api/scenario-runs/%s" % quote(r["id"]),
                         timeout=max(5.0, min(TIMEOUT, deadline - time.monotonic() + 10)))
                    if isinstance(r, dict) and r.get("state") == "running" and r.get("id") else r for r in runs]
        except Refused as refused:
            going = ", ".join(str(r.get("id")) for r in runs if isinstance(r, dict) and r.get("state") == "running")
            return runs, ("Following the run stopped: %s. It goes on in the background: get_scenario_run with id %s "
                          "follows it." % (str(refused).rstrip(". "), going))
    return runs, None


def criteria_said(told, live=False):
    """What a draft of scenarios waiting beside a workflow means for a run, in words, from what the installation tells
    of a workflow (or of each workflow a draft changes): which criteria it adds, rewords or removes, and that only
    scenarios applied and approved by a person count as evidence."""
    said = []
    for w in [told] if live else (told or {}).get("workflows") or []:
        if not isinstance(w, dict):
            continue
        name = w.get("workflowName") or w.get("workflow") or "the workflow"
        if w.get("goesLive"):
            said.append("The draft switches “%s” from Test run to Live: that is held back by its approved scenarios like "
                        "any change." % name)
        if not w.get("scenariosDraft"):
            continue
        if live:
            said.append("A draft of the scenarios of “%s” (%s) waits to be applied: a run on what is live does not take "
                        "it. Until it is applied and a person approves its scenarios, what it says is no evidence of "
                        "anything." % (name, w["scenariosDraft"]))
            continue
        changes = w.get("criteria") or {}
        parts = ["%s %s" % (what, ", ".join("“%s”" % n for n in changes[what]))
                 for what in ("added", "reworded", "removed") if changes.get(what)]
        said.append("The draft of the scenarios of “%s” (%s) waiting beside is run with it%s. Only scenarios a person "
                    "approved count: show the user the change of criteria; what it adds or rewords is evidence only once "
                    "it is applied and a person approves it (in one step: apply_change with `approve`)." % (name, w["scenariosDraft"],
                                                                  " and changes the criteria: " + "; ".join(parts) if parts else ""))
    return said


def obligations_said(w):
    """What one workflow is obliged to have checked, in the installation's words, with what matters first: the
    situations that hold a change back and are not checked, then those checked or marked only live; the rows only shown,
    which never hold anything, summed up after."""
    if not isinstance(w, dict):
        return w
    rows = [o for o in w.get("obligations") or [] if isinstance(o, dict)]
    counts = w.get("counts") if isinstance(w.get("counts"), dict) else {}

    def brief(o):
        said = {"id": o.get("id"), "said": o.get("said")}
        if o.get("stepName") or o.get("step"):
            said["step"] = o.get("stepName") or o.get("step")
        if isinstance(o.get("values"), list) and o["values"]:
            said["withoutAValue"] = without_said(o["values"])
        return said

    lead = {"workflow": w.get("workflowName") or w.get("workflow"), "said": w.get("said") or counts.get("said")}
    if w.get("tenantId"):
        lead["tenantId"] = w["tenantId"]
    open_rows = [o for o in rows if o.get("state") == "not checked"]
    # what the workflow draws comes one by one; what an agent may read by itself, agent by agent; do, step by step
    lead["notChecked"] = [brief(o) for o in open_rows if o.get("kind") not in AGENTS_OWN]
    by_agents = agents_own(o for o in open_rows if o.get("kind") in AGENTS_OWN)
    if by_agents:
        lead["notCheckedOfAgents"] = by_agents
    asked = questions_said(w)
    # what refuses publishing and the questions that hold a change back come with what is not checked
    lead.update({k: asked.pop(k) for k in ("refusesPublishing", "questionsOpen") if k in asked})
    lead["checked"] = [brief(o) for o in rows if o.get("state") == "checked"]
    lead["onlyLive"] = [dict(brief(o), **{k: v for k, v in (o.get("liveOnly") or {}).items() if k in ("why", "by")})
                        for o in rows if o.get("state") == "only live"]
    for state, key in (("noticed", "noticedOnly"), ("cannot tell", "cannotTell")):
        of = [brief(o) for o in rows if o.get("state") == state]
        if of:
            lead[key] = of
    accepted = [dict(brief(o), **{k: v for k, v in (o.get("accepted") or {}).items() if k in ("why", "by")})
                for o in rows if o.get("state") == "accepted"]
    if accepted:
        lead["acceptedNotChecked"] = accepted
    shown = [o for o in rows if o.get("state") == "shown"]
    if shown:
        kinds = {}
        for o in shown:
            kinds[o.get("kind") or "other"] = kinds.get(o.get("kind") or "other", 0) + 1
        lead["shownOnly"] = "%d more %s only shown and never hold%s a change back: %s" % (
            len(shown), "is" if len(shown) == 1 else "are", "s" if len(shown) == 1 else "",
            ", ".join("%s %d" % (k, n) for k, n in sorted(kinds.items(), key=lambda kn: (-kn[1], kn[0]))))
    lead.update(asked)
    if w.get("findings"):
        lead["findings"] = w["findings"]
    gone = [g for g in w.get("marksGone") or [] if g]
    if gone:
        lead["marksGone"] = [
            "“%s” was marked as one only a live run can show%s%s; the workflow no longer has it, so the mark is gone"
            % (g.get("said") or g.get("id"), ", because " + g["why"] if g.get("why") else "", " (%s)" % g["by"] if g.get("by") else "")
            if isinstance(g, dict) else str(g) for g in gone]
    lead.update({k: v for k, v in w.items() if k not in lead and k not in ("obligations", "workflowName", "findings",
                                                                          "marksGone", "questions", "questionsGone")})
    return lead


QUESTIONS_SHOWN = 10


def questions_said(w):
    """The questions about how a workflow is drawn, in the installation's words, what matters first: what refuses
    publishing, the questions that hold a change back and are open, those a person said are as intended, what is only
    shown (the first ten in words), and marks of questions no longer there."""
    rows = [q for q in w.get("questions") or [] if isinstance(q, dict)]
    said = {}

    def brief(q):
        told = {"id": q.get("id"), "said": q.get("said")}
        # an empty stepName: a question about the workflow as a whole
        if q.get("stepName") or (q.get("step") and q.get("stepName") != ""):
            told["step"] = q.get("stepName") or q.get("step")
        if q.get("about"):
            told["situations"] = q["about"]
        values = [v for v in q.get("values") or [] if isinstance(v, dict)]
        if values:
            # each value is answered for by itself: which one, what is taken instead and where that goes
            told["values"] = [dict({"value": v.get("name") or "everything it gives", "replacedBy": v.get("replacedBy"), "goesTo": v.get("reaches")},
                                   **({"intended": v["intended"]} if v.get("intended") else {}))
                              for v in sorted(values, key=lambda v: v.get("state") == "as intended")]
        return told

    refused = [brief(q) for q in rows if q.get("effect") == "refused"]
    if refused:
        said["refusesPublishing"] = refused
    held = [brief(q) for q in rows if q.get("effect") == "held" and q.get("state") == "open"]
    if held:
        said["questionsOpen"] = held
    intended = [dict(brief(q), **{k: v for k, v in (q.get("intended") or {}).items() if k in ("why", "by")})
                for q in rows if q.get("state") == "as intended"]
    if intended:
        said["questionsIntended"] = intended
    spend = next((q["spend"] for q in rows if q.get("kind") == "mostSpend" and isinstance(q.get("spend"), dict)
                  and isinstance(q["spend"].get("most"), (int, float))), None)
    if spend:
        said["mostSpend"] = "One case may spend up to %s on AI" % (money(spend["most"]) if spend.get("currency", "USD") == "USD"
                                                                  else "%.2f %s" % (spend["most"], spend["currency"]))
    shown = [q.get("said") for q in rows if q.get("effect") == "shown" and q.get("said")]
    if shown:
        said["questionsShown"] = shown[:QUESTIONS_SHOWN] + (
            ["and %d more, only shown, never holding a change back" % (len(shown) - QUESTIONS_SHOWN)]
            if len(shown) > QUESTIONS_SHOWN else [])
    gone = [g for g in w.get("questionsGone") or [] if g]
    if gone:
        said["questionsGone"] = [
            "“%s” was said to be as intended%s%s; the workflow no longer has that question, so the mark is gone"
            % (g.get("said") or g.get("id"), ", because " + g["why"] if g.get("why") else "", " (%s)" % g["by"] if g.get("by") else "")
            if isinstance(g, dict) else str(g) for g in gone]
    return said


# situations an agent, its helpers and its checker meet by what they read and do themselves, not drawn as steps
AGENTS_OWN = ("agentRead", "agentAction")


def read_of(o):
    """Whose read an agentRead row is and through which operation: (agent, "connection.operation"), from the row or from
    its id (<workflow>/<step>/agentRead:<agent>:<connection>.<operation>:<outcome>[:<REASON>])."""
    detail = str(o.get("id") or "").rpartition("/")[2]
    detail = detail[len("agentRead:"):] if detail.startswith("agentRead:") else ""
    parts = detail.split(":")
    agent = o.get("agent") or (parts[0] if len(parts) >= 3 else None)
    operation = o.get("operation") or (parts[1] if len(parts) >= 3 else parts[0] if len(parts) == 2 else None)
    return agent or "?", operation or "?"


def agents_own(rows):
    """Situations an agent meets by itself: its reads agent by agent, each read once whichever steps ask the agent,
    with the ids of what is not checked under the operation read; its actions step by step, since an action and its
    approval belong to the step that takes it. The ids are what a scenario names under expect.covers."""
    agents, steps = {}, {}
    for o in rows:
        if o.get("kind") == "agentRead":
            agent, operation = read_of(o)
            agents.setdefault(agent, {}).setdefault(operation, []).append(o.get("id"))
        else:
            steps.setdefault(o.get("stepName") or o.get("step") or "?", []).append(o.get("id"))
    said = []
    for agent, reads in agents.items():
        said.append({"agent": agent, "said": "what the agent “%s” reads by itself, at any step that asks it" % agent,
                     "situations": sum(len(ids) for ids in reads.values()), "reads": reads})
    for step, ids in steps.items():
        said.append({"step": step, "said": "what an agent does by itself at “%s”" % step, "situations": len(ids),
                     "actions": ids})
    return said


def agents_own_said(w):
    """How many of a workflow's situations not checked are what an agent reads or does by itself, in words: reads
    counted once per agent and operation, actions per step."""
    own = [o for o in w.get("obligations") or [] if isinstance(o, dict) and o.get("state") == "not checked"
           and o.get("kind") in AGENTS_OWN]
    if not own:
        return ""
    reads = [o for o in own if o.get("kind") == "agentRead"]
    agents = len({read_of(o)[0] for o in reads})
    actions = len(own) - len(reads)
    parts = []
    if reads:
        parts.append("%d what %s read%s by %s, once for each agent and read" % (
            len(reads), "an agent" if agents == 1 else "%d agents" % agents, "s" if agents == 1 else "",
            "itself" if agents == 1 else "themselves"))
    if actions:
        parts.append("%d what an agent does by itself at a step" % actions)
    return " (of them, %s)" % "; ".join(parts)


def open_count(w):
    """How many situations that hold a change back a workflow's obligations leave not checked."""
    counts = w.get("counts") if isinstance(w, dict) and isinstance(w.get("counts"), dict) else {}
    if isinstance(counts.get("open"), int):
        return counts["open"]
    return sum(1 for o in (w or {}).get("obligations") or [] if isinstance(o, dict) and o.get("state") == "not checked")


def questions_open(w):
    """How many questions about how a workflow is drawn hold a change back and nobody said are as intended."""
    counts = w.get("counts") if isinstance(w, dict) and isinstance(w.get("counts"), dict) else {}
    told = counts.get("questions") if isinstance(counts.get("questions"), dict) else {}
    if isinstance(told.get("open"), int):
        return told["open"]
    return sum(1 for q in (w or {}).get("questions") or [] if isinstance(q, dict) and q.get("effect") == "held"
               and q.get("state") == "open")


def silent_count(w):
    """How many situations without a value hold nothing back and still are not settled: the workflow notices that something
    is wrong without saying what is missing, or no scenario can tell. (noticed, cannot tell)"""
    counts = w.get("counts") if isinstance(w, dict) and isinstance(w.get("counts"), dict) else {}
    return counts.get("noticed") or 0, counts.get("cannotTell") or 0


def unsettled_said(workflows):
    """What holds no change back and still is not shown to work, in words, or None."""
    parts = []
    for w in workflows:
        noticed, cannot = silent_count(w)
        accepted = (w.get("counts") or {}).get("accepted") or 0 if isinstance(w.get("counts"), dict) else 0
        name = w.get("workflowName") or w.get("workflow")
        if noticed:
            parts.append("in “%s”, at %d place%s, the case says something is wrong when a value is missing, but not which: show the user "
                         "and let them say whether that is enough" % (name, noticed, "" if noticed == 1 else "s"))
        if cannot:
            parts.append("in “%s”, at %d place%s, no scenario can tell what happens without a value: add one in which the step gives "
                         "another value" % (name, cannot, "" if cannot == 1 else "s"))
        if accepted:
            parts.append("in “%s”, a person let %d situation%s go unchecked, saying why" % (name, accepted, "" if accepted == 1 else "s"))
    return "Nothing holds this back, and it is still not shown: %s." % "; ".join(parts) if parts else None


def holding_count(w):
    """What holds a change of a workflow back: situations not checked and questions open."""
    return open_count(w) + questions_open(w)


def unchecked_said(workflows):
    """In plain words, how many situations that hold a change back are not checked and how many questions about how
    the workflow is drawn are open, workflow by workflow, and what to do: write scenarios for the situations, change
    the drawing for the questions; marking a situation only live, or a question as intended, is a person's."""
    open_ones = [w for w in workflows if holding_count(w)]
    if not open_ones:
        return None
    parts, situations, questions, values = [], False, False, False
    for w in open_ones:
        counts = w.get("counts") or {}
        holding = counts.get("holding")
        name = w.get("workflowName") or w.get("workflow")
        said = []
        if open_count(w):
            situations = True
            values |= any(o.get("kind") == "missing" and o.get("state") == "not checked" for o in w.get("obligations") or [] if isinstance(o, dict))
            said.append("%d%s situation%s the workflow “%s” is obliged to have checked %s not checked by approved "
                        "scenarios%s" % (open_count(w), " of the %d" % holding if isinstance(holding, int) else "",
                                         "" if open_count(w) == 1 and not isinstance(holding, int) else "s",
                                         name, "is" if open_count(w) == 1 else "are", agents_own_said(w)))
        if questions_open(w):
            questions = True
            first = next((q.get("said") for q in w.get("questions") or [] if isinstance(q, dict)
                          and q.get("effect") == "held" and q.get("state") == "open" and q.get("said")), None)
            said.append("%d question%s about how %s drawn %s open%s" % (
                questions_open(w), "" if questions_open(w) == 1 else "s",
                "it is" if open_count(w) else "the workflow “%s” is" % name, "is" if questions_open(w) == 1 else "are",
                ", such as: " + first.rstrip(".") if first else ""))
        parts.append(", and ".join(said))
    who = who_holds("applyDespite")
    who = (who[0].upper() + who[1:]) if who else "Somebody with the right “Applies changes despite scenarios”"
    said = ["Not ready to go live: %s." % "; ".join(parts)]
    if situations:
        said.append("Only a live run would show what happens in the situations not checked. Offer the user to write "
                    "scenarios that go through them (their ids under expect.covers; get_obligations lists them), run "
                    "them and have a person approve them. A situation only a live run can show is marked so by a "
                    "person, never by an access token: %s, in the Control Center, saying why." % who)
    if values:
        said.append("What happens without a value is tried by the installation itself, beside each scenario that passes: never "
                    "write a scenario with the value missing. Where the result changes or something goes out without a word, change "
                    "the workflow so that it says what is missing, asks for it or hands the case over; a value not tried needs a "
                    "scenario that gives it.")
    kinds = {str(q.get("id") or "") for w in open_ones for q in w.get("questions") or [] if isinstance(q, dict)
             and q.get("effect") == "held" and q.get("state") == "open"}
    if any("reachNotNamed" in k for k in kinds):
        said.append("Where nobody has said how far agents may move a result, ask the owner which results matter and how far they may "
                    "move (get_reach shows how far they can move now), propose the line with propose_reach, and a person confirms it in the "
                    "Control Center: that answers it, a scenario does not.")
    if any("choiceNotChecked" in k for k in kinds):
        said.append("A choice an agent makes by itself is checked by nothing: say so to the owner. It is settled by a rule or a person "
                    "making the choice, or by a person accepting it in the Control Center with the reason.")
    if questions:
        said.append("A question about how it is drawn is answered by changing the workflow so that it no longer arises "
                    "(offer the user the change), or by a person saying it is as intended and why: %s, in the Control "
                    "Center, never an access token. A scenario does not answer it." % who)
    return " ".join(said)


def draft_obligations(change_id):
    """What the workflows a draft changes would be obliged to have checked: (the workflows, said in words, how many
    holding situations are not checked), or (None, why it could not be read, None)."""
    try:
        answer = call("GET", "/api/changes/%s/obligations" % quote(change_id))
    except Refused as refused:
        return None, "What the workflows it changes are obliged to have checked could not be read: %s" % refused, None
    workflows = [w for w in (answer or {}).get("workflows") or [] if isinstance(w, dict)] if isinstance(answer, dict) else []
    if isinstance(answer, dict) and answer.get("unknown") and not workflows:
        return [], str(answer["unknown"]), None
    return workflows, unchecked_said(workflows), sum(holding_count(w) for w in workflows)


def left_open(change_id, workflow, told, names):
    """What would still be open on a draft with the named scenarios approved, as draft_obligations gives it: the situations they
    went through on the draft count as checked. They are approved for `workflow`, the draft's own: what is open in another it
    changes, such as one that runs it, stays open whatever its scenarios are called. Until the draft's own were run on it, what they
    leave open cannot be told and is left out: the installation holds such a draft back."""
    workflows, unchecked, open_ones = draft_obligations(change_id)
    if not open_ones:
        return workflows, unchecked, open_ones
    shown = SHOWN_ON_DRAFT.get(change_id, {})
    checks = {n for n in names if (shown.get(n) or {}).get("checks")}
    runs = {(w.get("workflow"), w.get("tenantId")): (w.get("lastRun") or {}).get("id")
            for w in (told or {}).get("workflows") or [] if isinstance(w, dict)}
    left = []
    for w in workflows:
        if w.get("workflow") != workflow or not holding_count(w):
            left.append(w)
            continue
        run = runs.get((w.get("workflow"), w.get("tenantId")))
        if not run:
            continue
        try:
            results = [call("GET", "/api/scenario-runs/%s/result" % quote(run), query={"name": n}) for n in names if n in checks]
        except Refused as refused:
            return None, "What would still be open with these scenarios approved could not be read: %s" % refused, None
        through = {i for one in results if isinstance(one, dict) and one.get("passed")
                   for i in one.get("covers") or []}
        settled = [o for o in w.get("obligations") or [] if isinstance(o, dict) and o.get("state") == "not checked" and o.get("id") in through]
        if settled:
            counts = w.get("counts") if isinstance(w.get("counts"), dict) else {}
            w = dict(w, obligations=[dict(o, state="checked") if o in settled else o for o in w["obligations"]],
                     counts=dict(counts, open=max(0, open_count(w) - len(settled)), checked=(counts.get("checked") or 0) + len(settled)))
        left.append(w)
    return left, unchecked_said(left), sum(holding_count(w) for w in left)


def with_obligations(draft):
    """A draft just proposed, with what the workflows it changes are obliged to have checked and are not."""
    if not isinstance(draft, dict) or draft.get("status") != "DRAFT" or not draft.get("id"):
        return draft
    workflows, said, unchecked = draft_obligations(draft["id"])
    if workflows is None or said:
        draft = dict({"notReady" if unchecked else "obligations": said}, **draft)
    if unchecked and str(draft.get("canBeApplied") or "").startswith(("yes", "not known")):
        draft["canBeApplied"] = "not yet: what is listed under notReady is open and holds it back"
    elif workflows is None and str(draft.get("canBeApplied") or "").startswith("yes"):
        draft["canBeApplied"] = "not known: what is open could not be read, and the installation holds it back if something is"
    if workflows and unsettled_said(workflows):
        draft["notShown"] = unsettled_said(workflows)
    if workflows:
        draft["obligations"] = [obligations_said(w) for w in workflows]
    return with_reach(draft)


def with_reach(draft):
    """A draft with how far it lets agents move what its workflows work out, in short; what a person confirmed and it does not
    keep to holds it back, so it is not said that it can be applied."""
    try:
        workflows = read_reach({"changeId": draft["id"]})
    except Refused:
        return draft
    brief = [b for b in map(reach_said.brief_of, workflows or []) if b]
    if not brief:
        return draft
    draft["howFarAgentsMoveResults"] = brief
    if any(reach_said.held_lines(w) for w in workflows):
        draft["reachHeld"] = ("It lets agents move a result further than a person confirmed, or that cannot be told: get_reach with changeId %s "
                              "says by how much and through what. %s." % (draft["id"], reach_said.WAYS_OUT))
        if str(draft.get("canBeApplied") or "").startswith(("yes", "not known")):
            draft["canBeApplied"] = "not yet: what is said under reachHeld holds it back"
    return draft


# --- what the owner says about a workflow's data, and the five rules every case keeps ------------------------

RULES_NOT_SEEN = [
    "Two different final answers from two different steps: they are taken as an acknowledgement and the answer.",
    "A message the connection never passed on, one delivered twice, an answer that went to the wrong chat inside the "
    "connection, a refusal reported as success: only the connection's own check against a stand-in of its system "
    "shows these, once it was run.",
    "Anything that needs reading what was said, such as a client told that a manager has it while nobody got it.",
    "A note to the business's own people sent through a channel breaks “The answer goes to whoever asked”: send it "
    "through a connection that is not the asker's channel."]


def rules_said(rules):
    """The five rules every case keeps as runs showed them, in words: the broken ones first with why and the scenario
    that showed it, then those not shown, then how many hold and which do not apply; None when there are none."""
    rules = [r for r in rules or [] if isinstance(r, dict)]
    if not rules:
        return None
    said = {}
    for verdict, key in (("broken", "broken"), ("not shown", "notShown")):
        of = [r for r in rules if r.get("verdict") == verdict]
        if of:
            said[key] = [dict({"rule": r.get("name") or r.get("rule"), "why": r.get("said")},
                              **({"scenario": r["scenario"]} if r.get("scenario") else {})) for r in of]
    holds = [r.get("name") or r.get("rule") for r in rules if r.get("verdict") == "holds"]
    if holds:
        said["holds"] = "%d of %d: %s" % (len(holds), len(rules), ", ".join(holds))
    apart = [r.get("name") or r.get("rule") for r in rules if r.get("verdict") == "does not apply"]
    if apart:
        said["doesNotApply"] = apart
    return said


# a line the installation's check cannot follow: not an ordinary "not shown", which one more scenario may settle
CANNOT_BE_CHECKED = "cannot be checked here"


def not_checkable(said):
    """Whether the installation says it cannot follow this line, or this value of one; an older one says nothing of it."""
    return isinstance(said, dict) and said.get("checkable") is False


def value_said(s):
    """How a line stands for one value: what came of the case without it, what stood in its place, which steps it goes to,
    and, where it cannot be followed, the names the workflow does use of that step."""
    one = {k: s[k] for k in ("name", "stepName", "verdict", "said", "scenario") if s.get(k)}
    if s.get("verdict") == "broken" and "scenario" in s and not s["scenario"]:
        one["shownBy"] = "how the workflow is drawn, not a run"
    if s.get("inPlace"):
        one["inItsPlace"] = s["inPlace"]
    if s.get("lost"):
        one["lostOnTheWay"] = s["lost"]
    if s.get("notCompared"):
        one["notKnownWhetherWhole"] = s["notCompared"]
    if not_checkable(s):
        one["verdict"] = CANNOT_BE_CHECKED
        if "usedValues" in s:
            one["theWorkflowUses"] = s["usedValues"] or "nothing of that step, or there is no such step"
    elif s.get("givenTo"):
        one["goesTo"] = s["givenTo"]
    elif isinstance(s.get("givenTo"), list):
        one["goesTo"] = "no step: it is only looked at to choose a way, or not seen to be used"
    return one


def data_said(w):
    """What the owner says about one workflow's data and how it stands, from what the installation gives (WorkflowData):
    its one answer, the five rules, then the lines broken first, then the values nobody answered for, by step."""
    if not isinstance(w, dict):
        return w
    lead = {"workflow": w.get("workflowName") or w.get("workflow"), "ready": w.get("ready"), "said": w.get("said")}
    if w.get("tenantId"):
        lead["tenantId"] = w["tenantId"]
    if not w.get("at"):
        lead["run"] = "its scenarios were not run on it: run them (run_scenarios) to see how each line and rule stands"
    lead["rules"] = rules_said(w.get("rules")) or "Run the scenarios to see these: none was run on it since the rules came."
    if w.get("cannotBeChecked"):
        lead["notReadyBecause"] = ("%d of its lines cannot be checked, and no scenario would show them: correct them, naming the "
                                   "values the workflow uses" % w["cannotBeChecked"])
    order = {"broken": 0, "not shown": 2, "undecided": 3, "holds": 4}
    lines = []
    for line in sorted((x for x in w.get("lines") or [] if isinstance(x, dict)),
                       key=lambda x: 1 if not_checkable(x) and x.get("verdict") != "broken" else order.get(x.get("verdict"), 5)):
        one = {"name": line.get("name"), "answer": line.get("answerSaid") or build_data.answer_said(line),
               "verdict": CANNOT_BE_CHECKED if not_checkable(line) and line.get("verdict") != "broken" else line.get("verdict")}
        for k in ("why", "toSettle"):
            if line.get(k):
                one[k] = line[k]
        confirmed = line.get("confirmed")
        one["confirmed"] = ("by %s" % (confirmed.get("by") or "a person")) if isinstance(confirmed, dict) else \
            "no: a person confirms it in the Control Center"
        if line.get("moved"):
            one["movedToAnotherSource"] = line["moved"]
            one["confirmed"] = "no longer: its value comes from another source than the one confirmed, so a person confirms it again"
        if not_checkable(line):
            one["toDo"] = ("correct the line (check_data, propose_data): name the value as the workflow uses it "
                           "(theWorkflowUses), or take it out; one more scenario does not help")
        shown = [s for s in line.get("shown") or [] if isinstance(s, dict)
                 and (s.get("verdict") != "holds" or any(s.get(k) for k in ("inPlace", "givenTo", "lost", "notCompared")))]
        if shown:
            one["values"] = [value_said(s) for s in shown]
        lines.append(one)
    lead["lines"] = lines
    undecided = {}
    for v in w.get("undecidedValues") or []:
        if isinstance(v, dict):
            undecided.setdefault(v.get("stepName") or v.get("step"), []).append(v.get("name") or v.get("value"))
    if undecided:
        lead["undecidedValues"] = [{"step": s, "values": vs} for s, vs in undecided.items()]
    lead["counts"] = {k: w[k] for k in ("total", "confirmedLines", "holds", "broken", "notShown", "cannotBeChecked", "undecided") if k in w}
    return lead


DATA_CONFIRMED_BY_PEOPLE = ("Only a person confirms a line, in the Control Center on the workflow's data, with the right to "
                            "approve scenarios; an access token never can, not even on the person's word. Show the person "
                            "each line as it is worded and send them there.")


def data_brief(a):
    """How the data and the five rules stand, in short, for a workflow (a) or the workflows a draft changes; None when
    the installation cannot say."""
    try:
        if a.get("changeId"):
            told = call("GET", "/api/changes/%s/data" % quote(a["changeId"]))
            workflows = [w for w in (told or {}).get("workflows") or [] if isinstance(w, dict)]
        elif a.get("workflow"):
            workflows = [call("GET", "/api/case-types/%s/data" % quote(a["workflow"]))]
        else:
            return None
    except Refused:
        return None
    brief = []
    for w in workflows:
        if not isinstance(w, dict):
            continue
        one = {"workflow": w.get("workflowName") or w.get("workflow"), "ready": w.get("ready"), "said": w.get("said")}
        broken = [x.get("name") for x in w.get("lines") or [] if isinstance(x, dict) and x.get("verdict") == "broken"]
        if broken:
            one["linesBroken"] = broken
        unseen = [{"line": x.get("name"), "why": x.get("why")} for x in w.get("lines") or [] if not_checkable(x)]
        if unseen:
            one["linesThatCannotBeChecked"] = unseen
        rules = rules_said(w.get("rules"))
        if rules and rules.get("broken"):
            one["rulesBroken"] = rules["broken"]
        brief.append(one)
    return brief or None


@tool("get_data",
      "What the owner says about a workflow's data, and whether it holds: each line (a name in the owner's words, the "
      "values it is about, and its answer: required, may be replaced and by what, does not matter, or undecided), "
      "whether a person confirmed it as it is worded, its verdict from the last run of the scenarios (holds, broken, not "
      "shown, undecided, or cannot be checked here, with the names the workflow does use) with why, what is left to settle, "
      "what stood in a value's place and which steps it goes to; the values the workflow depends on that no line is about; "
      "and the five rules every case keeps (no request is lost, at most one answer, the answer goes to whoever asked, "
      "“done” only after confirmation, nothing goes out without the approval it needs), each holds, broken, not shown "
      "or does not apply, with why and the scenario that showed it. With `changeId`: the same as it would hold on the "
      "draft. Nothing is run. A workflow with a line that cannot be checked is never ready. Lines are proposed with propose_data; only a person confirms them, on the screen.",
      {"workflow": dict(S, description="workflow key, as it is live"), "changeId": S})
def get_data(a):
    if a.get("changeId"):
        answer = call("GET", "/api/changes/%s/data" % quote(a["changeId"]))
        workflows = [w for w in (answer or {}).get("workflows") or [] if isinstance(w, dict)]
        lead = {"workflows": [data_said(w) for w in workflows] if workflows else
                "The draft changes no workflow's data, or its scenarios were not run on it."}
    elif a.get("workflow"):
        lead = data_said(call("GET", "/api/case-types/%s/data" % quote(a["workflow"])))
    else:
        raise Refused("Say which workflow (workflow), or which draft (changeId).")
    if isinstance(lead, dict):
        lead["confirming"] = DATA_CONFIRMED_BY_PEOPLE
        lead["rulesCannotSee"] = RULES_NOT_SEEN
    return lead


DATA = {"type": "object", "description": "what the owner says about the workflow's data, shaped like data.schema.json: "
        "{data: [{name: in the owner's words, answer: required | mayBeReplaced | doesNotMatter (left out: undecided), "
        "by: with mayBeReplaced only, {words: the owner's words, and one of value: a fixed value, from: "
        "<workflow>/<step>/<value>, leftOut: true}, values: [{step: <workflow>/<step> that gives them, values: [names "
        "in what the step gives, exactly as the workflow uses them, or * for its whole answer; of what a case began with, "
        "step <workflow>/start and the event's own names], called: what the workflow calls them when it tells a "
        "person}]}]}; a value is in one line only"}
DATA_FILE = dict(S, description="instead of `data`: the path on this computer of a JSON file holding {data: [...]}")


def data_given(a):
    a = read_in(a, "data", "dataFile", "the lines about the data")
    if isinstance(a.get("data"), list):
        a = dict(a, data={"data": a["data"]})
    if not isinstance(a.get("data"), dict):
        raise Refused("Give the lines about the data: in `data`, or as the path of a JSON file holding them in `dataFile`.")
    return a


@tool("check_data",
      "Check the lines about a workflow's data before they are written or proposed: against the schema, each line "
      "with a name of its own, each value in one line only, a replacement said as one thing (a fixed value, another "
      "value, or the part left out), and what is left for the owner: a line with no answer, or one whose replacement "
      "is only in words (it can be seen broken, never shown to hold). Ask the owner what is right without each value "
      "the workflow depends on (get_data lists those no line is about); you may propose an answer, they decide.",
      {"workflow": dict(S, description="the workflow's process key, to check the steps named"), "data": DATA,
       "dataFile": DATA_FILE})
def check_data(a):
    a = data_given(a)
    return schema_said(build_data.check(SCHEMA, a["data"], a.get("workflow")).answer())


@tool("write_data",
      "Write the lines about a workflow's data into a solution's folder as data/<workflow key>.json, once check_data "
      "finds nothing that stops them. Gives what to put under the workflow's entry in solution.yaml (data). "
      "propose_solution proposes them as a draft, not confirmed; a solution installed from the folder brings them "
      "confirmed, so whoever installs it answers for each line: never install one whose lines the owner has not read.",
      {"workflow": dict(S, description="the workflow's key"), "data": DATA, "dataFile": DATA_FILE,
       "folder": dict(S, description="the solution's folder on this computer")},
      ["workflow", "folder"], read_only=False)
def write_data(a):
    a = data_given(a)
    report = build_data.check(SCHEMA, a["data"])
    if not re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", str(a.get("workflow") or "")):
        report.problem("workflow", "Say the workflow's key, such as orderPaid: the lines are kept under it")
    if report.problems:
        return schema_said(report.answer(written=[], said="Nothing was written: fix the problems first."))
    name = "data/%s.json" % a["workflow"]
    written = write_files(a["folder"], {name: build_data.data_json(a["data"])})
    return schema_said(report.answer(written=written, forSolutionYaml={"caseTypes": [{"key": a["workflow"], "data": name}]}))


@tool("propose_data",
      "Propose the lines about a workflow's data as a draft (kind workflow-data), once check_data finds nothing that "
      "stops them. The draft is a proposal: a line holds a change back only once a person confirmed it as it is "
      "worded, in the Control Center on the workflow's data; no access token can confirm, not even on the person's "
      "word. A draft that rewords or takes away a confirmed line is held until a person confirms that. After applying "
      "and a run of the scenarios, get_data says how each line stands.",
      {"workflow": dict(S, description="the workflow's key"), "data": DATA, "dataFile": DATA_FILE,
       "note": dict(S, description="why, in words the person who applies it will read"), "tenantId": S},
      ["workflow", "note"], read_only=False)
def propose_data(a):
    a = data_given(a)
    report = build_data.check(SCHEMA, a["data"])
    if report.problems:
        return schema_said(report.answer(said="Not proposed: fix the problems first."))
    body = {"kind": "workflow-data", "target": a["workflow"], "payload": build_data.data_of(a["data"]), "note": a["note"]}
    if a.get("tenantId"):
        body["tenantId"] = a["tenantId"]
    return schema_said(report.answer(draft=change(call("POST", "/api/changes", body)), confirming=DATA_CONFIRMED_BY_PEOPLE,
                                     next="get_data with the draft's id says how the lines would hold, once the "
                                          "scenarios were run on what is live"))


# --- how far agents may move what a workflow works out ----------------------------------------------------------

def older_without_reach():
    """Whether the installation is from before it could tell how far agents move a result: its schema has no word for it."""
    try:
        files = (call("GET", "/api/schema") or {}).get("files") or []
    except Refused as refused:
        return refused.status in (404, 405)
    return "reach.schema.json" not in [f.get("name") or f.get("file") or f.get("path") if isinstance(f, dict) else f for f in files]


def read_reach(a, query=None):
    """How far agents may move the results of a workflow (a), or of the workflows a draft changes, as the installation gives
    it; None when it is of a version that cannot tell."""
    path = "/api/changes/%s/reach" % quote(a["changeId"]) if a.get("changeId") else "/api/case-types/%s/reach" % quote(a["workflow"])
    try:
        told = call("GET", path, query=query)
    except Refused as refused:
        # an older installation has no such address; one that has says so of a workflow or a draft it does not know
        if refused.status in (404, 405) and older_without_reach():
            return None
        raise
    return [w for w in (told or {}).get("workflows") or [] if isinstance(w, dict)] if a.get("changeId") else [told]


def reach_named(plan):
    """The steps of a workflow being built that a line about how far agents may move its results is there for already, as
    {reach: steps}; nothing when there are none or it cannot be read."""
    steps = plan.get("steps") if isinstance(plan, dict) else None
    if not isinstance(steps, list) or not any(isinstance(s, dict) and s.get("block") == "calculate" for s in steps):
        return {}
    try:
        key = next((w["key"] for w in call("GET", "/api/case-types") if not w.get("tenantId") and (w.get("processKey") or w.get("key")) == plan.get("key")), None)
        live = read_reach({"workflow": key}) if key else None
    except (Refused, KeyError, TypeError, AttributeError):
        return {}
    named = {c["step"] for w in live or [] for c in w.get("calculations") or [] if isinstance(c, dict) and c.get("line") and c.get("step")}
    return {"reach": named} if named else {}


def reach_brief(a):
    """How that stands in short, beside an answer about something else; None when there is nothing to say or it cannot be read."""
    if not a.get("changeId") and not a.get("workflow"):
        return None
    try:
        return [b for b in map(reach_said.brief_of, read_reach(a) or []) if b] or None
    except Refused:
        return None


@tool("get_reach",
      "How far AI agents can move what a workflow's calculations work out: ready or not and why; for each calculation where an "
      "agent judges a value (an estimate, a rate it proposes), the results the owner named and how far they agreed those may move, how far all "
      "judgements together can move them now, each kind of judged value with its bounds and whether the case really stops outside "
      "of them, where a mistake in what is only read costs most, what is taken as read because nobody said it is judged, and "
      "the choices of an agent nothing checks. With `changeId`: the same on a draft, which is held back when it lets agents "
      "move a result further than a person confirmed. The figures start from the calculation's one example. Before a line "
      "is proposed, `step` and `results` show how far agents can move those results now, to put before the owner. Short however "
      "large the workflow is: `step` gives one calculation, `find` looks for a result by its name. How far a result may "
      "move is the owner's number: ask for it, never make it up. Nothing here confirms it: only a person does, on the screen.",
      {"workflow": dict(S, description="workflow key, as it is live"), "changeId": S,
       "step": dict(S, description="one calculation: its step as `toPropose` names it"),
       "results": {"type": "array", "items": S, "description": "with `step`, live only: look at these results (their keys in "
                                                               "`toPropose`) before any line names them"},
       "find": dict(S, description="part of a name: which results of the calculations a line could name")})
def get_reach(a):
    if not a.get("changeId") and not a.get("workflow"):
        raise Refused("Say which workflow (workflow), or which draft (changeId).")
    results = [str(r) for r in a.get("results") or []]
    if results and (a.get("changeId") or not a.get("step")):
        raise Refused("Results are looked at before a line names them on what is live, one calculation at a time: give `workflow`, `step` "
                      "and `results`. On a draft, propose the line and read the draft.")
    workflows = read_reach(a, {"step": a["step"], "results": results} if results else None)
    if workflows is None:
        return {"cannotTell": reach_said.OLDER}
    said = [reach_said.workflow_said(w, a.get("step"), a.get("find")) for w in workflows]
    if a.get("changeId"):
        lead = {"workflows": said} if said else {"said": "The draft changes nothing about how far agents may move what a workflow works out."}
        held = [x for w in workflows for x in reach_said.held_lines(w)]
        if held:
            # the ways out are said with the workflow
            lead = dict({"held": "Not ready to go live: %s" % reach_said.held_said([dict(x, verdict=None) for x in held])}, **lead)
    else:
        lead = said[0]
    if isinstance(lead, dict):
        lead["confirming"] = reach_said.CONFIRMED_BY_PEOPLE
    return lead


REACH = {"type": "object", "description": "how far agents may move the workflow's results, shaped like reach.schema.json: {reach: "
         "[{name: in the owner's words, step: <workflow>/<step> that works the calculation out, results: [keys of the results that "
         "matter], within: how far all judgements may together move any of them, as the owner said it, {share: 0.1} for 10% of the "
         "result or {amount: 500} in its own unit; left out while the owner has not said}]}; one line for a step"}
REACH_FILE = dict(S, description="instead of `reach`: the path on this computer of a JSON file holding {reach: [...]}")


def reach_given(a):
    a = read_in(a, "reach", "reachFile", "the lines about how far agents may move the results")
    if isinstance(a.get("reach"), list):
        a = dict(a, reach={"reach": a["reach"]})
    if not isinstance(a.get("reach"), dict):
        raise Refused("Give the lines: in `reach`, or as the path of a JSON file holding them in `reachFile`.")
    return a


def reach_report(a):
    """What is wrong with lines given and what is left, held against the workflow's drawing when the installation has it."""
    process, steps = None, None
    if a.get("workflow"):
        try:
            processes = {w["key"]: w.get("processKey") or w["key"] for w in call("GET", "/api/case-types")
                         if w.get("key") and not w.get("tenantId")}
        except Refused:
            processes = {}
        process = processes.get(a["workflow"])
        model = read_here("workflow", a["workflow"]) if process else None
        if model is not None:
            steps = build_solution.reach_steps(process, model, drawing.World(workflows=processes, read=read_here))
    return build_reach.check(SCHEMA, a["reach"], process, steps)


@tool("check_reach",
      "Check the lines about how far agents may move a workflow's results before they are written or proposed: against the "
      "schema, each step in one line, the step one that works out a calculation and the results ones it works out, how far said as one thing "
      "(a share or an amount), and what is left for the owner: a line with no tolerance yet. How far is the owner's number: ask "
      "them, showing what get_reach says of these results now; never make one up, and never take the present figure for it.",
      {"workflow": dict(S, description="the workflow's key, to check the steps and results named"), "reach": REACH, "reachFile": REACH_FILE})
def check_reach(a):
    if not judged_values.can_be_told(SCHEMA):
        return {"cannotTell": reach_said.OLDER}
    a = reach_given(a)
    return schema_said(reach_report(a).answer(confirming=reach_said.CONFIRMED_BY_PEOPLE))


@tool("write_reach",
      "Write the lines about how far agents may move a workflow's results into a solution's folder as reach/<workflow key>.json, "
      "once check_reach finds nothing that stops them. Gives what to put under the workflow's entry in solution.yaml (reach). "
      "propose_solution proposes them as a draft, not confirmed; a solution installed from the folder brings them confirmed, so "
      "never install one whose numbers the owner has not named.",
      {"workflow": dict(S, description="the workflow's key"), "reach": REACH, "reachFile": REACH_FILE,
       "folder": dict(S, description="the solution's folder on this computer")}, ["workflow", "folder"], read_only=False)
def write_reach(a):
    if not judged_values.can_be_told(SCHEMA):
        return {"written": [], "cannotTell": reach_said.OLDER}
    a = reach_given(a)
    # the workflow in the folder may be another than the live one: check_solution holds the lines against the folder's
    report = build_reach.check(SCHEMA, a["reach"])
    if not re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", str(a.get("workflow") or "")):
        report.problem("workflow", "Say the workflow's key, such as orderPaid: the lines are kept under it")
    if report.problems:
        return schema_said(report.answer(written=[], said="Nothing was written: fix the problems first."))
    name = "reach/%s.json" % a["workflow"]
    written = write_files(a["folder"], {name: build_reach.reach_json(a["reach"])})
    return schema_said(report.answer(written=written, forSolutionYaml={"caseTypes": [{"key": a["workflow"], "reach": name}]},
                                     confirming=reach_said.CONFIRMED_BY_PEOPLE))


@tool("propose_reach",
      "Propose the lines about how far agents may move a workflow's results as a draft (kind workflow-reach), once check_reach finds "
      "nothing that stops them. Give every line that is to stay: one left out is taken away. The draft is a proposal: a line holds "
      "a change back only once a person confirmed it in the Control Center on the workflow's checks; no access token can confirm, not "
      "even on the person's word. The answer says what of the lines a person confirmed it would loosen or take away "
      "(`changesWhatWasConfirmed`): propose that only because the owner asked for it, never to get a change through that is held back.",
      {"workflow": dict(S, description="the workflow's key"), "reach": REACH, "reachFile": REACH_FILE,
       "note": dict(S, description="why, in words the person who applies it will read")}, ["workflow", "note"], read_only=False)
def propose_reach(a):
    a = reach_given(a)
    live = read_reach({"workflow": a["workflow"]})
    if live is None:
        return {"proposed": False, "cannotTell": reach_said.OLDER}
    report = reach_report(a)
    if report.problems:
        return schema_said(report.answer(said="Not proposed: fix the problems first."))
    now = [c["line"] for c in live[0].get("calculations") or [] if isinstance(c.get("line"), dict)] + list(live[0].get("gone") or [])
    changed = build_reach.loosened(now, a["reach"]["reach"])
    draft = change(call("POST", "/api/changes", {"kind": "workflow-reach", "target": a["workflow"], "payload": a["reach"], "note": a["note"]}))
    lead = {"proposed": True}
    if changed:
        lead["changesWhatWasConfirmed"] = ("This %s. That is the owner's decision: tell them so in these words. The draft is held until a "
                                          "person confirms the new wording; discard it (discard_change) if they did not ask for it."
                                          % "; ".join(changed))
    dropped = [n for n in (str(x.get("name")) for x in now) if n not in {x["name"].strip() for x in a["reach"]["reach"]}]
    if dropped:
        lead["takesAway"] = "Lines there now and not given, so taken away: %s" % reach_said.some(dropped)
    return schema_said(dict(lead, **report.answer(
        draft=draft, confirming=reach_said.CONFIRMED_BY_PEOPLE,
        next="get_reach with the draft's id says how far agents can move these results now and whether that is within what the lines say: "
             "show the owner both. Applying the draft does not confirm it")))


@tool("get_obligations",
      "What a workflow is obliged to have checked by its scenarios, as the installation works it out from what is "
      "published: every situation (each end, way, refusal, approval, row of its rules, agent's outcome, ...) with "
      "whether it holds a change back and whether an approved scenario that passed checks it, or a person marked it as "
      "one only a live run can show. Leads with what is not checked; rows only shown are summed up. With `changeId`: "
      "the same for each workflow a draft changes, on what the draft would make live. Read it before writing scenarios "
      "and aim them at what is not checked, naming the ids under expect.covers.",
      {"workflow": dict(S, description="workflow key, as it is live"), "changeId": S})
def get_obligations(a):
    if a.get("changeId"):
        answer = call("GET", "/api/changes/%s/obligations" % quote(a["changeId"]))
        if not isinstance(answer, dict):
            return answer
        workflows = [w for w in answer.get("workflows") or [] if isinstance(w, dict)]
        said = unchecked_said(workflows) or (
            "Nothing the workflows it changes are obliged to have checked holds it back: approved scenarios check it, or "
            "a person marked it only live or let it go unchecked. How the real systems and agents do shows only in cases "
            "run on it." if workflows else answer.get("unknown") or "The draft changes no workflow, or it is "
                                                                             "no longer a draft.")
        lead = {"said": said, "workflows": [obligations_said(w) for w in workflows]}
        if unsettled_said(workflows):
            lead["notShown"] = unsettled_said(workflows)
        brief = data_brief(a)
        if brief:
            lead["dataAndRules"] = brief
        moved = reach_brief(a)
        if moved:
            lead["howFarAgentsMoveResults"] = moved
        lead.update({k: v for k, v in answer.items() if k not in ("workflows",) and k not in lead})
        return lead
    if not a.get("workflow"):
        raise Refused("Say which workflow (workflow), or which draft (changeId).")
    answer = call("GET", "/api/case-types/%s/obligations" % quote(a["workflow"]))
    lead = obligations_said(answer)
    if isinstance(lead, dict):
        said = unchecked_said([answer])
        if unsettled_said([answer]):
            lead = dict({"notShown": unsettled_said([answer])}, **lead)
        if said:
            lead = dict({"notReady": said}, **lead)
        brief = data_brief(a)
        if brief:
            lead["dataAndRules"] = brief
        moved = reach_brief(a)
        if moved:
            lead["howFarAgentsMoveResults"] = moved
    return lead


def coverage_said(coverage, name=None):
    """How much of what a workflow is obliged to have checked its approved scenarios check, in the installation's words."""
    if not isinstance(coverage, dict):
        return coverage
    said = {"said": coverage.get("said")}
    if name:
        said = dict({"workflow": name}, **said)
    if coverage.get("openSaid"):
        said["notChecked"] = coverage["openSaid"]
    if coverage.get("questionsOpenSaid"):
        said["questionsOpen"] = coverage["questionsOpenSaid"]
    said.update({k: v for k, v in coverage.items() if k not in ("said", "openSaid", "questionsOpenSaid")})
    return said


def still_open_said(covered, data=None):
    """What a run that passed leaves open all the same, or None: scenarios that pass say nothing of situations no approved
    scenario goes through, of questions about how it is drawn, of what nothing could show, of lines about the data that
    do not hold or are not settled, or of a rule every case keeps that is broken."""
    parts = []
    for d in data or []:
        said = []
        if d.get("rulesBroken"):
            said.append("broken: %s" % "; ".join("“%s” (%s)" % (r.get("rule"), r.get("why")) for r in d["rulesBroken"]))
        if d.get("ready") is False:
            said.append("its data: %s" % (d.get("said") or "not ready"))
        if d.get("linesThatCannotBeChecked"):
            said.append("lines that cannot be checked, which no scenario settles: %s" % "; ".join(
                "“%s”%s" % (x["line"], " (%s)" % x["why"] if x.get("why") else "") for x in d["linesThatCannotBeChecked"]))
        if said:
            parts.append("“%s”: %s" % (d.get("workflow"), ", ".join(said)))
    for c in covered if isinstance(covered, list) else [covered]:
        if not isinstance(c, dict):
            continue
        questions = (c.get("questions") or {}).get("open") or 0 if isinstance(c.get("questions"), dict) else 0
        shown = (c.get("noticed") or 0) + (c.get("cannotTell") or 0)
        said = [words % n for n, words in ((c.get("open") or 0, "%d not checked by approved scenarios"), (questions, "%d open about how it is drawn"),
                                           (shown, "%d the scenarios cannot settle")) if n]
        if said:
            parts.append("%s%s" % ("“%s”: " % c["workflow"] if c.get("workflow") else "", ", ".join(said)))
    return ("Passing is not being ready: %s. get_obligations and get_data list each with what to do." % "; ".join(parts)) \
        if parts else None


# the wording (digest) of each scenario as get_scenarios last showed it, by workflow: an approval is of what was shown
SHOWN_WORDING = {}
# the same of the scenarios a draft would make live, by the draft's id
SHOWN_ON_DRAFT = {}
# how the scenarios of a workflow stand, without how all of them are worded, which may be megabytes
BRIEF = {"brief": "true"}


def scenarios_of_draft(change_id, told, names):
    """The named scenarios in full as they would be worded once a draft is applied: those of the draft of scenarios waiting
    beside it, or of the draft itself when it is one; with none, those that are live. `told` was read before the wording,
    so a wording changed in between does not match its digest and the installation refuses to approve it."""
    draft = call("GET", "/api/changes/%s" % quote(change_id)) or {}
    if draft.get("status") not in (None, "DRAFT"):
        raise Refused("This change is not a draft any more, so nothing waits to be approved with it. Read the scenarios as they are live with "
                      "`workflow` (%s) and `names`." % draft.get("target"))
    workflow = draft.get("target")
    live_ones = "Those of a workflow that is live are read with `workflow` and `names`, and approved with approve_scenarios."
    if draft.get("kind") not in WITH_SCENARIOS:
        raise Refused("Scenarios are shown with a draft of their workflow or of the scenarios themselves; this one is neither. " + live_ones)
    w = next((w for w in told.get("workflows") or [] if isinstance(w, dict) and w.get("workflow") == workflow and not w.get("tenantId")), None)
    if w is None:
        if told.get("unknown"):
            raise Refused("What this draft would change could not be worked out, so its scenarios cannot be shown with it: %s" % told["unknown"])
        raise Refused(("This draft changes one tenant's own version of the workflow, and scenarios are the same for all. " if draft.get("tenantId") else
                       "This draft changes nothing its scenarios are tried on. ") + live_ones)
    beside = change_id if draft.get("kind") == "workflow-scenarios" else w.get("scenariosDraft")
    if beside:
        source = draft if beside == change_id else call("GET", "/api/changes/%s" % quote(beside)) or {}
        worded = (source.get("after") or {}).get("scenarios") or []
    else:
        worded = (call("GET", "/api/case-types/%s/scenarios" % quote(workflow), query=dict(BRIEF, name=names)) or {}).get("scenarios") or []
    worded = [s for s in worded if isinstance(s, dict) and s.get("name") in names]
    waiting = {x.get("name"): x for x in w.get("toApprove") or [] if isinstance(x, dict)}
    shown = SHOWN_ON_DRAFT.setdefault(change_id, {})
    each = []
    for s in worded:
        one = waiting.get(s["name"])
        if one and one.get("digest"):
            expect = s.get("expect") if isinstance(s.get("expect"), dict) else {}
            # one that does not say how the case ends checks nothing
            shown[s["name"]] = {"digest": one["digest"], "checks": any(k in expect for k in ("ends", "outcome", "opens"))}
        said = {"name": s["name"], "approval": "not approved as worded here (%s)" % one.get("what") if one else "approved as it is worded here"}
        each.append(said)
    answer = {"changeId": change_id, "workflow": w.get("workflowName") or workflow, "state": w.get("state"), "said": w.get("said"), "each": each}
    if w.get("lastRun"):
        answer["lastRun"] = {k: w["lastRun"].get(k) for k in ("id", "state", "passed", "failed", "scenarios")}
    missing = [n for n in names if n not in {s["name"] for s in worded}]
    if missing:
        answer["notThere"] = "The draft has no scenario called %s." % ", ".join("“%s”" % n for n in missing)
    others = [n for n in waiting if n not in names]
    if others:
        answer["alsoLiveNotApproved"] = ("The draft leaves these live too, not approved, so they hold nothing back; tell the user, or show and ask about "
                                         "them as well: %s" % ", ".join("“%s”" % n for n in others))
    criteria = w.get("criteria") or {}
    if criteria.get("removed"):
        answer["takenAway"] = "The draft takes these scenarios away: %s" % ", ".join("“%s”" % n for n in criteria["removed"])
    if w.get("goesLive"):
        answer["goesLive"] = "The draft switches the workflow from Test run to Live: what it does is then sent for real. Tell the user before they answer"
    asked = [n for n in names if n in waiting]
    if asked:
        workflows, unchecked, open_ones = left_open(change_id, workflow, told, asked)
        if open_ones:
            answer["stillOpen"] = "With these approved, still open; tell the user before they answer. " + unchecked
        elif unchecked:
            answer["stillOpen"] = unchecked
        if workflows and unsettled_said(workflows):
            answer["notShown"] = unsettled_said(workflows)
        answer["toApprove"] = ("Show the user each of these in full. Once they said plainly that they approve them and that the draft is to go live, "
                               "apply_change with `approve` does both in one step; only scenarios that passed on this draft carry it through")
    answer["scenarios"] = worded
    return answer


@tool("get_scenarios",
      "A workflow's scenarios, each with its name, what it is about, how it went and whether a person "
      "approved it as it is worded now (only approved ones hold a change back), what a run should cost on AI, a draft "
      "of its scenarios waiting to be applied, whether this access may approve (only where an administrator gave "
      "it the right, on a person's word) or override (an access token never may), each tenant's own version, and where it stands: none, running, not run, out of date, passed or failed, "
      "with the installation's words and its last runs. The scenarios themselves are long, so they come only for those "
      "named in `names`: in full as they are worded now (the situation each is tried on, what the systems, agents and "
      "people answer, what the case has to come to), with how each went last. With `changeId` instead: what running the scenarios a draft is "
      "checked against would take: each workflow it changes, how many are approved, which approved ones it takes away "
      "or rewords, a draft of scenarios waiting beside that is run with it and how it changes the criteria, whether it "
      "switches a workflow to Live, what it costs, and how they went on it. Read it before run_scenarios, and tell the "
      "user what a run costs. With `changeId` and `names`: those scenarios in full as they would be worded once the draft is applied, "
      "also of a workflow that is not live yet, to show the user before they approve them with it (apply_change with `approve`).",
      {"workflow": dict(S, description="workflow key"),
       "names": {"type": "array", "items": S, "description": "the scenarios to give in full, by name; a few at a time"},
       "changeId": S})
def get_scenarios(a):
    names = [str(n) for n in a.get("names") or []]
    if a.get("changeId"):
        answer = call("GET", "/api/changes/%s/scenarios" % quote(a["changeId"]))
        if not isinstance(answer, dict):
            return answer
        if names:
            return scenarios_of_draft(a["changeId"], answer, names)
        lead = {"run": "a run " + cost_said(answer.get("estimate"), answer.get("limit"))}
        if answer.get("said"):
            lead["said"] = answer["said"]
        criteria = criteria_said(answer)
        if criteria:
            lead["criteria"] = criteria
        covered = [coverage_said(w["coverage"], w.get("workflowName") or w.get("workflow"))
                   for w in answer.get("workflows") or [] if isinstance(w, dict) and w.get("coverage")]
        if covered:
            lead["coverage"] = covered
        lead.update({k: v for k, v in answer.items() if k not in lead})
        return lead
    if not a.get("workflow"):
        raise Refused("Say which workflow (workflow), or which draft (changeId).")
    answer = call("GET", "/api/case-types/%s/scenarios" % quote(a["workflow"]), query=dict(BRIEF, **({"name": names} if names else {})))
    if not isinstance(answer, dict):
        return answer
    answer = dict(answer)
    count = len(answer.get("each") or answer.get("scenarios") or [])
    each = [e for e in answer.get("each") or [] if isinstance(e, dict)]
    # an earlier installation gives the wording of all of them whatever is asked
    worded = [s for s in answer.pop("scenarios", None) or [] if isinstance(s, dict) and s.get("name") in names]
    shown = {s["name"] for s in worded}
    SHOWN_WORDING.setdefault(a["workflow"], {}).update({e.get("name"): e.get("digest") for e in each if e.get("name") in shown})
    if names:
        missing = [n for n in names if n not in shown]
        if missing:
            answer["notThere"] = "The workflow has no scenario called %s." % ", ".join("“%s”" % n for n in missing)
        answer["scenarios"] = worded
        answer["each"] = [e for e in each if e.get("name") in shown]
    else:
        answer["each"] = [{k: v for k, v in e.items() if k not in ("digest", "tried", "userWords")} for e in each]
        if each:
            answer["inFull"] = "get_scenarios with `names` gives scenarios in full, as they are worded now"
    lead = {"workflow": answer.get("workflowName") or answer.get("workflow"), "state": answer.get("state"),
            "said": answer.get("said") or SCENARIO_STATES.get(answer.get("state"))}
    if answer.get("state") in SCENARIO_STATES and answer.get("said"):
        lead["meaning"] = SCENARIO_STATES[answer["state"]]
    if answer.get("unchecked"):
        lead["unchecked"] = answer["unchecked"]
    if "approved" in answer:
        lead["approved"] = "%s of %s, by a person; only those hold a change back" % (
            answer["approved"], count)
    criteria = criteria_said(answer, live=True)
    if criteria:
        lead["criteria"] = criteria
    if "estimate" in answer or "limit" in answer:
        lead["run"] = "a run " + cost_said(answer.get("estimate"), answer.get("limit"))
    if answer.get("coverage"):
        lead["coverage"] = coverage_said(answer["coverage"])
    lead.update({k: v for k, v in answer.items() if k not in lead})
    return lead


def run_estimate(a):
    """What the installation tells before a run asked for: (estimate or None, limit or None, what it told or {})."""
    try:
        if a.get("changeId"):
            told = call("GET", "/api/changes/%s/scenarios" % quote(a["changeId"]))
        else:
            told = call("GET", "/api/case-types/%s/scenarios" % quote(a["workflow"]), query=BRIEF)
    except Refused:
        return None, None, {}
    told = told if isinstance(told, dict) else {}
    if a.get("tenantId") and not a.get("changeId"):
        own = next((t for t in told.get("tenants") or [] if isinstance(t, dict) and t.get("tenantId") == a["tenantId"]), {})
        told = dict(told, **{k: v for k, v in own.items() if k in ("estimate", "limit")})
    return told.get("estimate"), told.get("limit"), told


@tool("run_scenarios",
      "Run a workflow's scenarios, on a copy rolled back afterwards: nothing is sent and no system is called, every "
      "answer comes from the scenario, and an agent a scenario does not name is a gap that fails it, never asked. Agents "
      "named real are asked on their model, at what they cost, and a run stops at the installation's limit. A run that "
      "should cost money, or whose cost is not known, starts only with `costAgreed: true`, once the user agreed to what "
      "this tool said it should cost. With `changeId`, on what that draft would make live (each workflow it changes "
      "that has scenarios, and a draft of their scenarios waiting beside, run with it); a draft is applied only once "
      "its approved scenarios passed on it. With `workflow`, on what is live now (`tenantId`: on that tenant's own "
      "version). A run goes on in the background: this follows it for up to a minute and then says how far it got; "
      "get_scenario_run follows it on. Show the user the run as it comes: what passed, what did not and how it "
      "differs, which scenarios a person approved, what it cost. Never say a workflow works without such a run. Needs "
      "an access that may propose changes.",
      {"changeId": S, "workflow": dict(S, description="workflow key, to run on what is live"),
       "tenantId": dict(S, description="with workflow: run on that tenant's own version of it"),
       "costAgreed": dict(B, description="the user agreed to what the run should cost, as this tool said it")},
      read_only=False)
def run_scenarios(a):
    if not a.get("changeId") and not a.get("workflow"):
        raise Refused("Say which draft to run the scenarios on (changeId), or which workflow to run them on as it is "
                      "live (workflow).")
    estimate, limit, told = run_estimate(a)
    criteria = criteria_said(told, live=not a.get("changeId"))
    if estimate != 0 and not a.get("costAgreed"):
        held = {"run": "not started: the run " + cost_said(estimate, limit) + ". Tell the user and run it again with "
                       "costAgreed: true once they agree.", "estimate": estimate, "limit": limit}
        if criteria:
            held["criteria"] = criteria
        return held
    if a.get("changeId"):
        answer = call("POST", "/api/changes/%s/scenarios/run" % quote(a["changeId"]), {})
        if not isinstance(answer, dict) or not isinstance(answer.get("workflows"), list):
            return answer
        followed, stopped = follow(answer["workflows"])
        runs = [scenario_run(r) for r in followed]
        if not runs:
            return dict(answer, run=answer.get("said") or "The draft changes no workflow that has scenarios: nothing to run.")
        running = [r for r in runs if r.get("state") == "running"]
        spent = sum(r.get("spent") or 0 for r in runs if isinstance(r.get("spent"), (int, float)))
        if running:
            said = "still running: %d of %d workflows' runs are not done yet; get_scenario_run follows each" % (len(running), len(runs))
        elif all(r.get("passed") for r in runs):
            said = "passed: every workflow the draft changes came out as its scenarios say"
        else:
            said = "did not pass: %s" % "; ".join("%s %s" % (r.get("workflow"), r.get("run")) for r in runs if not r.get("passed"))
        lead = {"run": said, "passed": not running and all(r.get("passed") for r in runs), "spent": spent,
                "estimate": answer.get("estimate", estimate), "changeId": answer.get("changeId") or a["changeId"]}
        if stopped:
            lead["following"] = stopped
        if criteria:
            lead["criteria"] = criteria
        if not running:
            covered, brief = coverage_after(a), data_brief(a)
            lead.update(after_run_said(covered, brief))
            lead.update(reach_after_run(a))
        lead["workflows"] = runs
        if answer.get("said"):
            lead["said"] = answer["said"]
        lead.update({k: v for k, v in answer.items() if k not in lead})
        return lead
    try:
        started = call("POST", "/api/case-types/%s/scenarios/run" % quote(a["workflow"]), {},
                       query={"tenantId": a.get("tenantId")} if a.get("tenantId") else None)
    except Refused as refused:
        if refused.status == 409:
            raise Refused("The scenarios of the workflow “%s” cannot be run now: %s. If it has none, write them first: "
                          "agree with the user what it has to do in which situation, then check_scenarios and "
                          "propose_scenarios. If a run is going on, follow it with get_scenarios." % (a["workflow"], refused),
                          refused.status, refused.answer)
        raise
    followed, stopped = follow([started])
    run = scenario_run(followed[0])
    if isinstance(run, dict):
        if stopped:
            run = dict({"following": stopped}, **run)
        if criteria:
            run["criteria"] = criteria
        if run.get("state") != "running" and not a.get("tenantId"):
            covered, brief = coverage_after(a), data_brief(a)
            run.update(after_run_said(covered, brief))
            run.update(reach_after_run(a))
    return run


def reach_after_run(a):
    """What a run that passed says nothing of: how far agents may move results, where that is not ready."""
    moved = [b for b in reach_brief(a) or [] if b.get("ready") is False]
    return {"scenariosDoNotShow": "How far agents may move a result is not ready, and no scenario shows or settles it: get_reach says "
                                  "why and what to do", "howFarAgentsMoveResults": moved} if moved else {}


def after_run_said(covered, brief):
    """What a run that ended leaves: lines about the data and rules every case keeps it showed broken, said first; what
    stays open all the same; how much is checked; how the data and the rules stand."""
    said = {}
    broken = []
    for d in brief or []:
        if d.get("linesBroken"):
            broken.append("“%s”, about its data: %s" % (d.get("workflow"), ", ".join("“%s”" % n for n in d["linesBroken"])))
        for r in d.get("rulesBroken") or []:
            broken.append("“%s” breaks “%s”: %s" % (d.get("workflow"), r.get("rule"), r.get("why")))
    if broken:
        said["broken"] = "Broken, whatever the scenarios came to: %s. get_data says why and in which scenario." % "; ".join(broken)
    if still_open_said(covered or [], brief):
        said["stillOpen"] = still_open_said(covered or [], brief)
    if covered:
        said["coverage"] = covered
    if brief:
        said["dataAndRules"] = brief
    return said


def coverage_after(a):
    """How much of what the workflow (or each workflow a draft changes) is obliged to have checked is checked once a
    run ended, or None when it cannot be read."""
    try:
        if a.get("changeId"):
            told = call("GET", "/api/changes/%s/scenarios" % quote(a["changeId"]))
            covered = [coverage_said(w["coverage"], w.get("workflowName") or w.get("workflow"))
                       for w in (told or {}).get("workflows") or [] if isinstance(w, dict) and w.get("coverage")]
            return covered or None
        told = call("GET", "/api/case-types/%s/scenarios" % quote(a["workflow"]), query=BRIEF)
    except Refused:
        return None
    return coverage_said(told["coverage"]) if isinstance(told, dict) and told.get("coverage") else None


@tool("get_scenario_run",
      "One run of a workflow's scenarios (its id from run_scenarios or get_scenarios): how far it got (running, done, "
      "stopped), what it is doing just now, when it began and ended, passed or not, what it cost; for each scenario that "
      "did not go as expected so far whether a person approved it, what was said, how it differs from what was expected "
      "and what it cost (`notAsExpected`), and the names of those that did (`wentAsExpected`). Short however many "
      "scenarios there are, so a long run is followed with it. "
      "What happened in one scenario: get_scenario_result. A scenario whose event opened no case ends as "
      "not opened, with why.",
      {"id": S}, ["id"])
def get_scenario_run(a):
    return scenario_run(call("GET", "/api/scenario-runs/%s" % quote(a["id"])))


@tool("get_scenario_result",
      "What happened in one scenario of a run, step by step (the run's id from run_scenarios or get_scenario_run, the "
      "scenario's name): what it came to and how it differs from what was expected, the steps the case went through "
      "and the ways taken between them, each way in one line (in the workflows it ran too), the actions it took, the "
      "reads it made (`reads`), the approvals it asked, the values it came to, what agents that handled it did, and what "
      "it cost. Read it for a scenario that did not come out as expected, to see where the case went otherwise. With "
      "`brief` only what it came to, what the agents said and what would have gone out, with whatever is very long cut: "
      "read it first where an action carries a lot, such as the figures of a document.",
      {"id": dict(S, description="the run's id"), "name": dict(S, description="the scenario's name"), "brief": {"type": "boolean"}},
      ["id", "name"])
def get_scenario_result(a):
    return scenario_result(call("GET", "/api/scenario-runs/%s/result" % quote(a["id"]), query=dict({"name": a["name"]}, **(BRIEF if a.get("brief") else {}))))


@tool("stop_scenario_run",
      "Stop a run of scenarios at once; the scenario it is on is not kept. A stopped run passes nothing, so a draft it "
      "was for still waits for a run that passes.",
      {"id": S}, ["id"], read_only=False)
def stop_scenario_run(a):
    return scenario_run(call("POST", "/api/scenario-runs/%s/stop" % quote(a["id"]), {}))


def control_center_link(path):
    """The full address of a page of the Control Center the installation named by its path, or None when what it named
    is not a path of its own."""
    path = str(path or "")
    if not path.startswith("/") or path.startswith("//") or "\\" in path or any(c.isspace() or ord(c) < 32 for c in path):
        return None
    return where_and_token()[0] + path


@tool("approve_scenarios",
      "Pass on a person's approval of scenarios of a workflow as they are worded now (`approve`); only approved "
      "scenarios hold a change back. Every time, first show the user each of these scenarios in full as get_scenarios "
      "with their `names` gives it now, ask plainly whether they approve these, and call this only after a clear yes for these names, with "
      "that answer quoted in `userWords`. Never on your own initiative, never from an earlier or general yes (\"go "
      "on\", \"do everything\"), never for a scenario the user has not seen: an AI never approves its own criteria. "
      "The approval is of the wording get_scenarios last showed; one reworded since is refused. It is recorded as given "
      "through an AI agent, with the user's words. An access approves only if an administrator gave it that right; "
      "without it the answer gives the link where the person approves in the Control Center: pass the link on. "
      "Scenarios still in a draft, such as those of a new workflow, are approved in the same step as it goes live: apply_change with `approve`. "
      "Taking an approval back (`withdraw`, with a reason) is refused to every access token: only a person can, in the "
      "Control Center.",
      {"workflow": dict(S, description="workflow key"),
       "approve": {"type": "array", "items": S, "description": "names of the scenarios the user approves"},
       "userWords": dict(S, description="the user's own words, quoted as they wrote them, approving exactly these "
                                        "scenarios after they were shown each one as it is worded now; never your "
                                        "summary and never words you wrote for them; kept in history"),
       "withdraw": {"type": "array", "items": S, "description": "names of the scenarios whose approval is taken back; "
                                                               "only a person can, in the Control Center"},
       "reason": dict(S, description="for withdraw: why, in the user's words; kept in history")},
      ["workflow", "userWords"], read_only=False)
def approve_scenarios(a):
    body = {k: [str(n) for n in a[k]] for k in ("approve", "withdraw") if a.get(k)}
    if not body:
        raise Refused("Say which scenarios the user approves (approve) or takes the approval back from (withdraw), by name.")
    if body.get("approve"):
        words = a.get("userWords")
        if not isinstance(words, str) or not words.strip():
            raise Refused("Nothing was approved: approving needs the user's own words (userWords). Show them each of "
                          "these scenarios in full as get_scenarios with their names gives it now, ask whether they approve these, and "
                          "pass on their answer as they wrote it.")
        try:
            each = (call("GET", "/api/case-types/%s/scenarios" % quote(a["workflow"]), query=BRIEF) or {}).get("each") or []
        except Refused as refused:
            if refused.status != 404:
                raise
            raise Refused("Nothing was approved: %s. Scenarios of a workflow that is still a draft are approved in the same step as it goes live: "
                          "show them with get_scenarios (changeId and names), then apply_change with `approve`." % str(refused).rstrip(". "),
                          refused.status, refused.answer)
        digests = {e.get("name"): e.get("digest") for e in each if isinstance(e, dict)}
        unknown = [n for n in body["approve"] if n not in digests]
        if unknown:
            raise Refused("Nothing was approved: the workflow “%s” has no scenario called %s. Read its scenarios with "
                          "get_scenarios; one still in a draft is approved as the draft goes live (apply_change with `approve`)." % (a["workflow"], ", ".join("“%s”" % n for n in unknown)))
        # the wording last shown: the installation then refuses one reworded since
        shown = SHOWN_WORDING.get(a["workflow"], {})
        unseen = [n for n in body["approve"] if not shown.get(n)]
        if unseen:
            raise Refused("Nothing was approved: %s was not read in full here, so the user cannot have seen it as it is worded "
                          "now. Read it with get_scenarios (names), show it to the user, ask, and approve it then."
                          % ", ".join("“%s”" % n for n in unseen))
        seen = {n: shown[n] for n in body["approve"]}
        body["seen"] = {n: digest for n, digest in seen.items() if digest}
        body["userWords"] = words.strip()
    if body.get("withdraw"):
        if not str(a.get("reason") or "").strip():
            raise Refused("Nothing was changed: taking an approval back needs the reason, in the user's words; it is kept "
                          "in history.")
        body["reason"] = str(a["reason"]).strip()
    try:
        return call("POST", "/api/case-types/%s/scenarios/approval" % quote(a["workflow"]), body)
    except Refused as refused:
        if refused.status != 403:
            raise
        withdrawing = bool(body.get("withdraw"))
        who = who_holds("applyDespite" if withdrawing else "approve")
        may = "; %s may" % who if who else ""
        if withdrawing:
            said = ("Nothing was changed: only a person can take an approval back, in the Control Center on the "
                    "workflow's scenarios, never an access token%s." % may)
            if body.get("approve"):
                said += " Nothing was approved either: send the approvals on their own."
        else:
            link = control_center_link(refused.answer.get("approveAt"))
            said = "Nothing was approved: this access may not approve scenarios, so a person does it in the Control Center"
            if link:
                said += (", in one click, at %s%s. Give the user this link. An administrator of the installation may "
                         "instead give this access the right to approve scenarios on a person's word." % (link, may))
            else:
                said += " on the workflow's scenarios%s." % may
        raise Refused("%s The installation said: %s" % (said, refused), refused.status, refused.answer)


@tool("read_api",
      "Read anything else the installation's HTTP API offers (GET only), e.g. /api/knowledge/{place}/entries or "
      "/api/results?days=7. Use the specific tools first.",
      {"path": dict(S, description="starts with /api/")}, ["path"])
def read_api(a):
    path = a["path"]
    if not path.startswith("/api/") or ".." in path:
        raise Refused("path must start with /api/")
    return call("GET", path)


# --- building configurations from the schema ------------------------------------------------------------------
# Workflows, solutions and connections are built as data and checked against the schema (what a configuration may
# say: agentric-os-schema), the installation's own when it is reached, else the copy carried in schema/. Files are
# written only from what passed; the installation checks once more when a draft is proposed.

import build_calculation  # noqa: E402
import build_batch  # noqa: E402
import build_connection  # noqa: E402
import build_data  # noqa: E402
import build_reach  # noqa: E402
import build_rules  # noqa: E402
import build_scenarios  # noqa: E402
import build_solution  # noqa: E402
import build_workflow  # noqa: E402
import drawing  # noqa: E402
import judged_values  # noqa: E402
import reach_said  # noqa: E402
import schema_files  # noqa: E402


def _fetch_schema(name):
    if name == "index.json":
        return call("GET", "/api/schema")
    return call("GET", "/api/schema/file", query={"name": name})


SCHEMA = schema_files.Schema(_fetch_schema)


def schema_said(answer):
    answer["builtOn"] = SCHEMA.where()
    return answer


def write_files(folder, written):
    """Writes files into a folder of this computer; says which it wrote."""
    folder = os.path.abspath(os.path.expanduser(str(folder or "").strip()))
    if not folder or folder == os.path.abspath(os.sep):
        raise Refused("Say which folder to write into: its path on this computer.")
    paths = []
    for name, text in written.items():
        path = os.path.join(folder, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as file:
            file.write(text)
        paths.append(path)
    return paths


@tool("schema",
      "What a configuration may say, as the installation runs it (or as this plugin carries it when no installation "
      "is reached): its version and its files. Give `file` to read one, such as blocks.json, workflow.json, "
      "solution.schema.json, scenarios.schema.json, reach.schema.json, connector.schema.json, connector-contract.json, runner.json. Building tools use it "
      "themselves; read it to understand what can be built.",
      {"file": dict(S, description="a file the schema lists; left out: what the schema holds")})
def schema(a):
    name = a.get("file")
    if not name:
        return schema_said({"schema": SCHEMA.file("index.json")})
    if name == "camel/yaml-dsl.schema.json":
        raise Refused("That is Camel's own schema of its YAML DSL, which check_connection checks routes against; it "
                      "is too large to read whole. Ask for one EIP, language or data format with camel_doc instead.")
    try:
        return schema_said({"file": name, "says": SCHEMA.file(name)})
    except LookupError:
        raise Refused("The schema has no file %s. Its files: schema with no file." % name)


@tool("connection_kinds",
      "Kinds of connection (a channel, a place knowledge is kept, a calendar, ...): a connection that says it is of a "
      "kind (provides:) offers the actions and tells the events every one of that kind does, so workflows written for "
      "the kind work with it. Read before building a connection of a known kind.")
def connection_kinds(a):
    return schema_said({"kinds": SCHEMA.file("connection-kinds.json")})


@tool("connection_contract",
      "What the routes of a connection rely on and keep to: the address of each operation's route, how to refuse, "
      "events pulled and pushed, idempotency, settings, helpers; the Camel version of the connections' program and "
      "the components it carries. Read before writing routes.")
def connection_contract(a):
    return schema_said({"contract": SCHEMA.file("connector-contract.json"), "program": SCHEMA.file("runner.json"),
                        "description": "connector.schema.json (read it with schema) is the format of connector.yaml"})


@tool("camel_components",
      "Apache Camel components for a connection's routes, from Camel's own catalog of the version the connections' "
      "program runs: name, what it is for, how its address is written, and whether the program has it built in or "
      "the platform's image carries it (others are fetched once when the connection first starts).",
      {"search": dict(S, description="words to look for in the name or what it is for")})
def camel_components(a):
    runner = SCHEMA.file("runner.json")
    built, carried = set(runner["builtIn"]), set(runner["carried"]["camel"])
    words = str(a.get("search") or "").lower().split()
    found = []
    for c in SCHEMA.file("camel/index.json")["components"]:
        text = (c["name"] + " " + (c.get("title") or "") + " " + (c.get("description") or "")).lower()
        if all(w in text for w in words):
            found.append(dict(c, has="built in" if c["name"] in built else "carried by the image" if c["name"] in carried else "fetched when first started"))
    return schema_said({"camelVersion": runner["camelVersion"], "components": found})


@tool("camel_doc",
      "One part of Apache Camel as its catalog describes it: a component (its address and every option: which are "
      "required, the values it takes, defaults, which are secrets), an EIP (a step of a route: setHeader, choice, "
      "split, ...), a language (simple, jq, ...) or a data format (jackson, csv, ...). Read it before using that part "
      "in a route.",
      {"kind": {"type": "string", "enum": ["component", "eip", "language", "dataformat"]}, "name": S}, ["kind", "name"])
def camel_doc(a):
    folder = {"component": "components", "eip": "eips", "language": "languages", "dataformat": "dataformats"}[a["kind"]]
    try:
        return schema_said({"camelVersion": SCHEMA.file("runner.json")["camelVersion"],
                            a["kind"]: SCHEMA.file("camel/%s/%s.json" % (folder, a["name"]))})
    except LookupError:
        listed = [c["name"] for c in SCHEMA.file("camel/index.json")[folder]]
        raise Refused("There is no %s “%s” here. The ones there are: %s" % (a["kind"], a["name"], ", ".join(listed)))


CONNECTION_ARGS = {
    "description": {"type": "object", "description": "the connection's description, shaped like connector.yaml "
                                                     "(connector.schema.json)"},
    "routes": {"type": "array", "items": {"type": "object"},
               "description": "its routes, shaped like Camel's YAML DSL: [{route: {id, from: {uri, parameters, "
                              "steps}}}]; left out for a connection whose program comes from elsewhere"},
    "standIn": {"type": "object", "description": "how its system answers, shaped like stand-in.yaml (stand-in.schema.json), "
                                                 "written from the system's documentation with made-up values: what it "
                                                 "answers each operation, the same change twice, a refused sign-in and "
                                                 "each refusal the description names, and how it gives its events: three "
                                                 "ordinary ones and batch, how it hands out many at once. For a system that "
                                                 "calls the connection batch is written from the examples; for one that is "
                                                 "asked, say in batch from which place it gives them (from: {query, first or "
                                                 "after}) and how many (limit), and the rest is written"},
}


def with_batches(a):
    """What was given with each source's batch written where it can be, and what was written, to say in the answer."""
    stand_in, written = build_batch.with_batches(SCHEMA, a.get("standIn"))
    return (dict(a, standIn=stand_in), {"batchWritten": written}) if written else (a, {})


@tool("check_connection",
      "Check a connection before anything is written or proposed: its description against the schema and against "
      "itself (what is promised, read back, cancelled), its routes against Camel's YAML DSL and catalog (every "
      "address and option), and both against the contract with the platform (a route for every operation, settings "
      "named and never written in, refusals, events, no code), and its stand-in (stand-in.yaml) against its schema and "
      "the description. Says each problem with where it is; `canBeProposed` is true when nothing stops it, which does not "
      "make it ready: it has not been tried yet. `contractSet` says, "
      "without running anything, which situations the connections' program will run on it against a stand-in of the "
      "system (refusing, finding nothing, not answering, an answer that cannot be read, a refused sign-in, a command "
      "repeated, each named refusal, many events at once, going on after a restart) and which stay unchecked until the "
      "stand-in says what they need. A connection that tells of events fails without `batch` in its stand-in: it is "
      "written where the examples say enough (`batchWritten`, to hold against the system's documentation), and `left` "
      "says what is missing where they do not. `standInCheck` "
      "passes on how the installation's own check came out when it has the connection (its files as they are now, or "
      "a draft's with `changeId`): what failed first, operation by operation in words, with what came back and what to "
      "do, then what could not be tried, and `forTheRoutes`, what to change in the routes in the names they are written "
      "with, for whoever writes them (not for the user).",
      dict(CONNECTION_ARGS, changeId=dict(S, description="a draft of the connection, to read its check instead of that of "
                                                         "the files it has now")), ["description"])
def check_connection(a):
    a, more = with_batches(a)
    report = build_connection.check(SCHEMA, a["description"], a.get("routes"), a.get("standIn"))
    name = a["description"].get("connector") if isinstance(a["description"], dict) else None
    if name or a.get("changeId"):
        more["standInCheck"] = installation_stand_in_check(name, a.get("changeId"))
    return schema_said(report.answer(contractSet=build_connection.contract_set(SCHEMA, a["description"], a.get("standIn"))
                                     if isinstance(a["description"], dict) else None, **more))


def installation_stand_in_check(name, change_id=None):
    """How the installation's check of a connection's files against a stand-in of its system came out, in words; what
    stands in the way when it cannot be read."""
    if not name and change_id:
        try:
            name = (call("GET", "/api/changes/%s" % quote(change_id)) or {}).get("target")
        except Refused as refused:
            return {"said": "The installation's check against a stand-in could not be read: %s" % refused}
    try:
        view = call("GET", "/api/connectors/%s/stand-in-check" % quote(name), query={"change": change_id})
    except Refused as refused:
        if not change_id and refused.status == 404:
            return {"said": "The installation does not have this connection yet: it checks its files against a "
                            "stand-in of its system once they are proposed."}
        return {"said": "The installation's check against a stand-in could not be read: %s" % refused}
    return stand_in_check_said(view)


@tool("write_connection",
      "Write a connection's files into a folder of this computer, connector.yaml, routes/<name>.camel.yaml and, when "
      "given, stand-in.yaml, once check_connection finds nothing that stops it. Nothing is written while it has problems.",
      dict(CONNECTION_ARGS, folder=dict(S, description="the folder of the connection on this computer")),
      ["folder", "description"], read_only=False)
def write_connection(a):
    a, more = with_batches(a)
    report = build_connection.check(SCHEMA, a["description"], a.get("routes"), a.get("standIn"))
    if report.problems:
        return schema_said(report.answer(written=[], said="Nothing was written: fix the problems first."))
    written = write_files(a["folder"], build_connection.files(a["description"], a.get("routes"), a.get("standIn")))
    return schema_said(report.answer(written=written, **more))


@tool("propose_connection",
      "Propose a new or changed connection to the installation as a draft, once check_connection finds nothing that "
      "stops it: the installation checks it again, and a person applies it under Changes. Keeping its files starts "
      "nothing; a person starts its program on the connection's page and enters its settings there. The draft carries "
      "the stand-in when one is given and otherwise keeps the one the connection has; the installation checks the "
      "files against it, and `standInCheck` says how far that has got. A change whose check failed is held back.",
      dict(CONNECTION_ARGS, note=dict(S, description="why, in words the person who applies it will read"),
           removeStandIn=dict(B, description="only when the user asks for it: take away the stand-in the connection "
                                             "has, so that only how it fails is checked")),
      ["description", "note"], read_only=False)
def propose_connection(a):
    a, wrote = with_batches(a)
    report = build_connection.check(SCHEMA, a["description"], a.get("routes"), a.get("standIn"))
    if report.problems:
        return schema_said(report.answer(said="Not proposed: fix the problems first."))
    if a.get("removeStandIn") and a.get("standIn") is not None:
        return schema_said(report.answer(said="Not proposed: give a stand-in or take the one it has away, not both."))
    written = build_connection.files(a["description"], a.get("routes"), a.get("standIn"))
    routes = next((text for name, text in written.items() if name.startswith("routes/")), None)
    looked = call("POST", "/api/connectors/check-file", {"file": written["connector.yaml"], "routes": routes})
    payload = {"file": written["connector.yaml"]}
    if routes is not None:
        payload["routes"] = routes
    more = dict(wrote)
    if "stand-in.yaml" in written:
        payload["standIn"] = written["stand-in.yaml"]
    elif a.get("removeStandIn"):
        payload["standIn"] = ""
        more["standIn"] = "The draft takes away the stand-in the connection has: only how it fails will be checked."
    else:
        more["standIn"] = "The draft keeps the stand-in the connection has, if it has one."
    draft = change(call("POST", "/api/changes", {"kind": "connection", "target": a["description"]["connector"],
                                                 "payload": payload, "note": a["note"]}))
    if isinstance(draft, dict) and draft.get("id") and routes is not None:
        more["standInCheck"] = installation_stand_in_check(a["description"]["connector"], draft["id"])
    return schema_said(report.answer(installationSays=looked, draft=draft, **more))


def claims_of(agent):
    """The values an agent's profile gives as claims, or None when it gives none."""
    claims = agent.get("claims")
    if not isinstance(claims, dict):
        return None
    return [str(v) for v in claims.get("values") or []]


def commands_of(agent):
    """The actions an agent may take by itself, as connection.operation."""
    return {"%s.%s" % (c.get("connector"), c.get("operation")) if isinstance(c, dict) else str(c) for c in agent.get("commands") or []}


def read_here(what, key):
    """A table of rules, a calculation's lines, a text or a workflow's drawing as the installation has it, for following
    what a workflow does beside its own steps; None when it has none or it cannot be read."""
    try:
        if what == "rules":
            return drawing.tables_in(call("GET", "/api/decisions/%s" % quote(key))["dmnXml"]).get(key)
        if what == "calculation":
            return call("GET", "/api/calculation-sheets/%s" % quote(key))["lines"]
        if what == "text":
            return call("GET", "/api/texts/%s" % quote(key))["text"]
        return drawing.Model(call("GET", "/api/case-types/%s/definition" % quote(key))["bpmnXml"])
    except (Refused, KeyError, TypeError, AttributeError, ElementTree.ParseError):
        return None


def named_here(known):
    """Which lists a check had to hold names against, without what it only looks things up in."""
    return sorted(set(known) - {"world", "read", "takes", "reach"})


def known_here(solution=None, folder=None, connections=None):
    """What a workflow or a solution may name: what the installation has, when it is reached, and what the solution
    being built brings. A list the installation could not give is left out, so it is not checked against."""
    known = {}
    try:
        connectors = call("GET", "/api/connectors")
        known["connections"] = {c["name"]: {o.get("name"): o.get("kind", "command") for o in (c.get("manifest") or {}).get("operations") or []}
                                for c in connectors}
        known["refuses"] = {c["name"]: build_connection.refusals(c.get("manifest") or {}) for c in connectors}
        known["operations"] = {c["name"]: build_connection.operations(c.get("manifest") or {}) for c in connectors}
        for c in connectors:
            for source in (c.get("manifest") or {}).get("eventSources") or []:
                if source.get("operation"):
                    known["connections"][c["name"]].setdefault(source["operation"], "read")
        agents = call("GET", "/api/agents")
        known["agents"] = {a["key"] for a in agents}
        known["claims"] = {a["key"]: claims_of(a) for a in agents}
        known["takes"] = {a["key"]: commands_of(a) for a in agents}
        known["texts"] = {t["key"] for t in call("GET", "/api/texts")}
        known["rules"] = {d["key"] for d in call("GET", "/api/decisions")}
        known["calculations"] = {c["key"] for c in call("GET", "/api/calculation-sheets")}
        known["read"] = read_here
    except Refused:
        known = {}
    try:
        workflows = [w for w in call("GET", "/api/case-types") if w.get("key")]
        # a step runs the version everybody has (a tenant's own is taken in its place only when the case runs)
        known["workflows"] = {w["key"] for w in workflows if not w.get("tenantId")}
        known["processes"] = {w["key"]: w.get("processKey") or w["key"] for w in workflows if not w.get("tenantId")}
    except Refused:
        pass
    for description in connections or []:
        if isinstance(description, dict) and description.get("connector"):
            offered = {o.get("name"): o.get("kind", "command") for o in description.get("operations") or [] if isinstance(o, dict)}
            known.setdefault("connections", {})[description["connector"]] = offered
            known.setdefault("refuses", {})[description["connector"]] = build_connection.refusals(description)
            known.setdefault("operations", {})[description["connector"]] = build_connection.operations(description)
    if isinstance(solution, dict):
        case_types = [c for c in solution.get("caseTypes") or [] if isinstance(c, dict) and c.get("key")]
        if known.get("workflows") is not None:
            known["workflows"] |= {c["key"] for c in case_types}
        known.setdefault("processes", {}).update({c["key"]: c.get("processKey") or c["key"] for c in case_types})
        if folder:
            known["calls"] = build_solution.solution_calls(folder, solution)
        for name, items in (("agents", "agents"), ("texts", "texts"), ("calculations", "calculations")):
            if solution.get(items):
                known[name] = set(known.get(name) or set()) | {i.get("key") for i in solution[items] if isinstance(i, dict)}
        if solution.get("agents"):
            known.setdefault("claims", {}).update({i.get("key"): claims_of(i) for i in solution["agents"] if isinstance(i, dict)})
            known.setdefault("takes", {}).update({i.get("key"): commands_of(i) for i in solution["agents"] if isinstance(i, dict)})
        if folder and solution.get("decisions"):
            rules = set(known.get("rules") or set())
            for name in solution["decisions"]:
                path = os.path.join(os.path.abspath(os.path.expanduser(folder)), *str(name).split("/"))
                if os.path.isfile(path):
                    try:
                        rules.update(build_solution.decisions_in(path))
                    except Exception:
                        pass
            known["rules"] = rules
        known["world"] = build_solution.world_of(folder, solution, known, known.get("read"))
    return known


PLAN = {"type": "object", "description": "the workflow as a plan: {key, name, about, start, byHandMinutes, byHandRole, "
        "given, steps: [...]}; given, for a workflow other workflows run: the names of the values it is handed (the "
        "running step's give), which its steps may read from the start; a step is a block {id, name, block, fields, next, onError: {CODE: step}, timer: {after | at, to}}, "
        "a choice {id, name, choose: [{when: \"${...}\", to}, {otherwise: true, to}]}, values worked out {id, name, set: "
        "{name: \"${...}\"}, next}, a person's approval {id, name, approval: true, next}, another published workflow run "
        "inside the same case {id, name, run: its key or \"${decision.method}\", give: {its name for a value: a value here "
        "by its name or \"${...}\"}, takeBack: {name here: its name there}, next, onError, timer}, or an end {id, end: "
        "true}; any step but run may say byHandMinutes, byHandRole, brings. onError UNAVAILABLE is for a system that did not "
        "answer, where nothing was done; NOT_VERIFIED for an action that may have been done; * catches any error but "
        "UNAVAILABLE. A step that takes a fixed value where one is missing may say so only on the person's own words: "
        "meantToReplace: [{from: the step that gives the value, value, with, why}]"}
BUILDING_CONTEXT = {
    "solution": {"type": "object", "description": "the solution the workflow belongs to, shaped like solution.yaml: "
                                                  "its agents, texts, calculations and rules count as there"},
    "folder": dict(S, description="the solution's folder on this computer, where its rules (DMN files) are"),
    "connections": {"type": "array", "items": {"type": "object"},
                    "description": "descriptions of connections being built alongside, shaped like connector.yaml"},
}


@tool("workflow_parts",
      "What a workflow is built from: the blocks (what each does, its fields, which are required, how it can end) and "
      "what else a workflow may contain (choices, values worked out, approvals, timers, the values a case starts with, "
      "how values are named, the helpers of expressions, what the work is worth). Read before making a plan.")
def workflow_parts(a):
    return schema_said({"blocks": SCHEMA.file("blocks.json"), "workflow": SCHEMA.file("workflow.json")})


@tool("check_workflow_plan",
      "Check a workflow made as a plan of blocks, before it is written or proposed: every block and field, every way "
      "(nothing leads nowhere, every step comes to an end), every error caught one the step can end with, every value "
      "used worked out before on every way to it, and every connection, operation, agent, text, table of rules and "
      "calculation named one the installation or the solution has. It also follows what the workflow would do without a "
      "word: a fixed value that takes the place of a missing one, however it is written, is a problem until it is treated "
      "honestly (`waysOut`) or the person says it is meant (`ifMeant`: ask them, never write their reason); a system that "
      "does not answer, taken for one that did nothing, is listed under `left`. Says each problem with where it is. "
      "`canBeProposed` is never the same as ready: `left` is what is still open, each with what to do, and `notSeenHere` "
      "what cannot be seen before it runs.",
      dict(BUILDING_CONTEXT, plan=PLAN), ["plan"])
def check_workflow_plan(a):
    known = known_here(a.get("solution"), a.get("folder"), a.get("connections"))
    known.update(reach_named(a["plan"]))
    report = build_workflow.check(SCHEMA, a["plan"], known)
    more = {"checkedNames": named_here(known), "notSeenHere": build_workflow.NOT_SEEN_HERE}
    if not report.problems and known:
        # the installation reads the drawing too: what refuses publishing it and its questions about how it is drawn
        try:
            looked = checked_said(call("POST", "/api/case-types/validate", {
                "processKey": a["plan"]["key"], "bpmnXml": build_workflow.bpmn(SCHEMA, a["plan"])}))
            more["installationSays"] = looked
            if isinstance(looked, dict) and looked.get("canBePublished") is False:
                more["canBeProposed"] = False
        except Refused as refused:
            more["installationSays"] = "The installation could not read the drawing: %s" % refused
    answer = report.answer(**more)
    return schema_said(answer)


@tool("write_workflow",
      "Write a workflow made as a plan into a solution's folder of this computer, as workflows/<key>.bpmn20.xml, once "
      "check_workflow_plan finds nothing that stops it. The BPMN is written from the plan; nothing is written while "
      "the plan has problems. Gives the processKey and the file for solution.yaml.",
      dict(BUILDING_CONTEXT, plan=PLAN, folder=dict(S, description="the solution's folder on this computer")),
      ["plan", "folder"], read_only=False)
def write_workflow(a):
    known = known_here(a.get("solution"), a.get("folder"), a.get("connections"))
    known.update(reach_named(a["plan"]))
    report = build_workflow.check(SCHEMA, a["plan"], known)
    if report.problems:
        return schema_said(report.answer(written=[], said="Nothing was written: fix the problems first."))
    solution = (a.get("solution") or {}).get("solution")
    name = "workflows/%s.bpmn20.xml" % a["plan"]["key"]
    written = write_files(a["folder"], {name: build_workflow.bpmn(SCHEMA, a["plan"], solution)})
    return schema_said(report.answer(written=written, forSolutionYaml={"key": a["plan"]["key"], "name": a["plan"]["name"],
                                                                     "process": name, "processKey": a["plan"]["key"]}))


@tool("propose_workflow",
      "Propose a workflow made as a plan to the installation as a draft, once check_workflow_plan finds nothing that "
      "stops it. A new workflow comes in Test run (it records what it would do and sends nothing) and going Live is its "
      "own later change; a workflow the installation has keeps Test run or Live, and the events that open its cases "
      "unless startOn is given. The installation checks it again; a person applies it under Changes. A workflow of a "
      "new solution, whose agents, texts or rules are new too, goes with propose_solution. The answer says how many "
      "situations the workflow is obliged to have checked are not checked by approved scenarios (`notReady`): until "
      "they are, it is not ready; offer the user to write scenarios for them.",
      dict(plan=PLAN, note=dict(S, description="why, in words the person who applies it will read"),
           startOn={"type": "array", "items": S, "description": "the types of event that open a case of it; left out, a workflow the installation has keeps its own"},
           startWhen=dict(S, description="an expression an event must also meet"),
           policy=dict(S, description="the table of rules that judges its commands"),
           tags={"type": "array", "items": S}),
      ["plan", "note"], read_only=False)
def propose_workflow(a):
    known = known_here()
    known.update(reach_named(a["plan"]))
    report = build_workflow.check(SCHEMA, a["plan"], known)
    if report.problems:
        return schema_said(report.answer(said="Not proposed: fix the problems first."))
    xml = build_workflow.bpmn(SCHEMA, a["plan"])
    looked = checked_said(call("POST", "/api/case-types/validate", {"processKey": a["plan"]["key"], "bpmnXml": xml}))
    if isinstance(looked, dict) and looked.get("canBePublished") is False:
        return schema_said(report.answer(canBeProposed=False, installationSays=looked,
                                         said="Not proposed: the installation refuses publishing it. Change the drawing."))
    payload = {"name": a["plan"]["name"], "processKey": a["plan"]["key"], "bpmnXml": xml}
    # a new workflow starts in Test run with the events it is given; one the installation has keeps Test run or Live,
    # and the events that open its cases, as they are unless they are given
    # only the version everybody has counts: a draft without a tenant changes that one, not a tenant's own
    try:
        here = any(w.get("key") == a["plan"]["key"] and not w.get("tenantId") for w in call("GET", "/api/case-types"))
    except Refused as refused:
        # guessing "new" here would turn a live workflow to Test run and take away the events that open its cases
        raise Refused("Nothing was proposed: the installation's workflows could not be read, so it is not known whether "
                      "“%s” is new or one it already runs. Try again in a moment. (%s)" % (a["plan"]["key"], refused))
    if not here:
        payload["shadow"] = True
    if a.get("startOn") is not None or not here:
        payload["startOn"] = a.get("startOn") or []
    for said, key in (("startWhen", "startWhen"), ("policy", "policyDecisionKey"), ("tags", "tags")):
        if a.get(said):
            payload[key] = a[said]
    draft = with_obligations(change(call("POST", "/api/changes", {"kind": "workflow", "target": a["plan"]["key"],
                                                                 "payload": payload, "note": a["note"]})))
    answer = report.answer(installationSays=looked, draft=draft, notSeenHere=build_workflow.NOT_SEEN_HERE)
    if isinstance(draft, dict) and draft.get("notReady"):
        answer = dict({"notReady": draft["notReady"]}, **answer)
    answer["left"] = report.left + [
        {"where": "the workflow %s" % a["plan"]["key"],
         "what": "How the real systems answer and what the agents decide on real cases shows only in a live run",
         "toDo": "once applied in Test run, look at real cases with the user before it goes Live"}]
    return schema_said(answer)


RULES_PLAN = {"type": "object", "description": "the table as a plan: {key, name, about, noRowFits, policy: true when it "
              "judges a workflow's commands, inputs: [{label, looksAt, type, about}], outputs: [{name, label, type}], rows: "
              "[{when: [one cell per input: a value, null for any, or {compare: \"> 100\"}], then: [one value per output], why}]}"}


@tool("check_rules",
      "Check a table of rules made as a plan (what a decide step asks, or the policy that judges a workflow's commands) "
      "the way the engine will read it: every column looks at a named value, every row has a cell per column and a "
      "value per output, every cell is one the engine can read, a policy answers AUTO, NEEDS_APPROVAL or DENY.",
      {"plan": RULES_PLAN}, ["plan"])
def check_rules(a):
    return schema_said(build_rules.check(SCHEMA, a["plan"]).answer(howRulesAreRead=SCHEMA.file("rules.json")))


@tool("write_rules",
      "Write a table of rules made as a plan into a solution's folder as rules/<key>.dmn, once check_rules finds "
      "nothing that stops it. Gives the file to list under decisions in solution.yaml.",
      {"plan": RULES_PLAN, "folder": dict(S, description="the solution's folder on this computer"),
       "solution": dict(S, description="the solution's name")}, ["plan", "folder"], read_only=False)
def write_rules(a):
    report = build_rules.check(SCHEMA, a["plan"])
    if report.problems:
        return schema_said(report.answer(written=[], said="Nothing was written: fix the problems first."))
    name = "rules/%s.dmn" % a["plan"]["key"]
    written = write_files(a["folder"], {name: build_rules.dmn(a["plan"], a.get("solution"))})
    return schema_said(report.answer(written=written, forSolutionYaml={"decisions": [name]}))


@tool("propose_rules",
      "Propose a new or changed table of rules made as a plan to the installation as a draft, once check_rules finds "
      "nothing that stops it. Changing a table changes every workflow that asks it: list_rules says who asks it.",
      {"plan": RULES_PLAN, "note": dict(S, description="why, in words the person who applies it will read")},
      ["plan", "note"], read_only=False)
def propose_rules(a):
    report = build_rules.check(SCHEMA, a["plan"])
    if report.problems:
        return schema_said(report.answer(said="Not proposed: fix the problems first."))
    draft = change(call("POST", "/api/changes", {"kind": "rules", "target": a["plan"]["key"],
                                                 "payload": {"dmnXml": build_rules.dmn(a["plan"])}, "note": a["note"]}))
    # a table may be what holds a value an agent judges
    if isinstance(draft, dict) and draft.get("status") == "DRAFT" and draft.get("id"):
        draft = with_reach(draft)
    return schema_said(report.answer(draft=draft))


CALCULATION = {"type": "object", "description": "the calculation shaped like calculation.schema.json: {name, description, "
               "workbook, columns: [{key, name, group, cell}], lines: [{key, name, given, type (money, share, times, "
               "number, or text for a given line of words such as a name, a country or a ticker), formula, cell, note, "
               "example, columns, groups, check, assumption, judged: for a given number, true when whoever gives it judges it (an estimate, a "
               "rate an agent proposes), false when it is read somewhere; in a workbook a number the business keeps there is an assumption}]}"}


@tool("check_calculation",
      "Check a calculation made line by line before it is written or proposed, as the installation will: every line "
      "named once and by a name people know, a line of words (type text) given by the step with one value and neither "
      "a check nor an assumption, a value per column only where there are columns, every line of a calculation worked "
      "out by an Excel model at its cell. Lists the given numbers nobody said are judged or read: ask the user which an agent "
      "judges and mark them, never guess; one not marked is taken as read, and how far it moves the result is held against nothing. Formulas are worked out by the installation: try_calculation.",
      {"calculation": CALCULATION}, ["calculation"])
def check_calculation(a):
    return schema_said(build_calculation.check(SCHEMA, a["calculation"]).answer())


@tool("write_calculation",
      "Write a calculation into a solution's folder as calculations/<key>.yaml, once check_calculation finds nothing "
      "that stops it. Gives the entry to list under calculations in solution.yaml. It is proposed with propose_change "
      "(kind calculation, the calculation as payload).",
      {"key": dict(S, description="the calculation's key, the name workflows work it out by"), "calculation": CALCULATION,
       "folder": dict(S, description="the solution's folder on this computer")}, ["key", "calculation", "folder"],
      read_only=False)
def write_calculation(a):
    report = build_calculation.check(SCHEMA, a["calculation"])
    if not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", str(a.get("key") or "")):
        report.problem("key", "The calculation needs a key of letters and digits starting with a letter, such as valuation")
    if report.problems:
        return schema_said(report.answer(written=[], said="Nothing was written: fix the problems first."))
    name = "calculations/%s.yaml" % a["key"]
    written = write_files(a["folder"], {name: build_calculation.calculation_yaml(a["calculation"])})
    entry = {"key": a["key"], "file": name}
    if a["calculation"].get("name"):
        entry["name"] = a["calculation"]["name"]
    return schema_said(report.answer(written=written, forSolutionYaml={"calculations": [entry]}))


SCENARIOS = {"type": "object", "description": "the workflow's scenarios shaped like scenarios.schema.json: {scenarios: "
             "[{name, about, situation: {event: {type, subjectType, subjectId, tenantId, payload}, later: [event], given: "
             "{values a step that runs it would hand it}, files: [file] the case has from its start (event.files)}, world: {files: "
             "[file] how files given on the way are read, by name, settings: {key: text, number or yes/no} the installation's "
             "details for this run only, connections: [{operation: connection.operation, when, "
             "afterAction, answer | refused: {status, message}}], agents: {key: {real: true} | {decides: {outcome, summary, "
             "reply, commands, claimed} or a list} for an agent a step asks | {moves: [{reads, why, and one of action, write, "
             "wait, ask, remember, plan, done, handOver}]} for one that handles the case | {checks: {accepts, remarks, reads} "
             "or a list} for its checker}, every agent the workflow asks named, people: {approvals: {operation: approve | "
             "decline | {approve: {changes: {name: value}, reason}}}, answers: [text or {takesOver: true}], takesOver: "
             "true}}, expect: {opens (false: no case opens, and only neverDone, mostCost and covers besides), ends: done | person | "
             "waiting | failed, outcome, actionsDone: [{operation, "
             "arguments}], inOrder, neverDone, approvalsAsked, neverAsked: [operation or any], readsDone: [{operation, "
             "arguments, times}], values, mostCost (dollars), covers: [ids of situations it is meant to check, from "
             "get_obligations]}}]}; a file: {name, contentType, and at most one of pages: [text "
             "of each page] (with unreadPages: [page numbers] for one read in part), failed: why reading it failed, "
             "neverRead: true}; with none of them it is kept as it is, not read"}
SCENARIOS_FILE = dict(S, description="instead of `scenarios`: the path on this computer of a JSON file holding them, "
                                     "{scenarios: [...]} as `scenarios` would be; for a large set")


def scenarios_given(a):
    """The arguments with the scenarios, given in them or read from the file they name."""
    a = read_in(a, "scenarios", "scenariosFile", "the scenarios")
    if isinstance(a.get("scenarios"), list):
        a = dict(a, scenarios={"scenarios": a["scenarios"]})
    if not isinstance(a.get("scenarios"), dict):
        raise Refused("Give the scenarios: in `scenarios`, or as the path of a JSON file holding them in `scenariosFile`.")
    return a


def scenarios_known(a):
    known = known_here(a.get("solution"), a.get("folder"), a.get("connections"))
    known = {k: known[k] for k in ("connections", "agents", "refuses") if k in known}
    try:
        # the installation's details, and those the solution being built brings; left out when it cannot say
        details = {s.get("key") for s in call("GET", "/api/settings") if isinstance(s, dict) and s.get("key")}
        solution = a.get("solution") if isinstance(a.get("solution"), dict) else {}
        details |= {s.get("key") for s in solution.get("settings") or [] if isinstance(s, dict) and s.get("key")}
        known["settings"] = details
    except Refused:
        pass
    try:
        # the situations the workflow is obliged to have checked, to check what the scenarios mean to cover against
        if a.get("changeId"):
            told = call("GET", "/api/changes/%s/obligations" % quote(a["changeId"]))
            workflows = [w for w in (told or {}).get("workflows") or [] if isinstance(w, dict)]
        elif a.get("workflow"):
            workflows = [call("GET", "/api/case-types/%s/obligations" % quote(a["workflow"]))]
        else:
            workflows = []
        ids = {o.get("id") for w in workflows if isinstance(w, dict) for o in w.get("obligations") or []
               if isinstance(o, dict) and o.get("id")}
        if ids:
            known["obligations"] = ids
    except Refused:
        pass
    return known


@tool("check_scenarios",
      "Check a workflow's scenarios before they are written or proposed: against the schema, every scenario with a name "
      "of its own and at least one thing the case has to come to besides its cost, no operation that both answers and "
      "refuses, nothing that has to be done and must never be done, every agent the workflow asks named in every "
      "scenario (give its `plan`: an agent a scenario does not name is a gap and fails it, it is never asked), and "
      "every connection, operation and agent named one the installation "
      "or the solution has, and, given the workflow (or a draft of it), every situation named under expect.covers one "
      "it is obliged to have checked. Write scenarios from the acceptance criteria the user confirmed, one or more per "
      "row, and aim them at what get_obligations says is not checked.",
      dict(BUILDING_CONTEXT, scenarios=SCENARIOS, plan=dict(PLAN, description="the workflow's plan, to check that "
                                                                         "every agent it asks is named"),
           workflow=dict(S, description="the workflow's key, to check expect.covers against what it is obliged to "
                                        "have checked as it is live"),
           changeId=dict(S, description="a draft of the workflow, to check expect.covers against what it would be "
                                        "obliged to have checked"), scenariosFile=SCENARIOS_FILE))
def check_scenarios(a):
    a = scenarios_given(a)
    known = scenarios_known(a)
    return schema_said(build_scenarios.check(SCHEMA, a["scenarios"], known, a.get("plan")).answer(checkedNames=sorted(known)))


@tool("write_scenarios",
      "Write a workflow's scenarios into a solution's folder as scenarios/<workflow key>.json, once check_scenarios "
      "finds nothing that stops them. Gives what to put under the workflow's entry in solution.yaml (scenarios); "
      "propose_solution then proposes them with the workflow.",
      dict(BUILDING_CONTEXT, scenarios=SCENARIOS, workflow=dict(S, description="the workflow's key"),
           plan=dict(PLAN, description="the workflow's plan, to check that every agent it asks is named"),
           folder=dict(S, description="the solution's folder on this computer"), scenariosFile=SCENARIOS_FILE),
      ["workflow", "folder"], read_only=False)
def write_scenarios(a):
    a = scenarios_given(a)
    report = build_scenarios.check(SCHEMA, a["scenarios"], scenarios_known(a), a.get("plan"))
    if not re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", str(a.get("workflow") or "")):
        report.problem("workflow", "Say the workflow's key, such as orderPaid: the scenarios are kept under it")
    if report.problems:
        return schema_said(report.answer(written=[], said="Nothing was written: fix the problems first."))
    name = "scenarios/%s.json" % a["workflow"]
    written = write_files(a["folder"], {name: build_scenarios.scenarios_json(a["scenarios"])})
    return schema_said(report.answer(written=written, forSolutionYaml={"caseTypes": [{"key": a["workflow"], "scenarios": name}]}))


@tool("propose_scenarios",
      "Propose a workflow's new or changed scenarios to the installation as a draft, once check_scenarios finds nothing "
      "that stops them. Scenarios the user confirmed are never changed to make a run pass: changing what a workflow has "
      "to do is its own draft, proposed only on the user's word, with the reason in the note. To take a workflow's "
      "scenarios away: propose_change kind workflow-scenarios with remove.",
      {"workflow": dict(S, description="the workflow's key"), "scenarios": SCENARIOS,
       "plan": dict(PLAN, description="the workflow's plan, to check that every agent it asks is named"),
       "note": dict(S, description="why, in words the person who applies it will read"),
       "tenantId": S, "scenariosFile": SCENARIOS_FILE},
      ["workflow", "note"], read_only=False)
def propose_scenarios(a):
    a = scenarios_given(a)
    report = build_scenarios.check(SCHEMA, a["scenarios"], scenarios_known({"workflow": a.get("workflow")}), a.get("plan"))
    if report.problems:
        return schema_said(report.answer(said="Not proposed: fix the problems first."))
    body = {"kind": "workflow-scenarios", "target": a["workflow"],
            "payload": build_scenarios.scenarios_of(a["scenarios"]), "note": a["note"]}
    if a.get("tenantId"):
        body["tenantId"] = a["tenantId"]
    return schema_said(report.answer(draft=change(call("POST", "/api/changes", body)),
                                     next="run_scenarios with the draft's id shows how the workflow does on them"))


SOLUTION_ARGS = {
    "folder": dict(S, description="the solution's folder on this computer: solution.yaml goes there, the files it names are there"),
    "solution": {"type": "object", "description": "the solution shaped like solution.yaml (solution.schema.json)"},
    "connections": BUILDING_CONTEXT["connections"],
}


@tool("check_solution",
      "Check a whole solution in its folder the way the installation will install it: solution.yaml against the "
      "schema, every file it names there, each workflow's process the key it says, every agent, text, table of rules, "
      "calculation and connection's operation that a workflow or an agent names one the solution or the installation "
      "has, reads given to agents as tools and commands as commands, and each workflow's scenarios file "
      "(caseTypes[].scenarios) there. Follows what each workflow would do without a word, through the workflows it runs, as "
      "check_workflow_plan does. Names the numbers an agent gives a calculation that nobody said are judged or read, and holds the "
      "lines about how far agents may move results (caseTypes[].reach) against the steps. Never says the solution is ready: `said` is how it stands and `left` everything still "
      "open, each with what to do; tell the user all of it.", SOLUTION_ARGS, ["folder", "solution"])
def check_solution(a):
    known = known_here(None, None, a.get("connections"))
    extra = {"checkedAgainst": named_here(known), "notSeenHere": build_workflow.NOT_SEEN_HERE}
    if isinstance(a.get("solution"), dict) and a["solution"].get("caseTypes"):
        extra["obligations"] = ("What each workflow is obliged to have checked by its scenarios is worked out by the "
                                "installation, from what is proposed: once the solution is proposed, get_obligations "
                                "with each workflow's draft (changeId) lists the situations its scenarios do not check "
                                "yet. Write scenarios for them then.")
    return schema_said(solution_stands(build_solution.check(SCHEMA, a["folder"], a["solution"], known), a["solution"],
                                       a.get("connections"), **extra))


def solution_stands(report, solution, connections=None, **more):
    """What a check of a solution found, with how it stands said first and everything still left, each with what to do:
    never that it is ready, which nothing here can tell."""
    left = list(report.left)
    if isinstance(solution, dict) and not report.problems:
        left += build_solution.what_is_left(solution, connections)
    answer = report.answer(**more)
    answer.pop("left", None)
    lead = {"said": build_solution.standing_said(report, len(left)), "canBeProposed": answer.pop("canBeProposed"),
            "problems": answer.pop("problems")}
    if left:
        lead["left"] = left
    return dict(lead, **answer)


@tool("write_solution",
      "Write solution.yaml into the solution's folder once check_solution finds nothing that stops it. A workflow's "
      "scenarios are named under its entry (scenarios: scenarios/<key>.json, written by write_scenarios).",
      SOLUTION_ARGS, ["folder", "solution"], read_only=False)
def write_solution(a):
    known = known_here(None, None, a.get("connections"))
    report = build_solution.check(SCHEMA, a["folder"], a["solution"], known)
    if report.problems:
        return schema_said(report.answer(written=[], said="Nothing was written: fix the problems first."))
    return schema_said(solution_stands(report, a["solution"], a.get("connections"), written=write_files(
        a["folder"], {"solution.yaml": build_solution.solution_yaml(a["solution"])})))


@tool("propose_solution",
      "Propose a whole solution from its folder to the installation, as drafts a person applies under Changes: its "
      "connections, tables of rules, texts, agents and workflows (a new workflow in Test run, one the installation has "
      "stays in Test run or Live as it is), in the order they are to be applied, once check_solution and "
      "check_connection find nothing that stops it. A part the installation has exactly so already gets no draft and "
      "is listed under unchanged. A workflow's scenarios in JSON (write_scenarios) are proposed right after it; scenarios "
      "in YAML are not read here: propose them with propose_scenarios. What it says of a workflow's data and of how far agents may "
      "move its results (data, reach) is proposed too, not confirmed: only a person confirms it. Calculations are proposed with propose_change "
      "(kind calculation). The answer says how many situations each workflow is obliged to have checked are not "
      "checked by approved scenarios (`notReady`): until they are, the solution is not ready to go live.",
      {"folder": SOLUTION_ARGS["folder"], "solution": SOLUTION_ARGS["solution"],
       "connections": {"type": "array", "items": {"type": "object"},
                       "description": "the solution's new or changed connections: [{description, routes, standIn}]"},
       "note": dict(S, description="why, in words the person who applies the drafts will read")},
      ["folder", "solution", "note"], read_only=False)
def propose_solution(a):
    folder = os.path.abspath(os.path.expanduser(a["folder"]))
    solution = a["solution"]
    connections = [with_batches(c)[0] for c in a.get("connections") or [] if isinstance(c, dict)]
    found = {"connections": {}}
    connections_left = []
    for c in connections:
        report = build_connection.check(SCHEMA, c.get("description"), c.get("routes"), c.get("standIn"))
        if report.problems:
            found["connections"][str((c.get("description") or {}).get("connector"))] = report.problems
        connections_left += [dict(x, connection=str((c.get("description") or {}).get("connector"))) for x in report.left]
    report = build_solution.check(SCHEMA, folder, solution, known_here(None, None, [c.get("description") for c in connections]))
    if report.problems or any(found["connections"].values()):
        return schema_said(report.answer(connectionProblems=found["connections"], said="Nothing was proposed: fix the problems first."))

    def read(name):
        with open(os.path.join(folder, *str(name).split("/")), encoding="utf-8") as f:
            return f.read()

    def ref(said):
        connector, operation = said.split(".", 1)
        return {"connector": connector, "operation": operation}

    drafts = []
    unchanged = []

    def propose(kind, target, payload, what, tenant=None):
        body = {"kind": kind, "target": target, "payload": payload, "note": a["note"]}
        if payload.get("tenantId") or tenant:
            body["tenantId"] = payload.get("tenantId") or tenant
        try:
            answer = change(call("POST", "/api/changes", body))
        except Refused as refused:
            # the installation has it exactly so already: no draft, nothing for a person to apply
            if refused.status == 409 and refused.answer.get("unchanged"):
                unchanged.append(what)
                return
            raise
        drafts.append({"what": what, "draft": answer.get("id"), "problems": answer.get("problems") or [],
                       "workflow": target if kind == "workflow" else None})

    not_proposed = ["the calculation %s: propose_change kind calculation" % c["key"] for c in solution.get("calculations") or []]
    try:
        workflows_here = {(w.get("key"), w.get("tenantId")) for w in call("GET", "/api/case-types")}
    except Refused:
        workflows_here = set()

    for c in connections:
        written = build_connection.files(c["description"], c.get("routes"), c.get("standIn"))
        payload = {"file": written["connector.yaml"]}
        if "stand-in.yaml" in written:
            payload["standIn"] = written["stand-in.yaml"]
        routes = next((t for n, t in written.items() if n.startswith("routes/")), None)
        if routes is not None:
            payload["routes"] = routes
        propose("connection", c["description"]["connector"], payload, "the connection %s" % c["description"]["connector"])
    for name in solution.get("decisions") or []:
        for key in build_solution.decisions_in(os.path.join(folder, *name.split("/"))):
            propose("rules", key, {"dmnXml": read(name)}, "the rules %s" % key)
    for text in solution.get("texts") or []:
        propose("text", text["key"], {"name": text.get("name") or text["key"], "text": read(text["file"])}, "the text %s" % text["key"])
    for agent in build_solution.agents_in_order(solution.get("agents")):
        payload = {k: v for k, v in agent.items() if k not in ("key", "tools", "commands")}
        payload["tools"] = [ref(t) for t in agent.get("tools") or []]
        payload["commands"] = [ref(t) for t in agent.get("commands") or []]
        payload["helpers"] = [h if isinstance(h, dict) else {"agent": h} for h in agent.get("helpers") or []]
        payload.setdefault("name", agent["key"])
        propose("agent", agent["key"], payload, "the agent %s" % agent["key"])
    for case_type in build_solution.workflows_in_order(solution.get("caseTypes"), build_solution.solution_calls(folder, solution)):
        payload = {"name": case_type.get("name") or case_type["key"], "processKey": case_type["processKey"],
                   "bpmnXml": read(case_type["process"]), "startOn": case_type.get("startOn") or []}
        # a new workflow starts in Test run; one the installation has stays in Test run or Live as it is
        here = (case_type["key"], case_type.get("tenantId")) in workflows_here
        if not here:
            payload["shadow"] = True
        for said, key in (("startWhen", "startWhen"), ("policy", "policyDecisionKey"), ("tags", "tags"), ("schedule", "schedule"),
                          ("takesFrom", "takesFrom"), ("whoDecides", "whoDecides"), ("enabled", "enabled")):
            if case_type.get(said) is not None:
                payload[key] = case_type[said]
        if case_type.get("tenantId"):
            payload["tenantId"] = case_type["tenantId"]
        propose("workflow", case_type["key"], payload, "the workflow %s" % case_type["key"] + ("" if here else ", in Test run"))
        if case_type.get("scenarios"):
            scenarios, wrong = build_solution.read_scenarios(folder, case_type["scenarios"])
            if wrong:
                not_proposed.append("the scenarios of the workflow %s: %s" % (case_type["key"], wrong))
            elif scenarios is None:
                not_proposed.append("the scenarios of the workflow %s (%s), which are YAML: propose_scenarios with them"
                                    % (case_type["key"], case_type["scenarios"]))
            else:
                propose("workflow-scenarios", case_type["key"], build_scenarios.scenarios_of(scenarios),
                        "the scenarios of the workflow %s" % case_type["key"], case_type.get("tenantId"))
        if case_type.get("data") and not case_type.get("tenantId"):
            data, wrong = build_solution.read_data(folder, case_type["data"])
            if wrong:
                not_proposed.append("what is said about the data of the workflow %s: %s" % (case_type["key"], wrong))
            else:
                # proposed, never confirmed: a person confirms each line on the screen
                propose("workflow-data", case_type["key"], build_data.data_of(data),
                        "what is said about the data of the workflow %s (not confirmed)" % case_type["key"])
        if case_type.get("reach") and not case_type.get("tenantId"):
            lines, wrong = build_solution.read_reach(folder, case_type["reach"])
            if wrong:
                not_proposed.append("how far agents may move the results of the workflow %s: %s" % (case_type["key"], wrong))
            else:
                # proposed, never confirmed: a person confirms each line on the screen
                propose("workflow-reach", case_type["key"], build_reach.lines_of(lines),
                        "how far agents may move the results of the workflow %s (not confirmed)" % case_type["key"])
    # what each workflow drafted is obliged to have checked, read once its scenarios are proposed too
    obligations, unreadable = [], []
    for d in drafts:
        if d.pop("workflow", None) and d.get("draft"):
            workflows, said, _ = draft_obligations(d["draft"])
            if workflows is None:
                unreadable.append(said)
            else:
                obligations += workflows
            moved = with_reach({"id": d["draft"]})
            if moved.get("reachHeld"):
                d["reachHeld"] = moved["reachHeld"]
    answer = {}
    if unchecked_said(obligations):
        answer["notReady"] = unchecked_said(obligations)
    if obligations:
        answer["obligations"] = [obligations_said(w) for w in obligations]
    if unreadable:
        answer["obligationsUnread"] = unreadable
    if drafts:
        answer["left"] = connections_left + report.left + build_solution.what_is_left(solution, [c.get("description") for c in connections])
    return schema_said(dict(answer, **{"drafts": drafts, "applyInThisOrder": [d["what"] for d in drafts],
                        "unchanged": unchanged,
                        "said": ("The drafts are under Changes. Proposed is not ready: tell the user what is left (notReady, left, "
                                 "notProposed), each with what to do. Problems a draft names that another draft of this "
                                 "solution settles go away once that one is applied first, in this order." if drafts else
                                 "Nothing was proposed: the installation has all of it exactly so already.")
                                + (" Left out, as the installation has them exactly so already: %s." % ", ".join(unchanged) if drafts and unchanged else ""),
                        "notProposed": not_proposed}))


# --- MCP over stdio --------------------------------------------------------------------------------------------

def handle(message):
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "agentric-os", "version": VERSION},
                "instructions": "Agentric OS installation. Look first (overview, list_*), then propose changes as "
                                "drafts with a note saying why; check workflows with check_workflow before "
                                "proposing; apply only on the user's explicit word. To build a connection, a workflow, "
                                "a calculation or a solution, never write its files by hand: read connection_contract or "
                                "workflow_parts, make it as data, check it (check_connection, check_workflow_plan, "
                                "check_calculation, check_solution) until nothing stops it, then write or propose it: that does not make it ready, so tell the user what each answer says is left. "
                                "What is right when a value is missing is the owner's to say (get_data); propose lines, "
                                "never confirm them: a person does that on the screen. So is how far agents may move what a "
                                "calculation works out (get_reach): ask for the number, never make it up, and when it does not "
                                "hold never raise it on your own idea. Show money where it matters: "
                                "what a change costs, saves or earns."}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{k: v for k, v in t.items() if k != "run"} for t in TOOLS]}
    if method == "tools/call":
        found = next((t for t in TOOLS if t["name"] == params.get("name")), None)
        if found is None:
            raise LookupError("unknown tool: %s" % params.get("name"))
        arguments = params.get("arguments") or {}
        missing = [name for name in found["inputSchema"]["required"] if arguments.get(name) in (None, "")]
        if missing:
            return {"content": [{"type": "text", "text": "%s needs: %s" % (found["name"], ", ".join(missing))}],
                    "isError": True}
        try:
            result = found["run"](arguments)
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=1)}],
                    "isError": False}
        except Refused as refused:
            return {"content": [{"type": "text", "text": without_secrets(refused)}], "isError": True}
        except KeyError as missing:
            return {"content": [{"type": "text", "text": "missing argument: %s" % missing}], "isError": True}
    if method in ("resources/list",):
        return {"resources": []}
    if method in ("prompts/list",):
        return {"prompts": []}
    raise NotImplementedError(method)


def utf8(stream, writing):
    """The stream as UTF-8 text, whatever this computer's code page is (Windows: cp1252, cp1251, ...)."""
    raw = getattr(stream, "buffer", stream)
    if writing:
        return io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="\n", write_through=True)
    return io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline=None)


def main(stdin=None, stdout=None):
    """MCP over stdio. Messages are UTF-8 by the protocol, so they are read and written as such on every system,
    without relying on PYTHONUTF8 or the console's code page."""
    source = utf8(stdin or sys.stdin, False)
    out = utf8(stdout or sys.stdout, True)
    for line in source:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            out.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                  "error": {"code": -32700, "message": "parse error"}}) + "\n")
            out.flush()
            continue
        if not isinstance(message, dict) or "id" not in message:  # a notification: nothing to answer
            continue
        try:
            reply = {"jsonrpc": "2.0", "id": message["id"], "result": handle(message)}
        except NotImplementedError as error:
            reply = {"jsonrpc": "2.0", "id": message["id"],
                     "error": {"code": -32601, "message": "method not found: %s" % error}}
        except LookupError as error:
            reply = {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32602, "message": without_secrets(error)}}
        except Exception as error:  # never let one call take the server down
            reply = {"jsonrpc": "2.0", "id": message["id"],
                     "error": {"code": -32603, "message": without_secrets(repr(error))}}
        out.write(json.dumps(reply, ensure_ascii=False) + "\n")
        out.flush()

if __name__ == "__main__":
    main()
