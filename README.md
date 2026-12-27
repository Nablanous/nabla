<h1 align="center">Nabla</h1>

<p align="center">
  <a href="docs/guide/getting-started.md">Getting started</a> ·
  <a href="#guides">Guides</a> ·
  <a href="docs/guide/cli.md">CLI</a>
</p>

<p align="center">
  <img alt="Version 0.7.5" src="https://img.shields.io/badge/version-0.7.5-666666?labelColor=333333">
  <a href="https://github.com/Nablanous/nabla/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Nablanous/nabla/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-666666?labelColor=333333">
  <img alt="Node 26.13.1" src="https://img.shields.io/badge/node-26.13.1-666666?labelColor=333333">
  <img alt="Windows and Linux" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-666666?labelColor=333333">
</p>

Nabla puts the agents you already pay for, such as Claude Code, Codex, Grok Build, Kimi, Antigravity, OpenCode, Hermes, API models and models on your own computer, in one app on your computer. Talk to any of them, make specialized agents, and let several of them finish work that one cannot.

**Where this is going.** We want to make possible what no single model or agent can do today: hard open problems, demanding designs and real engineering, taken on by specialized agents, teams and swarms that check their own work.

<p align="center">
  <img src="docs/assets/web-project.png" alt="A project in Nabla: the agents' threads, a report and the assistant that manages it" width="100%">
</p>

## What it does

- **Chat.** Talk to any connected agent in a project folder or a worktree of its own, and see its steps, its changes and its terminals. Agents can ask each other for work.
- **Browser and computer use.** Let an agent work on a web page or, on Windows, in an app you allow, while you watch and step in.
- **Agent Hub.** Connect the agents this computer has, sign in to them, and make a specialized agent with instructions, skills, tools and apps. Eight ready-made teams, such as **Development**, **Code Review** and **Research**, are there to add and change.
- **Studio.** Draw a workflow with loops, parallel branches and approval steps, write skills, and test an agent on tasks with known answers.
- **Swarms.** Give a large goal to many agents over every plan and account you have. The swarm splits the work, checks the result and merges it.
- **Workspace, Inbox and Tasks.** Keep one room per project, answer what agents ask, and follow the work you handed out.
- **Personal assistants.** Let Claude Duet, ChatGPT dots, Gemini, Grok Bot or Muse manage a project on this computer, with the permissions you choose. By invitation for now.
- **Routines.** Start an agent or a team on a schedule, by a webhook or by an event from GitHub.
- **Runs and Usage.** Reopen, resume and compare past runs, and see calls, tokens and what is left on each plan. Every number says whether it was measured or estimated.
- **Memory.** Keep decisions and facts for yourself, a project or an organization. Agents look them up when they need them, and no memory text goes to a model by itself.
- **Labs.** Run and teach models on this computer or a rented one, and use them as agents or tools.
- **Other computers.** Use Nabla on one computer from another. The relay in between cannot read what passes through it.

Every agent keeps its own login, settings and skills. Agents, teams, runs and conversations are files on your computer, and memory is a local database.

| Draw a workflow | Choose your agents |
|---|---|
| <img src="docs/assets/web-studio.png" alt="The Studio canvas"> | <img src="docs/assets/web-agents.png" alt="Agents, teams and personal agents in Agent Hub"> |
| **Pick a team in the terminal** | **Run it from the terminal** |
| <img src="docs/assets/cli-workflows.png" alt="Picking a team with /workflows"> | <img src="docs/assets/cli-run.png" alt="A team run in the terminal chat"> |

<sub>Pictures show sample agents, teams, conversations and runs.</sub>

## Get it

**Windows (x64).** Download the app from [nablanous.com](https://nablanous.com). It has everything on this page, and it tells you when a new version is out.

**From source, on Windows or Linux.** The source here is the app without the parts we keep closed: swarms, Labs, personal assistants, Nabla's tools for agents (MCP), the automatic choice of models and tools, agent tests, and the features for several people. The app you download has them.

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
