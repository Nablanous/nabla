# Browser and computer use

An agent in [Chat](chat.md) can work on web pages and in the apps on your computer, much as you do: it reads what is there, clicks and types. Use this for work that has no other way in, such as checking a sign-up page or filling in a form. You can watch, step in and stop it at any time.

## Let an agent use a web page

Ask for it in Chat, such as *Open our test site and check that sign-up works*. The page opens in the panel to the right of the conversation. While you use that panel for something else, the page floats over the conversation.

- **Do a step yourself.** Select **Take control**, for example to sign in. The agent waits on that page until you select **Release control**.
- **Use the page afterwards.** It stays open when the agent is done.
- **Sign-ins.** This is Nabla's own browser, not your Chrome, and it starts without any of your sign-ins. A site you sign in to there stays signed in for your agents too, until you choose **Clear cookies** in the menu of the page.

The first time, Nabla downloads the browser and shows the progress. If the agent has to ask you first, a card says **Use Browser?** and what it wants to do.

To keep agents out of web pages, turn off **Agent browser access** in **Settings › Browser**.

## Let an agent use your apps

This works on Windows only, and it is off until you turn it on.

1. Open **Settings › Computer use** and turn on **Agents can use apps**. Nabla downloads the program it needs for this (23 MB) once and shows the progress.
2. Start a new thread. Say what you want and in which app, such as *Enter these four orders in the order app*.
3. When a card names an app, select **Allow in this chat**, **Always allow** or **Deny**.

With **Full access**, the agent can use apps in your chat without asking first. This does not add them to your allowed apps. Switch to another permission mode and the agent asks the next time it needs an app you haven't allowed. [Routines](routines.md), other scheduled messages, guest messages you forward and queued messages an agent edited still require approval. This also applies when you resume those turns, and in the turn where the agent first reads a message that someone else left in the chat.

<p align="center"><img src="../assets/computer-use.png" alt="A conversation where the agent asks to use an app, with Allow in this chat, Always allow and Deny" width="80%"></p>

You can keep working in your other windows. The agent does not take your mouse, and what you type stays in the window you type in. Some steps bring the app's window to the front for a moment. If another app keeps its window always in front, the agent tells you which one to move.

**Settings › Computer use** lists the apps you always allow. Select the × beside one to take it back. The agent must ask again, even with **Full access** or after you restart Nabla. This check happens before the app starts, whether the agent gives its name or its file path. Only **Always allow** restores access across chats.

If you select **Deny**, that chat cannot use the app or ask again for one minute. During that minute, other chats need your permission to use the app even with **Full access**. Choosing **Always allow** in another chat clears the denial right away. **Allow in this chat** leaves it in place.

Taking back an app or turning off **Agents can use apps** stops the agent before its next action. An action already sent to the app can still finish.

## What it may do in an app

- In an app you allow, the agent can do everything that you can do in it.
- Agents never get password managers, terminals, the security and sign-in windows of Windows, or Nabla itself, whatever you answer.
- The agent can continue in a Windows file picker only when Nabla can verify which app opened it.
- In plan mode, an agent only looks.
- Only the agent you talk to can use your apps. Agents it hands work to and the agents of a [team](teams.md) cannot.

## Stop it

Select the stop button in the message box, or press Esc twice. The agent's steps end at once.
