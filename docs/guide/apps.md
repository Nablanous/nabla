# Apps

Apps let your agents work in the services you already use, such as GitHub, Notion or Figma. An agent can read what is there and do its work in it. Each app is the official service of its maker, and you connect it for one agent at a time.

<p align="center"><img src="../assets/apps-connect.png" alt="Connect Apps in Settings with the list of apps" width="100%"></p>

## Connect an app

1. Open **Settings › Connect Apps**, or select **Add** under **Apps** on an agent's page.
2. Search by name or by what you want done, such as *make a video*.
3. Select **+** beside the app. In Settings, choose the agent that gets it.
4. Finish the sign-in in your browser. Some apps ask for a key of yours instead.

An app that still needs you is at the top of the list, under **Almost ready**. Select **Finish setup** to go back to its sign-in.

Not every app works with every agent. GitHub, for example, needs an [agent you made](agents.md), because it uses a key of your own. Some apps, such as Trello or Airtable, only let an agent you made read. They say **Read-only**. When none of your agents can use an app, the app's page says so.

## Ask for it in Chat

You can also ask in [Chat](chat.md): *Connect Linear and list my open issues*. When an agent finds out that it needs an app, it asks you with a card in the chat and in the [Inbox](inbox.md). An agent can only ask. Nothing is connected until you select **Connect**.

When you [make an agent in Chat](agents.md#ask-for-it-in-chat), Nabla picks the apps for the job and lists them on the card.

## Turn an app off or remove it

Open the agent in Agent Hub and select an app under **Apps**. There you can:

- turn the app off and on with its switch
- **Test** it, which asks the app what it can do and changes nothing
- **Disconnect** to sign out on this computer
- **Remove** it from this agent

After you remove an app, also check the app's own settings page. Some services keep the access open until you end it there.

## Apps that spend money

Some apps, such as Runway, Luma and Suno, make videos, images or music. That uses the credits you have with the company, and Nabla does not limit it. The app's page says so before you connect.

## Add your own server

An agent can also use an MCP server of your own.

1. Open **Studio › Apps**, choose **Custom MCP** and select **Add server**.
2. Give it a command that runs on this computer, or an address.
3. Choose the agent.

Nabla treats every value you type here as a secret and does not show it again.

## Where your sign-in is kept

| Agent | Who keeps the sign-in |
| --- | --- |
| An agent you made | Nabla, in the credential store of Windows |
| An installed agent, such as Claude Code | That program, in its own settings. The app then also works when you use the program outside Nabla. |

## Good to know

- An agent that may run commands on your computer can read app sign-ins that are stored there. Give such agents only the apps they need.
- Start with read access when an app offers the choice.
- Your [personal assistants](assistants.md) do not use these apps themselves. They can ask you to connect one for another agent.
