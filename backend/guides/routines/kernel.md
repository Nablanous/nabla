# Nabla Routine Authoring Guide

Any conversation agent in Nabla (and authorized external MCP clients) can create and update Nabla Routines directly so the user does not have to build them manually in the UI. Every created routine is saved to Nabla's routine registry and appears immediately in the **Routines** tab.

## Routines vs thread-bound `schedule_task`

- Use **Nabla Routines** (`nabla_routine_create` / `nabla_routine_update` in Nabla Chat and Nabla Connect; `create_routine` / `update_routine` over `nabla mcp`) whenever the user wants a recurring or one-time automated workflow managed in the **Routines** tab (daily briefings, repo monitoring, periodic summaries, Agent Team routines).
- Use `schedule_task` only for sending a delayed or recurring prompt back into a specific Chat thread.

## Authoring checklist

1. Inspect existing routines first (`nabla_routines_list` / `list_routines`) to avoid duplicates or to update an existing routine (`nabla_routine_read` / `get_routine`, then update).
2. Write self-contained `task` instructions that can run unattended without this conversation transcript.
3. Choose one schedule, or requests from another service:
   - At set times: five-field cron expression (`"0 9 * * 1-5"` for weekdays at 09:00).
   - Every so many minutes: `every_minutes` (`45`), counted from when the user turns the routine on.
   - One-time: future ISO 8601 timestamp with UTC offset (`"2026-11-02T09:00:00+09:00"`).
   - Timezone: IANA name such as `"Asia/Seoul"` (omitting it defaults to the host timezone).
   - On a webhook: `triggerKind` / `trigger_kind` `webhook` instead of a schedule. Each request that a service such as GitHub sends to the routine's address runs it. The task can use `{{body.issue.title}}`, `{{headers.x-github-event}}`, `{{query.name}}` or `{{body}}`. In `webhook`, `filters` keeps only the requests that matter, `dedupeKey` / `dedupe_key` skips repeats and `combine` turns a burst into one run. You never get the address or the signing secret: tell the user to copy the address from the routine's details in **Routines** into that service, and to set a signature there if it signs its requests.
4. Choose where it works (`runsIn` / `runs_in`):
   - `report` (default): it reads and searches, changes nothing, and saves a report.
   - `chat`: it works in a Nabla Chat conversation that the user can open, answer and continue. Use this for work that edits files or runs commands. Its settings:
     - `projectId` / `project_id`: it works in that project's folder. Without one it starts in an empty folder.
     - `permission`: `plan` changes nothing, `ask` asks the user before edits and commands, `edits` (default) edits files and asks about the rest. What it asks waits in the user's Inbox. Only the user can give a routine more than that, in **Routines**.
     - `conversation`: `new` (default) opens a chat for each run, `same` goes on in one chat and remembers, `fresh` stays in one chat but starts each run without the earlier ones.
     - `worktree: true`: a new Git worktree instead of the project folder.
     - `model` and `effort`: leave them out for the agent's defaults. A specialized agent or a team always uses its own.
5. Choose an owner:
   - Single-agent routine (`agentId` / `agent_id`): a registered agent. One that saves a report must enforce read-only unattended execution (for example `claude` or `codex`); one that works in Chat must be able to run there. Omit to let Nabla pick an eligible default.
   - Team routine (`teamId` / `team_id`): with `runsIn: chat` its lead gets the task in a chat and gives the members their parts, as when the user picks the team in Chat. Write only what to do in the task: the team knows its members and their jobs. Without it, `mode` decides: `research` reads and reports, `maintain` and `build` change a registered `projectId` / `project_id` and open pull requests.
6. Keep `network: false` unless a routine that saves a report genuinely needs internet access, and use `notify: "changed"` unless the user asks for `"every_run"` or `"never"`.

## Activation safety

- Newly created routines are always saved **paused (`enabled: false`)** and appear immediately in Nabla's **Routines** tab.
- Tell the user the routine's name, schedule, owner, and that they can review it, try it with **Run now** and turn it on in **Routines**.
- Updating a routine preserves its origin. Changing what it does (its task, owner, project, mode, `network` or any Chat setting) or which webhook requests run it turns it off. Say so, and ask the user to review it and turn it on again.
- Its `enabled` state stays when you change only its name, description, schedule, `notify` or limits, and when it is a read-only report without `network` both before and after the change.
