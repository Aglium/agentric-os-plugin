"""Checks a calculation (calculations/<key>.yaml of a solution) the way the installation will, and writes it.

A calculation is given as data shaped like calculation.schema.json: its lines, each given by the step that works it out
or worked out by its formula from the lines above, and its columns when it has a value per period. It is checked
against the schema and for what holds it together, as the installation checks it when it is proposed: every line named
once and by a name people know, a line of words (type text) given by the step with one value, a value per column only
where there are columns, every line of a calculation worked out by an Excel model at its cell. Formulas themselves are
worked out by the installation (try_calculation), not here.
"""
import judged_values
import schema_check
import yaml_out
from build_workflow import Report

# words formulas keep for themselves: no line can be called so
RESERVED = {"n", "true", "false", "given", "empty"}


def check(schema, calculation):
    """What is wrong with a calculation and what is worth knowing, as a report."""
    report = Report()
    if not isinstance(calculation, dict):
        report.problem("calculation", "has to be the calculation as an object: {name, columns, lines}")
        return report
    for where, what in schema_check.problems(schema.file("calculation.schema.json"), calculation):
        if where.endswith("].judged") and "not something this can have" in what:
            what = ("is not taken by this installation, which is of an earlier version and cannot tell how far an agent's judgement moves a "
                    "result: leave judged out until the installation is up to date, and tell the user that nothing holds it there")
        report.problem(where or "calculation", what)
    if report.problems:
        return report
    columns = calculation.get("columns") or []
    groups = {c.get("group") for c in columns if c.get("group")}
    workbook = calculation.get("workbook")
    if not str(calculation.get("name") or "").strip():
        report.problem("name", "Give the calculation a name people will know it by")
    keys = [str(c.get("key")) for c in columns]
    for key in sorted(set(k for k in keys if keys.count(k) > 1)):
        report.problem("columns", "Two columns are called %s" % key)
    seen = set()
    worked = False
    for i, line in enumerate(calculation["lines"]):
        key = line["key"]
        at = "lines[%s]" % key
        called = "The line %s" % key
        if key.lower() in RESERVED:
            report.problem(at, "%s cannot be called %s: formulas keep that word for themselves" % (called, key))
        if not str(line.get("name") or "").strip():
            report.problem(at, "%s needs a name people will know it by" % called)
        if key in seen:
            report.problem(at, "Two lines are called %s" % key)
        seen.add(key)
        if line.get("type") == "text":
            if not line.get("given") or line.get("columns") or line.get("check") or line.get("assumption"):
                report.problem(at, "%s holds words: it is given by the step (given: true), holds one value (no columns), "
                                   "and is neither a check nor an assumption" % called)
            if line.get("formula") or line.get("groups"):
                report.problem(at, "%s holds words given by the step: it has no formula" % called)
            if isinstance(line.get("example"), (list, dict)):
                report.problem(at, "%s holds words: its example is words, such as a name or a country" % called)
        if line.get("columns") and not columns:
            report.problem(at, "%s has a value per column, but the calculation has no columns" % called)
        if line.get("groups") and not line.get("columns"):
            report.problem(at, "%s says what it is in groups of columns, but it holds one value: say it has a value per "
                               "column (columns: true)" % called)
        for group in sorted(set(line.get("groups") or {}) - groups):
            report.problem(at, "%s names the group %s, which no column is in" % (called, group))
        worked = worked or bool(not line.get("given") and (line.get("formula") or line.get("groups")))
        if line.get("check") and line.get("given"):
            report.problem(at, "%s is a check, so it is worked out by its formula, not given" % called)
        if workbook:
            if not line.get("cell"):
                report.problem(at, "%s names no cell of the model: with a workbook each line says where it is, such as "
                                   "Valuation!C7" % called)
        else:
            if not line.get("given") and not line.get("formula") and not line.get("groups"):
                report.problem(at, "%s is neither given by the step nor worked out by a formula" % called)
            if line.get("assumption"):
                report.problem(at, "%s is an assumption, which only a calculation worked out by an Excel model has" % called)
        if line.get("judged") and (not line.get("given") or line.get("type") == "text"):
            report.problem(at, "%s is %s, so nobody judges it as a number: say judged of the numbers the calculation is given" % (
                called, "words" if line.get("type") == "text" else "worked out"))
        if line.get("given") and line.get("type") != "text" and line.get("example") is None and line.get("examples") is None:
            report.warn(at, "%s is given by the step but has no example to try the calculation with%s" % (
                called, "; without an example of every line it is given, nobody can tell how far a judged one moves the result"
                if judged_values.judged(line) else ""))
    if not workbook and not worked:
        report.problem("lines", "No line is worked out: give at least one line a formula")
    unsaid = [line for line in calculation["lines"] if line.get("given") and line.get("type") != "text" and judged_values.undecided(line)]
    if unsaid and judged_values.can_be_told(schema):
        report.leave("lines", "Nothing says whether whoever gives %s judges %s or reads %s somewhere: what an agent gives of them will be "
                              "taken as read, and held against nothing" % ((judged_values.names(unsaid),) + (("it",) * 2 if len(unsaid) == 1 else ("them",) * 2)),
                     "if an agent gives any of them, ask the user which it judges, such as an estimate or a rate it proposes: mark those "
                     "judged: true, and those it reads judged: false")
    return report


def calculation_yaml(calculation):
    return "# A calculation, worked out line by line. Built with the agentric-os plugin.\n" + yaml_out.dump(calculation)
