# Skills

A skill teaches an agent how you want a certain kind of work done, step by step, such as how you check a report before you send it. Write it once and give it to any of your agents. The agent follows it when a task fits.

This page also shows how to [test an agent](#test-an-agent) on tasks of your own.

<p align="center"><img src="../assets/skills.png" alt="A skill in Studio, with when to use it, its task, its steps and its checks" width="100%"></p>

## Make a skill

1. In **Agent Hub**, select **Studio** at the top right, then **Skills**.
2. Select **+**. Say what the skill is for, and an agent in Chat writes it with you. To write it yourself, select **Set up manually**.
3. Fill in **When to use**, **Task**, **Procedure** and **Checks**. Short numbered steps work best.
4. Select **Create**.

If a part is missing, Nabla saves the skill as a **Draft**. Finish it before you give it to an agent.

An agent in Chat can also suggest a skill on its own. Its suggestion waits at the top of the list, under **Pending proposals**, until you select **Approve** or **Reject**.

## Give it to an agent

- On the skill's page, select **Add** beside **Agents**.
- Or open the agent in Agent Hub and select **Add** beside **Skills**.
- For a member of a workflow, select the member in **Studio › Workflows** and add the skill there.

An agent can have up to three skills, and a member of a workflow up to three more for its own step. A new skill counts from your next message. To look up a saved one in Chat, type `/skills`.

## Bring in skills you already have

Nabla reads Markdown files, and folders with a `SKILL.md`, the format that Claude Code and Codex use.

1. In **Studio › Skills**, select **⋯**, then **Import…**.
2. Select **Choose files** or **Choose a folder**.
3. Look through the list. Nabla marks lines that look like a key or that hold a full path on your computer.
4. Select **Import**.

Nabla leaves out a skill whose name you already use, so nothing is overwritten. It does not copy other files that are beside a `SKILL.md`.

## Test an agent

Is another model better at your work? Does the agent need all those instructions? A test answers this with your own tasks: the agent does them in more than one setup, and Nabla counts the right answers.

1. In [Chat](chat.md), type `/eval` and say which agent you want to test and on what. Give a few tasks and their right answers, or ask the agent to collect some.
2. A card shows the tasks and what will be compared. **Its own setup** is always there. Choose others, such as another model, another effort or **Without its instructions**.
3. Select **Details** to read each task, its expected answer and where that answer comes from. Nabla cannot know whether an expected answer is true, so read this part.
4. Select **Start**. Nothing runs before that.

The card shows how many answers it will ask for. Each one counts on your plan like a message in Chat, so start small.

The result comes back to the same chat. It says how many answers were right in each setup and which setup to use, or that the difference may be chance. **Use this setup** changes the agent's model and effort. When the better setup is on another provider, **New agent on …** makes a second agent and leaves the first as it is.

Nabla keeps the tasks under **Studio › Skills › Evals**. Open them there to read earlier **Results** or to select **Test in Chat** again. If a test stopped at a usage limit, select **Resume** later to finish it.

Before you test:

- One test has up to 40 tasks and 6 setups. With fewer than ten tasks, take the result as a hint.
- The agent sees only the task, not your project or your memory. A test compares answers in text. It cannot test a team, a swarm or work that makes files.
- Your tasks go to every provider you compare. Do not put secrets in them.

## Small tools

A small tool does one exact thing for your agents, such as a calculation that has to be right every time. Ask for one in Chat: *Make a tool that converts these units*. The agent writes the tool with its tests, and you see both on a card. The code does not run until you select **Create**, and Nabla saves it only when its tests pass. The tool works only with the values it is given. It cannot open files or the internet on its own.

You find your tools in **Studio › Tools**. There you can also make one without code: a text with blanks to fill in, one value out of JSON, one tool of an MCP server, or a model on this computer.

## Decision tools

A Decision tool answers one question about a text, such as *Is this a bug report?* It says Yes or No, picks one of your options, or gives a score. When it is not sure enough, it says Unsure, and you decide. It uses your own API key with OpenAI, Google, Perplexity, TypeSafe or Liquid AI.

1. In **Settings › API keys**, add the key. Then set **Daily limit** under **Decision APIs**. All Decision tools share this limit, and at 0 none of them runs.
2. In **Studio › Tools**, select **New tool** and choose **Decision**.
3. Write the question, choose the answer, and set how sure the tool has to be.
4. Add examples with the answers you expect. **Run examples (paid)** shows how many match. Saving the tool costs nothing.

You can also ask for one in Chat. The card shows the question and the provider that gets the text before you select **Create**.

- **In a routine.** A routine on a [webhook](routines.md#run-it-from-another-service) can ask the tool before each run.
- **In a team.** Ask for it in Chat: *First check if this is a bug report. If yes, let Codex fix it. If you are not sure, ask me.* The card shows the steps and which answer leads where.
- **For your agents.** Attach the tool to an agent, as with any other tool.

## Bundles

A bundle packs skills, evals and MCP connections together, so that you can turn them on, turn them off or pass them on as one.

- To make one, open **Studio › Skills › Bundles** and select **+**.
- Select **Install** before you add it to an agent.
- **⋯ › Share as a file** saves it as one file. Someone else brings it in with **⋯ › Import…**.

If a bundle has an MCP connection, Nabla first shows you which commands it runs and which addresses it opens. Install only bundles from people you trust.

## Good to know

- **Keep internal** hides a skill from people you [share this Nabla with](people.md).
- Deleting a skill takes it away from your agents. If a team uses it, take it off the team first.
- An agent reads its skills, so their text goes to that agent's provider. Keep passwords and keys out of them.
