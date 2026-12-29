---
name: agentric-os
description: Use when the user wants to see, set up or change their Agentric OS installation (workflows, rules, texts, AI agents, connections, knowledge, prices, cases) through the agentric-os tools.
---

# Working on an Agentric OS installation

An installation watches the business's systems, decides and acts through them. It is configured, not coded: everything
is made of the same few general parts, and you change them through the `agentric-os` tools.

| Part | What it is | Tools |
|---|---|---|
| Workflow | A process (BPMN) built from blocks: read from a system, ask rules, ask an agent, write a text, act, hand to a person | `list_workflows`, `get_workflow`, `list_blocks`, `check_workflow` |
| Rules | Tables (DMN) workflows ask; a workflow's policy table decides which actions need a person's approval | `list_rules`, `get_rules` |
| Texts | A shared library; a workflow names the texts it writes from | `list_texts`, `get_text` |
| Calculations | Numbers worked out by formulas line by line, or by the business's own Excel model, never by AI; a step works one out, and a person may check its values first | `list_calculations`, `get_calculation`, `try_calculation`, `try_calculation_on_past_cases` (before proposing a change of one); one written line by line is checked with `check_calculation` and written into a solution with `write_calculation`; an Excel model the business already has is not written again: `read_calculation_workbook` proposes its lines (costs money), then `propose_change` with `workbookPath`; a case's lines with `explain_value` |
| How far agents move a result | Where an agent judges a number a calculation works with (an estimate, a rate it proposes): how far all it judges can move the results, how far the owner agreed they may, and whether that holds | `get_reach`, `check_reach`, `propose_reach`, `write_reach` |
| Agents | AI profiles: instructions, the reads they may use, the actions they may propose, whether they give values with quotes and how that went | `list_agents`, `get_agent_claims` |
| Connections | Connected systems with their events and operations | `list_connections` |
| Knowledge | Places where the business keeps what it knows | `list_knowledge`, `search_knowledge` |
| Prices and rates | Model prices and what an hour of each role costs | `get_prices` |
| Cases | Runs of workflows, and the ways out of one that stopped or will not go on | `list_cases` (with `subjectType` and `subjectId`: the cases of one subject, open and finished, matched exactly), `get_case`, `list_approvals`, `list_questions`, `answer_question`, `retry_case`, `take_over_case`, `close_case` |
| Files of a case | Reports, scans and books of figures given to a case, read page by page; found in and quoted by page as its agents do, with what reading and finding cost | `list_case_files`, `search_case_files`, `read_case_file_page`, `give_case_file`, `read_case_file_again`, `remove_case_file` |
| New workflows | Made from a description, or from a card of work done once and accepted | `draft_workflow_from_description`, `check_work_card`, `make_workflow_from_card`, `get_workflow_launch`, `try_workflow_draft`, `set_workflow_draft_senders` |
| Examples and exams | Cases with a known right answer, and changes tried on them before they are applied | `list_examples`, `case_examples`, `add_example`, `check_outside_example`, `add_outside_example`, `mark_reference_example`, `remove_example`, `run_exam`, `get_exam`, `stop_exam` |
| Scenarios | What a workflow has to do, as situations it is tried on (what starts the case, what the systems, agents and people answer, what the case must and must never come to); a draft of it is applied only once they pass on exactly that version | `get_obligations`, `get_scenarios`, `check_scenarios`, `write_scenarios`, `propose_scenarios`, `run_scenarios`, `get_scenario_run`, `get_scenario_result`, `stop_scenario_run`, `approve_scenarios` (a person's, only on their word; for a draft, `apply_change` with `approve`) |
| Data and the five rules | What the owner says is right when each value a workflow works from is missing (required, may be replaced and by what, does not matter), whether each line holds in the runs, and the five rules every case keeps | `get_data`, `check_data`, `write_data`, `propose_data` (a person confirms lines on the screen; no tool does) |
| Problems | What is wrong with the installation or works badly in it, what it costs, and what was drafted about it | `list_problems`, `get_problem` |
| Unusual situations and Test run | Situations agents keep meeting, and how a workflow in Test run compares with people | `list_repeating_situations`, `close_situation`, `test_run`, `compare_case` |
| Why a value is what it is | Each value of a case followed back to its sources: the answer a system gave then, the row of rules, the agent and the words it quoted, the person who changed it and why | `explain_value`, `list_weak_values`, `get_kept_answer`, `get_case_decisions` |
| A value that is wrong | What a person says is wrong and how it should be: used in the case where it still can be, kept as the right answer, and fixed for the cases after it by the Improver | `report_correction`, `list_corrections`, `get_redo_plan`, `redo_case` |
| The final file after the case | What the user changed in a document before handing it over, next to the file the case made, each difference a rule or so once | `compare_final_file`, `decide_final_file` |
| Corrections that repeat | Values people keep changing before they approve, with why: a rule, an entry of the knowledge or an agent's instructions to put right | `list_repeated_changes` |

## How to work

1. **Look first.** Start with `overview`. Before changing anything, read what is there now (`get_workflow`, `get_rules`,
   `get_text`) and who uses it: a text or a table of rules is shared, so a change reaches every workflow that names it
   (`list_texts` shows where each text is used).
2. **Every change is a draft.** `propose_change` stores it and changes nothing live. Always give a `note` saying why,
   in words the person who applies it will read. Fix problems the draft comes back with (`update_change`).
3. **Check workflows before proposing them.** Build processes only from the blocks `list_blocks` describes, run
   `check_workflow`, fix every error (`refusesPublishing`), and read the questions about how it is drawn: those open
   (`questionsOpen`) hold a change back like a situation not checked, those a person said are as intended
   (`questionsIntended`) and those only shown (`questionsShown`) do not; the rest are plain `warnings`. A new workflow goes in as Test run (`shadow: true`): it records the actions it
   would take and sends none. Going Live is its own, later change.
   **Never call a workflow or a solution ready because nothing refuses it.** `canBeProposed` and `canBePublished` say only
   that nothing stops it here. Tell the user everything under `left`, `notReady`, `notShown`, `stillOpen`, `notSeenHere` and
   `appliedIsNotProven`, each with what to do, and who does it.
4. **Try a change on its examples before it is applied.** An agent or a workflow may have examples: finished cases
   with a known right answer (`list_examples`). A draft of it is tried on them, by itself when there are 5 or more,
   or with `run_exam` (it costs money on AI, within the installation's limit for one exam, and sends nothing). A
   check takes every reference example (`mark_reference_example`) and the 20 latest others; say fewer with `latest`,
   name them with `examples`, and choose `sources: live` only when the user wants the systems as they are now. Read
   the result with `get_exam` and tell the user plainly: better, worse or the same, right in how many, how each
   version came out (right, partly, wrong, did nothing), what got worse, what it saves in people's minutes and
   money, and what it cost. Worse does not forbid applying, but say it before asking. Cases a person changed or declined
   are worth adding as examples (`case_examples`, `add_example`); so is a test run case people marked different with
   what they did instead (`compare_case` with `answer`, only on the user's word).
5. **Apply only on the user's explicit word**, for that draft, after showing what it changes (`get_change` shows what
   was live and what it makes), how its exam went, the run of its scenarios and everything still open. If the access has no right to apply, say what is left and that a person applies
   it in the Control Center under Changes. A draft of a workflow whose scenarios have not passed on exactly that
   version is refused; see the working cycle below.
6. **Say what it is worth.** The installation counts money everywhere: what model calls cost, the people's time saved,
   what is earned. When you add or change steps, set how long a person would take (`byHandMinutes`) and whose work it is
   (`byHandRole`, from `get_prices`) so savings are counted, and tell the user what the change should cost and save.
   After a change has run, compare with `overview`.
7. **Why an agent decided as it did.** `get_case` shows, for each agent run, what it looked up in the knowledge
   (`knowledge.lookups`) and which entries it says it relied on (`entries` with `applied: true`, and `why`). Entries
   that are found again and again but never applied, or that are applied with a wrong reading, are the ones to put
   right (`search_knowledge`, `list_knowledge`, then a `knowledge` change). What the lookups cost is in `knowledge.spent`.
   **A value taken from a file of the case.** `list_case_files` says which files the case has, how each was read and
   what it cost; `search_case_files` and `read_case_file_page` find and read the pages the way its agents do, so you
   can see whether a figure is where the agent says. Give a case a file (`give_case_file`), read one again or remove
   one only on the user's word: reading scans costs money, and a removed file cannot be found in any more.
   **Why a value is what it is.** `explain_value` follows one value of a case back to its sources in one call: the
   answer a connected system gave then (`get_kept_answer` shows it), the row of rules that decided
   (`get_case_decisions` shows the table as it was), the agent and the exact words it quoted with whether the
   platform found them, the person who changed it and why. To check a whole case, start with `list_weak_values`:
   words not found, values changed without a reason, answers not kept. Say what you find in the user's words, and
   never fill a gap in a chain with a guess.
   **A value that is wrong.** When the user says a value is wrong and how it should be, `report_correction` records
   it with their reason: an action waiting for approval goes with the right value and still waits for whoever
   decides (an approval asked again says first, under `asked before`, whether the same step's action went out
   already, done or not known whether done: tell the user that whole before anything else, and that they look in the
   other system first, since approving may do it twice; then what was corrected, by whom, and who had approved it; `files that go` are the files of the case that go with
   it, exactly those: name them to the user, and say what `look first` says before asking for a yes), a case still running goes on with it, a case that has gone further keeps it as the right answer, and
   nothing done in another system is changed (tell the user to correct it there). Say where it went wrong
   (`wrongIn`) only as the chain or the user says. Corrections of the same value in the same place become one
   problem the Improver drafts a fix for; `list_corrections` says how far each went (fixed, a change waits, declined,
   no fix found, to be fixed in the other system). Only on the user's word, with the value they gave.
   A case that has already ended can be done again from a step with the corrected values: read `get_redo_plan`
   first and tell the user what it does with each action done after the step (set again; cancel first, then do
   again; a message sent again only if they say so; or that it cannot be done and why), and what it costs. Then
   `redo_case` only on their explicit word, with the messages they want sent again.
   A case that stopped can be started again the same way, on the workflow's latest version (`version`); so can one
   still going that the user says will not get on (`anyway`, with their reason). Where it is is stopped first. A case
   that waits at a step nobody is asked to do (`stopped.deadEnd` in `get_case`) cannot be retried: offer to start it
   again from a step, to take it over (`take_over_case`) or to close it (`close_case`). Each only on the user's word.
   After a workflow's change is applied, `olderCases` in the answer (and `older` in `get_workflow`) says how many
   open cases still run on earlier versions and which wait at a step the new version no longer has: tell the user,
   and offer `restart_older_cases` to start them again on the current version, only on their word and with their reason.
8. **Improve what works badly.** `list_problems` says what costs money now: steps that keep failing, but also agents
   people often correct and workflows that hand many cases to people, priced by the month. For one of them: read its
   `changes` first (somebody may be on it), open its cases (the `actions` say where; `list_cases`, `get_case`) and find
   what they have in common, then draft the smallest change that would settle such cases, with `problem` set to the
   problem's id so the draft says why it was made. Add the corrected cases as examples (`case_examples`,
   `add_example`) and try the draft on them before asking anybody to apply it. Tell the user what the problem costs a
   month, what the draft changes, how its exam went, and what it should save. Once the change has run, `get_problem`
   says whether the problem is gone, and `get_change` says how the change works since it was applied (`watch`: the
   share before and since, better, the same or worse, and what it saves or loses a month). One that made things worse
   becomes a problem of its own, with a draft that puts it back.
   The installation's own agent may have been there first: a problem's `findings` say what the cases have in common,
   which cases show it, what is missing and what to do next. Start from the newest finding instead of reading the
   cases again. With `next: new workflow`, its `newWorkflow` outline is what to build: take the events it starts on
   and the operations from `list_connections`, build the steps from `list_blocks`, `check_workflow` it, and propose it
   as a `workflow` draft in Test run (`shadow: true`) with `problem` set. A draft declined before says why
   (`declinedBecause`): do not propose the same again.
9. **A case an agent handles towards a goal.** `get_case` gives such a step under `leads`: the goal, what it waits
   for, its limits, and the journal of its moves with the agent's reasons, results and costs. A question it asked an
   employee waits in `list_questions`; answer one (`answer_question`) only with the user's own answer. To build such a
   workflow, use the step “Agent handles the case” from `list_blocks` with an agent, a goal, a checker that reads what
   shows the goal, and limits, and propose it in Test run.
10. **A new workflow from a description.** When the user describes work in plain words, `draft_workflow_from_description`
   makes the whole thing as one draft (the workflow in test run with an agent that handles each case, its agents, its
   approval rules) from what the connections already offer; read it with `get_workflow_launch`. Say what it holds and,
   when something is `missing`, that a person will be asked to do it until a connection offers it. Try it with
   `try_workflow_draft`, then the user applies it under Changes. Where other workflows take messages of the same
   connection, `routing` says which of them it takes (rows of Who takes new messages applied with it) or what the
   assistant asks; set the senders the user names, or take the rows out, with `set_workflow_draft_senders`.
   `get_workflow_launch` with `workflow` says how long it took to launch.
   **Work done once becomes permanent.** When the user accepts work you did together and says to keep doing it:
   1. Put the **card** together from this conversation, the finished files and what they corrected: the work, when it is
      done (by time or by what comes in), done when, sources, what not to take, what to ask, what may be done alone, only
      with approval and never, the checks, the accepted results and the corrections as rules for next time. Only what the
      user said, did or accepted; ask for the rest, a few questions at a time. Sending, paying and changing something
      outside go under approval unless the user said otherwise.
   2. Match each source to a read of `list_connections`. Where none covers it, leave `connection` out: a person is asked.
   3. `check_work_card` sends nothing. Show its `show` whole and word for word, what is `notCovered` first, then each thing
      in `privateData` with the question whether it goes, and ask them to read the whole card for what no search finds: never
      say that nothing private is in it. Take out what they say, and check again. A password or a key never goes (`problems`).
   4. Only after their yes to that very card: `make_workflow_from_card` with its `shown`. A yes to the idea, or to an earlier
      card, is not a yes to this one.
   5. Read `get_workflow_launch`, say what the draft holds and what is `missing`, and try it. Once a person applied it, the
      workflow is what counts: the card stays as where it came from and is not edited; what changes goes through drafts.
   An accepted result of a later time done by hand goes the same way: `check_outside_example` sends nothing, show its `show`
   whole, and only after the yes to it `add_outside_example` with its `shown`.
   **The final file after handover.** When the user changed a document by hand before handing it over, offer to give it back:
   `compare_final_file` shows what differs from the file the case made. Go through every difference and ask: from now on,
   or only this once? Never decide it for them, and never take silence for a rule. Send their answers with
   `decide_final_file`, and say what its `words` say; where nothing is drafted by itself, offer to propose the change.
11. **Keep it general.** Express the business through these parts. Do not invent special fields or hard-code one
   customer's data in a process: put values in settings, wording in texts, decisions in rules.

## The working cycle: criteria first

A workflow an AI writes in minutes can be trusted only when it is shown to do what the business needs, on the cases
that matter, before it goes live. So every new workflow and every change of one goes through this cycle:

1. **Understand the task.** Read what is there (`get_workflow`, `get_scenarios`, `list_connections`) and ask the user
   what they need, in their words.
2. **Write the acceptance criteria and have the user confirm them.** A table, one row per situation, in business words:
   "situation → what it must do", including what it must never do and when a person decides. For example: "The
   customer is not in the CRM → nobody is written to, a person looks"; "A flight is wrong → it is corrected, only once
   a person approves". Cover the usual case, each refusal of a system, each choice and each limit. Show the table and
   build nothing until the user has confirmed it.
   Then read what the workflow is obliged to have checked (`get_obligations`: with `workflow` for what is live, with
   the draft's `changeId` once it is proposed). The installation works it out from what is published: every end, way,
   refusal, approval, row of its rules and agent's outcome that holds a change back. Aim the scenarios at those whose
   state is “not checked”: a workflow is not ready to go live while one is, because only a live run would show what
   it does there. Rows only shown never hold anything back. Bring the user situations the table missed.
3. **Turn the table into scenarios.** One scenario or more per row: the event that opens the case, what each system
   answers (`answer`, or `refused` with how it refuses, and with `reason` for a refusal the operation names under
   that status, such as `{status: REJECTED, reason: SIGNED_OUT}`; the check refuses a reason the operation does not
   name there and says which it does), how each agent behaves (`decides` as written, or `real: true`
   at its cost, with `mostCost`), what people say, and under `expect` what the row says: how it ends, the actions done
   and never done, the approvals asked, the values held (a cost alone checks nothing). A read nobody answers fails the
   scenario, and so does an agent the workflow asks that the scenario does not name (it is never asked in its place),
   so say what every system gives and how every agent behaves; give `check_scenarios` the workflow's plan so it finds
   such gaps. Of several answers that hold after actions, the one after the action taken last answers (an order made
   and then cancelled reads cancelled). How to play each agent and what to expect:
   - An agent a step asks to decide: `decides`, what it concludes, in turn.
   - An agent that handles the case towards a goal: `moves`, its moves in order, each with the `reads` it makes first
     and one of `action`, `write`, `wait`, `ask`, `remember`, `plan`, `done` or `handOver`. Asked for more moves than
     are written, the scenario fails, so end on `done`, `handOver` or `wait`. Its checker is named too, with `checks`
     (`accepts`, `remarks`), or the scenario fails there. One that handles the case through blocks its step describes
     can only be asked for real.
   - `real: true` asks it on its model, at its cost: only where the row is about what the agent itself judges, with
     `mostCost`.
   - A row about the order of things ("it reads the order before it cancels it"): `actionsDone` with `inOrder: true`.
     "No person is bothered": `neverAsked` (operations, or `any`). "It looks the customer up once, not every time":
     `readsDone` with `times` (`0`: never).
   - A row about which events the workflow takes ("a refund does not start it", "a message from a supplier is not
     its business"): `expect.opens: false`. Nothing runs then, so beside it only `neverDone`, `mostCost` and `covers` may be
     said; a row about what the case then does is a scenario of its own. `opens: true` makes sure the event does
     start it; left out, the scenario runs whether or not the event would open a case live.
   - A row where the person who approves changes the action ("the manager lowers the refund to 450 and approves"):
     `people.approvals` with `{approve: {changes: {amount: 450}, reason}}`. The action's rules judge it again with the
     values changed; a value the action does not have, or one the rules never allow, fails the scenario. With the
     plan given, the check warns about a value the workflow does not give that action, where it can tell.
   - A row where a person takes the case over from the agent ("the operator steps in instead of answering"):
     `{takesOver: true}` among `people.answers`, in place of that answer; `people.takesOver: true` has a person take
     it over whenever the agent asks with no answer left, or hands it to people. The step then leaves by the way the
     workflow draws for a case taken over, or the case ends with the person (`ends: person`).
   - A workflow that runs other workflows is tried with them, in one world: name the agents and answers they need too,
     and expect what they do as the case's. A workflow only run by others is tried on its own with `situation.given`,
     the values the running step would hand it.
   - A case that works on documents: give its files by name, with the text of each page (`pages`), the pages that
     could not be read (`unreadPages`), why reading failed (`failed`), or that reading never finishes (`neverRead`);
     a file with none of them is kept as it is, unread. The files the case starts with go under `situation.files`
     (the workflow reads them as `event.files`); a file given on the way, such as a document a step composed, is
     read as `world.files` says under its name. A step or an agent that lists, searches or reads a page of the
     case's files (`documents.list`, `documents.search`, `documents.page`) is answered from those pages, unless
     `world.connections` answers it otherwise. Nothing reads a real file.
   - A row that depends on a detail of the installation (a rate, a limit, an address): `world.settings`, by key, as
     the workflow reads it. It holds for that scenario's run only and changes nothing of the installation; a detail
     not named is as the installation has it. The check warns about a key the workflow does not read.
   - What a scenario is meant to check: the ids of those situations under `expect.covers`. A run that does not go
     through one fails the scenario, so a scenario that misses its aim cannot pass by accident. Only one that also
     says how the case ends (`ends`, `outcome`) or whether it opens (`opens`) counts as checking them. One ordinary
     scenario covers many situations; then one per refusal, decline, unanswered approval and agent's outcome. Give
     `check_scenarios` the `workflow` (or `changeId`) so it warns about an id the workflow does not have.
   - What an agent meets by itself is listed apart (`notCheckedOfAgents`). A read an agent, a helper or a checker
     makes that is refused or gets no answer (`agentRead`) is one situation for each agent and operation, whichever
     steps ask that agent, listed agent by agent with the ids under the operation read. Say it as the agent's read
     (“the agent “X” reading …”), not a step's. An action it takes that is refused, gets no answer, or is approved,
     declined or left unanswered by a person (`agentAction`) belongs to the step that takes it and is listed step by
     step. Cover them with scenarios where the agent makes that read (at any step that asks it) or takes that action,
     and `world.connections` (or `people.approvals`) answers so. A calculation that stops with an error nothing catches (`stopped`:
     not calculated, not balanced, denied by a person) is covered by a scenario where it does.
   - A situation no scenario can reach (the real system going down in a way no answer shows, a step put together of
     blocks): say so to the user. Marking it as one only a live run can show is a person's decision, never yours: an
     access token is refused. Somebody with the right “Applies changes despite scenarios” marks it in the Control
     Center, saying why; name who (`get_obligations` says it). A mark whose situation the workflow no longer has is
     gone (`marksGone`, with what it said and why it was made): tell the user.
   - The installation also reads the drawing itself, without running it, and asks **questions about how it is
     drawn**: a refusal that goes on as if the system had answered, a value worked out and never used, a missing
     value quietly replaced by a fixed one, an action that may have been done taken for one that was not, an agent's giving up sent the way of an outcome, a wait with no time
     limit, a value set only on some ways. `get_obligations` lists what refuses publishing (`refusesPublishing`), the
     questions open (`questionsOpen`, with the situations they concern), those a person said are as intended, and
     those only shown (money, waits nothing can limit yet). Deal with the questions before writing scenarios: a
     scenario does not answer one, since it may expect the wrong thing. Show each to the user and offer the change of
     the drawing that makes it no longer arise. If the user says the drawing is right as it is, saying it is as
     intended is a person's decision, never yours: an access token is refused. Somebody with the right “Applies
     changes despite scenarios” does it in the Control Center, saying why; name who. Never write that reason for them,
     nor the reason for applying a change despite its scenarios: ask, and pass on their own words.
   - **A missing value quietly replaced** (`quietlyReplaced`): a value a connected system, an agent or a person gave is
     missing, and a fixed one takes its place, at any step and however it is written (`values.none(X) ? 0 : X`,
     `X == null`, a sum that counts a missing value as 0, a formula of a calculation). It is followed through what is
     worked out of it and into the workflows the case runs, and asked about only when it reaches a calculation, a
     choice, rules or an action while the case ends as if nothing were missing. Each value is answered for by itself
     (`values`: which one, what is taken instead, where it goes): some may be as intended while the rest stay open. The
     honest ways are a way of its own, a person, or saying it in the result.
   - **What happens without a value** (`missing`) the installation tries by itself after each scenario that passes: the
     same case again without each value something depends on. Never write a scenario with the value missing for it. What
     came of it is said value by value (`withoutAValue`). Open: the result changes and nothing says why; it is said only
     in what goes out, not in how the case ends; it is missing from what goes out, without a word; it could not be tried,
     or no scenario that passed gives it. Change the workflow for the first three; for the last, add a scenario that
     gives the value. Not open, and not proven either (`notShown`): the case notices that something is wrong but does not
     say what is missing (show the user, and let them say whether that is enough), and the scenario cannot tell (add one
     that gives another value). Told, or nothing changes: settled.
   - **What the owner says about the data** (`get_data`) is what decides whether a missing value was handled rightly:
     whether that is right is the owner's to say, never yours to guess from how the result looks. Each line has a name in
     the owner's words, the values it is about (by the step that gives them) and one answer: `required` (the case stops
     or goes to a person, who is told which value is missing), `mayBeReplaced` with what (a fixed `value`, another value
     `from` a step, or `leftOut`, with the owner's words) and said in the result, or `doesNotMatter`. A line comes to
     `holds`, `broken`, `not shown` (with what would show it) or `undecided`; a value in no line is undecided. Show the
     broken lines first, with `why`, then what is left to settle (`toSettle`: a replacement said only in words never
     holds), then the undecided values by step. You may propose lines and their answers (`check_data`, then
     `propose_data`, or `write_data` into a solution), saying why you suggest each, and the owner decides. **You never
     confirm a line, not even on the owner's word**: the installation refuses every access token. Show each line as it
     is worded and send the owner to the Control Center, on the workflow's data, to confirm it there. Only a confirmed
     line holds a change back, and a value a confirmed line answers for is no longer asked about as a situation or a
     question. A solution installed from a folder brings its lines confirmed, so whoever installs it answers for them:
     never install one whose lines the owner has not read.
   - **A line is about values the workflow uses, by the names it uses.** Take them from the step's real output (its
     drawing, or `theWorkflowUses` after a run), never from how the owner calls them: the owner's words are the line's
     name. A step that asks an agent gives `reply`, `summary`, `outcome`; what a case began with is `<workflow>/start` with
     the event's own names. A line the check cannot follow comes as `cannot be checked here`, with why; one more scenario
     does not help, only correcting the line (`theWorkflowUses` lists the names), and a run lists them in
     `dataNotChecked`. **Never call a workflow ready while a line cannot be checked**, however many scenarios passed:
     tell the owner which line it is and why. Say too what stood in a value's place (`inItsPlace`) and which steps it goes
     to (`goesTo`). A line may be broken by how the workflow is drawn, with no scenario to show. After the installation
     was upgraded, run a workflow's scenarios as it is live once before you change it: until then nobody can tell
     whether a line was broken before.
   - **A value has to come whole, and from the source confirmed.** `lostOnTheWay` says that a required value reaches a step
     cut: pass it on whole, never tune a length until the check is quiet. `notKnownWhetherWhole` says why that could not
     be compared (it is told in other words, or only a part is taken): tell the owner, it is no fault by itself.
     `movedToAnotherSource` says that a confirmed line's value now comes from elsewhere: show the owner the old and the new
     source; a person confirms the line again, and until then the change is held.
   - **How far an agent may move a calculated result is the owner's number.** A workflow whose agent judges values for a
     calculation is not ready until three things are so, however many scenarios passed: the owner named the results that
     matter and how far agents may move them, a person confirmed it, and it holds (`get_reach`: `ready`). Ask in plain
     words, showing what `get_reach` with `step` and `results` says of those results now: "All that the agent judges can move
     the price by 12%, from 88 to 112. How far may it?" `toPropose` lists only the first few names a line could take: ask the owner
     what the result that matters is called and look for it with `find`, never pick one from the list yourself. **Never make the number up**, never take the present figure for it,
     and never offer one for them to nod at. Then `check_reach` and `propose_reach`; the owner confirms the line in the Control
     Center, on the workflow's checks. **You never confirm it, not even on their word**: the installation refuses every
     access token. Say with the figures what they rest on (`restsOn`: the calculation's one example), and where a mistake in
     what is only read costs most.
     When it does not hold (more than agreed, without limit, or not to be told), there are three ways out: a rule works the value out
     instead of the agent; narrower bounds with a real stop, where a value outside does not go on into the calculation (a
     remark is not a stop: `caseStopsOutside`); or a person looks at the value first. Offer these, and change the
     workflow as the owner chooses. **Never on your own idea** raise the tolerance, take a line away, take the mark `judged` off a
     value or call it read, or have the change applied anyway: each only makes the check quiet. If the owner asks for a wider
     tolerance themself, propose it and say what it lets through (`changesWhatWasConfirmed`).
     Numbers under `takenAsRead` nobody said are judged or read: ask which the agent judges, and mark those in the calculation.
     A choice an agent makes itself (which method, which of several) is under `choicesNotChecked`: tell the owner in so many
     words that nothing checks how wrong it may come out. `cannotTell` means an installation of an earlier version: say
     that it cannot tell and holds nothing, not that all is well.
   - **Five rules every case keeps** come with the platform; nobody writes or confirms them. Each run of the scenarios
     judges them: no request is lost, at most one answer to a request, the answer goes to whoever asked, “done” is said
     only after confirmation, and nothing goes out without the approval it needs. Beside each scenario that ends as
     meant, each action that went out is run once refused and once unanswered. `get_data` and each scenario's result
     say each rule as `holds`, `broken`, `not shown` or `does not apply`, with why and the scenario that showed it; a run
     says a broken one first. Change the workflow so that it holds; a change that breaks one the live workflow kept is
     held. A rule's words name whoever wrote a message by its conversation, or say “whoever wrote”, when the message
     names no sender; pass them on as they are. Say what they cannot see (`rulesCannotSee`): two different final answers from two steps, what a connection
     never passed on or delivered twice (only its own check against a stand-in shows that), and anything that needs
     reading what was said.
   - **A system that does not answer** is one of two things in a scenario's `refused.status`: `UNAVAILABLE`, nothing was
     done (a read, or an action that certainly did not reach the system); `NOT_VERIFIED`, for an action only, it was sent
     and nobody can confirm it was done, so it counts as done. Try both where an action matters. A read whose refusals
     lead on while no answer stops the case (`unansweredStops`) is settled by drawing a way out for exactly UNAVAILABLE,
     never by a scenario.
   - **What an agent writes** and the workflow sends out is looked at with `expect.words`: what has to be in it, what must
     not, and that every number in it was given (`numbersFromGiven`). It checks the agent only when the agent is asked for
     real. An agent that meets a situation it may not decide alone concludes `SITUATION` (`situation`: kind, blocker, tried,
     proposal).
   `check_scenarios` until `canBeProposed`, then `propose_scenarios` (or `write_scenarios` into a solution).
   Scenarios you write are suggestions: only scenarios a person approved hold a change back. You never approve criteria
   yourself. **Approving needs the person's explicit word, every time:**
   - Show the user each scenario in full as it is worded now (`get_scenarios` with its name in `names`): what starts the case, what the systems
     and people answer, what must and must never come of it. A list of names or a summary is not enough.
   - Ask plainly whether they approve these scenarios, naming them, and wait for the answer.
   - Only after a clear yes for those names, call `approve_scenarios` with those names alone and their answer, quoted as
     they wrote it, in `userWords`. If they approve some, pass only those. An unclear answer is not a yes: ask again.
   - Never on your own initiative, never from an earlier yes or a general one (“go on”, “do it all”, approving the
     criteria before they were written as scenarios, agreeing to apply a draft), and never for a scenario the user has
     not seen. A scenario reworded since is shown and asked about again.
   - Scenarios of a workflow that is not live yet are approved in the same step as it goes live (step 7).
   - If this access may not approve, the answer gives a link: pass it on as it is, so that the user, or whoever holds the
     role “Approves scenarios”, reads the scenarios and approves them in the Control Center in one click. An administrator
     may instead give the access the right to approve on a person's word; say so, and do not press for it.
   Scenarios that come installed with a solution or a configuration archive arrive
   approved, on purpose (whoever ships them vouches for them); proposed as drafts, they wait for a person. Taking an
   approval back lets changes through, so only a person can do it, in the Control Center, with the right to apply
   changes despite scenarios and a reason: an access token is always refused.
4. **Build the workflow** with the builders (`check_workflow_plan`, then `propose_workflow` or `write_workflow`).
   Offline the plan check refuses what the installation would refuse to publish (a value read before anything sets
   it, a connection's value no step reads, a detail a read's declared answer does not have) and warns of a value set
   only on some ways; reached, the installation reads the drawing too (`installationSays`), and a proposed draft says
   how many questions are open (`notReady`).
5. **Run the scenarios and fix until they pass.** A run on the workflow's draft also runs a draft of its scenarios
   waiting beside and says how it changes the criteria (`criteria` in `get_scenarios` with `changeId` and in the run:
   what it adds, rewords and removes). Show the user that change. Only scenarios a person approved count: a run is
   evidence of the new criteria only once their draft is applied and a person approved them; for a draft of a workflow both
   happen in the step that makes it live (step 7), so until then say that nobody approved these criteria yet. Say what a run should cost
   (`get_scenarios` with the draft's `changeId`: `estimate`, and the limit a run stops at); agents asked for real cost
   money. When it costs anything, or nobody can tell, run only once the user agreed (`costAgreed: true`; without it
   `run_scenarios` starts nothing and says the cost). Then `run_scenarios` with the `changeId` runs them on exactly what
   it would make live, on a copy rolled back afterwards: nothing is sent, no system is called. A run goes on in the background: `run_scenarios` follows it for up to a minute, then says how far
   it got; follow it with `get_scenario_run` (what it is doing now, why each scenario that did not go as expected did not, the names of those
   that did; short enough to ask for as often as needed),
   or stop it with `stop_scenario_run` (it stops at once and passes nothing). A scenario that could not be run (the
   spending limit reached) fails. One whose event opened no case ends as not opened, with why in `said`. Read each
   failing one (`said`, `differences`, then `get_scenario_result` with the run's id and its name for its `steps`: the
   steps and each way taken between them, from → to with the way's name; with `brief` only what the agents said and what
   would have gone out), fix the workflow, not the scenario, and run
   again. A set of scenarios too large to pass as an argument is written to a JSON file and given by its path
   (`scenariosFile`); a large payload of a draft likewise (`payloadFile`).
   Say what the run cost (`spent`). `get_scenario_result` says which situations a case went through (`covers`), and the
   run says how many the approved scenarios still leave not checked (`coverage`, with the first of them in words): write
   scenarios for those too, or tell the user why not.
6. **Show the evidence.** Give the user the run itself: which scenarios passed, which did not and how they differ,
   which of them a person approved (`approved`, `approvedByAPerson`; only those hold anything), what the run cost, and its
   id (`get_scenario_run`). Never say "I checked it" or "it works" without a run that shows it.
   Say also what the scenarios do not cover, such as the real systems' answers: a case in Test run shows that.
7. **Apply**, on the user's explicit word, once the run on that draft passed and nothing it is obliged to have
   checked is left not checked (`apply_change`). `propose_workflow`, `propose_solution` and `propose_change` say how
   many situations are still not checked (`notReady`), and `apply_change` applies nothing while some are: show the
   user the list and offer to write scenarios for them; only if they still want it live, having seen them, pass
   `uncheckedAgreed: true`. Where the answer says first that how far agents may move a result does not hold, that agreement
   does not settle it: show the user the result and the ways out, and ask for nothing else until it holds. Whether it is then applied is the installation's to say: with approved scenarios that
   passed, it holds such a change back itself. Apart from that, the program you run in (Claude Code, for example) may
   ask the user to allow the call of the tool, or not let it through: that is the program's own permission, not a refusal
   of the installation. Say which of the two it was; the user allows the call in that program, not in the Control
   Center, and you do not look for a way around it. Switching a workflow
   from Test run to Live is a change like any other and is held back the same way: the refusal names who may apply it
   anyway, with a reason (`despite`). A workflow with no
   approved scenarios goes live with a warning that nothing checked the change (`tellTheUser` in the answer): tell
   the user, in those words.
   **A new workflow goes live together with its scenarios.** Nothing can be approved on a workflow the installation does
   not have yet, so do not apply it first and do not apply the draft of its scenarios on its own. Once the run on the draft
   passed, show the user what the workflow does and each scenario in full (`get_scenarios` with the draft's `changeId`
   and `names`), say what that answer says goes with it (`stillOpen`, `notShown`, `alsoLiveNotApproved`, `takenAway`,
   `goesLive`), and ask one plain question: whether they approve these scenarios, by name, and want the workflow live with
   them. After a clear yes to both, `apply_change` with `approve` (those names) and `userWords` (their answer, quoted) makes
   the workflow and its scenarios live and records the approval, all of it or nothing. A yes to only one of the two is not
   enough: ask again. The same step serves any later draft of a workflow or of its scenarios that brings new or reworded
   ones. Approving makes the check stricter, not looser: if the draft is refused, nothing went live and nothing is
   approved; say what holds it, and fix that. When it answers that something would still be open, pass `uncheckedAgreed: true`
   only if the user still wants it live having seen that. If this access may not approve, pass on the link to the draft.

The criteria the user approved are never changed to make a run pass. If a criterion itself turns out wrong, say so,
and change it only as a separate draft of the scenarios (`propose_scenarios`) the user agrees to, with the reason in
its note; a person approves the new wording again. An approved scenario that does not pass blocks applying: the
installation refuses the draft until its approved scenarios pass on exactly that version, and the refusal names who
may apply it anyway (the role “Applies changes despite scenarios”). Only such a person may, with a reason that is
kept in history (`despite` of `apply_change`, only on the user's explicit word and in their words); an access token
never can. Tell the user who may; never ask them to override so that you are done.

## The first version of a new workflow

A new workflow has nothing to be compared with yet, and every run on a real installation costs the user a round of
applying drafts, starting programs and reading cases. So the first version is made right before it is run:

1. **Ask what is usually forgotten.** Besides what the user tells you, ask, as far as it applies, and never fill in an
   answer yourself:
   - What comes that is not a text message: a voice message, a picture, a file, a sticker, an edit of an earlier message?
   - Does it also come from groups, and is the assistant to answer there, or only one to one?
   - What if the customer writes again while their case is still open? Today the second message is only noted on the
     case: it opens no case of its own, and a step that does not wait for it does not read it. Say so, and agree what to do.
   - Who is told when a case stops, and how soon does somebody have to look?
   - What is to happen when a system does not answer: wait, go on without it, or a person? And when an action may have
     been done and nobody can confirm it: who looks?
   - What is to happen when a value is missing (no weight, no price, no address)? If going on is right, what does the
     result say about it?
   Then **agree on it before building.** Before the first draft, agree with the user, in their words and on one page: what opens a
   case and for which subject; what "done" is and how it is seen in the system; what must never happen (sending twice,
   acting on a subject somebody else is already working on, spending more than a limit); which steps need a person and
   who that is; what was answered above; what each connected system answers when it refuses; and which test data and stand-in systems the first
   runs will use. Ask what you cannot find out yourself, a few questions at a time, and have the user confirm the page.
   Build from that page; when it changes, say so.
2. **Say what you checked and what you guess.** A fact the user is about to act on (choose an option, ask somebody for
   access, create test data) is marked as checked, with where you saw it, or as an assumption, with what it rests on.
   Check it in the record that shows it directly before the user decides, not after.
3. **Build only with these tools.** Make every connection, workflow, table of rules and solution as data with the
   builders here and check it with their checks. Do not write your own scripts that build, check or patch them: two
   copies of a workflow drift apart. When a tool cannot say what you need, tell the user what is missing instead.
4. **Walk every way before proposing.** Besides `check_workflow_plan`, go through the plan by hand, step by step, for
   the way things go well and for every error way and every choice: what each step reads (an agent's values only as its
   claims give them, a value in the form the next operation takes it, such as a file's name), where each error code
   leads (an action the rules send for approval ends with `APPROVAL_REQUIRED`, and that way leads to a person's
   approval, never to a refusal), and that every way ends. Make an agent give a value exactly as its source shows it
   (the platform checks the quoted words against the source) and change its form in a later step. Examples come only
   from cases a person judged, so a new agent has none yet: after its first test case, check what it gave with
   `list_weak_values` and `explain_value` before the workflow goes further. Tell the user which ways the first run
   will not reach.
5. **Go through the working cycle.** The page of step 1 becomes the table of acceptance criteria the user confirms;
   the scenarios made from it are run on the draft and pass before it is applied (the working cycle above). A fix of a
   workflow the installation has is one draft: it keeps Test run or Live as it is.
6. **Plan the test on real systems with the user.** Scenarios answer for the systems; they do not show what the real
   systems answer. For that a workflow runs in Test run, where actions are recorded, not carried out, so a case stops
   at the first step that needs what an action answered. Say so before the first run, and agree how the test goes: on
   stand-in connections (themselves checked with `check_connection`), with the workflow limited to the test subject
   (`startWhen`), switched off until the test, with a daily limit for AI.

## Building a connection, a workflow or a solution

Configurations are built as data and checked against the schema (what a configuration may say), never written by
hand. The answers say which schema they were built on: the installation's, or the copy the plugin carries when no
installation is reached (then the installation checks again when a draft is proposed).

- **A connection**: `connection_kinds` (is it of a known kind? then it offers what every one of the kind does),
  `connection_contract` (what routes rely on), `camel_components` and `camel_doc` (a component's address and options,
  an EIP, a language), then the description as an object shaped like connector.yaml and the routes as a list shaped
  like Camel's YAML DSL. `check_connection` until `canBeProposed`, then `write_connection` into a folder, or
  `propose_connection` as a draft. Every connection is put through a set of situations against a stand-in of its
  system before it ships: the system refusing, finding nothing, not answering, answering something that cannot be
  read, refusing the sign-in, a command repeated with the same key, each refusal it names, every argument reaching the
  system whole, and its events arriving whole, once, told apart, and not lost when the platform cannot take them or
  receiving stops, many at once and across a restart too. A command that sends files of the case (attachments) says which argument takes them: `takesFiles: {files: {mostMb: 20}}`; whoever acts names files of the case by id or name, never an address, and a route finds each fetched, under `path`. Read it as the
  route in `connector-contract.json` does (`takesFiles.example`: `path` into the body, `convertBodyTo` `java.io.File`, then the request).
  Say `takes` beside it, such as `takes: 3m`: fetching the files is part of the call and has a third of its time. A setting that changes
  the limit (`setting`) goes under `optionalConfiguration`. In the stand-in give the files by name under `arguments` and leave them out of `request`.
  A command whose repeat is not harmless says `repeatable: false`; what cancels one goes inside `redo`
  (`{kind: creates, undo: {operation, arguments}}`), never beside it. What a source of events also receives and does not
  pass on is named under its `leavesOut`, in words for the people who choose the events. Write its stand-in
  (`standIn`, kept as stand-in.yaml beside connector.yaml) from the system's documentation, with made-up values only:
  what the system answers each operation, what it answers the same change twice (`twice`; unsaid, it is taken to do
  it again), what each request has to carry (`request`, with `${arg.<name>}` where an argument goes, files left out), how it gives its
  events (`events`: ordinary ones, those not supported, and `batch`, many at once), where it takes a repeat key (`idempotency`), how it refuses a sign-in, and what it answers for each named
  refusal. `check_connection` checks it and says in `contractSet` which situations will run and which stay unchecked
  until the stand-in says what they need. **A connection that tells of events does not pass without `batch`**: a route
  that takes only the last event of an answer, or moves its cursor one place too far, works with each event tried alone
  and loses messages in use. Give three ordinary events (two about one subject). For a system that calls the
  connection, `batch` is then written for you (`batchWritten`: hold it against the documentation). For one that is
  asked, read in its documentation from which place it gives events and how many at once, and say only that,
  `batch: {from: {query: offset, first: "${41+n}", forgets: true}, limit: {query: limit, most: 100}}` (`first` when it
  gives the event at that place too, `after` when only later ones); the rest is written. Never describe it kinder than it
  is, and never guess: `left` says what is missing. The installation's check also gives each event again without each
  part of what the system says, and an event then lost fails: let it through with nothing there. Only where the
  documentation says the system always sends a part, say so with the page under `alwaysSent` of the source
  (`items[].customer.email: "<page>: email is required"`, named as the check names it); never to get a check green. In the routes hand over every event of the answer, oldest first, with
  `nextCursor` exactly after the last of them. A system that does not let the connection in (a wrong or withdrawn key) is
  refused with `Refusal$NotLetIn` in words that send the person to the connection's settings: the caller is told the
  settings need fixing, never "refused" or "try again later". `propose_connection` sends the stand-in with the draft;
  leaving it out keeps the one the connection has, and only `removeStandIn`, on the user's word, takes it away. The
  installation then runs those situations itself, whenever files are drafted or kept, and a change whose files failed
  one is held back. `check_connection` (with the draft's `changeId`, or without for the files the connection has now)
  passes on how that came out: tell the user first what failed, operation by operation in `standInCheck.failed`'s
  words, then what could not be tried; `forTheRoutes` is for you, what to change in the routes in the names they are
  written with, and never for the user. `list_connections` says in `standInChecked` how each connection's check came
  out. A change held back by a connection's check says whether it is still being checked (apply it again in a minute
  or two), could not be checked at all, or failed (fix the routes as check_connection says and propose them again).
  Settings are named `{{key}}` and listed under configuration, never written in.
  After it is applied, a person enters its settings and starts its program on the connection's page the first
  time; later changes of its files start a running program again by themselves (`program` in apply_change's answer).
  A connection that answers requests from outside (pages people open, webhooks another system calls) says
  `serves: http`: its routes start at `platform-http:/<path>` and are reached at
  `<installation address>/connections/<name>/<path>` (`pagesAt` in apply_change's answer). Write a page's links
  relative, or with the prefix the header `X-Forwarded-Prefix` gives; ids with a slash go in the query, not the path;
  uploads are multipart or `application/octet-stream`, not a web form. A route without `serves: http` that starts
  at `platform-http:` is refused by the check. An action the system refuses in ways a workflow should tell apart
  (signed out, changed meanwhile) names them under `refuses`: `{status: NOT_FOUND|REJECTED, reason: SIGNED_OUT, when:
  "the account was signed out of the system"}`, each reason once within the action, with `when` in words a person and
  an agent act on (UNAVAILABLE has none). Name only refusals that call for different handling. A route gives the
  reason with the refusal; one the action does not name under that status is dropped and the caller gets the plain
  refusal. An event or an operation's answer may bring files (`files`: each
  `{name, contentType, content}` in Base64 or `{name, url}` on the internet): each becomes a file of the case, and
  the workflow reads it as `${event.files[0].id}` or `${<result>.files[0].id}`. A call paid by itself says its cost
  as `usage.costUsd`. The program's helpers (`connection_contract`) compose a .pptx or .docx from a template
  (`documentComposer`; a reader of documents offers it as `documents.compose`), read a sheet of an Excel book as rows
  (`workbook`) and the text of a web page (`webPage`).
- **A workflow**: `workflow_parts` (the blocks, their fields and how they end; what else a workflow may contain), then a
  plan: steps that are blocks, choices, values worked out, approvals, other workflows run and ends, with `next`,
  `onError` and timers. A step that calls an operation naming its refusals may catch each by its code,
  `<STATUS>_<REASON>` (`REJECTED_SIGNED_OUT`), under `onError`; the check lists the codes it does not catch, which
  end where their status does (or stop the case when nothing catches that), and refuses a reason the operation does
  not name. Catching `REJECTED` still catches every rejection not caught by its own code.
  **No answer** has codes of its own. `UNAVAILABLE`: the system did not answer and certainly did nothing. `NOT_VERIFIED`: an
  action may have been done and nobody can confirm it. `"*"` catches any error but `UNAVAILABLE`: where that is not caught by
  name, the case stops. On a step that takes an action, draw `NOT_VERIFIED` beside `UNAVAILABLE` and lead it to a person or
  to a look in the same system; only the way for `UNAVAILABLE` may repeat the action or say it was not done.
  **A missing value** replaced by a fixed one is a problem of the plan, with the ways to treat it honestly (`waysOut`). Show
  it to the user and change the plan. Only if the user, told what happens, says it is meant, write
  `meantToReplace: [{from, value, with, why}]` on that step, with `why` in their words: never make the reason up, and never
  offer one for them to nod at. The installation asks about it all the same, and a person answers it there.
  `check_workflow_plan` until `canBeProposed` (give the solution and connections being built, so their agents, texts, rules and
  operations count), tell the user what is `left`, then `write_workflow` into the solution's folder or `propose_workflow` as a draft: a new workflow in
  Test run, one the installation has in Test run or Live as it is.
  Say on the steps that do a person's work how long it takes (`byHandMinutes`, `byHandRole`). On a `handleCase` step whose cases a person finishes by hand, say what that person does
  (`forPeople`, one sentence that starts with a verb): the Inbox shows it as what to do.
- **A workflow made of parts**: a step `{id, name, run, give, takeBack, next}` runs another published workflow inside
  the same case and goes on when it ends, so a case is built of parts changed one by one (gather → the method a table of
  rules chooses → report). `run` is the workflow's key (as in solution.yaml, not its processKey), or a value an earlier
  step gave, such as `${decision.method}` after a decide step: then every value it can take has to be a published
  workflow, or the case stops there. The workflow run knows only what every case starts with and what `give` hands it
  (`{its name: a value here by name, or "${...}"}`); its own plan lists those names as `given` (`["valuation"]`), so its
  steps may read them from the start. Only what `takeBack` names (`{name here: name there}`) comes back, and only when
  the workflow run ended well, so take back what later steps read. What makes the case the case (`caseId`, `caseType`,
  `tenantId`, `subjectType`, `subjectId`, `eventType`, `event`) is carried by itself and is never handed over or taken
  back. The workflow run belongs to the case: when it ends after a `conclude` or `escalate` step, the whole case ends
  with that outcome and the steps after the running step do not run; the `revenue` it sets counts for the case. Errors of the workflow run end the step: catch them with `onError`. A workflow only run by others
  needs no `startOn`; publish it first (`propose_solution` orders them so). A step runs the version of a workflow
  everybody has (a tenant's own is taken in its place when the case runs), never one only a tenant has. A workflow
  cannot run itself, nor one that runs it again. A workflow other workflows run by name cannot be removed while they
  do: the installation names them. A step of the workflow run is named `<the running step's id>/<its own id>`
  (`value/calculate`) in the case's commands, history and values, “Value the company › Calculate” on its screens; a
  case done again from such a step starts again from the step that ran it. A workflow with such a step is not yet tried
  on examples (exams, `try_workflow_draft`): try each workflow it runs on its own, and the whole on a case in Test run.
- **A calculation** written line by line: its lines as data shaped like calculation.schema.json; `check_calculation`
  until `canBeProposed`, then `write_calculation` into the solution's folder, or `propose_change` kind calculation. A line of
  words (a company's name, a country, a ticker) is `type: text`: given by the step, one value, never a check or an
  assumption; a workflow reads it back as words. A given number an agent judges, not reads, is marked `judged: true`
  (in an Excel model, a number the business keeps in it is `assumption: true`), one it reads `judged: false`. Whatever is not
  marked is taken as read, and how far it moves the result is held against nothing: `left` lists such numbers. Ask the user which are
  judgements; do not decide it from the name.
- **How far agents may move a result**: `{reach: [{name, step, results, within}]}`, one line for a step that works out a
  calculation; `within` is `{share: 0.1}` for 10% or `{amount: 500}`, only as the owner said it, and left out until they do.
  `check_reach`, then `write_reach` into the solution's folder (reach/<workflow key>.json, named under the workflow's entry as
  `reach`) or `propose_reach` with every line that is to stay. Installed from a folder, a solution brings its lines
  confirmed: never install one whose numbers the owner has not named.
- **A workflow's scenarios**: from the acceptance criteria the user confirmed (the working cycle), as data shaped like
  scenarios.schema.json (`schema` with `file: scenarios.schema.json`): `{scenarios: [{name, about, situation, world,
  expect}]}`, each with a name of its own and at least one thing under `expect`. Operations are named
  `connection.operation`; every agent the workflow asks is named under `world.agents` (`decides` for one a step asks,
  `moves` for one that handles the case, `checks` for its checker, or `real: true`), or the scenario fails there; with
  the plan given, the check refuses a way of playing that does not fit how the workflow asks the agent; files are
  given by name with what reading them gives (`situation.files`, `world.files`), details of the installation for the
  run only under `world.settings`; `expect.opens: false` goes only with `neverDone`, `mostCost` and `covers`; a person may
  approve with values changed (`{approve: {changes, reason}}`) or take the case over (`takesOver`); `mostCost` is in
  dollars. A tenant's own
  version of a workflow carries no scenarios: they are kept for the workflow every tenant shares.
  `check_scenarios` until `canBeProposed`, then `write_scenarios` into the solution's folder (scenarios/<workflow key>.json,
  named under the workflow's entry in solution.yaml as `scenarios`; `propose_solution` proposes them with the
  workflow) or `propose_scenarios` as a draft. A scenarios file in YAML, written by hand, is taken as it is: the
  solution's check only sees that it is there, and it is proposed on its own with `propose_scenarios`.
- **A table of rules**: a plan of inputs (what each column looks at), outputs and rows; `check_rules` until `canBeProposed`,
  then `write_rules` into the solution's folder or `propose_rules`. A workflow's policy is such a table (`policy:
  true`) answering `verdict` (AUTO, NEEDS_APPROVAL or DENY) with a row for every command the workflow can send.
- **A solution**: its folder holds solution.yaml, workflows/, rules/ (DMN), texts/, calculations/, scenarios/, data/, reach/. Write the workflows with
  `write_workflow`, their scenarios with `write_scenarios`, its rules with `write_rules`, then `check_solution` (it never says the solution is ready: pass on everything under `left`) and `write_solution` (what each workflow is obliged to have checked is worked out only once the solution is proposed: then `get_obligations` with each workflow's draft), and `propose_solution` to send
  it all as drafts, in the order they are to be applied. New workflows start in Test run (`shadow: true`); one the
  installation has keeps Test run or Live as it is. What the installation has exactly so already gets no draft and is
  listed under `unchanged`: tell the person only what really changes. A workflow's scenarios in JSON are proposed right after
  it, so a new solution never lands without them; scenarios in YAML are listed under `notProposed`: propose them with
  `propose_scenarios`. Run them on each workflow's draft before it is applied.

Fix every problem a check gives; do not work around one. A problem names where it is and what to do.

## Things the tools refuse on purpose

- Sign-in details of connections (passwords, keys) are never readable or changeable with an access token. A person
  sets them in the Control Center.
- Approving an action that touches a real system (`decide_approval`), answering an agent's question (`answer_question`) and retrying a case act for real. Do them only when
  the user asks for that specific one.
- Approving scenarios is refused to an access token without the right to approve them: pass on the link in the answer,
  where a person approves in the Control Center. With the right, approve only on the person's explicit word for those
  scenarios, quoted. Taking an approval back is refused to every access token.
- Confirming how far agents may move a result, or a line about the data, is refused to every access token, whatever the person
  told you: they confirm it in the Control Center. A change that lets agents move a result further than was confirmed is
  held back; change the workflow, not the line.
- Marking a situation as one only a live run can show, or a question about how a workflow is drawn as intended, is
  refused to an access token: a person with the right does it in the Control Center, saying why.
- Applying a draft whose approved scenarios did not pass is refused, and applying it anyway (`despite`) is refused to
  an access token: a person with the right, whom the refusal names, decides that in the Control Center, with a reason.
  Fix the workflow instead. The refusal says, workflow by workflow, what holds it back (its scenarios, situations not
  checked, questions open) and what to do for each.
- A refusal says what is missing (a right on the access, a problem in the draft, something changed meanwhile). Tell
  the user plainly; do not try a way around it.

## Changes, by kind

`list_change_kinds` says what can be changed and what each kind's `payload` carries; read it before the first
`propose_change`. The usual ones: `workflow` (target: workflow key; fields left out stay as they are live, so
`{shadow: true}` alone is a draft that switches it to Test run), `rules` (`{dmnXml}`), `text`, `agent`, `connection`
(description and routes files; keeping them starts nothing), `settings`, `prices`, `knowledge` (target: the place for a
new entry, `place/entryId` for an existing one). `remove: true` drafts taking something away where the kind allows it.

To undo an applied change, `revert_change` writes a draft that would put back what was there. It undoes nothing by
itself: what is live stays as it is until that draft is applied (`apply_change`, on the user's word). Tell the user it
is a draft still to be applied, as its `nextStep` says (every draft says it), never that the change was undone. When the
same thing was changed again since, it is refused: pass on its words (by whom and when), and offer to put back the later
changes first, newest first, or to write a draft from what is live now that takes out only what that change did. A
draft that puts a change back and was overtaken before it was applied is refused when applied: discard it and put the
change back again from the history.
