# Agents

An agent of your own is an expert for one job. It has a name, instructions, and the skills, tools and apps that the job needs. It runs on a **provider**, the program and the plan of a company you already use, such as Claude Code or Codex.

You make agents in [Chat](chat.md) or in **Agent Hub**, the second icon on the rail. Agent Hub is also where you connect providers and change what an agent may do.

<p align="center"><img src="../assets/web-agents.png" alt="Agent Hub with your agents, your teams and your personal agents" width="100%"></p>

## Make your own agent

### Ask for it in Chat

This is the quickest way, because Nabla chooses the equipment for you.

1. Describe the job: *Make me an agent that turns my long videos into shorts*.
2. Read the card. Each line shows a step of the job, the skill, tool or app that takes care of it, and why Nabla picked it.
3. Change what you like. The model, the effort and the permission are under the agent's name. Select one to pick another, also from another company's plan. To leave a line out, point at it and select **×**.
4. Select **Create**, then **Try it**. A new chat with the agent opens in the same project.

<p align="center"><img src="../assets/agent-card.png" alt="The card that makes an agent: each step of the job with the tool, skill or app for it, and why it was picked" width="80%"></p>

If the job needs a program that people in that field use, such as Blender or a CAD tool, Nabla attaches the ones you have. One that is not on this computer yet has **Install** on its line. Select it, and your agent installs it in the same chat. An app that did not connect has **Fix**. Signing in and paying are always left to you.

Each card also states how the agent checks its result before handing it over: with a check tool, your project's tests, or **You** when only a person can judge. New agents start without your personal CLI skills, plugins, connectors, MCP servers, hooks or user instruction files, and the card lists any matching personal skills that will not come along.

### Fill in the form yourself

A new agent can use **Claude**, **ChatGPT**, **Antigravity**, **DeepSeek**, or a model under **Local models** on this computer. If you only use OpenCode for Chat, open **Agent Hub** and select **Providers**, then **Add provider** to connect one of these.

1. In **Agent Hub**, select **New agent**.
2. Describe the job and select **Set up manually**.
3. Choose the **Provider** and the **Model**.
4. Give the agent a **Name** and review the text under **Instructions**.
5. Add skills and apps as needed. Open **More options** to set the highest permission and choose whether other agents can hand work to this agent.
6. Select **Create**.

Not sure which model or setup is best for the job? [Test the agent](skills.md#test-an-agent) on your own tasks.

## Change an agent

Select an agent in Agent Hub to open its page.

<p align="center"><img src="../assets/agents-detail.png" alt="An agent's page with its apps, skills, tools and instructions" width="80%"></p>

- **Provider** moves the agent to another account, or to another company's plan. Its instructions, skills, tools and chats stay, and Nabla picks a model there that fits the job. You can change the model right below.
- When a newer version of its model is out, the page says so under the model. **Use it** changes the model, and **Test first** [compares both](skills.md#test-an-agent) on the agent's own kind of work. Agent Hub tells you when several agents can move, and **Review** updates the ones you pick.
- **Apps**, **Skills** and **Tools** show what it can use. Select **Add** to give it more.
- **Instructions** can have up to 8,000 characters. Changes count from your next message.
- **Use in chat** puts it in Chat's model list.
- Other agents and personal agents can hand work to agents you enable in Chat. Del and agents that bill your API key require you to start the chat yourself. Team chats keep their own rules.
- **Highest permission** is the most it may ever do, in Chat and in teams.

Select its name to change the name and the description. Its chats, teams and routines stay. Select its face to pick another one or to upload a photo. **⋯** at the top right has **Test connection**, which sends one real message, **View memory**, **Routines** and **Remove agent**.

**Change several agents at once.** Ask in Chat, for example *Give my agents English names* or *Remove the agents of my old team*. One card shows up to 20 changes, each before and after. Nothing changes until you press its button, and you press it on the computer that has the agents. The same card can also make up to eight new teams. You leave out the ones you don't want, and **Retry** tries a team again that couldn't be created.

## Connect a provider

Ask an agent in Chat: *Connect DeepSeek*. Its card shows where the provider works and the exact command that installs it. Select **Install**, and a window takes you through the rest. It closes when the provider works. Your key or your sign-in goes into that window, so the agent never sees it.

To do it yourself:

1. In **Agent Hub**, select **Providers**, then **Add provider**.
2. Choose one. If its program is not on this computer yet, select **Install** and **Run install**. You can read the command first.
3. Select **Sign in** and finish in your browser. If the page gives you a code, paste it back.
4. If the provider's page asks *How do you pay for it?*, [answer once](usage-and-cost.md#when-nabla-asks-how-you-pay).

<p align="center"><img src="../assets/agents-add-provider.png" alt="Add provider, with coding agents, more coding agents and personal agents" width="100%"></p>

| Kind | Examples | How you pay |
| --- | --- | --- |
| **Coding agents** | Claude, ChatGPT (Codex), Grok Build, GitHub Copilot, Kimi Code, [DeepSeek](#deepseek), Antigravity, OpenCode, Devin, Hermes | The plan you already have with that company. DeepSeek: your API key |
| **More coding agents** | Aider, Amp, Cline, Droid, Gemini CLI, Goose, Kiro, Qwen Code and 18 more | The account or key you use in that program |
| **API keys** | Anthropic, OpenAI, Google, xAI, DeepSeek and more | Per use, to that company |
| **On this computer** | Models from [Labs](labs.md), Ollama, LM Studio, llama.cpp, vLLM | Nothing |
| **Personal agents** | Grok Bot, Claude Duet, Dots, Muse, Gemini | See [Personal assistants](assistants.md) |

An API key is kept in the credential store of Windows, and Nabla never shows it again. After you save one, **Make agent** on its page gives you an agent that uses it. [Measure its model](usage-and-cost.md#use-an-agent-on-an-api-key) once before the first start, so that Nabla can hold the cost to your limit.

The switch on a provider's page turns the provider off in Nabla. You stay signed in to it.

If a provider can't start in Chat, its page says why. Fix that and select **Check again**.

### DeepSeek

DeepSeek runs through **DeepSeek Harness**, DeepSeek's own coding agent. Its page in **Providers** shows one step at a time.

1. Select **Install**, read the command, and select **Run install**.
2. Select **Add key** and paste your key from DeepSeek. If you already saved one under **API keys**, Nabla uses it and skips this step.
3. Start a chat and pick **DeepSeek**. Next to the model you choose how long it thinks.

DeepSeek bills each answer to your key. So in Chat only you can give it work: scheduled prompts and other agents can't.

**In teams, swarms and routines.** [Measure the model](usage-and-cost.md#use-an-agent-on-an-api-key) once. After that you approve the cost of each run before it starts. DeepSeek uses the key you saved in Nabla there, and none of your own DeepSeek Harness settings. It never searches the web there. Below full access it opens web pages only where you allow it, never those of your own network, and none at all on a computer that uses a proxy. MCP servers you choose for it start only at full access, and the step names the ones it left out.

In **Supervised** and **Auto-accept edits** it asks before it runs a command, opens a web page, searches the web, uses a connected app or reads a file outside the project. When you stop it, its subagents stop too.

MCP servers from your own DeepSeek Harness settings start in an empty folder here. If one needs a folder, set its `cwd`.

**Your own agent on DeepSeek.** Ask for it in Chat: *Make me an agent on DeepSeek that checks my English*. Or select **New agent** in Agent Hub, select **Set up manually**, and choose **DeepSeek** as the provider. If DeepSeek isn't connected yet, the card connects it first. An agent whose highest permission is **Plan** or **Read-only** can't edit files or run commands, even with your approval.

If DeepSeek can't answer, the chat says why and what to do, for example when your key was refused or your balance is used up. After you save a new key, send your message again in the same chat.

On its own, DeepSeek Harness also uploads the log of each conversation to DeepSeek. Nabla starts it with that turned off, and does not start a version in which it can't. What stays is a random ID of your installation in each request.

### Cursor is now Grok Build

Cursor and Grok each had a command-line program. The two became one, **Grok Build**. Nabla no longer offers Cursor as something new, but nothing you have stops.

- **Cursor on this computer.** Its page in **Providers** says *Cursor is now Grok Build*. Select **Switch to Grok Build**, read the command, and select **Switch**. Sign in to Cursor first. On a company plan, an admin has to unify the plans before you can switch. Then sign in under **Grok Build**.
- **Your teams.** They keep running on Cursor until you move them. Select **Move to Grok Build** on the same page. Everything that can move is already chosen, and **Keep on Cursor** leaves one where it is. Nothing changes before you select **Move**.
- **An older Grok.** It keeps working, and the page of Grok Build has **Switch** for the new version. An agent that may edit files but not run commands needs the new version. On the older one it stops at its first edit.

Switching changes the program, not the plan you pay for. You can go back later, and your settings and sign-ins stay on this computer.

### Use a second account

Claude, ChatGPT and Kimi Code can have more than one account. Open the provider and select **Add account** at the end of **Accounts**. Each account keeps its sign-in in a folder of its own, and you can pick each one separately in Chat.

Every account has the same line, the first one too. Its **⋯** has **Sign in again**, **Rename…**, **Sign out** and **Remove account**. A new name changes only what you see: chats, teams and agents on that account keep running.

To change an account's directory, use **Change folder**. You find it beside an account that Nabla cannot read, under **Providers › Advanced** and on the [Usage page](usage-and-cost.md). Nabla saves only the path of the new folder. It never reads, copies or moves a sign-in.

## Which agents work where

| Agent | Chat | Teams | Routines |
| --- | --- | --- | --- |
| Claude Code, Codex | Yes | Yes | Yes |
| Antigravity, OpenCode | Yes | Yes | No |
| DeepSeek | Yes | Yes, after you [measure the model](usage-and-cost.md#use-an-agent-on-an-api-key) | Yes, after you measure the model |
| Grok Build | No | Yes | Yes |
| Kimi Code | No | Yes | No |
| Copilot, Devin, Hermes, Cursor and the other coding agents | No | As a member in a terminal, not as the lead | No |
| Models on this computer | Yes, after you turn them on | Yes | Yes |
| Agents on an API key | No | Yes, after you [measure the model](usage-and-cost.md#use-an-agent-on-an-api-key) | Yes, after you measure the model |

A routine works while nobody watches, so it needs an agent that Nabla can hold to reading only. Kimi Code allows its plan [for interactive use only](https://www.kimi.com/code/docs/en/kimi-code/community-guidelines.html). So Nabla runs no routine on it, and a swarm uses it only when you pick it.

An agent you made works in Chat when it runs on Claude Code, Codex, Antigravity, DeepSeek or a model on this computer. On Antigravity it can't be kept from editing altogether, so **Supervised**, which asks you before every edit and command, is the strictest permission. It can't use apps there either.

## Good to know

- Nabla uses each company's own program and sign-in. It does not sell or share model access. When you are already signed in to Antigravity's program, Chat and your agents use that sign-in.
- A word on a card, such as **Signed out** or **Can't connect**, means the agent needs you. Open it, and the page says what to do.
- Did you install something while Nabla was open? **⋯ › Rescan this computer** in Agent Hub finds it.
- When you turn a setting of the program itself on or off, such as one of Claude Code's own plugins, it changes for that program on the whole computer.
