# Getting started

Nabla builds an expert for each job out of the AI you already use, such as Claude Code and Codex. You describe the job, and Nabla gives the agent the model, skills, tools and apps it needs. This page takes you from the download to your first agent.

## What you need

- A 64-bit (x64) Windows PC. Nabla is tested on Windows 11.
- One coding agent you can sign in to. Chat runs **Claude Code**, **Codex**, **Antigravity**, **OpenCode** and models on this computer. Others, such as Grok Build, Kimi, Copilot and Hermes, work in [agent teams](teams.md).
- Git, if your agents will work on code. Some agents also need Node.js. Nabla tells you when either is missing.

You do not need a Nabla account to start.

## Install

1. Select **Download** on [nablanous.com](https://nablanous.com). You get one file, `nabla-windows-setup.exe`.
2. Open it. The installer is not signed yet, so Windows may stop it with *Windows protected your PC*. Select **More info**, then **Run anyway**.
3. Nabla opens by itself when the installer is done. You also get a shortcut on your desktop and in the Start menu.

Nabla installs for your Windows account only and needs no administrator rights. Open it the usual way, not with **Run as administrator**: your agents get the same rights as Nabla.

If Smart App Control is on, Windows blocks the installer and offers no **Run anyway**. For now, Nabla cannot be installed on such a PC.

## Set up your agents

The first time you open Nabla, one page asks three things. You can skip any of them.

<p align="center"><img src="../assets/first-start.png" alt="The first page: the agents found on this computer, whether you use another computer, and Start" width="80%"></p>

1. **Agents.** Nabla lists the agents it finds on this computer. Select **Sign in** next to one and finish in your browser. If the agent shows a code, copy it into the page. If the page shows one, paste it back into Nabla. To get an agent you do not have yet, select **Install** next to it, then **Run install**, and sign in when it is done. **More agents** has the ones you do not see.
2. **Devices.** *Do you use another computer?* Select **No** if you only use this one. **Yes** links two computers with one Nabla account. You can also do that [later](computers.md).
3. **Project.** Once you have answered the question above, **Choose folder** picks the folder you want to work in. It has to be a git repository. You can also start without one.

Then select **Start**. While no agent is ready, the button says **Skip for now**.

To see this page again, open **Settings › About** and select **Open** next to **Welcome**.

## Send your first message

Nabla opens in **Chat**.

1. In the message box, pick a model. The list has a tab for each agent that is ready.
2. Check the permission on the left of the box. It starts as **Full access**, so the agent edits files and runs commands without asking. Choose **Supervised** if you want to be asked first.
3. Type what you want, for example *Explain what this project does*, and press Enter.

You see each step while the agent works, and then its answer. To start every new conversation with another permission, open **Settings › New threads**. The [Chat](chat.md) page has the rest.

## Make your first agent

The agent you just talked to can do a bit of everything. For a job you do often, let Nabla build one that is made for it.

1. In Chat, describe the job, such as *Make me an agent that turns my long videos into shorts*.
2. You get a card. It lists each step of the job, the skill, tool or app that takes care of it, and why Nabla picked it.
3. If something is missing, its line has **Install** or **Fix**. Select it, and the agent sorts it out in the same chat.
4. Select **Create**, then **Try it** to give it its first task.

<p align="center"><img src="../assets/agent-card.png" alt="The card that makes an agent: each step of the job with the tool, skill or app for it, and why it was picked" width="80%"></p>

[Agents](agents.md) shows how to change it later.

## Where to go next

- [Agents](agents.md): connect more agents and make your own.
- [Agent teams](teams.md): let several agents work on one job together.
- [Swarms](swarms.md): split one big job between many agents at once.
- [Workspace](workspace.md): keep the work of one project in one room.
- [Settings](settings.md): notifications, approvals, shortcuts and the dark theme.

If something does not work, see [Troubleshooting](troubleshooting.md).
