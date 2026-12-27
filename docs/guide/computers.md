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
- One list has the chats of all connected computers.
- A chat uses the agents, folders, sign-ins and plans of the computer it runs on.

This works for Chat. Agent Hub, Workspace, Routines and Settings always show the computer in front of you.

Your agents here can also hand work to agents on the other computer. Turn on **Allow agent delegation** beside that computer under **Your devices**. Nabla asks on the other computer first.

## Decide what can connect

These switches are in **Settings › Computers**, under **This computer**:

| Switch | What it does |
| --- | --- |
| **Make this computer reachable** | Lets your other computers, the people you invited and [webhooks](routines.md#run-it-from-another-service) reach this one. Off at first. |
| **Require approval for new devices** | A computer that connects without a code from **Add a device** waits for you. Compare the six characters on both screens before you approve. |
| **Allow Remote MCP apps** | Lets your [personal assistants](assistants.md) work on this computer once you select [**Use this computer**](assistants.md#use-more-than-one-computer). |
| **Allow Direct LAN / Tailscale** | Accepts connections from your own network without Nabla Connect. Off at first, and only for people who set up HTTPS for it. |

**Authorized remote devices** lists the computers that may use this one. **Revoke** ends that at once.

**Remove** under **Your devices** takes a computer out of your account. It comes back only when someone at that computer turns on **Make this computer reachable** or signs in.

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
