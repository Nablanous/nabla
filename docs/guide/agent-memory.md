# Memory

With memory, you do not have to explain the same thing in every new chat. Nabla keeps short notes about you and your projects. Your agents look them up and add to them, whichever company's model they use. You can read, change and delete every note.

<p align="center"><img src="../assets/memory.png" alt="The Memories window: four entries, each with its place, who saved it, a tag and a date" width="100%"></p>

## See what is remembered

Open **Settings › Memory** and select **Search memories**. Under each entry you see where it belongs, who saved it and when.

- **Personal**, **Projects**, **Agents** and **Tasks** narrow the list. A tag such as `#release` shows only the entries that have it.
- **Graph** and **Split** draw how the entries are connected.
- **⋯** beside an entry has **Edit**, **History**, **Links** and **Delete memory**.

An entry marked **Unconfirmed** was saved by an agent. Select **Confirm** in its **⋯** menu if it is right, or delete it.

To see what one agent keeps, open the agent in **Agent Hub** and select **View memory** in its **⋯** menu.

## Add something yourself

1. In the same window, select **Add memory**.
2. Write one fact, preference or decision, such as *Releases go out on Tuesday*.
3. Under **Keep in**, choose **Personal** for every project, or one project. Tags are optional.
4. Select **Save memory**.

You can also ask an agent in Chat to remember something. Keep passwords and keys out of memory.

## Choose what is saved for you

**Settings › Memory** has two switches under **Automatic memory**:

| Setting | What it does | At first |
| --- | --- | --- |
| **Save finished runs and chats** | Keeps a short note of what a finished run or a longer chat was about, so that you or an agent can find it again. | On |
| **Pick out key facts** | An agent you choose reads each finished run and keeps the facts and decisions that will matter later. Each time, that agent does a short extra run on your plan or your API key. | Off |

## Let agents read your own notes

1. In **Settings › Memory**, select **Choose folder** beside **Your notes**.
2. Pick a folder with notes in Markdown or plain text, such as an Obsidian vault.

Agents in your own chats can then find and read these notes. Nabla never changes anything in the folder. It reads up to 10,000 notes of up to 512 KB each and skips files that are only in the cloud. To stop, select **Remove**.

## Find entries that use other words

Search looks for the words you type. **Search by meaning** also finds entries that say the same thing in other words. For this, Nabla needs a small model on your computer, in Ollama or in another server that uses the OpenAI format. When it finds one, a **Use … on this computer** button turns the search on.

## What leaves your computer

Memory is a file on this computer, and Nabla does not send it anywhere.

When you start a chat, the agent learns only how many entries there are and which words of your request appear in them. It then opens the entries it needs. Their text goes to the company whose model the agent uses, like the rest of your chat. With a [model on your own computer](labs.md), it stays here.

## Good to know

- An entry that an agent saved is removed when nobody uses it for about a month. What you write or confirm stays.
- An entry holds up to 4,000 characters.
- A new chat with an agent you made continues from your last chat with it in the same project. **Continued from** in the chat tells you which one.
- Agents in a terminal, and a few that cannot use Nabla's tools, get no memory.
- What agents learn in an organization's project stays with that project. With Nabla Pro, **Organization knowledge base** in the [organization's Settings](people.md#look-after-an-organization) lets the members share it.
- To take memory to another computer or keep a copy, see [where your data is](updates-and-data.md#where-your-data-is).
