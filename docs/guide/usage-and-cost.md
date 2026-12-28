# Usage and cost

Most agents in Nabla work on a plan you already pay for. The **Usage** page shows how much of each plan is left and what your agents used. Paid API calls have their own limit, and they never start without your approval.

<p align="center"><img src="../assets/usage.png" alt="The Usage page: tokens, turns, API cost and spend today, the limits of a Claude and a Codex account, and a breakdown by agent" width="100%"></p>

## See what is left of your plans

The ring near the bottom of the left rail shows how much of your plans is used, on average. It turns red only when all of them are nearly used up.

1. Select the ring to see each account, with its limits and the time until they reset.
2. Select **Usage details** for the whole page.

**Subscription limits** has a box for each account you signed in to. When an account needs you, its box has a button such as **Login**, **Change folder** or **Retry**. Some companies do not report a limit, and their box says *Quota unknown*.

## When a plan reaches its limit

In Chat, the work goes on with your next plan. Nabla picks another account of the same company first, then a plan of another company that suits the job. The new model gets the conversation and your request, and the chat shows one line that says who took over. Messages you had queued follow.

- An agent you made returns to its own model when the limit resets. Until then its page in **Agent Hub** says where it runs.
- Any other chat stays on the new model. Pick another one at any time.
- Nabla goes on only with plans you pay for already, never with an API key that costs extra.
- When no plan has room, the chat waits for the reset and says when that is.

To keep every chat on its own plan, turn off **Move on to the next plan at a limit** in **Settings › Spend**.

## See what your agents used

Choose **Today**, **7 days**, **30 days** or **90 days** at the top.

| Tile | What it counts |
| --- | --- |
| **Tokens** | Everything your agents read and wrote |
| **Turns** | Answers in Chat, and steps in team runs, routines and tasks |
| **API cost** | Paid API calls, at the prices that Nabla knows for each model |
| **Spend today** | Today's paid API calls, next to your daily cap |

**Breakdown** shows the same numbers by agent, model, team or project. **By day** shows each day, split into Chat and runs.

Work on a plan shows tokens and no price, because your plan covers it. A dash means that Nabla does not know the number. It does not mean zero.

## Set your limits

Open **Settings › Spend**.

- **Daily cap for this data folder** is the most that paid API calls may cost in a day. It is $5 at first. When the cap is reached, nothing more is sent that day, even with your approval.
- **Approval expires after** is how long an approval stays valid. It is 24 hours at first.
- **Re-approve when the estimate grows by** decides when Nabla asks you again.

## Approve a cost

When work would use a paid API, a card appears in the [Inbox](inbox.md) under **Cost approvals**. It shows the models and an estimate. Set the **Approved maximum** and approve. If you started the work yourself, start it again afterwards.

One approval covers one run. A budget for a conversation lasts until it is used up or expires, or until you select **Revoke**.

## Use an agent on an API key

Nabla starts a paid API model only when it knows the most that one request can cost. For now, no model comes with that number, so you measure each model once:

1. Open **Settings › Spend**. Under **Output cap measurements**, select **Measure cap** beside the agent, or beside the model for DeepSeek.
2. Enter the model's context window, the address of the company's page where you found it, and the day you read it. For DeepSeek they are filled in. Select **Calculate cost**.
3. Select **Run test**. This sends one small paid request.
4. Select **Save**.

From then on, the agent works in teams and routines, with your approval for each cost. A routine waits for one each time it runs. Apart from [DeepSeek](agents.md#deepseek), agents on an API key do not work in Chat.

If there is no **Save**, the test could not prove a limit, and the window says why. Use another model, a plan or a [model on this computer](labs.md) instead.

## When Nabla asks how you pay

Nabla sees by itself that Claude Code, Codex, Antigravity, Kimi Code and Hermes run on a plan. Other companies' programs, such as OpenCode, Grok Build, Copilot and Devin, do not say. Then Nabla asks *How do you pay for it?* on the provider's page, on the card of a swarm and when you start a team:

- **Subscription or free**: the agent works in teams and swarms, and nothing waits for a cost approval.
- **Pay per use**: teams and swarms leave the agent out, because Nabla cannot see what each call of such a program costs.

Until you answer, Nabla treats the agent as paid per use. A swarm starts without it and says so.

You answer once for each account. To change the answer, open the provider in **Agent Hub › Providers**, or **Settings › Spend › Billing declarations**. An agent that is signed in with an API key stays paid per use, whatever you answer.

## Good to know

- You pay each company as before. Nabla does not sell model access and does not add to the price.
- The daily cap applies to this computer only. Your other computers have their own.
- **Spend today** rounds each request up to a tenth of a cent, so it can show more than the runs add up to.
- Work you do in a terminal outside Nabla uses your plan too. It shows in the limits, but not in tokens and turns.
- Some plans can charge extra beyond the plan. Set that limit on the company's own page.
