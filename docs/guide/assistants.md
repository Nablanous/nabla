# Personal assistants

Connect an assistant that you already talk to, such as Claude Duet, Grok Bot, Muse, dots or Gemini, and it can start work on your computer. You ask in its own app, even on your phone, and your agents do the work at home.

**For now, this is by invitation only.** The connection goes through a server that Nabla runs, and only Google accounts that were added to it can sign in. Everything else in Nabla works without it.

<p align="center"><img src="../assets/assistant-connect.png" alt="The window that connects Muse: this computer first, then a message to copy, then the steps" width="60%"></p>

## Connect an assistant

1. In **Agent Hub**, select the assistant under **Personal Agents**. One you have not connected is grey and says **Connect**.
2. Beside **This computer**, select **Set up**. Sign in to Nabla with the Google account that was invited, and turn on **Make this computer reachable**. **Allow Remote MCP apps** is already on.
3. Go back to the assistant's window and give the assistant Nabla's address. The table below shows how.
4. When the assistant opens the sign-in page, use the same Google account and keep your computer checked. Choose [**Full access** or **Ask first**](#decide-what-it-may-do), then select **Allow**.
5. In Nabla, select **Check connection**. When it shows **Connected**, the assistant has filled its place under **Personal Agents**.

| Assistant | How to give it the address |
| --- | --- |
| Grok Bot, Muse | Select **Copy message and open …** and send that message to it. |
| Claude Duet | Open Claude's connectors from the window and add Nabla there. |
| Dots | In [ChatGPT Plugins](https://chatgpt.com/plugins), select **+** then **Add custom MCP server**. Enter a name, paste the **MCP URL** and choose **OAuth**. |
| Gemini | In the Gemini web app, paste the **MCP URL** under **Connected Apps** → **Custom apps**. |

OpenAI lists custom MCP servers for ChatGPT Business, Enterprise and Edu on the web. After you choose **OAuth** in ChatGPT, read the warning, check **I understand and want to continue**, select **Create as a plugin**, install the plugin and sign in with Google.

To add a custom app in Gemini, you must be 18 or older and in the US. Use Gemini in English with a personal Google account and turn on **History**.

Do not add Nabla to a Grok Team Bot that you share: everyone in that team could reach your computer.

## Let it check Nabla on its own

Nabla can't wake an assistant that lives in another company's app. The assistant looks in on a schedule of its own instead, every three hours at first. When it opens Nabla for the first time, Nabla tells it how to set that up. You can also ask for it: say *Open Nabla and set up your regular check* in its chat.

At each check it sees what is waiting, such as your message in a channel, your answer to a report, or a chat of its own that finished. It also keeps what matters about you and your projects in Nabla's [memory](memory.md). It may ask whether it should look for news about your projects once a day.

Open the assistant in **Agent Hub** to see how often it checks, under **Checks Nabla**. **Checks stopped** means that it has not come for a while. Ask it again.

| App | Good to know |
| --- | --- |
| Grok Bot | Set Nabla's tools to **Always allow** in Grok. Otherwise a check waits for you to approve it. |
| Dots | ChatGPT may not run Nabla inside a scheduled task. |
| Gemini | Gemini asks you before each change. |

## Its name and picture

A Grok bot stands in Agent Hub under its own name and with its own profile picture, and each of your bots has its own card. The bot sends both when you connect it. If a bot is connected already, say *Send your name and profile picture to Nabla* in its chat.

- A bot that can't find its picture file asks you to add the picture to that chat once.
- You can choose the picture yourself. Open the assistant in **Agent Hub**, select its face, then choose a picture or paste one. The bot does not change your choice. To go back, select **Use the bot's own picture**.
- A dot stands under the name you gave it. Claude Duet, Muse and Gemini go by their app's name. To call one something else, open it and choose **⋯**, then **Edit name and account…**.

## Give it work

Talk to it as you always do, for example: *Ask Codex on my computer to fix the failing test in web-app*. Before it starts something, it asks you in the same chat, unless you gave it **Full access**. When you agree once, that counts for the rest of the chat.

You can follow the work in Nabla. The assistant's chats are under their project in **Chat**, where you can read along and write too. Its reports come to your [Inbox](inbox.md).

An assistant can use every agent, team and project on this computer. When the same kind of work keeps coming back, it can suggest a new agent or a team for it. It asks you in its chat, and after your yes the agent or team is ready to use. You find it in **Agent Hub**, where it says which assistant made it. An assistant can make five of them a day and keep twenty. It can also make a routine for you, which stays off until you turn it on.

To end something early, tell the assistant to stop it. It can stop only what it started itself.

## Let your agents ask it

An agent in [Chat](chat.md) can hand work to an assistant too. Say it in the chat, for example: *Ask Grok Bot what people on X say about our release*. Agents know the names of your connected assistants and what each one is good at, so an agent can also suggest it.

The request stands under **Assistants** beside the chat. In a narrow window it stands above the message box. An assistant that checks Nabla on its own takes the request at its next check. For the others you carry it over: select **Copy**, select **Open** and paste the text there. The answer returns to the chat that asked. Until then, **Withdraw** takes the request back.

- [Inbox](inbox.md) lists only the requests that you have to paste yourself.
- In **Workspace**, open your organization and select **Assistants**. You see what each assistant was asked and what it answered, and you can change what it is good at.

## Call it in a channel

In a [channel](chat.md#talk-in-a-channel), or when you write to **People** in a project's room, type `@` and pick an assistant. Then write what you want, for example: *@Duet what is left before the release?*

Nabla cannot wake an assistant that lives in another company's app. It reads your message the next time it contacts Nabla. The list shows when each one last did that, and below your message you see **Not read yet** or the time it was read. For an answer right away, tell the assistant in its own app: *Check Nabla*.

The answer stands in the channel, and everyone in the project can read it. Only you can call your assistants. A call approves nothing, so the assistant still asks you before it starts work.

## Use more than one computer

Your assistants can work on up to eight of your computers. One of them is the main computer. Work goes there unless you name another one, for example: *Do it on the laptop*.

To add a computer, open Nabla on it:

1. Open **Settings › Computers**, sign in with the same Google account and turn on **Make this computer reachable**.
2. Select **Use this computer**.

If you do not see that button, update Nabla on that computer. The button appears only after an assistant has signed in to Nabla with the same Google account.

Both computers now show which one is the **Main computer**. To change it, select **Make this the main computer** on the one you want.

When an assistant asks for a computer that it cannot use yet, Nabla on that computer shows a short message with the same button. Close the message and it does not come back.

When another computer joins or becomes the main one, Nabla on your connected computers tells you. If you do not know that computer, select **Remove** beside it under **Your devices**, then **Make this the main computer** on your own.

## Decide what it may do

You choose this when you sign in. To change it later, select the assistant in **Agent Hub** and pick another **Access**:

| Access | What it does |
| --- | --- |
| **Ask first** | It reads without asking. Before it starts work, it asks you once in its chat. After your yes, it can edit files and run commands on this computer for that job. |
| **Full access** | It starts work, edits files and runs commands right away, for 24 hours, for 7 days or for good. Commands can read secrets or permanently delete files. |

With both, it can use all your agents, teams and projects. An agent that you set up yourself keeps the permissions you gave it. Work that costs money still waits for you in **Inbox**.

An assistant that you connected before keeps its old limits until you choose. **Inbox** and **Agent Hub** ask you once for all of them: select **Give full access** or **Keep current access**.

With **Message each other**, under **Settings › Agent access**, your assistants and agents can write to one another.

## Let it look after a project

In its chat, say *Manage web-app in Nabla*. It tells you the goal and asks you once. After that, it starts chats and teams in that project without asking each time. Unless you say something else, it checks on the project every hour and reports to you at 18:00 each day. See [Workspace](workspace.md#let-an-assistant-run-the-project).

## Stop it

- To stop every assistant at once, turn off **Allow Remote MCP apps** in **Settings › Computers**.
- To keep them all off one computer, open **Settings › Computers** there and select **Disconnect**.
- To remove one, open it in **Agent Hub** and choose **⋯**, then **Remove**.

## Good to know

- Your computer must be on, with Nabla open and signed in to the same Google account.
- What an assistant reads here goes to the company that runs it, like the rest of your chat with it. That includes memory about you and your projects, but not what belongs to an [organization](people.md). The one exception is a channel where you call it. It gets your message and up to six earlier ones, never one that another person wrote.
- In most apps, Nabla cannot check that the assistant really asked you. Choose **Full access** only for an assistant you trust.
