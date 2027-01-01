# Your computers

You can use the Nabla on one of your computers from another one. For example, you start a chat on your laptop, and the agents, folders and terminals of your PC at home do the work. You do not need a VPN or an open port, because the two computers meet through a service called Nabla Connect.

<p align="center"><img src="../assets/computers.png" alt="Settings, Computers: Add a device and Enter code at the top, then the account and this computer's name" width="100%"></p>

## Connect two computers

Both computers need Nabla, and you sign in to the same Nabla account on both.

1. On the computer you want to reach, open **Settings › Computers** and select **Add a device**. If Nabla asks, sign in and select **Allow**.
2. Nabla shows a code of eight characters. It works for five minutes and only while this window is open.
3. On the other computer, open **Settings › Computers**, select **Enter code**, type the code and select **Connect**. Or open the link from **Copy link** there.

Chat then opens on the computer you reached. Each code works once, for one computer.

You can also do this on the first page that Nabla shows after you install it, with **Get a code** and **Enter a code**.

## Work on the other computer

- In a new chat, you see the name of a computer below the message box. Select it to choose where the chat runs.
- One list has the chats of all connected computers. Each row names its computer.
- A chat uses the agents, folders, sign-ins and plans of the computer it runs on.
- When an agent there suggests a new agent, a team or a routine, press its card right here. The card shows which computer it saves or runs on. Approving a cost and connecting an app stay at that computer, and the card says so.
- **Sign in to an account there.** In **Agent Hub**, pick the computer at the top and open **Providers**. Then select **Sign in** beside the account. The app signs in on that computer, so your login never leaves it.
- **See its agents.** In **Agent Hub**, pick the computer at the top. You see its agents and teams. Select an agent, then **Chat**, to start a chat with it there. You can also change its name, description, model, effort, instructions and skills. The change is saved on that computer.
- **Make an agent there.** In **Agent Hub**, select **New agent** and pick the computer beside the title. You choose from the providers and models that computer has. Add skills and apps on that computer afterwards.
- **Use its routines.** In **Routines**, pick the computer. You can turn its routines on or off and run them.
- **Answer what waits there.** Your [Inbox](inbox.md) also lists what waits on your other computers.

The last six need the newest Nabla on both computers. If the other one is older, Nabla says so.

Your own projects in Workspace and Settings always show the computer in front of you.

Your agents here can also hand work to agents on the other computer. Turn on **Allow agent delegation** beside that computer under **Your devices**. Nabla asks on the other computer first.

## Open an organization from another computer

An [organization](people.md) lives on the computer where you made it. Your other computers show it too, in Chat and in the menu at the top of the **Workspace** list. The name of its computer stands beside it. After a restart, Nabla connects by itself to the computers that already approved this one. One that you disconnected stays disconnected.

You see the same rooms, sessions and tasks there, and you can write, start agents and stop them. The agents run on the computer the organization lives on, so that computer must be on, with Nabla open. **Open in Chat** opens the conversation on that computer.

- **Invite people, change a role, a setting or the projects** on the computer the organization lives on.
- **Organizations on *Laptop*…** in the menu means that this computer is not connected to *Laptop* yet. Select it, then **Connect**. The first time, someone at that computer approves it.
- You see only the organizations of computers that use the same Nabla account. They leave the menu when you sign out.
- Your own computers do not count as people, so this needs no invitation and no extra seat.

## Decide what can connect

These switches are in **Settings › Computers**, under **This computer**:

| Switch | What it does |
| --- | --- |
| **Make this computer reachable** | Lets your other computers, the people you invited and [webhooks](routines.md#run-it-from-another-service) reach this one. Off at first. |
| **Require approval for new devices** | A computer that connects without a code from **Add a device** waits for you. Compare the six characters on both screens before you approve. |
| **Allow Remote MCP apps** | Lets your [personal assistants](assistants.md) work on this computer once you select [**Use this computer**](assistants.md#use-more-than-one-computer). |
| **Allow Direct LAN / Tailscale** | Accepts connections from your own network without Nabla Connect. Off at first, and only for people who set up HTTPS for it. |

**Authorized remote devices** lists the computers that may use this one. **Revoke** ends that at once.

**Remove** under **Your devices** takes a computer out of your account. It comes back only when someone at that computer turns on **Make this computer reachable** or signs in. It also loses the approvals your other computers gave it: after it comes back, you approve it again on each of them.

## When a computer shows Offline

1. Check that the computer is on and awake, and that Nabla is open there.
2. Open **Settings › Computers** on it. If it says *Sign-in expired*, select **Sign in again**.
3. Check that both computers use the same account and that **Make this computer reachable** is on.
4. If it says that its clock is wrong, turn on automatic date and time in Windows.

## Good to know

- Everything between your computers is encrypted from end to end. Nabla Connect passes it on and cannot read it. It knows your email, the names of your computers and when they are connected.
- A device that may use this computer can do what you can do in Chat, and in a terminal too. Add only your own devices.
- One account can have up to 20 computers.
- To work with someone else, see [People](people.md). To run a model on another computer, see [Labs](labs.md#run-models-on-another-computer).
