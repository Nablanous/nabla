# Troubleshooting

Find the line that matches what you see, and do what is next to it. When Nabla shows a problem, **Details** below the message gives the reason, and **Original message** is the text to copy when you ask someone for help.

## Installing

| What you see | What to do |
|---|---|
| *Windows protected your PC* | The installer is not signed yet. Select **More info**, then **Run anyway**. |
| Windows blocks the installer and there is no **Run anyway** | Smart App Control is on. It does not allow unsigned installers, so Nabla cannot be installed on this PC for now. |
| *Some Nabla files are still in use* | Close every Nabla window and any terminal that is open in Nabla's folder, then select **Retry**. |

## Nabla does not start

| What you see | What to do |
|---|---|
| *Nabla could not start its backend* | Select **Check for updates** first. It works even when the rest of Nabla does not. An update also helps when a newer version of Nabla has already used your data. **Open logs** shows the reason. |
| *Nabla's backend stopped* | Select **Restart Nabla**. You can resume the team runs that were cut off. |

The logs are in `%LOCALAPPDATA%\Nabla\data\logs`: `desktop.log` for the app and its updates, `backend.log` for the rest.

## Agents

| What you see | What to do |
|---|---|
| An agent you installed is not in the list | Open **Agent Hub**, then **Providers**, and select **Rescan this computer**, the round arrow at the top. |
| *Node.js isn't installed* or *Git isn't installed* | Follow the link in that message, install it, and rescan. |
| An agent says **Signed out** or asks you to sign in again | In **Agent Hub › Providers**, select it and choose **Sign in**. |
| *Sign-in didn't finish* | Select **Try again**. If the agent asks its question in a terminal, open **Show terminal output** and answer there. |
| *Couldn't switch to Grok Build* | Sign in first, then select **Retry**. On a company plan, an admin has to unify the plans first. See [Cursor is now Grok Build](agents.md#cursor-is-now-grok-build). |
| *Editing files without full access needs Grok Build 2.x* | In **Agent Hub › Providers**, select **Grok Build** and then **Switch** to get the new version. |
| **Needs review** | Nabla has not run this agent's command yet. Open the agent, read what will run, and choose **Review and enable**. |
| An agent never answers | Open its page and choose **Test connection** in the **⋯** menu. It sends one short message to the model. |
| The agent is not in Chat's model picker | Open its page and choose **Turn on in Chat**. Some agents, such as Kimi and Copilot, do not work in Chat. See [Which agents work where](agents.md#which-agents-work-where). |
| *How do you pay for it?* or *Nabla does not know how … is billed* | Answer once, and Nabla remembers it. See [When Nabla asks how you pay](usage-and-cost.md#when-nabla-asks-how-you-pay). |
| *Nabla cannot cap what … would spend* or *Can't cap what this would cost* | The agent pays per use, and Nabla does not know yet what one request can cost at most. If it has an API key, see [Use an agent on an API key](usage-and-cost.md#use-an-agent-on-an-api-key). If you pay for it by plan, see [When Nabla asks how you pay](usage-and-cost.md#when-nabla-asks-how-you-pay). |
| *This folder needs git, but git is not installed* | Install Git, then try again. Work without a folder does not need it. |

## Chat

| What you see | What to do |
|---|---|
| *Chat couldn't start* or *Chat isn't responding* | Select **Retry**. If it stays, close Nabla and open it again. |
| *Chat is off* | Select **Turn Chat on**. |
| The agent waits and nothing happens | It may be asking you something. Look at the end of the conversation and in **Inbox**. |
| A project's hooks, MCP servers or plugins do not start | Nobody has trusted them in this folder. Select the permission in the message box and then **This project's programs**. See [When a project starts programs by itself](chat.md#when-a-project-starts-programs-by-itself). |
| *This agent can't leave out this project's programs* | Trust the project in Chat, or pick another agent. |
| It changes files without asking | The conversation runs with **Full access**. Change it next to the model, and for new conversations in **Settings › New threads**. |

## Computers and people

| What you see | What to do |
|---|---|
| Your other computer is offline | It has to be on and awake, with Nabla open and signed in to the same Nabla account. |
| A code does not work | A code works for five minutes. Get a new one. |
| Two computers do not connect | Check the clock on both. It has to be right to within a minute. |
| *Pat's computer is offline* in Workspace | The organization lives on the computer of the person who made it. It opens again when that computer is back. |

## An update does not finish

- **Update failed**: select **Try again**. If you have no internet connection, Nabla keeps trying by itself.
- *Nabla … was not installed*: the old version is still there and works. An antivirus program often removes the installer. Nabla offers the update again.
- The installer stopped halfway: open Nabla again and repeat the update. Your data is in another folder and is not touched.

If nothing here helps, download the installer again from [nablanous.com](https://nablanous.com) and run it. It installs over the old version and keeps your data.
