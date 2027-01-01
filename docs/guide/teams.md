# Agent teams

In a team, agents with different roles work on one job together. One of them leads: it decides as the work moves on who does what next, so you do not have to plan the steps. Use a team when a job needs more than one kind of expert, or more than one pair of eyes, such as building a change and having another agent review it.

<p align="center"><img src="../assets/web-team.png" alt="The Development team with its lead and three members" width="100%"></p>

| You want | Use |
| --- | --- |
| Several experts to work something out together | A team |
| One big job done in many pieces at once | A [swarm](swarms.md) |
| The same steps in the same order every time | A [workflow](#draw-the-steps-in-studio) |

## Add a ready-made team

Nabla comes with eight teams for software work:

| Team | What it does |
| --- | --- |
| Development | Builds a change, tests it and reviews it |
| Bug Fix | Finds the cause, fixes it and proves it |
| Frontend | Builds a screen and looks at it before you do |
| Code Review | Checks a change from three sides before it merges |
| Research | Answers a question with checked sources |
| Planning | Turns an idea into a plan the team can build |
| Release | Checks that a version is ready and writes the notes |
| Maintenance | Keeps dependencies, tests and docs in shape |

1. Open **Agent Hub** and find them under **Agent Teams**. Once you have a team of your own, select **Ready-made** to see them.
2. Select a team. You see its agents, the model each one will use and the apps it can work with.
3. Select **Add team**.

You need Claude Code, Codex or Antigravity first. Nabla picks the models from the plans you have connected. From then on the team is yours: rename it, change its agents or delete it. Nabla does not change it again.

## Make your own team

1. In **Agent Hub**, select **New team** beside **Agent Teams**.
2. Describe the goal and select **Continue in Chat**. Your message opens as a draft, so you can still change it.
3. Send it. The agent asks who should be in the team and shows you a card to confirm.
4. Select **Create team**, then **Try it** to give the team its first task.

To choose everything yourself, select **Set up manually** in the same window. Give the team a name, choose at least two agents and the one that leads, then select **Create team**.

**How it runs** has two choices:

- **Dynamic** is the usual one. The lead calls on the others as the work needs them.
- **Swarm** splits a big job into pieces. See [Swarms](swarms.md).

To change a team, open it. **⋯** beside a member edits its role, makes it the lead or removes it.

## Work with a team in Chat

This is the easiest way to use a team on a project, because the team works in the folder of the thread.

Select **Chat** on the team's page, or pick the team in Chat's model list, under **Teams** in the **Agents** tab. You talk with the lead. The lead gives work to the others, and you see what each one does in the same conversation.

## Give a team one task

1. Select **Run with team** on its page.
2. Describe the task.
3. Choose the permission: **Full** (run commands), **Edits** (files only), **Plan** (read only) or **Research** (read only, gives you findings).
4. Select **Run**.

An agent that uses your own settings only edits files here, even with **Full**. The window names those agents. To let one run commands, set its **Permission** to **Full** in Studio, or work with the team in Chat.

Started this way, a new team works in a temporary folder. To let it work in a project, open the team in Studio, choose **⋯ › Team settings…** and set **Working folder** to **Optional**. **Run with team** then asks for a folder.

## Draw the steps in Studio

You do not need this for most work, because the lead of a team decides the steps by itself. When the work has to follow the same steps every time, draw them. This is called a workflow.

<p align="center"><img src="../assets/web-studio.png" alt="A workflow on the Studio canvas: plan, build, review and test, then write the notes" width="100%"></p>

1. Open **Studio** in Agent Hub and select **+** beside **Workflows**.
2. Select **Add** and choose an agent for each step. Write what it should do there.
3. Drag from one card to the next to pass its result on.
4. Select a line to give it a condition, to send work back for another try or to turn on **Requires human approval**.
5. **Save**, then **Run**.

**Customize workflow in Studio** on a team's page turns that team into a workflow. Nabla asks you first.

## Follow a run

Every run of a team is listed in **Runs**. Open it from the team's page, or select **Open Runs** at the top of **Tasks**.

- **In progress** lists what is running. Open a run to watch it. **Stop** ends it before its next step.
- **Sessions** shows the work of each agent like a chat. When an agent asks you something, answer it there or in your [Inbox](inbox.md).
- **Trace** lists every step with the time it took.
- When the run ends, you see the final output and the files the team wrote.
- **Resume** continues a run that failed, was stopped or was cut off. It does not repeat finished steps.

## Let agents ask for a team

An agent in Chat can ask to run one of your teams once you allow it. On the team's page, turn on **⋯ › Agents in Chat can run this team**. Each of these runs still waits for your approval in the [Inbox](inbox.md). **Settings › Agent access** sets the most they may do: **Plan** or **Auto-edit**.

## Review what a team did

Once a team has recent activity, its page in **Agent Hub** shows **Last 7 days** right below **Members**: merged pull requests, time worked, routine rounds, and each member's share of the work, with the prior period in tooltips. When enough turns have accumulated, **Suggested changes** points out concrete fixes from your records without calling a model, such as unused members, frequent helpers outside the team, overlapping or quiet routines, or effort adjustments, with one button on each row to act on it. You can print the same report in a terminal without a running server using `nabla teams review <team>` (add `--period 30d` or `--json` as needed).

## Good to know

- Every agent in a team uses its own plan, so a team uses more than one agent alone does.
- Programs that a project's own settings start, such as hooks and MCP servers, are left out until you trust the project in Chat. See [When a project starts programs by itself](chat.md#when-a-project-starts-programs-by-itself).
- A workflow follows its drawn steps only in a run. In Chat, its first agent leads the work.
- Work you do with a team in Chat stays in Chat. It is not listed in **Runs**.
- **⋯ › Export team** saves a team as a file, and **⋯ › Import team…** in Agent Hub reads one. Nabla first shows you which parts of it can run a command or reach an address. They stay off unless you choose to trust them. The file holds the team but not its agents, so an agent it uses must already be on your computer: Nabla names the ones you are missing. Text that only an AI could read is taken out, and Nabla tells you when it found some.
