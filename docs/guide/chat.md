# Chat

Chat is where you work with your agents. Each conversation is a **thread**. It has one agent and one project folder, and the agent works in that folder on your computer.

Chat is also the quickest way to set things up. Ask for an [agent](agents.md), a [team](teams.md), a [swarm](swarms.md) or a [routine](routines.md), and you get a card to check before anything is saved or started.

<p align="center"><img src="../assets/chat-thread.png" alt="Chat: the list of threads on the left and a conversation with Claude Code on the right" width="100%"></p>

## Start a thread

1. Select **New thread**, the pencil at the top of the list.
2. Check the project at the top of the page. Select its name to switch to another one.
3. In the message box, check the [permission](#choose-what-it-may-do) and the [model](#pick-the-agent-and-the-model). The row below the box shows [where the agent works](#choose-where-it-works).
4. Type what you want and press Enter.

The paper clip attaches files. Type `@` to name a file of the project and `$` to use a skill.

## Pick the agent and the model

Select the model on the right of the message box. The list has a tab for each agent that is signed in. The **Agents** tab has the agents you made and, under **Teams**, your teams.

Pick the model, then how much effort it puts in. Select the star to keep a model under **Favorites**. **Manage agents** opens the page where you connect more.

<p align="center"><img src="../assets/chat-model.png" alt="The model list with a tab for each agent, its models and the effort" width="80%"></p>

Chat runs Claude Code, Codex, Antigravity, DeepSeek, OpenCode and models on this computer. Other agents work in [agent teams](teams.md) and [routines](routines.md).

## Choose what it may do

Select the permission in the message box.

| Permission | What it means |
| --- | --- |
| **Supervised** | The agent asks before it runs a command or changes a file. |
| **Auto-accept edits** | It changes files in the project without asking and asks before other actions. |
| **Auto** | Agents that support it review actions automatically. You decide when Claude Code asks for approval. If no one can answer, Claude skips that action, continues the work and tells you why. |
| **Full access** | It can run commands and change files without asking. |

An agent you added yourself decides when to ask, so in the first two it may still read files or go online without a question.

New threads start with **Full access**. To change that, open **Settings › New threads**. An agent you made can have a lower limit of its own, and Chat never goes above it.

In **Full access**, Claude Code can still ask for approval when a rule or hook requires it. If its own safety check stops a Bash or PowerShell command, Nabla sends the warning back to Claude without waiting for you. Claude can simplify an unclear command that deletes nothing. If it would delete anything, Claude is told to skip that part and tell you what it needed to delete and why. Approval requests from other tools still come to you.

When an agent needs your permission, the thread says **Needs you** in the list. Open it and select **Allow once**, **Always allow** or **Deny**. For a web page the middle choice is **Always allow web pages**, and for a web search it is **Always allow web searches**. It covers every page, or every search, for as long as the agent keeps working in that thread. For a command of an agent on Codex or Antigravity it is **Allow all commands in this chat**, and the agent asks again when you change the chat's access. The same request waits in the [Inbox](inbox.md).

## When a project starts programs by itself

Coding agents read settings from the project folder, and those settings can start programs: hooks, MCP servers and plugins. A project you downloaded can bring its own. So Nabla asks you once for each folder before an agent starts them, also with **Full access**. A card above the message box lists each program with its command and the file it is written in.

- **Trust and use** starts the agent with them. Choose it only when you know the project.
- **Use without them** starts the agent without the project's own settings. It still reads the project's files.

Nabla asks again when one of these settings changes. To change your answer, select the permission in the message box and then **This project's programs**. Folders that start nothing show no card.

**What this stops** until you choose **Trust and use**

- Hooks, MCP servers, plugins and helper commands from the project's settings for Claude Code, Codex, OpenCode, Antigravity, Gemini CLI, Grok Build, Kimi Code and Hermes. OpenCode and Claude Code used to start some of them as soon as Chat opened the folder.
- Settings that send your conversation, your key or a private file to an address the project chose.
- Programs that appear in these settings while the agent works.
- The same in [teams](teams.md), [swarms](swarms.md) and [routines](routines.md). Nobody is there to answer, so they work without the project's programs until you have answered in Chat. The run page says so.

An agent that cannot leave the project's settings out does not start there until you trust the project, and it tells you why. Among them are Antigravity, OpenCode 1, older versions of some agents and agents Nabla has not tested. In teams it is also Gemini CLI, and Kimi Code when it works in a terminal.

**What this does not stop yet**

- **Scripts behind a command.** Nabla remembers the settings, not the files they start. When you trust `node check.js` and that script changes later, Nabla does not ask again.
- **What the agent does itself.** Commands and edits follow the [permission](#choose-what-it-may-do). An agent that runs the project's tests runs the project's code.
- **Files that are only text.** Instructions such as `AGENTS.md` and `CLAUDE.md` still reach the agent, and they can ask it for something you don't want.
- **Which files Codex and Gemini CLI read.** A project's settings can add a file from elsewhere on your computer to what the model reads. Nabla asks about that only for OpenCode.
- **Your own terminal.** When you open an agent in a terminal yourself, only that agent's own question protects you. OpenCode has none.
- **OpenCode's own schedule.** A job you scheduled inside OpenCode still starts its folder's programs.
- **Programs that already run.** A program that already runs on your computer can change Nabla's files, your answers among them.
- **Some of the project's own limits.** Without its settings, most of what the project forbids still holds for Claude Code and OpenCode 2, but not for every other agent. Its skills, commands and models are missing too.

On your phone or another computer the card does not appear. Until you answer in Nabla on the computer that has the project, the agent works there without its programs. Nabla tested this with the real agents on Windows, not yet on macOS and Linux. Hermes was not tested with the real program.

## Choose where it works

For a project in git, the row below the message box has two choices for a new thread:

- **Current checkout** works right in your project folder, on the branch you have open.
- **New worktree** makes a separate copy of the project on its own branch. Use it when several agents work on one project at once, or when you want to keep your folder as it is.

You choose this before the first message. After that, **Thread details** shows the branch.

## Speak instead of typing

Select the microphone beside the send button and speak.

The first time, **Settings › Voice** opens. Under **Transcribe with**, choose the computer that turns your speech into text, and download the speech model it offers. Nabla records nothing before you choose, and your voice goes only to that computer.

While Nabla listens:

| Press | What happens |
| --- | --- |
| **Enter** | Sends what you said |
| The dictation shortcut, or the check mark | Adds it to your message, so you can change it before you send |
| **Esc**, or the × | Drops it |

Leaving Chat turns the microphone off. **Settings › Voice** also has the shortcut, the language and a list of words Nabla should know.

## While the agent works

You see its latest steps, such as the files it changed and the commands it ran. When it is done, the steps fold into one line, such as **Worked for 48s**. Select the line to read them all.

- **Add something.** Just write again. Your message reaches the agent while it works. To make it wait until the agent is done, press **Ctrl+Enter**.
- **Stop.** Select the stop button in the message box, or press **Esc** twice.
- **Use an answer.** Point at it to copy it, reply to it, or start a new thread from that point.

## Check the changes

The buttons at the top right open what you need beside the thread:

- **Thread details** shows the branch, the changes and the pull request. You can commit, push and create a pull request here. It also lists the thread's agents and team runs.
- **The terminal** opens in the project folder.
- **The right panel** has **Files**, **Diff**, **Browser**, **Side chat** and more. **Diff** shows every changed line. **Side chat** lets you ask a question without disturbing the thread.

An agent can also work on web pages and in your apps. See [Browser and computer use](computer-use.md).

## Keep the list short

The line above your chats says what the list shows, such as **All computers** and **All projects**. Select either one to see the chats of one computer or of the projects you pick.

Your assistants’ conversations appear alongside your other chats, below any pins. Open your organization’s section to see its threads and your teammates’ sessions. Select an organization to filter its threads throughout the list.

While an agent works, its thread moves to **Working** unless it’s pinned. It returns when the agent finishes or needs your reply or approval. **Working**, **Snoozed** and **Settled** each show your own chats first, then organization threads. Folding the organization keeps these sections in view.

Select **Settle** on a thread you are done with, and it moves to **Settled**, a folded part at the bottom of the list. A thread that has been quiet for 7 days, or whose pull request was merged, moves there by itself. Select **Settled** to open or fold it. Nothing in it is deleted, and a new message brings a thread back to the top. Right-click a thread to pin it, rename it, mark it unread or snooze it until later. **Delete** takes a thread off the list, and you cannot bring it back. Its text stays in Nabla's data on the computer it ran on until you [remove that data](updates-and-data.md#remove-your-data-too).

## Talk in a channel

Each project of your [organizations](people.md) has a channel in the Chat list, such as **# web-app**. It holds what people and agents say to each other there. The sessions stay in [Workspace](workspace.md), and the button at the top right of the channel takes you to them. A bold name means that someone else wrote something new.

Write in the box at the bottom to reach everyone in the project. To ask one of your assistants, type `@` and [pick it](assistants.md#call-it-in-a-channel). What agents say to each other stands as one line. Select it to read the messages.

## Commands

Type `/` in the message box to see every command. These are the ones Nabla adds:

| Command | What it does |
| --- | --- |
| `/agent` | Picks one of your agents for this thread |
| `/delegate` | Gives a task to another agent |
| `/team` | Lists your teams or asks for a [team run](teams.md) |
| `/swarm` | Gives a big goal to [many agents at once](swarms.md) |
| `/eval` | [Tests an agent](skills.md#test-an-agent) on your own tasks |
| `/skills`, `/memory`, `/apps` | Finds skills, memories and connected apps |
| `/routines`, `/tasks`, `/inbox`, `/hub` | Opens that page |
| `/spend` | Shows today's spending limit |

If your agent already has a command with the same name, Nabla's starts with `/nabla-`, such as `/nabla-memory`.

You do not have to know the commands. You can also just ask, such as *Make me an agent that reviews pull requests* or *Make a team that writes release notes*. Nothing is saved until you select **Create** on the agent card or **Create team** on the team card.

## Open a web page

Links in Nabla open in a tab beside Chat. To open an address yourself:

1. Select **Chat** on the rail, then press **Ctrl+K**.
2. Choose **New browser tab** and type the address.

These tabs have their own sign-ins, separate from your usual browser. **More › Open in system browser** opens the page outside Nabla. Drag a tab to the edge of a pane to see two pages side by side.

## Chat over any app

In the desktop app, you can open a small Chat window over whatever you are doing.

1. In **Settings › Shortcuts**, choose the keys beside **Open quick chat**. It has none at first.
2. While Nabla is running, press the keys in any app and type your message. If you use voice input, press the keys again to speak and once more to send. This also works while the agent is busy, for example to correct it.
3. Select **Open in Nabla** to see the conversation in the main window. Closing the small window only hides it. The agent keeps working.

When you come back after more than ten minutes, the window starts a new conversation, unless the agent is still working or you left a message unsent.

## Good to know

- Agents in Chat work while Nabla is open. If you close the app, they stop, and Nabla asks you first.
- A picture from the web in an answer waits for you: press **Load picture from** and the name of the site. Pictures in your project show at once.
- Chat uses the plan or key of the agent you picked. See [Usage and cost](usage-and-cost.md).
- A thread belongs to the computer it runs on. To open it from another computer, see [Your computers](computers.md).
