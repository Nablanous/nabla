<h1 align="center">Nabla</h1>

<p align="center"><b>Describe the job. Nabla builds the expert.</b></p>

<p align="center">
  <a href="https://nablanous.com">Download for Windows</a> ·
  <a href="docs/guide/getting-started.md">Getting started</a> ·
  <a href="#guides">Guides</a> ·
  <a href="docs/guide/cli.md">CLI</a>
</p>

<p align="center">
  <img alt="Version 0.7.10" src="https://img.shields.io/badge/version-0.7.10-666666?labelColor=333333">
  <a href="https://github.com/Nablanous/nabla/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Nablanous/nabla/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-666666?labelColor=333333">
  <img alt="Node 26.13.1" src="https://img.shields.io/badge/node-26.13.1-666666?labelColor=333333">
  <img alt="Windows and Linux" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-666666?labelColor=333333">
</p>

Nabla is an app on your computer that makes experts out of the AI you already use. Tell it what needs to be done, and it puts an agent together for that job, with the model, skills, tools and apps the job needs. You see why it picked each one, and you can change any of them. When one agent isn't enough, a team or a swarm takes the job.

<p align="center">
  <img src="docs/assets/agent-card.png" alt="A person asks for an agent that turns long videos into shorts. Nabla answers with a card: the agent's name and model, and each step of the job with the tool, skill or app for it and why it was picked" width="80%">
</p>

It works with Claude Code, Codex, Antigravity, OpenCode, DeepSeek and models on your own computer. Grok Build, GitHub Copilot, Kimi Code, Devin and Hermes Agent join in team runs. They use the plans and API keys you have, and Nabla adds no markup.

## Where this is going

**Hard problems deserve more than one mind.** We want to make possible what no single AI can do today: open questions in mathematics and science, very difficult designs, and real engineering that has to be simulated, checked and rebuilt until it holds.

**You don't have to wait for AGI to start.** Today's models are strong. On a hard job they need what any expert needs: the right instructions, the right tools, and colleagues who check the work. That is what we are building, one step after another.

1. **An expert for every job.** Nabla puts together the instructions, skills and tools that people in that job work with. Doing that by hand takes a long time. When a better model comes out, your expert can move to it and keeps everything else.
2. **Every AI on one team.** Each of them is better at something, and Nabla belongs to none of the companies behind them. So Claude can build a change and Codex can review it. A lead hands out the work, and one agent checks what another one made.
3. **As many minds as the problem needs.** A swarm splits one goal between as many agents as your computer and your plans can run. Another model checks the result against the goal, and the agents go on with what is still missing.

We judge ourselves by one question: on the same problem and the same budget, does a Nabla team or swarm finish work that the strongest single agent does not? We have not measured that yet. It is what we work toward.

We also want Nabla itself to get better through the agents, teams and swarms that are made in it, starting with our own.

### What we hold to

- **One agent when one is enough.** Teams and swarms are for work that one agent cannot finish.
- **You decide.** An agent can design another agent, a team or a routine. You create it, turn it on and choose what it may do.
- **Proof before praise.** A result counts when something other than its author has checked it. Failed or unchecked work is never shown as success, and every number says whether it was measured or estimated.
- **Your work stays with you.** Agents, teams and runs are files on your computer, and chats and memory are local databases. What an agent reads goes to the company of its AI. Every agent keeps its own login, settings and skills.

## What it does

| [A team](docs/guide/teams.md) works it out together | [A swarm](docs/guide/swarms.md) splits one goal |
|---|---|
| <img src="docs/assets/web-team.png" alt="The Development team: a lead, a developer, a test engineer and a code reviewer"> | <img src="docs/assets/web-swarm.png" alt="A running swarm: an orchestrator, three agents with their pieces of the work, and the merged result"> |
| **[One channel](docs/guide/workspace.md) for each project** | **[Draw the steps](docs/guide/teams.md#draw-the-steps-in-studio) yourself** |
| <img src="docs/assets/workspace-room.png" alt="The room of a project, where every agent says what it did and one waits for an answer"> | <img src="docs/assets/web-studio.png" alt="The Studio canvas"> |

<sub>Pictures show sample agents, teams, conversations and runs.</sub>

- **Chat.** Talk to any connected agent in a project folder or a worktree of its own, and see its steps, its changes and its terminals. Agents can ask each other for work.
- **Browser and computer use.** Let an agent work on a web page or, on Windows, in an app you allow, while you watch and step in.
- **Agent Hub.** Connect the agents this computer has, sign in to them, and make your own. Eight ready-made teams, such as **Development**, **Code Review** and **Research**, are there to add and change.
- **Studio.** Draw a workflow with loops, parallel branches and approval steps, write skills, and test an agent on tasks with known answers.
- **Workspace, Inbox and Tasks.** Keep one room per project, answer what agents ask, and follow the work you handed out.
- **Personal assistants.** Let Claude Duet, ChatGPT dots, Gemini, Grok Bot or Muse manage a project on this computer, with the permissions you choose. By invitation for now.
- **Routines.** Start an agent or a team on a schedule, by a webhook or by an event from GitHub.
- **Runs and Usage.** Reopen, resume and compare past runs, and see calls, tokens and what is left on each plan.
- **Memory.** Keep decisions and facts for yourself, a project or an organization. Agents look them up when they need them, and no memory text goes to a model by itself.
- **Labs.** Run and teach models on this computer or a rented one, and use them as agents or tools.
- **Other computers.** Use Nabla on one computer from another. The relay in between cannot read what passes through it.

## Get it

**Windows (x64).** Download the app from [nablanous.com](https://nablanous.com). It has everything on this page, it is free for one person, and it tells you when a new version is out.

**From source, on Windows or Linux.** The source here is the app without the parts we keep closed: the automatic choice of models and tools, swarms, Labs, personal assistants, Nabla's tools for agents (MCP), agent tests, and the features for several people. From source you choose the model, skills and tools of an agent yourself. The app you download has it all.

You need **Python 3.11+**, **Node.js 26.13.1** (the version Chat runs on), **pnpm**, **Git**, and one agent you are signed in to or an API key.

```bash
git clone https://github.com/Nablanous/nabla.git
cd nabla
python -m venv .venv
source .venv/bin/activate          # Windows: .\.venv\Scripts\activate
pip install -e .
npm --prefix frontend ci
pnpm -C runtime install --frozen-lockfile
node runtime/apps/server/scripts/cli.ts build
```

Start the server and the app in two terminals, and open **http://127.0.0.1:5173**:

```bash
python -m backend.serve --port 8000
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

[Run from source](docs/guide/development.md#run-from-source) goes on from there: running in the background, keys in a file and where a checkout keeps its data.

> [!WARNING]
> Agents run with your user permissions in the folders you give them. Keep Nabla bound to `127.0.0.1`, and read [Remote access](docs/guide/development.md#remote-access) before you open it to another device.

## In the terminal

```bash
nabla                                   # chat with any agent (type / for commands)
nabla list                              # saved teams
nabla run <team> "<task>" --json        # run a team without the app
```

The [CLI guide](docs/guide/cli.md) lists every command, key and subcommand.

## Guides

Start with [Getting started](docs/guide/getting-started.md). Every other page is about one thing you want to do.

- **Work with agents:** [Chat](docs/guide/chat.md), [Browser and computer use](docs/guide/computer-use.md), [Inbox and Tasks](docs/guide/inbox.md), [Workspace](docs/guide/workspace.md), [Agents](docs/guide/agents.md), [Apps](docs/guide/apps.md), [Agent teams](docs/guide/teams.md), [Swarms](docs/guide/swarms.md), [Routines](docs/guide/routines.md), [Skills](docs/guide/skills.md), [Labs](docs/guide/labs.md) and [Memory](docs/guide/agent-memory.md)
- **Together:** [Your computers](docs/guide/computers.md), [People](docs/guide/people.md) and [Personal assistants](docs/guide/assistants.md)
- **Cost and settings:** [Usage and cost](docs/guide/usage-and-cost.md) and [Settings](docs/guide/settings.md)
- **Help:** [Updates and your data](docs/guide/updates-and-data.md) and [Troubleshooting](docs/guide/troubleshooting.md)
- **References:** [CLI](docs/guide/cli.md) for the terminal and MCP, [Memory](docs/guide/memory.md) for its API, and [Development](docs/guide/development.md) for running from source, tests and the rules of the repository

## License

The source in this repository is licensed under the [Apache License, Version 2.0](LICENSE); see [NOTICE](NOTICE). The license does not cover the Nabla name and logo. The app that you download also has parts that are not published here; its terms come with it (`licenses/TERMS.txt`). Third-party components are listed in [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

**Unofficial fork notice.** Nabla's chat engine is an unofficial fork of the T3 Code source code. T3 Tools, Inc. has no affiliation with Nabla and does not endorse or maintain it. See [Third-party licenses](THIRD_PARTY_LICENSES.md#unofficial-fork-notice).
