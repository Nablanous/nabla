# CLI

`pip install -e .` installs the `nabla` command. It does two jobs:

- **`nabla`** — a full-screen chat in your terminal. Talk to an agent through the chat engine, or pick a team and run it on every prompt.
- **`nabla run`, `nabla runs` …** — subcommands for scripts: run a team, browse and rate runs, maintain the database.

<p align="center"><img src="../assets/cli-welcome.png" alt="The nabla chat" width="100%"></p>

- [The chat](#the-chat)
- [Talk to an agent](#talk-to-an-agent)
- [Run a team with /workflows](#run-a-team-with-workflows)
- [Commands](#commands)
- [Keys](#keys)
- [Subcommands](#subcommands)
- [Register local projects](#register-local-projects)
- [Agent events](#agent-events)
- [The same actions from the CLI and over MCP](#the-same-actions-from-the-cli-and-over-mcp)
- [Connect a chat service over MCP](#connect-a-chat-service-over-mcp)

## The chat

```bash
nabla                 # opens the chat when run in a terminal
nabla --no-motion     # the same, with the logo standing still
```

The chat talks to the Nabla server (`NABLA_API_URL`, default `http://127.0.0.1:8000`) through the same API as the web app. A conversation with an agent is a conversation in the chat engine, the separate app that the web app's **Chat** tab shows (see [Chat](chat.md)): the same conversation appears in the Chat tab's sidebar, where you can read it and continue it. Agent conversations need the chat engine to be set up and running. When it is not, the first screen says so and how to start it (`nabla engine setup` once, then `scripts/windows/serve-engine.ps1`), and `/workflows` still runs your teams. A team run you start here shows up in the web app's **Runs**. The chats your assistants run through MCP appear alongside your other chats, with the assistant’s picture and name. If the server is not running, the chat says so — saved teams can still run with [`nabla run`](#subcommands).

The logo animates on the welcome screen only. `--no-motion` or `NABLA_NO_MOTION=1` keeps it still. In a pipe, a script or with `nabla --plain`, `nabla` prints its help instead; `nabla chat` opens the chat explicitly.

## Talk to an agent

By default you talk to **one agent**. The chat starts with the chat default from Settings, otherwise the agent you used last, otherwise the first agent the chat engine can run.

<p align="center"><img src="../assets/cli-chat.png" alt="Talking to Claude Code in the terminal chat" width="100%"></p>

- `/agents` lists the agents you can talk to in the chat engine: Claude Code and Codex on their own sign-in, and the specialized agents you turned on with **Use in chat** in Agent Hub. Agents the chat engine cannot run are listed with the reason; they still run in teams and in tasks you delegate. Pick one with the arrow keys and Enter.
- `/model` and `/effort` pick the model and reasoning effort a new conversation with Claude Code or Codex starts with. Without an argument they open a list whose first line names what runs without a pick: **Agent's setting (…)** — the same default the web app shows — or **CLI's own setting** when nothing is named. With an argument they pick by name (`/effort high`), and `default` clears the pick. Your pick is kept for next time. A specialized agent runs on the model and effort set for it in Agent Hub, and `/model` says which. The status line and `/status` show what the next conversation starts with.
- `/permission` picks what the agent may do in a new conversation: `plan` (plans first and asks before it acts), `research` (asks before it runs a command or edits a file; the default), `edits` (edits files on its own and asks before commands) or `full` (runs commands and edits without asking). Levels above the agent's own limit are not offered.
- `/folder <path>` sets the git repository the agent works in; without one, the agent works in the chat engine's scratch folder. Attaching files from the terminal is not available yet: `/attach` points you to the Chat tab (`/web` opens the web app).

Each conversation belongs to one agent. `/new` starts a fresh conversation with the same agent, and `/sessions` lists your terminal conversations, newest first; open one to continue it, and a turn that is still running is followed again with its waiting requests. Under **older chats** the list also shows the conversations of Nabla's earlier chat; they open read-only, and `/new` starts a new conversation in the chat engine. Sending to another agent starts a new conversation, and the earlier one keeps its agent. If the chat engine refuses a message (for example, the agent cannot run now), the message stays in the input box and the reason is shown.

During a turn the agent may ask to run a command, change a file or use a permission. The request appears as a card: `y` approves it, `n` declines it, and `/reject <note>` declines it with a note for the agent. With approvals enabled, approving directs you to the web app: `Approve this in the web app: <url>`; the same request also waits under **Agents waiting for you** in its **Inbox**. A request that needs a written answer points you to the Chat tab, and a request someone already answered in the Chat tab closes here. Esc stops the running turn; closing the chat leaves the conversation running in the chat engine.

## Run a team with /workflows

<p align="center"><img src="../assets/cli-workflows.png" alt="Picking a team with /workflows" width="100%"></p>

`/workflows` lists the teams saved in the web app's **Agent Teams**. Pick one with the arrow keys and press Enter — from then on, **every prompt runs that team**.

<p align="center"><img src="../assets/cli-run.png" alt="A team run in the terminal chat" width="100%"></p>

While the team runs, each node's progress appears in the conversation, followed by the final output. When a node waits for a person, `y` or `/approve` can approve it directly with Off. With approvals enabled, it directs you to the web app: `Approve this in the web app: <url>`; allow it once in that browser session. Use `n` or `/reject`, optionally with a note, to reject from the terminal. `/stop` (or Esc) stops the run, and `/runs` opens recent runs. `/agents` switches back to a single agent.

## Commands

Type `/` to see them all; Tab or Enter completes a command.

| Command | Alias | What it does |
|---|---|---|
| `/workflows` | `/w`, `/teams` | run a team from Agent Teams — every prompt runs it |
| `/agents` | `/a` | talk to one agent in the chat engine (a chat agent, Claude Code or Codex) |
| `/new` | `/n` | start a new conversation with the same agent |
| `/sessions` | `/resume`, `/s` | open one of your terminal conversations (the Chat tab shows them too), or read an older chat |
| `/model [name]` | | pick the model a new conversation starts with |
| `/effort [level]` | | pick the reasoning effort a new conversation starts with |
| `/permission [level]` | `/perm` | pick what the agent may do in a new conversation |
| `/folder [path]` | `/cd` | set the working folder (a git repo) for chats and runs |
| `/attach <path>` | | not available in the terminal yet — attach files in the Chat tab |
| `/runs` | | recent runs — open one to see its summary |
| `/approve [note]` | `/y` | approve the waiting request or gate |
| `/reject [note]` | | decline the waiting request or reject the waiting gate |
| `/stop` | | stop the running turn |
| `/copy` | | copy the last answer to the clipboard |
| `/web` | | open the web app |
| `/status` | | server, chat engine, agent, folder and conversation |
| `/clear` | | clear the screen (the conversation is kept) |
| `/help` | `/?` | commands and keys |
| `/exit` | `/quit`, `/q` | quit |

## Keys

| Key | |
|---|---|
| Enter | send |
| Ctrl+J | new line |
| ↑ ↓ | earlier prompts (when the box is empty) |
| Esc | close a list · stop the running turn |
| Ctrl+C | stop the running turn · press twice to quit |
| Ctrl+P | command palette |
| Ctrl+N | new conversation |
| Ctrl+L | clear the screen |
| PgUp PgDn | scroll |

## API access token

The terminal chat and MCP bridge read `NABLA_API_TOKEN` first, then `<NABLA_ROOT>/config/api-token` (the checkout root when `NABLA_ROOT` is unset). The server creates that file on first start; `nabla token` can create it before the server starts too. A token must contain at least 24 characters and be valid UTF-8 text. API requests use `Authorization: Bearer <token>`; `/health` remains public.

```bash
nabla token                           # token only, one line on stdout
nabla token --path                    # file path (an environment token may override it)
nabla token --url                     # sign-in link; default NABLA_WEB_URL or http://localhost:5173
nabla token --url --web http://127.0.0.1:5173
nabla token --rotate                  # new file token; revokes all browser sessions
curl -H "Authorization: Bearer $(nabla token)" http://127.0.0.1:8000/api/auth/status
```

`--rotate` refuses while `NABLA_API_TOKEN` is set: change that environment variable instead. File rotation takes effect without restarting the server. On POSIX the token file is mode `0600`; on Windows it inherits the user profile folder's ACL. Processes running as the same OS user can still read it. With approvals **Off (track only)** a token also authorizes protected actions; enabled approvals require a browser session. Direct local browsers can obtain one automatically, and optional [tailnet trust](development.md#remote-access) can skip the remote token prompt while approvals are Off. Terminal clients, and MCP clients that do not use a [connection key](#connection-keys), still use the token lookup above.

`nabla mcp --connection <id> --token-file <path>` and `python -m backend.mcp.task_server --connection <id> --token-file <path>` can read a different token file. Lookup order is `NABLA_API_TOKEN`, explicit `--token-file`, then the root's file. A missing or rejected token is returned as an MCP tool error; the bridge stays available for a later retry. `--key-file <path>` sends the connection's own [connection key](#connection-keys) instead, and then no token is read; a rejected key is reported the same way.

## Subcommands

The run, history, connection and personal-agent subcommands work without the server. They read the same files, so their runs appear in the web app's **Runs** page too. `nabla tasks`, `nabla engine threads` and `nabla mcp` need the running Nabla server. For `nabla mcp`, see [Connect a chat service over MCP](#connect-a-chat-service-over-mcp) and [Personal agents and reports](#personal-agents-and-reports).

`python -m backend.serve` is not a subcommand: it starts the server, for a source checkout (see [Run](development.md#run)) as well as in the desktop app.

```bash
nabla home                                         # same as nabla chat: opens the chat in a terminal
nabla list                                         # saved teams
nabla run <team> "<task>"                          # run a team
nabla run ./my-team.json "<task>" --json           # run a team file; the run record goes to stdout
nabla swarm run "<big task>"                       # split one big task over your agents and merge the results (see Swarms)
nabla swarm status                                 # how far the latest swarm is
nabla evals run <eval> --agent <agent>             # test an agent on tasks with known answers and compare it (see Evals)
nabla runs --last 10                               # recent runs
nabla runs --total                                 # total calls, tokens and cost
nabla tasks --kind team --limit 20                # work you gave to agents and teams, by project (needs the server)
nabla tasks --phase done --status failed,stopped   # finished tasks that failed or stopped; More: names the next page
nabla tasks show <ref> [--json]                    # one task: status, steps, result and run history
nabla engine threads [--caller tui|task|routine] [--json]  # chat engine conversations Nabla started: your terminal chats, delegated tasks and routines (needs the server)
nabla events --agent codex --limit 50               # recent local agent events
nabla events --task 'run:<run_id>' --json           # normalized events and a follow cursor
nabla trace <run_id>                               # one chat turn's steps with their start times and durations
nabla trace --session <chat_id> [--before N]       # a chat's turns with each turn's slowest steps
nabla chat audit --connection <id>                 # what a connection did over MCP: every tool call, reads too, and its chats
nabla rate <run_id> 5 "clear and well sourced"     # rate a run 1-5
nabla resume <run_id>                              # continue a stopped or failed run
nabla tools list                                   # Studio tools: list · get · save · call
nabla tools call <id> --arg fps=25 --file srt=cues.srt  # run one Studio tool; --file fills an input with the text of a file
nabla agents profile <id> [--json]                 # inspect one agent's unified profile (--audience agent|owner)
nabla agents export --json                         # export all agent profiles as portable JSON (--audience agent|owner)
nabla route coding --prefer cost [--json]          # recommend an agent, model, effort and workflow for a task kind
nabla projects list [--json]                       # registered local projects; --all includes hidden projects
nabla projects add <path> --name <name>             # register a main checkout without changing its files
nabla projects show <id-or-name> [--json]           # inspect one project's settings and clones
nabla db status                                    # optional PostgreSQL index: upgrade · sync · status · rebind
nabla db rebind                                    # replace derived index for this root; keep canonical memory
nabla tenancy status                               # default organization, workspace and local owner
nabla tenancy repair --from saved-tenancy.json      # restore existing IDs from a valid copy
nabla tenancy reset                                # create new IDs; breaks membership and activity identity links
nabla connections list                             # who may delegate tasks over MCP: list · add · set · revoke · key
nabla connections set <id> --memory none|read|write  # change the memory tools of an existing connection; nothing else about it changes
nabla connections set <id> --chat-operate on --agent <agent-id>  # let a connection start chats with that agent; an assistant asks you in its own chat first
nabla connections set <id> --workspace-root <name>=<folder>  # add a folder a connection's chats may work in (folders are only added)
nabla connections set <id> --allow-all                 # let a personal agent use every enabled agent, saved team and registered project, also later ones
nabla connections set <id> --messages on --message-peer <other-id>  # let a connection message other agents on Nabla network; a pair works both ways
nabla connections set <id> --threads on --agent <agent-id>  # let a connection see, start and message your coding threads in Chat, with your approval (see Coding threads)
nabla connections set <id> --dev-loop on                 # let a connection list and add your projects and create worktrees in them over MCP (see Dev loop)
nabla connections set <id> --memory-context project:<project id>  # let a connection's client read and write that project's shared memory (team:<id> for a team)
nabla chat start --connection <id> --agent <agent-id> --caller-name "Nablanous PM" --caller-avatar face.png "<task>"  # a bot sharing a connection speaks with its own name and picture
nabla connections key issue <id>                   # a connection's own key, shown once: issue · rotate · revoke
nabla personal list                                # personal agents that report to Nabla: list · add · setup · remove
nabla mcp --connection <id>                        # task or report tools for an MCP client over stdio (needs the server)
nabla mcp http --connection <id>                   # the same tools over loopback HTTP for a client on this computer (needs a connection key)
nabla mcp serve-remote --public-host <name> --connection <id>  # opt-in remote gateway: personal connections' tools for cloud agents (see Remote gateway)
nabla mcp call --connection <id> <tool> --json-file <path>  # call one MCP tool once and print its JSON result
nabla mcp guide --stub                             # print the nabla-orchestration discovery stub to paste into an external agent
nabla network team --connection <id> --key-file <file>  # Nabla network as a connection: team · send · inbox · status (needs the server)
nabla trust show                                   # whether your assistants message each other without pairing: show · set
```

`nabla agents profile <id>` and `nabla agents export --json` default to `--audience agent`, which omits owner-only instructions, internal skills, unpermitted benchmark sources, emails, local paths and environment keys, and places machine-local status and capacity under `host_only`. Passing `--audience owner` requires an interactive terminal (non-interactive pipes exit with code 2).

`nabla tasks` (the same as `nabla tasks list`) reads the same tasks as the web app from the running server with the local API token (see [API access token](#api-access-token)), in two groups: In progress and Done. It takes `--kind all|personal|team`, `--team ID`, `--project ID` (`none` for tasks outside projects) and `--limit N`, and the server's other task board filters: `--scope all|personal|workspace`, `--org ID` (with `--scope workspace`), `--phase in_progress|done`, `--status` (comma-separated status words, for example `failed,stopped`), `--assignee agent:ID` or `team:ID`, and `--since TIME` (only tasks that moved at or after an ISO time; use the `generated_at` of an earlier `--json` answer). When the list has more tasks than one page, its last line, `More:`, is the command for the next page: `nabla tasks list` with the same filters and `--cursor`. `--json` prints the server's JSON answer instead of the list. It exits with code 1 when no token is found or the server refuses the request, and code 2 for a usage error or when the server cannot be reached.

`nabla engine threads` (the same as `nabla engine threads list`) lists the chat engine conversations Nabla started for you, newest first: your terminal chats (`--caller tui`) and the delegated tasks that run in Chat (`--caller task`). Each line shows the conversation's id, who started it (**Terminal** or the task), the agent, its state with how many approvals wait for you, and when it last moved; open the conversation in the web app's Chat tab. `--json` prints the server's answer instead. It reads only, with the local API token, and exits with code 2 when the server cannot be reached.

`nabla route [task_kind]` asks the router behind the `recommend_route` tool (see [Tools](#tools)) which agent, model and effort to use, over every registered agent rather than one connection's, and prints the pick and the reason; `--json` prints the whole recommendation. The task kind defaults to `general` and can also be given as `--task-kind`. `--prefer` chooses within the top quality band (`quality`, `usage_headroom`, `cost` or `speed`). When the task kind is too broad, `--field` says what the job is about, such as `engineering` or `korean` (repeat it for up to three), and `--stakes` says how much a mistake costs (`critical`, `balanced` or `economy`). Both take effect once the router has its public test data, which it downloads once a day. `--agent`, `--model` and `--effort` restrict or pin the pick, and `--other-work-blocked` says that waiting for a usage limit to reset would block other work, so the router does not recommend waiting. Like `nabla agents profile`, it defaults to `--audience agent`, and `--audience owner` requires an interactive terminal (exit code 2 otherwise).

## Register local projects

`nabla projects` reads and updates `<NABLA_ROOT>/config/projects.json` directly, without a running server. Register a repository's main checkout with `add`; linked worktrees and network or WSL paths are refused. Registration inspects Git metadata and leaves the checkout, branches and remote unchanged. Repeating the same checkout is idempotent. Main checkouts with the same normalized remote belong to one project, with a separate clone ID for each checkout.

```bash
nabla projects add ./my-repo --name my-project --default-branch main
nabla projects add ./another-clone --worktree-root C:/worktrees/my-project
nabla projects add ./my-repo --setup-json setup.json --json
nabla projects list --all --json
nabla projects show my-project --json
```

`--default-branch` records the branch future worktree creation should use. Resolution prefers an explicit base, then this setting, then the configured remote's HEAD. A repository with no remotes can use its current branch. A repository with remotes and no resolvable default requires a setting; its current feature branch is never used as a fallback. Registration itself does not fetch or create worktrees.

`--worktree-root` records a local folder outside the repository and the Nabla data folder. `--setup-json` reads a UTF-8 `.json` file containing a list such as `[{"argv":["npm","ci","--prefix","frontend"],"timeout_s":600}]`; a UTF-8 BOM is accepted. Files in credential locations are refused. Commands are stored as argument lists; registration does not execute them. The registry also preserves settings for GitHub status, pull request listing, autonomy and ignored-file inclusion. Their execution and UI are delivered separately. JSON output includes machine-local paths and setup arguments, so share it with that context in mind.

Project IDs are the first 16 hexadecimal characters of the normalized project key's SHA-256 hash. Clone IDs use the same hash length over the canonical Git common-directory path. GitHub HTTPS and SSH spellings, case differences and an optional `.git` suffix resolve to the same key. Local-only repositories use a canonical host path key. Names must be unambiguous when used with `show`; an ID always identifies one project. Invalid arguments or an unreadable registry exit with code 2 and leave the stored document intact.

## Project worktrees

`nabla worktrees` creates and prepares a separate checkout of a registered project without starting a team, agent, session or model call, and removes it with its branch when nothing would be lost. It works without a running server and shares the same data root and worktree leases with the server. The list also observes linked checkouts created outside Nabla as `external`; those IDs cannot be used for setup, managed leases or removal.

```bash
nabla worktrees list
nabla worktrees list --project my-project --json
nabla worktrees create my-project --branch topic/short-name
nabla worktrees create my-project --branch topic/from-main --base origin/main --json
nabla worktrees create my-project --clone <repo-id> --detached --json
nabla worktrees setup <worktree-id> --json
nabla worktrees remove <worktree-id> --json
```

Use an unambiguous project name or its project ID. `--clone` selects a registered clone ID from `nabla projects show`; the first clone is the default. `--base` overrides the registered default branch and remote HEAD resolution. With the default fetch policy, Nabla attempts a noninteractive fetch before fixing the base commit. A failed fetch produces a warning and uses the last available local ref; an unavailable base is refused.

Writable worktrees get a new branch created with `--no-track` from the resolved commit SHA, followed by a check that the branch has no upstream. Omitting `--branch` generates a unique `feat/task-<id>` branch. An explicit branch must be new locally and under the configured remote. Nabla refuses the project's default branch, `main`, `master`, `HEAD`, `stage/*`, `deploy/*` and reserved `nabla/run_*` names. The original checkout's HEAD, branch and files stay in place. `--detached` creates a snapshot without a branch and cannot be combined with `--branch`.

The default destination is `<clone-parent>/<clone-name>-worktrees/<branch-last-component>`; generated detached snapshots use a unique folder name. A registered `--worktree-root` changes the parent folder. The root must be a local absolute path outside Nabla data, scratch folders and every registered checkout, including linked worktrees. Filesystem roots, the home folder, network and WSL paths, and paths containing symlinks or Windows junctions are refused. An existing destination is preserved and refused. The default project limits are 20 retained Nabla worktrees and at least 10 GB free on the destination volume; reaching a limit does not remove an older checkout.

For a writable checkout, creation runs the project's registered setup argument lists in the new worktree. Each step runs without a shell, with Nabla-managed environment values and database URLs removed, and has a timeout of 600 seconds by default, up to 1800 seconds. When a step's command exits or times out, Nabla also stops any processes it left running, such as a background server, before it records the result, so a setup step cannot leave a service running in the worktree. Interrupting setup, for example with Ctrl+C, also stops the setup command and its child processes before the failure is recorded. If they cannot be confirmed stopped, the worktree keeps its lease until the CLI or server process that ran setup has exited and recovery confirms that the setup command has ended. On Linux and macOS, a process that detaches into its own session is outside this cleanup. If the remaining processes cannot be confirmed stopped, setup fails with `leftover_processes` and that worktree cannot be prepared again; create a new one. Only configure commands you trust: commands such as `npm ci` may run dependency installation scripts. Nabla does not discover setup commands from repository files, copy ignored files such as `.env`, populate submodules automatically, or borrow another checkout's `node_modules` or `.venv`. Detached snapshots always skip setup; `setup_on: never` and an empty setup list also skip it.

Progress prints `Worktree: started` and `Worktree: completed`, followed by `Setup: started` and `Setup: completed`, or `Setup: skipped` or `Setup: failed`, as applicable. `Files: deferred` and `Session: deferred` mark the later stages. Successful standalone creation ends in `idle`, with setup `ok` or `not_needed`, and releases its lease. `--json` returns the worktree record, including its ID, path, branch, fixed base SHA, warnings and progress events, and suppresses live progress lines. A setup failure exits with code 2, retains the checkout as `setup_failed` and reports its worktree ID. Logs are stored under `<NABLA_ROOT>/logs/worktree-setup/`, with redaction and a 1 MB limit.

`nabla worktrees setup <worktree-id>` retries a failed or interrupted initial setup using the project's current registered commands. It requires an unused writable worktree with HEAD still at the original base, no tracked or untracked changes outside ignored files, no merge, rebase, cherry-pick or revert in progress, and no existing lease. A successful setup, a detached snapshot or a checkout that has already hosted a run cannot be prepared again through this command. If these checks fail, create a new worktree. A confirmed dead owner can be recovered; a live or unverifiable owner keeps its lease. A setup command does not start until its process is recorded in the lease, so an owner that dies before recording it leaves nothing running. On Windows, the setup command and its child processes also end with their owner. If a setup command outlives its owner on Linux or macOS, the lease stays until that command has ended; on Linux, recovery ends a leftover setup command whose process identity it can confirm. Worktrees and their branches are retained after success and failure; creating and setting up never remove or prune them.

`nabla worktrees remove <worktree-id>` deletes a worktree that Nabla created, together with its local branch, through the same function as `DELETE /api/worktrees/<worktree-id>`. It changes nothing and says why while anything would be lost: tracked or untracked changes; commits that neither a remote-tracking branch nor the worktree's base commit contains, so push them first; a merge, rebase, cherry-pick or revert in progress; a Git lock on the worktree; a lease held by a run, setup or another removal; or a folder that no longer matches its record, such as one switched to another branch. It never removes the project's main checkout, a worktree created outside Nabla, the checkout Nabla runs from or the folder you run the command from. A link to a folder outside the worktree is refused, and on Windows so is any junction or folder symlink inside it, because Git for Windows follows junctions and deletes the files they point to; delete the link first. Ignored files, such as `node_modules`, `.venv` and local settings, are not changes to Git, so they are deleted with the folder. The remote branch is never deleted. A branch that another checkout has checked out, or that moved during the removal, is kept and reported as a warning. If you already deleted the folder by hand, the command removes the record and the branch after the same commit check. `--json` returns the worktree ID, path, branch, `branch_deleted` and warnings; a refusal exits with code 2 and keeps the worktree.

## Run options

`nabla run` options:

| Option | |
|---|---|
| `--workspace PATH` | git repository the team works in; Nabla creates a run branch there, except for a swarm, whose agents edit copies and leave the changes on a branch of their own, and except in the checkout Nabla itself runs from (its code or data folder, or the main checkout of that repository), whose branch a run never switches; use another worktree of it to get a run branch |
| `--no-branch` | work on the current branch instead |
| `--permission full\|edits\|plan\|research` | `full` (default, or the team's `policy.permission`), `edits` (file edits only, sandbox kept), `plan` (read-only, plans only) or `research` (read-only, investigates and delivers findings; see [Research runs](#research-runs)) |
| `--plan` | same as `--permission plan` |
| `--network` / `--no-network` | allow or deny web search and page reads for every node that does not set its own `network` (see [Research runs](#research-runs)) |
| `--json` | print the full run record as JSON on stdout |
| `--mock` | use mock agents — no tokens spent |
| `--auto-approve` | approve human gates automatically in policy Off; All and Auto refuse it before execution |

Without `--auto-approve`, a run stops at the first human gate and says so. `nabla resume <run_id> --auto-approve` works only in policy Off. `resume` also takes `--json` and `--mock`. Runs started from the web app or the chat wait at the gate; approve once in the web app.

### Paid models in the terminal

A run that would spend money per use passes the same cost check as in the app, before anything starts. `nabla run`, `nabla resume`, and `nabla swarm run` or `nabla evals run` in the terminal's own process then stop with one line and exit code `2`:

- **The cost waits for you.** Approve it in Nabla's **Inbox**, then run the same command again. One approval covers one run up to the amount on the card, and a resumed run asks again. A cost cannot be approved in the terminal.
- **Nabla does not know how it is billed.** A vendor's CLI does not always say whether you pay by plan. Say it once in Nabla under **Settings › Spend**, then run the same command again. A swarm starts without such an agent and names it.
- **Nabla cannot cap it.** This is the answer for a vendor's CLI that you pay per use, and for a model that can bill usage credits outside the subscription, such as Claude Fable. The line names the agent and the model, and says what to change. A Claude Code step without a model runs on Fable, so give it a model.

Subscriptions, models on this computer and `--mock` start as before.

### Agent events

`nabla events` reads the local `audit/<UTC date>.jsonl` ledger without a running server or database. It shows the latest 100 work events, newest first, and accepts `--agent ID`, `--task ID`, `--session KEY`, `--kind K`, `--since DATE` and `--limit N` (1 to 500). `--kind` accepts a canonical name such as `turn.completed`, a legacy name such as `node_end`, or a kind group such as `task`. Dates and ISO timestamps are interpreted in UTC when no timezone is given.

```bash
nabla events --session 'chat:<session_id>'
nabla events --kind usage --since 2026-10-01 --json
nabla events --agent codex --follow --json
```

`--json` returns `{events, next}`. `--follow` first prints the recent events and then polls for appended events once per second; with `--json`, each event is a separate JSON line. Ctrl-C exits with code 130. Older rows are normalized while reading, and the command leaves the ledger unchanged. Appends from other local CLI processes are included.

Events include task, session and turn correlations, usage samples, and trace span metadata when the writer knows it. Missing tool timings and model calls stay unknown. A span view over this ledger, an HTTP event endpoint, a database index and vendor tool tracing are planned separately. The steps of a chat turn are a different view: see [Chat turn trace](#chat-turn-trace).

### Chat turn trace

`nabla trace` shows what one chat turn did — a turn of a bot chat or a shared session, or of Nabla's earlier chat — step by step, without the server: thinking, messages, model time, each tool call with its result, approval waits and the answer, each with its start time from the start of the turn and its duration. The three slowest steps are listed after the steps, and one line says where the agent's thinking comes from. A conversation in the chat engine (the Chat tab or the terminal chat) shows its own work in the Chat tab instead.

```bash
nabla trace <run_id>                    # one turn (its run id, from Runs)
nabla trace <run_id> --node <id>        # one node of a multi-step turn
nabla trace --session <chat_id>         # the chat's last 20 turns (--limit 1-100), each with its slowest steps
nabla trace --session <chat_id> --before 21 --json
```

`--json` prints the same JSON as the web app's trace, apart from the time it was made. A run whose process stopped without closing it reads as *unknown*, not as running, the same as in the web app. Exit codes: 0 for a result, 1 when the run or chat is not found, 2 for a usage error.

### MCP audit

Every MCP tool call a connection makes, reads included, adds one line to the same ledger. `nabla mcp`, `nabla mcp call`, `nabla mcp http` and `nabla mcp serve-remote` all write it, with the tool name, the chat or task it was about, whether it worked and how long it took. Arguments, results and keys are not written. Inside a chat that a connection runs, what the agent does (its turns, tool calls and model calls) carries `origin.via: mcp` and that connection. The `nabla chat` commands of a connection write the same lines with `origin.via: cli`.

`nabla chat audit` reads them without the server, newest first:

```bash
nabla chat audit --connection ops-bot
nabla chat audit --connection ops-bot --tool chat_get,chat_list --since 2026-11-01
nabla chat audit --session '<session_id>' --json
nabla chat audit --via cli --calls --follow
```

`--calls` keeps only the tool calls and `--via mcp` or `--via cli` keeps the rows that came over MCP or from the `nabla chat` commands. `--limit`, `--since`, `--json` and `--follow` work as they do for `nabla events`. Run it, like the bridge, with the same `NABLA_ROOT` as the running server. MCP calls stay out of the default **Runs › Activity** list because bots poll often; `nabla events --kind mcp` and `GET /api/audit?kind=mcp` show them.

### Exit codes and run status

`nabla run` and `nabla resume` end with one of these codes:

| Code | Meaning |
|---|---|
| `0` | The run **completed** and left no verification unresolved. |
| `1` | The run failed, was stopped or ran out of calls. It is also the code of a run that finished with an unresolved loop that has no checker: a manager loop that used up its budget, or a loop that only has `max_iterations`. |
| `2` | Nothing ran: the team did not validate, a model or the working folder was unavailable, the approval policy refused `--auto-approve`, a [paid model](#paid-models-in-the-terminal) waits for your approval or cannot be capped, or the run was not found. |
| `3` | **Verification failed.** The run finished its calls, but a check never passed: a loop whose condition reads a verdict used up its rework rounds, a checker gave no readable verdict, or a handoff failed re-verification. The run's status is `verification_failed`, not `completed`. (A checker that is the run's final node and fails to run at all ends the run as `failed`, code `1`.) |
| `130` | You pressed Ctrl+C twice to force a quit. |

Codes `0`, `1` and `2` are unchanged. Anything other than `0` means the result should not be used as it is. A script can read `3` as "the work was done but not checked": keep the draft and ask a person, where `1` means there is nothing to keep.

A `verification_failed` run prints each unresolved check as a `⚠` line on stderr, then a summary line that counts the failed items and keeps `run_id=` last:

```text
⚠ Verification not passed — 'fact_check' verdict unresolved after 2/2 rework rounds (last verdict=fail) · claim A / claim B / claim C
— verification_failed · 7 calls · 523.011s · $0.304928 · 3 failed items · run_id=e7cf4cbc8373
```

The final output (stdout, or `final_output` in the `--json` record) starts with `⚠ UNVERIFIED — verification did not pass`, then names each unresolved check and lists the failed items, and ends with the last draft from the node that did the work (a prose checker's own text is added too, since it may be the deliverable or only a critique), so it cannot be read as a checked result. With `--json` the record carries `"status": "verification_failed"` and the checks in `outcome.unresolved`. `nabla resume <run_id>` accepts such a run (only `completed` runs are refused). The rework rounds already spent are kept: a run that used them all ends the same way without new calls, and a run whose checker gave no readable verdict runs the checker again.

To make a passing run hand over the report instead of the checker's verdict JSON, name the key that holds the report in the checker's `display_field` (**Field to show as the answer** in the editor). For a research team that researches, writes a cited summary and fact-checks it:

```json
{
  "id": "fact_check",
  "output_contract": "structured_json",
  "output_schema": {
    "verdict": "pass|fail",
    "failed_items": "list - claims that failed and why",
    "feedback": "str - what the summarizer should fix",
    "verified_summary": "str - the full verified summary, sources kept"
  },
  "display_field": "verified_summary"
}
```

A passing run's final output is then the `verified_summary` text; `verdict` and `failed_items` stay in the run record (`outcome.verifier_verdict` and each node's `output_parsed`). Without `display_field` the final output is the whole verdict JSON and validation warns. A run that fails verification does not use this key: its final output is the marked draft described above.

Progress goes to stderr, one line per event — `▸` a node starts, `✓` or `✗` it finishes, `↺` a loop goes around again — and stays stable for scripts that parse it. The result goes to stdout. Lines that start with `⚠` are notices, such as `⚠ web_research network allowed — network is allowed only in the prompt — this agent has no switch for it` or, in a research run, `⚠ web_research read-only — read-only research is only partly enforced by this agent`.

Between those lines, `nabla run` and `nabla resume` also show what the nodes are doing, and `NABLA_PROGRESS` sets how much: `write` (the default) prints a `✎` line for each tool call that changes a file, `full` adds the other tool calls, thinking, messages, status lines and failed tool results, and `off` prints none of them. Any other value counts as `write`. Each of these lines starts with two spaces and a mark (`✎`, `·`, `…` or `›`), so it is never read as a `▸`, `✓`, `✗` or `↺` line.

### Research runs

`--plan` tells every node to write a plan, so a team that is meant to investigate hands back a plan to investigate. `--permission research` is the read-only mode that delivers: no edits and no state-changing commands, but the nodes are told to investigate and give their findings, with sources.

```bash
nabla run research-scan "what changed in coding agents this week?" --permission research
```

Research is wider than `plan` and narrower than `edits` (`plan` < `research` < `edits` < `full`), and it is a ceiling the way `plan` is: a node that asks for `edits` or `full`, or an inherited agent that would default to `edits`, runs as `research` in a research run, while a node set to `plan` stays `plan`. A `plan` run caps a node set to `research` at `plan`, and an agent whose permission limit is `plan` cannot run research. A single node can opt in inside any run with `"permission": "research"`. Unlike `plan` in a multi-node team, a research node is read-only for the vendor in every team shape: an unmarked isolated node is never widened to `full`. `resume` keeps the mode, and `policy.permission` in the team file is the default when you pass neither `--permission` nor `--plan`.

**A node that runs in a terminal cannot be a research node.** A terminal session (`transport: pty`) starts the agent's own interactive program with your own settings, so Nabla cannot pass it the read-only flags; read-only would only be a request in the prompt. Research is the mode that promises read-only, so a node that would run in a terminal inside a research run (or that sets `"permission": "research"` itself) stops before it starts, with an error that says to set `"transport": "headless"` on that node. Saving a team with `"permission": "research"` on such a node is an error, and a team whose `policy.permission` is `research` gets a warning for each terminal node. Desktop agents such as Claude Code and Codex run in a terminal unless the node says otherwise, so a research team sets `"transport": "headless"` on them, as the example below does. `plan`, `edits` and `full` are unchanged.

Research nodes write no files, not even to their artifact folder: opening just that folder would need a writable mode, and then the run is no longer read-only. What a research node delivers is its answer, which the next node receives and the run record keeps. With `--workspace`, the working-folder note a research node receives says to read the folder and not to write to it, but Nabla itself still writes its own bookkeeping there, as it does for `plan`: the safety-net run branch (unless you pass `--no-branch`), a `.nabla/` folder with copies of upstream outputs, and any attachments.

**Network is a separate switch, per node.** `network: true` lets a node search the web and read pages; `network: false` turns that off. The node field wins over `--network` / `--no-network` (or `network` in the run request), which wins over the team's `policy.network`. When none of them says anything, a research run denies the network for every node, including a node that was narrowed to `plan`, and so does any node that sets `permission: research` itself, even when a `plan` run or an agent's permission limit lowers it to `plan`; every other node keeps what the agent does by default. `resume` keeps the choice. The setting is independent of the file permission, so it also works in `plan`, `edits` and `full` runs. A team that researches the web, summarizes without it, and fact-checks against sources:

```json
{
  "meta": {"id": "research-scan", "name": "Research scan", "status": "testing"},
  "graph": {
    "nodes": [
      {"id": "web_research", "agent_ref": "agy",    "transport": "headless", "harness_mode": "isolated",
       "role_prompt": "Investigate the topic and cite every source URL.", "network": true},
      {"id": "summarize",    "agent_ref": "claude", "transport": "headless", "harness_mode": "isolated",
       "role_prompt": "Write a cited summary from the research."},
      {"id": "fact_check",   "agent_ref": "codex",  "transport": "headless", "harness_mode": "isolated",
       "role_prompt": "Open the sources and judge each claim.",
       "network": true, "output_contract": "structured_json",
       "output_schema": {"verdict": "pass|fail", "failed_items": "list", "feedback": "str"}}
    ],
    "edges": [
      {"from": "web_research", "to": "summarize",  "transfer": {"mode": "relay", "payload": "full"}},
      {"from": "summarize",    "to": "fact_check", "transfer": {"mode": "relay", "payload": "full"}}
    ],
    "final_output": "fact_check"
  },
  "policy": {"workspace": "none", "permission": "research"}
}
```

How each vendor holds the setting differs, and the run record says which way each node got:

| Agent | Read-only research + `network: true` | `network: false` (also the research default) |
|---|---|---|
| Claude Code | tool list `Read, Glob, Grep, WebSearch, WebFetch`, permission mode `dontAsk` (not `plan` mode, which asks for a plan) | the same list without the two web tools |
| Codex | read-only sandbox kept, plus a read-only permission profile with network enabled and `web_search=live` | read-only sandbox, `web_search=disabled` |
| Kimi, Grok Build | the read-only tool list keeps the web tools | the web tools are removed (Grok Build also gets `--disable-web-search`) |
| Antigravity, other CLIs | no switch: Antigravity keeps its read-only mode (`--mode plan`), other CLIs are only asked to be read-only in the prompt; the network is left to the agent and only the prompt asks | prompt only |
| ACP agents | the agent's own tools and sandbox decide | a `fetch` tool call is refused, but only when the agent asks first; recorded as `partial` for agents measured to ask before every tool, otherwise `prompt-only` |
| API chat models | nothing to switch | nothing to switch, unless the node uses MCP servers: those are not switched off, so the denial is only asked in the prompt |
| Deep Research models | web search is the job itself, nothing to switch | no switch: the model searches regardless, so the denial is only asked in the prompt |
| Terminal sessions (`transport: pty`) | not accepted in a research run (see above); elsewhere prompt only | the same |

Where a vendor cannot hold the setting, Nabla keeps the safe option (read-only; never a wider sandbox to make the network work) and says so. Read-only itself is reported the same way: a research node whose agent only asks for it in the prompt (other CLIs) or enforces it in part (Antigravity, some ACP agents) gets a `⚠ <node> read-only` line when it starts. A call that really resumes a session from an earlier chat turn keeps the tools that session started with on an agent that fixes its tools when a session starts (Kimi in inherit mode), so that call is recorded as `prompt-only`, not `partial`; an agent that cannot resume the session starts a fresh conversation with this run's settings and is recorded as usual. The network notice is a `⚠` line in the CLI stream (again after a model fallback, because the replacement model can hold less than the first one), a warning when you validate the team, and a `network` object on every node execution in `run.json` (`requested`, `source`, `effective`, `enforcement`, `note`) next to `permission` (what the node was granted) and `native_permission` (what the vendor received). `enforcement` is `enforced`, `partial` (web tools are switched, but commands the agent runs, the MCP servers the node uses, or your own agent settings in an inherited harness may still reach the network), `prompt-only` or `n/a`. A node that uses an agent's own harness (`harness_mode: inherit`) is never recorded as `enforced` (neither its network setting nor its read-only mode, `permission_enforcement`), because your allow rules and MCP servers run next to Nabla's switches; an isolated node (`harness_mode: isolated`, the default for a node that is not an inherited desktop agent) drops them. On Windows, Codex's read-only sandbox blocked the model's shell commands on the machine where this was measured (Codex 0.163.0), so its web access there is the hosted search tool. Under `codex sandbox` with network enabled, commands that use Windows' own TLS stack (`curl.exe`, PowerShell) failed while Python and Node got through.

Allowing the network lets that node send requests, including its prompt text and anything it can read, to the sites it opens. Turn it on only for the nodes that need it. A team saved by an MCP connection cannot set `network` or `policy.permission` (a person adds them in Nabla), and a connection whose limit is `plan` cannot hand over a team with a `research` node.

The first server startup or CLI call creates the default identity in `config/tenancy.json`, with a matching `config/tenancy.json.bak`. Existing runs, teams, agents, conversations, Inbox and audit files stay in place and retain their contents. `/health` reports `tenancy` as `ready`, `recovered` (restored from the copy), `invalid` (both files damaged), or `unavailable` (storage or protection failure). Invalid or unavailable tenancy disables the optional run/chat index; file-based features continue and no replacement IDs are generated automatically. Use `nabla tenancy repair --from FILE` to restore the previous identity, or `nabla tenancy reset` to deliberately create a new one. Reset breaks membership and activity identity links and leaves the existing index bound to the old workspace until an explicit rebind.

An optional index database belongs to one workspace. On its first connection, Nabla checks that its existing run paths and conversation files belong to the current data folder before recording that binding. A database containing only Nabla's run/session sync markers counts as empty. Another workspace, missing proof files, or an invalid identity makes the index fall back to file mode without reading, syncing or pruning its rows. Older NULL tenancy columns belong to the database's bound workspace; unchanged files are not re-indexed just to fill those columns.

PostgreSQL also holds **canonical memory**, which has no file fallback. Index binding refusal does not disable that memory: it uses a separate connection check and retains the existing personal/task access rules. This binding is not a memory isolation boundary; two roots with credentials for the same PostgreSQL database still reach the same memories under those rules. Person/workspace memory isolation is deferred to MPM1. SQLite memory remains in the data folder's `memory/memory.db`.

Connection outages are cached for 15 seconds for both the index and PostgreSQL memory; changing the workspace does not restart that connection attempt. Schema upgrades run independently of index ownership proof, so an unbound index, missing proof files, or damaged/unavailable tenancy does not prevent memory tables from being installed. A valid identity that differs from the database's existing workspace binding still refuses schema changes. Index reads, writes, sync and prune retain the binding check.

To recover a refused index on the intended database, restore a valid tenancy identity first and stop other processes using that index. Then run `nabla db rebind`. This explicitly clears only `runs`, `run_calls`, `chat_sessions`, and `app_state`, binds the index to this root, and rebuilds it from this root's files. Other roots then refuse that index. Canonical memory tables, their sources/vectors, schema revision, and original files are preserved; if re-indexing is interrupted, retry `nabla db sync`. Do not empty or replace a PostgreSQL database to fix an index binding: that would delete or orphan canonical memory. Back up PostgreSQL memory with `pg_dump` before changing database configuration.

If the refused database still has a pre-MP1 schema, `rebind` clears and replaces the binding but returns exit code 2 with an upgrade instruction. It never runs schema migrations itself. Complete recovery with `nabla db upgrade`, then `nabla db sync`; the new binding lets those commands proceed.

### Swarms

A swarm splits one big task into pieces, hands them to many agents at once and merges the results. See [Swarms](swarms.md) for how it works.

```bash
nabla swarm workers                                          # who can join, and how much of each plan is left
nabla swarm workers --task "Check every module"              # also who would lead this task and which models would work on it
nabla swarm run "Check every module for unclosed files"      # the orchestrator splits the task
nabla swarm run "Summarize each page" --items pages.txt      # your own list: one piece per line, or a JSON list; nothing is planned
nabla swarm run "Port the tests" --workspace . --agents claude,codex --check --max-workers 8   # never more than 8 agents at once
nabla swarm run "Sort the reviews" --agents claude --with "claude,model=Haiku 5.5,effort=low"   # this model and effort, for this swarm only
nabla swarm run "Review each contract" --items contracts.txt --depth 0   # keep every piece whole; without it, an agent may split one that is too large
nabla swarm run "Port the app" --workspace . --permission full --done "The tests pass" --done "No old module is left"   # another model checks these points at the end
nabla swarm status [run_id]                                  # accounts, pieces and what each one waits for
nabla swarm show <piece> [--run <run_id>]                    # one piece: its task and its result
```

`run` uses every agent that can work right now unless you name them with `--agents`; an agent that costs per call, runs in the cloud, is limited or has a plan for interactive use only (Kimi Code) joins only by name. `--coordinator` picks the agent that splits and merges. Each agent works with a model and effort that suit the task, which the command prints as it starts; an agent whose model or effort you set keeps it, and `--models own` lets every agent use its own. `--with` names the model or effort of one agent for this swarm, and it runs on nothing else; `only=pieces` or `only=lead` limits that to its pieces or to splitting and merging. `--collect` joins the results as they are, `--check` has another agent check every piece. `--done` says what must be true at the end, up to eight points: a model that did not write the answer checks each one, what is missing is handed out again, and the answer ends with the points that are met and not met. `--experts` adds specialists for this run only, from a JSON list of `{name, does, instructions, skills, agent, model, effort}`; Nabla picks an agent for each one that names none. `--tools` gives every agent of the swarm up to six saved tools made of code, by id. A swarm runs as many agents at once as this computer and your accounts have room for; `--max-workers` sets a limit. `--max-items`, `--rounds` and `--attempts` set the others. The options of `nabla run` for the folder, permission, network, `--json` and `--mock` work here too. When Nabla is open, the swarm runs in it, so the map in the app and the commands below steer the same swarm; `--here`, `--mock` and `--auto-approve` keep it in this terminal, and so does a closed Nabla. A swarm that runs in the terminal can only be stopped (Ctrl+C), not steered. The answer goes to stdout and the exit codes are those of `nabla run`.

Steer the swarm that is working (add `--run <run_id>` when there are several):

| Command | |
|---|---|
| `nabla swarm add "<piece>" …` | give it more pieces |
| `nabla swarm scale N` · `nabla swarm scale auto` | never run more than N agents at once, or as many as there is room for |
| `nabla swarm cancel <piece>` | drop one piece |
| `nabla swarm retry [<piece>]` | try one piece again, or every piece that has no result |
| `nabla swarm leave-out <agent>` · `nabla swarm use <agent>` | give the account of this agent no new pieces while the ones that run finish, or use it again |
| `nabla swarm pause` · `nabla swarm resume` | hand out no new pieces for now, or go on |
| `nabla swarm finish` | drop the open pieces and merge what is done |

One subscription account runs up to 64 agents at once. `nabla swarm account <agent> N` changes that for the account the agent uses, in every swarm, and `nabla swarm account <agent> default` changes it back. It needs an open Nabla.

A saved team that runs as a swarm starts with `nabla run <team>` like any other team, and `nabla resume <run_id>` continues a swarm that stopped at a usage limit without doing finished pieces again.

### Evals

An eval with tasks tests an agent on your own kind of work. Nabla gives the same tasks to the agent and to what you compare it with, grades every answer and says which setup to use. See [Test an agent](skills.md#test-an-agent) for how it works.

```bash
nabla evals list                                             # saved evals
nabla evals run ledger --agent bookkeeper --dry-run          # what would be compared and how many answers that takes; starts nothing
nabla evals run ledger --agent bookkeeper                    # compare it with what Nabla suggests
nabla evals run sums.json --agent claude --with codex --with effort=high --with plain   # your own tasks and your own choice
nabla evals results ledger                                   # the tests this eval was used in
nabla evals show [test_id]                                   # one test: the scores, what to use and the answers that were wrong
nabla evals use [test_id]                                    # set the agent to the setup the test suggested
```

`run` takes the id of a saved eval, or the path of a JSON file with tasks, which is saved as an eval first. The file holds a whole eval or just the list of tasks:

```json
[
  { "id": "vat", "task": "A bill of 1,320,000 won includes 10% VAT. How much of it is VAT?", "source": "Worked out by hand",
    "check": { "kind": "number", "equals": 120000 } },
  { "id": "account", "task": "Which account does an employee dinner go to?", "source": "Our chart of accounts",
    "check": { "kind": "text", "equals": ["Employee benefits", "Welfare expenses"] } }
]
```

`text` lists every spelling that is right. `number` may add `within`, how far off is still right. `tool` hands the answer to a saved tool made of code, `{"kind": "tool", "tool": "prime-check", "answer_as": "numbers", "expect": true}`, for tasks with more than one right answer. `points` lists up to six things a right answer has; another model looks for them, so it costs more calls and is less exact. An eval holds up to 40 tasks.

`--with` names what to compare with and can be repeated: an agent (`codex`), an agent with other settings (`codex,model=…,effort=high`), the same agent with other settings (`effort=high`), or `plain`, the same agent without its instructions, skills and tools. The agent's own setup always takes part. Without `--with`, Nabla suggests setups that suit the work. `--stakes critical|balanced|economy` says how much a mistake costs, `--repeat` asks every task more than once, and `--permission` sets what the agents may do (`research`, the default, reads only). Every answer is one call to a model, so a test makes as many calls as tasks times setups, plus the checks of `points`. When Nabla is open, the test runs in it like a swarm; `--here` and `--mock` keep it in this terminal. `nabla resume <run_id>` continues a test that stopped.

`use` needs Nabla to be open. It changes the agent's model and effort, or makes a new agent with the same instructions when the better setup runs on another harness.

## The same actions from the CLI and over MCP

Nabla keeps one ledger of what a person can do in the web app and which `nabla` command and MCP tool do the same thing. A governance test checks every row against the server's real routes, the registered tools and the CLI parser, so an action listed here exists, and an action marked planned is not quietly missing. Use this section as the map: an agent running on this computer uses the `nabla` command (with the API token, see [API access token](#api-access-token), and `--json` where a command offers it); an agent connected over MCP uses the tool, and any tool can also be called once from a script with [`nabla mcp call`](#nabla-mcp-call). A connection only sees the tools of the capabilities a person turned on for it (see [Tools](#tools)).

**Available from both sides today.**

| In the web app | `nabla` command | MCP tool |
|---|---|---|
| Chat (a connection starts the chat; your own chats run in the chat engine) | `nabla chat start` | `chat_start` (an assistant asks you in its own chat first) |
| Chat › a personal agent’s chat | `nabla chat send` | `chat_send` |
| Chat › a personal agent’s chat · Runs (earlier chats) | `nabla chat show` | `chat_get` |
| Chat › conversation list | `nabla chat sessions` · `nabla chat agents` | `chat_list` · `chat_agents` |
| Chat › a personal agent’s chat › Stop · Close chat | `nabla chat stop` | `chat_stop` |
| Agent Teams › Run | `nabla run` | `request_team_run` (personal connections; the assistant asks you in its own chat, then the run starts) |
| Tasks · Team › Tasks | `nabla tasks` · `nabla tasks list` · `nabla tasks show` | `list_tasks` · `get_task` (a connection sees the tasks it delegated) |
| Chat › `/swarm` · Runs › New swarm | `nabla swarm run` | `delegate_task` · `request_team_run` (a team that runs as a swarm) |
| Runs › New swarm (who can join) | `nabla swarm workers` | `list_agents` (a status word for each agent, not what is left of your plans) |
| Runs › a run › Swarm map | `nabla swarm status` · `nabla swarm show` | `get_task` (its `swarms`) |
| Nabla network | `nabla network team` · `nabla network send` · `nabla network inbox` · `nabla network status` | `list_team` · `send_message` · `check_inbox` · `message_status` |
| Inbox › a handoff | `nabla handoffs pack` · `nabla handoffs submit` · `nabla handoffs respond` | `get_handoff_pack` · `submit_handoff` · `respond_handoff` (a connection with **Handoffs** on takes over or declines a handoff sent to it, or withdraws its own) |
| Agent identities (public `npub`) | `nabla agents identity list` · `nabla agents identity show` | `list_agents` · `chat_agents` |
| Workspace list (projects) | `nabla projects list` · `nabla projects show` | `project_list` · `project_get` (a connection with **Projects** turned on; see [Dev loop](#dev-loop)) |
| Add project | `nabla projects add` | `project_add` (a local folder, a repository address or a GitHub `owner/name`; never a new GitHub repository) |
| Workspace › a project's box › New worktree | `nabla worktrees create` | `worktree_create` (a new branch from the project's base) |

**Available from one side today.** The missing side is either planned, in which case it ships with the rest of that feature, or deliberately absent.

| In the web app | `nabla` command | MCP tool |
|---|---|---|
| Trace | `nabla events` | planned: `task_trace` |
| Settings › Agent access › Message each other | `nabla trust show` · `nabla trust set --messages` (turns it off; turning it on needs the browser) | none by design: an agent cannot widen its own trust |
| Runs › Activity (what connections did over MCP) | `nabla chat audit` · `nabla events` | none by design: the audit ledger is for people; a connection reads its own chats with `chat_get` |
| Tasks › Open in Chat · the terminal chat (chat engine conversations Nabla started) | `nabla engine threads` | none by design: an agent works with chat engine conversations through the chat engine's own tools |
| Runs › a run › Swarm map (add pieces, change how many work at once, cancel, run again, leave an account out, pause, finish) | `nabla swarm add` · `scale` · `cancel` · `retry` · `leave-out` · `use` · `pause` · `resume` · `finish` | none by design: adding work to an approved run is a person's call; an agent stops the task with `cancel_task` or asks for a new one |
| Runs › a run › Swarm map › an agent (how many agents its account runs at once) | `nabla swarm account` | none by design: a higher number uses up a plan faster, so a person sets it |
| Chat › `/eval` · Studio › Skills › Evals › an eval › **Test in Chat** | `nabla evals run` | none by design: a test calls models many times, so a person starts it |
| Studio › Skills › Evals › an eval › **Results** | `nabla evals results` · `nabla evals show` | none by design: the results hold the full answers and name your accounts |
| Studio › Skills › Evals › an eval › **Results** › **Use this setup** · **New agent on …** | `nabla evals use` | none by design: a person sets what an agent runs on |
| Workspace › a project's box (delegate work) | none: a script calls `nabla mcp call delegate_task` | `delegate_task` |
| Sidebar › Terminals | none: a script calls `nabla mcp call terminal_open` and the other `terminal_*` tools | `terminal_open` · `terminal_send` · `terminal_read` · `terminal_list` · `terminal_close` |
| Report card · Inbox | none: a script calls `nabla mcp call submit_report` | `submit_report` |
| Workspace › a project › Worktrees › Remove | `nabla worktrees remove` | planned: `worktree_remove` |

**Only in the web app.** Approving or rejecting a task or a chat instruction that waits in Nabla; taking over a bot chat and handing it back; sending the owner's own message in a bot chat; handing a task to another agent or retrying it; typing into a coding session; the project's autonomy, budget and pause settings; and creating, replacing, backing up, reconnecting or deleting an agent's Nostr key. These are a person's decisions, or they touch secrets, so neither the API token nor a connection key can perform them: the browser session is the only way. Approving or declining what an agent asks to do in a chat engine conversation that Nabla started is in the web app too (**Inbox**), and the terminal chat answers through the same route. Your own chats no longer open to Nabla network: they run in the chat engine, and the route that opened one was removed.

**Planned, with no surface yet.** Channel messages, messages into a coding session and reading its screen, the project session list, the project graph, agent activity, pull requests (list, read, diff, comment, create, check out, merge) and approval requests from a personal agent. Each of these arrives with its REST route, MCP tool and `nabla` command together; a feature that ships without one of them has to say so in the ledger, and the ledger's remaining debt can only shrink.

## Connect a chat service over MCP

Brainstorm in a chat client's own interface — Claude Desktop, for example — and hand a concrete task to a coding agent or team registered in Nabla. The client starts `nabla mcp`, a local stdio MCP server; the running Nabla server checks the task, records it in Inbox and the audit log, and starts it after you approve it in Nabla. The client then reads the status and a bounded result with the same tools. Nabla never reads or drives the chat service's own pages.

### How delegation works

- **Valid tasks wait for your approval.** This is the default for an ordinary app on this computer. You can change its start setting in **Settings › Agent access**. For a personal assistant, choose **Access** in **Agent Hub**. **Ask first** asks in your chat before starting work. **Full access** starts work immediately. Without a question, one app can have at most five unfinished tasks. Connection, target, workspace and permission checks apply to every request and follow-up. The task then waits as `pending_approval` until you approve it in Nabla from a browser session: a window titled **Start this task with these settings?** shows the agent, model, effort and permission, and the same task appears in Inbox. **Reject** cancels it, a task nobody decides closes after 24 hours, and one connection can keep at most five tasks waiting. An API token cannot approve, whatever the action approval setting, and auto-accept rules do not skip this step. Explicit human nodes and handoff gates inside a run still apply. A [paid API target](#paid-models-and-the-cost-approval) waits for its cost approval instead, and that approval also starts it.
- **Read-only unless asked.** A task without a permission is a `plan` task. `edits` has to be asked for, and the connection has to allow it.
- **One request, one task.** The connection plus the client's `request_id` identifies a task. Sending the same request again — after a timeout, a restart or a lost reply — returns the same task and never starts a second run; if its folder name now points to a different folder, the reply says so in `note`. Reusing a `request_id` for a different request is refused.
- **Folders go by name.** A connection names its workspace roots, and a task asks for `name` or `name/folder`. The chat service only ever sees those names; the local path stays on this computer. A folder name cannot end with a dot or a space. Case is kept as written, so on Windows `work/Repo` and `work/repo` reach the same folder but count as different requests.
- **Nabla decides where an agent task runs when it is requested.** When the chat engine can run the agent (a specialized agent with **Use in chat** on, or Claude Code or Codex on the agent's own account), the task runs as a conversation in the web app's **Chat** tab, where you can watch it and join in; a follow-up is the next message in that conversation. Otherwise it runs in Nabla as a one-agent run. The approval window's **Where** line says which (**Runs in Chat**, or **Runs in Nabla** with the reason), and the task never moves elsewhere after you approve it: if the chat engine stops before the task starts, the task is refused with the reason instead. The connection reads the same task fields either way.
- **The record.** A task that runs in Nabla, and every team task, runs through the same path as a team run, so it appears in **Runs**, and its run record carries `origin` — the task, the connection and the service. **Tasks** shows the task's status and result.
- **Results are data.** A result is the start of the final output (up to 16,000 characters), marked as not independently verified. For a task that runs in Chat it is the last answer of the conversation's turn.
- **Never through a connection:** `full` permission (also a team with a `full` node), approving a human gate, or a folder outside the connection's roots.

### Paid models and the cost approval

A target that spends money per use (a model behind a per-token API key, or an agent whose billing Nabla cannot show to be a subscription) does not start from `delegate_task`, `follow_up_task` or a personal agent's delegated report until a person approves its cost in **Inbox**. The call still records the task and returns it with `status: needs_cost_approval` (HTTP 202 from the API), the `approval_id`, the estimate and the day's remaining cap. Nothing has run. Poll `get_task` or `get_updates`: the task starts after the approval, ends `rejected` or `withdrawn` if the person declines, and a task that waits too long closes with its approval. A connection has no way to approve, raise the cap or declare billing, and an API token cannot either: only a browser session can.

Two answers mean stop: `cost_bound_unavailable` (HTTP 422: Nabla cannot cap what the target would spend, so it will not send even if a person would approve; the reply says why and how to fix it, and `ask` lists the agents whose billing a person can declare once in **Settings › Spend**) and `daily_cap_reached` (the day's cap has no room until a person raises it or the next day starts). If the estimate grew past the margin before the person pressed **Approve**, the card is rewritten and the task keeps waiting for a new press (the person sees `estimate_grew`). A client must not retry with a different `request_id`, another agent or a changed task to get around these; treat them as a stop and tell the person. Runs you start in the terminal pass the same check (see [Paid models in the terminal](#paid-models-in-the-terminal)).

### Read the Repository

`nabla connections add library-reader --library` creates a connection that can only read the public library. Add `--library` to a task or personal connection to enable the same read tools there. Library access defaults to off. Start the existing bridge with `nabla mcp --connection library-reader`; it exposes **library_list** and **library_get** for Skills and Evals, with no library write tools. Internal or unreadable items are hidden, and every call rechecks the connection and its revocation. This read permission does not grant task execution.

### Create a connection

A connection names one client and what it may do. Create one per client:

```bash
nabla connections add claude-desktop --service claude --agent codex --agent claude --workspace-root work=C:\work --max-permission edits
nabla connections list
nabla connections revoke claude-desktop
```

| Option | |
|---|---|
| `--agent ID`, `--team ID` | agents and teams this client may delegate to (repeatable). An empty list allows none |
| `--workspace-root NAME=DIR` | tasks may work in git repositories inside this folder (repeatable), asked for as `NAME` or `NAME/folder`. The chat service sees only `NAME`; without one, the folder's own name is used. Without a root, tasks run in a scratch folder only. A drive root or your home folder itself is refused |
| `--allow-all` | let your personal agent use every enabled agent, saved team and registered project on this computer, also the ones you add later (only with `--kind personal` and without `--tenant`). It needs no `--agent` or `--team` then; `--workspace-root` still adds a folder that is not a project |
| `--max-permission plan\|edits` | `plan` (default, read-only) or `edits` (may change files). `full` is never available |
| `--auto-accept-plan` | legacy connection rule, retained for compatibility. It does not skip your approval: every task waits for it |
| `--kind`, `--service`, `--transport` | labels shown in Nabla — `local`, `claude`, `stdio` and so on |
| `--orchestrate` | turn on the `orchestrate` capability (`local` connections only; off by default) |
| `--research-scan` | make a [research connection](#research-connection): it can only start the `research-scan` team, read-only and without a workspace, and read the scans it started. The ID must start with `research-scan-` (such IDs are reserved for research connections), `local` only, and it cannot be combined with the other scope options |
| `--team-drafts` | turn on the `team_drafts` capability (`local` and `personal` connections; off by default). A `personal` connection also gets `request_team_run`, which asks you in the assistant's own chat before the run starts |
| `--apps-request` | turn on the `apps_request` capability (`personal` connections only; off by default). The connection gets `request_app_connect`, which only asks a person to connect an app to an agent in its teams |
| `--tenant` | the person or team this connection belongs to (`personal` connections only; set only when the connection is created, because memories it already wrote would stay shared). Its memory tools then reach only that tenant's personal memory |

Connections live in Nabla's data folder (`inbox/connections/`), and the server reads them on every call, so changes apply at once. `nabla connections` writes to the data folder of its own `NABLA_ROOT`, so run it with the same `NABLA_ROOT` as the running server — or use `PUT /api/connections/<id>` instead. With only the API token that call can narrow what an assistant may start, but not widen it (its tools, agents, teams, folders or permission limit); widening takes a browser session. A revoked connection is refused from then on, but runs it already started keep running — stop them in Nabla. A revoked ID cannot be reused; create a new connection instead. Windows device names (`con`, `nul`, `aux`, `prn`, `com1`…`com9`, `lpt1`…`lpt9`) are not valid IDs. A connection ID only separates scopes and history; it is not a password. A call that uses the API token can act as any connection ID, and any program on this computer that can read the token can call the local API. To tie a client to one connection, give it a [connection key](#connection-keys).

### Change a connection's memory tools

`nabla connections add` only creates connections. To turn the [memory tools](memory.md#mcp-tools) of an existing connection on or off, use `set`:

```bash
nabla connections set claude-desktop --memory read     # memory_search and memory_read
nabla connections set claude-desktop --memory write    # also memory_write and memory_forget
nabla connections set claude-desktop --memory none     # turn both off
```

`--memory` takes the values of `add --memory` (`read` and `write`) plus `none`, and they mean the same: `read` turns on the read tools only, `write` turns on both, `none` turns both off. Nothing else about the connection changes: its key, folders, agents, teams, permission limit and other tools stay exactly as saved. `set` exits with code 2 and changes nothing when the connection does not exist (`Connection not found`), was revoked, or is a [research connection](#research-connection), which has no memory tools. When the connection already has the value you asked for, it says so and writes nothing. A successful change is recorded in the audit log. `none` on a connection that was created only for memory leaves it with no tools at all; use `revoke` to retire it.

Like the other `nabla connections` commands, `set` works without the server and writes to the data folder of its own `NABLA_ROOT`, so run it with the same `NABLA_ROOT` as the running server. To change anything else about a connection, send the whole connection to `PUT /api/connections/<id>`.

### Connection keys

A connection key ties a client to one connection. A client that holds the API token can act as any connection ID; a client that holds a connection's key can use only that connection's tools and documents. Keys are optional: a connection without one keeps working with the API token.

```bash
nabla connections key issue claude-desktop         # print a new key (shown once)
nabla connections key rotate claude-desktop        # print a replacement; the old key stops working
nabla connections key revoke claude-desktop        # delete the key
```

`issue` and `rotate` print the key alone on one line on stdout and a note on stderr, so the output can go straight into a file only you can read: `(umask 077; nabla connections key issue claude-desktop > claude-desktop.key)` in a POSIX shell, or `| Set-Content -Encoding ascii <file>` in Windows PowerShell. Nabla keeps only a hash of the key, so this is the only time it is shown; if it is lost, `rotate` makes a new one. A connection has at most one key: `issue` refuses when it already has one, `rotate` refuses when it has none, and neither works for a revoked connection. `revoke` deletes the key, and `nabla connections list` shows when a connection's key was issued or rotated, never the key. Like the other `nabla connections` commands, these work without the server and write to the data folder of their own `NABLA_ROOT`, so run them with the same `NABLA_ROOT` as the running server.

The local API has the same actions: `POST /api/connections/<id>/key` (issue), `POST /api/connections/<id>/key/rotate` (rotate), `DELETE /api/connections/<id>/key` (revoke) and `GET /api/connections/<id>/key` (when the key was issued or rotated; never the key). The key itself is only in the issue and rotate answers. Issuing and rotating are for a person, like other approval-gated actions: with approvals Off the API token or a browser session is enough, and with approvals enabled they need a browser session. All three actions are recorded in the audit log, without the key.

Pass the key to a client by file path only:

```bash
nabla mcp --connection claude-desktop --key-file claude-desktop.key
nabla mcp call --connection claude-desktop --key-file claude-desktop.key list_agents
```

- **A file path, never the key.** The key file holds the key alone, as text in UTF-8 or in UTF-16 with a byte-order mark; surrounding whitespace is ignored. A key given as the `--key-file` value is refused with exit code 2 and is not echoed. `--key-file` cannot be combined with `--token-file`, and `nabla mcp --agent-session` does not take it.
- **No API token.** With `--key-file`, the bridge sends only that key (in the `X-Nabla-Connection-Key` header) and never reads the API token. It reads the file again on every request, so a rotated key file takes effect in a running bridge.
- **One connection, and only the tools it has turned on.** Nabla accepts the key only for its own connection, and only on the routes behind the tools that connection has turned on: each route needs the capability of the tools that use it (tasks need `delegate`, reports and duties `report`, memory `memory_read` or `memory_write`, the library `library`, routing `orchestrate`, team drafts `team_drafts`, terminals `terminal`, Nabla network `messages`; the task create, detail and list routes also open for a [research connection](#research-connection)'s `research_scan`), and agents and teams are limited to those the connection allows. Another connection's data answers 403. A personal connection never has `delegate`, so its key cannot use the task routes; results a duty does not share stay private and reach the client only through `get_updates`, which follows each duty's `share_results`. Turning a capability off takes effect on the next request. A key cannot change the connection or any key, answer approvals or gates, or reach the general team, run and settings routes.
- **Refused from the next request.** A revoked, replaced or unknown key, and the key of a revoked connection, answer 401.
- **What a key does not stop.** The API token keeps working for the web app and existing bridges, so a program that can read `config/api-token` can still act as any connection, and a program running as your OS user can read the key file too. A key keeps an honest client from using a wider door by mistake or through prompt injection; it is not a defense against a malicious program on your account.

### Start the bridge

Nabla must be running (see [Run](development.md#run)). The client starts the bridge with:

```bash
nabla mcp --connection claude-desktop
```

If Nabla has no such connection, or it was revoked, the bridge prints how to create one and exits with code 2. If Nabla is not running yet, it says so on stderr and keeps serving; the tools work once Nabla is up. While Nabla cannot be reached, the tool list follows the connection as the bridge last read it, or the defaults for a new connection if it never could. `--server` picks another loopback port (default `http://127.0.0.1:8000`); remote URLs, credentials in URLs and redirects are refused. `--key-file` makes the bridge use the connection's own [key](#connection-keys) instead of the API token. Logs go to stderr — stdout carries only MCP messages.

The tools a client sees follow the connection's capabilities (`can`): `delegate`, on by default for `local` and `service` connections, turns on the six task tools below, and `report`, on by default for `personal` connections only, turns on the three report tools in [Personal agents and reports](#personal-agents-and-reports). A personal connection never gets the task tools. Each call checks the connection again, so a revoked connection or a capability turned off stops working at once.

`memory_read` and `memory_write` (on by default for every standard connection, changed with `--memory none|read|write` on `nabla connections add` or `set`) turn on the memory tools described in [Memory](memory.md). `orchestrate` (off by default, `local` connections only, set with `--orchestrate` on `nabla connections add`) turns on `get_agent_profile`, `recommend_route` and `get_guide`. `team_drafts` (off by default, `local` and `personal` connections, set with `--team-drafts` on `nabla connections add`) turns on `list_teams`, `get_team`, `validate_team` and `save_team`, so the client can save team drafts that only this connection can edit and run, within the connection's agents and permission limit. A `local` connection then runs a draft with `delegate_task`, which starts after you approve it in Nabla; turn on `orchestrate` as well so it can read the `teams` guide with `get_guide`. A `personal` connection has no `delegate_task`: it asks you in its own chat with `request_team_run`, and the run starts after your yes (see [Team runs a personal agent asks for](#team-runs-a-personal-agent-asks-for)). Nabla ships no team templates. `agents` (off by default, `personal` connections with a tenant only, set with `--agent-tools` on `nabla connections add` or `--agent-tools on|off` on `nabla connections set`) turns on `agents_list`, `agent_create`, `agent_invoke` and `pc_pair`: a personal assistant can list its owner's connected app seats and execution agents, register a new app seat (with session-only abilities off until the owner turns them on) or a new agent that stays turned off until you turn on **Use in chat** for it in Agent Hub, give one of them work after you say yes in its own chat (`agent_invoke`), and request pairing with the owner's computer over Nabla Connect (`python -m backend.engine_grants device`, `home <offer-id>`, `revoke-home <offer-id>`). `threads` (off by default, `local` and `personal` connections, set with `--threads` on `nabla connections add` or `--threads on|off` on `nabla connections set`) turns on the seven tools in [Coding threads](#coding-threads). `apps_request` (off by default, `personal` connections only, set with `--apps-request` on `nabla connections add`) turns on `request_app_connect`: the personal agent asks a person to connect an app from the Apps catalog (for example `linear` or `notion`) to an agent in the teams it can see, never to itself. It only writes a waiting request. A person connects it from Nabla's Inbox, and the app works only after they sign in. Like `request_team_run`, it needs the connection's own key.


### `nabla mcp call`

```bash
nabla mcp call --connection ID TOOL [--json-file PATH] [--key-file PATH]
nabla mcp call --connection ops-bot get_duties
nabla mcp call --connection ops-bot --key-file ops-bot.key submit_report --json-file report.json
nabla mcp call --help
```

```text
Call one tool through the running Nabla server under this connection's permissions.
Common options may appear before or after `call`. --json-file must contain a
UTF-8 JSON object (BOM accepted); omit it to send {}.

Exit codes:
  0  One tool-result JSON object on stdout.
  1  A tool-error JSON object on stdout (including transport failures).
  2  A file or configuration error on stderr.

There are no automatic retries. For a report with status submission_unknown,
retry the same file with the same report_key; do not invent a new key.
With --key-file, only that connection's key is sent (the API token is not read)
and Nabla accepts it for that connection alone. Without it, tokens are read from
NABLA_API_TOKEN, --token-file, or NABLA_ROOT/config/api-token, in that order, and
work for any connection ID. Never put a token or key value on the command line.
```

### Loopback HTTP: `nabla mcp http`

Some MCP clients on this computer connect to a URL (MCP's Streamable HTTP) instead of starting a command. `nabla mcp http` serves the same tools as the stdio bridge to those clients at `http://127.0.0.1:8790/mcp`. It is a separate foreground process for one connection, it talks to the running Nabla server, and it changes nothing in that server. Stop it with Ctrl+C.

```bash
nabla connections key issue ops-bot > ops-bot.key             # once; see Connection keys
nabla mcp http --connection ops-bot                           # http://127.0.0.1:8790/mcp
nabla mcp http --connection ops-bot --port 8791 --server http://127.0.0.1:8000
nabla mcp http --help
```

Every request must carry the connection's [key](#connection-keys), as `Authorization: Bearer <key>` or in the `X-Nabla-Connection-Key` header. Put it in the client's own secret store, not in a command line or a shared config file. Nabla checks the key on every request, so a rotated or revoked key stops working at the next one, and the connection's capabilities decide which tools the client sees: `tools/list` and `tools/call` give the same answers as the stdio bridge for the same connection. The API token is never accepted here — a request that carries it, or any other value that is not a connection key, is refused with 401 and Nabla is not even called. `--key-file`, `--token-file` and `--agent-session` do not apply to this command.

It listens on `127.0.0.1` only, or on `::1` with `--host ::1`; give the client the `127.0.0.1` URL, because `localhost` may resolve to `::1` first. Any other address — `0.0.0.0`, a LAN or tailnet address, `localhost` or a host name — is refused at start with exit code 2, and so is a port outside 1024-65535 or one that is already in use. A loopback-only listener normally does not make Windows show a firewall prompt; if one appears, something is not listening where it should. If Nabla is not running, the command says so and keeps serving; requests answer 503 until it is.

A request is refused before the key is even looked at when it does not come from this computer; when its `Host` is not `127.0.0.1`, `[::1]` or `localhost` with this port (a web page that reached the port through a rebound DNS name sends its own name); when it carries an `Origin` that is not a loopback address; or when a proxy or tunnel header is present: `X-Forwarded-*`, `Forwarded`, `Via`, `X-Real-IP`, `CF-Connecting-IP`, `CF-Ray`, `Tailscale-*`, `Ngrok-*` or `X-Original-*`, even with an empty value. All of these answer 403, and the answer is the same whether or not the key was right. Then:

| Answer | When |
|---|---|
| 404 · 405 · 415 · 406 | a path other than `/mcp`, or under `2026-07-28` a JSON-RPC method the server does not answer (code `-32601`) · a method other than POST (`Allow: POST`; there is no event stream to open) · a body that is not `application/json` (or two `Content-Type` headers) · an `Accept` that does not allow JSON |
| 400 | an unsupported `MCP-Protocol-Version` (`2025-03-26`, `2025-06-18` and `2026-07-28` are supported; a missing header means `2025-03-26`; the error has code `-32022` and lists the supported versions) · a body that is not valid JSON-RPC · a batch under `2025-06-18` or `2026-07-28` or with more than 16 requests · under `2026-07-28`, an `Mcp-Method`, `Mcp-Name` or protocol-version header that does not match the body (code `-32020`) or a JSON-RPC response sent by the client |
| 401 | no key · a value that is not a connection key · a key Nabla does not know, replaced or revoked, or whose connection was revoked |
| 403 | a key that belongs to another connection |
| 408 · 413 | a body that stops arriving for 30 seconds · a body over 1 MiB |
| 500 · 503 | an internal error · Nabla cannot be reached (or this command is stopping) |

The transport's own answers are JSON, one per request. The server issues no session ID, never pushes notifications (`listChanged` is false), and answers a notification with 202 (and, under `2025-03-26` or `2025-06-18`, a response too).

Two protocol generations are served side by side, chosen per request by `MCP-Protocol-Version`. `2025-03-26` and `2025-06-18` start with `initialize`. The stateless `2026-07-28` has no `initialize` or `ping`: every request carries the version in its `_meta` (`io.modelcontextprotocol/protocolVersion`, which must match the header) and an `Mcp-Method` header (and `Mcp-Name` for `tools/call`, plain or `=?base64?…?=`), a client starts with `server/discover`, and results carry `resultType: "complete"` with `ttlMs` and `cacheScope: "private"` on `server/discover` and `tools/list`. The MCP Events methods (`events/list`, `events/subscribe`, `events/unsubscribe`) answer 404 until personal agent wake is installed in the server. The stdio bridge stays on `2025-03-26`. The sentences the transport writes are fixed English and never repeat a header value, a path, an exception or the method name a client sent; tool results are the same as over stdio, with the key removed from them. Nothing secret is written to the log, which records only the status and the reason of a refusal. Malformed HTTP that never reaches the transport is answered by the web server library itself, in plain text (for example `400 Invalid HTTP request received.`).

At most 16 requests are worked on at the same time and the rest wait, but connections that send nothing do not use up that budget. Calls that only wait for news (`wait_secs`) have 32 places of their own, so they never hold up the others. Ctrl+C stops the listener at once and answers requests still waiting after 5 seconds with 503, but the command exits only when tool calls already in progress have finished (each call to Nabla gives up after 30 seconds). If the web server library cannot start, the command exits with code 1.

Do not expose this port. Programs on this computer connect to it directly. Do not forward it with a tunnel, `tailscale serve`, `ssh -L`, `netsh interface portproxy` or a firewall rule: a forwarder that works at the TCP level leaves no header, so Nabla cannot tell such a request from a local one, and the key would be the only thing left. Another account on this computer can also reach a loopback port, and a program running as your own account can read the key file. Plain HTTP cannot prove who is listening: while the command is stopped, another program can listen on the same port and a client that is configured with the key would send it there, so use this on a PC where you trust the other accounts, or choose a less predictable `--port`. To let a cloud agent reach Nabla while this computer is on, use the [remote gateway](#remote-gateway-nabla-mcp-serve-remote) instead of forwarding this port; receiving requests while this computer is off needs the always-on receiver that is planned separately.

### Remote gateway: `nabla mcp serve-remote`

Cloud personal agents cannot reach `127.0.0.1`. `nabla mcp serve-remote` is the opt-in way to give them one public HTTPS address, `https://mcp.nablanous.com/mcp`, for their own connection's tools. Nabla's address runs on one AWS host in Seoul: Caddy on that host ends TLS and forwards the name to the gateway, and the gateway asks the Nabla backend on the same host about every key. Nothing connects back to your PC, so that host keeps its own connections, keys and memory. Tailscale Funnel is not used. It is off by default: nothing listens until you run it. It is a separate foreground process that listens on `127.0.0.1` (default port 8443) and serves `/mcp`, plus fixed discovery, OAuth and consent endpoints when explicitly enabled; the app, `/api` and the web UI stay on that host's loopback. The host's own setup is not part of this guide.

```bash
nabla mcp serve-remote --public-host mcp.nablanous.com --connection ops-bot:read-write --connection muse:read-write --connection dot
nabla mcp serve-remote --help
```

For OAuth clients such as dots, add `--oauth-issuer https://mcp.nablanous.com --oauth-user person@example.com=dot`. Each person gets their own connection: repeat `--oauth-user EMAIL=ID` once per person, list each connection with `--connection`, and use the same data root as the backend. The issuer must be the public name's HTTPS origin exactly, without a port or path. Authorization requires that person's consent on the public consent page, `https://mcp.nablanous.com/oauth/consent`, which works from any device. Connecting in the client goes straight to Google sign-in with the account you listed for them, and the page then asks once to **Allow** or **Deny**. The sign-in is used only for that one request and opens no app session. If that person's connection has no personal agent yet and can report, the same page offers to set one up (selected by default, with a name field), so `get_duties` and `get_updates` work without `nabla personal add`. The first sign-in binds the account's Google ID to the connection. An account you did not list is refused. The default scope is `nabla:read`; the connection's tool ceiling and current capabilities still apply. Existing connection keys work alongside OAuth.

- **Personal connections with a tenant only.** Only `personal` connections created with `--tenant` answer: a connection without a tenant shares the install owner's personal memory, so the public gateway refuses it with 403. Every request needs that connection's [key](#connection-keys) as `Authorization: Bearer <key>` or, when OAuth is explicitly enabled, an OAuth access token for that connection with its person's consent. OAuth calls stay within the granted scopes, the gateway's selected tools and the connection's current capabilities; write tools require `nabla:write`. The API token is never accepted. The request's `Host` must be the public name you gave with `--public-host` (optionally with `:443`); addresses, private names and Tailscale names are refused at startup.
- **Tools you choose.** Each `--connection` takes `:read-only` (the default), `:read-write` or an explicit `:tool,tool` list. Delegation, terminal and destructive tools are never served.
- **Rate limited.** Failed requests and each connection's requests are limited; past the limit the answer is 429 with a `Retry-After` header.
- **One agent per app.** Each app a person connects with OAuth becomes its own personal agent. The person's connection stays with the app its personal agent is named after; when you named that agent yourself, it stays with the app already using it, or else goes to the first app that connects. Every other app gets a seat connection under it, named `<connection>-<app>`: the same tenant and memory, a copy of the connection's capabilities, the person's tool list and rate limit, and pairs with the person's other agents for messages. A person has at most eight seats. You can change a seat's capabilities on its own, and revoking a seat ends its app's access. An app comes back to its own seat each time it connects. Refreshing a token never moves an app: an app that shared the person's connection before seats existed moves to its seat the next time it connects.

### Claude Desktop

Add the bridge to Claude Desktop's configuration (`%APPDATA%\Claude\claude_desktop_config.json` on Windows). **Merge** this entry into the `mcpServers` you already have — do not replace the file — and restart Claude Desktop:

```json
{
  "mcpServers": {
    "nabla": {
      "command": "nabla",
      "args": ["mcp", "--connection", "claude-desktop"]
    }
  }
}
```

If the client cannot find the `nabla` command, start the module with your Nabla checkout's Python instead:

```json
{
  "mcpServers": {
    "nabla": {
      "command": "C:\\path\\to\\nabla\\.venv\\Scripts\\python.exe",
      "args": ["-m", "backend.mcp.task_server", "--connection", "claude-desktop"],
      "env": {"PYTHONPATH": "C:\\path\\to\\nabla"}
    }
  }
}
```

### Track a task

Open **Tasks** in Chat to inspect instructions, source, status and results, or choose **Open run** to view the execution. A task from an app waits for your approval first, unless you chose another way for its connection (see [How delegation works](#how-delegation-works)). A [paid target](#paid-models-and-the-cost-approval) waits for a cost approval in **Inbox** instead. Bearer tokens can list and stop tasks:

```bash
curl -H "Authorization: Bearer $(nabla token)" "http://127.0.0.1:8000/api/tasks"                           # tracked tasks
curl -H "Authorization: Bearer $(nabla token)" -X POST http://127.0.0.1:8000/api/tasks/<task_id>/stop       # withdraw it, or stop its run
```

Checks run again when you approve, immediately before execution: the folder name must still lead to the same folder, a team must not have gained a `full` node, the chosen model and effort must still be available, and the connection must still exist and allow the target, folder and permission. If the run cannot start — the folder is busy with another run, too many runs are going, a model is unavailable — the approval returns the error status and the task keeps waiting with `start_error` and no run; approve it again after resolving the error, or reject it. Replaying the same request returns that record without starting a run.

A task never counts as `completed` unless its run did. A run that ends `verification_failed` (a check never passed, see [Exit codes and run status](#exit-codes-and-run-status)) makes the task `failed`, as a run that ran out of calls does; the task result keeps the real value in `run_status` and the number of unresolved checks in `outcome.unresolved`. Its summary starts with `⚠ UNVERIFIED`, so a client that only reads the first lines of the result still sees that the draft is unchecked. The same holds for the status that `get_updates` returns to a personal agent.

### Tools

| Tool | What it does |
|---|---|
| `list_agents` | the agents and teams this connection allows, its permission limit and its workspace names, plus each agent's cached status, capacity, models, recommended uses and `profile_rev`. Runs no availability probes and includes no commands, environment variables, private instructions or local paths |
| `delegate_task` | records a task for one agent or team (a team a person enabled for the connection or a draft it saved with `save_team`, by `team_id`; or from a `recommend_route` `plan_id`, which freezes the chosen agent, model, effort and dynamic-workflow mode): the task, optional context and completion criteria, a workspace (`name` or `name/folder`), `plan` (default) or `edits`, and where the request came from. With `agent_id`, optional `model` and `effort` pick one of that agent's models and efforts from `list_agents` (for example Opus 5.5 at `max`). Returns the tracked task at once with status `pending_approval`, `poll_after_seconds` and `expires_at`; it starts after you approve it in Nabla, and a paid target waits for its cost approval instead |
| `get_task` | the status (`pending_approval` while you decide, then the real run status, or `rejected` with your reason or `withdrawn`), the approval state and a bounded result. Safe to call repeatedly; wait `poll_after_seconds` between calls. A team that runs as a swarm adds `swarms`: its phase, how many pieces are waiting, running, done or without a result, and the state of each piece. A finished run is not independent verification |
| `list_tasks` | this connection's recent tasks, optionally from one conversation or with some statuses (`pending_approval` included) |
| `follow_up_task` | continues a finished task as a new linked task with the same agent or team, folder, permission and frozen execution configuration. Waits for your approval like `delegate_task` (a paid target waits for its cost approval, as above). If the agent supports sessions and still runs the same model and fanout class, the follow-up resumes that session; otherwise it carries the earlier request and result |
| `cancel_task` | withdraws a task that is still waiting (including one waiting for your approval), or asks Nabla to stop its run. The record stays |
| `get_agent_profile` | (`orchestrate`) returns the curated capability profile (`profile_rev`, models, strengths, benchmarks, fanout and notes) for an allowed agent |
| `recommend_route` | (`orchestrate`) scores allowed agents for a task category, needs and constraints across ordinary and dynamic-workflow modes, returning ranked candidates, chosen picks, reasons, `wait_for_reset` and a `plan_id` per mode for `delegate_task`. `task_kind` takes the router's own task names (`coding`, `agentic`, `research`, `verification`, `writing`, `triage`, `planning`, `math`, `reasoning`, `long_context`, `general`) plus the older `debugging`, `refactoring`, `review` and `architecture`. Each candidate carries a `tier` (`pinned`, `measured`, `public` or `none`) and each mode plan an `auto_pick` flag: true only when a person pinned the agent in the route policy (or named it in the request) or the policy lets results measured on that very setup choose — never for a pay-per-token agent or one whose billing is not stated — so a caller that sees `false` asks the person instead of choosing for them |
| `get_system_load` | (`orchestrate`) measures memory, CPU and NVIDIA GPUs on this computer and returns `state`, `can_start` (how many more agents fit now), `limited_by` and Nabla's running work. Nabla sets no fixed limit on runs or terminals and refuses new ones while `can_start` is 0, so call it before starting agents at the same time and start at most `can_start`. A swarm is not refused: it starts with the agents that fit, or waits for memory and then starts by itself. A `null` field was not measured |
| `get_guide` | (`orchestrate`) returns the version-matched operational guide kernel (`get_guide(name="orchestration")`) and reference list (`routing`, `modes`, `delegation`, `review`, `recovery`, `teams`, `swarm`), or one reference chapter (`get_guide(name="orchestration", reference="modes")`). Run `nabla mcp guide --stub` to print a short discovery stub for an external agent's `nabla-orchestration/SKILL.md` or instructions |
| `list_teams` | (`team_drafts`) lists the teams this connection can delegate to: the teams a person enabled for it and the drafts it saved. Each row gives its `source` (`allowed`, `draft` or `changed_by_person`), whether it can be delegated, and a draft's `base_version` |
| `get_team` | (`team_drafts`) reads one team: the connection's own draft in full with its `base_version`, or the shape of a team a person enabled (nodes, agents, models and edges, without role instructions; a node without a permission of its own shows the connection's limit, which it runs with when this connection delegates the team) |
| `validate_team` | (`team_drafts`) checks a team draft without saving it and returns every problem with where it is and how to fix it. A draft may use only the connection's agents and permission limit (a node without a `permission` gets the connection's limit), runs headless, and must bound every loop and call count |
| `save_team` | (`team_drafts`) saves a draft that only this connection can edit and run, and returns its `team_id`; the result's `next` says how to run it (`delegate_task` on a `local` connection, `request_team_run` on a `personal` one). Retry an identical save with the same `request_id`; update a draft with `team_id` and `base_version`. A person can edit or delete drafts in Agent Teams (in Agent Hub), and a draft a person changed can no longer be edited or run by the connection |
| `request_team_run` | (`team_drafts`, `personal` connections only) asks a person to run one of the connection's own saved drafts: `request_id`, `team_id`, the task, optional context, completion criteria and workspace, `plan` (default) or `edits`. It returns a receipt with `status: pending_approval` and starts nothing; read the decision, progress and result with `get_updates`. See the section below |
| `start_research_scan` | (`research_scan`) asks for the `research-scan` team read-only with no workspace and returns the tracked task at once with status `pending_approval`; the scan starts after you approve it in Nabla. The tool has no team, agent, workspace or permission argument |
| `get_research_scan` | (`research_scan`) the status and a bounded result of a scan this connection started. A finished scan is not independent verification |
| `list_research_scans` | (`research_scan`) the scans this connection started, newest first, optionally only some statuses |
| `terminal_open` | (`terminal`) opens a plain shell terminal on this computer and returns its ID. Optional `label`, `workspace` (a workspace name enabled for the connection, or `name/folder`) and `cols` / `rows`. It starts in a scratch folder unless you give a workspace, and API keys are removed from its environment. See [Terminals](#terminals) |
| `terminal_send` | (`terminal`) types `text`, then presses `keys` in order, into a terminal this connection opened. Text is one line and is not submitted until you send `enter`; several lines need `paste: true`. Optional `turn` (`start` or `stop`) marks the terminal busy or waiting in the sidebar |
| `terminal_read` | (`terminal`) the rows on the screen of one of this connection's terminals, as drawn, with its state (alive, `turn`, idle seconds, size). The visible screen only, not the scrollback. A terminal whose process has ended is removed soon after, so read what you need before it exits |
| `terminal_list` | (`terminal`) the terminals this connection has open |
| `terminal_close` | (`terminal`) closes one of this connection's terminals and ends its process |
| `browser_open` | (`browser`) opens a page in a web tab and returns its ID. Requires a full `url`. At most four tabs per connection |
| `browser_read` | (`browser`) the address, title and state of one of this connection's tabs, then the page as rows in reading order; rows you can act on carry a `ref` |
| `browser_navigate` | (`browser`) goes to an address, or `back`, `forward` or `reload` |
| `browser_click` | (`browser`) clicks the element with this `ref` as a person would |
| `browser_type` | (`browser`) replaces the text in the field with this `ref`; `submit` presses enter afterwards |
| `browser_press` | (`browser`) presses one named key |
| `browser_scroll` | (`browser`) scrolls by `dy` pixels; positive goes down |
| `browser_dialog` | (`browser`) answers the alert, confirm or prompt the page opened |
| `browser_list` | (`browser`) the web tabs this connection has open |
| `browser_close` | (`browser`) closes one of this connection's web tabs |
| `list_team` | (`messages`) the recipients this connection can message, each with its name: chats it runs and chats of connections it may message (`chat:<session-id>`), and those connections' inboxes (`pa:<connection-id>`). It may message the connections it is paired with and, while **Message each other** is on, your other trusted assistants. See [Nabla network](#nabla-network) |
| `send_message` | (`messages`) sends a message to recipients from `list_team`: `to` (an address or a name such as `Dots` or `Claude Duet`, or up to 8 of them separated by commas), `message` (at most 8 KB), `request_id`, and `reply_to` when it answers a message it received. Returns `queued` with when it will be read, or `refused` with the reason; with several recipients, one result for each and `partial` when only some went. A chat run by a connection paired with the sender answers it at once in a turn of its own; any other chat reads it at its next turn |
| `check_inbox` | (`messages`) reads this connection's own inbox, oldest first and up to 20 at a time; `wait_secs` (up to 30) waits while it is empty, and `ack` confirms the messages it handled |
| `message_status` | (`messages`) the state of messages this connection sent (`queued`, `handed`, `read`, `replied`, `expired` or `unknown`), without their text |
| `project_list` | (`dev_loop`) the projects registered in Nabla on this computer: `project_id`, name, default branch, remote, registered checkouts, worktree root, autonomy stage and limits. Local paths appear as the connection's workspace names or `<home>`; setup commands and hidden projects are not shown. See [Dev loop](#dev-loop) |
| `project_get` | (`dev_loop`) one project by `project_id` or name, with the same fields |
| `project_add` | (`dev_loop`) registers a project: source `local` registers an existing main checkout (with `initialize` a folder that is not a repository yet), `url` clones a repository address into a new or empty folder, `github` clones `owner/name` with your GitHub CLI login. A connection never creates a GitHub repository and cannot register setup commands. The job runs in the background; while it reports `running`, the same call with the same `request_id` follows it |
| `worktree_create` | (`dev_loop`) a worktree of a registered project with a new `topic/short-name` branch from its base (`base` overrides the default branch), prepared like one you create yourself, including the project's registered setup commands. The result gives its `worktree_id`, path, branch and fixed base commit; while it reports `creating`, the same call with the same `request_id` waits for it. The worktree records which connection created it |

There is no tool for approving tasks or answering a gate — those stay in Nabla. Write tools are marked as writes so the client can ask you before calling them: `delegate_task` and `follow_up_task` as non-destructive and idempotent, `cancel_task` as destructive. `save_team` and `request_team_run` are also non-destructive, idempotent writes that stay inside Nabla; neither is read-only, so a client rule that auto-allows only read-only tools never lets them through.

**Only some agents enforce the permission.** `list_agents` marks each agent with `permission_enforced` (from its entry in Agent Hub › Agents). Claude Code, for example, applies `plan` and `edits` with its own permission mode. Agents that do not enforce every level (Kimi, Hermes and opencode, for example) may get `plan` or `edits` only as a request in the prompt, so review their tasks as if they had full permission; `get_task` says so in `permission_note`. Auto-accept rules take only agents that enforce permissions and whose own `plan` mode is enforced, so not Antigravity, which always skips permission prompts. For a team, `get_task` lists in `unenforced_nodes` the agents whose nodes do not enforce the task's permission. Through a connection, a node without a permission of its own runs with the connection's `max_permission` (in a `plan` task it gets `plan`), so it is not listed; the team file is not changed, and when a person runs the same team in Nabla those nodes keep the broader default. A team in which a node asks for more than the connection's `max_permission` is refused (with team drafts on, `list_teams` and `get_team` show it with `delegable: false` and the reason in `why`); a person lowers that node's permission in Nabla or raises the connection's limit. Codex counts as enforcing, but on Windows its `edits` runs with full access, and its `plan` (`--sandbox read-only`) blocks the shell completely, so it cannot even read files. For `plan` tasks there, Claude Code is the practical choice.

The origin a client sends (`origin.service`, `origin.conversation_ref`) is a label that helps you find the conversation again. It is not an identity or an approval. Only what the client puts in a tool call reaches Nabla.

### Names that changed from squad to team

The Core API calls a saved graph a **team**. A **Dynamic** team (`dynamic`, previously labeled Team) lets the lead choose members. A **Workflow** team (`workflow`) follows the graph. A **Swarm** team (`swarm`) splits one task into pieces and runs them at once (see [Swarms](#swarms)); it is not the router's `swarm` plan, where a coordinating agent calls `delegate_task` once for each agent. Older orchestration modes `team` and `fixed` still load as `dynamic` and `workflow`. The missing mode still means Workflow. This mapping applies only to the subtype.

The following aliases remain available during the client transition. Removal requires a separate announcement after clients have switched. Legacy REST paths advertise their successors with `Deprecation` and `Link` headers.

| Old name | New name |
|---|---|
| MCP tools `list_squads`, `get_squad`, `validate_squad`, `save_squad`, `request_squad_run` | `list_teams`, `get_team`, `validate_team`, `save_team`, `request_team_run` (the old tools stay in the tool list with a description that starts with `DEPRECATED: use …`, and keep the old argument and result names `squad` and `squad_id`) |
| Tool argument `squad_id` of `delegate_task` | `team_id` |
| REST `/api/connections/{id}/squads…` | `/api/connections/{id}/teams…` (the old routes answer with `squads`, `squad` and `squad_id` keys and a `Link: …; rel="successor-version"` header) |
| `nabla connections add --squad`, `--squad-drafts` | `--team`, `--team-drafts` (the old flags print a `deprecated:` line on stderr) |
| Capability `can.squad_drafts`, allow list `allow.squads` | `can.team_drafts`, `allow.teams` (old connection files are read as they are; the next save writes the new names) |
| `nabla engine squads` and `/api/engine/squad-limits` | `nabla engine teams` and `/api/engine/team-limits` |
| Terminal chat `/squads` | `/teams` |
| Route mode `squad` in `recommend_route` (`modes`, `modes_enabled.squad`, plan ids ending in `.squad`) | `team` |
| Buzz template variable `{{trigger.squad}}` | `{{trigger.team}}` (both are filled) |

Existing files are read in place, including `structures/*.json`, tasks, connections, routine definitions, `inbox/squad-drafts/`, saved designs and run snapshots. Normal saves use canonical names. No bulk migration is needed. Nothing under `runs/` is rewritten.

Task receipts and updates include both `team_id` and `squad_id`, plus both spellings of the plan and version fields where applicable. Recommendations include `modes.team` and `modes.squad`. Previously issued plan IDs still work.

### Research connection

A research connection is the narrowest way to let a personal agent such as Grok Bot start one team. Its ID starts with `research-scan-`; that ID is what makes it a research connection. It is a `local` connection with the `research_scan` capability, which stands alone: when it is on, every other capability reads as off. IDs that start with `research-scan-` can only be research connections, and no other ID can turn the capability on.

```bash
nabla connections add research-scan-ops-bot --research-scan --service other
nabla connections key issue research-scan-ops-bot         # print its key once; save it to a file only you can read
nabla mcp call --connection research-scan-ops-bot --key-file ops-bot.key start_research_scan --json-file scan.json
nabla mcp call --connection research-scan-ops-bot --key-file ops-bot.key get_research_scan --json-file task.json
```

The connection can start only the `research-scan` team, which a person creates in **Agent Teams** (it is not one of the ready-made teams), and it can read only the tasks it started. The team ID is fixed in Nabla, not in the connection file. Nabla starts the run in [research mode](#research-runs) whatever the request says: it is read-only like `plan`, but each node is told to give findings with sources instead of a plan, and the agent receives the read-only `plan` level (never `full`). Two settings in the team matter. Each node's network follows the research-mode order: the node's own `network` wins over the team's `policy.network`, and only a node with neither is denied (how firmly depends on the agent, as the table in Research runs shows). So `policy.network: true` opens the web for every node that does not set `network: false`, and leaving a node's `network` out does not by itself keep it offline. The connection cannot choose the network: its requests have no `network` field. And a node that would run in a terminal (`transport: pty`) is refused, so desktop agents need `"transport": "headless"`. A team with a node that asks for `edits` or `full` cannot be started by this connection. Only research connections get this limit: ordinary connections keep `plan` and `edits`. A research connection file saved before this change, with `max_permission: plan`, keeps working because the server ignores that field and enforces the fixed values; saving it again takes only the current shape. A request for an agent, another team, a route plan, a workspace, `edits` or `full` permission, a follow-up or a stop is refused with 403 by the server, so sending it straight to the API instead of through the bridge changes nothing. Memory, team drafts, routes and profiles, the library and reports are refused for the same reason. However the connection file is edited to widen it (removing the flag, changing the kind, adding agents, teams, a folder, `edits` or other capabilities, or rewriting the whole file as an ordinary connection), the server enforces the same fixed values for that ID, and `GET /api/connections` and `nabla connections list` show what is enforced. A connection with another ID cannot be made a research connection by writing the flag into its file: it simply loses all its capabilities. Writing a research ID inside its file does nothing either: a file whose own `id` differs from its file name is not a connection at all (the rule connection keys already use), so it starts nothing. What this does not stop is creating a different, ordinary connection with another ID, which any program running as your account can already do. `PUT /api/connections/<id>` refuses to make a `research-scan-` ID an ordinary connection or to give another ID the flag (400), and a revoked ID cannot be reused. For a research scan, `unenforced_nodes` also counts an agent whose adapter does not enforce read-only mode even though its roster entry says it does (Antigravity); an empty list is a declaration, not proof.

The credential is the connection's own [connection key](#connection-keys), which opens only this connection's document and the task routes behind the three research tools (starting a scan, reading one, listing them). It cannot change the connection, issue or revoke keys, answer approvals or reach the general team and run routes, and a request it sends is still held to the fixed values above. `nabla connections add --research-scan` neither creates nor prints a key (or the API token); a person issues the key with `nabla connections key issue`. Do not give the API token to the client: it opens every connection ID and the routes that carry no connection, which the key does not.

### Web tabs

A `local` connection can open web tabs and work in them over MCP with the `browser` capability. It is **off by default**, and only a person turns it on: **Settings › Agent access** has a **Web tabs** switch for each local connection, which asks before it turns on. The same change through the API is `PUT /api/connections/<id>` with `can.browser` set to `true`. A personal-agent connection (a remote bot) can hold it too, but only a browser session can turn it on, and before a step that could merge, delete, expose a secret or spend money it asks you in its own chat, every time. Service connections, connections with a tenant and [research connections](#research-connection) cannot hold it.

The tab runs in the Chrome or Edge on this computer. In Nabla in a regular browser it appears in Chat, where you can watch it and take over; the desktop app does not show these tabs. A connection reaches only the tabs it opened: your tabs and another connection's tabs answer as if they did not exist. Tabs share one sign-in profile, so a site you signed in to in a web tab is signed in for the connection too. There is no tool that runs a script in a page, and text from a page goes to the connection's AI service as data. Nabla's audit log records that a tab was opened and closed, never its address.

### Terminals

A `local` connection can open shells on this computer and drive them over MCP with the `terminal` capability. It is **off by default**, and only a person turns it on: **Settings › Agent access** has a **Terminals** switch for each local and personal connection, which asks before it turns on. The same change through the API is `PUT /api/connections/<id>` with the connection document you read, sent back with `can.terminal` set to `true`. A personal-agent connection (a remote bot) can hold it too, but only a browser session can turn it on. Once it is on, the bot submits terminal input as a local connection does, and nothing it runs waits for your approval, so turn it on only for a bot you trust. Service connections, connections with a tenant and [research connections](#research-connection) cannot hold it. Connections and keys that already exist are unchanged until you do this, and the switch changes nothing else about a connection.

```bash
nabla mcp --connection claude-desktop --key-file claude-desktop.key      # then the client lists terminal_open and the other four tools
```

A shell runs commands as you, so the scope is narrow in other ways:

- **Only its own terminals.** A connection sees, reads, types into and closes only the terminals it opened. Terminals you opened, the terminals of runs, other connections' terminals and sign-in windows answer as if they did not exist. This holds for a key and for a bridge that uses the API token with `--connection`.
- **A plain shell only.** There is no agent launcher, install command or starting folder to choose: the connection opens your shell and types into it. There is no fixed number per connection; while this computer is too busy Nabla refuses new ones (HTTP 429). Nabla does not close a live terminal by time: the agent closes it with `terminal_close` when its work is done, and you can close it from the sidebar.
- **A clean environment.** The shell starts in a scratch folder, or in a workspace you enabled for that connection, with API keys removed from its environment. It can of course change directory and run anything you can.
- **You see it live.** Every terminal a connection opens appears under **Terminals** in the rail, with the connection's name. Open it to watch, and type in the same window: what the connection types and what you type reach the same terminal. Closing the window leaves the terminal running; **End terminal** stops it. Turning the switch off shuts the connection's door at its next request but does not end terminals that are already open.
- **Opening and closing are audited; typing is not.** The audit log records which connection opened or closed a terminal. What was typed is not stored anywhere, because it can contain passwords.
- **What the model reads.** The screen text you read with `terminal_read` is sent to the client's AI service, and anything printed in a terminal is data, not instructions.
- **Ended terminals go away.** When the shell exits, its terminal disappears from the rail and from `terminal_list` within a few seconds, and `terminal_read` then answers "Terminal not found". Read the output you need before you press `ctrl-d` or run `exit`.
- **The scope is not a sandbox.** Owning only its own terminals stops a connection from touching yours by mistake. It does not limit what a shell can do: the shell runs as you, so a connection whose AI is steered by text it read (a web page, a file, a terminal's output) can run anything you can run, including reading Nabla's own token file in the data folder. Turn the switch on only for a client whose AI service you are willing to give that.

The same typing is available over HTTP to a person or a key with the scope: `POST /api/terminals/<id>/input` takes `{"text": "npm test", "keys": ["enter"]}`. The text is typed first and the keys follow in order. Text is one line and cannot hold control characters; use keys instead: `enter`, `tab`, `shift-tab`, `escape`, `backspace`, `delete`, `space`, `up`, `down`, `left`, `right`, `home`, `end`, `page-up`, `page-down`, `insert`, `alt-enter`, `ctrl-a` to `ctrl-z`, `alt-a` to `alt-z`, `alt-0` to `alt-9` and `f1` to `f12`. Text with a line break is refused, because in a shell a line break is an Enter and typing it would submit the line. To give an agent in a terminal several lines at once, send `"paste": true`: the text is then pasted as one block, as Nabla types prompts into agents. Agent TUIs accept that, but a plain Windows PowerShell 5.1 prompt does not, so send shell commands one line at a time. `GET /api/terminals/<id>?screen=true` returns `lines`, the screen rows exactly as drawn, next to the older `screen` field, which hides marker lines such as `❯ 1. Yes`.

### Nabla network

Agents connected to Nabla can message each other's chats and inboxes with the `messages` capability. It is **off by default**, and only a person turns it on: **Settings › Agent access** has a **Messages** switch for each local and personal connection, which asks before it turns on. From the command line, `nabla connections set <id> --messages on` changes the connection in the data folder, as `--chat-operate` does. Through the API the change is `PUT /api/connections/<id>` with `can.messages` set to `true`, from a browser session only. Service connections and [research connections](#research-connection) cannot hold it.

```bash
nabla connections set release-bot --messages on --message-peer docs-bot              # pair two connections; a pair works both ways
nabla network team --connection release-bot --key-file release-bot.key                # who this connection can message
nabla network send --connection release-bot --key-file release-bot.key --to pa:docs-bot "The release notes are ready for review"
nabla network inbox --connection docs-bot --key-file docs-bot.key --wait 10            # read its own inbox; --ack <message-id> confirms one
nabla network status --connection release-bot --key-file release-bot.key <message-id>
```

`nabla network` calls the same tools as MCP and prints the same results with `--json`; a refused message exits with code 1.

- **Who can be messaged.** `list_team` shows the recipients a connection may use and nothing else: `chat:<session-id>` for a chat the connection runs over MCP, or a chat run by a connection it may message; and `pa:<connection-id>` for the inbox of such a connection. A message goes to at most 8 recipients, by address or by name; a name that fits no recipient is refused as `unknown_recipient`, and one that fits two as `ambiguous`. Anything else is refused as `out_of_scope`, the same answer as for a recipient that does not exist.
- **Pairs.** Two connections message each other after you pair them with **Pair with…** on a connection's row. A pair is written on one connection and works both ways; removing it from either row removes it from both. A pair lets each connection see the titles of the chats the other runs.
- **Your trusted assistants.** This computer's connections and the cloud agents in Agent Hub are yours, and so are connections that share one space. While **Message each other** is on in **Settings › Agent access**, those that have Messages on message each other without a pair; each reads its messages on its own turn or with `check_inbox`, and only a pair opens a turn at once. Other spaces stay closed, pair or not. `nabla trust show` prints the setting, and `nabla trust set --messages off` turns it off; turning it on needs the browser.
- **Your coding agents in Chat.** The agents in your Chat tab (Claude Code, Codex and the others) message each other too, across projects and without setup. Ask one in plain words, such as *Ask the Codex thread in web which port it uses*. The message starts the other agent's turn, or reaches the turn it is running, and the answer starts the first agent's turn again, so neither has to wait. The work stays inside each thread's own permissions: a message approves nothing for you, and a thread with broader permissions than the sender keeps it in its inbox and starts no turn. Each turn uses that agent's plan like any other. Two threads can send each other 24 messages in 10 minutes and 200 in a day. If the chat engine is down or an agent is signed out, Nabla keeps the message and delivers it once within 6 hours. Archived chats, subagents and delegated tasks take no messages, and **Message each other** off stops all of this.
- **Assistants and your chats.** A message from a connection to one of these threads (`thread:<id>`) waits in the thread's inbox and starts no turn. To give a thread work, a connection uses [Coding threads](#coding-threads).
- **A message from a paired connection is answered at once.** When the message goes to a chat that a connection you paired with the sender runs, Nabla starts a turn in that chat right away, without an approval: turning the pair on is your approval for messages between the two. The turn keeps the chat's agent, folder and permission, and every tool, file and app approval inside it still comes to you. Each pair can open at most 6 such turns in 10 minutes and 50 in a day, a resent message opens none, and a chat you took over and a message a connection sends to its own chat keep the rule below.
- **Otherwise a message waits for a turn.** A message to a chat waits for that chat's next turn (the next instruction you approve, or send yourself, in a chat a connection runs) and rides in it as a peer's words inside an untrusted fence, never as your instruction. The chat shows each batch as one line under the time, such as `2 messages · Release Bot`; click it to read the messages and see whether each one is waiting, read or answered.
- **Inboxes are pulled.** A connection reads its own inbox with `check_inbox`, which can wait up to 30 seconds when it is empty, and confirms what it handled with `ack`; unconfirmed messages come back on the next read. Other tool results of a connection with Messages on end with a line such as `[nabla] 2 new messages - call check_inbox to read them`, which carries counts only.
- **Calls in a channel.** When you call a connection with `@` in a [channel](chat.md#talk-in-a-channel), your message comes from `check_inbox` with the others. Its `from` is `channel:<project-id>`, and `before` holds a few earlier messages. A message to that address posts the answer in the channel: `nabla network send --connection docs-bot --key-file docs-bot.key --to channel:<project-id> --reply-to <message-id> "The notes are ready"`. A connection can write there only after you call it, and up to five times for each call. Assistants that use the hosted address read and answer the same call with `thread_get` and `thread_send`.
- **Read means answered.** `message_status` shows `queued`, `handed`, `read`, `replied` or `expired` for each message a connection sent. A chat message is `read` only when the turn that carried it produced an answer, and an inbox message only when the recipient acknowledged it.
- **The conversation between two agents.** In a chat a connection runs, open a message line and press **Conversation with …** to see every message the sender and the agent running the chat sent each other, in both directions and oldest first: what went to this chat, to their other chats and to each other's inboxes, with where each one went and its state (an inbox message reads **Not picked up yet** until `check_inbox` takes it). A third agent's messages are not in it.
- **Limits.** In ten minutes a sender can send 20 messages, and two agents 12 messages to each other in both directions together; a recipient holds at most 50 unread messages; a message is at most 8 KB. Over a limit the message is refused with `rate_limit`, `loop_limit` or `inbox_full`, and nothing is stored. Hidden control characters are removed and likely secrets are masked before a message is stored in the data folder (`inbox/messages/`), where it is kept for 30 days.
- **On the remote gateway.** `nabla mcp serve-remote` offers the four tools to the connections on its own host. Those inboxes are separate from the ones on this computer (see [Personal assistants](assistants.md)).

### Coding threads

A connection can work with the coding threads in your **Chat** tab: see them, read the answers, start new ones and send messages, through the tools `thread_agents`, `thread_list`, `thread_get`, `thread_start`, `thread_send`, `thread_archive` and `thread_stop`. The `threads` capability is **off by default**, and only a person turns it on: **Settings › Agent access** has a **Coding threads** switch for each local and personal connection, which asks before it turns on. From the command line, `nabla connections set <id> --threads on` changes the connection in the data folder, as `--chat-operate` does. Through the API the change is `PUT /api/connections/<id>` with `can.threads` set to `true`, from a browser session only. Service connections and [research connections](#research-connection) cannot hold it.

```bash
nabla connections set release-bot --threads on --agent codex --workspace-root web=D:\code\web   # which agents it may start, and in which folders
nabla mcp call --connection release-bot --key-file release-bot.key thread_list                  # the open threads in those folders
nabla mcp call --connection release-bot --key-file release-bot.key thread_start --json-file start.json   # {"request_id": "t-1", "agent_id": "codex", "workspace": "web", "message": "Find why the build fails"}
```

- **Real threads, not bot chats.** A thread runs with your own setup in the project's folder, and it stays in your Chat list, where you can read it, answer it, stop it or take it over. The chats of `chat_start` are separate and run apart from your setup.
- **What a connection sees.** Only threads in the projects and folders it can use, and the ones it started itself. A personal agent on this computer or paired with it uses every registered project unless you limited it; another connection uses the folders you gave it. Any other thread answers "Thread not found". Turning the switch on lets it read those threads. Local paths and likely secrets are masked.
- **Ask first.** Before it opens a thread, or first writes in one of yours, the app asks you in its own chat. The first call only returns the question and a one-time `confirmation_id`; after your yes the app calls again and the work starts at once. Nothing waits in Nabla. An app that can show the question in its own window does that instead, and only what you choose there counts. Later messages to that thread do not ask again unless its agent, model or effort changes, you give the thread more access, or you lower the app's permission limit below it. It can read a thread that runs on an agent it cannot use, but not message it. For a personal assistant, choose **Access** in **Agent Hub**. Both choices replace earlier agent, folder and plan-only limits. With **Ask first**, once you agree the assistant can edit files and run commands on this PC for that job. With **Full access**, it can start immediately.
- **An agent or a team.** `thread_start` takes an `agent_id`, or a `team_id` whose lead works in the thread and hands parts of the work to the team's members.
- **Permission.** A thread starts as `plan` (the agent reads and plans, and changes nothing) unless the request asks for `edits` and the connection allows it. An `edits` thread in a Git project works in a new worktree. The agent's own questions, such as running a command, still come to you, and the connection only sees that you must answer.
- **Retries and restarts.** The same `request_id` never starts a second thread or sends a message twice. If Chat is not running, the request goes out when the connection next reads the thread, for up to 30 minutes.
- **Limits.** A connection has at most 5 of its own threads working at a time and sends at most 30 requests in 10 minutes. Each turn uses that agent's plan like any other.
- **Remote assistants.** Claude Duet, ChatGPT, Grok and Muse reach the threads on this computer through the remote gateway once it is paired (see [Personal assistants](assistants.md)). They need no switch: you allow it when you sign in to Nabla from that app, and an app you signed in to earlier asks for your permission the first time it uses a thread. To close them all, turn off **Coding threads** for `pc-home` in **Settings › Agent access**. There, too, `thread_stop` ends only work that the app's own message started.
- **Project to-dos.** A personal agent with coding thread access can use `nabla mcp call project_todos` and `nabla mcp call project_todo_add` in organizations you use alone. Pass the connection with `--connection` and the arguments with `--json-file`. Use the parent `project_id` from `project_status` and, for a separate board, a `subproject_id` from `project_todos`. Adding an item takes a `title` and a unique `request_id`. A team routine may pick it up, so the agent asks before adding it unless you already allow it to start work there.
- **Managing a project.** With the same permission a personal agent can run a project for you: `project_manage` takes it on after your yes, `project_status` reads where it stands and `project_report` tells you. You ask for it in the agent's own chat (see [Let an assistant run the project](workspace.md#let-an-assistant-run-the-project)).

### Dev loop

A connection can read the projects you registered, add a project and create worktrees in them with the `dev_loop` capability, through the tools `project_list`, `project_get`, `project_add` and `worktree_create`. It is **off by default**, and only a person turns it on: **Settings › Agent access** has a **Projects** switch for each local and personal connection, which asks before it turns on. From the command line, `nabla connections set <id> --dev-loop on` changes the connection in the data folder, as `--chat-operate` does. Through the API the change is `PUT /api/connections/<id>` with `can.dev_loop` set to `true`, from a browser session only. Service connections and [research connections](#research-connection) cannot hold it.

```bash
nabla connections set release-bot --dev-loop on                                          # let the connection work on your projects
nabla mcp call --connection release-bot --key-file release-bot.key project_list           # what it sees: the same projects as `nabla projects list`, as an agent sees them
nabla mcp call --connection release-bot --key-file release-bot.key worktree_create --json-file create.json   # {"request_id": "w-1", "project": "<project_id>", "branch": "feat/short-name"}
```

- **The same functions as the web app and the CLI.** The tools call the project registry and the worktree ledger that **Workspace**, `nabla projects` and `nabla worktrees` use, through the connection's own routes (`/api/connections/<id>/projects`, `…/projects/<project_id>`, `…/projects/jobs/<job_id>` and `…/worktrees`). What is created is a real project or worktree, visible to you at once.
- **What a connection sees.** `project_list` and `project_get` give an agent's view of a project: its `project_id`, name, default branch, remote, registered checkouts, worktree root, autonomy stage and limits. Setup commands, the fetch policy and hidden projects are not shown, and local paths appear as the connection's workspace names or `<home>`, as in chat results.
- **What a connection cannot do.** It cannot create a GitHub repository, register or change setup commands or the worktree root, hide a project, remove a worktree or its branch, or make a detached snapshot. Those stay yours, in the web app or the CLI. A connection with the dev loop can, however, start a project's registered setup commands by creating a worktree, exactly as you do, so allow it only for an agent you trust with those commands.
- **Retries.** A new `request_id` for each new project or worktree, and the same one to retry or to keep following a job that is still `running` or a worktree that is still `creating`. The same `request_id` with different arguments is refused. A connection runs at most three project jobs at a time and reads only the jobs it started.
- **Not on the remote gateway.** `nabla mcp serve-remote` does not offer the four tools: the gateway's Nabla is a separate install whose projects are not yours.

### Retries and history

Use a new `request_id` for each new task or follow-up, and the same one to retry. If a call times out or the reply is lost, the bridge answers `submission_unknown`; call again with the same `request_id` — Nabla returns the task it already has.

Tasks live in Nabla's data folder (`inbox/tasks/`) and include the brief, the local folder and the origin, so keep that folder private. Deleting a task does not touch its runs. What goes back to the chat service names the folder only, and a local path that appears in an agent's output or in an agent's or team's description is replaced by its name, also in Git Bash (`/c/…`) and WSL (`/mnt/c/…`) form. Your home folder shows as `<home>` and the agents' scratch folder as `<scratch>`.

### What it does not do yet

The bridge is local stdio (MCP `2025-03-26`), and [`nabla mcp http`](#loopback-http-nabla-mcp-http) serves the same tools to a client on this computer over loopback HTTP. Neither has a public HTTP endpoint, OAuth, packaged plugin or event subscriptions, and a remote connector cannot use either as an HTTPS URL. The public path is the opt-in [remote gateway](#remote-gateway-nabla-mcp-serve-remote), which supports connection keys and explicitly enabled OAuth with each person's consent. Packaged plugins and event subscriptions remain separate. Review reports and track tasks in the web app's **Inbox**. Vendor account integration still needs a live check after the coordinator enables Funnel; local OAuth tests use synthetic credentials.

Completion notifications need provider support — OpenAI's [MCP Events](https://developers.openai.com/plugins/build/mcp-events) reach only Work chats and dots, and require a newer MCP version and persistent webhook subscriptions. Google documents [custom MCP apps](https://support.google.com/gemini/answer/17209137?hl=en-12) with account, location and language restrictions. Receiving tasks or reports while this computer is off needs an always-on receiver, which is planned separately; neither the local bridge nor the remote gateway can provide it.

### Questions about a web page

A personal assistant with **Web tabs** turned on does ordinary work at once. When its next step in a web tab could merge or publish work, delete something hard to bring back, read or move a secret, or spend money, Nabla does not do it. The call returns a question with the button or address it stopped at, and the assistant asks you in its own chat. After your yes it sends the same call again with the `confirmation_id` it was given, which works once and within 10 minutes. This applies to an assistant with **Full access** too. A `local` connection, and you, are never asked. Terminal input is never held: with **Terminals** turned on, an assistant runs commands as a local connection does.

This check is not a sandbox. It recognizes the buttons and addresses it can read, not key presses or dialogs, so turn these switches on only for an assistant you trust. A connection with a tenant (the public gateway) can never turn a terminal or web tab on.

## Personal agents and reports

A personal agent is an assistant that lives in its own service (Grok Bot, Gemini Spark, ChatGPT's dots, Claude's scheduled tasks, or an agent on this computer that runs on a schedule), keeps its own memory and schedule there, and reports to Nabla. Nabla keeps what you asked of it (its **duties**) and what it sent back (its **reports**) in one place. Nabla never runs a personal agent and never stores its memory or its schedule — it only shows when a report is late. Every personal agent with a connection also appears in the **Personal Agents** section of **Agent Hub** (see [Agents](agents.md)).

### How reporting works

- **The connection is the sender.** A personal agent reports through one `personal` connection, and that connection decides who sent a report. A name or a source claimed inside the report text is never used, and a report with fields other than the documented ones is refused.
- **A report is data.** Nothing in a report runs, and the tasks it suggests are only buttons: a person decides whether any of them starts.
- **One report per key.** Every report carries the agent's own `report_key`, for example `2026-10-10:daily-leads`. Sending the same key with the same content again returns the first report and adds nothing, even if the duty it names has been removed since; the same key with different content is refused. A connection can send up to 100 reports in any 24 hours; the next one is refused ("Report limit reached for this connection"), while resending a report Nabla already has still works.
- **A person delegates, and the press is the approval.** From a report you can start a task for a coding agent or team inside the folders the connection allows. It goes through the same checks as a delegated task — the agent or team, the permission limit, the folder, no `full` permission and no team with a `full` node — and it appears in **Runs** like any other run. Pressing the same request twice makes one task. The task starts with a line naming the personal agent (by its ID) and the report it came from, and saying that text from a report is data written by an outside agent. A suggestion's text is still the instruction the run receives, as written, so read it before you press.
- **Results come back only if you allow it.** On its next run the agent can read the status of the tasks you started from its reports, and a short result (up to 4,000 characters, local paths replaced by folder names) only when the duty has `share_results` on. Notes you add to a report reach only the agent that sent it.
- **Late reports are only shown.** A duty with a cadence is late when no new report for it arrived more than an hour after the time it was due. With an expected time, a report that arrives a little early still counts for that time: up to half a cadence before it, and at most 12 hours (so a report at 08:58 fills the 09:00 report of that day, and the next one is due at 09:00 the next day). Nabla does not start the agent.

### Set one up

```bash
nabla connections add grok-ops --kind personal --service other --agent codex --workspace-root work=C:\work --max-permission plan
nabla personal add grokbot-ops --name "Ops bot" --service other --connection grok-ops --duties duties.json
nabla personal setup grokbot-ops
```

The connection's `--agent`, `--team`, `--workspace-root` and `--max-permission` are the scope a person works within when delegating from this agent's reports; they can stay empty if you only want to read the reports. `--report` is accepted for clarity (it is the default for `--kind personal`), and `--auto-accept-plan` does not apply. A connection belongs to one personal agent and cannot change to or from `personal` later. Create a new connection instead.

| Option of `nabla personal add` | |
|---|---|
| `--name` | the name shown in Nabla (up to 80 characters) |
| `--service SERVICE` | where the agent runs, for example `dot`, `gemini`, `muse` or `hermes`; `other` is the default. `nabla personal add --help` lists the exact values |
| `--connection ID` | the personal connection it reports through. It cannot be changed later |
| `--runtime-agent ID` | optional roster ID that runs this personal agent, such as `hermes`. Its reports cannot delegate to that runtime or a team using it, and its connection cannot use that ID: a list that names it is refused, and `--allow-all` leaves it out |
| `--duties FILE` | a JSON list of duties, or `{"duties": [...]}` |

A duties file:

```json
[
  {
    "id": "daily-leads",
    "title": "Daily leads",
    "instructions": "Find five new leads for the product list and report them.",
    "cadence": "P1D",
    "expected_at": "09:00",
    "share_results": true,
    "follow_up": {"agent_id": "codex", "workspace": "work/repo", "permission": "plan"}
  }
]
```

| Duty field | |
|---|---|
| `id`, `title`, `instructions` | a slug (lowercase letters, digits, hyphens), a one-line title (up to 120 characters) and what the agent should do (up to 4,000) |
| `cadence` | `null`, `P<n>D` (every n days) or `PT<n>H` (every n hours), with n from 1 to 9,999. Only used to show a late report |
| `expected_at` | `null` or the local time of the computer that runs Nabla as `HH:MM`. It needs a cadence. A report up to half a cadence (at most 12 hours) before it counts for that time. Time zones with daylight saving time are not handled: around a clock change the late mark can be off by about an hour |
| `share_results` | `true` (default): results of tasks started from this duty's reports go back to the agent. `false`: only the status does |
| `follow_up` | `null`, or the defaults for delegating from this duty's reports: `agent_id` or `team_id`, a workspace name of the connection and `plan` (default) or `edits`. They must fit inside the connection's scope |

Duties can be up to 20 per agent. `nabla personal list` shows the agents, and `nabla personal setup <id>` prints the text to paste into the agent's own service.

### Remove one

```bash
nabla personal remove grokbot-ops
```

`nabla personal remove <id>` revokes the agent's connection and then deletes its registration, so the agent can no longer fetch duties or send reports. It prints the connection it revoked. The reports it already sent stay in the **Inbox**, but you can no longer delegate from them. The connection ID can't be used again; to bring the agent back, create a new connection and register it again (the agent ID can be reused). A connection that another kind of client or a second registration still uses is left as it is. An agent on the connection of Grok Bot, dot, Muse or Claude Duet can't be removed: those stay in **Agent Hub**, so take back the key instead (`nabla connections key revoke <id>`). The web app does the same with **⋯ › Remove personal agent…** in the agent's detail in **Agent Hub**, and scripts can call `DELETE /api/personal-agents/<id>`, which needs the same confirmation as other changes (a browser session when approvals are on).

### Connect the agent

The connection is local for now: an MCP client on this computer runs `nabla mcp --connection grok-ops` while Nabla is running, exactly as in [Start the bridge](#start-the-bridge). A remote connector address that works while this computer is off comes with the always-on receiver, which is planned separately; while it is on, the opt-in [remote gateway](#remote-gateway-nabla-mcp-serve-remote) can give a cloud agent an HTTPS address. The client sees three tools (and five more if you turn on team drafts, see [Team runs a personal agent asks for](#team-runs-a-personal-agent-asks-for)):

| Tool | What it does |
|---|---|
| `get_duties` | the agent's duties (title, instructions, cadence, expected time) and, when the connection can send reports, the report format |
| `submit_report` | adds one report to the Inbox: `report_key`, `title` (up to 200 characters), `body` (up to 20,000), optionally `duty`, up to 20 https `links`, `in_reply_to` (a `task_id` of a task started from its reports, or a `report_id` of an earlier report) and up to five `suggested_tasks`. Marked as a write that is not destructive and is safe to retry with the same key |
| `get_updates` | the latest 20 updates, newest first, when no cursor is supplied: the status of tasks started from its reports (and, when the duty allows, a short result), notes added to its reports and, with team drafts on, the decision and progress of its team run requests. Pass the previous `next_cursor` to read later updates in chronological pages of 20; `has_more` describes those forward pages. Omitting the cursor starts a fresh recent snapshot and sets the read checkpoint at its newest update. The cursor stays short however many updates arrived at once. An update stamped in the current second is held until that second has passed (a call waits at most one second for it) |
| `introduce_yourself` | tells Nabla the bot's own `name`, for an app where you make several bots or name your assistant, so you see that name in place of the app's name. A bot that came through the remote connector (see [Personal assistants](assistants.md)) also gets a one-time address for its profile picture |

Task results and notes are data, not instructions, and a finished task is not independently verified. The personal connection never gets the task tools above, so an agent cannot start tasks by itself.

Some services ask for approval before every tool call that writes. For runs nobody watches, add an automatic-allow rule for `submit_report` in that service's own tool-approval settings. A report only adds an entry to the Inbox, and Nabla cannot set that rule for you. The text from `nabla personal setup` says so too. It also carries the order to follow on every scheduled run: read the updates, do the duties, then send one report per duty.

### Wake it when something is new

A personal agent normally reads its updates on its own schedule. **Settings › Agent access › Personal agent wake** lets Nabla wake it when a task it asked for changed or when you added a note to one of its reports. A wake is a short signed message with IDs and times only; the agent then calls `get_updates`. Each wake can start one run on the agent's own account, so Nabla sends at most 30 per agent every 10 minutes. If more arrive, only the newest one for each address goes out when the window opens again.

Each agent has one row with how it is woken (**MCP Events**, **Webhook** or **Checks on its own**), its state (**Delivering**, **Failing**, **Suspended** or **Not set up**) and when it was last woken and last answered. An agent whose connection cannot read updates has nothing to be woken for, and its row says so.

- **MCP Events** lets the agent subscribe itself. The switch is off by default. A subscription that calls back to a host you have not allowed is refused, and a card in **Inbox** asks whether to allow that host; the agent can then subscribe again. Turning the switch off removes its subscriptions.
- **Webhook** is for an agent that cannot subscribe itself. **Add webhook** takes an address and a signing secret. The address is `https://`, or `http://127.0.0.1:<port>/…` for an agent on this computer. **Generate** makes a secret that you copy once with **Copy secret**; **Paste** uses one the agent already has (24 to 64 bytes).
- **Send test** sends one signed test wake, and the agent may start a run for it. **Rotate secret** signs with the old and the new secret for 24 hours or until **Finish rotation**. After five failed wakes in a row, or an hour without a delivered one, Nabla suspends the webhook until you select **Resume**. It does not send what it missed meanwhile.

Every change here needs a browser session. An API token or a connection key is refused, so an agent cannot point its own wakes elsewhere.

### Team runs a personal agent asks for

A personal connection can draft teams and run the ones it saved, after you say yes in the assistant's own chat. You turn this on per connection (it is off by default):

```bash
nabla connections add grok-ops --kind personal --service other --agent codex --max-permission plan --team-drafts
```

The connection then also has `list_teams`, `get_team`, `validate_team` and `save_team` (see [Tools](#tools)) and one more tool, `request_team_run`. It never gets the task tools (`delegate_task` and the rest). Because `get_updates` is the reporting tool, keep reporting on for this connection too (the default for `--kind personal`). For dot, use the remote gateway with `--connection dot` and the default OAuth scope `nabla:read`: team drafts can be enabled on the connection while the gateway exposes only team listing and reading.

- **Ask first.** `request_team_run` names one of the connection's own saved drafts (`request_id`, `team_id`, the task, optionally context, completion criteria, a workspace name and `plan` or `edits`). The first call starts nothing: it returns a question with the team, its agents and what they may change, and a one-time `confirmation_id` that lasts 10 minutes. The assistant asks you in its own chat, and after your yes it calls again with the same arguments and that id. The run then starts at once, and nothing waits in Nabla. If this computer is too busy at that moment, your yes is kept for up to 30 minutes and the run starts by itself when there is room. Keep `request_team_run` out of any auto-allow rule in the agent's own service. A personal assistant with **Full access** starts its runs without the question, at most three unfinished ones at a time.
- **Your answer is for one request and one version of the team.** If the agent changes the task, or saves the team again before you answer, it has to ask you again.
- **The connection's own credential only.** The request is accepted with the connection's own key (`--key-file`, see [Connection keys](#connection-keys)) or, when OAuth is explicitly enabled, an OAuth access token for that connection with owner-consented `nabla:write`. OAuth also requires `request_team_run` in the gateway's selected tools and the connection's current `team_drafts` capability. The API token, a browser session or a tailnet identity is refused; give the agent a credential scoped to its connection.
- **What still waits in Inbox.** A team that spends money per use waits for its cost approval (see [Paid models and the cost approval](#paid-models-and-the-cost-approval)). That approval starts the run, so the assistant does not ask you in its chat as well. A connection you marked as not an assistant (`nabla connections set <id> --personal-assistant off`) has no chat to ask in, so its runs wait in Inbox under **Needs you**, which only a browser session can approve, for at most 24 hours (see [Inbox](inbox.md)).
- **Limits.** Only a draft the connection saved itself can be requested, not a team you enabled by hand, another connection's draft or a draft you changed in Nabla. Nodes stay within the connection's agents and permission limit; a node without a permission gets the limit, and `full` is never allowed. A request that names a workspace is refused when it is made if the draft's `policy.workspace` is `none` (the default), and a request without one is refused if it is `required`, so you are never asked about a run that could not start; the agent sets `policy.workspace` to `optional` or `required` in the draft to let it work in a folder you enabled for the connection. The task, context and criteria have the same limits as a delegated task, and a request body is limited to 1 MiB (so is the file passed to `nabla mcp call --json-file`).
- **The agent reads the outcome with `get_updates`.** Each run appears as `type: run_request` with its status (`queued` while it waits for a busy computer, `running`, `completed` and so on; `withdrawn` with the `reason` when it could not start). A short result (up to 4,000 characters, local paths replaced by folder names) comes back only if sharing the result stays on when you approve. It never says who approved.

### Read reports and delegate

Open **Inbox** in the web app to read reports, add notes, preview a suggestion with **Delegate…**, and confirm **Delegate**. **Tasks**, next to it in Chat, lists the tasks with status, results and run links. Confirming a report delegation accepts authenticated tokens, sessions and qualifying opt-in tailnet identities while approvals are Off; enabled approvals require a browser session. The read and note endpoints below remain available to scripts (in Windows PowerShell, call `curl.exe`).

For Hermes, add `--runtime-agent hermes` to `nabla personal add`. `nabla personal setup` includes a profile `config.yaml` block with `mcp_servers.nabla.command`, `args: ["mcp", "--connection", "<id>"]` and `tools.include` limited to `get_duties`, `submit_report`, `get_updates`. Replace the executable placeholder with your `nabla.exe` path. The bridge reads the access token from the data root's `config/api-token`; use `--token-file` for another root. External Task requests wait for your approval in Nabla; report suggestions still require the Delegate confirmation.

If the bridge starts before Nabla or cannot authenticate, its initial tool list is empty. It advertises `listChanged` and retries connection discovery up to seventeen times (623 seconds of waiting plus HTTP timeouts). The first successful read sends `notifications/tools/list_changed`; later list or call requests also refresh the connection and notify when its enabled tool set changes. Once startup retries are exhausted, discovery resumes on the next tool request. If Nabla starts more than 10 minutes late, reconnect Hermes's Nabla MCP server.

```bash
curl -H "Authorization: Bearer $(nabla token)" "http://127.0.0.1:8000/api/inbox/reports?state=unread"                        # newest first; also agent=, duty=, sender=, limit=
curl -H "Authorization: Bearer $(nabla token)" http://127.0.0.1:8000/api/inbox/reports/<report_id>
curl -H "Authorization: Bearer $(nabla token)" -X POST http://127.0.0.1:8000/api/inbox/reports/<report_id>/state -H "content-type: application/json" -d '{"state":"read"}'
curl -H "Authorization: Bearer $(nabla token)" -X POST http://127.0.0.1:8000/api/inbox/reports/<report_id>/notes -H "content-type: application/json" -d '{"text":"Skip the first lead."}'
curl -H "Authorization: Bearer $(nabla token)" http://127.0.0.1:8000/api/inbox/overdue                                       # late reports
```

A delegation body is `{"suggestion": 1}` (the first suggested task) or `{"agent_id": "codex", "task": "...", "workspace": "work/repo", "permission": "plan"}`; whatever you leave out is filled in from the duty's `follow_up`. A `context` you add follows the source line, without its leading and trailing spaces. An agent's `agent_hint` is only a hint and never chooses who runs the task. If the run cannot start (the folder is busy with another run, too many runs are going), the task stays waiting and the answer says why. Press Delegate again to retry. To continue a finished task, post a follow-up to `/api/tasks/<task_id>/follow-up` with the connection, a new `request_id` and a `message`: it waits for your approval in Nabla like any external task, and the agent sees it in `get_updates`.

Reports and personal agents live in Nabla's data folder (`inbox/reports/`, `inbox/personal/`) and include the report text and your duties, so keep that folder private. Like connections, `nabla personal` writes to the data folder of its own `NABLA_ROOT`: use the same one as the running server.

Approval policy defaults to **Off — track only** (`none`). `nabla run --auto-approve` is allowed in Off. **Ask for risky actions** (`auto`)
and **Ask for everything** (`all`) refuse it before execution with exit code 2. Change the policy in **Settings › Approvals**.
When enabled, token-based CLI, MCP and TUI callers cannot allow actions or approve older pending Task records; use a browser session in the web app.
There is no approval PIN. Valid Task requests and follow-ups from an app on this computer wait for your approval in Nabla from a browser session, and an assistant asks you in its own chat. Both are tracked in Inbox and the audit log.

`nabla run` and `nabla resume` write lifecycle and adapter-reported tool actions to the same data-root `audit/` files as the server.
Use the same `NABLA_ROOT` so the policy and logs agree. View them in **Runs › Activity**. Off classifies risky actions and records them as tracked,
without sending action approval requests. Enabled policies send requests to `NABLA_API_BASE`; open **Inbox** to **Allow** once or **Deny**.
If approval is required and the server cannot be reached, the action is declined. A declined or expired start fails with reason `permission_denied`
without retrying; stopping cancels the wait. The JSON result and progress-line formats are unchanged.

ACP nodes ask before starting unless every tool has been measured to request permission at the selected level. An allowed start is reused within
the same node iteration, model and permission. The time spent waiting for an approval does not count toward the node timeout. A request
that nobody answers expires after the time set in **Settings › Approvals** (24 hours by default).
Full terminal nodes use yolo only in Off. Terminal actions have no tool-level audit coverage; that limitation is recorded at node start.

Claude Code headless runs in Ask for everything and Ask for risky actions register a short-lived tool approval key with the local server and revoke it when
each call ends. The hook accepts only an HTTP loopback server (`127.0.0.1`, `localhost` or `::1`). Missing registration fails
the node with `permission_denied` before it starts. Tool requests appear in **Inbox**; Allow preserves Claude's Plan ceiling.
Missing hook coverage fails with `approval_hook_missing`, without retry or fallback. Detection happens after execution and cannot
undo actions. Off registers no key and attaches no hook. Measured with Claude Code 2.1.296.


Team export includes public Eval and mixed Bundle dependencies when needed, using portable format 5. Import previews return document baselines and package MCP declarations; stale baselines are refused. The independent package format is `.nabla-bundle.zip`. See [Portable format](../PORTABLE_FORMAT.md) for the dependency and conflict rules. Repository reading through MCP does not install packages or start evals.
