# Swarms

A swarm splits one big job into pieces, gives the pieces to many agents at once and puts the results together. Then another model checks the result against your goal, and the agents work on what is still missing.

Use a swarm when the pieces do not depend on each other: one per file, page, document or candidate. When the agents have to build on each other's results, use a [team](teams.md).

<p align="center"><img src="../assets/web-swarm.png" alt="The map of a running swarm: the orchestrator on the left, three agents with their pieces, and the merged result on the right" width="100%"></p>

## Start a swarm in Chat

1. Type `/swarm` and your goal, such as `/swarm Check every page of our site for broken links`. You can also just say that you want a swarm. If it matters to you, name the model, the effort or the most agents at once in the same message, such as *only Claude Code on Haiku 5.5 at low effort, at most ten at once*.
2. The agent asks you what it cannot find out by itself. Then it shows you a card.
3. Check the card:
   - **Goal** and **Done when** say what has to be true at the end. **Edit** changes them.
   - **Agents** lists who takes part, what each one runs on and how much of its plan is left. Leave out the ones you do not want. Select a model or an effort to change it for this swarm only. The agent then runs on nothing else.
   - The button beside **Details** sets what the swarm may do: **Read and browse**, **Edit files** or **Full access**. Choose **Full access** when its agents have to run commands, such as your tests.
4. Select **Start**. Nothing runs before that.

You may also see these words on the card:

| Word | Meaning |
| --- | --- |
| **Made for this goal** | A specialist that exists for this swarm only |
| **Would help** | A tool that is worth getting first |
| **Pay per use** | This agent costs money for each call. It waits for your approval in the [Inbox](inbox.md) |
| **Let Nabla pick** | The agent runs on the model and effort you set for it in Agent Hub, or on ones that suit your goal when you set none |
| **How do you pay for it?** | Nabla cannot see whether you have a plan for this app. [Answer once](usage-and-cost.md#when-nabla-asks-how-you-pay) and it can take part |

## Watch it work

The card shows how far the swarm is. **Open** shows its map in **Runs**, from left to right: the orchestrator that splits the work, every agent with its pieces, and the merged result. Blue is still working, a green check is done, and red has failed. Select anything on the map to read what happened there or to talk to that agent. When there are hundreds of pieces, each one is a dot. Select a dot to open it. In a swarm that large, open an agent to read what it says while it works.

You can also ask the agent in the chat how far the swarm is, or tell it to stop.

A piece that fails is tried again, and another agent can take it over. When an account reaches its limit, its pieces go to another account.

When your internet connection or a provider's service breaks, the swarm waits and then goes on by itself. Pieces that were cut off start again and don't count as failed. If nothing answers for a long time, the swarm stops and keeps what is finished. Select **Resume** to go on.

## How many agents work at once

You do not have to choose a number. A swarm begins with a few agents and adds more for as long as your computer has memory and processor time for them and your accounts keep up. When your computer gets busy or a plan slows down, it uses fewer.

The agents you choose matter too. One that you made in Nabla starts with only what its job needs. One that runs with your own Claude Code or Codex setup loads all of your tools for every piece, so it needs more memory and fewer of them fit.

You can start a swarm while your computer is busy. It then begins with a few agents. When there is no free memory for even one, the swarm waits and starts by itself as soon as there is room. Its card says so, and you can stop it there.

The bar above the map says how many run now and what keeps more from starting, such as *24 running · this computer has no memory for more*. With hundreds of agents at once, the app itself can be what holds them back. Then the bar says *the app can't keep up with more*.

You can still set limits:

- **For one swarm.** Say the number with your goal in Chat, or set **Agents at once** in the settings of **New swarm**. While it works, press **−** above the map.
- **For one account.** A subscription runs up to 64 agents at once. To change that, select one of its agents on the map while a swarm works and set **Agents at once** there. The number counts for every swarm. A higher one uses up the plan faster. An API key or a model on your own computer has no such number: up to 1,000 agents can use it at once, as long as the provider or the computer keeps up.

## Very large jobs

One swarm can hold up to 10,000 pieces, and you do not have to choose a number. The orchestrator can hand out large parts. When a piece is too much for one agent, that agent asks to split it, and other agents work on the parts at the same time. When they are finished, their results become the result of that piece. When you bring a list of your own, every entry becomes a piece.

Select a piece on the map to see its parts: a dashed line goes to each of them. Select a part to see which piece it belongs to. When a part has no result, the piece is finished without it and the answer says so.

You can set limits before you start. **Pieces at most** counts every piece and every part. To keep pieces whole, turn off **Agents can split a piece that is too large**. With that off, or with an agent that you pay for each call, a swarm makes at most 60 pieces unless you set a number yourself.

Results that are only put one after another can get too long to read. Then the answer shows the first ones, and all of them are in the file `results.md`. Select **Collect results** on the map to find it.

## Change it while it works

The bar above the map has these controls:

- **−** limits how many agents work at once, **+** raises that limit and **Auto** removes it.
- **Add pieces** takes more work, one piece per line.
- **Pause** lets the running agents finish and starts no new ones.
- **Finish now** drops what is left and merges the results so far.

Select a piece to run it again or to cancel it.

To spare a plan, select an agent that uses it and then **Leave out of this swarm**. The pieces that already run there finish, and your other accounts take the rest. **Use again** brings it back.

**Stop** at the top ends the swarm. **Resume** picks up the pieces that are left, now or later.

## Get the result

The result comes back to the same chat, and the agent sums it up for you. Each point under **Done when** is marked *Met*, *Not met*, *Not sure* or *Not checked*, so you can see what is still missing. The agents work on what is *Not met* for up to two more rounds. A point that nobody can check from here, such as *the client likes it*, gets one more try and then stays *Not sure*.

Pieces, results and reasons come in the language you wrote your goal in.

When the chat's folder is a git repository, every agent that edits files works in a copy of its own. The combined changes wait on a separate branch until you agree to bring them in. Your folder and your own branches stay as they are.

For a swarm that you started in **Runs**, the branch is named above the map when the swarm has finished. Select **Review in Chat** there to look at the changes and bring them in.

## Other ways to start one

- **From Runs.** Select **Open Runs** at the top of **Tasks**, then select **+**. Describe the work, choose **Split it for me** or **I have a list**, pick the agents and select **Start swarm**.
- **Again and again.** To keep a swarm for later, make a [team](teams.md#make-your-own-team) and choose **Swarm** under **How it runs**.

## Good to know

- Many agents at once use your plans faster than one agent does. The card shows what is left on each.
- When all accounts are at their limit, the swarm waits if a plan has room again soon. Otherwise it stops with *Usage limit*. Select **Resume** when a plan has room.
- To let a swarm change files, start it in a git repository. In a plain folder the agents have no copies of their own to work in. A swarm makes only as many copies as your disk has room for.
