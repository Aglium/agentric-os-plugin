# Agentric OS for Claude Code

Look after an installed Agentric OS from your own AI agent: see what it does and what it is worth, and propose
changes to workflows, rules, texts, agents, connections and knowledge. Every change is a draft; it goes live only when
it is applied, by a person in the Control Center or by the agent if its access has the right to apply.

## What you need

- Python 3.9 or newer (nothing else to install: the server uses only the standard library).
- An access token: Control Center, **AI agent access**, **Create access**. Choose what it may do:
  look, suggest changes, apply changes, work with cases. The page that shows the token also shows the steps
  below, filled in for your installation.

The token is a secret. It is never typed into a command (commands stay in the terminal's history) and never
exported in a terminal: it is pasted once where it is asked for, and kept where only you can read it.

## Claude Code

1. In a terminal:

   ```bash
   claude plugin marketplace add Aglium/agentric-os-plugin
   claude plugin install agentric-os@agentric-os
   ```

2. Open Claude Code and type `/plugin configure agentric-os@agentric-os`.
3. When it asks, paste the **Installation address** (for example `https://ops.example.com`) and the
   **Access token**. The address is the installation's own, alone: it starts with `https://` (`http://` only for
   this computer, such as a developer's stand), and the token is never pasted into it.

Claude Code keeps both from then on: the address in its settings, the token in the protected store of the
computer (the Keychain on a Mac). Nothing has to be entered again after the terminal or the computer restarts.
The same command changes them later; `claude plugin configure agentric-os@agentric-os` in a terminal says which of the
two are set, without showing them.

Neither has to be set for the plugin to start. Until both are, every question about the installation is
answered with what is missing and where to enter it.

The Control Center shows the same commands ready to copy, next to a new access token.

To get a newer version of the plugin later:

```bash
claude plugin marketplace update agentric-os
```

To take the plugin away again, with what it kept: `claude plugin uninstall agentric-os@agentric-os` and
`claude plugin marketplace remove agentric-os`.

Then ask in your own words, or use `/agentric-status`, `/agentric-change <what should change>` and `/agentric-keep-doing
<what, and when>`.

## Any other MCP client (Cursor, Codex, Claude Desktop, ...)

1. Make a file that only you can read:

   ```bash
   mkdir -p ~/.config/agentric-os
   touch ~/.config/agentric-os/config.json
   chmod 600 ~/.config/agentric-os/config.json
   ```

2. Open `~/.config/agentric-os/config.json` in a text editor and put the address and the token in:

   ```json
   {
     "url": "https://ops.example.com",
     "token": "<paste the access token here>"
   }
   ```

3. Add `server/agentric_os_mcp.py` to the assistant's list of MCP servers, as a stdio server. Nothing secret is
   in these settings:

   ```json
   {
     "mcpServers": {
       "agentric-os": {
         "command": "python3",
         "args": ["/path/to/agentric_os_mcp.py"]
       }
     }
   }
   ```

A file that other people on the computer can read is refused, and the server says so: run the `chmod 600` again.
To change the address or the token, edit the file. To take it away: `rm -r ~/.config/agentric-os` and remove the
server from the assistant's list.

Where the server looks, each value on its own: first the environment variables `AGENTRIC_OS_URL` and
`AGENTRIC_OS_TOKEN` (this is how Claude Code hands over what it keeps; a secret manager can do the same), then
the file.

On Windows the command is usually `python` or `py`.

## What it can and cannot do

The agent looks at workflows, rules, texts, agents, connections, knowledge, cases and results; proposes changes as
drafts; and, before a change to an agent or a workflow is applied, tries it on that one's examples (finished cases
with a known right answer) and says whether it got better or worse and what the trying cost. Trying sends nothing
anywhere and stops at the installation's limit for one exam. A check takes the reference examples and the latest
ones, or the cases named, and reads what each case read back then or, if asked, the systems as they are now. An
access that may propose changes may also keep examples, mark reference ones and run exams.

A workflow may carry scenarios: situations it is tried on, each saying what starts a case, what the connected systems,
the agents and the people answer, and what the case must and must never come to. The agent writes them with you from
acceptance criteria you confirm, checks them against the schema (`check_scenarios`), writes them into a solution
as JSON (`write_scenarios`; `propose_solution` then proposes them with their workflow) or proposes them as a draft
(`propose_scenarios`), runs them on what is live or on a draft
(`run_scenarios`; nothing is sent and no system is called; an agent the workflow asks is asked for real, at its cost,
only where a scenario says so, otherwise it decides, moves or checks as the scenario writes, and one a scenario does
not name makes it fail; a workflow is tried together with the workflows it runs; a scenario may expect the order of
actions, approvals never asked and the reads made, and the run shows each read; a scenario gives the case's files with
what reading them gives, and details of the installation for its run only, changing nothing; a scenario may expect an
event to open no case, and have a person approve with values changed or take the case over from an agent; on a draft, a draft of the scenarios
waiting beside is run with it and the change of criteria is shown), and
shows you the run (`get_scenarios`, `get_scenario_run`): what passed, what did not and how it differs, what it cost,
and for a scenario you want to look into, the ways its case took and what it met (`get_scenario_result`). A large set
of scenarios, or a large payload of a draft, is given as the path of a JSON file on your computer (`scenariosFile` of
`check_scenarios`, `write_scenarios` and `propose_scenarios`; `payloadFile` of `propose_change` and `update_change`). It reads what a workflow is obliged to have checked, as the installation works it out
(`get_obligations`), aims the scenarios at what is not checked yet (`expect.covers`), and says how much is left: a
workflow or solution it proposes is said with what is left, and a draft is not applied, while a situation that holds a
change back is not checked, unless you still want it live after seeing them. Marking a situation as one only a live
run can show is a person's decision in the Control Center, never the plugin's. The installation also reads a
workflow's drawing without running it and asks questions about how it is drawn (a refusal that goes on as if the
system had answered, a value never used, a missing value quietly replaced by a fixed one, an action that may have been
done taken for one that was not): the agent shows them and offers the change that answers each; they hold a change back
the same way, and only a person may say one is as intended. After each scenario that passes the installation runs its
case again without each value something depends on, and the agent shows what came of it value by value: the result
changes and nothing says why, or the case says what is missing.

**What it builds hides nothing it can see.** Before anything is proposed, also with no installation reached,
`check_workflow_plan` and `check_solution` say where a missing value would be replaced by a fixed one, however that is
written, with the step, the value, what is taken instead and the honest ways: a way of its own, a person, or saying it in
the result. It is a problem until it is changed, or until you say it is meant and why; the agent asks for your reason and
never writes one for you. They also say where a system that does not answer would stop the case or be taken for one that
did nothing, and what cannot be seen from your computer: a fixed number inside a calculation's own formula or Excel model,
which the installation looks into, and a 0 an agent answers by itself.

**What is right without a value is yours to say.** For each value a workflow works from, you say what is right when it
is missing: it is required, it may be replaced (by what, and said in the result), or it does not matter. The agent
shows how each of these lines stands after a run of the scenarios (`get_data`: holds, broken, not shown or undecided,
with why), and may propose lines and answers as a draft (`check_data`, `propose_data`, or `write_data` into a
solution). It never confirms them: only you, or whoever has the right, confirm a line in the Control Center, and the
installation refuses every access token, whatever it says you said. A confirmed line holds back a change that breaks it.
Beside the lines, `get_data` shows the five rules every case keeps, as the runs showed them (no request is lost, at most
one answer, the answer goes to whoever asked, “done” only after confirmation, nothing goes out without the approval it
needs), each with why when it does not hold, and what they cannot see; a run of the scenarios says a broken one first.

A line that names a value the workflow does not use, or one the check cannot follow, is said to be impossible to check,
with why and with the names the workflow does use; the agent corrects it with you and does not call the workflow ready
until then. For each value it also says what stood in its place and which steps it goes to.

**How far the AI may move a number is yours to say.** Where an agent judges a value a calculation works with (an estimate, a
rate it proposes), the agent of this plugin shows how far all such judgements together can move the result, each kind of value
with its bounds and whether the case really stops outside of them, where a mistake in what is only read costs most, and which
choices of an agent nothing checks (`get_reach`, live or on a draft). It asks you which results matter and how far they may
move, and proposes that as a draft (`check_reach`, `propose_reach`, or `write_reach` into a solution). It never makes the
number up and never confirms it: only a person does, in the Control Center. A confirmed line holds back a change that lets
agents move the result further; the ways out are a rule, narrower bounds with a real stop, or a person, not a wider tolerance.
When a calculation is given numbers by an agent and nobody said whether it judges or reads them, the plugin says that they are
taken as read and asks. An installation of an earlier version cannot tell any of this, and the plugin says so.

**Putting a change back is a draft too.** `revert_change` writes a draft that would put back what was there before an
applied change; nothing is put back until that draft is applied, and the agent says so (`nextStep`), never that the
change was undone. When the same thing was changed again since, the installation refuses and says by whom and when; the
agent passes that on and offers to put back the later changes first, newest first, or to draft from what is live now.

**An action asked for again says what came before.** When a case is started again or a value is corrected,
`list_approvals` says first whether the same step's action went out already, done or not known whether done, so that
approving may do it twice, and that you look in the other system first; then what was corrected and who had approved it.

**It never calls a solution ready because nothing refuses it.** Every check and every draft says what is still left, each
with what to do: questions open, situations not checked, scenarios not run, connections not tried, and what only a live
run shows.

It says what a run should cost before starting it, and starts one that costs money, or whose cost nobody can tell,
only once you agree; a run goes on in the background, and the agent follows it or stops it (`stop_scenario_run`).
Scenarios the agent writes are suggestions: only those a person approved hold a change back, and the agent never
approves them on its own. It shows you each one in full and asks; `approve_scenarios` then passes your approval on with
your own words quoted, and the installation records it as given through an AI agent. This works only where an
administrator gave the access the right to approve scenarios; otherwise the agent gives you a link to approve them in the
Control Center in one click.
A new workflow goes live together with its scenarios: the agent shows you both, asks once, and with your clear yes
`apply_change` (`approve`, with your words quoted) makes the workflow and its scenarios live and records your approval in
one step, all of it or nothing. It does not get around the check: the scenarios have to have passed on that draft. What stays open even so, and which
scenarios go live without your approval, the agent says before you answer. The access needs the rights to apply changes
and to approve scenarios.
Scenarios installed with a solution or a configuration archive arrive approved, on purpose; taking an approval back
is done by a person in the Control Center, with the right to apply changes despite scenarios and a reason, never with an
access token. Switching a workflow from Test run to Live is held
back like any other change. The installation applies a draft of a workflow only once its approved scenarios have passed
on exactly that version, and a refusal names who may apply it anyway (`apply_change` with `despite`, a reason kept in
history); an access token never can. A change of a workflow with no approved scenarios goes live with a warning that
nothing checked it, and the agent tells you.

It also sees what is wrong with the installation or works badly in it, and what each problem costs: steps that keep
failing, connections gone silent, agents people often correct, workflows that hand many cases to people, unusual
situations that keep coming back, and how a workflow in Test run compares with people. A draft it makes about a
problem names that problem, so the person who applies it sees why it was made and, afterwards, whether the problem
went away.

It can make a new workflow from a description in plain words, as one draft built only from what your connections already
offer, try it on recent events without sending anything, and say how long it took to launch.

Work you did once with your own assistant and accepted can become permanent: the plugin puts it on a card (the work, when,
done when, the sources, what may be done alone, only with approval and never, the checks, the accepted results, your
corrections) and shows it to you whole, with the sources no connection covers, for which people will be asked, and what
looks like private data. The search knows how emails, phones, account numbers, passwords and keys are usually written and
nothing else, so read the card yourself. A password or a key never goes. Nothing goes before your yes, and only the card you
saw can go; a result of a later time you add as an example is shown and sent the same way. The installation makes a draft of
a workflow from it and, once you apply it, keeps the accepted results as examples, saying what they cannot check.

Changed a document by hand before handing it over? Give the final file back: the plugin shows what differs from the file the
case made and asks of each difference whether it is a rule from now on or was so this once. A rule goes the way of any
correction, to a draft you apply.

It builds configurations without the platform's code: connections (their description and their routes on Apache
Camel, including pages and webhooks a connection serves at `/connections/<name>/` of the installation's address, files
it gives a case and files of the case an action takes, such as attachments of a letter, what a paid call cost, the ways an action may be refused that a workflow should tell apart, each
with a reason and when it happens, and a stand-in of its system that the situations every connection is checked in
are run against: the plugin says which will run and which stay unchecked, sends the stand-in with a proposed
connection, and passes on how the installation's own check of it came out, what failed first, in words; for a connection
that tells of events the stand-in also says how the system hands out many at once, which the plugin writes from the
examples where they say enough and otherwise asks for, since without it the connection does not pass), workflows made of the platform's blocks (a step may handle each refusal its
operation names apart, by its reason; a step of one may run another
published workflow inside the same case, chosen by its key or by what an earlier step decided, with the values it hands
over and takes back; when the workflow run concludes or escalates, the whole case ends so, and what it earns counts for the case), tables of rules, calculations written line by line (lines of words, such as a company's name, among them), a workflow's scenarios, and whole solutions. Each is checked before anything is written or
proposed, against the schema the installation runs on (what a configuration may say, with Camel's own catalog for
connections), or against the copy the plugin carries when no installation is reached: every block, field, way and
value of a workflow, every address, option and setting of a route, every file and name of a solution. Files are
written into a folder of your computer only once nothing stops them; a draft goes to the installation, which checks
once more. A workflow with a step that runs another is not yet tried on examples (exams, trying a draft): the
installation refuses that in words; the workflows it runs are tried one by one, and the whole on a case in Test run.

It finds the cases of one subject (an order, a company, a claim) by its type and id, open and finished alike.

For a case an agent handles towards a goal, it reads how the agent is handling it (each move, why, what came of it
and what it cost), sees the questions such agents ask employees, and answers one on your word.

What the agent may do is decided by the installation, from the rights of the access: whether a draft goes live with
situations not checked that you agreed to (`uncheckedAgreed`) is also its to allow. The program the agent runs in may
ask you as well: Claude Code, for example, may want you to allow the call of a tool such as `apply_change`. That is the
program's own permission, set in that program; the installation neither asks for it nor knows of it. Sign-in details of connections
are never available to it. A revoked or expired token stops working at once.

## Building without the installation

`schema/` holds the schema the plugin builds with when no installation is reached (`ci/sync-schema.sh` copies it from
`agentric-os-schema`). Its files are Aglium's, apart from `schema/camel/`, which is Apache Camel's catalog under the
Apache License 2.0 (`schema/NOTICE`).

## Checking a change to the plugin

```bash
python3 -m unittest discover -s server -v
claude plugin validate .
```

`CHANGELOG.md` says what changed in each version.

## License

For clients of Aglium only: the plugin may be used under your agreement with Aglium, to work with your own
Agentric OS installation. See [LICENSE](LICENSE). It contains no third-party code.
