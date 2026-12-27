# Inbox and Tasks

**Inbox** collects everything that waits for your decision. **Tasks** shows the work that you and your agents gave to other agents, and how far it is. Both are in the list on the left of Chat.

When something waits for you, **Needs you** appears at the bottom of the rail with the number of things waiting.

<p align="center"><img src="../assets/inbox-approval.png" alt="The window that asks before a task starts, with its agent, model, effort, permission and folder" width="60%"></p>

## Approve work before it starts

Some work does not come from you: another app on this computer sends a task, or an agent in Chat asks to run a team. Such work never starts by itself. A window asks *Start this task with these settings?*

1. Read the task. Check the agent, the model, the permission and the folder.
2. Select **Approve** to start it or **Reject** to refuse. You can add a reason, and the agent reads it.
3. Not sure yet? **Decide later** closes the window. The request stays in Inbox.

You approve exactly what the window shows. If the team or its settings change after you were asked, the request closes and nothing runs. A request without an answer closes after a day.

## What else waits in Inbox

| Section | What you decide |
| --- | --- |
| **Agents waiting for you** | An agent or a team has a question, needs a permission or wants you to check its work. |
| **Cost approvals** | A run would use a paid API. You set the most it may spend. See [Usage and cost](usage-and-cost.md). |
| **Messages to allow** | Another person's session wants to send a message to yours. |
| **Locked memory** | An agent asks to read a memory you locked. See [Memory](agent-memory.md). |
| **Handoffs** | An agent asks you to open another agent's terminal and continue there. |
| **Hard-stop approvals** | A change touches a protected area, such as sign-in, payments or the database. |

An agent can also ask you to connect an app. **Connect** on that card is your approval.

What you have answered moves to **Handled**. When the same question is also in a chat, you can answer it in either place.

Your [personal assistants](assistants.md) do not ask here. They ask in the chat where you talk to them.

## Read reports

The left column lists the reports from your personal assistants and your [routines](routines.md). Select one to read it, and **Back to requests** to return. **Filter reports** shows unread, read or archived ones.

Under the report of a routine:

- **Open chat** shows the conversation it worked in, and you can answer there.
- **Ask in Chat** starts a new conversation in the project of the routine, with the report quoted. Write your question and send it.
- **Open run** shows what each agent said and did.
- **Approve** and **Reject** decide on the proposals of a team.
- **Earlier reports** has the last results of the same routine.

When a report from an assistant suggests a task, **Delegate…** shows you the full instructions first. Nothing starts until you confirm.

## Follow tasks and runs

**Tasks** has one line for each piece of work: a task from an assistant or an app, a team run or a report that a routine makes. **In progress** and **Done** are separate lists. If something under **Done** did not go well, its line says so, such as *Failed*, *Stopped* or *Expired*.

Select a line to see the instructions, who works on it, the folder, the permission and the result. If it failed, the page says why. From there:

- **Open in Chat** or **Open run** shows the work itself.
- **Retry** continues a failed or stopped task from the step that did not finish.
- **Hand off** gives the task to another agent, which starts it from the beginning.

**Open Runs**, at the top of the list, shows every run of a team or a routine, with what each agent said and did.

Your own chats are not here, and neither are routines that work in Chat. They are in the list in [Chat](chat.md).

## Good to know

- Only you can approve, and only in the Nabla app. An agent cannot approve its own request.
- To hear about a request while Nabla is in the background, turn on [notifications](settings.md#notifications).
