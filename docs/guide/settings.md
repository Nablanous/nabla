# Settings

**Settings** has everything that applies to the whole app. Open it with the gear at the bottom of the left rail or with **Ctrl+,**. **Done** or Esc brings you back to where you were.

<p align="center"><img src="../assets/settings.png" alt="Settings: the search field and the sections on the left, with Memory open on the right" width="100%"></p>

To find a setting, type in the field above the sections or press **Ctrl+F**. It knows other words too: *cookies* finds **Browsing data**. Pick a result, and its section opens at that setting. From anywhere in Nabla, press **Ctrl+K** and type the name of a section, such as *power*, to go straight to it.

## What is where

| Section | What you set there |
| --- | --- |
| **Account** | Sign in to Nabla or out of it, your plan, people on this computer |
| **Appearance** | A light or dark theme, or the one Windows uses |
| **Notifications** | [What tells you that work is done](#notifications) |
| **Privacy** | [Review and manage problem reports](#problem-reports) |

**Chat**

| Section | What you set there |
| --- | --- |
| **Chat** | Which key sends a message, and whether a second message reaches the agent at once (**Steer**) or waits (**Queue**) |
| **Voice** | [Speaking instead of typing](chat.md#speak-instead-of-typing): the computer that turns speech into text, the microphone and the dictation shortcut |
| **New threads** | The model, the permission and the folder a new chat starts with |
| **Diffs & reviews** | The colors of changes, and where pull requests open |
| **Projects & Git** | GitHub, branch names, how pull requests are merged, and cleaning up old worktrees |
| **Scheduled prompts** | Messages that Chat sends by itself at a set time |
| **Shortcuts** | Every shortcut, your own keys for them, and the keys for a [small chat over any app](chat.md#chat-over-any-app) |

**Agents and safety**

| Section | What you set there |
| --- | --- |
| **Connect Apps** | [Apps](apps.md) such as GitHub or Google Drive |
| **Approvals** | [When agents have to ask first](#approvals) |
| **Spend** | [Limits for models you pay by use](usage-and-cost.md#set-your-limits) |
| **API keys** | Keys for models without a subscription |
| **Agent access** | Which [personal assistants](assistants.md) may work here and what they may do |
| **Memory** | [What Nabla remembers](agent-memory.md) |

**This computer**

| Section | What you set there |
| --- | --- |
| **Power** | Keep the computer awake while agents work |
| **Browser** | Web pages inside Nabla: the search engine, whether agents may use them, and **Clear browsing data** |
| **Computer use** | [Whether agents in Chat may use your apps](computer-use.md#let-an-agent-use-your-apps), and the apps you always allow |
| **Computers** | [Your other computers](computers.md) |
| **Maintenance** | How often Nabla checks your usage, and cleaning up its own files |
| **About** | The version, updates and the **Welcome** page |

## Problem reports

Open **About › Report a problem** to describe a problem, or review a report in Chat. **Details** shows the exact text. Recent messages stay out unless you include them. Choose **Send** or **Don't send** on the computer where the report was created.

In **Privacy**, review waiting reports and check the status of sent reports. **Off** discards pending reports. **Delete all** removes your reports from this computer and Nabla after you confirm.

## Notifications

Windows can tell you when work is done:

- **For chats.** Off at first. In **Settings › Notifications**, choose a sound, a Windows notification or both for a chat that finishes, fails or needs you.
- **For runs of teams and routines.** On at first. Windows notifies you when a run finishes, fails or needs you while Nabla's window is in the background. To stop it, press **Ctrl+K**, type *notifications* and choose the line that turns them off.

### In Slack or Buzz

These messages also reach you when you are away from the computer.

1. Create an incoming webhook in Slack or Buzz and copy its address.
2. In **Settings › Notifications**, choose **Slack** or **Buzz**, give the channel a name, paste the address and select **Add channel**. **Test** sends a first message.
3. Open an agent in **Agent Hub**, find **Alerts** under **Advanced**, and choose the channel and what it should tell you: *Run finished*, *Run failed* or *Needs approval*.

The messages contain names and results such as "finished", not what the agent wrote. **Include a short excerpt** adds the first 300 characters. A [routine](routines.md#hear-about-the-results) has its own **Alerts** in its details.

## Approvals

**Approvals** is off at first. Agents in teams and routines then do what their permission allows, and Nabla keeps a record of it. To be asked before something happens, choose one of these and select **Save approvals**:

- **Ask for risky actions**: before an agent deletes something, sends something out, pays or uses a password or key. You can switch each of the four off and add your own rules.
- **Ask for everything**: before every action.

The question waits in your [Inbox](inbox.md) and shows the whole command, with passwords and keys hidden. The agent continues when you select **Allow**, and the time it waited does not count toward its time limit. Without an answer, the action is refused after 24 hours. To change that, use **Wait for an answer**.

For Chat, you choose the permission [in the message box](chat.md#choose-what-it-may-do) instead.

## Good to know

- Settings apply to this computer only. Your other computers have their own.
- Most settings save at once. **Approvals** and **Spend** save when you select their save button.
- Nabla recognizes risky actions by their names and words, so it can miss one. Give an agent only the permission it needs.
- Prices and payment are on the website, not in the app.
