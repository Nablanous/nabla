# Development

This page is for people who run Nabla from its source or work on Nabla itself. If you use the installed app, start with [Getting started](getting-started.md); you need nothing from here.

- [Run from source](#run-from-source)
- [Remote access](#remote-access)
- [Shared address](#shared-address)
- [PostgreSQL index](#postgresql-index)
- [Environment variables](#environment-variables)
- [Set up](#set-up)
- [Tests](#tests)
- [Preview instances](#preview-instances)
- [Local account metadata](#local-account-metadata)
- [Branches, CI and merging](#branches-ci-and-merging)
- [How the code is organized](#how-the-code-is-organized)
- [Session cleanup](#session-cleanup)
- [Model catalog](#model-catalog)
- [Projects API](#projects-api)
- [Import Hermes jobs](#import-hermes-jobs)
- [Desktop shell](#desktop-shell)
- [Repository packages](#repository-packages)
- [Hard-stop approvals](#hard-stop-approvals)

## Run from source

The [installer](getting-started.md) brings everything Nabla itself needs. This part is for a source checkout: a Python server on port **8000**, a web app on port **5173** and the `nabla` command for your terminal.

You need **Python 3.11 or newer**, **Node.js 26.13.1**, **pnpm** (`npm install -g pnpm`) and **Git**. Nabla is developed on Windows 11, and its test suite runs on Windows and Ubuntu.

Chat runs on exactly that version of Node.js. If you use another one for your own work, unpack 26.13.1 into `~/.nabla-toolchain` and keep the name of its folder, such as `node-v26.13.1-win-x64`: Nabla looks there first.

### Install

Install from a clone in editable mode — the server reads its registry from the repository files.

```bash
git clone https://github.com/Nablanous/nabla.git
cd nabla
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .\.venv\Scripts\activate
pip install -e .
npm --prefix frontend ci
pnpm -C runtime install --frozen-lockfile
node runtime/apps/server/scripts/cli.ts build
```

`pip install -e .` also installs the `nabla` command into the virtual environment. The last two commands install what the web app builds with and build the chat engine.

### Run

Start the server and the web app, each in its own terminal (with the virtual environment active):

```bash
python -m backend.serve --port 8000
```

The server starts the chat engine and tells it, and the agents, its own address. One data folder has one server: a second one that finds the folder in use stops.

```bash
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open **http://127.0.0.1:5173** or **http://localhost:5173** on the same PC. The browser signs in automatically with an HttpOnly session cookie; approvals are off by default (track only), and enabled approvals use the browser session without a PIN. Remote access normally opens **Sign in to Nabla**, as does a browser without Fetch Metadata: there is no field to paste a token, so open a link from `nabla token --url --web <address>` (it signs the browser in and clears the token from the address bar) or use **Sign in with Google** once it is set up (see [Shared address](#shared-address)). The explicitly enabled [tailnet option](#remote-access) can skip that prompt. The desktop app signs its own window in automatically.

The server creates `config/api-token` on its first start. `NABLA_API_TOKEN` overrides that file when set and must be valid UTF-8 text with at least 24 characters. Keep clients on the same `NABLA_ROOT` or give them the same environment token. The web app forwards API and WebSocket traffic to port 8000, so you only ever open 5173.

To keep both running in the background on Windows, see [Keep it running on Windows](#keep-it-running-on-windows).

### Keys in a file

**Settings › API keys** keeps keys in the operating system's secure storage (Windows Credential Manager, macOS Keychain or the Secret Service keyring), and that is the place to use. You can also write them by hand into a `.env` file, where they stay as plain text: `.env` in the repository root (or in `NABLA_ROOT` if you set it), which Git ignores, or `%LOCALAPPDATA%\Nabla\data\.env` for the installed app. From a source checkout, copy `.env.example` to `.env` and fill it in:

```text
DEEPSEEK_API_KEY=...
GEMINI_API_KEY=...
OPENAI_API_KEY=...
```

The server reads that file when it starts, so a key you add by hand takes effect after a restart. When the server starts, a key set in your shell environment wins over the same key in `.env`, and `.env` wins over secure storage. **Settings › API keys** marks a key it finds in `.env` as stored in plain text; **Replace key** there moves it to secure storage and removes its lines from `.env`. A key set in your shell stays yours: remove it in your shell.

### Keep it running on Windows

Two scheduled tasks start the server and the web app at logon and restart them within a minute if they stop. No administrator rights are needed:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\register-tasks.ps1
```

The tasks run inside your user session on purpose: the agent CLIs read their logins from your profile, which a Windows service could not see.

After you pull new code, restart both with:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\restart-services.ps1 -DryRun   # preview
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\restart-services.ps1
```

The script refuses (exit code 2) while a run or a terminal is still active, and lists them; `-Force` stops them first. `-Only backend` or `-Only frontend` restarts one side. Stopping the scheduled task alone is not enough — the old server would keep answering on the port.

The web app task serves a built app, which opens much faster than the development server. When the source changed since the last build, the task builds it first (about ten seconds), so run the script above after you update or edit the code; an open tab moves to the new app when you return to it, unless something is open or unsaved there. To see edits as you make them, put `NABLA_FRONTEND_PREVIEW=0` in `.env` and restart: the task then runs the development server.

`unregister-tasks.ps1` removes the tasks again.

### Data of a checkout

From a source checkout, Nabla keeps its data in the repository folder: the model catalog and agent registrations in `registry/`, additional account registrations in `config/agent-accounts/`, your teams in `structures/`, runs and conversations in `runs/`, and the keys and secrets you write by hand in `.env`. Secrets that Nabla saves there for some features, such as the memory embedding key (see [Semantic search](memory.md#semantic-search)) and notification channel URLs, are in the same file. New agent files in `registry/roster/`, persona files in `registry/souls/`, account registrations, teams, runs, conversations and `.env` are ignored by git. Tracked registry files stay tracked: changing the model catalog or probing an already tracked agent can still change them, so commit those changes or set them aside before you pull. Keys in secure storage belong to the data folder at its current path: copying the folder to another computer or another path does not take them along.

Without the PostgreSQL index, Nabla keeps the 100 most recent conversations of its own chat records and deletes older ones; their ids and titles are listed in `runs/chat/pruned.log`. With the index, conversations are not pruned.

Nodes without a work folder, terminals and probes work in a scratch folder that only you, the system and administrators can open: `C:\Users\Public\nabla-exec-<user name>-<number>` on Windows, `/tmp/nabla-exec-<user name>-<number>` on Linux. The installed app uses the same folder under the same Windows account. If it cannot be made private, Nabla uses a new one and says so in the server log.

To update a checkout:

```bash
git pull
pip install -e .
npm --prefix frontend ci
pnpm -C runtime install --frozen-lockfile
node runtime/apps/server/scripts/cli.ts build
```

Then restart the server and the web app (on Windows, `restart-services.ps1` above). A checkout has no uninstaller: remove its logon tasks with `unregister-tasks.ps1`, and break the links in its `.cli-home` as in [Remove your data too](updates-and-data.md#remove-your-data-too) before you delete the folder.

### When a checkout does not work

| Symptom | Fix |
|---|---|
| `nabla` is not recognized | activate the virtual environment, or call `.\.venv\Scripts\nabla` (Windows) or `.venv/bin/nabla` directly |
| "Blocked request" in the browser | add the host name to `NABLA_ALLOWED_HOSTS` for the web app |
| Pages load but saving fails with 403 | add the page's origin to `NABLA_ALLOWED_ORIGINS` for the server |
| **Chat couldn't start** | run the last two commands of [Install](#install) again, and start the server where `node --version` says 26.13.1 |
| The terminal chat says the server is down | start the server; `nabla run` still works without it |
| Changes do not show up after `git pull` | restart the server and the web app |

## Remote access

The installed app reaches your other computers through [Nabla Connect](computers.md), which needs none of this. The setups below are ones you host and secure yourself.

Nabla authenticates API and WebSocket requests with a Bearer token or browser session; `/health` is public. Direct local browsers sign in automatically. Remote browsers normally use a link from `nabla token --url --web <address>` or Google sign-in on **Sign in to Nabla**, unless you explicitly enable the tailnet option below. Keep both servers bound to `127.0.0.1` and prefer a forwarding service that adds proxy headers, such as `tailscale serve`. A headerless TCP forwarder such as `ssh -L` or `socat` can make a remote browser look local and obtain a full automatic session, including enabled approvals. Other programs and OS accounts on the same PC can also imitate local browser headers and obtain a session.

To open the web app from another device, allow its address in two places:

| Variable | Set it for | Example |
|---|---|---|
| `NABLA_ALLOWED_HOSTS` | the web app (Vite rejects unknown hosts with "Blocked request") | `my-pc,my-pc.tailnet.ts.net` |
| `NABLA_ALLOWED_ORIGINS` | the server (writes from other origins get 403) | `http://my-pc:5173,http://my-pc.tailnet.ts.net:5173` |

With only the host set, pages load but every change fails with 403. With the Windows scheduled tasks, put both lines in `.env`: `scripts/windows/serve-frontend.ps1` and `scripts/windows/serve-backend.ps1` read them the same way as `NABLA_TRUST_TAILSCALE` below, and the tracked launchers add no addresses of their own. Open the app by the name you allowed, not by IP address. On a plain `http://` address the browser disables the clipboard, so copy buttons do nothing; serve it over HTTPS (for example `tailscale serve`) if you need them.

These checks stop malicious web pages and DNS rebinding. They are not authentication.

**Never put Tailscale Funnel in front of the web app or the server.** Funnel publishes an HTTPS port to the whole internet, and it turns on per port: every path served on that port becomes public. Personal agents that run in the cloud reach only Nabla's MCP tools, through the separate opt-in gateway `nabla mcp serve-remote` at its one public name behind a reverse proxy, not through Funnel; see **Remote gateway** in the [CLI guide](cli.md).

**Optional: trust your tailnet.** This is off by default. If the tailnet is yours alone and you open Nabla through `tailscale serve`, set `NABLA_TRUST_TAILSCALE=1` for the server to skip the token prompt. Only the exact value `1` enables it. A request qualifies only with a server-observed loopback peer, exactly one non-empty `Tailscale-User-Login`, and exactly one `X-Forwarded-For` containing a single tailnet address. Funnel and foreign proxy/tunnel markers are refused. Valid token or session credentials take precedence; Host and Origin checks still apply. `NABLA_TRUST_TAILSCALE_USERS` is an optional comma-separated list of exact logins; empty or unset accepts any qualifying tailnet login, except while a remote Chat variable (below) is set: then an empty list trusts no tailnet login at all.

For a manual launch, set the option in the server environment or its `.env` and add `--no-proxy-headers`, which needs uvicorn's own command: `python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers`. Set `NABLA_API_BASE=http://127.0.0.1:8000` for it too, because only `backend.serve` and the scheduled tasks tell the server its own address, and without it Chat does not start and an agent turn that needs your approval does not either. When uvicorn trusts the connecting proxy (`FORWARDED_ALLOW_IPS`, CLI default `127.0.0.1,::1`), its normal proxy handling replaces the loopback peer with the forwarded address, so tailnet trust fails closed and logs a warning. With the Windows scheduled tasks, back up `.env`, add or edit `NABLA_TRUST_TAILSCALE=1` in place, then use `restart-services.ps1 -Only backend`. An existing process-environment value takes precedence; otherwise `scripts/windows/serve-backend.ps1` reads the first matching line under `NABLA_ROOT` or the checkout and adds `--no-proxy-headers` only when it is `1`. Do not hard-code the setting in the tracked launcher. A restart refuses while runs or terminals are active (exit code 2).

The flag also makes the server ignore `X-Forwarded-Proto`, so a session cookie set through an HTTPS `tailscale serve` is not marked `Secure`. With approvals **Off (track only)**, tailnet identity has the same access to protected actions as a token. For actions that need a browser session, such as enabled approvals, the web app opens one automatically for a qualifying tailnet browser, the same way a local browser signs in. That session belongs to the tailnet login that opened it and counts only while requests keep arriving through `tailscale serve` as that login: it stops working when tailnet trust is turned off, the login leaves `NABLA_TRUST_TAILSCALE_USERS`, another login uses the browser, or shared mode starts. A browser without Fetch Metadata gets no session, so **Sign in to Nabla** opens when one is required: open a link from `nabla token --url --web <tailnet address>` to create a session, then retry the action. Any local process can imitate the trusted headers, so it can also open such a session, and a headerless TCP forwarder cannot be detected. Keep Vite on `127.0.0.1` and enable this only where you also accept local automatic login.

**Optional: Chat from your other devices.** This is off by default: Chat starts only in a browser on the computer that runs Nabla, and in any other browser the Chat tab says **Chat couldn't start**. Chat runs inside Nabla's own page and reaches the chat engine through the Nabla server, so it needs no second address or port. To use Chat from another of your own devices, first set up the tailnet option above, and open Nabla on that device through `tailscale serve` so that it signs in with a tailnet browser session. Then turn remote Chat on for this computer only, through the environment of the Nabla server (never in a tracked file):

- Set `NABLA_ENGINE_REMOTE_LOGINS` to a comma-separated list of the exact tailnet logins that may use Chat from another device, for example `name@example.com`. `NABLA_ALLOWED_ORIGINS` must already list the web app's own tailnet origin, for example `https://my-pc.my-tailnet.ts.net:8443`. `NABLA_TRUST_TAILSCALE_USERS` must list your logins as well: with that list empty the tailnet option trusts every login on your tailnet, so the server refuses to start while a remote Chat variable is set, and its error names `NABLA_TRUST_TAILSCALE_USERS`. A server that was started some other way, for example without the ASGI lifespan, still trusts no tailnet login in that state.
- Nothing changes for the chat engine, and you map no port for it: the engine stays on `127.0.0.1`, and the Nabla server forwards Chat's requests to it. If you mapped a port to the engine for an earlier version of remote Chat, remove that mapping with `tailscale serve --https=<port> off`, since a `--bg` mapping stays after restarts and reboots. Never point a TCP forward (`tailscale serve --tcp=<port>` or `--tls-terminated-tcp=<port>`) at any engine port: it hands the other device's requests to the engine from `127.0.0.1` with no forwarding header, so the engine takes them for requests made on this computer. Never use Tailscale Funnel for this: Nabla refuses Funnel requests.

A device gets a chat sign-in only when Nabla's tailnet option authenticated its browser session, its login is in the list, and the page is the Nabla web app on its HTTPS tailnet address. An empty login list keeps remote Chat off. When you host Nabla on your tailnet with its own listener and sign in as the owner (see [Shared address](#shared-address)), that owner session can use Chat from other devices too. Each remote sign-in is recorded in the audit log without the login or the address. The desktop app and the office LAN listener below do not offer remote Chat.

### Office LAN pilot

This is an opt-in, hand-started listener for a small office pilot. The computer that runs Nabla serves the built web app over **HTTPS** on **one LAN address, port 5173**; the server (port 8000), PostgreSQL and every MCP endpoint stay on `127.0.0.1`. Nothing starts it for you, and nothing in this repository changes your firewall — that part is yours (below). Do not just point `npm run dev --host` at the LAN: a request that comes through the dev proxy looks like a local one, and a browser on the LAN could obtain a full session.

**In this first step nobody can sign in from the LAN.** A colleague's browser opens the screen, which says *Sign-in from other devices is off on this computer.*, and every API call is refused (`401` or `403`). The machine token, the automatic local session, tailnet identity and the keys that agents and connections use are not credentials on the LAN. Requests that carry proxy or identity headers (`X-Forwarded-*`, `Forwarded`, `X-Real-IP`, `Via`, `Tailscale-*`, `CF-*`, `X-Nabla-*`), an unregistered `Host` or a foreign `Origin` are rejected, not cleaned up; WebSocket handshakes are refused the same way. `/health`, `/docs` and the MCP endpoints are not served on the LAN, and `/api/mcp/…` (the MCP server registry) is not forwarded. Your own use of Nabla on this computer does not change.

| Variable | Set it to |
|---|---|
| `NABLA_LAN_LISTENER` | exactly `1` to turn the pilot on (anything else keeps it off) |
| `NABLA_LAN_BIND` | this computer's LAN IPv4 address, for example `192.168.10.23` (not a name, not `0.0.0.0`, not `127.0.0.1`) |
| `NABLA_LAN_HOSTNAMES` | the names colleagues type, comma-separated, for example `my-pc,my-pc.office.example` |
| `NABLA_LAN_ORIGINS` | `https://<name>:5173` for each of those names (the server also adds them to its allowed origins) |
| `NABLA_LAN_CERT`, `NABLA_LAN_KEY` | the certificate and private key files, for example under `config\lan-tls\` (git-ignored); a relative path starts from your data folder |

Put the six lines in `.env` (a value already in the environment wins). The listener refuses to start without both files, or with a wildcard address.

**Before you start, check the firewall — Windows may already have opened this port for Node.js.** A program rule such as *Node.js JavaScript Runtime* allows any port from any address for that `node.exe`, and a wired adapter is often classified *Public*. Either way the listener is reachable as soon as it starts, with or without the rule below. Run these in an elevated PowerShell and decide yourself; the repository never does it for you.

1. `Get-NetConnectionProfile` — the office adapter must be `Private`. If it is `Public`, stop and change the network profile first.
2. `Get-NetIPAddress -AddressFamily IPv4` — note the LAN address and prefix length (for example `192.168.10.23/24`).
3. `Get-NetFirewallApplicationFilter | Where-Object { $_.Program -like '*node.exe' } | Get-NetFirewallRule | Select-Object DisplayName, Profile, Enabled, Direction, Action` — an enabled inbound *Allow* rule for `node.exe` without a port or address limit lets this listener through on every network it covers. Disable or narrow it (`Disable-NetFirewallRule -DisplayName <name>`) unless you want that.
4. One rule for the pilot: `New-NetFirewallRule -DisplayName "Nabla LAN pilot 5173" -Direction Inbound -Protocol TCP -LocalPort 5173 -Profile Private -RemoteAddress 192.168.10.0/24 -Action Allow` (use the values from step 2). Adding `-Program` limits it to one `node.exe`, which other Node programs share. Do not create rules for ports 8000, 5432 or any MCP port.
5. Certificate: use a local CA, for example `mkcert -install`, then `mkcert -cert-file config\lan-tls\lan.pem -key-file config\lan-tls\lan-key.pem <name> <name>.<office domain> <LAN IP>`. Keep the CA's private key (`rootCA-key.pem`, see `mkcert -CAROOT`) on this computer only; colleagues install just `rootCA.pem` into their own user trust store (`certutil -addstore -user Root rootCA.pem`). Do not commit or share the key files, and do not send HSTS from anything on this name: the same name serves your tailnet dev server over plain `http`.

Then restart the server so it learns the LAN origin, and start the listener:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\restart-services.ps1 -Only backend
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\serve-lan.ps1
```

`serve-lan.ps1` checks the settings (and says why it refuses), builds the app into `frontend\dist` (the same build the desktop app ships), and serves it until you press Ctrl+C; logs go to `logs\lan.*.log`. It only reads the firewall to warn you. The listener sits next to the web app you already use: port 5173 on `127.0.0.1` is unchanged. From a colleague's PC, `https://<name>:5173` should open without a certificate warning, and `Test-NetConnection <name> -Port 8000` and `-Port 5432` should fail.

To end the pilot, press Ctrl+C, remove the firewall rule (`Remove-NetFirewallRule -DisplayName "Nabla LAN pilot 5173"`), delete `NABLA_LAN_LISTENER` from `.env` and restart the server.

## Shared address

Working with someone in **Workspace** needs none of this: a person you invite joins from their own Nabla (see [People](people.md)). This is for an address you host yourself, where colleagues sign in with Google in a browser. The settings are in `.env`, with comments in `.env.example`.

- **Google sign-in on this computer** needs `NABLA_SUPABASE_URL`, `NABLA_SUPABASE_PUBLISHABLE_KEY` and `NABLA_OWNER_EMAIL`. Add each address you sign in from, followed by `/api/auth/callback`, to the Supabase Redirect URLs; for the desktop window, add `http://127.0.0.1:47217/api/auth/callback**`. Never set a Supabase secret or service-role key: Nabla does not read one.
- **Shared mode** (`NABLA_ACCOUNT_LOGIN=google`) lets colleagues sign in from their own devices, through `NABLA_PUBLIC_ORIGIN` or an address in `NABLA_LAN_ORIGINS`. It closes the automatic local sign-in and tailnet identity. Without it, a browser on another device reads *Sign-in from other devices is off on this computer.*
- **Who can sign in**: the owner's account, the people invited under **Settings › Account**, in shared mode also the people invited to an organization, and the addresses in `NABLA_ALLOWED_EMAILS`, which join as Viewers on their first sign-in. Without shared mode, a person invited to an organization joins from their own Nabla. They can sign in here only if Nabla Connect was not ready when you invited them. A sign-in lasts 7 days. Removing a person signs them out at once. Taking an address out of `NABLA_ALLOWED_EMAILS` signs them out after a restart.
- **What a colleague gets.** On another device they get the lobby: who is here, what each role can do, the projects shared with them, the names of the agent teams and team memory. On this computer's own address they get the app, limited to their role. Agents run for an Editor only after the owner turns on **Run agents here** for that person.
- **What the owner gets.** On this computer, the owner's Google account opens the whole app. At a tailnet address you host yourself (`NABLA_LAN_LISTENER=1` with `NABLA_LAN_MODE=tailnet`, behind `tailscale serve`) it opens the whole app too, unless `NABLA_REMOTE_APP` is set to something other than `owner`; then the owner gets the lobby. Through the office LAN listener the owner always gets the lobby. That sign-in has the owner's full access, so keep the address on a private network that only you control. It ends when you sign out there, rotate the token with `nabla token --rotate` or change `NABLA_OWNER_EMAIL`.
- **Invite links** at the shared address work once and end after 1 or 7 days. Nabla can email them through your own SMTP account (**Invitation email** in **Settings › Account**), or you copy them yourself.
- **To stop**, remove `NABLA_ACCOUNT_LOGIN` from `.env`, restart the server and press **Stop sharing** in **Settings › Account**. It removes everyone you invited, revokes open links and signs everybody out, you included.

Organizations and members are part of the official build; the open-source build leaves them out. The server decides what a plan allows: Free includes one invited member seat. An owner with a license file installs it with `python -m backend.tenancy_license install <file>` from the Nabla folder (`status` shows the plan, `remove` goes back to Free). A license is checked on this computer without an internet connection and keeps working for 14 days after it ends. If more colleagues are active than the plan includes, members and organizations close until the owner removes someone or renews; the owner keeps the whole app and nothing is deleted. `GET /api/plan` returns the plan for the owner.

## PostgreSQL index

Files are the source of truth for runs and chat sessions. When `NABLA_DATABASE_URL` is set, Nabla mirrors them into PostgreSQL, so run lists, usage and statistics come from SQL instead of directory scans, and the chat archive is no longer capped. If the database is unreachable, Nabla falls back to files (see `db` in `GET /health`), and the index can be rebuilt from files at any time.

[Memory](memory.md) is different: its database rows are the source of truth, using a local SQLite file by default or the configured PostgreSQL database. Memory works without installing PostgreSQL. `nabla db sync` does not rebuild or clear memory, and changing backends does not move existing entries.

On Windows, this installs a user-scope PostgreSQL 17 with a logon task named "Nabla Postgres", without administrator rights:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\install-postgres.ps1 -SuperPasswordFile <file> -Sha256 <hash of the zip>
```

Create a role and a database (for example `nabla` / `nabla`) and add the URL to `.env`. This index copies your prompts and answers into its tables, so it is meant for a database you run yourself: a hosted Supabase database is refused here (`GET /health` says so). The hosted design stores metadata only.

```text
NABLA_DATABASE_URL=postgresql+psycopg://nabla:<password>@127.0.0.1:5432/nabla
```

| Command | What it does |
|---|---|
| `nabla db upgrade` | apply the schema |
| `nabla db sync` | index the existing files |
| `nabla db status` | connection, schema revision and row counts |

The server also runs `upgrade` and `sync` when it starts.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `NABLA_ROOT` | the repository | data root: registry, teams and runs |
| `NABLA_DATABASE_URL` | empty (file-based index; SQLite memory) | optional PostgreSQL index and memory backend |
| `NABLA_MEMORY_EMBEDDINGS_PROVIDER`, `NABLA_MEMORY_EMBEDDINGS_MODEL`, `NABLA_MEMORY_EMBEDDINGS_BASE_URL`, `NABLA_MEMORY_EMBEDDINGS_API_KEY_ENV` | off (`NABLA_MEMORY_EMBEDDINGS_PROVIDER` is `none`: keyword search only) | semantic search in memory; a choice saved in **Settings › Memory › Search by meaning** overrides the provider, model and address, but `NABLA_MEMORY_EMBEDDINGS_API_KEY_ENV`, when set, still names the variable that holds the key, so leave it unset to use a key saved there (see [Semantic search](memory.md#semantic-search)). Today only Ollama and an OpenAI-compatible server on this computer are called; any other OpenAI-compatible endpoint stays paused by the daily spend cap (see [Advanced tiers and budgets](memory.md#advanced-tiers-and-budgets)) |
| `NABLA_MEMORY_SHARED_SCOPES` | on | `0` turns team memory off for the whole install. Team memory is part of Pro, so without it there is nothing to turn off (see [Team memory](memory.md#team-memory)) |
| `NABLA_LOAD_GATE` | on | `off` stops Nabla from refusing new runs and terminals while this computer is too busy. Use it only if the load reading is wrong on your machine |
| `NABLA_ALLOWED_HOSTS` | loopback only | extra host names (web app and server) |
| `NABLA_ALLOWED_ORIGINS` | `localhost:5173`, `127.0.0.1:5173` | extra browser origins (server) |
| `NABLA_TRUST_TAILSCALE` | off | `1` accepts `tailscale serve` identity headers from loopback instead of the token (see Remote access) |
| `NABLA_TRUST_TAILSCALE_USERS` | empty (any tailnet login) | comma-separated logins that tailnet trust accepts; must not be empty while a remote Chat variable is set (the server refuses to start, and an empty list then trusts no login) |
| `NABLA_ENGINE_REMOTE_WEB_ORIGIN` | empty | no longer used: Chat on your other devices goes through the Nabla server's own address. While it is set, `NABLA_TRUST_TAILSCALE_USERS` must not be empty, as for any remote Chat variable |
| `NABLA_ENGINE_REMOTE_LOGINS` | empty (off) | comma-separated exact tailnet logins that may open Chat from another device; empty keeps it off |
| `NABLA_LAN_LISTENER`, `NABLA_LAN_BIND`, `NABLA_LAN_HOSTNAMES`, `NABLA_LAN_ORIGINS`, `NABLA_LAN_CERT`, `NABLA_LAN_KEY` | off | the opt-in office LAN listener (see Office LAN pilot) |
| `NABLA_REMOTE_APP` | empty (the whole app) | what the owner's Google sign-in opens at a tailnet address you host yourself: empty or exactly `owner` opens the whole app, any other value, such as `off`, opens the lobby (see [Shared address](#shared-address)) |
| `NABLA_API_URL` | `http://127.0.0.1:8000` | the server the `nabla` chat talks to |
| `NABLA_WEB_URL` | `http://localhost:5173` | what `/web` in the chat opens |
| `NABLA_NO_MOTION` | unset | `1` keeps the terminal logo still |
| `NABLA_MOCK` | unset | `1` replaces every agent with a mock (no tokens spent) |
| `NABLA_DEV_ORIGINS` | on | `0` drops the default `localhost:5173` and `127.0.0.1:5173` origins (the desktop app sets it) |
| `NABLA_USAGE_POLL` | unset (the setting decides) | overrides the `usage_poll` setting, which is on by default (**Settings › Maintenance** in the desktop app): `0`, `false`, `off` or `no` stops the 60-second vendor usage check, any other value keeps it on. Test and development builds of the desktop app set `0` |
| `NABLA_SOURCES_REFRESH` | unset (the setting decides) | overrides the `refresh_sources_daily` setting, which is on by default (**Settings › Maintenance** in the desktop app): `0`, `false`, `off` or `no` stops the daily background refresh of public model lists, benchmark datasets and the table Nabla suggests models from, any other value keeps it on. When it is set, the desktop app locks that box and says *Set by NABLA_SOURCES_REFRESH for this build* |
| `NABLA_PATH_REFRESH` | unset | `1` makes the server re-read `PATH` when it starts, whenever it looks for agent CLIs, Node and Git, and before it opens a shell terminal (the desktop app sets it). On Windows it reads the saved `PATH` (system, then user); on macOS it asks your login shell, for at most five seconds |
| `OPENROUTER_API_KEY` | unset | the OpenRouter key for agents on the OpenRouter API; memory embeddings can name it too, but an embedding endpoint that is not on this computer, OpenRouter included, stays paused by the daily spend cap (see [Advanced tiers and budgets](memory.md#advanced-tiers-and-budgets)). Usually saved in **Settings › API keys** instead (see [Keys in a file](#keys-in-a-file)) |
| `AA_API_KEY` | unset | the Artificial Analysis key for the model metrics Del compares and for reference prices . Usually saved in **Settings › API keys** instead (see [Keys in a file](#keys-in-a-file)) |

## Set up

Install Nabla from source as above, then add the development tools:

```bash
pip install -r requirements-dev.txt
```

The chat engine (the Chat tab and the engine thread API) works on Windows, Linux and macOS. Before Nabla sends the engine a secret, it checks that the process on the other end of the loopback connection belongs to your OS account, and it can only do that check on those three systems (decisions D648 and D832, `backend/loopback_peer.py`). On any other system every such call is refused: the Chat tab shows `engine_unverified` (502) and the thread API answers 503, in every mode, including a development engine you started yourself. The rest of Nabla runs as usual.

For [Project worktrees](cli.md#project-worktrees), install dependencies inside each new checkout. Create its own Python virtual environment and install `requirements-dev.txt` there; for the web app and the chat engine, run the last three commands of [Install](#install). Worktree creation does not link or copy the main checkout's `.venv` or `node_modules`. The project's registered setup commands can perform this preparation automatically for new writable worktrees.

## Tests

```bash
python -m pytest -q                       # the whole suite in one process — mocked, no network, no database
python -m pytest -q -n 8 -m "not serial"  # the same suite on eight pytest-xdist workers (what CI runs first)
python -m pytest -q -m serial             # then the few tests that cannot share the machine with parallel workers
npm --prefix frontend run build           # the web app must build
```

The web app builds with the chat engine web app's toolchain (decision D685): Vite+ core, `@vitejs/plugin-react`, React and Tailwind at the versions `runtime/apps/web` locks, which `tests/governance/test_frontend_runtime_toolchain_parity.py` keeps equal. The same test keeps the `engines.node` range of `frontend/package.json`, `^20.19.0 || ^22.18.0 || >=24.11.0`, equal to the Vite+ core's. That is the narrowest range among the build tools, and they do not support a Node.js release outside it, such as 22.17, 23 or 24.10. `vite` is an npm alias of `@voidzero-dev/vite-plus-core` and has no `vite` executable, so use the app's scripts (`npm run dev`, `npm run build`, `npm run preview`) rather than `npx vite`, which downloads a different Vite. `frontend/vite.config.js` takes the engine web's build settings from `runtime/apps/web/vite/nablaNative.ts`. The Chat tab is the engine web running inside the web app's own page (decision D685, Milestone 3), so the web app's build compiles the engine web's sources and needs the packages of `runtime/`; for the web app alone, `pnpm -C runtime install --filter @nabla-engine/web... --frozen-lockfile` is enough. pnpm uses the version that `packageManager` in `runtime/package.json` pins. Without the packages the build fails, and the development server's Chat tab says Chat couldn't start. A frontend build also regenerates the engine web's route tree if its routes changed. CI, the desktop build (`desktop/scripts/stage-app.mjs`) and `scripts/export_oss.py verify --full` install the same packages with `--ignore-scripts`, because the bundle needs no native builds.

CI runs the second and third commands, so a new test is parallel by default: use `tmp_path`, port 0 and a temporary data root, and never a fixed port, a file in the repository or your home folder, or anything else on the machine that another worker could touch at the same time. The few tests that cannot are listed with their reason in `_SERIAL_TESTS` in `tests/conftest.py` and carry the `serial` marker. The PostgreSQL job and the Node governance step stay single-process. If you run `-m db` with `NABLA_TEST_DATABASE_URL` and `-n`, each worker uses its own database (for example `nabla_gw0_test`); run `-m "db and not serial"` that way and then `-m "db and serial"` in one process, because the `serial` marker alone does not keep xdist from scheduling those tests in parallel.

The Python suite is hermetic: it does not read `.env`, cannot reach non-loopback hosts, and seals every check that would depend on what is installed on your machine. Tests that need PostgreSQL carry the `db` marker and use their own database (`nabla_test` or a temporary SQLite file), never the real one.

A pull request that adds a screen action or changes a connection also updates the declarative action ledger in `backend/action_parity.py`. Implemented references go in `rest_routes` and `mcp_tools`; references that do not exist yet go in `planned_rest_routes` and `planned_mcp_tools`, with `planned='WPxx'` naming the work package that adds them. The pull request that implements a reference moves it to the active fields and removes `planned` when nothing planned is left. A row that is partly planned is still checked for its active references.

A governance test compares the ledger with the registered routes (methods and paths, WebSockets included) and with the MCP tools registered for each capability and connection kind. A person-only exception carries `human_only=True` and a non-empty `reason`. A copy of the ledger with one tool name removed from an active row must fail the same check. The test checks that registrations match; it does not run the actions or verify access permissions.

Browser tests (Playwright, in `frontend/tests/`) need a running server and web app. Set `NABLA_API_TOKEN` or point `NABLA_ROOT` at that server's data root; lookup falls back to the checkout's `config/api-token`. Global setup logs in and writes temporary `storageState`; the suite uses that cookie for WebSockets and browser-context API requests. Node fetch helpers still use Bearer tokens. Approvals are off by default; approval specs explicitly enable the policy and use the browser session to Allow once. PIN setup and elevation are removed. Teardown signs out and deletes the temporary credentials. `auth-gate.spec.js` explicitly removes both credentials to test automatic local login, and rejects bootstrap in the token-gate fallback test. With an automatic local session, browser-context API writes must supply the UI's `Origin`; page fetch supplies it automatically.

Run the suite with:

```bash
cd frontend
npx playwright install chromium      # once
npx playwright test
```

Specs that press **Run** must run against a **mock** instance with `--workers=1` (see [Preview instances](#preview-instances)). `build-from-empty.spec.js` is the end-to-end check of Agent Teams without templates: on a mock instance (`NABLA_MOCK_E2E=1`, which makes the setup refuse the resident ports 8000 and 5173) it creates a team in the UI, adds three agent nodes, connects them by dragging handles, deletes an edge, saves, reloads and reopens the team, runs it and checks each node's result and the final output in **Runs**. With `NABLA_E2E_REAL=1` the same spec runs once against real agents (headless, a cheap model and effort per node, structural checks only); it calls real models and never runs in CI. The design-chat specs need a fake `DEEPSEEK_API_KEY` in the server's environment, and `roster-trust` needs the instance's `NABLA_ROOT` in the Playwright environment too. `first-run.spec.js` runs only against an instance on a fresh data root with `NABLA_E2E_EMPTY_ROOT=1` (see [Empty data root](#empty-data-root-first-run)); everywhere else it is skipped.

With `NABLA_MOCK_E2E=1`, setup requires an isolated data root and explicit URLs away from the resident ports, sets the mock approval policy to **None** for ordinary Run tests, and records the welcome as finished. A data root with no runs or conversations answers that the welcome should open, and in a spec that fakes an empty roster it would cover the screen under test. Approval specs use their own policy and restore the previous policy after each test, and the welcome specs fake their own record. The first-run suite keeps the product's original defaults.

The app registers the agents it finds on this PC when it opens, which in a spec means one `POST /api/registry/roster/adopt-all` per page load. A real call scans the machine for a few seconds even on the mock backend, and when many fast specs load the app in a row those scans pile up and slow the next spec's first registry read past Playwright's 5-second assertion window. A spec that fakes the roster should fake that call too, with `stubAdoptAll(page)` from `frontend/tests/adoptAll.js`; the specs that test registration itself (`auto-register`, `first-run`, `roster-trust`, `agents-setup-band`) set up their own response.

## Preview instances

`GET /health` includes `commit`, the short Git commit captured when the app was created. It is `null` when Git or checkout metadata at the code root is unavailable, including a packaged app placed inside another checkout. Compare it with the checkout HEAD when checking whether a running backend needs restarting; a later checkout change does not update the running app's identity.

### Claude status line integration

`scripts/claude_usage_statusline.py` is an optional helper for an existing Claude Code status line script. Pass the same stdin JSON to its `forward(data)` function, inside a `try`/`except` so a stopped Nabla server does not affect your status line. Keep the original script's output. Nabla does not change your Claude settings automatically.

The helper sends only `used_percentage` and `resets_at` from recognized quota windows to authenticated `POST /api/usage/claude-rate-limits` on a loopback HTTP server. Set `NABLA_API_URL` for a preview and `NABLA_ROOT` to that instance's data root. The default URL is `http://127.0.0.1:8000`. It reads that root's API token and binds the feed to the default Claude credential using a hash; it does not transmit the Claude token, prompt, transcript path or working directory. A fresh feed lasts two minutes and overlays only the official `five_hour` and `seven_day` windows. OAuth refreshes through its normal cache even while the feed is fresh, restoring model-scoped windows after a restart. It keeps the last OAuth model-scoped windows with their original observation times; stale scoped values do not become fresh routing evidence. The helper does not accept `seven_day_fable`. A credential-file rewrite invalidates the feed and previous scoped windows, and the next OAuth lookup bypasses the ordinary cache lifetime to recover current windows. Retry-After and recovery pacing still apply, including while the feed is fresh or after it stops.

For a Python status line wrapper, after loading stdin into `data`, use:

```python
try:
    import importlib.util
    spec = importlib.util.spec_from_file_location("nabla_usage", "/path/to/nabla/scripts/claude_usage_statusline.py")
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    helper.forward(data)
except Exception:
    pass
```

Replace the path with your checkout's path. The helper prints nothing; your script still renders the status line. The official field contract is in [Claude Code's status line documentation](https://code.claude.com/docs/en/statusline).

### Starting a preview

A preview runs a second copy of Nabla from another checkout or worktree, on its own ports and data root, without touching the instance you use every day. On Windows, run each command in its own terminal:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\preview.ps1 -Component backend
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\preview.ps1 -Component frontend
```

This serves **http://localhost:5175** with its API on **8002**. A local browser signs in automatically because the preview adds its UI origin to the backend's allowlist. The printed access-token file is still used by API clients; `nabla token --url --web http://localhost:5175` with `NABLA_ROOT` set to that preview's data root remains available for the token fallback. Cookies are named by data root, so different preview, resident and desktop roots coexist even on the same hostname. The preview uses its own checkout as the data root and reuses the main checkout's Python environment when needed.

For a **mock** instance, pick matching ports on both sides and add `-Mock` to the backend:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\preview.ps1 -Component backend -ApiPort 8003 -WebPort 5176 -Mock
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\preview.ps1 -Component frontend -ApiPort 8003 -WebPort 5176
```

The mock backend copies the registry and teams into a fresh temporary data root, so test runs never enter a real history, and mock agents spend no tokens. It also keeps the operating system's secure storage closed (agent identities and app credentials show as unavailable), so a test run leaves nothing in Windows Credential Manager; add `-RealKeyring` only for a run that needs real secure storage and cleans up after itself. For Playwright against it, set `NABLA_ROOT` to the printed mock data root (or share `NABLA_API_TOKEN` with the server), then set `NABLA_BASE_URL=http://127.0.0.1:5176`, `NABLA_API_URL=http://127.0.0.1:8003` and `NABLA_MOCK_E2E=1`. Give every parallel instance its own data root and ports.

### Empty data root (first run)

`frontend/tests/first-run.spec.js` replays the desktop app's first start: the app opens, registers this PC's agent CLIs once and opens the welcome, whose list shows a row for each agent it registered and for Hermes when Hermes is installed. **Done** must be remembered by the server. A first test fakes a PC with nothing to find and leaves without a choice, which must record nothing. The spec blocks the requests behind **Sign in**, **Install** and the **Connect** of Hermes, which would change this PC's CLIs and Hermes settings, and fails if one is sent. It needs a server started the way the desktop app starts it, on a data root filled from a seed and used once. `preview.ps1 -Mock` does not fit: it copies the checkout's tracked roster and settings, so agents are already registered, and starts the server without a seed. `frontend/tests/first-run-window.spec.js` checks the same welcome against a faked server and runs with the other specs; set `NABLA_FIRST_RUN_SHOTS` to a folder to save its screens there in light and dark.

Use three PowerShell terminals, all in the checkout with its virtual environment active: one for steps 1, 2 and 5 (the server), one for the web app and one for Playwright. Use ports of your own (8004 and 5177 below); the spec's setup refuses the resident ports 5173 and 8000.

1. **Bake a seed.** It is built from the committed `HEAD`, not from your working files, so commit first.

   ```powershell
   $run = Join-Path $env:TEMP ('nabla-first-run-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
   python scripts/build_seed.py --out "$run\seed"
   ```

2. **Start the server**, in the same terminal, on a data root that does not exist yet, outside the checkout:

   ```powershell
   (Get-ChildItem Env:) | Where-Object { $_.Name -like 'NABLA_*' -or $_.Name -like '*_API_KEY' } |
     ForEach-Object { Remove-Item -LiteralPath "Env:$($_.Name)" }
   $env:NABLA_ROOT = "$run\root"
   $env:NABLA_SEED_DIR = "$run\seed"
   $env:NABLA_CLI_HOME = "$run\root\.cli-home"
   $env:NABLA_MOCK = '1'
   $env:NABLA_USAGE_POLL = '0'
   $env:NABLA_ALLOWED_ORIGINS = 'http://localhost:5177,http://127.0.0.1:5177'
   python -X utf8 -B -m backend.serve --port 8004 --nabla-names 'NABLA_ROOT,NABLA_SEED_DIR,NABLA_CLI_HOME,NABLA_MOCK,NABLA_USAGE_POLL'
   ```

   The `Get-ChildItem Env:` line drops every inherited `NABLA_*` variable (the desktop app does the same) and every API key, so the server starts with no keys and with no `NABLA_DATABASE_URL` that would point this root at your real index database. `--nabla-names` keeps the variables you set from reaching the CLIs and terminals this server starts. Do not run pytest in this terminal; the suite does not clear `NABLA_ROOT` or `NABLA_MOCK`.

3. **Start the web app** in the second terminal, on the matching ports:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\preview.ps1 -Component frontend -ApiPort 8004 -WebPort 5177
   ```

4. **Run the spec** in the third terminal, from `frontend`:

   ```powershell
   $env:NABLA_ROOT = '<the server data root from step 2>'
   $env:NABLA_E2E_EMPTY_ROOT = '1'
   $env:NABLA_BASE_URL = 'http://127.0.0.1:5177'
   $env:NABLA_API_URL = 'http://127.0.0.1:8004'
   npx playwright test first-run.spec.js
   ```

   With `NABLA_E2E_EMPTY_ROOT=1`, Playwright runs only this file, and its setup checks first that both URLs avoid the resident ports, that the server filled its data root from a seed (`root_state` in `/health`), and that the roster is empty through the API and through the web app.

5. **Throw the root away.** The second test registers this PC's agents, so the first test cannot pass on the same root again; the next run needs a new one. Stop the web app and the server (Ctrl+C), then, in the server's terminal, break the links inside the folder before you delete it. `.cli-home` can hold links to the credentials in your home folder, and a recursive delete that follows them deletes the real files:

   ```powershell
   function Remove-Links([string]$dir) {
     foreach ($item in ([IO.DirectoryInfo]$dir).GetFileSystemInfos()) {
       if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
         if ($item -is [IO.DirectoryInfo]) { [IO.Directory]::Delete($item.FullName, $false) } else { [IO.File]::Delete($item.FullName) }
       } elseif ($item -is [IO.DirectoryInfo]) { Remove-Links $item.FullName }
     }
   }
   Remove-Links $run                            # removes only the links, never what they point to
   Remove-Item -LiteralPath $run -Recurse -Force
   ```

## Local account metadata

Executable Claude Code, Codex and Kimi accounts are registered under **Agent Hub › Providers**, with **Add account** at the end of the provider's **Accounts**, or with **Add account with a custom folder…** in the **⋯** beside it (REST: `POST /api/agent-catalog/{harness_id}/accounts` with `id`, `label`, `config_dir` and optional `existing`, or `{"auto": true}` to let the server choose all three). **Rename…** on an account's line changes the name it has everywhere (REST: `PUT /api/agent-catalog/accounts/{agent_id}/name` with `name`): it needs a signed-in browser session and leaves the ID, the folder and the sign-in as they are. The feature lives in `backend/accounts/` and `frontend/src/features/accounts/`. Each local manifest in `config/agent-accounts/` holds the account label, native configuration directory and credential-file reference, with its own roster ID and `harness_mode: "inherit"`. A missing `config_dir` inside the user's home folder (when its parent folder exists) is created as an empty folder and removed if saving the manifest fails; a missing folder outside the home folder is refused until created. A new account requires a new or empty folder; a non-empty folder is refused with a suggested alternative. To register a folder already signed in, choose **Use an existing folder that is already signed in** (`existing: true`); that folder must exist. Duplicate folders name the registration that holds them, and duplicate account labels for the same CLI are refused. To move an account to another folder that is already signed in, use **Change folder** (REST: `PUT /api/agent-catalog/accounts/{agent_id}/config_dir` with `config_dir` and `existing: true`): it needs a signed-in browser session whatever the approval policy is (an API token or a tailnet identity gets a 403, because an agent can read the token file), rewrites only that manifest's folder fields (`account.config_dir`, `account.credentials_ref`, `engine.env` and `auth.auth_file`), never reads, copies or moves credentials, never touches the old folder, uses the same path validation as registering (which also refuses a network drive, or a link that leads to a network share. It walks the path from the root down and looks at a folder only after every folder above it is known to be local, so nothing below a link to a network share is touched), refuses a folder another registration already uses, and clears that account's cached usage. Existing single registrations are read through a compatible account view without rewriting their files or changing saved node/session references. These local manifests are not part of the tracked registry or release seed.

Inherited headless and terminal launches receive the selected directory in `CLAUDE_CONFIG_DIR` or `CODEX_HOME`. Isolated headless launches keep the existing isolation flags and use a separate sanitized home per source account and node. Probes use the same source account. Nabla does not mutate its process environment to switch accounts. Usage merges execution registrations with existing display-only accounts by source path, and agent rows reference the selected account's quota. Codex adapter quota pushes are also associated with the source directory.

Sign in with **Login** on the agent's card in **Agent Hub** (or the **Signed in** line of its detail) (which opens the vendor CLI's login in a small terminal window inside Nabla with `CLAUDE_CONFIG_DIR` or `CODEX_HOME` set) or run the vendor's normal login flow in the chosen directory yourself. For example, in PowerShell, set `$env:CLAUDE_CONFIG_DIR = 'C:/Users/you/.claude-work'` and run `claude auth login` (check it with `claude auth status`); for Codex set `$env:CODEX_HOME = 'C:/Users/you/.codex-work'` and run `codex login`. Nabla's credential reference is a path, never a credential value. Configuration-directory mechanisms are documented by [Claude Code](https://code.claude.com/docs/en/env-vars) and [Codex](https://learn.chatgpt.com/docs/config-file/config-advanced).

Add additional Claude, Codex and Kimi sign-ins through **Agent Hub › Providers › Advanced › Usage accounts**. On Windows, a WSL Kimi account can use `\\wsl.localhost\Ubuntu\home\you\.kimi-code\credentials\kimi-code.json`. It gets its own quota card; the default Kimi quota continues to use the runtime's native sign-in. `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `KIMI_CODE_HOME` select the native profile used by both isolated execution and usage.

For email display from another local profile, the git-ignored `config/usage_sources.json` supports `gemini`, `antigravity`, `cursor` and `grok`. Each value is an absolute local file path. For example, `gemini` can point at `\\wsl.localhost\Ubuntu\home\you\.gemini\google_accounts.json`. These overrides affect display metadata only. Remote SMB paths and WSL path traversal are rejected. Credential paths never appear in usage or account-settings responses; do not put machine-specific paths or emails in tracked settings or manifests.

The older Cursor CLI (`cursor-agent`, now Grok Build) runs until its user switches. Its probe uses `--model auto --print --mode ask --trust` in a temporary workspace. This avoids the workspace-trust prompt and keeps the probe read-only; a quota-exhausted model selected in Cursor's own settings does not become the probe's implicit model. Saved headless execution also uses `--model auto --print --trust`, so Cursor automatically trusts each selected workspace; `--mode ask` is limited to the probe. Cursor's permission levels remain unenforced by Nabla. On Windows, Nabla recognizes the measured official `.cmd` and PowerShell loader and invokes its bundled Node directly, preserving multiline prompts and child-process arguments. If the loader changes, a multiline probe fails instead of registering an invocation that would later alter the prompt. Streaming and resume remain unmeasured by the one-call probe.

## Branches, CI and merging

Submit changes through a pull request to `main`. Authors do not merge their own work or push directly to `main`:

1. Branch from `main`: `git checkout -b <area>/<short-name> origin/main`.
2. Run the tests above until they are green.
3. Push the branch and open a pull request (a draft is fine). The `ci` workflow runs on GitHub-hosted runners for every pull request into `main`, every push to `main` and on demand: the secret scans with a pinned gitleaks (the pull request's commits and the whole tree), the import-boundary check, the Python suite on four workers followed by the `serial` tests, and the web app build. A Windows run of the suite is switched on by a repository variable. Before pushing a move or rename, run `python scripts/check_static_imports.py`: it uses only the standard library and resolves every `backend` import, test-helper import, string patch target and relative frontend import against the tracked files, so a stale import fails on your machine instead of in CI.
4. Pull requests are not merged on GitHub. A maintainer reviews the pull request; an accepted change is brought into the maintainers' development repository with its authorship and sign-off, and the next sync publishes it and closes the pull request (see `CONTRIBUTING.md`).
5. The `ci` run on `main` after the sync is the verdict for the published tree.

**Commit subjects are short English phrases** (under about 60 characters, no decision numbers); put the detail and the reasoning in the body, in Korean if you like. GitHub shows the latest subject next to every folder and file, so the subject is what visitors read.

After merging server or web-app changes, restart the running services (`scripts/windows/restart-services.ps1`, see [Keep it running on Windows](#keep-it-running-on-windows)).

## How the code is organized

| Path | What |
|---|---|
| `backend/` | FastAPI server (`main.py`), the `nabla` CLI (`cli.py`) and the terminal chat (`tui/`) |
| `backend/executor/` | the team runner, sessions, agent adapters and context assembly |
| `backend/schema/` | team and agent validation |
| `backend/mcp/` | MCP server connections for nodes |
| `frontend/` | React web app (Vite, Tailwind, React Flow) and its Playwright tests |
| `registry/` | registered agents (`roster/`), the model catalog, harnesses, node skills and role prompts |
| `structures/` | the teams you save (ignored by Git); Nabla ships none |
| `migrations/` | Alembic migrations for the optional PostgreSQL index |
| `scripts/` | Windows service scripts, brand asset generator, git hooks and harness export |
| `tests/` | `engine`, `model`, `surface` and `governance` test packages |
| `runs/` | local run records (ignored by Git) |

A team is JSON with `meta`, `graph` and `policy`. A run goes **validate → resolve agents and flatten blocks → TeamRunner → run records**; the runner interprets graph primitives — parallel work, conditional handoffs, bounded or open loops, human gates, function nodes — and never branches on a team's name or shape. Nabla ships no teams: users build them in Studio (from Agent Hub), and tests build theirs in code (`tests/_teams.py`) or read the graph-only fixtures in `tests/fixtures/graphs/`, which are test data and never shipped. Run records are never migrated or rewritten, which is why older names survive in code: a team is a `structure` and a nested team an `org`. Records from older versions may also hold a pattern block (`kind: "method"`); this version refuses such a node when saving or running a team and never expands it, while old runs, already flattened, still open.

Server runs pass through `RunManager.start` and the `ExecHost` interface (`backend/exec_host.py`), implemented by `LocalExecHost` (`backend/local_exec_host.py`). The host starts the same `TeamRunner`; CLI runs still create it in their own process. The contract covers capabilities, start, stop, input and resize, using the existing `RunHandle` for events, completion and results. `RunBundle` holds serializable run inputs; `LocalRunBindings` keeps local paths, resume records, vendor session keys and callbacks out of that format. Scope, skill and memory transfer fields are not populated yet. This local interface adds no remote host registration or transport, and does not change run behavior.

## Session cleanup

Nabla never closes a terminal that is working or being watched, and sets no limit on how many terminals can be open. Work that finished is closed by whoever owned it. The only cleanup setting is `session_cleanup: {"finished_grace_s": 30}`. Read it with `GET /api/settings` and change it with a partial `session_cleanup` object in `PUT /api/settings`. It accepts an integer from 0 to 600; 0 schedules eligible finished run terminals for immediate cleanup. A rejected partial update returns 400 and writes nothing. `idle_ttl_s`, `max_sessions`, `unattended_ttl_s` and `NABLA_TERMINAL_IDLE_TTL` are gone; values saved by an older version are ignored.

Run terminals close when their node finishes, after that grace, or when the run ends for a node that may run again. A supervisor or spawning leader can close its own workers earlier by listing them in `release` in its answer. A connection closes its own terminals with `terminal_close`. An agent terminal that a person or a handoff opened, including a handoff a run asked for, closes once it has finished and nobody is watching it. Nobody has watched it for the grace above (counted from its start if no window ever attached), and the agent is not mid-turn. Its screen has also been still for that long, or its turn-end hook (Stop or notify) has just arrived; the hook closes it at once and a sweep every 60 seconds catches the rest. That covers a browser that went away while the agent was idle and agents without turn hooks. A page reloaded within the grace attaches again. An agent without a turn hook that draws nothing for the whole grace while nobody watches counts as finished. Your own shells stay until you close them or quit the app. Sign-in terminals keep their separate cleanup rules, because a sign-in nobody is watching has no use.

`GET /api/system/load` measures memory, CPU and NVIDIA GPUs and returns `state` (`normal`, `warning`, `critical` or `unknown`), `can_start` (how many more agents fit), `limited_by` and Nabla's own running work. A field that could not be measured is `null`, which does not mean it is free. `cpu.low_priority_percent` is the part of the CPU used by programs that run below normal priority. It does not count as busy, because they give way to other work. GPUs other than NVIDIA are not measured. Orchestrating agents use this to decide how many agents to run at once, and the server enforces it: while `can_start` is 0, new runs and new terminals are refused with HTTP 429. The answer says what is short, how much is left and how much an agent needs ("This computer has 0.9 GB of memory free, and an agent needs 1.3 GB."). The needed memory is 0.6 GB for one agent on top of 8% of this computer's memory (at most 2 GB), which stays free for your own apps. Each further agent counts as 1 GB. A run that is only a swarm is not refused: it measures this computer itself, starts with the agents that fit and waits when there is no memory for even one. The server reads a sampler that measures memory and CPU every 2 seconds and averages CPU over the last 10 seconds, so a short spike does not refuse work, and an unmeasured computer is never refused. An NVIDIA card is asked only when something reads the load, so an idle app never wakes it. Sign-in and setup windows, and the terminals of a run that already started, are not refused. There is no fixed limit on runs or terminals per connection; `NABLA_LOAD_GATE=off` turns the refusal off.

Closing a live terminal ends its whole process tree. When an agent CLI ends on its own, closing its session ends the console programs it left behind, such as MCP servers and the real CLI behind a launcher script, and keeps any window it opened. Terminals running your own shell and setup windows leave what is still running alone: it was started by you.

The existing `_terminal_reaper` runs every 60 seconds in this order: `reap_dead` → `reap_login` → `reap_orphans`. A session with a `run_id` whose run is no longer active is marked as an orphan on the first tick and closed on a later tick after the grace period. If the run is active again, its orphan marker is cleared. There is one periodic cleanup loop.

`GET /api/terminals` returns `stats` alongside the terminal list. `sessions`, `alive`, `owners.run`, `owners.person`, `buffer_chars` and `subscribers` describe current resources. `closed` counts closures by reason, including `finished`, `orphan`, `exited`, `run_end` and `stopped`; manual closes use `closed`. `since` is the start of these counters, which reset when the server restarts. Sign-in terminals and their closure counts follow the terminal list's local UI access rule. Statistics contain no command arguments or working folder paths.

## Model catalog

`registry/model-catalog.json` is the single source of truth for which harness runs which model on which provider endpoint: the reasoning effort levels that actually work, thinking support, context window, price per 1M tokens (input, cached input, output), whether a combination is billed per token and whether it is meant for unattended automation. Every combination carries source URLs and a verified date. A value that could not be confirmed from an official source keeps its previous value and is listed under `unverified`, so a reader can tell a measured fact from a carried-over one.

Edit this one file when a vendor ships, renames or retires a model. `registry/models.json` keeps only commands, interfaces and row defaults; the variant lists, effort levels and prices on its rows are filled in from the catalog when it is read (`storage.list_models`), and a field written on a row itself wins over the catalog. `backend/model_catalog.py` loads, validates and projects the file. A broken built-in file leaves an empty catalog and a logged problem instead of stopping the server. Permission enforcement is not stored in the catalog: it is derived from the adapters, so the two cannot disagree.

Endpoints added in the app (**Agent Hub › Create agent › Provider endpoint**, or `POST /api/registry/model-catalog/endpoints`) are stored in `config/model-endpoints.json` in the data folder. They hold the address and the name of the environment variable for the key, never the key itself.

Cost is tokens times the catalog price of the exact combination, for every harness and endpoint. The cost a harness reports about itself is never used as a cost (it is kept in the run record as `reported_cost_usd` for diagnosis), and a combination without a price, or a call that returned no input/output token counts, shows an unknown cost. `tests/governance/test_no_hardcoded_model_lists.py` fails when a model name is written into backend or frontend code instead of the catalog.

## Projects API

These HTTP routes are what **Workspace** and its **Create project** window use (see [Workspace](workspace.md)). A Project identifies a local repository and stores its settings in this data folder. Adding one does not run setup commands, start an agent, or create a worktree.

| Route | Result |
|---|---|
| `GET /api/projects` | Registered projects; `?include_hidden=true` includes hidden entries. |
| `POST /api/projects` | Validates a source request and returns an asynchronous job with HTTP 202. |
| `GET /api/projects/jobs/{job_id}` | Current job snapshot. |
| `DELETE /api/projects/jobs/{job_id}` | Requests cancellation and returns the resulting job. A completed registration is retained. |
| `GET /api/projects/sources` | Availability and a reason for each source, plus GitHub creation availability and its browser-session requirement. `git_ready` is false when Git isn't installed, and `location` is the folder new projects go to when nothing else was chosen. |
| `GET /api/projects/github/repositories?q=&owner=` | Repositories visible to the local GitHub CLI, filtered by optional text and owner. |
| `GET /api/projects/{project_id}` | One registered project. |
| `PATCH /api/projects/{project_id}` | Merges editable settings; project identity and clone records cannot be replaced. |
| `GET /api/projects/pictures` | The small picture of each project: `{project_id: {image, chosen}}`. `chosen` is false for an icon found in the project's folder; a project without a picture is left out. |
| `PUT /api/projects/{project_id}/picture` | Sets the project's picture, `{picture: {image}}` with a PNG, JPEG or WebP data URL up to 128 KB, or takes it back with `{picture: null}`. |
| `GET /api/projects/session-counts` | For each visible project, the Chat sessions in its folders that are working or waiting, their total and the last activity. `state` is `off` when Chat is not set up on this computer. |
| `GET /api/projects/{project_id}/sessions` | The Chat sessions of the project's folders as rows without message text (`rows` and `archived`), with `state` `ok`, `off` or `unreachable`. |
| `GET /api/projects/{project_id}/room?after=&wait_ms=` | What the project's room shows: its sessions with the first lines of their last answers, and `cursor`. Send the cursor back as `after` with `wait_ms` (up to 25000) and the answer waits until something changes, or returns `unchanged: true`. |
| `GET /api/projects/{project_id}/sessions/{thread_id}` | One session row with its last five turns, newest first, and the number of requests waiting. |
| `POST /api/projects/{project_id}/sessions` | Starts a Chat session in the project's folder: `{agent, where: "root" or "worktree", text?, requestKey}`. |
| `POST /api/projects/{project_id}/sessions/{thread_id}/stop` | Stops the session's running turn and holds its queue: `{requestKey}`. |
| `POST /api/projects/{project_id}/sessions/{thread_id}/archive` | Archives (`archived: true`, stopping a running session first) or restores it: `{archived, requestKey}`. |
| `POST /api/projects/{project_id}/sessions/{thread_id}/messages` | Adds the owner's message to the session's queue: `{text, requestKey}`. |
| `GET /api/projects/{project_id}/overview` · `/activity` | The project's numbers (sessions, open tasks, last activity and seven days of use), and its record for **Activity**, newest first. |
| `POST /api/projects/{project_id}/open-folder` | Opens the project's main checkout in the file manager of the computer that runs Nabla; requests from other devices are refused. |
| `GET /api/project-managers` | The projects a personal agent manages, each with its goal, how often the agent checks and reports, its last check and the next report. |
| `GET` · `DELETE /api/projects/{project_id}/manager` | The personal agent that manages the project, or `null`. `DELETE` takes the project back; its threads and reports stay. |
| `POST /api/projects/{project_id}/manager/notes` | Leaves a message the managing agent reads at its next check: `{text}`, up to 2,000 characters. |

Every add request needs `source` and an absolute local `path`:

| `source` | Additional input and behavior |
|---|---|
| `local` | Registers an existing main checkout. A non-Git folder requires explicit `initialize: true`; this creates a Git repository and an initial empty commit while preserving existing files. |
| `github` | Requires `repository` in `owner/name` form and clones it to `path`. Discovery uses the existing local `gh` sign-in. |
| `url` | Requires `url` and clones an existing remote to `path`. Local folder remotes are also supported. |
| `new` | Creates a local Git repository with an initial empty commit. `default_branch` selects its branch; otherwise it starts on `main`. Optional `create_github: true` and `repository: "owner/name"` create and push a GitHub repository through the existing local `gh` sign-in. Visibility defaults to `private`; an explicit `visibility: "public"` makes it public. |

Optional `name`, `default_branch` and `github_status` values configure the registered project. A project's `brief` (up to 2,000 characters) is **About** in its **Project settings**, shown beside its name; it is only for people and never reaches an agent. `settings` accepts editable Project settings, including `worktree_root`, `fetch`, `setup`, `setup_on`, `limits`, `hidden`, `pull_requests`, `autonomy` and `worktree_include`. Setup entries are stored without execution. An explicit `github_status: false` disables GitHub status detection for that add request; omitted settings preserve an existing project's values.

For example, send this body to `POST /api/projects`, then poll the returned `job_id` through the job route:

```json
{"source":"new","path":"C:/Projects/example","name":"Example","default_branch":"main","github_status":false}
```

Jobs report `status` (`queued`, `running`, `completed`, `failed` or `cancelled`), `stage`, progress from 0 to 100, and `project`, `error` and `cleanup` fields. The stages are `queued`, `cloning`, `initializing`, `creating_github`, `registering` and the corresponding terminal state. Progress is an estimate. The manager keeps a bounded in-memory job history for this app instance, so jobs are not resumable across a server restart and old job IDs can return 404. A failed or cancelled job removes only a destination it created and can still verify as its own; an existing folder is preserved, and `cleanup` explains whether partial files need manual removal. Once GitHub creation or final registration starts, cancellation waits for the result. `external_repository` records the repository, visibility and `created` or `unknown` state after a GitHub creation attempt. Nabla never automatically deletes a remote repository; if creation fails or times out, check GitHub before retrying.

Clone and new destinations must be new or empty directories. Linked worktrees, network/UNC and WSL paths, and symlinks or junctions in the destination path are refused. Repository URLs cannot contain embedded credentials, query strings, fragments or command options; unsupported transports and remote helpers are refused. Clone and initialization commands run without interactive prompts, hooks or setup execution and ignore global and system Git configuration. Discovery uses the existing CLI sign-in without opening a sign-in flow or changing credentials. If `gh` is missing, signed out or cannot list repositories, discovery returns `available: false` with a reason instead of creating a project.

Project routes are available only on the local host through its token or browser session; account sessions cannot access them. Project registration and settings updates use Nabla's existing human-approval boundary: when the approval policy is Off, a token or browser session can make ordinary changes; with approvals enabled, a browser session is required. Setting or clearing `setup` or `worktree_root` always requires a browser session, both in an add request's `settings` and in a settings update. `create_github: true` also always requires a browser session, including when the approval policy is Off. Tokens, connection keys and tailnet identity cannot authorize these session-only writes. The local GitHub CLI must already be signed in; Nabla adds no login or credential-storage flow. Bot external approval requests, a bot Project capability and MCP project-add tools are planned separately.

## Import Hermes jobs

The steps for a person are in [Routines](routines.md#bring-jobs-from-hermes). This section is what the import reads, checks and refuses.

Open **Agent Hub › ⋯ › Import from Hermes…**, then **Detect Hermes** and **Preview import**. The screen is titled **Import from Hermes** and shows three steps (*Find Hermes*, *Choose jobs*, *Import*) with the current one marked; the longer explanations sit in ⓘ tips beside the title, the limits, **Create disabled** and **Import selected in shadow mode**. Detection reads the default Hermes home and its `profiles/` directories on Windows (`%LOCALAPPDATA%/hermes` and `~/.hermes`) or macOS/Linux (`~/.hermes`). On Windows it also inspects only running WSL distributions; it never starts a stopped distribution. Native detection uses PATH. WSL first checks `~/.local/bin/hermes`, `~/.hermes/hermes-agent/venv/bin/hermes` and `/usr/local/bin/hermes`, then its Linux PATH; `/mnt/` paths and Windows executables are rejected. Distributions without Python 3 are skipped. A failed WSL inspection leaves native profiles available. `NABLA_HERMES_ROOT` selects a custom native home and disables automatic WSL discovery.

The preview lists every job, its original delivery platform, schedule, limits and any conflict. Delivery addresses and chat IDs are omitted. Names of models/providers, skills, memory switches and gateway liveness are inventory only; credentials are never copied. Set an IANA **Schedule timezone** for profiles without a configured timezone. Review it before importing. `can't import` includes a reason: scripts, no-agent jobs, chained context, monitors, cron-specific skills/session attachments, unsupported settings, finite recurring repeats and interval schedules cannot be faithfully replayed with `chat -q`. Explicit cron platform settings also block import. Supported schedules are five-field cron and future one-time reminders. There is no silent partial import of a selected job.

Choose **Run as profile** for each source profile before previewing. It defaults to the source profile. Other choices must be detected on the same host and, for WSL, in the same distribution. Both source and run homes must have a parent directory named `profiles`; a named profile at `profiles/default` is valid. Hermes roots are rejected because Hermes can redirect their `HERMES_HOME` to the active personal profile, including for original cron control. The same path check also guards execution and original control of existing bindings. Detection returns `can_run` for the selector. The preview shows the run profile's explicitly configured memory booleans, including `memory_enabled` and `auxiliary.background_review.enabled`, without expanding values or reading credentials. Missing switches remain unknown and display **not set (unknown)**. Memory warnings refer to the run profile.

When you select a different run profile, missing model/provider overrides are fixed first from the source job's safe `model_snapshot` and `provider_snapshot`, then from safe model/provider names in the source profile configuration. The preview shows the effective names and **pinned from the source snapshot** or **pinned from the source profile configuration**; import saves these as the Routine's `-m` and `--provider` settings without changing Hermes. Both axes must resolve to explicit names; otherwise the job shows `can't import`. It never silently falls back to the other profile's defaults. With the same profile, unpinned drift guards still block import: pin both axes in Hermes first. Switching profiles does not bypass any other `can't import` reason.

Edit per-job limits, **Rebuild preview**, select jobs individually, then **Import selected in shadow mode**. No jobs are selected automatically, including after rebuilding a preview. **Create disabled** is checked by default: even an enabled original creates a disabled Routine, which you can enable when ready. Uncheck it explicitly to preserve each original cron's enabled state; paused originals still create disabled Routines. Changing the run profile, timezone or limits requires a new preview. A preview expires after 15 minutes, and import checks the source job and source/run profile settings again, including memory switches and names used for pinning. Each selected run profile becomes one registered agent and each selected ready source job becomes a Routine. Using that agent in Chat also uses the run profile. Import leaves all original cron settings unchanged.

| Limit | What it enforces |
|---|---|
| Daily runs | Starts per Routine in its schedule timezone; default 48. Persisted before launch, including failed attempts. Capacity skips (`busy`) consume no daily allowance and keep the due occurrence for retry. |
| Max runtime (seconds) | Wall-clock limit for the Hermes child process; default 300. Cleanup guarantees differ by OS, as described below. |
| Nabla calls per run | Existing TeamRunner `_charge` budget for CLI invocations; default 1. Values above 1 can repeat the entire task after invalid report output. |
| Steps per run | Hermes `--max-turns` iteration limit; default 20. This is not a total API-call, token or cost limit. |

Nabla invokes `hermes chat -q <prompt> --max-turns <N> --quiet --source tool -t <allowlist>` with the selected `HERMES_HOME`. It does not use `-z`, `--yolo` or `--accept-hooks`, and removes their inherited override environment variables. The profile's approval policies remain in force; a profile that explicitly permits unattended actions still permits them. Nabla's plan instructions are not a filesystem sandbox. `chat -q` has no equivalent of the oneshot usage-file contract here: token/cost usage, including timeouts, is **unknown**, never measured zero.

If a timed-out Hermes process produced no answer but wrote to stderr, the failed run shows its redacted stderr tail (up to 2,000 characters). Partial answers remain unchanged, and the node and call still have `timeout` status. Quiet Hermes may write provider retries only to the run profile's `logs/agent.log` and `logs/errors.log`; no captured stderr does not establish that it was waiting for input. Check those profile logs before increasing the runtime limit.

**Execution context differs from Hermes cron.** Shadow Routines repeat the task with the selected run profile's credentials and allowed tools. The explicit toolset allowlist includes `web`, `vision`, `image_gen`, `terminal`, `file`, `skills`, `browser`, `tts`, `todo`, `session_search` and `code_execution`; `cronjob`, `messaging`, `clarify`, `memory`, delegation, aggregate toolsets and custom MCP sets are excluded. Jobs explicitly requesting excluded sets show `can't import`; allowed per-job sets are preserved. This list follows Hermes v0.20.2 and needs review when Hermes changes its toolsets. Excluding delegation prevents a separate subagent iteration budget. `--source tool` keeps sessions out of the ordinary CLI session list, but does not promise to eliminate title calls or session persistence.

Unlike cron, `chat -q` can still inject and update profile memory and start background memory/skill reviews outside the visible iteration cap. Removing the memory tool does not disable these mechanisms. Nabla does not add `--ignore-rules`, which would also discard SOUL.md and context files. Use a dedicated worker profile for unattended jobs; the preview warns about this remaining limitation. Terminal/file/code tools still have the profile's access, including possible cron-file or external-service writes, so the allowlist is not a sandbox or an absolute guarantee against model-initiated changes to originals. The server's explicit pause/rollback gate covers the Nabla transition actions.

Imported routines use the existing run engine and appear in **Runs**. The **Imported Routines** panel shows next/last execution, reports and **Logs** (a plain *When / What happened* list; the raw event names and reason codes are in a collapsed **Technical details**), including skipped overlaps, missed schedules, daily-cap skips and suppressed unchanged reports. The agent is asked for `{report: {title, body, links}, state}`; invalid output fails the run. State is limited to 16 KB. Reports stay in Nabla; the scheduler does not invoke Hermes's delivery pipeline or send messages to the original chat. To hear about results elsewhere, turn on **Alerts** on the Routine card; see [Settings](settings.md#notifications).

The backend wakes for each scheduled time while it is running. Same-Routine executions do not overlap, including across processes. Unexpected errors are logged by exception type and do not stop other Routines or the next tick. After downtime, only the latest missed occurrence runs by default; a one-time reminder fires once. Cron uses IANA local time: nonexistent DST minutes do not fire, and a repeated local minute may fire twice. Closing Nabla stops its scheduler and active child runs; this slice does not install a tray/sign-in service.

Windows native runs use a Job Object to terminate descendants. Native POSIX and WSL runs receive SIGTERM, with 1.5 seconds for Hermes's handler (`HERMES_SIGTERM_GRACE=1.5`) to clean up tool sessions, then SIGKILL for the process group. Children that start a new session and survive Hermes's handler remain outside that guarantee. WSL enforces its timeout inside Linux and has an additional bounded cleanup allowance for the Windows wrapper. Keep the distribution running until cleanup finishes.

**Pause original cron** becomes available only after at least one successful Nabla run. It is a separate explicit action through `hermes cron pause` in the source profile, regardless of the run profile; a changed source job blocks it. An original that was already paused stays under its existing ownership, so Nabla cannot claim or resume that pause. **Rollback · resume original** resumes only an original paused by this import and disables its Nabla Routine. Shadow mode can run both copies until you choose to pause the original, so the original may still deliver its own messages. Existing imports keep using their original single profile for both purposes; reading them does not rewrite their bindings.

**Delete Routine** is available only when the Routine is disabled, has no active run, and Nabla does not own a pause of its original cron. Disable it and wait for any run to finish; if needed, resume the original first. Choose **Delete Routine**, then confirm **Delete** or choose **Keep**. Deletion takes the run lock and removes the definition first, then the binding and state; a partial failure remains readable and can be retried. A disabled definition with a missing binding can also be removed. It keeps the registered agent, run records and audit history, and records the deletion. Event logs move to `events.deleted-<time>-<suffix>.json` and remain readable through the events endpoint after deletion. Reimporting the same source starts empty Logs and a fresh success ledger; archived logs stay on disk. It never deletes Hermes jobs or profiles.

The REST API uses Nabla's token, browser-session or explicitly enabled tailnet authentication. Writes that confirm import, enable a Routine, run it, switch the original or delete a Routine use `require_human`: with approvals Off, tokens, sessions and qualifying tailnet identities are accepted; with approvals enabled they require a browser session. **Sign in to Nabla** (**Continue on this computer**) lets a tailnet browser create that session and retry.

| Method | Endpoint |
|---|---|
| GET | `/api/hermes-import/detect` |
| POST | `/api/hermes-import/preview` (`profile_ids`, per-Routine `limits`, optional `timezone`, `run_profiles` mapping source profile IDs to run profile IDs) |
| POST | `/api/hermes-import/import` (`preview_id`, selected `job_ids` from preview, optional boolean `create_disabled`, default `true`) |
| GET | `/api/hermes-import/status` |
| GET | `/api/automations/routines/{id}/events` |
| GET | `/api/automations/routines/{id}/webhook` (address, state and requests; browser session only) |
| GET | `/api/automations/routines/{id}/webhook/requests/{request_id}` (browser session only) |
| POST | `/api/automations/routines/{id}/webhook/address` (a new address; browser session only) |
| PUT | `/api/automations/routines/{id}/enabled` (`enabled`) |
| POST | `/api/automations/routines/{id}/run` |
| POST | `/api/automations/routines/{id}/original` (`action: pause` or `resume`) |
| DELETE | `/api/automations/routines/{id}` |

For MCP, explicitly enable `can.hermes_import` on a **local** connection using the existing connections API. The existing `nabla mcp --connection ID` server then exposes `detect_hermes`, `preview_hermes_import`, `import_hermes` and `hermes_import_status`. Personal/report-only and service connections cannot enable this capability. These tools use the same REST endpoints and policy boundaries; no separate MCP call CLI is introduced.

## Desktop shell

The installable app (Windows x64 for now) is an Electron shell in `desktop/`. It starts a bundled Python with the backend, waits for the backend to answer `/health` with the instance id it gave it, and opens the window on `http://127.0.0.1:<port>/`, served by the backend itself. Its shape is decision D145.

```bash
cd desktop
npm install                                   # once
npm --prefix ../frontend run build            # the dev run serves frontend/dist
node scripts/stage-app.mjs                    # bakes the app layer and the seed the dev run starts from
npm start                                     # dev run: the repo's .venv, data in %LOCALAPPDATA%\Nabla Dev\data, port 47220
node scripts/build.mjs --flavor test --version 0.0.1401 --engine-local ../runtime   # a test installer in desktop/release/test
node scripts/local-feed.mjs --dir <folder> [--rate <KB/s>]    # serve an update feed on http://127.0.0.1:47219/ (--rate serves slowly, so a download shows progress)
node scripts/engine-smoke.mjs --home <empty scratch folder>   # run desktop/release/test in place on a scratch profile and check the chat engine
node scripts/update-smoke.mjs --home <empty scratch folder> --build   # build 0.3.0 and 0.3.1 and update one to the other on a scratch profile, installing nothing
```

- Builds use **HEAD**. The backend, the web app and the Python lock come from the commit (`git archive`, `git show`), never from your working files, because the repository root is also a live data root with `.env` and credential copies in it. The shell itself is packed from `desktop/` as it is on disk, so the build refuses to run while anything under `desktop/` is uncommitted (ignored files included). Commit before you build.
- electron-builder reads `desktop/electron-builder.cjs` on its own, so even a bare `npx electron-builder` gets the test identity and the staging check. Use `build.mjs` anyway: it stages the layers, checks that they reached the package unchanged and runs the hygiene scan. It ends by opening the finished installer the way the installer itself does and comparing every file with `win-unpacked`.
- The app package inside the installer is ours, not electron-builder's (decision D875, `desktop/scripts/app-archive.cjs`): similar files are compressed together in blocks, and what changes with every version has blocks of its own, because an update downloads a block from its first change to its end. Files the computer can make itself are left out: the two `code.pack` files and the compressed screens (`.br`). The installer makes them with `backend/install_finish.py`; if that is interrupted, `resources\finish.json` stays and the shell finishes the work on the next start. Packing takes about five minutes.
- Test installers also carry the chat engine (decision D659, D685 M2) in `resources\engine`: its own Node runtime and server. The Chat web app is built into the screen bundle instead (decision D685 M3). Release builds bake the monorepo `runtime/` commit pinned in `desktop/engine.json`, while local test builds use `node scripts/build.mjs --flavor test --engine-local ../runtime`, which derives the effective engine pin from the local checkout's Git `HEAD` and `runtime/apps/server/package.json` version. The build stages the engine after the Python runtime with `stage-engine.mjs`, which reuses the staged layer while its bake key is unchanged, so only the first build on a machine, or the first after the effective pin or recipe moves, needs a bake (standalone engine forks whose pinned commit lives in that fork still work via `--engine-fork <path or clone URL>` and `stage-engine.mjs --clone` using `desktop/engine.json`'s `repository` field, the only place that name is written). The app layer's third-party notices then include a Chat engine part. After packing, the build checks every engine file against the layer's manifest, so an update that keeps the pin skips the engine in the differential download. Release installers carry the engine only when its gate opens (decision D665, `engineGate` in `desktop/scripts/builder-config.cjs`; `node scripts/engine-gate.mjs` prints the answer): the public engine repository must be chosen (no `repository_status` line in `desktop/engine.json`) and every engine package in `desktop/notice-texts/manifest.json` must carry the owner's recorded decision instead of `open`. While the gate is closed, a release builds without the engine, as before. When it opens, `guard` exports `<commit>:runtime` into a verified archive (`scripts/release.py runtime-source`), the `engine` job of `release.yml` bakes the layer in an isolated `RUNNER_TEMP` directory (Node 26 and the pnpm version `runtime/package.json` pins) with `stage-engine.mjs --archive` and the out-of-band `RUNTIME_ARCHIVE_SHA256` digest, and the candidate job packs it after the same manifest and hygiene checks; the strict notice check still refuses any engine package without a decision. The installed backend starts the engine and keeps it running (managed mode): the engine's home is `%LOCALAPPDATA%\Nabla Test\engine`, beside the data folder, and its port starts at 47222 and moves up in steps of 10 when that port is taken, like the backend's. A dev run (`npm start`) does the same with the layer the last build staged in `desktop/staging/engine`, port 47223 and `%LOCALAPPDATA%\Nabla Dev\engine`, and starts no engine when nothing is staged. Closing the window or installing an update stops the engine together with the backend, without asking, even while it is answering. The engine never updates itself: each app version ships one engine build.
- Every installer built on a developer machine uses the **test identity**: `Nabla Test`, installed under `%LOCALAPPDATA%\Programs\test-nabla`, data in `%LOCALAPPDATA%\Nabla Test\data`, port 47218 and the local feed. It can never replace or touch a real installation. The release identity (`Nabla`, app id `io.github.nablanous.nabla`) is built only by the release workflow on a CI runner; `build.mjs --flavor release` refuses anywhere else, and so does `release-smoke.mjs`.
- `--version 1.2.3` (or `--version=1.2.3`) stamps a version into the staged copy only, so you can build N and N+1 from one commit to try an update. Use a low test band such as `0.0.14xx`. Unknown options are refused.
- The bundled Python is isolated by `python312._pth`: it ignores `PYTHONPATH`, `PYTHONHOME`, the registry and your user site-packages. The build checks this and fails otherwise.
- The installer carries a seed built by `scripts/build_seed.py` from the same commit: the model catalog without your own entries, the harness catalog's curated fields (no probe results, no command overrides) and the benchmark alias table. It carries no teams: no `structures/` folder at all, and the build fails if a file would land there. The build also fails if the seed would carry anything personal: a name from `desktop/release-hygiene.json` (inside JSON strings too), an absolute path, something that looks like a key or token, or an e-mail address. It is baked into a temporary folder and moved into place only when every check passes; the staging writes `.nabla-app.json` only after its own scan, the before-pack hook re-checks the seed against its manifest, and an installer that fails the post-pack scan is deleted.
- An update merges the new seed into an existing data folder: the templates an earlier version installed are copied to `backups\<old version>\` and removed, except one a saved team nests, which is kept as a saved team. A rebuild with the same version is not merged, so test the empty Agent Teams view on a fresh data root or a raised version.
- `--seed-overlay <folder>` adds documents (`registry/<kind>/*.md`: skills, rubrics, souls, role files) for a test N+1 and drops the seed paths listed in its `.remove` (each must be in the seed). The overlay changes the data seed only, and an overlay that holds a `structures/` folder fails the build, because the seed ships no teams.
- The shell trusts the chat engine layer only through the package identity: the build writes the sha256 of the staged layer manifest into `nablaDesktop.engineLayer.manifestSha256` (null for an identity without the engine), `before-pack.cjs` and `build.mjs` check it against the layer they pack, and the backend checks the manifest bytes against it, and every layer file and the Node it runs against the manifest, before it runs Node for the first time (decision D659). An identity without the engine does not start one even if an engine folder appears in its install folder. A dev run has no such anchor and trusts the staged manifest as it is.
- The dev run fills a new `Nabla Dev` data folder from the seed the last staging baked (`desktop/staging/app/seed`); without one it starts empty. A dev folder is merged again only when the version in `pyproject.toml` goes up, so restaging alone does not change an existing one.
- The installed backend writes `backend.log`, the chat engine's output goes to `engine.log` and the shell writes `desktop.log` in `<data root>\logs`; filling and updating the data folder is logged in `bootstrap.log` there. To remove a test install, use its uninstaller, then delete what it leaves as in [Remove your data too](updates-and-data.md#remove-your-data-too), with the test identity's names: `%LOCALAPPDATA%\Nabla Test`, `%APPDATA%\Nabla Test` and `%LOCALAPPDATA%\test-nabla-updater`. Break the links inside `.cli-home` first (non-recursively), because they point at real credentials in your home folder. `%LOCALAPPDATA%\Nabla Test\engine` is the chat engine's home: its threads, attachments and settings, and in `engine\worktrees` any git worktrees it made, which can hold work nobody committed. The uninstaller leaves it, and neither the app nor its backend ever deletes it.
- The shell starts the backend with `python -m backend.serve` (decision D146), a developer entry point the residents and the CLI do not use. It takes a lock on the data root (a second `backend.serve` on the same root exits with code 4; the residents' plain uvicorn takes no lock), refuses a data folder that a newer version has used (code 5; the shell asks the user to update), binds its port before importing the app (code 3 if the port is taken), and shuts down gracefully when its standard input closes, so closing the window leaves running runs `stopped` and resumable. Every non-zero exit except a usage error comes with a `NABLA_SERVE_EXIT {...}` line on stderr, which the shell reads to clean up a backend an earlier shell left behind or to move to a fallback port (fixed port + 10, 20, …, remembered in the shell's user data).
- Closing the window asks first when runs are in progress, terminals are open or chat engine turns are running (**Stop and quit** / **Cancel**). The shell counts the engine's turns with `GET /api/engine/threads?active=1`, which asks the engine, in one batch of at most 50, about the threads Nabla started that can have a turn running (the ones the watcher last saw running, the ones the cost gate admitted a turn for in the current engine process, and the ones that got a step in the last ten minutes); if one of the three counts does not answer it says so and asks (**Quit anyway** / **Cancel**) instead of treating the gap as idle. Conversations started directly in the Chat tab have no Nabla record and the engine contract has no way to ask about them, so the backend reports how many of them the cost gate admitted a turn for (`unchecked`) and the shell says so, and why, and asks. Until the engine can report the running turns of all its threads (a fork follow-up of decision D659), a session in which Chat was used asks once at every quit or update, even when those conversations have finished. After you choose, it counts again after it stops the runs you confirmed, right before it discards the unsaved work you chose to discard and quits, and asks once more with the new list if something started in the meantime; if you cancel then, nothing is discarded. A second launch brings the open window to the front; a second launch while the confirmed runs stop restarts Nabla after the quit, unless the quit is withdrawn because new work started.
- On a test installer, `NABLA_DESKTOP_TEST_MOCK=1` in the environment starts the backend in mock mode (`NABLA_DESKTOP_TEST_MOCK_DELAY` seconds per node, default 20) — the release build ignores it, even if someone places a test switch file in its install folder. The choice is saved as `test-mock.json` in the shell's user data (`%APPDATA%\Nabla Test`), so the version the updater starts after an install stays in mock mode; `NABLA_DESKTOP_TEST_MOCK=0` clears it.
- Updates (decision D148): the shell checks the feed baked into the installer (`app-update.yml`) at start, every four hours and on window focus or resume (at most every 15 minutes), and downloads and installs only when asked. The logic is the pure `desktop/src/update-core.js`; `updater.js` connects it to electron-updater and the window, and `preload.js` gives the page `window.nabla.desktop`. The page confirms an install with the ids of the runs, terminals and chat engine turns (`<thread id>#<run id>`) it showed and the number of chat conversations it said it could not check, and the shell holds the install if it counts anything else, or cancels it if it cannot count; it counts once at the start and again right before it discards unsaved work you chose to discard and takes the step that cannot be undone, so a held install discards nothing. A check is given up after 90 seconds and a download that makes no progress for 90 seconds is cancelled, because electron-updater's own time limit does not apply to Electron's network requests. The shell records the version it hands to the installer in `update-pending.json` and reports on the next start if it did not install. The web app draws the update UI only when the bridge exists, so `frontend/tests/desktop-update.spec.js` plants a fake one.
- The update card's **Update and restart** (decision D489; the card opens from the **Update available** item on the rail) sends one request with no arguments, `updater:updateAndRestart`. The shell then downloads and, when the download finishes, tries to install as a person who has seen nothing (`installAfterDownload` in `update-core.js` is the only way a finished download leads to an install), so any run or terminal started in the app holds the install: the state gets `held` with the counts, the card turns into **Review and restart**, and only a list the person confirmed in the update window stops anything. The state carries two more fields for this, `restart` (the request is pending) and `held`; `desktop/test/update-flow.test.mjs` runs the real `updater.js` on a fake electron to check the whole chain.
- Unsaved work (decision D492): screens say what would be lost through `useDirtyGuard` (`frontend/src/lib/useDirtyGuard.js`, the registry is `dirtyState.js`) and `lib/unloadGuard.js` is the only place that attaches `beforeunload` (only while something is unsaved). In the desktop shell the window also answers the shell's questions through `window.nabla.desktop.unsaved.respond`: `unsaved:request` carries an id and a kind (`query`, `save` or `discard`) and the answer comes back over `unsaved:answer`, past the same top-level-document check as the updater. The shell (`desktop/src/unsaved.js`, with the pure `unsaved-core.js`) asks before closing the window, quitting, reloading and installing an update, shows **Save**, **Discard** and **Cancel** (Save only when every item can be saved), and asks before it stops running work. An update asks after the held check and before anything stops; cancelling only postpones it. The shell always handles `will-prevent-unload`, because without a handler Electron cancels a blocked close or install silently. A window that does not answer within three seconds does not hold up quitting, but an update is not installed. To protect a new form, call `useDirtyGuard({ label, dirty, save, discard })` and add the file to the list in `tests/governance/test_unsaved_work_guard.py`; leave `save` out when saving needs a person's answer. The tests are `desktop/test/unsaved-*.test.mjs`, `main-unsaved-flow.test.mjs` (the real `main.js` on a fake Electron), `chat-draft.test.mjs` and `frontend/tests/unsaved-work-guard.spec.js` (a fake bridge plays the shell). `node desktop/scripts/unsaved-check.mjs` runs the real preload and guard in hidden windows of a real Electron (it needs the Electron binary, so CI does not run it): run it after changing `desktop/src/unsaved.js` or the preload.
- `scripts/engine-smoke.mjs` checks the chat engine of a test build without installing it (decision D659). It runs `desktop/release/test/win-unpacked` (or `--app <folder>`) in place on a scratch profile: `--home <empty folder>` holds the user profile, local and roaming app data and temp folder it starts the app with, and the test-only `NABLA_DESKTOP_TEST_ROOT` moves the shell's user data, the data folder, the web-tab profile and the engine home under it. The backend runs in mock mode with the keyring sealed, and no model is called. Over three launches it checks that the backend starts the engine, that Chat signs in to the engine's page rather than its pairing screen, that only the app's two origins may frame that page, that the engine follows the theme, may write to the clipboard but not read it or show notifications, and cannot open its own address in a web tab, that the backend restarts a killed engine on the same port, that closing the window leaves no process behind, that a second launch keeps the ports and the engine home, and that **Turn the chat engine back on** brings the engine back after its connection was turned off. It also checks every process's command line and ports against your real folders and the ports it must never touch, scans the logs for tokens and keys, and writes a JSON report (`<home>.report.json` unless you pass `--report`). Native agent CLIs find your profile through Windows' known folders, not `USERPROFILE`, so it also points `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `GH_CONFIG_DIR` and the `XDG_*` folders into the scratch profile and checks that no agent in the scratch engine is signed in; do the same for any scratch run of the app. It refuses to start while a Nabla or Nabla Test app is running or ports 47218 and 47219 are taken, and it overwrites your clipboard with a marker.
- `scripts/update-smoke.mjs` drives a real update of the test identity, and by default it installs nothing. It lays test N's `win-unpacked` into a scratch profile (`--home <empty folder>`) where the installer would put it, fills the updater's cache the way the installer leaves it, starts N with Playwright's Electron support in mock mode, opens the rail's **Update available** item (nothing may download before the card's button is pressed) and presses **Update and restart** (the smoke serves the feed at 12 MB/s, otherwise the download ends in a second). The real updater checks the local feed, downloads the difference, verifies it and runs the two-step install (backend stopped, chat engine gone); only its last step, starting the installer, is caught. The smoke then replaces the files as the installer would (up to five tries a second apart for a locked file) and starts N+1 with `--updated`. It reports how much was downloaded against the blockmaps' own estimate, whether the chat engine layer changed and whether a file was locked, and checks that N+1 comes back on the same data folder, engine home, engine port and engine database with your team unchanged. Pass two release folders with `--n` and `--next` (copy `desktop/release/test` after each build, because the next build overwrites it), or `--build [N,N+1]` to build them from HEAD (0.3.0 and 0.3.1 by default; the versions are stamped into the staged copy only, so `desktop/package.json` keeps its own). `--engine same|changed` asserts whether the two carry the same engine layer, and `--cache fresh` starts from what a fresh install leaves: there the first update from the local feed downloads the whole installer, because the feed's installer name carries no version. `--install` keeps the older path through your own profile: it installs test N silently, updates it through the app's own UI and checks that N+1 comes back on the same data folder with your team and `.env` unchanged, the shell log showing the download and the hand-over, and the pending-update record cleared. With `--with-run` it leaves a mock run going first: the install is held (the app and the run keep going and the card turns into **Review and restart**), **Later** leaves the run running, **Stop and update** ends with the run `stopped`. That path writes the test identity's registry keys and shortcuts and ends any `Nabla Test.exe` you run; it refuses to remove an existing test install or test data without `--fresh` or while a test app runs (links inside the data folder are unlinked, never followed) and uninstalls at the end unless you pass `--keep`. Both smokes borrow Playwright from `frontend/node_modules`.
- On Windows the shell sets no application menu, so Ctrl+R and Ctrl+W reach the page and its terminals. The shell itself takes Ctrl+Plus, Ctrl+Minus and Ctrl+0 (zoom), F11 (full screen) and, in a dev run, F12 (DevTools) — `desktop/src/keys.js`.
- The window allows three browser permissions, all only from the app's own page: writing to the clipboard, showing notifications (run notifications, decision D156) and the microphone, for voice input in Chat (decision D840). Electron asks for the camera and the microphone as one permission, so the shell grants it only when the page's main frame asks for sound alone. Every other request (camera, location and so on) is refused, and so is any request from another origin (`desktop/src/permissions.js`). Chat runs in the app's own page (decision D685), so the chat engine's address gets no permission. The app document's own lock applies to the main frame (`desktop/src/navigation.js`). Release builds also turn on Electron fuses: the installed `Nabla.exe` cannot be run as plain Node, ignores `NODE_OPTIONS` and `--inspect`, and checks `app.asar` against a hash built into the executable. Test builds stay unhardened, because Playwright attaches to them with `--inspect`; they turn on one fuse only, cookie encryption, so web-tab sign-ins are encrypted on disk as in a release. That fuse is one-way: once a build has written encrypted cookies, turning it off again breaks that build's cookie store. Dev runs (`npm start`) keep cookies in plain text.
- Chat's web tabs (decisions D188 to D193, D196 and D214) are `WebContentsView`s in the shell, arranged in panes (see [Web pages](chat.md#open-a-web-page)), never iframes. A regular browser has no shell, so there the backend starts your installed Chrome or Edge without a window and streams its pages into the tab (decision D554, `backend/web_engine/`). Their sign-ins, cookies, cache and the list of open tabs (`tabs.json`) live in a profile beside the data root, `%LOCALAPPDATA%\<data folder>\browser` (`Nabla Dev`, `Nabla Test` or `Nabla`), which the shell creates the first time a web tab loads and restricts to your account (inheritance off; your account, SYSTEM and Administrators). Web pages get no preload, no Node and no IPC. The shell opens only http(s) and refuses the app's own address and the chat engine's in every frame; `claude.ai` and `gemini.google.com` load like any other site (D191). It refuses every browser permission except a clipboard write from the visible, focused tab, and asks you per request for the microphone or camera (D192). Links in Nabla itself open in web tabs. The only ways out to your default browser are **More › Open in system browser** (D193), the shared-mode **Sign in with Google**, which the shell opens through `signin:openBrowser` (`desktop/src/signin.js`) only for the exact Supabase sign-in address and only when the Nabla window itself asks (D506), and the sign-in card's **Open sign-in page**, which the shell opens through `agent-login:openPage` (`desktop/src/agent-signin.js`) only for a vendor sign-in page on its fixed list and only when the Nabla window itself asks. A web tab would write the approval address to `tabs.json` and revealing it would close Settings (D640). Pages see Chrome's user agent: `desktop/src/main.js` sets the app-wide default to Chrome's before the app is ready (`webUserAgent` in `policy.js` drops the app-name token and `Electron/<version>` and reduces the Chrome version to its major version) and gives the app window its original user agent back, because the backend labels login sessions with it. That is the only place a user agent is set (D214). A sign-in pop-up shares its tab's profile, has the same isolation, and is titled with the site's address. The rules are the pure `desktop/src/browser/policy.js` (unit tests in `desktop/test/browser-policy.test.mjs`); `tests/governance/test_desktop_browser.py` checks that the shell never reads or injects into pages and never logs their addresses or titles.
- Nabla uses a white mark on a black background for desktop icons, home screen icons and bitmap favicons (D197). A thin white inner edge keeps the icon visible on dark taskbars, even at 16 px. The SVG tab icon and in-app marks have transparent backgrounds and follow the theme.
- One script generates the mark in `frontend/src/assets/brand/`, the icons in `frontend/public/` and `desktop/assets/`, and the engine icons in `runtime/apps/web/public/` and `runtime/assets/nabla/`. The script is private. The engine keeps the SVG favicon's padding on its square icons. The Windows app and installer share `icon.ico`. macOS uses `icon.icns` and its 1024 px rendering, `icon.png`. The desktop hashes are in `icon.json`.
- The installer writes the identity's `appId` into the Start menu and desktop shortcuts as their AppUserModelID, and the packaged shell sets the same value before it opens its window, so a pinned taskbar button and the running window group together. Chat uses a plain message area and composer.
- The shell's pure modules and the packaging checks have unit tests: `node --test desktop/test/*.test.mjs`.

## Repository packages

`backend/repository_bundle_store.py` owns mixed package validation, immutable installation copies and recovery. `repository_edit.py` serializes shared writes and document versions; `repository_attachments.py` validates targets; `repository_runtime.py` freezes definitions during common run preparation. `repository_portable.py` adds dependency preflight and rollback to team format 5. New modules remain in the flat backend package. `frontend/src/features/repository/` owns the package editor and shared attachment pickers; library and team reads use shared live-data stores.

Definitions live under `registry/repository_bundles/<name>/`; local bindings, immutable copies, edit journals and monotonic history live under the ignored `config/repository_bundles/`. Package members are bounded relative paths. Imports reject duplicate JSON keys, duplicate archive paths, links, traversal, undeclared files, nonfinite numbers and secret literals. Read-only previews start no processes. MCP values are resolved only for a runtime process, without modifying vendor configuration files.

## Hard-stop approvals

`backend/hard_stops.py` and `backend/hard_stop_approvals.py` define the shared safety contract for Workspace coding tasks and the merge gate. `judge(repo, head)` reads Git objects at the exact head and its merge base with the latest `origin/main`; it never imports or executes PR code. Internal callers that skip fetching must pass an independently verified current main SHA as `expected_main`. Results are `clear` or `approval_required`.

By default, only six kinds of change need the owner's approval (decision D610):

- secrets and credentials;
- sign-in, roles and permission checks, including organization permissions;
- payments, billing and licenses: the cost gate, prices and metering flags, spend limits and the Pro license;
- database migrations and destructive data changes;
- force pushes and branch deletion;
- irreversible external effects: releases, deploys, the open-source export (`scripts/export_oss.py`, whose `sync` pushes to the public repository) and outgoing notifications or invitation email.

The judge protects the files that implement those boundaries. In other Python files it asks for approval only when an existing check is removed or changed: a guard call or dependency disappears or changes; an assignment, `setattr` or keyword argument replaces a guard or a cost-gate value; another file rewrites something in a protected module; the condition around an existing guard changes; or the definition of a protected seam function such as `RunManager.start` changes. Code that adds a check is clear, and so are new routes, a new router plugged into the app, a new CLI command, new callers of the cost gate and new tests. Adding a `HOST` row to `backend/route_capabilities.py` is clear too, because such a route stays closed to account sessions; any other change to that table needs approval. In `.github/workflows/`, only lines that touch repository secrets, token permissions or the runner need approval, and the release workflow always does. Read failures, size limits, symbolic links, executable binaries and Python that does not parse still require approval. Images, fonts and other media are clear. Other projects use generic path and operation rules together with their additional protected paths.

At task admission, `assess_task` accepts `action`, `targets` and `ownership`; `push` also requires a destination `branch`. Targets and ownership must be nonempty lists of repository-relative paths. Unresolved scopes and wildcards require human review. The actions `force`, `delete`, `rewrite_history`, `promote`, `release`, `publish`, `external_post` and `deploy`, and pushes to `main`, `stage/*` or `deploy/*`, require approval. The rule tables are fixed in server code and cannot be replaced by a task or PR. A body change after the last unconditional guard statement can be `clear`; conditional guards require the entire function and its nonlocal condition inputs to remain unchanged.

`request_approval` takes a judgment and creates a `hard_stop` record under `config/hard-stop-approvals/`. No code in Nabla creates these records yet: apart from the tests, nothing calls `request_approval`. The judge runs as a tool when a pull request is reviewed for merging. WP20, WP42 and WP45 add the callers that request approvals in later stages. PR approvals bind to the repository, PR number and head SHA; task approvals bind to the Task ID and specification hash. The areas, reasons and expiry are also fixed. `GET /api/hard-stop-approvals` lists pending records, and `GET /api/hard-stop-approvals/{approval_id}` reads one record. `POST /api/hard-stop-approvals/{approval_id}/approve` and `/reject` accept the retrieved `binding` in the JSON body and always require a browser session, even when the global approval policy is Off. Tokens, connection keys and tailnet identity cannot approve. The `approved` check rejects stale bindings, changed heads, specifications or reasons, and expired records when consumed. Repeating a request neither extends its expiry nor revives an old approval. Hard-stop approval reads and decisions are host-only and unavailable to account sessions of any role.

There is no consumer ledger to refresh: the judge compares only the before and after versions of each changed file. Governance tests check that every protected pattern matches tracked files or an explicit reservation for private files or future functionality, that every dotted guard name points at a real definition, and that enforcement files named by the security and Apps rules are protected or have a documented exemption. Task targets include protected descendants: a target of `frontend` includes the LAN listener and requires approval. Give ordinary screen tasks a narrower target such as `frontend/src`.

WP17 supplies the judgment, approval storage, read and decision API contract. Task delegation in WP20, unified approval requests and `approval.decided` events in WP42, and G8 enforcement in WP45 connect to this contract in later stages. Inbox lists the pending records under **Hard-stop approvals** and sends **Approve** or **Reject** with the record's `binding` from the browser session (see [Inbox](inbox.md)).

### Adding your own guardrails

The owner can add guardrails without changing code. Put them in `config/guardrails.json` in Nabla's data folder (`<NABLA_ROOT>/config/guardrails.json`). The file lives outside the repository, so a pull request cannot change the rules it is judged by. The judge reads the file again for every judgment, so a change applies to the next one. The file can only add reasons for approval: the six default kinds cannot be switched off from here. If the file cannot be read, or has an unknown key or value, every judgment needs approval with the reason `guardrail_config_invalid` until you fix it, so a typo never silently drops a guardrail.

```json
{
  "schema": 1,
  "note": "Guardrails I added",
  "extra": {"dependency_files": true},
  "paths": [{"pattern": "backend/executor/team_runner.py", "area": "safety", "why": "Runner changes"}],
  "names": [{"name": "backend.run_manager.RunManager", "area": "payment"}],
  "tokens": [{"token": "STRIPE_", "area": "payment"}],
  "actions": ["push"],
  "branches": ["dev", "release/*"]
}
```

- `paths`: repository-relative glob patterns. A change to a matching file needs approval.
- `names`: Python names, either dotted (`module.function`, `module.Class.method`) or bare. Removing or changing an existing use of the name, replacing it, or changing its own definition needs approval.
- `tokens`: words. A changed line, or a changed Python string, that contains one needs approval.
- `actions`: task actions that always need approval: `edit`, `read`, `test`, `commit` or `push`. The irreversible actions already do.
- `branches`: branch names, or `prefix/*`, that a task may not push to without approval, in addition to `main`, `stage/*` and `deploy/*`.
- `area` labels the reason in Inbox: `auth`, `secrets`, `payment`, `db`, `irreversible`, `safety`, or `custom` (the default). `why` and `note` are free text. A plain string can replace a rule object; its area is `custom`.

`extra` turns back on a guardrail that D610 removed from the default. Every switch is off by default:

| Switch | Approval is needed when |
|---|---|
| `dependency_files` | a dependency manifest or lock file changes (`pyproject.toml`, `uv.lock`, `package.json`, `package-lock.json` and similar) |
| `binary_files` | any binary file changes, including images and fonts |
| `test_files` | a test file changes in a way that would need approval in product code |
| `route_changes` | a route registration is added, removed or moved |
| `dynamic_calls` | an `eval`, `exec`, `compile`, `getattr`, `setattr` or `importlib` call is added or changed |
| `strict_cost_door` | a cost-gate caller changes at all, including indirect shapes the default does not follow |
| `new_guard_uses` | new code uses a guard or the cost gate, such as a new guarded route or a new caller |
| `agents_invariants` | the invariants section of `AGENTS.md` changes |

Run `python -m backend.guardrails` with the same `NABLA_ROOT` as the server to print the rules in effect; it exits with code 1 when the file is invalid. `python -m backend.guardrails path/to/draft.json` checks a draft before you put it in place.
