# Workspace

In Workspace, each project has one room. You see there what every agent is doing on the project, start new work and read the answers, without searching for the right chat.

<p align="center"><img src="../assets/workspace-room.png" alt="The room of a project: its agents' sessions in the middle and one opened on the right" width="100%"></p>

## Add a project

Open **Workspace** on the rail and select **+** at the top of the project list.

- **Your first project** is ready at once. It is empty, and your first message gives it a name.
- **After that**, **+** opens a window. Describe what you need and select **Continue in Chat**, or select **Quick empty project**.
- **For something you already have**, select **Set up manually** in that window, or **⋯** beside **+**:

| Choice | What it does |
| --- | --- |
| **New project** | Makes a new git repository from a name, in the `nabla-projects` folder of your home folder or wherever you choose. It can also create it on GitHub. |
| **Local folder** | Opens a git repository on this computer. For a plain folder, the window offers to set up git. |
| **Git URL** | Clones a repository from its address. |
| **GitHub repository** | Finds one of your GitHub repositories and clones it. |

Projects need Git. If it is not installed, the window says so and links to it. Install it, come back, and the choices turn on.

GitHub needs the GitHub CLI (`gh`), signed in on this computer. If it is not ready, the choice says **Setup Required** and takes you to **Settings › Projects & Git**.

You can close the window while Nabla clones. The progress stays above the project list.

## Share a folder across projects

In an organization, open a project and choose **+** → **Project in …**. Name the project and choose **Create**. It shares the folder and access with its parent. Its **Channel** and **Tasks** open separately. Use **Move to** on a conversation to change its project.

Choose **⋯** beside a project to edit or delete it. Deleting leaves files in place and returns conversations to the parent. Use **Deleted projects** → **Restore** within 30 days to bring back the project, its messages and to-dos.

## Ask an agent to work here

1. Write what you want in the box at the bottom.
2. Choose the agent and where it works: **Project folder** or **New worktree**, a separate copy on its own branch.
3. Press Enter. The work appears in the room as a new message.

Agents you start here ask before they change files or run commands. To let one do more by itself, open the session in Chat and change its permission.

## Follow the work

**Channel** shows the agent who spoke and the first six lines of the latest answer. Select **Show more** to keep reading. Select an agent working above the message box to open that session.

In an organization, choose a team, an agent or people under **To**. When agents message each other, select the reply count to read their exchange. You can allow or decline messages to your sessions right there.

Select a session to open it on the right. You can read the latest part and answer there. **Open in Chat** shows the whole conversation, and **Stop** and **Archive** are there too.

In the project list, a number means that so many sessions wait for you, a turning ring that an agent is working, and a bold name that something is new.

**Tasks**, at the top of the room, shows the tasks and runs of this project. See [Inbox and Tasks](inbox.md#follow-tasks-and-runs).

In an organization project, each column shows its first four cards. Select the button below them, such as **2 more**, to see the rest. Select **+** at the top of **To do**, then press Enter for each item. Drag a card within **To do** or use Alt + Up or Down to reorder it, then open it to set **Done when**, choose a team, or **Start now**.

When the agent finishes, the card is back in **To do** with **Open in Chat**. Check the result there, then select **Mark as done**.

## Tidy up after agents

Open **⋯** at the top right of the room:

- **Worktrees** lists every copy of the project. **Remove worktree and branch** deletes one that Nabla made. If it has changes that are not on a remote yet, Nabla keeps it and tells you what they are.
- **Activity** shows what happened in the last 30 days.
- **Archived sessions** brings back what you archived.
- **Open folder** opens the project in File Explorer.
- **Hide project** moves it out of sight and deletes nothing. You find hidden projects at the end of the list.

## Change the project

**Project settings**, in the same menu, has the name, a short description and the default branch. The description is for people. Agents do not read it.

**Autonomy** sets how much the project's [routines](routines.md) and its manager may do without asking, from **N0 Observe** to **N4 Build**. **Pause autonomous work** stops both until you turn it off again.

Select the picture beside the name to choose your own.

## Let an assistant run the project

A [personal assistant](assistants.md), such as Claude Duet or Grok Bot, can manage a project for you. It starts threads and teams, checks on them and sends you a report in the room and in Inbox. To begin, just tell it in its own chat, for example *Manage web-app in Nabla*. It asks you once.

<p align="center"><img src="../assets/web-project.png" alt="A project's room with the Manager panel open: the assistant's goal, how often it checks and when it reports" width="100%"></p>

Select its name at the top of the room to see its goal, how often it checks and when the next report comes. You can leave it a message there. **Pause** stops it from starting work, and **Remove** takes the project away from it. It cannot merge or deploy on its own. Connecting an assistant is [by invitation](assistants.md) in this version.

## Good to know

- A project belongs to the computer its folder is on.
- If you use Nabla on more than one computer with the same account, choose a computer at the top of the project list to open its organization right in Workspace. A computer that has not been connected yet asks you to select **Connect** first.
- To work in a room with other people, see [People](people.md).
