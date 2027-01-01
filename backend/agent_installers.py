"""공식 설치 문서에서 확인한 고정 표. 서버는 사용자에게서 설치 명령을 받지 않는다.

2026-10-12 확인. 출처는 각 행의 source다. Orca 코드·설치 표를 복사하지 않았다.
명령 없는 항목은 공식 문서 링크만 제공한다. unix 명령은 Windows에서 WSL 셸에만 입력한다.
2026-10-29 보강(D519) — 공식 문서가 새로 적은 Windows 설치 문장(cursor · devin · droid)과 행 둘(hermes · prime-agent), 갱신 문장 표 `UPDATE_COMMANDS`,
Devin 의 로그인. 설치 · 갱신 창(`agent_setup`)이 이 표의 문장만 실행한다.
2026-10-29 보강(D523) — 하네스 카탈로그의 설치 문장 없던 행(oh-my-pi · pi · ante · auggie · command-code · crush · kilo · mimo · openclaw · trae ·
autohand)과 oh-my-hermes, 빈 운영체제 쪽(devin · hermes · prime-agent 의 unix, kiro 의 Windows). `note` 는 설치 창 · Settings 가 Enter 전에 보인다.
"""

# npm 12 는 전역 설치에서 패키지의 설치 스크립트를 돌리지 않는다. 아래의 npm 행 가운데 그 스크립트가 있는 것은 다섯(opencode · amp · cline · crush · kilo)이고, OpenCode 는 공식 문장
# 그대로 치면 깔린 듯 끝나고 켜지지 않는다. 그래서 그 패키지 하나만 허락하는 `--allow-scripts=<패키지>` 를 붙인다(2026-12-27, npm 10.9.11 · 11.0.0 · 11.20.0 · 12.2.3 에서 확인).
# `also` 는 사람이 그 CLI 를 부르는 다른 이름이다(D880) - "ChatGPT 연결해줘" 를 Codex 로 읽는다. 여러 제품이 나눠 쓰는 회사 이름(OpenAI, Google)은 적지 않는다.
def _row(id, name, bins, source, windows=None, unix=None, note=None, also=()):
    return {"id": id, "name": name, "also": list(also), "bins": bins, "source": source,
            "website": source, "windows": windows, "unix": unix, "note": note}


CATALOG = (
    _row("claude", "Claude Code", ["claude"], "https://code.claude.com/docs/en/setup",
         "irm https://claude.ai/install.ps1 | iex", "curl -fsSL https://claude.ai/install.sh | bash"),
    # 2026-12-27 확인. 공식 문서가 먼저 적는 길이고 Node.js 가 없어도 된다(`npm` 은 그다음 길이다). 앞의 변수는 설치 프로그램의 도움말이 적은 것으로,
    # 끝에 묻는 "Start Codex now?" 를 건너뛴다 - 답하지 않으면 설치 카드가 끝나지 않는다
    _row("codex", "Codex", ["codex"], "https://github.com/openai/codex",
         "$env:CODEX_NON_INTERACTIVE='1'; powershell -ExecutionPolicy ByPass -c \"irm https://chatgpt.com/codex/install.ps1 | iex\"",
         "curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh", also=["ChatGPT"]),
    # Cursor 는 Grok Build 가 됐다(D862) - 이미 깔린 것은 계속 돌리고 갱신 · 갈아타기를 주지만, 새로 까는 문장은 싣지 않는다
    _row("cursor", "Cursor", ["cursor-agent"], "https://docs.grok.com/build/whats-new", note="Cursor is now Grok Build."),
    _row("kimi", "Kimi", ["kimi"], "https://github.com/MoonshotAI/kimi-code",
         "irm https://code.kimi.com/kimi-code/install.ps1 | iex",
         "curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash", also=["Kimi Code"]),
    _row("antigravity", "Antigravity", ["agy"], "https://antigravity.google/docs/getting-started/#setup",
         "irm https://antigravity.google/cli/install.ps1 | iex",
         "curl -fsSL https://antigravity.google/cli/install.sh | bash"),
    # 2026-12-25 부터 2.x(Grok Build)를 받는 공식 설치 문장이다. npm 의 `@xai-official/grok` 은 1.x 뿐이다(그날 `latest` = 1.0.116, D862)
    _row("grok", "Grok Build", ["grok"], "https://docs.grok.com/build/overview",
         "irm https://x.ai/cli/unified/install.ps1 | iex", "curl -fsSL https://x.ai/cli/unified/install.sh | bash"),
    # DeepSeek 의 공식 하네스(MIT, D880). README 의 길은 `npx @deepseek-ai/dsh web` 이다 - Nabla 는 웹 서버가 아니라 같은 npm 패키지의 ACP 프로필을 띄우므로
    # 그 패키지를 깔아 둔다. 2026-12-27 확인: npm 의 `latest` 는 0.3.0-rc.5, 게시자는 deepseek-ai 다. npm 12 가 막는 스크립트는 딸린 꾸러미 넷의 것이고, 없이도 돈다(Windows, 12.2.3)
    _row("dsh", "DeepSeek", ["dsh"], "https://github.com/deepseek-ai/deepseek-harness",
         "npm install -g @deepseek-ai/dsh", "npm install -g @deepseek-ai/dsh", also=["DeepSeek Harness"]),
    _row("claude-agent-teams", "Claude Agent Teams", [], "https://code.claude.com/docs/en/agent-teams",
         note="A Claude Code feature; follow the official setup guide."),
    _row("openclaude", "OpenClaude", ["openclaude"], "https://github.com/Twigpine/openclaude",
         "npm install -g @twigpine/openclaude@latest", "npm install -g @twigpine/openclaude@latest"),
    _row("copilot", "GitHub Copilot CLI", ["copilot"],
         "https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli",
         "npm install -g @github/copilot", "npm install -g @github/copilot", also=["GitHub Copilot"]),
    _row("opencode", "OpenCode", ["opencode"], "https://opencode.ai/docs/",
         "npm install -g --allow-scripts=@opencode/cli @opencode/cli", "npm install -g --allow-scripts=@opencode/cli @opencode/cli"),
    _row("aider", "Aider", ["aider"], "https://aider.chat/docs/install.html",
         'powershell -ExecutionPolicy ByPass -c "irm https://aider.chat/install.ps1 | iex"',
         "curl -LsSf https://aider.chat/install.sh | sh"),
    _row("goose", "Goose", ["goose"], "https://github.com/aaif-goose/goose/blob/main/documentation/docs/quickstart.md",
         unix="curl -fsSL https://github.com/aaif-goose/goose/releases/download/stable/download_cli.sh | bash"),
    _row("amp", "Amp", ["amp"], "https://ampcode.com/news/towards-a-new-cli",
         "npm install -g --allow-scripts=@ampcode/cli @ampcode/cli", "npm install -g --allow-scripts=@ampcode/cli @ampcode/cli"),
    _row("kiro", "Kiro", ["kiro-cli"], "https://kiro.dev/docs/getting-started/installation",
         "irm 'https://cli.kiro.dev/install.ps1' | iex", "curl -fsSL https://cli.kiro.dev/install | bash"),
    _row("cline", "Cline", ["cline"], "https://cline.bot/cli",
         "npm i -g --allow-scripts=cline cline", "npm i -g --allow-scripts=cline cline"),
    _row("continue", "Continue", ["cn"], "https://github.com/continuedev/continue/blob/main/extensions/cli/README.md",
         "npm i -g @continuedev/cli", "npm i -g @continuedev/cli"),
    _row("qwen-code", "Qwen Code", ["qwen"], "https://qwenlm.github.io/qwen-code-docs/en/developers/development/deployment/",
         "npm install -g @qwen-code/qwen-code", "npm install -g @qwen-code/qwen-code", also=["Qwen"]),
    _row("rovo", "Rovo Dev", ["acli"], "https://support.atlassian.com/rovo/docs/install-and-run-rovo-dev-cli-on-your-device/",
         note="Install ACLI, then configure Rovo Dev from the official guide."),
    _row("devin", "Devin", ["devin"], "https://docs.devin.ai/cli", "irm https://static.devin.ai/cli/setup.ps1 | iex",
         "curl -fsSL https://cli.devin.ai/install.sh | bash"),
    _row("gemini", "Gemini CLI", ["gemini"], "https://github.com/google-gemini/gemini-cli",
         "npm install -g @google/gemini-cli", "npm install -g @google/gemini-cli"),
    _row("mistral-vibe", "Mistral Vibe", ["vibe"], "https://docs.mistral.ai/vibe/code/cli/install-setup",
         unix="curl -LsSf https://mistral.ai/vibe/install.sh | bash", also=["Mistral", "Vibe"]),
    _row("droid", "Droid (Factory)", ["droid"], "https://docs.factory.com/cli/getting-started/quickstart",
         "irm https://app.factory.ai/cli/windows | iex", "curl -fsSL https://app.factory.ai/cli | sh", also=["Factory", "Factory Droid"]),
    _row("codebuff", "Codebuff", ["codebuff"], "https://www.codebuff.com/docs/help/quick-start",
         "npm install -g codebuff", "npm install -g codebuff"),
    _row("hermes", "Hermes", ["hermes"], "https://hermes-agent.nousresearch.com/docs/getting-started/installation",
         "iex (irm https://hermes-agent.nousresearch.com/install.ps1)",
         "curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash"),
    _row("prime-agent", "Prime Agent", ["prime-agent"], "https://github.com/PrimeIntellect-ai/prime-agent",
         "irm https://app.primeintellect.ai/prime-agent/install.ps1 | iex",
         "curl -fsSL https://app.primeintellect.ai/prime-agent/install.sh | sh"),
    # 2026-10-29 보강(D523) — 하네스 카탈로그에 있는데 설치 문장이 없던 행과 oh-my-hermes. 문장은 각 행의 source(공식 문서 · 공식 저장소 README)에서
    # 글자 그대로 옮겼다. 위의 devin · hermes · prime-agent · kiro 의 빈 운영체제 쪽도 같은 날 같은 문서로 채웠다.
    _row("omp", "oh-my-pi", ["omp"], "https://omp.sh/docs/quickstart",
         "irm https://omp.sh/install.ps1 | iex", "curl -fsSL https://omp.sh/install | sh"),
    _row("pi", "Pi", ["pi"], "https://pi.dev/docs/latest/quickstart",
         'powershell -c "irm https://pi.dev/install.ps1 | iex"', "curl -fsSL https://pi.dev/install.sh | sh"),
    # 커뮤니티 플러그인(Hermes 공식 플러그인 목록의 Community 등급). Hermes 를 깔지 않는다 — Hermes 가 먼저 있어야 하고, 깐 뒤 `omh setup` 을 사람이 돌린다.
    # 스크립트 자체는 main 가지에서 받지만 깔리는 판은 `releases/latest` 가 정한다(공식 docs/INSTALLATION.md — PR #292 리뷰 2회차 P3)
    _row("oh-my-hermes", "oh-my-hermes", ["omh"], "https://github.com/rlaope/oh-my-hermes",
         "irm https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.ps1 | iex",
         "curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh",
         note="Needs Hermes first. After installing, run `omh setup`."),
    _row("ante", "Ante", ["ante"], "https://github.com/AntigmaLabs/ante",
         unix="curl -fsSL https://ante.run/install.sh | bash",
         note="Runs on macOS and Linux; on Windows its guide suggests WSL."),
    # README 의 안정판 길(@latest). 문서 사이트의 개요는 `@prerelease`(1.x)를 적는다 — 프리릴리스를 기본으로 깔지 않는다
    _row("aug", "Auggie", ["auggie"], "https://github.com/augmentcode/auggie",
         "npm install -g @augmentcode/auggie@latest", "npm install -g @augmentcode/auggie@latest", note="Needs Node.js 22 or later.",
         also=["Augment", "Augment Code"]),
    _row("command-code", "Command Code", ["command-code"], "https://commandcode.ai/docs/quickstart",
         "npm i -g command-code@latest", "npm i -g command-code@latest", note="Needs Node.js 22 or later."),
    # 설치 스크립트가 없다 — README 의 패키지 관리자 길 가운데 두 운영체제에 같은 npm
    _row("crush", "Crush", ["crush"], "https://github.com/charmbracelet/crush",
         "npm install -g --allow-scripts=@charmland/crush @charmland/crush", "npm install -g --allow-scripts=@charmland/crush @charmland/crush"),
    _row("kilo", "Kilo Code", ["kilo"], "https://kilo.ai/docs/cli",
         "npm install -g --allow-scripts=@kilocode/cli @kilocode/cli", "npm install -g --allow-scripts=@kilocode/cli @kilocode/cli"),
    # Windows 문장의 `-ep Bypass` 는 공식 문장 그대로다(aider 행과 같다) — Nabla 가 붙인 플래그가 아니다
    _row("mimo-code", "MiMo Code", ["mimo"], "https://mimo.xiaomi.com/mimocode/install",
         'powershell -ep Bypass -c "irm https://mimo.xiaomi.com/install.ps1 | iex"', "curl -fsSL https://mimo.xiaomi.com/install | bash", also=["MiMo"]),
    _row("openclaw", "OpenClaw", ["openclaw"], "https://docs.openclaw.ai/install",
         "iwr -useb https://openclaw.ai/install.ps1 | iex", "curl -fsSL https://openclaw.ai/install.sh | bash",
         note="A personal assistant for chat apps rather than a coding CLI; its setup can install a background service."),
    _row("trae", "TRAE CLI", ["traecli"], "https://docs.trae.cn/cli_get-started-with-trae-cli",
         "irm https://trae.cn/trae-cli/install_v2.ps1 | iex", 'sh -c "$(curl -fsSL https://trae.cn/trae-cli/install_v2.sh)"'),
    # 실행하는 문장을 싣지 않는 행 — 공식 설치 프로그램이 PATH 의 `agent` 명령을 무엇이든 덮어쓴다(README). Grok Build 가 같은 이름을 깐다. 문서 링크와 그 말만 보인다
    _row("autohand", "Autohand", ["autohand"], "https://github.com/autohandai/code-cli",
         note="Its installer replaces any `agent` command on your PATH, which Grok Build also installs. Install it from the official guide."),
)
# 문장이 없는 운영체제 쪽(2026-10-29, 위 행들의 같은 문서): goose 의 Windows 는 스크립트를 내려받아 `.\download_cli.ps1` 로 실행하는 두 문장이라
# 기본 실행 정책(Restricted)에서 멈춘다 · mistral-vibe 의 Windows 는 uv 를 먼저 깔고 `uv tool install` 하는 두 단계다 — 둘 다 문서 링크로 둔다.

# 갱신 문장(D519) — 각 CLI 의 공식 자기 갱신 명령이다. 판을 바꾸는 것은 벤더 CLI 이고 Nabla 는 설치 · 갱신 창에서 이 문장을 사람이 Enter 를 누른 뒤에 실행만 한다.
# 2026-10-29 공식 문서로 확인(이 PC 에 깔린 판의 `--help` 와도 대조). 값: (셸에 칠 문장, 출처, 그 하위 명령을 적는 `--help` 의 절 머리). 절 머리는 이 PC 의
# 판에서 잰 것이다 — 아홉은 `Commands:`, argparse 의 Hermes 는 `positional arguments:`, OpenCode 는 판마다 달라 둘이다(1.x `Commands:`, 2.6.7 `SUBCOMMANDS`, 2026-12-27).
# 갱신은 그 절 안의 항목만 근거로 센다(PR #284 병합 뒤 리뷰 P1). 빠진 것과 그 까닭:
#   · antigravity — 공식 문서에 갱신 명령이 없다(백그라운드 자기 갱신기가 돈다, docs/cli/troubleshooting). 깔린 판의 `--help` 에는 `agy update` 가 있지만 문서에 없어 싣지 않는다.
#   · 나머지(copilot · gemini …) — 아직 문서를 대조하지 않았다.
# 주의: cursor 의 문서는 실행 파일을 `agent` 로 부르지만 설치 프로그램은 같은 폴더에 `agent` 와 `cursor-agent` 를 함께 둔다(이 PC 에서 확인). Nabla 가 찾고
# 등록하는 이름이 `cursor-agent` 이고 `agent` 는 PATH 의 다른 프로그램과 겹칠 수 있는 흔한 이름이라 `cursor-agent` 로 적는다(로그인 표와 같다).
# kimi · hermes 의 갱신은 확인을 묻는다 — 창이 PTY 라서 사람이 그 자리에서 답한다(묻지 않게 하는 `-y` 는 붙이지 않는다).
# 이 하위 명령이 없는 옛 판은 그 낱말을 첫 프롬프트로 받을 수 있다(Codex v0.100 — 모델 대화가 비용 문 없이 시작된다). 그래서 창은 깔린 판의 `--help`
# 가 그 하위 명령을 명령 목록에 적었을 때만 이 문장을 실행한다(`agent_setup.update_supported`, PR #284 리뷰 P1).
UPDATE_COMMANDS = {
    "claude": ("claude update", "https://code.claude.com/docs/en/cli-reference", "Commands:"),
    "codex": ("codex update", "https://learn.chatgpt.com/docs/developer-commands?surface=cli", "Commands:"),
    "cursor": ("cursor-agent update", "https://cursor.com/docs/cli/reference/parameters", "Commands:"),
    "kimi": ("kimi upgrade", "https://moonshotai.github.io/kimi-code/en/reference/kimi-command.html", "Commands:"),
    "grok": ("grok update", "https://docs.grok.com/build/cli/reference", "Commands:"),
    # 1.x 는 1.x 안에서, 2.x 는 2.x 안에서 오른다 - 큰 판을 바꾸는 것은 사람이 하는 `opencode upgrade --major` 다(2026-12-27 두 판의 도움말)
    "opencode": ("opencode upgrade", "https://opencode.ai/docs/cli/", ("Commands:", "SUBCOMMANDS")),
    "hermes": ("hermes update", "https://hermes-agent.nousresearch.com/docs/reference/cli-commands", "positional arguments:"),
    "devin": ("devin update", "https://docs.devin.ai/cli/reference/commands", "Commands:"),
    "droid": ("droid update", "https://docs.factory.com/reference/cli-reference", "Commands:"),
    "prime-agent": ("prime-agent update", "https://github.com/PrimeIntellect-ai/prime-agent", "Commands:"),
}

# 갈아타기 문장(D862) - 옛 Cursor CLI 와 옛 `grok` 1.x 를 Grok Build(`grok` 2.x)로 옮기는 그 CLI 자신의 공식 명령이다. 값: (셸에 칠 문장, 출처).
# 2026-12-25 실측(로그인 없는 빈 집, 네트워크를 막고): 둘 다 로그인부터 하라고 답한다. `cursor-agent` 2026.12.23 은 `--channel` 의 고를 값에 `grok` 을 적지 않지만 받고
# (모르는 값은 1 로 거절한다), `grok` 1.0.116 도 `update --help` 에 `--channel` 을 적지 않지만 받는다. 1.0.13 은 모른다 - 먼저 `grok update` 를 해야 한다.
# 그래서 창은 같은 인자 끝에 `--help` 를 붙여 그 판이 아는지부터 본다(`agent_setup.switch_supported`).
SWITCH_COMMANDS = {
    "cursor": ("cursor-agent update --channel grok", "https://docs.grok.com/build/whats-new"),
    "grok": ("grok update --channel unified", "https://docs.grok.com/build/whats-new"),
}
# 누르기 전에 알아야 할 것 - 되돌릴 수 있다는 것과 회사 플랜의 조건은 위 문서의 말이다
SWITCH_NOTE = ("Sign in first if you haven't. You can go back later, and your settings, sessions and sign-ins stay on this computer. "
               "On a company plan, an admin has to unify the plans first.")

# 카드 로그인은 설치·터미널의 자유 문자열과 분리한 고정 argv 표다. 사용자 입력을 셸로 넘기지 않는다.
# Claude 는 대화형 세션의 `/login` 이 아니라 공식 하위 명령 `claude auth login` 이다 — 빈 설정 폴더에서 첫 실행 안내와 홈 폴더
# 신뢰 질문을 건너뛰고 로그인만 하고 끝난다. 하네스 카탈로그의 Sign in 과 `claude auth status --text` 의 안내도 같은 명령이다(D198).
LOGIN_COMMANDS = {
    "claude": (("claude", "auth", "login"), "https://code.claude.com/docs/en/cli-reference"),
    "codex": (("codex", "login"), "https://github.com/openai/codex"),
    "cursor": (("cursor-agent", "login"), "https://docs.cursor.com/en/cli/reference/authentication"),
    "antigravity": (("agy", "login", "--no-browser"), "https://antigravity.google/docs/install/?tab=cli"),
    "kimi": (("kimi", "login"), "https://moonshotai.github.io/kimi-cli/en/reference/kimi-command.html"),
    "grok": (("grok", "login"), "https://docs.grok.com/build/cli/reference"),
    "hermes": (("hermes", "auth"), "https://hermes-agent.nousresearch.com/docs/reference/cli-commands/"),
    "opencode": (("opencode", "auth", "login"), "https://opencode.ai/docs/cli/#login"),
    # 공식 하위 명령(2026-10-29 문서 확인, D519) — `devin auth login`: "Log in to your account". 브라우저 흐름이고 `--force-manual-token-flow` 는 붙이지 않는다
    "devin": (("devin", "auth", "login"), "https://docs.devin.ai/cli/reference/commands"),
    # 공식 하위 명령(2026-10-23 문서 확인) — 이 PC 에서는 브라우저 흐름이 기본이고 `--device-code` 는 github.com/login/device 에 코드를 넣는 길이다.
    # 토큰은 CLI 가 OS 키링(Credential Manager 의 `copilot-cli`)에 둔다 — Nabla 는 읽지 않는다
    "copilot": (("copilot", "login"),
                "https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli"),
}

# 앱 안의 Sign out - 로그인 표와 같은 고정 argv 표다. 사용자 입력 · manifest 값은 끼우지 않고 셸을 거치지 않는다(`agent_login.logout`).
# 자격을 지우는 것은 벤더 CLI 의 일이다 - Nabla 는 자격 파일을 열지 않는다. 2026-11-28 이 PC 의 도움말로 확인했다:
# claude 2.1.332 `claude auth logout` - "Log out from your Anthropic account", codex-cli 0.172.0 `codex logout` - "Remove stored authentication credentials"
LOGOUT_COMMANDS = {
    "claude": (("claude", "auth", "logout"), "https://code.claude.com/docs/en/cli-reference"),
    "codex": (("codex", "logout"), "https://github.com/openai/codex"),
}

# 로그인 카드(D640)가 읽는 벤더별 사실 — 위 명령이 무엇을 찍는가. 값:
#   · `pages` — 카드에 넘길 수 있는 승인 페이지. (정확한 호스트, 정확한 경로)의 쌍이고 https · 443 만 받는다(`agent_login.sign_in_page`). 이 밖의 주소는 CLI 가 찍어도 버린다.
#   · `code` — CLI 가 사람이 페이지에 칠 일회용 코드(`XXXX-XXXX`)를 찍는다(장치 코드 흐름). 카드가 그 코드를 보이고 Copy 를 준다.
#   · `paste` — CLI 가 페이지에서 받은 코드를 붙여 넣기를 기다리는 물음의 글. 그 글이 화면에 서면 카드가 Paste code 칸을 연다. 늘 코드를 받는 CLI 는 `True` 다.
#   · `rejected` — 받은 코드를 거절할 때 찍는 글들. 코드를 거절해도 끝나지 않는 CLI 가 있어 끝나기를 기다리지 않고 카드에 알린다.
#   · `choose` — 로그인 방법을 먼저 묻는 CLI 가 미리 골라 둔 줄. 그 줄이 서면 Nabla 가 Enter 를 한 번 쳐 그 방법의 승인 페이지로 간다.
#   · `menu` — 로그인 명령이 승인 페이지가 아니라 터미널 안의 메뉴다. 카드는 터미널을 처음부터 펴 둔다.
# 빈 pages 는 브라우저를 CLI 에 맡기는 흐름이다. 승인 경로를 확인한 경우에만 카드에 링크를 싣는다.
# 2026-11-13 이 PC 에서 빈 임시 프로필 폴더로 공식 명령을 띄워 URL 이 찍히는 데까지만 보고 닫아 확인했다(로그인은 끝내지 않았다): claude 2.1.323 ·
# codex-cli 0.167.2 · kimi 2.4.1 은 승인 페이지 주소를 한 줄로 찍고 브라우저도 스스로 띄웠다. hermes 0.20.2 의 `hermes auth` 는 자격 풀 메뉴(`Choice:`)이고
# opencode 의 `auth login` 은 제공자 고르기다. copilot 은 이 PC 에 없어 위 장치 코드 문서(`DEVICE_LOGINS`)의 주소만 싣는다.
# agy 1.5.21 은 2026-12-04 에 로그아웃된 빈 프로필로 확인했다 - 승인 페이지가 이 PC 로 돌아오지 않고 코드를 보여 주며, 코드를 묻는 칸은 카드의 터미널 높이에서 그려지지 않는다.
# agy 1.5.28+ (2026-12-21 이 PC 1.6.1 실측) 는 공식 `agy login --no-browser` 하위 명령이 생겨 TUI 메뉴 없이 Google OAuth 주소와 코드 붙여넣기 물음을 곧장 찍는다.
# TUI 메뉴도 `> 1. Continue with Google` 로 바뀌어, 옛 판과 새 판 둘 다 `choose` 에 싣고 `token exchange failed` 도 거절 문구로 잡는다.
# 같은 날 cursor-agent 2026.11.22 와 grok 1.0.92 도 확인했다 - grok 의 기본은 장치 코드로 바뀌었고, auth.x.ai 는 옛 판의 페이지다.
# grok 2.0.25(Grok Build)는 2026-12-25 에 네트워크를 끊은 빈 홈으로 확인했다(D862) - 코드 없이 `cursor.com/loginDeepControl` 주소 하나를 찍고 기다린다. `--device-auth` 도 같다.
LOGIN_FLOWS = {
    "claude": {"pages": (("claude.com", "/cai/oauth/authorize"), ("claude.ai", "/oauth/authorize")),
               "paste": "Paste code here",
               "rejected": ("That doesn't look like the full code", "That's a web address", "That address only works", "That looks like a verification code")},
    "codex": {"pages": (("auth.openai.com", "/oauth/authorize"),)},
    "kimi": {"pages": (("www.kimi.ai", "/code/authorize_device"), ("www.kimi.com", "/code/authorize_device")), "code": True},
    "copilot": {"pages": (("github.com", "/login/device"),), "code": True},
    "cursor": {"pages": (("cursor.com", "/loginDeepControl"),)},
    "devin": {"pages": ()},
    "grok": {"pages": (("accounts.x.ai", "/oauth2/device"), ("auth.x.ai", "/oauth2/authorize"), ("cursor.com", "/loginDeepControl")), "code": True},
    "antigravity": {"pages": (("accounts.google.com", "/o/oauth2/auth"),), "paste": True,
                    "choose": ("> 1. Continue with Google", "> 1. Google OAuth"),
                    "rejected": ("Got an error:", "token exchange failed")},
    "hermes": {"menu": True},
    "opencode": {"menu": True},
}

# 같은 CLI 의 공식 장치 코드 로그인(브라우저가 없는 곳의 길) — Settings › Connections 가 **글로만** 보인다. 이 컴퓨터의 로그인 창이 띄우는 것은 위 표뿐이고,
# 본인의 다른 기기에서 시작한 로그인만 아래 `AWAY_LOGINS` 를 띄운다(D883). 2026-10-23 문서 확인: Codex(learn.chatgpt.com/docs/auth — ChatGPT 보안 설정에서 먼저 켠다) ·
# Grok(docs.grok.com/build/cli/reference) · Copilot(위 문서 — 코드는 github.com/login/device 에 넣는다). 값: (명령, 코드를 넣는 주소 또는 None)
DEVICE_LOGINS = {
    "codex": ("codex login --device-auth", None),
    "grok": ("grok login --device-auth", None),
    "copilot": ("copilot login --device-code", "https://github.com/login/device"),
}

# 본인의 다른 기기에서 시작한 로그인(D883) — CLI 는 이 컴퓨터에서 돌고 승인은 다른 기기의 브라우저가 한다. 그래서 이 컴퓨터의 브라우저로 돌아와야 끝나는 길은 쓸 수 없다.
# 값: (고정 argv, 그 명령이 찍는 것 - 위 `LOGIN_FLOWS` 와 같은 꼴). 장치 코드가 있는 CLI 는 그것을, 주소만으로 끝나거나 코드를 붙여 넣는 CLI 는 위 표의 명령을 그대로 쓴다.
# 표에 없는 CLI(devin 의 브라우저 콜백, hermes · opencode 의 터미널 메뉴)는 그 컴퓨터 앞에서 로그인한다.
# `code` 가 `"long"` 이면 뒷자리가 넷이나 다섯인 코드다 — codex 는 `XXXX-XXXXX` 를 찍는다. `signs_out` 은 시작하는 순간 지금 로그인을 먼저 끊는 CLI 다(codex 의
# `logout_with_revoke`) — 끝내지 않으면 로그아웃된 채 남는다. 2026-12-28 문서와 원본 확인: Codex(learn.chatgpt.com/docs/auth,
# codex-rs/login/src/device_code_auth.rs) · Grok(docs.x.ai/build/cli/reference) · Copilot(docs.github.com 의 CLI command reference)
AWAY_LOGINS = {
    "claude": (LOGIN_COMMANDS["claude"][0], LOGIN_FLOWS["claude"]),
    "codex": (("codex", "login", "--device-auth"), {"pages": (("auth.openai.com", "/codex/device"),), "code": "long", "signs_out": True}),
    "cursor": (LOGIN_COMMANDS["cursor"][0], LOGIN_FLOWS["cursor"]),
    "antigravity": (LOGIN_COMMANDS["antigravity"][0], LOGIN_FLOWS["antigravity"]),
    "kimi": (LOGIN_COMMANDS["kimi"][0], LOGIN_FLOWS["kimi"]),
    "grok": (("grok", "login", "--device-auth"), LOGIN_FLOWS["grok"]),
    "copilot": (("copilot", "login", "--device-code"), LOGIN_FLOWS["copilot"]),
}
