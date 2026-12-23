"""How far agents may move what a workflow works out, as the installation gives it (WorkflowReach), said in few words
however many calculations and values there are: what is not ready first, with why and what to do, and only the few values
that matter most of each. Nothing is worked out here but the wording; every figure is the installation's."""

from build_reach import number, percent, within_said

IN_FULL = 4
IN_A_LINE = 12
JUDGED = 6
READ = 3
NAMES = 6
RESULTS = 3
TO_NAME = 12

CONFIRMED_BY_PEOPLE = ("Only a person confirms how far agents may move a result, in the Control Center on the workflow's checks, with the "
                       "right to approve scenarios; an access token never can, not even on the person's word. Show them the figures and "
                       "the line as it is worded and send them there. The same goes for saying that a choice left unchecked is all right.")

OLDER = ("This installation is of an earlier version and cannot tell how far agents move what its calculations work out: nothing there shows "
         "it and nothing holds it back. Tell the user. Until it is brought up to date, the safe way is a person looking at the "
         "numbers an agent judges before they are worked with.")

WAYS_OUT = ("The ways out: work the value out by a rule instead of an agent; narrow what it may be, with a real stop before the calculation "
            "for anything outside; or have a person look at it first. Raising the tolerance, no longer saying that the value is judged, "
            "or applying anyway are the owner's decisions: never do or suggest them as the fix on your own")


def some(names, most=NAMES):
    """The first few names in words, and how many more there are."""
    names = ["“%s”" % n for n in names if n]
    return ", ".join(names[:most]) + (" and %d more" % (len(names) - most) if len(names) > most else "")


def _figure(value, kind):
    if not isinstance(value, (int, float)):
        return "no number"
    return percent(value) if kind == "share" else number(value)


def _parted(share, amount):
    """How far, as a part of the result; as an amount where the result is so near nothing that a part says nothing."""
    if isinstance(share, (int, float)):
        # rounded as the installation rounds it in its own words
        return "%s%%" % number(round(share * 100) if abs(share) >= 0.1 else round(share * 100, 1) or share * 100)
    return number(amount) if isinstance(amount, (int, float)) else None


def moved_said(moved, results=None, example=None):
    """How far something moves the results: by at most what, and from where to where for the first few of them."""
    if not isinstance(moved, dict):
        return None
    said = _parted(moved.get("share"), moved.get("amount"))
    said = "by at most %s" % said if said else "by how much is not known"
    ranges, low, high = [], moved.get("low") or {}, moved.get("high") or {}
    for r in results or []:
        if low.get(r["key"]) is None or high.get(r["key"]) is None:
            continue
        kind = r.get("type")
        ranges.append("“%s” from %s to %s%s" % (r.get("name") or r["key"], _figure(low[r["key"]], kind), _figure(high[r["key"]], kind),
                                               " where the example comes to %s" % _figure(example[r["key"]], kind)
                                               if isinstance(example, dict) and example.get(r["key"]) is not None else ""))
    if ranges:
        said += ": " + "; ".join(ranges[:RESULTS]) + ("; and %d more" % (len(ranges) - RESULTS) if len(ranges) > RESULTS else "")
    return said


def _unproven(one):
    """What the figures of all judgements, or of one kind, do not show, or None."""
    if one.get("fails"):
        return "at some of these values the calculation comes to no number"
    if one.get("steady") is False:
        return "the furthest found at the bounds and at points between; that it goes no further is not proven"
    return None


def together_said(c):
    """How far all that agents judge moves the results of a calculation together, in words; None while it is not known."""
    if c.get("unlimited"):
        return "without limit: nothing holds a value an agent judges"
    said = moved_said(c.get("together"), c.get("results"), c.get("example"))
    if said is None:
        return None
    return said + (" (%s)" % _unproven(c) if _unproven(c) else "")


def _stops(v):
    """What becomes of the case when the value is outside of its bounds, in words."""
    if v.get("person"):
        return "a person looks at it before it is worked with"
    if v.get("followed") is False:
        return "not known: what is done with it on the way could not be followed, so nothing is taken to hold it"
    noted = v.get("noted")
    if v.get("stopsAt"):
        said = "yes, at %s" % some(v["stopsAt"], 3)
        if v.get("low") is None or v.get("high") is None:
            said += "; but nothing holds it from %s" % ("below" if v.get("low") is None and v.get("high") is not None else
                                                       "above" if v.get("low") is not None else "either side")
        return said
    if isinstance(noted, dict) and (noted.get("low") is not None or noted.get("high") is not None):
        ends = [_figure(noted[k], v.get("type")) if noted.get(k) is not None else None for k in ("low", "high")]
        return "no: outside of %s it is only remarked on, and the case goes on with it" % (
            "%s to %s" % tuple(ends) if all(ends) else "at least %s" % ends[0] if ends[0] else "at most %s" % ends[1])
    if v.get("low") is not None and v.get("high") is not None:
        return "there is no outside: it is kept within the bounds"
    return "no: nothing stops it"


def judged_said(v, results):
    """One kind of value an agent judges: what holds it, whether the case stops outside, and how far it moves the results."""
    many = len(v.get("lines") or [])
    one = {"value": v.get("name"), "bounds": v.get("held"), "caseStopsOutside": _stops(v)}
    if many > 1:
        one["numbers"] = many
    if v.get("workedOutAt"):
        one["workedOutAt"] = v["workedOutAt"]
    if v.get("unlimited"):
        one["movesTheResult"] = "without limit"
    elif v.get("bounds"):
        one["movesTheResult"] = moved_said(v["bounds"]) + (" (%s)" % _unproven(v) if _unproven(v) else "")
    point = v.get("point")
    if isinstance(point, dict) and _parted(point.get("share"), point.get("amount")):
        more = "a point" if v.get("type") == "share" else "a hundredth"
        one["aLittleOfIt"] = "%s the result by %s" % ({"up": more + " more raises", "down": more + " more lowers"}.get(v.get("rises"), more + " either way moves"),
                                                      _parted(point.get("share"), point.get("amount")))
    return one


def line_said(line):
    """The agreed line of a calculation: how far, and who confirmed it."""
    confirmed = line.get("confirmed")
    return {"name": line.get("name"), "agreed": line.get("withinSaid") or within_said(line.get("within")) or "nobody has said how far",
            "confirmed": ("by %s" % (confirmed.get("by") or "a person")) if isinstance(confirmed, dict) else
            "no: it is only proposed; a person confirms it in the Control Center"}


def calculation_said(c, find=None):
    """One calculation in full, as short as it can be: how it stands, how far agents move it, by what, and what is only read."""
    results = [r for r in c.get("results") or [] if isinstance(r, dict) and r.get("key")]
    said = {"calculation": c.get("calculationName") or c.get("calculation"), "at": c.get("stepName"), "ready": c.get("ready")}
    if c.get("why"):
        said["why"] = c["why"]
    if c.get("accepted"):
        said["leftOpenBy"] = "%s, saying: %s" % (c["accepted"].get("by") or "a person", c["accepted"].get("why") or "no reason kept")
    if c.get("line"):
        said["line"] = line_said(c["line"])
    if results:
        said["results"] = some([r.get("name") or r["key"] for r in results])
    if together_said(c):
        said["allJudgementsTogether"] = together_said(c)
    elif c.get("cannot"):
        said["notWorkedOut"] = c["cannot"]
    if c.get("checkedByPerson"):
        said["aPersonLooks"] = "a person sees the values before they are worked with"
    judged = [v for v in c.get("judged") or [] if isinstance(v, dict)]
    if judged:
        said["judged"] = [judged_said(v, results) for v in judged[:JUDGED]]
        if len(judged) > JUDGED:
            left = judged[JUDGED:]
            loose = sum(1 for v in left if v.get("unlimited") or (not v.get("stopsAt") and not v.get("person")))
            said["judgedToo"] = "%d more kinds of value, which move it less: %s%s" % (
                len(left), some([v.get("name") for v in left]), "; the case stops outside the bounds of all of them" if not loose else
                "; for %d of them the case does not stop outside" % loose)
    read = [v for v in c.get("read") or [] if isinstance(v, dict) and isinstance(v.get("point"), dict)]
    if read:
        said["aMistakeInReadingCostsMost"] = [
            "“%s”: read wrong by a tenth, it moves the result by %s" % (v.get("name"), _parted(v["point"].get("share"), v["point"].get("amount")) or "an unknown amount")
            for v in read[:READ]]
    taken = c.get("takenAsRead") or {}
    if taken.get("values"):
        one = taken["values"] == 1
        said["takenAsRead"] = "%s an agent gives %s taken as read, since the calculation does not say %s judged, and nothing holds %s: %s. Unless the user " \
                              "said so already, ask which of them the agent judges" % (
                                  _values(taken["values"]), "is" if one else "are", "it is" if one else "they are", "it" if one else "them", some(taken.get("names") or []))
    if c.get("restsOn"):
        said["restsOn"] = c["restsOn"]
    # what check_reach and propose_reach are given: the owner is shown the names
    # (a number kept in an Excel model may be named as far as the installation goes; one an agent judges is no result)
    own = {key for v in judged for key in v.get("lines") or []}
    listed = [r for r in c.get("mayBeNamed") or [] if isinstance(r, dict)]
    may = [r for r in listed if r.get("key") not in own]

    def found(rows):
        return [r for r in rows if not find or find.lower() in ("%s %s" % (r.get("name"), r.get("key"))).lower()]
    wanted = found(may)
    if listed and (find or not c.get("line")):
        said["toPropose"] = {"step": c.get("step"), "results": {r["key"]: r.get("name") or r["key"] for r in wanted[:TO_NAME]}}
        if len(wanted) > TO_NAME:
            said["toPropose"]["more"] = ("%d more are not shown, and these are only the first, not those that matter: ask the owner what the result "
                                         "that matters to them is called, and look for it with part of that name in `find`" % (len(wanted) - TO_NAME))
        elif not wanted:
            said["toPropose"]["more"] = ("none of the %d it could name has “%s” in its name" % (len(may), find) if find else
                                         "nothing: all that a line could name here is what the agent itself judges")
            if found(listed):
                said["toPropose"]["more"] += "; %s: what the agent itself judges, not a result" % some([r.get("name") or r["key"] for r in found(listed)], 3)
    elif c.get("line"):
        said["toPropose"] = {"step": c.get("step"), "results": c["line"].get("results")}
    return said


def _values(n):
    return "%d number%s" % (n, "" if n == 1 else "s")


def _weight(c):
    """What the owner has to see first: moved too far, then what cannot be told, then what nobody named or confirmed."""
    order = {"exceeded": 0, "cannot tell": 1, "undecided": 3, "holds": 4, "accepted": 5}
    return (bool(c.get("ready")), 0 if c.get("unlimited") else 1, order.get(c.get("verdict"), 2),
            -((c.get("together") or {}).get("share") or 0))


def _concerns(c):
    given = c.get("given") or {}
    return bool(c.get("line") or c.get("judged") or not c.get("ready") or given.get("agentJudged") or (c.get("takenAsRead") or {}).get("values"))


def workflow_said(w, step=None, find=None):
    """How far agents may move what one workflow works out: ready or not and why, then its calculations, those not ready first
    and only a few in full, then the choices nothing checks."""
    if not isinstance(w, dict):
        return w
    said = {"workflow": w.get("workflowName") or w.get("workflow"), "ready": w.get("ready"), "said": w.get("said")}
    if w.get("tenantId"):
        said["tenantId"] = w["tenantId"]
    calculations = [c for c in w.get("calculations") or [] if isinstance(c, dict)]
    if step:
        calculations = [c for c in calculations if c.get("step") == step or c.get("stepName") == step]
        if not calculations:
            said["notFound"] = "No calculation is worked out at “%s” in this workflow. Read it without `step` to see which there are" % step
    shown = sorted((c for c in calculations if step or _concerns(c)), key=_weight)
    full, brief = shown[:IN_FULL], shown[IN_FULL:]
    if full:
        said["calculations"] = [calculation_said(c, find) for c in full]
    if any(not c.get("ready") and (c.get("verdict") == "exceeded" or c.get("unlimited")) for c in shown):
        said["waysOut"] = WAYS_OUT
    if brief:
        said["calculationsToo"] = [
            {"calculation": c.get("calculationName") or c.get("calculation"), "at": c.get("stepName"), "ready": c.get("ready"),
             "why": c.get("why") or together_said(c), "step": c.get("step")} for c in brief[:IN_A_LINE]]
        said["moreOfThem"] = ("%sread one in full with its `step`" % (
            "and %d more, %d of them not ready; " % (len(brief) - IN_A_LINE, sum(1 for c in brief[IN_A_LINE:] if not c.get("ready")))
            if len(brief) > IN_A_LINE else ""))
    if len(shown) < len(calculations):
        said["noAgentIn"] = "%d more of its calculations work with nothing an agent gives" % (len(calculations) - len(shown))
    gone = [g for g in w.get("gone") or [] if isinstance(g, dict)]
    if gone:
        said["linesAboutNothing"] = ["“%s”: %s" % (g.get("name"), g.get("why") or "the step it is about is gone") for g in gone[:NAMES]]
        if len(gone) > NAMES:
            said["linesAboutNothing"].append("and %d more" % (len(gone) - NAMES))
    choices = [q for q in w.get("notChecked") or [] if isinstance(q, dict)]
    if choices:
        choices.sort(key=lambda q: bool(q.get("accepted")))
        said["choicesNotChecked"] = [
            "%s%s" % (q.get("said") or q.get("stepName"), " (left so by %s, saying: %s)" % (q["accepted"].get("by") or "a person", q["accepted"].get("why") or "no reason kept")
                      if q.get("accepted") else "") for q in choices[:NAMES]]
        if len(choices) > NAMES:
            said["choicesNotChecked"].append("and %d more, %d of them open" % (len(choices) - NAMES, sum(1 for q in choices[NAMES:] if not q.get("accepted"))))
        said["aboutTheChoices"] = "What an agent chooses is not checked: how wrong a choice may come out is worked out nowhere. Tell the owner so"
    return said


def brief_of(w):
    """How it stands in a sentence or two, for an answer that is about something else; None when agents judge nothing there."""
    if not isinstance(w, dict):
        return None
    calculations = [c for c in w.get("calculations") or [] if isinstance(c, dict)]
    taken = sum((c.get("takenAsRead") or {}).get("values") or 0 for c in calculations)
    if not taken and not w.get("gone") and not w.get("notChecked") and not any(c.get("judged") or c.get("line") for c in calculations):
        return None
    said = {"workflow": w.get("workflowName") or w.get("workflow"), "ready": w.get("ready"), "said": w.get("said")}
    beyond = ["%s: %s" % ("“%s”" % c["line"].get("name") if c.get("line") else c.get("calculationName"), c.get("why"))
              for c in sorted(calculations, key=_weight) if not c.get("ready") and c.get("why")]
    if beyond:
        said["notReady"] = beyond[:3] + (["and %d more" % (len(beyond) - 3)] if len(beyond) > 3 else [])
    if taken:
        names = [n for c in calculations for n in (c.get("takenAsRead") or {}).get("names") or []]
        said["takenAsRead"] = "%s an agent gives, taken as read and held by nothing (%s): unless the user said so already, ask which of them the agent judges" % (
            _values(taken), some(names, 4))
    return said


def held_lines(w):
    """The lines a person confirmed that a draft does not keep to: what an installation holds the draft back for."""
    lines = [c.get("line") for c in (w or {}).get("calculations") or [] if isinstance(c, dict)] + list((w or {}).get("gone") or [])
    return [x for x in lines if isinstance(x, dict) and x.get("confirmed") and x.get("verdict") in ("exceeded", "cannot tell", "gone")]


def held_said(lines):
    """What of the lines a person confirmed does not hold, each with why, and the ways out where agents move a result too far."""
    said = "; ".join("“%s”: %s" % (x.get("name"), x.get("why")) for x in lines[:5]) + ("; and %d more" % (len(lines) - 5) if len(lines) > 5 else "")
    return said + "." + (" %s." % WAYS_OUT if any(x.get("verdict") == "exceeded" for x in lines) else "")
