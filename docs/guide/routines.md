# Routines

A routine runs a task for you again and again: every morning, every hour, or whenever another service calls. Use it for reports, checks and small jobs that you do not want to start yourself.

<p align="center"><img src="../assets/routines.png" alt="The Routines page: three routines that are on and one that is off, with the agent, permission, task and schedule of the selected one" width="100%"></p>

## Make a routine

The quickest way is to ask in [Chat](chat.md), such as *Every weekday at 9, look at the checks that failed and fix them*. The agent sets the routine up and shows it as a card in the conversation. Select its name to read the whole task and what it may do, then select **Turn on**. **Run now** tries it once.

To set it up yourself:

1. Open **Routines** and select **+**. Choose **Set up manually**.
2. Pick **Agent** or **Agent team**, and give the routine a name and a short description.
3. Choose the **Mode**. It decides [what the agent may do](#choose-what-it-may-do).
4. Write the task as you would write it in Chat.
5. Choose when it runs and the time zone, then **Save**.
6. Read the details once more, then turn on the switch at the top.

A new routine is always off. By turning it on, you approve the task, the permission and the project in its details.

## Choose what it may do

| Mode | What the agent can do | Where the result is |
| --- | --- | --- |
| **Report (read-only)** | Reads and writes a report, but changes no files. It opens the web only with **Allow web access** under **Run options**. | **Inbox** and **Runs** |
| **Chat** | Works in a conversation, so it can change files and run commands. | **Inbox** and **Chat** |

**Project** is the folder the agent works in. Without one, it gets an empty folder.

With **Chat**, you also choose:

- **Permission**: the same levels as in [Chat](chat.md#choose-what-it-may-do). There is also **Plan**, with which the agent only reads and plans.
- **Work in a new worktree**: each run gets its own copy, so your folder stays as it is. The copy starts from the newest commit on the remote, or from your branch when it has commits you have not pushed. To always start from your branch, turn off **Start from remote** in **Settings › Projects & Git**.
- **Thread**: a new conversation for each run, or always the same one.
- **Model** and **Effort**, under **Run options**. A team and an agent you made always use their own.

When the agent needs more than its permission allows, the conversation waits for you in Chat and in the [Inbox](inbox.md). The same goes for agents it gives work to.

## Choose when it runs

**Schedule** can be every day, weekdays, chosen days, an interval of one minute or more, one time, or a cron expression. **On a webhook** has no time. The routine then runs when [another service calls](#run-it-from-another-service).

A run may take an hour, not counting the time it waits for your approval. If the work needs more or less time, change **Time limit** under **Run options**.

To start a routine at once, even one that is off, select **Run now**. **⋯** has **Edit**, **History** and **Delete routine**. The history tells you why a run was skipped or failed.

## Hear about the results

Results come to your [Inbox](inbox.md#read-reports). A routine has one line there, with its last result, and earlier ones are listed under it. If a run fails or cannot start, Inbox tells you why, once.

**Report**, under **Run options**, decides which results come: only one that changed, every run, or none. It does not hold back failures.

A routine can also write to Slack or Buzz:

1. [Add a channel](settings.md#in-slack-or-buzz) in **Settings › Notifications**.
2. Open **Alerts** in the routine's details, choose the channel and what it should tell you, and select **Save**.

## Run it from another service

A service such as GitHub or Linear can start a routine: it sends a request to the routine's own address, called a webhook.

1. Choose **On a webhook** as the schedule and save the routine.
2. If the details show **Sign in to receive requests** or **Allow connections to receive requests**, select it.
3. Copy the **Address** into the webhook settings of the other service.
4. Turn the routine on.

You can use parts of the request in the task: `{{body.issue.title}}`, `{{headers.x-github-event}}`, `{{query.name}}`, or `{{body}}` for everything. A task without any of these gets the whole request.

**Webhook options** has filters, a signature check and ways to skip repeats. **All requests** shows the last 50 and what came of each one.

Anyone who has the address can start the routine, so keep it as safe as a password. **New address** makes another one, and the old one stops working at once.

## Give it to a team

A routine can run an [agent team](teams.md). With **Chat** as its mode, the team works in a conversation, as when you pick it in Chat: its lead gets the task and gives the members their parts. Write only what to do. The team knows who does what, also after you change it.

The other modes run the team on its own. What it may do then depends on the **Autonomy** in the [project's settings](workspace.md#change-the-project):

| Mode | What the team does | Autonomy it needs |
| --- | --- | --- |
| **Research** | Reads, reports and makes proposals | Any |
| **Maintain** | Fixes things in its own copy and opens a draft pull request | **N2** or higher |
| **Build** | Builds only the proposals you approved | **N4** |

Proposals wait for you under the report in Inbox and in the routine's details. The team never merges its pull requests itself.

## Bring jobs from Hermes

If you schedule jobs in Hermes, Nabla can run them too.

1. Open **Agent Hub › ⋯ › Import from Hermes…** and select **Detect Hermes**.
2. Select **Preview import**, then choose the jobs. If Nabla cannot run a job the same way, the job says why.
3. Keep **Create disabled** checked, so that the copies are off at first. Select **Import selected in shadow mode**.
4. Turn on a copy and look at its first results.
5. When you are happy with it, select **Pause original cron**. This works after one good run in Nabla.

Your jobs in Hermes stay as they are until you pause them. **Rollback · resume original** goes back to Hermes.

## Good to know

- Routines run while Nabla is open and the computer is awake. After a break, Nabla catches up on the latest missed run only. A webhook request that comes while the computer is off is lost.
- A run in Chat stops after an hour of work. The time it waits for you does not count.
- A routine does not start again while its last run is still at work.
- When the processor or memory of your computer is almost full, reports and teams wait and start as soon as there is room.
- Turning a routine off does not stop a run in Chat that has already started. Stop it in Chat.
- An agent that sets up a routine can give it permissions up to **Auto-accept edits**. Only you can give more. When an agent changes what a routine does, the routine turns off until you turn it on again.
- An agent that is paid per use needs your [cost approval](usage-and-cost.md) before its routine runs.
- Not every agent can run a routine. See [Which agents work where](agents.md#which-agents-work-where).
