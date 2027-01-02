# Third-party licenses

## Unofficial fork notice

Nabla is an unofficial product that includes a fork of the T3 Code source code
as its chat engine. T3 Tools, Inc. has no affiliation with Nabla and does not
endorse or maintain it.

The upstream MIT License covers the source code only and grants no rights to
T3 Tools, Inc.'s marks or other branding. The upstream policy states, “The MIT
License in this repository applies only to the source code.” It also directs
forks to “Make it unmistakably clear that your project is unofficial.” The policy
permits factual plain-text attribution subject to its branding and prominent
notice requirements. [T3 Code Trademark and Branding Policy](https://github.com/pingdotgg/t3code/blob/main/TRADEMARK.md#forks-and-derivative-projects).

Code this repository copied **file by file** from other projects: the source, the commit, the files and the full license text.
npm and PyPI dependencies are covered by their lock files and are not listed here, except two things the desktop installer
bundles: the Python packages under the LGPL-3.0 or the MPL-2.0, and the chat engine (the last two sections). Only code under a
permissive license such as MIT may be copied (D511). When you copy more, in the same commit add a section below, list the file in `NOTICE`, and give
each copied file a header comment that names the upstream project, its URL, the license and the copyright line and points
to this file. A governance test checks the files that are in the tree now.

## Traycer (MIT)

- Source: https://github.com/traycerai/traycer
- Commit: `5e484389ec2d70b44b61f79a51118405c7baaf9a` (shallow clone, 2026-09-04)
- License file checked: `LICENSE` at the repository root (MIT, Copyright (c) 2026 Traycer AI)
- Files taken (SVG path data, converted from TSX to JSX):
  - `clients/gui-app/src/components/home/pickers/harness-icons.tsx` — the inline marks `AmpIcon`, `DroidIcon`, `PiIcon`, `OmpIcon`
    → first `frontend/src/components/HarnessLogo.jsx` (`Amp`, `Droid`, `Pi`, `Omp`). On 2026-10-25 the path data of `Amp` and `Droid` moved to
    `frontend/src/assets/agent-logos/mark/amp.svg` and `droid.svg`; all four were then replaced (`Amp` by the press kit's app icon, `Droid` by Factory's own icon, `Pi` by Simple Icons, `Omp` by the
    Oh My Pi repository's own icon), so none of the copied path data is in the tree any more (see `frontend/src/assets/agent-logos/MANIFEST.md`).
  - The other icons in that file re-export `@lobehub/icons` and were **not** copied.
- Files taken (ported from TSX to JSX at the same commit):
  - `clients/gui-app/src/components/epic-canvas/renderers/terminal-connection-overlay.tsx` — the overlay of a lost terminal
    → `frontend/src/components/console/ConnectionOverlay.jsx`.
    Still upstream's there: the `lost` state, the `role` / `aria-live` pair and the overlay's class skeleton.
    The lost-state sentence was copied too and later rewritten (V2-F-3), and the `ended` state is Nabla's. The `reconnecting` and
    `recovering` states with their two progress labels were copied and later removed. Its `ReportIssueAction` was **not** copied.
  - `terminal-tile-xterm.tsx`, the drop-zone logic and the store wiring were **not** copied.
- No longer in the tree: the split-pane logic of the terminal grid (`stores/epics/canvas/tile-tree.ts` with its constants,
  `canvas/resize-handle-sizes.ts`, `canvas/split-container.tsx` and `canvas/resize-handle.tsx`, ported on 2026-09-04 as `lib/tileTree.js`,
  `console/SplitContainer.jsx` and `console/ResizeHandle.jsx`). Its size maths came from Paseo (https://github.com/getpaseo/paseo, Apache-2.0)
  through Traycer. The grid was replaced by the session view on 2026-12-23 (D790) and all three files were deleted, so the Paseo section
  that stood here was removed with them.

```
MIT License

Copyright (c) 2026 Traycer AI

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Commit `7b3bd09687a6ae4d923d2e1dc1ce3d268214915d` (2026-09-30)

- Source: https://github.com/traycerai/traycer
- Commit: `7b3bd09687a6ae4d923d2e1dc1ce3d268214915d` (committed 2026-09-30T12:46:30Z; read through the GitHub API. A sprint clones it shallowly into a scratch folder only when it copies a file)
- License file checked: `LICENSE` at the repository root of this commit (MIT, Copyright (c) 2026 Traycer AI), identical to the license text above; no other license file in the tree (`git/trees/<sha>?recursive=1`, not truncated; checked 2026-10-01)
- Files taken (one line per sprint, added in the same commit as the copied file; the header comment of each copied file points to this document):
  - ux03: _none yet_
  - ux04: _none yet_
  - ux05: _none yet_
  - Usage bar: `clients/gui-app/src/lib/rate-limits/tightest-window.ts` (`isTighterRateLimitWindow`, rewritten with its comment as `isTighterWindow`, and `tightestRateLimitWindow`, written again as the loop `tightestWindow`) and the rule of `windowPercentValueText` in `clients/gui-app/src/lib/rate-limits/status-bar-window-text.ts` (the remaining percentage is the complement of the rounded used one, with its 33.4% example), kept in `percentText` and the comment of `displayedPercent`; all in `frontend/src/lib/usageBar.js`. Both paths are under `clients/gui-app/`, and the tree has no other license file.
  - Find and command palette: `clients/gui-app/src/lib/find-engine/find-text.ts` (`findTextMatches`), `clients/gui-app/src/lib/find-engine/range-highlighter.ts` (`RangeHighlighter`, `getHighlights`) and `clients/gui-app/src/lib/find-engine/find-engine.ts` (`FindEngine`, `isFindEngineSupported`), rewritten in JavaScript in `frontend/src/lib/findEngine.js` (the highlight names are fixed and painted by `index.css` instead of an injected style, and `FindEngine` gained `setActive`). The three paths are under `clients/gui-app/`, and the tree has no other license file. The in-chat find that used the highlighter and the engine was removed later, and the two went with it (with their `index.css` rules), so `frontend/src/lib/findEngine.js` now keeps only `findTextMatches`, which the terminal find calls.
- Studied for behavior only, nothing copied: usage bar: `clients/gui-app/src/lib/dom/visible-interval.ts` (an interval that sleeps while the page is hidden; `frontend/src/lib/liveData.js` already does the same with its own code). find and command palette: `clients/gui-app/src/lib/commands/{types,grouping,scopes}.ts` and `components/command-palette/command-palette-shell.tsx` (the shape of the palette items, group headers and recent items), `components/chat-search/chat-search-panel.tsx` and `lib/chat-search/chat-search-results.ts` (title matches first, message text from two letters, a debounce), `components/layout/find-in-page-bar.tsx`, `stores/notifications/needs-you-items.ts` with `components/layout/tabs/side-strip/side-strip-needs-you.tsx` and `components/layout/tabs/tab-waiting.ts`, `lib/notifications/notification-chime.ts` (wake the audio on the first user action; sound only when a notification went out), `components/layout/tabs/side-strip/agent-meter.tsx`, `components/chat/composer/profile-rate-limit-switch-banner.tsx` with `use-profile-rate-limit-switch-prompt.ts`, `components/chat/chat-usage-dialog.tsx` with `components/usage-analytics/usage-turn-drilldown.tsx` and `lib/usage-analytics/cost-format.ts`, `epic-canvas/renderers/terminal-tile-find-adapter.ts` and `lib/layout/layout-presets.ts` (the idea of a compact default with a Detailed step), behaviour only, written again in `frontend/src/lib/` and `frontend/src/components/`; nothing else was copied. `lib/find-engine/find-blocks.ts` and `searchable-text.ts` were read next to the find engine but not copied (the skip attribute name comes from `find-engine.ts` itself). A token-level comparison on 2026-10-28 (D511 revision) found no copied code in the two files written after `notification-chime.ts` and `terminal-tile-find-adapter.ts`, so neither carries an upstream header or a `NOTICE` row: `frontend/src/lib/runNotify.js` (Traycer plays wav files, Nabla synthesizes its two notes; its `installChimeWarmup` uses the same self-removing `pointerdown` / `keydown` capture listeners, an idiom that also appears in unrelated Traycer and Orca code) and `frontend/src/components/TerminalFind.jsx` with `frontend/src/lib/termFind.js` (Traycer searches with `@xterm/addon-search`, Nabla reads the xterm buffer itself). A later sprint adds its own entry here when it studies a file without copying it.

## Orca (MIT)

- Source: https://github.com/stablyai/orca
- Commit: `7d27c841b4d032e2f9220f7b2c8924e152419a9a` (shallow clone, 2026-09-04)
- License file checked: `LICENSE` at the repository root (MIT, Copyright (c) 2026 Lovecast Inc.)
- Files taken (copied as-is, file name = harness catalog id):
  `src/shared/agent-icons/{amp,ante,antigravity,aug,autohand,cline,codebuff,command-code,continue,copilot,crush,cursor,devin,droid,gemini,goose,grok,hermes,kilo,kimi,kiro,mimo-code,mistral-vibe,openclaude,openclaw,opencode,prime-agent,qwen-code,rovo,trae}.png`
  → `frontend/src/assets/harness/<id>.png` (30 files), moved on 2026-10-25 to `frontend/src/assets/agent-logos/image/<id>.png`. Four of the 30 are still shipped
  (`codebuff`, `crush`, `mimo-code`, `openclaude`; the first three with a transparent ground since 2026-12-23); the other twenty-six were replaced by
  Simple Icons, official-kit or vendor-repository files and deleted (see `frontend/src/assets/agent-logos/MANIFEST.md`). The marks themselves belong to their owners.
- The harness catalog `registry/harnesses.json` was initially seeded from Orca's agent list (D106) and later rewritten directly from each vendor's official CLI documentation (`source: "official"`, with `docs_url` on every entry; `scripts/import_orca_harnesses.py` was removed).

```
MIT License

Copyright (c) 2026 Lovecast Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Commit `d74388f8a2dad2bd4bbfe3b937aba66e6648258b` (2026-09-30)

- Source: https://github.com/stablyai/orca
- Commit: `d74388f8a2dad2bd4bbfe3b937aba66e6648258b` (committed 2026-09-30T13:47:16Z; read through the GitHub API. A sprint clones it shallowly into a scratch folder only when it copies a file)
- License file checked: `LICENSE` at the repository root of this commit (MIT, Copyright (c) 2026 Lovecast Inc.), identical to the license text above (checked 2026-10-01). The tree also holds other license files: `mobile/packages/expo-two-way-audio/LICENSE`, `resources/licenses/ripgrep/LICENSE-MIT` and `docs/site/THIRD_PARTY_NOTICES.md`. A sprint that copies a file confirms its path is not under one of them before it adds its line.
- Files taken (one line per sprint, added in the same commit as the copied file; the header comment of each copied file points to this document):
  - ux06: _none yet_
  - Usage bar: `src/shared/usage-percentage-display.ts` (`clampUsedPercent`, and `getDisplayedUsagePercentage` as `displayedPercent`), `src/shared/rate-limit-reset-format.ts` (`formatResetDuration`, `formatResetCountdown`, and `getResetCountdownNextTickDelay` as `resetCountdownNextTickDelay`), `src/renderer/src/lib/window-label-formatter.ts` (`formatWindowLabel`, and `formatRateLimitWindowChipLabel` as `windowChipLabel`) and `src/renderer/src/components/status-bar/usage-roster-row-state.ts` (`getUsageRosterRowState`: the row kinds and the order of the checks in `rowState`, whose labels and failure reasons were rewritten later), rewritten in JavaScript in `frontend/src/lib/usageBar.js`; and `src/renderer/src/hooks/useResetCountdownClock.ts`, rewritten as the `useResetClock` hook inside `frontend/src/components/app/SidebarUsage.jsx`. Every path is under `src/`, none under the other license files listed above.
  - Find and command palette: _nothing copied_ (behaviour only, see below)
- Studied for behavior only, nothing copied: usage bar: `src/main/rate-limits/claude-oauth-usage-error.ts` (how `Retry-After` is read as seconds or an HTTP date and capped at 24 hours) and `src/main/rate-limits/service/service-fetch-policy.ts` (`isRetryAfterActive`), both written again in Python in `backend/usage.py`; the layout of `UsageRosterPanel.tsx` (worst first, a bar per window, a link to the details) and its helpers `getTightestUsageSection`, `providerMaxUsed` and `soonestResetLabel` (the highest used percentage as the sort key, the soonest reset; `usageBar.js` keeps the name `providerMaxUsed`, but its bodies are its own and its tightest window follows Traycer's comparator). find and command palette: `src/renderer/src/attention/agent-attention-policy.ts` and `src/main/notifications/notification-delivery-service.ts` (do not notify for what the user is looking at), `src/shared/notification-burst-cooldown.ts` (a five-second cooldown per key and at most fifty recent keys) and `src/renderer/src/components/TerminalSearch.tsx` with `terminal-search-safe-find.ts` (the shape of the terminal find bar), behaviour only, written again in `frontend/src/lib/runNotify.js` and `frontend/src/components/TerminalFind.jsx`; nothing was copied. `runNotify.js` keeps the two numbers of `notification-burst-cooldown.ts` (five seconds, fifty keys) with its own code. A token-level comparison on 2026-10-28 (D511 revision) found no copied code in either file, so neither carries an upstream header or a `NOTICE` row. A later sprint adds its own entry here when it studies a file without copying it.

### Commit `821ff9a9b7b551156e53042bc3fc638972a7a7e4` (2026-10-28)

- Source: https://github.com/stablyai/orca
- Commit: `821ff9a9b7b551156e53042bc3fc638972a7a7e4` (committed 2026-10-28T15:02:46Z; shallow clone into a scratch folder outside the repository and every worktree, read with `git show`; nothing was checked out into this repository)
- License file checked: `LICENSE` at the repository root of this commit (MIT, Copyright (c) 2026 Lovecast Inc.), identical to the license text above (checked 2026-10-29). The tree also holds other license files: `docs/site/THIRD_PARTY_NOTICES.md`, `mobile/packages/expo-two-way-audio/LICENSE`, `resources/licenses/ripgrep/LICENSE-MIT` and `resources/licenses/shadcn/LICENSE-MIT`; none of the files read below is under them.
- Files taken: _none_ (behaviour only, see below)
- Studied for behavior only, nothing copied: remote hosting (plan only, no code): how the Orca relay pairs a client with a host, admits both sides and carries end-to-end encrypted traffic, and under which identity the host runs agents. Read: `docs/site/content/docs/remote-servers.mdx` and `docs/site/content/docs/mobile.mdx`; `src/shared/mobile-relay-pairing-offer.ts`, `src/shared/mobile-e2ee-v2-contract.ts`, `src/shared/paired-e2ee-v2-key-schedule.ts`, `src/shared/mobile-e2ee-v2-framing.ts`, `src/shared/paired-e2ee-client-handshake.ts`, `src/shared/device-key-proof.ts` and `src/shared/device-key-registration-contract.ts`; `src/main/runtime/e2ee-keypair.ts`, `src/main/runtime/host-challenge-envelope.ts`, `src/main/runtime/mobile-cloud-relay/relay-host-proof.ts`, `src/main/runtime/runtime-rpc/runtime-rpc-websocket-dispatch.ts`, `src/main/runtime/runtime-rpc/runtime-rpc-mobile-method-allowlist.ts`, `src/main/runtime/runtime-rpc/runtime-rpc-mobile-method-routing.ts` and `src/main/runtime/runtime-rpc/runtime-rpc-device-key-registration.ts`, with `src/main/runtime/rpc/e2ee-channel.ts`, `src/main/runtime/rpc/device-key-auth.test.ts` and `mobile/rpc-foundation/live-probe/settings-get-reply-probe.mts` (read on 2026-10-29 after a review asked how the first device-key registration is authenticated: the pairing offer's device token travels only inside the end-to-end encrypted `e2ee_auth` message, so the relay never sees it); `cloud/apps/relay/src/relay-token-verifier.ts`, `cloud/packages/relay-contract/src/host-proof-transcript.ts`, `cloud/packages/relay-contract/src/credential-messages.ts` and `cloud/packages/relay-contract/src/splice-state-machine.ts`. Nabla's own design describes that behaviour in its own words and proposes a design to be written from scratch; no code, text or test vector was copied. A later sprint that implements it adds its own entry here, and follows D511 if it ever copies a file.

### Installed build 1.4.246 (2026-11-02)

- Source: https://github.com/stablyai/orca, the app installed on this PC (`resources/app.asar` read in a scratch folder outside the repository and every worktree; nothing was installed or changed)
- License file checked: `LICENSE` inside `app.asar` (MIT, Copyright (c) 2026 Lovecast Inc.), identical to the license text above (checked 2026-11-03)
- Files taken: _none_ (behaviour only, see below)
- Studied for behavior only, nothing copied: web-tab-engine (D554): how the built bundles `out/main/index.js`, `out/preload/index.js` and `out/renderer/assets/agent-tab-shortcut-launch-*.js` show a page and let agents drive it: the `<webview>` guest and its `will-attach-webview` settings, `Page.startScreencast` with an acknowledged binary frame stream, mouse, key and text input sent back as `Input.dispatch*`, the local CDP proxy in front of `webContents.debugger`, and accessibility-tree refs. Written from scratch in Python and JavaScript in `backend/web_engine/chromium.py`, `backend/web_engine/engine.py`, `backend/web_engine/stream.py`, `backend/web_engine/agent.py`, `frontend/src/features/browser/engineBrowser.js` and `frontend/src/features/browser/PageSurface.jsx`; those files use the public Chrome DevTools Protocol, and no code or text was copied.

### Commit `152815e8a2994085fb02c4eb3713254c0a393510` (2026-12-04)

- Source: https://github.com/stablyai/orca
- Commit: `152815e8a2994085fb02c4eb3713254c0a393510` (committed 2026-12-04T11:33:04Z; three files read in a scratch folder outside the repository and every worktree)
- License file checked: `LICENSE` at the repository root of this commit (MIT, Copyright (c) 2026 Lovecast Inc.), identical to the license text above (checked 2026-12-05). None of the files read is under the tree's other license files.
- Files taken: _none_ (behaviour only, see below)
- Studied for behavior only, nothing copied: answering an agent's question from Inbox (D730): `src/renderer/src/components/bots/items/BotItemQuickReplyRows.tsx`, `BotItemQuestionLines.tsx` and `BotItemQuestionStep.tsx` (the recommended answer on top, a number key for each answer, several picks sent together). Written anew in `frontend/src/components/inbox/AgentsWaiting.jsx` and `frontend/src/lib/agentsWaiting.js`.

## Hermes Agent by Nous Research (MIT) — provider aliases

- Source: https://github.com/NousResearch/hermes-agent
- Commit: `a938f00f0f3cdf00fdb93d9a82a9ae447e9b857f` (read 2026-10-29; the copied table was compared entry by entry with that commit — 78 entries, identical)
- License checked: `LICENSE` at the repository root of that commit (MIT, Copyright (c) 2025 Nous Research); the repository has no NOTICE file.
- Code taken:
  - `hermes_cli/auth.py` — the provider alias dictionary `_PROVIDER_ALIASES` (alias → canonical provider id), copied as data without edits
    → `backend/agent_billing.py` (`HERMES_PROVIDER_ALIASES`). It is used only to read which provider a Hermes run would use when Nabla decides
    whether that run is billed per use (D527).
- Studied for behavior only (no code taken): `hermes_cli/auth.py` `resolve_provider` and the provider registry's `auth_type` values,
  `hermes_cli/_parser.py` (long-option abbreviation, `--provider`, `--ignore-user-config`, `--safe-mode`), `hermes_cli/main.py`
  (`_scan_profile_flag`, `_apply_safe_mode`, `_apply_user_config_bypass`, `HERMES_INFERENCE_PROVIDER`) and `hermes_cli/profiles.py`
  (`normalize_profile_name`, `get_profile_dir`). `backend/agent_billing.py` follows these rules in its own code.
- Trademark note: as in the vendor mark section, the Hermes and Nous Research names stay with Nous Research.

```
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## deepseek-harness (dsh) by DeepSeek (MIT)

- Source: https://github.com/deepseek-ai/deepseek-harness. The dsh CLI is its npm package `@deepseek-ai/dsh`, built from `apps/cli`
  (the package metadata names `git+https://github.com/deepseek-ai/deepseek-harness.git`, directory `apps/cli`).
- Version studied: `@deepseek-ai/dsh` `0.1.1-rc.2`, installed from npm and run on 2026-08-25 and 2026-08-26 (`dsh --profile headless --dump-config`,
  `--help`, the shipped `config/agent-presets/` and the README of the `dsh-agent-presets` package installed with it).
- License checked: https://github.com/deepseek-ai/deepseek-harness/blob/master/LICENSE (MIT, Copyright (c) 2026 DeepSeek), read at commit
  `22ddee3792402c3e70ec5f86a63c3e3e895a2f60` on 2026-10-28; `npm view @deepseek-ai/dsh@0.1.1-rc.2 license` answers `MIT`, and the `LICENSE` of a
  newer installed package (`0.2.0-rc.2`) is the same file.
- What Nabla takes (no dsh source file was copied whole):
  - `backend/dsh_presets.py` turns dsh's shipped agent presets (`config/agent-presets/<id>/agent.cordis.yml` of the installed package) into headless
    patches by carrying each preset's own lines over unchanged. The preset files are read from the user's dsh installation at run time and are not in
    this repository. The module also follows dsh's preset id rule, file names (`agent.cordis.yml`, `preset.yml`, `skills/`), preset-root order and patch
    grammar (`applyEntryPatches`), names dsh packages, keeps the shipped Chinese preset names as vendor text, and quotes sentences of the
    `dsh-agent-presets` README and one dsh boot error in its comments.
  - `backend/harness.py` keeps dsh's default `system-prompt` persona sentence word for word as its fallback (`_PERSONA_FALLBACK`), the names of dsh's
    permission presets (`PERMISSIONS`), the plugin row ids its patches override (`agent-default-model`, `sandbox-policy`, `system-prompt`), the
    `@deepseek-ai/dsh-mcp-client` row, the dsh package-name prefixes it groups plugins by, and one sentence of `dsh --profile headless --help`.

```
MIT License

Copyright (c) 2026 DeepSeek

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Hermes Agent by Nous Research (MIT) — vendor mark

- Source: https://github.com/NousResearch/hermes-agent (listed at https://github.com/NousResearch/hermes-agent/tree/main/assets)
- Commit: `4d69f0a131340e0cd8a0f44998e92599b2992a01` (downloaded and re-verified 2026-10-16)
- License file checked: `LICENSE` at the repository root (MIT, Copyright (c) 2025 Nous Research); it has no NOTICE file and no exclusion for assets.
- Files taken (byte for byte, no edits):
  - `assets/nous-girl-black.svg` (118,169 bytes, SHA-256 `d105c5357560610b0d5357b0311e89f814ea7b5e86203d922a3386572c8e66ef`)
    → `frontend/src/assets/agent-logos/image/hermes-nous-girl-black.svg` (light theme)
  - `assets/nous-girl-white.svg` (139,596 bytes, SHA-256 `d84d87421e321d94bb210f914e6fd55307e045655ab122446547f516d3aaf06e`)
    → `frontend/src/assets/agent-logos/image/hermes-nous-girl-white.svg` (dark theme)
  - These are the same artwork as the app icon (`assets/icon-master.svg`, `icon-master-dark.svg`, also the site favicon) without its rounded
    background, so the mark sits in Nabla's neutral avatar frame like the other vendor marks. The app-icon files were bundled first and replaced
    on 2026-10-16; they are no longer in the tree.
  - Used through `frontend/src/components/AgentLogo.jsx` (manifest key `hermes`) only to identify agents that run Hermes Agent. They moved from
    `frontend/src/assets/vendor-logos/` on 2026-10-25 (`git mv`, bytes unchanged).
- Trademark note: the MIT license covers these files; the Hermes and Nous Research names and marks stay with Nous Research. The Nous Research
  Terms of Service (https://portal.nousresearch.com/terms, updated 2026-09-28, §12.1) reserve trade names and trademarks and prohibit commercial or
  promotional distribution of "Nous Research Materials" without written permission. Nabla shows the mark unmodified, only to label Hermes agents, with no
  claim of endorsement. Ask Nous Research before using it in promotion or a paid product.

```
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## DeepSeek — vendor mark

- Source: https://github.com/deepseek-ai/DeepSeek-V2 (`figures/badge.svg`; DeepSeek's READMEs embed the same artwork)
- Commit: `ec98ee3cbffc32104cd55dba8af884b3d772602a` (downloaded and re-verified 2026-10-16)
- File taken: the whale image embedded (as a base64 `data:image/svg+xml` image) in `figures/badge.svg`
  (badge 6,179 bytes, SHA-256 `5edf5f4cb88edadf3df7ebc167022b1ef281c99a7f2f3214db91162e4644e258`), decoded without edits
  → `frontend/src/assets/agent-logos/image/deepseek-whale.svg` (3,702 bytes, SHA-256 `2b3c51d3fd2b67fbdef7efb1c4609f27b69d645627c2fd4fdd94ffb7bea2b0e2`; moved
  from `frontend/src/assets/vendor-logos/` on 2026-10-25, bytes unchanged).
  Used through `frontend/src/components/AgentLogo.jsx` (manifest key `deepseek`) for the `deepseek` provider and the `dsh` harness (it replaced an inline copy of the same
  whale shape taken earlier from `@lobehub/icons-static-svg`, which had no record here).
  Chat draws the same path in the same colour from `runtime/apps/web/src/nabla/harnessLogos.tsx` (since 2026-12-27, D880), for the DeepSeek agent that Nabla starts itself.
- License and terms checked: `LICENSE-CODE` is MIT (Copyright (c) 2023 DeepSeek, text below). `LICENSE-MODEL` §8
  (https://github.com/deepseek-ai/DeepSeek-V2/blob/main/LICENSE-MODEL) says nothing in it permits use of DeepSeek's trademarks, trade names or logos or
  suggests endorsement, and the Terms of Use §5.2 (https://cdn.deepseek.com/policies/en-US/deepseek-terms-of-use.html, served as the Korean version updated
  2025-04-28) prohibit using DeepSeek's logos and brand elements without permission. **No logo grant exists**: Nabla's use rests only on nominative use —
  the unmodified whale identifies agents that run DeepSeek models or the DeepSeek harness (`dsh`), with no claim of endorsement. Before a public or
  commercial release, get DeepSeek's written permission or replace the mark with Nabla's neutral icon (never a letter).

```
MIT License

Copyright (c) 2023 DeepSeek

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Agent logos (Simple Icons, OpenAI, Kimi and vendor repositories)

The agent, bot, model-provider and model logos of the web UI, and the marks of the apps in the Apps catalog and of the tools that experts use, live in `frontend/src/assets/agent-logos/`. For every logo the source URL, the pinned commit or version, the SHA-256, the
license and the terms are in [`frontend/src/assets/agent-logos/MANIFEST.md`](frontend/src/assets/agent-logos/MANIFEST.md) (machine-readable twin `MANIFEST.json`, checked by
`tests/governance/test_agent_logos.py`). What was copied, and under which license:

- **TypeSafe AI** (MIT, Copyright (c) 2026 TypeSafe AI). The unmodified [light](https://github.com/typesafe-ai/n8n-nodes-typesafe-ai/blob/ee25052e4ea5d0c25bd7a598f0a495812f0d2e62/nodes/TypeSafeAi/typeSafeAi.svg) and [dark](https://github.com/typesafe-ai/n8n-nodes-typesafe-ai/blob/ee25052e4ea5d0c25bd7a598f0a495812f0d2e62/nodes/TypeSafeAi/typeSafeAi.dark.svg) marks from `typesafe-ai/n8n-nodes-typesafe-ai` are `image/typesafe-light.svg` and `image/typesafe-dark.svg`. The MIT text below applies.
- **Artificial Analysis**. The [official symbol](https://artificialanalysis.ai/img/brand-kit/icon.svg) is `image/artificial-analysis.svg`, used unchanged to identify the service under the [brand kit guidelines](https://artificialanalysis.ai/brand-kit/).
- **Perplexity**. [The mark](https://github.com/simple-icons/simple-icons/blob/16.35.0/icons/perplexity.svg) is `mark/perplexity.svg` from Simple Icons 16.35.0, CC0-1.0, with no separate license entry.
- **Simple Icons 16.35.0** (CC0-1.0) — `mark/{claude,claude-code,mistral,qwen,cursor,opencode,ollama,openrouter,copilot,cline,trae,pi}.svg`, byte for byte from the `simple-icons` npm
  package (integrity `sha512-TCfl/2+GTrx0nCo4pEWGvxhOb8c6NsqOU1OpwjtF4lwJAthB8IYVD0fuIMjLMg6JFuG1YBO0t1iETQqJLqkoJA==`) and checked against
  https://github.com/simple-icons/simple-icons/tree/16.35.0. CC0 asks for no notice and is recorded for traceability, with one exception: `mark/copilot.svg` (`githubcopilot`) is GitHub's own
  Octicons artwork (`copilot-24`, in https://github.com/primer/octicons since 2022), which the Simple Icons data lists as MIT, so GitHub's copyright notice and the MIT permission text below
  apply to that file (notice read at https://github.com/primer/octicons/blob/main/LICENSE on 2026-10-25: "Copyright (c) 2026 GitHub Inc."). Simple Icons' `DISCLAIMER.md` adds that CC0 does
  not waive trademark rights and that CC0 for the package does not mean every icon in it is CC0.
  `mark/{baidu,bytedance,meta,minimax,naver,nvidia,tencent-hy,z-ai}.svg` (2026-12-23, makers of models that run on this computer) come from the same package and tag. The Simple Icons data gives none of them
  a license entry of its own except `minimax`: MiniMax confirmed there that the file follows its design guidelines and kept its trademark and copyright
  (https://github.com/simple-icons/simple-icons/pull/13982#issuecomment-3531627803).
  `mark/hugging-face.svg` and `mark/apps/{airtable,atlassian,calendly,circleci,clickup,cloudflare,digitalocean,dropbox,figma,gitlab,intercom,make,miro,mixpanel,neon,netlify,new-relic,paypal,posthog,prisma,railway,resend,sentry,square,stripe,todoist,typeform,webflow,wix,zapier}.svg`
  (2026-12-05, the official apps of `backend/app_directory.json`) are byte for byte the files of the same tag on GitHub; the Simple Icons data gives none of them a license entry of its own.
  `mark/apps/{alphaxiv,basecamp,better-stack,brandfetch,brevo,brex,buffer,buildkite,cal-com,chartmogul,clerk,clickhouse,cloudinary,coderabbit,contentful,datadog,deepl,evernote,expensify,expo,fiverr,fly-io,framer,godaddy,grafana-cloud,help-scout,hostinger,kit,lottiefiles,lucid,mailchimp,mapbox,mermaid,paddle,padlet,plane,planetscale,playmcp,postman,razorpay,revenuecat,roboflow,sanity,shortcut,socket,sonos,storyblok,ticktick,trello,vimeo,wetransfer,wistia,wordpress-com}.svg`
  (2026-12-25, more official apps of the same list) are byte for byte the files of the same package; the Simple Icons data gives none of them a license entry of its own except `sanity`, which it lists as MIT: Copyright (c) 2026 Sanity.io, https://github.com/sanity-io/logos (notice read on 2026-12-25); the MIT permission text below applies to that file.
  `mark/tools/{audacity,bigquery,blender,databricks,davinci-resolve,elevenlabs,ffmpeg,freecad,gdal,gimp,godot,google-earth-engine,gurobi,houdini,inkscape,kicad,krita,latex,octave,openscad,pandoc,qgis,quarto,r,sagemath,snowflake,sympy,zotero}.svg`
  (2026-12-24, tools that experts use) are byte for byte the files of the same tag on GitHub. The Simple Icons data gives seven of them a license entry of its own, so each is credited here. Simple Icons
  redrew these seven logos as one-colour icons; Nabla copies its files unchanged:
  - `mark/tools/gimp.svg`: the GIMP logo by Aryeom (2024), https://gitlab.gnome.org/GNOME/gimp-data/-/blob/e62f1905dcef7ec831ea6c052bb035eb37eaa69e/images/logo/gimp-logo-unicolor.svg,
    under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/).
  - `mark/tools/godot.svg`: the Godot Engine logo, (c) 2017 Andrea Calabró, https://godotengine.org/press/, under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).
  - `mark/tools/inkscape.svg`: the Inkscape logo by Andrew Michael Fitzsimon, https://inkscape.org/about/branding/, under CC BY-SA 3.0 (https://creativecommons.org/licenses/by-sa/3.0/).
  - `mark/tools/kicad.svg`: the KiCad logo by the KiCad project, https://www.kicad.org/about/kicad/. The Simple Icons data lists GPL-3.0-or-later; https://www.kicad.org/about/licenses/ offers the images of
    that site under a choice of the GPL 3 or later and CC BY 3.0 or later, and Nabla uses CC BY (https://creativecommons.org/licenses/by/3.0/).
  - `mark/tools/pandoc.svg`: the logo by the authors of https://github.com/tarleb/pandoc-logo, under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/). It is not an official logo of Pandoc.
  - `mark/tools/r.svg`: the R logo, (c) 2016 The R Foundation, https://www.r-project.org/logo/, under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/).
  - `mark/tools/sagemath.svg`: the SageMath logo by SageMath, https://github.com/sagemath/artwork/blob/dc51186a48f46ac9ff29e453491b8daf4c52ca15/sage-logo-2018.svg, under CC BY-SA 4.0
    (https://creativecommons.org/licenses/by-sa/4.0/).
- **App brand assets** (official kits and brand pages, retrieved 2026-11-04, Notion and Slack 2026-11-05; unmodified files; each shown only to identify its integration in the Apps catalog, with
  no claim of endorsement or affiliation; the marks are trademarks of their owners and none of these files is open source):
  - **GitHub brand toolkit** — `image/github-invertocat-black.svg` (light theme) and `image/github-invertocat-white.svg` (dark theme), entries `GitHub Logos/SVG/GitHub_Invertocat_Black.svg` and
    `GitHub_Invertocat_White.svg` of https://brand.github.com/GitHub_Logos.zip (SHA-256 of the zip `e2a67d6cc51d990a52c46c1cf6bcab688db4830982174bca50e0be7a5c2f3194`). Terms:
    https://brand.github.com/foundations/logo ("Show integration: Use a permitted GitHub logo to inform others that your project integrates with GitHub.").
  - **Linear brand assets** — `image/linear-logo-dark.svg` (light theme) and `image/linear-logo-light.svg` (dark theme), entries `logo-dark.svg` and `logo-light.svg` of
    https://static.linear.app/design-assets/Linear-Brand-Assets.zip?v=3 (SHA-256 of the zip `94e12fb9c93933e85e2e81cfeb535636ae535a82303fe9ee355e93cd35cc920a`). Terms: https://linear.app/brand.
  - **Notion brand assets** — `image/notion-logo-block-main.svg` (light theme) and `image/notion-logo-block-sticker-white.svg` (dark theme), entries
    `notion-logos-2024/SVG/notion-logo-block-main.svg` and `notion-logo-block-sticker-white.svg` of `notion-logos-2024.zip` (SHA-256 of the zip
    `085af4d63596fe35bf0d9215a3d86ec1db2674702f483548f09b2484273820e4`), offered on https://notion.notion.site/Logos-6331ef1fc18241f8bae8a4b923b05ce4. Terms:
    https://notion.notion.site/Notion-Trademark-Usage-Guidelines-9826313c686a4f6e9d8a48347162714b ("Please only use the Notion Marks for which you are approved for use in the Brand Guidelines
    or other written agreement with Notion."). No written agreement was obtained; shown by the Nabla owner's decision of 2026-11-05 (D583). Attribution: "Notion and the Notion logo are
    trademarks of Notion Labs, Inc." It replaces the Simple Icons mark (`mark/notion.svg`, CC0-1.0), which is no longer in the tree.
  - **Slack Media Kit** — `image/slack-icon-rgb.png`, the file `SLA-Slack-icon-RGB.png` (1600 x 1600, 38,523 bytes) of the "Slack Media Kit Logos" collection
    https://salesforce.widencollective.com/c/yn6bxnam that https://slack.com/media-kit links. Terms: https://slack.com/terms-of-service/slack-brand ("Most uses require a specific written
    license"). No written license was obtained; shown by the Nabla owner's decision of 2026-11-05 (D583). Attribution: "Slack is a trademark and service mark of Slack Technologies, Inc.,
    registered in the U.S. and in other countries."
  - **Google Drive logo** — `image/google-drive-logo-2026.png` from
    https://www.gstatic.com/images/branding/productlogos/drive_2026/v2/web-64dp/logo_drive_2026_color_2x_web_64dp.png, linked by https://developers.google.com/workspace/drive/api/guides/branding
    ("You don't need pre-approval to use the Google Drive logo"). Attribution: "Google Drive is a trademark of Google Inc. Use of this trademark is subject to Google Permissions."
  - **Supabase brand assets** — `image/supabase-icon-green.svg` from https://supabase.com/brand-assets/supabase-icon-green-transparent.svg. Terms: https://supabase.com/brand-assets ("Use the Supabase
    logos only to refer to Supabase. Do not change the files or the logo colors.").
  - **Vercel brand assets** — `image/vercel-symbol-black.svg` (light theme) and `image/vercel-symbol-white.svg` (dark theme) from https://vercel.com/geist/brands/assets/. Terms:
    https://vercel.com/geist/brands. Attribution required wherever the mark is shown: "Vercel, the Vercel design, Next.js and related marks, designs and logos are trademarks or registered
    trademarks of Vercel, Inc. or its affiliates in the US and other countries."
  - Until 2026-11-05 Slack, Playwright and Filesystem showed a letter monogram because their owners' terms ask for a written license (Slack, Microsoft) or the server has no mark of its own
    (Filesystem). The Nabla owner then decided to show the real marks without that license (D583): Slack and Notion above, Playwright and the Model Context Protocol mark (for Filesystem)
    under the vendor repositories below.
- **Pictures of the official apps** (2026-12-25, unmodified files from each maker's own brand page or repository; each shown only to identify its app in Connect Apps, with no claim of endorsement;
  the marks are trademarks of their owners):
  - **Airwallex** — `image/apps/airwallex.svg` from https://github.com/airwallex/airwallex-marketplace/blob/9e1c761b1520a613859f4856eb692526c47b656f/plugins/airwallex-agentos/assets/icon.svg.
    Apache-2.0 (airwallex/airwallex-marketplace, root LICENSE).
  - **Amplitude** — `image/apps/amplitude.svg` from https://github.com/amplitude/mcp-marketplace/blob/9d1ff43595c485c5c8f06a64fcdb540d2749a96d/plugins/amplitude/assets/logo.svg. MIT
    (amplitude/mcp-marketplace, root LICENSE). Copyright (c) 2026 Amplitude, Inc.
  - **Apify** — `image/apps/apify-symbol-200x200.svg` from https://apify.com/img/apify-logo/apify-symbol-200x200.svg. Apify brand page (apify.com/resources/brand), no license text.
  - **Apollo.io** — `image/apps/apollo.svg` from https://github.com/apolloio/apollo-io-cli/blob/f8b377c351948bf3310533a37f7b537eda59abbe/assets/logo.svg. no license file in apolloio/apollo-io-cli; a
    trademark.
  - **Attio** — `image/apps/attio.svg` from https://attio.com/brand/v2/attio-logomark.svg. Attio press kit (attio.com/brand), no license text.
  - **BrowserStack** — `image/apps/browserstack.png` from https://static-assets.browserstack.com/largeStaticAssets/a11y/BrowserStack_Logo_and_Guidelines.zip. BrowserStack logo and guidelines
    (browserstack.com/press), no license text.
  - **Canva** — `image/apps/canva.svg` from https://github.com/canva-sdks/n8n-nodes-canva/blob/5b2b50921d08e13d5cfe430496e45bc9ff7ff2f6/nodes/Canva/icons/canva.svg. no license file in
    canva-sdks/n8n-nodes-canva; a trademark.
  - **Close CRM** — `image/apps/close.svg` from https://github.com/closeio/agent-plugin/blob/3e102297006a4663e65d5fa9b195569843a5c53f/assets/mark.svg. MIT (closeio/agent-plugin, root LICENSE).
    Copyright (c) 2026 Close.
  - **Context7** — `image/apps/context7.svg` from https://context7.com/brand/context7-icon-green.svg. Context7 brand assets (context7.com/brand, "Logos, wordmarks and colors for using Context7 in your
    own work"); no license text.
  - **Craft** — `image/apps/craft.png` from https://github.com/lukilabs/craft-cursor-plugin/blob/2eb50bd1229d94efa44822151c8cf7f408dde024/assets/logo.png. MIT (lukilabs/craft-cursor-plugin, root
    LICENSE). Copyright (c) 2026 Craft Docs Limited.
  - **Customer.io** — `image/apps/customer-io.svg` from https://github.com/customerio/hermes-plugin/blob/91e35336ebdb9e9f9a5d0fe1845fa6ad023ac623/assets/logo.svg. MIT (customerio/hermes-plugin, root
    LICENSE). Copyright (c) 2026 Peaberry Software, Inc. d/b/a Customer.
  - **Deel** — `image/apps/deel-light.svg` and `image/apps/deel-dark.svg` from https://drive.google.com/drive/folders/1CAqVgkHZmzGb85hdTllE8tEK-Ktge9OO. Deel press folder (deel.com/press), no license
    text.
  - **Exa** — `image/apps/exa.svg` from https://exa.imgix.net/site/brand/exa-logos.zip. Exa brand assets (exa.ai/brand), no license text.
  - **Fathom** — `image/apps/fathom.svg` from https://github.com/fathom-ai/docs/blob/f24afb27059ec2e85680f907058c08d0e4f9be3b/favicon.svg. no license file in fathom-ai/docs; a trademark.
  - **Firecrawl** — `image/apps/firecrawl.svg` from https://www.firecrawl.dev/brand/brand-assets.zip. Firecrawl brand assets (firecrawl.dev/press-brand), no license text.
  - **Fireflies.ai** — `image/apps/fireflies.svg` from https://github.com/firefliesai/n8n-nodes-fireflies/blob/5c81a413c77975f11a5b4ac891b2fc35f4fec7f4/nodes/Fireflies/fireflies.svg. MIT
    (firefliesai/n8n-nodes-fireflies, root LICENSE.md). Copyright 2022 n8n.
  - **freee** — `image/apps/freee.png` from https://github.com/freee/freee-mcp/blob/9a918a0749206d6c124d4815c4aaa879cf4a0830/.claude-plugin/icon.png. Apache-2.0 (freee/freee-mcp, root LICENSE).
  - **Gamma** — `image/apps/gamma.png` from https://github.com/gamma-app/raycast-ext-gamma-color-picker/blob/290c3eb2b56b9e4f7ad75787874826cfb29b210e/assets/icon.png. no license file in
    gamma-app/raycast-ext-gamma-color-picker; a trademark.
  - **Granola** — `image/apps/granola.svg` from https://drive.google.com/file/d/1OWPkmXSl0kpUCbLpJ3uIaTKIfFuvbK-L/view. Granola press folder (the Press link of granola.ai, grano.la/press), no license
    text.
  - **Heroku** — `image/apps/heroku.png` from https://github.com/heroku/heroku-mcp-server/blob/9ae04953b6b3d2f5db4d78198987f28d4d1aa99e/icon.png. Apache-2.0 (heroku/heroku-mcp-server, root
    LICENSE.txt). Copyright (c) 2025 Heroku All rights reser.
  - **Hex** — `image/apps/hex.png` from https://github.com/hex-inc/hex-cursor-plugin/blob/608bb6c6f6b45e9dccd7e4ea309f9afbfa304941/assets/logo.png. no license file in hex-inc/hex-cursor-plugin; a
    trademark.
  - **HeyGen** — `image/apps/heygen.png` from https://github.com/heygen-com/skills/blob/cbb4f89c91d2adb054706d7a0702557ba864a0f5/assets/icon.png. MIT (heygen-com/skills, root LICENSE). Copyright (c)
    2026 HeyGen.
  - **Honeycomb** — `image/apps/honeycomb.png` from https://github.com/honeycombio/agent-skills/blob/82a24b0c45eeb780461b71f1e2f4ed0ef3f213fe/honeycomb/assets/logo-square.png. MIT
    (honeycombio/agent-skills, root LICENSE). Copyright (c) 2025 Honeycomb.io.
  - **incident.io** — `image/apps/incident-io.png` from https://github.com/incident-io/skills/blob/829da67c394378e93e71ff02e6effdd1021aa570/plugins/incident-io/assets/logo.png. MIT
    (incident-io/skills, root LICENSE). Copyright (c) 2026 incident.io.
  - **Jotform** — `image/apps/jotform.svg` from https://github.com/jotform/wordpress-embed-plugin/blob/4a614261f9177b812abcf736252ae0d9935cd25e/src/jotform-block/assets/jotform-logo.svg. no license
    file in jotform/wordpress-embed-plugin; a trademark.
  - **LaunchDarkly** — `image/apps/launchdarkly.svg` from https://github.com/launchdarkly/ldcli/blob/644c49b3eaa49e657ac3ed3927abdc9b9ffa23de/internal/dev_server/ui/public/favicon-osmo-prod.svg.
    Apache-2.0 (launchdarkly/ldcli, root LICENSE). Copyright 2024 Catamorphic, Co.
  - **Lovable** — `image/apps/lovable.svg` from https://lovable.dev/img/logo/lovable-logo-icon.svg. Lovable brand page (lovable.dev/brand), no license text.
  - **Magnific** — `image/apps/magnific.png` from https://media.magnific.com/landings/press/magnific-logos.zip. Magnific press kit (magnific.com/press), no license text.
  - **Mercury** — `image/apps/mercury.svg` from https://github.com/MercuryTechnologies/n8n-nodes-mercury/blob/01892df68517bbaefdd3714a478c3b7e6375e80e/icons/mercury.svg. MIT
    (MercuryTechnologies/n8n-nodes-mercury, root LICENSE). Copyright (c) 2025 Mercury Technologies, Inc.
  - **Metricool** — `image/apps/metricool.png` from https://github.com/metricool/claude-plugin/blob/0b3bc741913318956ba7bab79346ad3437afbced/assets/icon.png. MIT (metricool/claude-plugin, root
    LICENSE). Copyright (c) 2026 Metricool Software S.L.
  - **monday.com** — `image/apps/monday.svg` from https://github.com/mondaycom/antigravity-plugin/blob/a39b475be8972f218ac430acb670cd8d0746f794/assets/logo.svg. MIT (mondaycom/antigravity-plugin, root
    LICENSE). Copyright (c) 2025 monday.com.
  - **MotherDuck** — `image/apps/motherduck.png` from
    https://github.com/motherduckdb/mcp-server-motherduck/blob/181ad176d09993b10d6aa6073810a30fe12623db/src/mcp_server_motherduck/assets/duck_feet_square.png. MIT (motherduckdb/mcp-server-motherduck,
    root LICENSE). Copyright (c) 2024 MotherDuck.
  - **OneSignal** — `image/apps/onesignal.png` from https://github.com/OneSignal/onesignal-agent-plugin/blob/7cb303d116cd8f790894e47fe1d5b22b683d7adf/assets/onesignal-profile.png. MIT
    (OneSignal/onesignal-agent-plugin, root LICENSE). Copyright (c) 2026 OneSignal.
  - **OpenAlex** — `image/apps/openalex.png` from https://github.com/ourresearch/openalex-claude-plugin/blob/c353d8a8744407a91d494888d77985de0f36f77b/.claude-plugin/icon.png. MIT
    (ourresearch/openalex-claude-plugin, root LICENSE). Copyright (c) 2026 Impactstory, Inc. (OpenAlex).
  - **Otter.ai** — `image/apps/otter.svg` from https://public.otter.ai/media-kit/otter+logos.zip. Otter.ai media kit (otter.ai/media-kit), no license text.
  - **PandaDoc** — `image/apps/pandadoc.svg` from https://www.pandadoc.com/press/. PandaDoc press page, no license text.
  - **Pipedrive** — `image/apps/pipedrive.png` from https://github.com/pipedrive/pipedrive-skills/blob/dadf1f11b925341423d3666cb25bdda73c7d33d8/assets/pipedrive-logo.png. Apache-2.0
    (pipedrive/pipedrive-skills, root LICENSE).
  - **Productboard** — `image/apps/productboard.svg` from https://cdn.productboard.com/logos/vessel_color.zip. Productboard media kit (productboard.com/brand), no license text.
  - **Raindrop.io** — `image/apps/raindrop-io.png` from https://github.com/raindropio/skills/blob/748aebef69fd45603155104a22cf17e26a167222/assets/icon.png. MIT (raindropio/skills, root LICENSE).
    Copyright (c) 2026 Rustem Mussabekov.
  - **Read AI** — `image/apps/read-ai.png` from https://www.read.ai/press. Read AI press page, no license text.
  - **Reclaim.ai** — `image/apps/reclaim.png` from https://github.com/reclaim-ai/reclaim-raycast-extension/blob/3dad1e477b76bd554aa7f525522052767e4d4bdf/assets/command-icon.png. no license file in
    reclaim-ai/reclaim-raycast-extension; a trademark.
  - **Shippo** — `image/apps/shippo.png` from https://drive.google.com/drive/folders/1iltxu1lILiaSLNfJK9Z5EkJOm5iTAh2a. Shippo press folder (goshippo.com/newsroom), no license text.
  - **Spline** — `image/apps/spline.png` from https://github.com/splinetool/spline-skills/blob/4c521027684843e28457a07e5181af8252017d9b/assets/logo.png. MIT (splinetool/spline-skills, root LICENSE).
    Copyright (c) 2026 Spline.
  - **Superhuman Docs** — `image/apps/superhuman-docs.png` from https://github.com/superhuman/mcp-docs/blob/d37793090a56a27e474d2ff17f0d782575338666/assets/logo.png. Apache-2.0 (superhuman/mcp-docs,
    root LICENSE).
  - **Superhuman Mail** — `image/apps/superhuman-mail.png` from https://github.com/superhuman/mcp-mail/blob/d997b669ff6abe1869028aaabe35d81391e543d8/assets/superhuman-mail-logo.png. MIT
    (superhuman/mcp-mail, root LICENSE). Copyright (c) 2026 superhuman.
  - **Tally** — `image/apps/tally.svg` from https://tally.so/help/press-kit. Tally press kit, no license text.
  - **Tavily** — `image/apps/tavily.svg` from https://www.tavily.com/logos/tavily-mark-black.svg. Tavily brand page (tavily.com/brand), no license text.
  - **Twelve Data** — `image/apps/twelve-data.svg` from https://twelvedata.com/build/images/brand/12-ocean.zip. Twelve Data brand assets (twelvedata.com/brand-assets), no license text.
  - **Typefully** — `image/apps/typefully.png` from https://github.com/typefully/typefully-plugin/blob/c265cc23771ea290c860146913138aad92acf011/assets/logo.png. MIT (typefully/typefully-plugin, root
    LICENSE). Copyright (c) 2026 Typefully.
  - **Whimsical** — `image/apps/whimsical.png` from https://github.com/whimsicalcode/mcp-server-guide/blob/2a83f227cfa23f5d8d349095b3f5a4e0b23b4fe1/icon-256.png. MIT (whimsicalcode/mcp-server-guide,
    root LICENSE). Copyright (c) 2026 Whimsical.
  - **WorkOS** — `image/apps/workos-light.svg` and `image/apps/workos-dark.svg` from https://workos.com/brand-guidelines. WorkOS brand guidelines, no license text.
  - **ZoomInfo** — `image/apps/zoominfo.svg` from https://github.com/Zoominfo/zoominfo-mcp-plugin/blob/a38957fb1d721d7dc5c5562f9e8e0aec4b183786/assets/zoominfo-logomark-red.svg. MIT
    (Zoominfo/zoominfo-mcp-plugin, root LICENSE). Copyright (c) 2026 ZoomInfo Technologies Inc.
- **Owner-supplied avatars** — `image/grok-bot-avatar.png`, `image/dot-avatar.png` and `image/muse-avatar.png` are the Nabla owner's own images for those personal agents (2026-10-28). No
  third-party rights, no notice needed; listed so every file in the folder has a recorded source.
- **OpenAI brand kit** — `image/openai-blossom-black.svg` and `image/openai-blossom-white.svg` (entries `OpenAI-logos/SVGs/OAI_OpenAI-Blossom_Black.svg` and `OAI_OpenAI-Blossom_White.svg`) from
  https://cdn.openai.com/brand/openai-logos.zip (SHA-256 of the zip `c54e85ab5884228f89f0230dd8effa8d588cad78166fe954135f4afa553222db`, Last-Modified 2026-07-06). Not open source:
  the OpenAI brand guidelines (https://openai.com/brand/) allow the logo only where it directly relates to OpenAI services, exactly as provided, acknowledged as OpenAI's, and never
  recoloured or used as primary branding. Nabla shows the unmodified files only to identify OpenAI-made agents and models.
- **Moonshot AI KIMI brand guide** — `image/kimi-k-light.svg` and `image/kimi-k-dark.svg` (the "K Only" downloads) from https://moonshotai.github.io/Branding-Guide/ ("(c) 2025 KIMI. All rights
  reserved", no license text; contact team@moonshot.ai).
- **xAI (SpaceXAI) brand kit** — `image/grok-logomark-black.svg` (kit entry `SpaceXAI_Grok_Assets/Grok_Logomark_Dark.svg`) and `image/grok-logomark-white.svg` (`Grok_Logomark_Light.svg`) from
  https://data.x.ai/logos/SpaceXAI_Grok_Assets.zip (SHA-256 of the zip `db9129acd4efc4c2202d25afe31b70281a79f8507f75520ab5e6b3356895a7e9`, Last-Modified 2026-07-07), the download of
  https://x.ai/legal/brand-guidelines. Not open source: the guidelines allow the logos only exactly as provided, to refer accurately to xAI or its services, never in an app title, domain name
  or product name and never to imply endorsement.
- **Google Antigravity press kit** — `image/antigravity-icon-full-color.svg` (entry `svg/antigravity-icon__full-color.svg`) from
  https://antigravity.google/assets/image/brand/Google-Antigravity-Press-Kit.zip (SHA-256 of the zip `3378d66703e1018cfac865fbe1b78e14b75843fc21038ba8aff3d8eb1c64e4c8`), offered on
  https://antigravity.google/press. The page states no license; Google's terms apply.
- **Amp press kit** — `mark/amp.svg` (the lettering of the kit's "App Icon", https://ampcode.com/app-icon.svg) from https://ampcode.com/press-kit. The page states no license.
- **Augment Code press kit** — `mark/augment.svg` (the mark of entry `augment/black.svg`) from https://www.augmentcode.com/downloads/augment-cosmos-logos.zip (SHA-256 of the zip
  `e2b041d95b28c144464d2a8ac1242e371d96f3b91864fe897be13bc2c4620ad5`), the "Press Kit" link in the footer of https://www.augmentcode.com/. No license text.
- **Devin brand kit** — `mark/devin.svg` (the mark of entry `Brand Logos 2026/Devin/SVG/DEVIN_AVATAR_SQUARE_BLACK.svg`) from https://devin.ai/assets/brand/brand-kit.zip (SHA-256 of the zip
  `2f55aadaaf64b4a0d719dcd934d333d35d9930c44b0a7b3825f41b1c77e32f9f`), offered on https://devin.ai/brand. No license text.
- **Command Code brand assets** — `mark/command-code.svg` (the mark of `symbol.svg`) from https://commandcode.ai/brand ("Use these resources when referencing Command Code in your projects, articles, and
  presentations"; the file is served from github.com/CommandCodeAI/command-code at commit `630bbf41`, a repository without a license).
- **Atlassian Design System logos** — `mark/rovo.svg` (the mark of entry `rovo/SVG/Rovo_icon.svg`) from https://atlassian.design/assets/6004a3256691/logos/rovo_app.zip (SHA-256 of the zip
  `3e8a74a79e20a857f445ed217103391085cc2f69d19c3d398a7343741ead2098`), offered on https://atlassian.design/foundations/logos for marketing contexts under Atlassian's trademark guidelines
  (https://www.atlassian.com/legal/trademark).
- **Owners' own site icons** (no kit, no press page, no license text; shown only to identify the agent or the model, marked `vendor-site` in the manifest): `mark/kiro.svg` (the ghost of the icon) from https://kiro.dev/icon.svg,
  `image/sakana-chat-favicon.svg` and `image/sakana-chat-favicon-dark.svg` from https://chat.sakana.ai/sakana/favicon.svg and `favicon-dark.svg`, `image/gemini-sparkle-color.png` from
  https://www.gstatic.com/lamda/images/gemini_sparkle_4g_512_lt_f94943af3be039176192d.png (the icon of https://gemini.google.com), `image/gemma-star.svg` from
  https://storage.googleapis.com/gdm-deepmind-com-prod-public/media/original_images/nav__dm__gemma__large.svg (the navigation of https://deepmind.google/models/gemma/), `image/openbmb-favicon.svg` from
  https://openbmb.cn/favicon.svg, `image/cohere-icon.png` from https://cohere.com/apple-touch-icon.png, `image/kanana-icon.png` from https://t1.kakaocdn.net/kakao_kanana_ai/service/favicon.png (the icon of
  https://kanana.ai), `image/upstage-favicon.svg` from https://cdn.prod.website-files.com/6743d5190bb2b52f38e99e37/6748713db65988aab4e2dbf7_G.WEB.svg (the icon of https://www.upstage.ai) and
  `image/liquid-icon.png` from https://www.liquid.ai/apple-icon.png. The marks belong to Kiro (AWS), Sakana AI, Google LLC, OpenBMB, Cohere, Kakao, Upstage and Liquid AI; they are
  provisional until the owners publish kits that anyone can open.
- **Vendor repositories** (files pinned to a commit; each repository's root `LICENSE` was read at that commit and no nearer license file covers the path):
  - `continuedev/continue` @ `5522c6f4` — `extensions/intellij/src/main/resources/META-INF/pluginIcon.svg` → `mark/continue.svg` (Apache-2.0; the mark without the light disc, stated in the file, Copyright 2023 Continue Dev, Inc.)
  - `block/goose` @ `0276d567` — `ui/desktop/src/images/icon.svg` → `mark/goose.svg` (Apache-2.0; the mark without the white square, stated in the file, Copyright 2024 Block, Inc.)
  - `autohandai/code-cli` @ `c20c96e3` — `assets/autohand-mark.svg` → `image/autohand-mark.svg` (Apache-2.0, Copyright 2025 Autohand AI LLC)
  - `Kilo-Org/kilocode` @ `9723be62` — `packages/kilo-console/public/kilo-logo.svg` → `mark/kilo.svg` (MIT; the mark without the black square, Copyright (c) 2026 Kilo Code, Copyright (c) 2025 opencode)
  - `openclaw/openclaw` @ `5f498589` — `apps/linux/src-tauri/icons/icon.svg` → `image/openclaw-icon.svg` (MIT, Copyright (c) 2026 OpenClaw Foundation)
  - `can1357/oh-my-pi` @ `0b5c27ab` — `assets/icon.svg` → `image/omp-icon.svg` (MIT, Copyright (c) 2025 Mario Zechner, Copyright (c) 2025-2026 Can Bölük, Copyright (c) 2026 Stencil Labs, Inc.)
  - `Factory-AI/factory-zed-extension` @ `6a5d674f` — `droid-zed.svg` → `image/droid-zed.svg` (Apache-2.0; the `LICENSE` is the unfilled standard text and names no holder)
  - `AntigmaLabs/ante-preview` @ `0753430c` — `docs-site/static/assets/antigma-logo.svg` → `image/antigma-logo.svg` (Apache-2.0; the `LICENSE` names no holder; `BINARY-TERMS.md` covers only the prebuilt binaries)
  - `PrimeIntellect-ai/prime-rl` @ `cde40c64` — `src/prime_rl/dashboard/static/butterfly-white.svg` → `image/prime-butterfly-white.svg` (Apache-2.0; the `LICENSE` names no holder and ends with a
    note on source files derived from Meta Platforms, Inc. under a BSD-style license, which does not concern this image)
  - `microsoft/playwright` @ `1482237a` — `packages/trace-viewer/public/playwright-logo.svg` → `image/playwright-logo.svg` (Apache-2.0; the repository's NOTICE, "Playwright / Copyright (c)
    Microsoft Corporation" with its note on code derived from Puppeteer, is reproduced in NOTICE). Apache-2.0 section 6 grants no trademark rights and Microsoft's trademark guidelines
    (https://www.microsoft.com/en-us/legal/intellectualproperty/trademarks) say its logos and product icons "can never be used without an express license"; none was obtained, and the logo is
    shown by the Nabla owner's decision of 2026-11-05 (D583).
  - `modelcontextprotocol/modelcontextprotocol` @ `3c4d91b7` — `docs/favicon.svg` → `image/mcp-favicon.svg` (MIT, Copyright (c) 2024-2025 Model Context Protocol a Series of LF Projects, LLC.:
    the file last changed on 2025-06-16, and the repository's `LICENSE` keeps the MIT License for contributions not yet relicensed to Apache-2.0). The mark stands for the project's
    Filesystem reference server. Model Context Protocol and MCP are trademarks of LF Projects, LLC, whose policy (https://lfprojects.org/policies/trademark-policy/) asks for written
    permission before a logo is used to promote a product; none was obtained, and the mark is shown by the Nabla owner's decision of 2026-11-05 (D583).

  Full commit SHAs are in the manifest. The names and marks stay with their owners.
- The marks of Hermes and DeepSeek are in their own sections above, and the four raster icons that are still shipped (`codebuff`, `crush`, `mimo-code`, `openclaude`) in the Orca section.
  The Grok mark that the app had inlined from `@lobehub/icons-static-svg` (MIT, Copyright (c) 2023 LobeHub) and the Amp and Droid paths from the Traycer section are no longer in the tree.

The Apache License 2.0 applies to the Continue, goose, Autohand, Droid, Ante, Prime Agent and Playwright icons (copyright lines above; the Factory, Antigma and Prime Intellect license files name
no holder; Playwright's NOTICE is reproduced in NOTICE); the MIT permission text below applies to the Kilo, OpenClaw, Oh My Pi and Model Context Protocol files and, with GitHub's own notice, to
the GitHub Copilot icon.

```
                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS
```

```
MIT License

Copyright (c) 2026 Kilo Code
Copyright (c) 2025 opencode
Copyright (c) 2026 OpenClaw Foundation
Copyright (c) 2025 Mario Zechner
Copyright (c) 2025-2026 Can Bölük
Copyright (c) 2026 Stencil Labs, Inc.
Copyright (c) 2026 TypeSafe AI
Copyright (c) 2026 GitHub Inc.
Copyright (c) 2024-2025 Model Context Protocol a Series of LF Projects, LLC.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## TencentDB Agent Memory (MIT) — studied only

- Source: https://github.com/TencentCloud/TencentDB-Agent-Memory
- Commit: `ecc01a545da0b2ac6cae2f0f0af0d39d41469793` on `feat/server_team` (read 2026-10-30, through the GitHub API); earlier reads at `18571c452bff28dbcc90da6f9f5a5bfad62697d1` and `b1f79fc4714b1e20a1ab94ec6b98e50100af6dc4` (2026-10-13).
- License checked: `LICENSE` at the repository root of that commit (a Tencent header and the MIT body).
- Files taken: none. No code, prompt or test was copied.
- Studied for behavior only, nothing copied: `MemoryCore/src/core/store/tokenize.ts` and `core/tools/l1-candidate-recall.ts` (OR recall of candidates), `core/record/l1-dedup.ts` and `l1-writer.ts` (judging one write against several existing items), `core/memory-generation-log/` (recording what a generation read), `metadata/service/permission-checker.ts` and `metadata-service.ts` (authorizing before paging and counting, answering a denied read as missing), `core/profile/profile-scope.ts` (a missing scope is a value, not a wildcard), `metadata/service/user-session-default-service.ts` (a saved default target that is checked again on each use), `services/pipeline-worker.ts` (what happens to an in-flight call when the lease is lost). A later sprint adds its own entry here when it studies a file without copying it.

## Reason Network (MIT OR Apache-2.0) — studied only

- Source: https://github.com/reason-machines/reason-network (design notes `DESIGN.md`; public docs https://docs.reasonmachines.com/docs/network and https://reasonmachines.com/network.md)
- Commit: `777674e259e4850ccd992175b0add478e8365ec5` on `main` (`version = "0.12.17"` in `Cargo.toml`), read 2026-11-07 through the GitHub API into a folder outside the repository.
- License checked: `Cargo.toml` (`license = "MIT OR Apache-2.0"`) and `LICENSE-MIT`, `LICENSE-APACHE` and `NOTICE` at the repository root of that commit. `NOTICE`: Copyright 2026 Reason Machines, Inc.; the project began as tincan (https://github.com/larstalian/tincan, Copyright (c) 2026 the tincan contributors, under the same MIT or Apache-2.0 choice).
- Files taken: none. No code, text, prompt, test, schema, roster format or install script was copied. The project is written in Rust; Nabla network is written from scratch in Python and JavaScript.
- Studied for behavior only, nothing copied: agent-messaging (D592, Nabla network): `DESIGN.md`, the descriptions and arguments of the five tools in `src/mcp.rs` (`list_team`, `send_message`, `check_inbox`, `message_status`, `ask_user`), the limits in `src/daemon/mail.rs` (`MAX_BODY`, `RATE_LIMIT`, `LOOP_LIMIT`, `LOOP_WINDOW`, `IN_FLIGHT_TTL`) and the peer frame in `src/render.rs`. The ideas taken, in Nabla's own words and code: a directory of who this agent can message, one recipient per message, delivery at the recipient's next turn or on its own inbox check, a peer frame that is not the user's voice, a loop limit per unordered pair of agents and a content-free receipt per message (`message_status`). The names `list_team`, `send_message` and `check_inbox` were already fixed by Nabla's Project tab plan; Nabla keeps its own idempotency name (`request_id`), its own addresses (`chat:` and `pa:`), its own untrusted fence (`prompt_composer._fence`) and its own limits (20 messages per sender and 12 per pair in ten minutes, the pair counted both ways). Written from scratch in `backend/network_mail.py`, `backend/network_api.py`, `backend/network_cli.py`, `backend/mcp/message_tools.py`, `backend/text_clean.py`, `frontend/src/lib/networkMail.js` and `frontend/src/features/bot-chats/NetworkMail.jsx` (moved from `frontend/src/components/chat/` with the bot chat view in D654). The product and screen name is "Nabla network"; "Reason Network" appears in no screen, feature name or logo. A later sprint adds its own entry here when it studies a file without copying it.

## OpenAI Codex CLI (Apache-2.0) — studied only

- [Codex 0.179.0](https://github.com/openai/codex/tree/def35dcf1e9d26e96d542cbe87d9db15d088cb6b) is licensed under Apache-2.0.
- Studied for behavior only, nothing copied. The login code in `codex-rs/login/src/auth/{manager,storage,storage_commit,storage_file,storage_file_windows}.rs` explains how Codex locks and replaces credentials on Windows. We also checked home and configuration selection in `codex-rs/{app-server,cli,config,core,utils/home-dir}`.
- Studied for behavior only, nothing copied. We checked how `model/rerouted` reaches JSONL in `codex-rs/exec/src/{lib,exec_events,event_processor_with_jsonl_output}.rs` and the notification fields in `codex-rs/app-server-protocol/src/protocol/v2/{model,notification}.rs` (0.179.0 and [upstream](https://github.com/openai/codex/tree/cfbdbdcc4a6308425c91e70d30fca332f1bdd530)).
- Studied for behavior only, nothing copied. We checked rollout persistence of model reroutes in [`codex-rs/rollout/src/policy.rs`](https://github.com/openai/codex/blob/cfbdbdcc4a6308425c91e70d30fca332f1bdd530/codex-rs/rollout/src/policy.rs) and the event fields in `codex-rs/protocol/src/protocol.rs`.

## Cua Driver (MIT) — downloaded by the engine, nothing copied

- Source: https://github.com/trycua/cua (`libs/cua-driver/rust`), release `cua-driver-rs-v0.84.1` (tag commit `7146d0d8ae3869bc5ddff8738603231f3a50bcbc`).
- Commit: `53188310dd3baff4d25b2c4b185644c795a6de77` on `main`, read 2026-12-23 in a clone outside the repository.
- License checked: `LICENSE` and `THIRD_PARTY_NOTICES.md` in the release archive (MIT; the notices name the projects the driver builds on).
- Files taken: none. Neither this repository nor the desktop installer holds the program. When the owner turns computer use on, the engine downloads the
  release's Windows archive from GitHub onto that computer, checks its size and SHA-256 against the values in
  `runtime/apps/server/src/nabla/computer/ComputerDriverInstall.ts`, and keeps `cua-driver.exe` with the archive's `LICENSE` and
  `THIRD_PARTY_NOTICES.md` beside it. The Chat runtime's notice list (`runtime/third-party-licenses.config.json`) names the driver too.
- Studied for behavior only, nothing copied: computer use (D841): the arguments and answers of the driver's MCP tools in `crates/cua-driver-core/src` (`batch_tools.rs`, `window_state_view.rs`, `snapshot_store.rs`) and `crates/platform-windows/src` (`tools/`, `uia/mod.rs`, `win32/windows.rs`, `input/`), and the start options and environment names in `crates/cua-driver/src` (`cli.rs`, `telemetry.rs`, `version_check.rs`). Written from scratch in `runtime/apps/server/src/nabla/computer/driverReplies.ts`, `runtime/apps/server/src/nabla/computer/windowRows.ts` and `runtime/apps/server/src/nabla/computer/windowSteps.ts`. The driver is written in Rust and Nabla's side in TypeScript; Nabla sends the driver its tool names and arguments. No code or text was copied.

```
MIT License

Copyright (c) 2025 Cua AI, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## electron-builder (MIT)

- Source: https://github.com/electron-userland/electron-builder
- Commit: `5cdf0178759fa9619e47e5a0b3c203e2961b2411`, the tag `electron-builder@26.17.0` (2026-09-26), the version `desktop/package-lock.json` pins. The npm package `app-builder-lib` 26.17.0, which builds the desktop installer, ships the same `templates/nsis/include/installUtil.nsh` (checked 2026-12-11), `extractAppPackage.nsh`, `allowOnlyOneInstallerInstance.nsh` (checked 2026-12-27) and `installSection.nsh` (checked 2026-12-31) byte for byte.
- License file checked: `LICENSE` at the repository root of that commit (MIT, Copyright (c) 2015 Loopline Systems); the npm package `electron-builder` 26.17.0 carries the same file byte for byte, and `app-builder-lib` declares MIT in its `package.json` without a license file of its own (checked 2026-12-11).
- Files taken:
  - `packages/app-builder-lib/templates/nsis/include/installUtil.nsh`: three lines of `handleUninstallResult` (the `MessageBox` that reports a failed uninstaller with the `uninstallFailed` message, `SetErrorLevel 2` and `Quit`). Modified: `/SD IDOK` is added to the `MessageBox` line so that a silent install does not wait on the box; the other two lines are unchanged
    → `desktop/assets/installer.nsh` (`customUnInstallCheck`). That hook replaces the function's default judgement for a per-user install, so it repeats the failure branch. The order of the checks, the `DetailPrint` texts and the clearing of `resources` are Nabla's own.
  - `packages/app-builder-lib/templates/nsis/include/extractAppPackage.nsh`: the copy loop of `extractUsing7za` (`CopyFiles`, its retries, the `appCannotBeClosed` question and the last `Nsis7z::Extract`). Modified: it is written with LogicLib's loops, and it copies only what could not be renamed into place
    → `desktop/assets/unpack.nsh`, which replaces that macro. Unpacking inside the install folder, the renames and the check that the package was unpacked whole are Nabla's own.
  - `packages/app-builder-lib/templates/nsis/include/allowOnlyOneInstallerInstance.nsh`: the two lines of `CHECK_APP_RUNNING`'s default branch (`IS_POWERSHELL_AVAILABLE`, `_CHECK_APP_RUNNING`), its include of `getProcessInfo.nsh` and `Var pid`, unchanged. Also `FIND_PROCESS`, modified only to wrap the PowerShell query in `@()` so a single process is counted
    → `desktop/assets/installer.nsh` (`customCheckAppRunning`), the only hook that runs between the definition of `extractUsing7za` and its use.
  - `packages/app-builder-lib/templates/nsis/installSection.nsh`: the four lines that locate the SpiderBanner label and update its text (`FindWindow`, `FindWindow`, `GetDlgItem`, `SendMessage` with `${WM_SETTEXT}`). Modified: the label text is set to `Waiting for ${PRODUCT_NAME} to finish...` while waiting for the running app to close, then restored to `$(installing)`
    → `desktop/assets/installer.nsh` (`closeAppForInstall`).

```
The MIT License (MIT)

Copyright (c) 2015 Loopline Systems

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Python packages in the desktop installer (LGPL-3.0, MPL-2.0)

The repository does not contain the code of these packages: `pyproject.toml` declares them and `uv.lock` pins them. The desktop installer does
ship them. `desktop/scripts/stage-runtime.mjs` installs the locked runtime dependencies, unmodified, into the bundled Python runtime
(`python/Lib/site-packages`), and keeps each package's `*.dist-info` folder with the license file listed below; it removes only `pip`.
Nabla imports them as separate packages and copies none of their code.

| Package | Version in `uv.lock` | License | Why it is there | License file in the installed package | Source |
|---|---|---|---|---|---|
| `pyte` | 0.8.2 | LGPL-3.0 | terminal screen reading (`pyte>=0.8`) | `pyte-0.8.2.dist-info/LICENSE` (with `AUTHORS`) | https://github.com/selectel/pyte |
| `psycopg` | 3.3.6 | LGPL-3.0-only | optional PostgreSQL index (`psycopg[binary]>=3.1`) | `psycopg-3.3.6.dist-info/licenses/LICENSE.txt` | https://github.com/psycopg/psycopg |
| `psycopg-binary` | 3.3.6 | LGPL-3.0-only | the compiled part of `psycopg[binary]` | `psycopg_binary-3.3.6.dist-info/licenses/LICENSE.txt` | https://github.com/psycopg/psycopg |
| `certifi` | 2026.7.22 | MPL-2.0 | CA bundle of `httpx` and `httpcore` | `certifi-2026.7.22.dist-info/licenses/LICENSE` | https://github.com/certifi/python-certifi |

- `pyte`, `psycopg` and `certifi` are installed as Python source files (and `certifi/cacert.pem`), so the installed package is also its source
  code form. `psycopg-binary` is a compiled extension built from the psycopg repository above.
- The `psycopg-binary` wheel also carries, in `psycopg_binary.libs/`, the DLLs of `libpq` (PostgreSQL License) and OpenSSL 3 (`libssl-3-x64`,
  `libcrypto-3-x64`, Apache-2.0). Their license texts are not in the wheel.
- `scripts/release.py` refuses to draft a release whose installer has no `resources/app/licenses/THIRD_PARTY_LICENSES.md`. That notices bundle
  has to carry the full LGPL-3.0 text together with the GNU GPL-3.0 text it builds on, the MPL-2.0 text, and the libpq and OpenSSL notices.
  This section records what the bundle must cover; it is not a legal review.

## The chat engine in the desktop installer (T3 Code fork, MIT)

The chat engine's slimmed, rebranded source tree lives in `runtime/` of this repository (D685, retaining
`runtime/LICENSE` and `runtime/NOTICE` verbatim), and the desktop installer ships a build of it in `resources/engine`
(D659): the engine is a modified version of T3 Code (https://github.com/pingdotgg/t3code, MIT, Copyright (c) 2026 T3 Tools Inc.).
`desktop/engine.json` pins the external mirror commit and `desktop/runtime.json` the Node.js build that runs the engine
(`resources/engine/node/node.exe`). `desktop/scripts/stage-engine.mjs` stages the layer (supporting `--local runtime --base-path /api/runtime`
directly from the monorepo as well as `--fork`/`--clone`), and `desktop/scripts/stage-app.mjs` hands it to
`scripts/build_third_party_bundle.py --engine`.

- The notices bundle (`resources/app/licenses/THIRD_PARTY_LICENSES.md`) carries a "Chat engine" part: T3 Code's `LICENSE` (the fork's file
  is the upstream file byte for byte; `desktop/notice-texts/` keeps it with the fork commit it was checked for), the `LICENSE` of the bundled
  Node.js with the notices of the libraries built into `node.exe`, the engine's own notice list for its server bundle
  (`server/apps/server/dist/third-party-licenses.json`, written by the engine's bake; a layer baked before the engine went server-only carries
  its web's list in `dist/client/third-party-licenses.json` instead), and the notice files of the runtime packages installed next to the
  engine's server (`engine/server/node_modules`).
- The screen bundle (`resources/app/frontend/dist`) builds the engine's web, the Chat runtime, from the same sources (D685 Milestone 3), and the
  layer ships no web of its own. The notices bundle carries a "Chat runtime: packages in the screen bundle" part from the notice list that
  build writes (`frontend/dist/third-party-licenses.json`); held packages there close with the same owner decision entries as the engine's.
- Later upstream fixes copied into `runtime/` fall under the same MIT license and copyright line. `runtime/FORK_PATCHES.md` names the upstream
  pull request on each file's row. Commits: `59fe770e` (#42090), `f98249ac` (#38004), `e75534b3` (#43183), `179e6c3e` (#46506), `a8ee725f` (#46493),
  `c9e9e7d3` (#40708), `c198f73b` (#40776), `ed60abf9` (#48141), `b5c30ad0` (#46896) and `f79ab797` (#38005). Files that hold whole blocks
  of that code, each with a header: `runtime/apps/web/src/components/pullRequest/pullRequestReviewStore.ts` (#42090),
  `runtime/apps/web/src/components/chat/ComposerStashMenu.tsx` (#46506), `runtime/apps/web/src/promptStashStore.ts` (#43183),
  `runtime/apps/web/src/components/files/fileSaveCoordinator.ts` (#48141, #46896) and `runtime/apps/web/src/questionAttachments.ts` (#38005).
- The computer use driver's installer (D841), `runtime/apps/server/src/nabla/computer/ComputerDriverInstall.ts`, follows `apps/server/src/cua/CuaDriverInstallation.ts` of upstream's open pull request
  #54979 (`c9dd21d0d7a48e9fa05b576adc0e625abf3eda1a`, a draft that upstream had not merged when it was read on 2026-12-23) and carries a header: the size and SHA-256 check
  while the archive arrives, and staging beside the install folder with one rename at the end. Changed here: only three named files leave the archive, a
  download is shared by the calls that wait for it and outlives them, the state is a stream, leftovers of another engine's download are kept for an
  hour, and only Windows has a release.
- The copyright line above credits the upstream source. See the [unofficial fork notice](#unofficial-fork-notice) for trademark and affiliation details.
- Prior behavior-only studies of https://github.com/pingdotgg/t3code (same MIT license, no upstream code copied): chat timeline/work-fold/model-picker/permission behaviors (commits `ed05c0e43b64`, `dafd053a1935`, `2dfc4a9c983e`, independently implemented in Nabla's own chat/transcript utilities) and MCP OAuth `sameResource` / quick-connect handoff patterns (2026-11-21, independently implemented in `backend/mcp_oauth.py`, `frontend/src/components/mcp/mcpApps.js`, and `frontend/src/components/mcp/McpQuickConnectApps.jsx`).
- Studied for behavior only, nothing copied: merges, commits and pushes that run only on what the user confirmed, from five upstream pull requests: #41761 (`78cffe29ec3a`, a merge or review stays on the commit the pull request was opened on), #41844 (`a5d86e6382be`, **Push** does not commit), #47392 (`93103669e6d9`, a push stays on the branch its confirmation showed), #43425 (`b35358ee0741`) and #43878 (`1d2a9b52770b`, excluded files stay excluded after a failed commit). Written from scratch in `runtime/apps/server/src/nabla/gitActionTarget.ts`, `runtime/apps/web/src/nabla/gitActionConfirmation.ts` and `runtime/apps/web/src/nabla/NablaNewCommits.tsx`; `runtime/FORK_PATCHES.md` lists the changes in the engine's own files. Upstream sends the branch name with a push. Nabla sends one revision for the whole checkout and one for each changed file, and the server compares them before it commits and before it pushes. No code or text was copied.
- Studied for behavior only, nothing copied: account privacy blur (D703): `runtime/apps/web/src/components/settings/RedactedSensitiveText.tsx` (a placeholder stands in for the value until it is revealed, the placeholder is blurred and cannot be selected, and the separators keep their places). Written from scratch in `frontend/src/components/PrivateText.jsx` and `frontend/src/lib/privateText.js`. Nabla does not use the upstream placeholder algorithm (characters drawn from a hash of the value): it keeps the separators `@ . - _ +` and fills every other position with a fixed letter chosen by position, so the placeholder does not depend on the value. Nabla also shows the reveal as a separate eye button with `aria-pressed` and keeps the value out of the page until it is revealed. No code or text was copied.
- Studied for behavior only, nothing copied: ACP client alignment (D711 U10): `runtime/packages/provider-acp/src/server/AcpSessionRuntime.ts` (protocol version 2 in `initialize`, `selectAcpAgentAuthMethod` and one `authenticate` after `auth_required`, session `_meta` on every session setup, the 15 second cancel timeout), `runtime/packages/provider-acp/src/server/stderr.ts` (a short stderr excerpt with secrets hidden) and `runtime/packages/effect-acp/src/client.ts` (the v1 and v2 initialize request, telling the generations apart by the shape of the answer, and the v2 `auth/login`, `subject`, `configId`, typed MCP server and `state_update` idle shapes). Written from scratch in Python in `backend/executor/adapters/acp_wire.py` and `backend/executor/adapters/acp_cli.py`; the stderr excerpt reuses Nabla's own `backend/redact.py`. `tests/_acp_transcript_peer.py` replays the engine's recorded `registry_transcript.ndjson` files where they are, in `runtime/`; they are not copied. No code or text was copied.
- Studied for behavior only, nothing copied: runtime safety fixes inspired by three upstream pull requests in https://github.com/pingdotgg/t3code (MIT, Copyright (c) 2026 T3 Tools Inc.): #50791 (a pinned `waitForThread` for a run cancelled before starting settles as itself rather than returning another run's result, while preserving restart continuation waits), #53438 (re-checking due/enabled state right before `markRunning` so a pause during `hasQueuedOccurrence` stops scheduled dispatch), and #52039 (`isSameOrInsideProjectPath` protecting nested checkouts and project roots during chat worktree cleanup). Independently implemented in `runtime/apps/server/src/orchestration-v2/ThreadManagementService.ts`, `runtime/apps/server/src/scheduledTasks/ScheduledTaskService.ts`, `runtime/packages/shared/src/path.ts`, `runtime/apps/web/src/worktreeCleanup.ts`, `runtime/apps/web/src/hooks/useThreadActions.ts`, and `runtime/apps/server/src/storageCleanup.ts` (tracked in `runtime/FORK_PATCHES.md`). No upstream code was copied.
- Studied for behavior only, nothing copied: Routines that run on a webhook (D824): `apps/server/src/scheduledTasks/webhookFilter.ts`, `webhookTemplate.ts`, `webhookVerification.ts`, `webhookDedupe.ts` and `webhookRoute.ts` of https://github.com/pingdotgg/t3code (MIT, Copyright (c) 2026 T3 Tools Inc.): filters on the body, headers and query, HMAC signatures, a key that skips repeats, a key that combines a burst, a record of what came, and request text framed as untrusted data in the prompt. Independently written in Python in `backend/automations/webhook.py`. No upstream code was copied.
- Studied for behavior only, nothing copied: computer use (D841), from the same open pull request #54979 (`c9dd21d0d7a48e9fa05b576adc0e625abf3eda1a`): `apps/server/src/cua/CuaDriver.ts` (the driver as a child process that speaks MCP), `apps/server/src/computer/ComputerControlService.ts`, `apps/server/src/surface/SurfacePolicy.ts` and `apps/server/src/mcp/toolkits/computer/{tools,handlers}.ts` (one agent session holds control at a time, the person allows each app, password managers and Windows security windows are refused, and an agent only sees the tools while the feature is on) and `evals/computer-use/README.md`. Written from scratch in `runtime/apps/server/src/nabla/computer/ComputerDriver.ts`, `runtime/apps/server/src/nabla/computer/ComputerUse.ts`, `runtime/apps/server/src/nabla/computer/computerPolicy.ts`, `runtime/apps/server/src/mcp/toolkits/nabla/computerTools.ts` and `runtime/apps/server/src/mcp/toolkits/nabla/computerHandlers.ts`. Upstream gives the agent separate tools to look, act and manage apps, and shows the app in a live panel. Nabla gives it one tool that looks and acts in the same call and answers with rows of text, holds each app on its own, and shows no panel. Compared token by token with the upstream files on 2026-12-23: what they share is import lines and common Effect calls. No code or text was copied.
- Studied for behavior only, nothing copied: the `PATH` of a Mac app opened from Finder (D832): `packages/shared/src/shell.ts` and `apps/server/src/os-jank.ts` of https://github.com/pingdotgg/t3code (MIT, Copyright (c) 2026 T3 Tools Inc.): asking the login shell once with a time limit, telling its answer from what startup files print, and carrying `__MISE_DIFF` and `JAVA_HOME` along with `PATH`. Independently written in Python in `backend/hostpath.py`. No upstream code was copied.
- Upstream backports into `runtime/` under the same MIT License (`LICENSE` at each commit checked identical to `runtime/LICENSE`, Copyright (c) 2026 T3 Tools Inc., tracked per file in `runtime/FORK_PATCHES.md`):
  - `c3853775447b466b402f38452ce81bcb1617e491` (https://github.com/pingdotgg/t3code, PR #40316, "fix(server): slash commands sent during a turn wait instead of steering"): `isSlashCommand`, `resolveMessageDispatch`, orchestrator steering/promotion/edit guards, `QueuedRunsControl` tooltip copy, composer user docs, and accompanying tests.
  - `d367c452072ab371f2734c9ec26d221a80097b0e` (https://github.com/pingdotgg/t3code, PR #69525): preserve the current queued edit in `queuedRunEdit`, `ChatView`, `QueuedRunsControl`, `useQueuedRunEdit`, and the phone app (`mobile/app/src/features/threads/ThreadQueueControl.tsx`, `threadQueueControlPresentation.ts`, `mobile/app/src/state/queued-run-edit.ts`), with accompanying web, shared, and mobile tests.
- Non-permissive packages shipped in the engine bundle require a recorded owner decision in `desktop/notice-texts/manifest.json` before a release build (`--strict`) includes them. `@cursor/sdk`, `@cursor/sdk-win32-x64`, `@cursor/sdk-linux-x64`, and `heic-to` were removed from the shipped engine (D666, D683); the remaining items are:

| Package | Version | Stated terms | Where it ships |
|---|---|---|---|
| `@anthropic-ai/claude-agent-sdk` | 0.3.321 | `SEE LICENSE IN README.md`: "© Anthropic PBC. All rights reserved. Use is subject to the Legal Agreements outlined here: https://code.claude.com/docs/en/legal-and-compliance." | bundled into the engine's server code (owner decision D666) |
| `Liberation Sans (pdf.js standard fonts)` | 1.07.4 | GNU GPL v2 with the Red Hat Liberation font exception (via `pdfjs-dist` `standard_fonts/LICENSE_LIBERATION`) | bundled in the PDF viewer of the Chat runtime, which the screen bundle builds (`resources/app/frontend/dist`, D685 Milestone 3); corresponding source (`fonts-liberation_1.07.4.orig.tar.gz`) attached to each release (D666) |

- A decision is recorded in the project's decision records and named in that package's entry of `desktop/notice-texts/manifest.json` (`decision`); the
  bundle checks that the record names the package. This section records what the bundle must cover; it is not a legal review.

```
MIT License

Copyright (c) 2026 T3 Tools Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## The phone app (T3 Code mobile app, MIT)

`mobile/app` and `mobile/patches` started (D833) as a renamed copy of the mobile app of T3 Code (https://github.com/pingdotgg/t3code, MIT,
Copyright (c) 2026 T3 Tools Inc.): `apps/mobile` and 16 files of `patches/` at commit `6b7027b1f43e` (`v0.1.10-nightly.20261116.4761`, read on
2026-12-25). `mobile/README.md` tells how the copy was made, and `mobile/app/LICENSE` is the original's file byte for byte. T3's marks and
icons were left out. The app is not part of the desktop installer or of the public tree.

The copy brought these parts of other projects with it. Each keeps the license file or notice named here:

| Part | Where it is in `mobile/app` | License and copyright |
|---|---|---|
| Text editor of Expo (https://github.com/expo/expo), changed | `modules/engine-composer-editor` | MIT, `LICENSE` in that folder. Copyright (c) 2015-present 650 Industries, Inc. (aka Expo) |
| react-native-uitextview 2.2.0 (https://github.com/bluesky-social/react-native-uitextview, `addc08fea303608f070fe1eeba4bc075f181c4af`), changed | `modules/engine-source-text` | MIT, `LICENSE` and `UPSTREAM.md` in that folder. Copyright (c) 2024-25 Bluesky PBC |
| `@pierre/highlights` 0.5.0 (npm), its WebAssembly turned into C | `modules/engine-highlights/Vendor/highlights` | Apache-2.0. Copyright 2025 Pierre Computer Company. The package's `NOTICE.md` lists the sources of its themes, which are not in this folder |
| Runtime of wasm2c, WABT 1.0.42 (https://github.com/WebAssembly/wabt) | `modules/engine-highlights/Vendor/wasm2c` | Apache-2.0, `LICENSE` in that folder. The project has no NOTICE file |
| SIMD Everywhere 0.8.2 (https://github.com/simd-everywhere/simde) | `modules/engine-highlights/Vendor/simde` | MIT, `LICENSE` in that folder. Copyright (c) 2017 Evan Nemerson |
| libghostty-vt (https://github.com/ghostty-org/ghostty, `3ff6d08fad56f2d6b81420a27bdc56ee707b453e`), built for Android | `modules/engine-terminal/android` | MIT, `THIRD_PARTY_NOTICES.md` in `modules/engine-terminal`. Copyright (c) 2024 Mitchell Hashimoto, Ghostty contributors |
| MesloLGS NF (https://github.com/romkatv/powerlevel10k-media) | `modules/engine-terminal/android/src/main/assets/fonts` | Apache-2.0, `THIRD_PARTY_NOTICES.md` in `modules/engine-terminal`. Copyright 2009, 2010, 2013 André Berg |
| react-native-enriched-markdown 1.2.0 (https://github.com/software-mansion/enriched-markdown), T3's fork | `deps/react-native-enriched-markdown-*.tgz` | MIT, `LICENSE` in the archive. Copyright (c) 2025 Software Mansion |
| react-native-screens 5.0.0 (https://github.com/software-mansion/react-native-screens), T3's fork | `deps/react-native-screens-*.tgz` | MIT, `LICENSE` in the archive. Copyright (c) 2018 Software Mansion |
| File icons of `@pierre/trees` (npm), drawn as PNG | `assets/file-icons` | Apache-2.0. Copyright 2025 Pierre Computer Company. The package's `NOTICE.md` credits headless-tree (MIT, Copyright (c) 2023 Lukas Bach) for its tree view, which is not in this folder |
| Icons of Lucide 0.564.0 (https://github.com/lucide-icons/lucide), drawn as PNG | `assets/context-chip-icons` | ISC, and MIT for the parts from Feather. Both texts are below |

We added one part of our own choice:

| Part | Where it is in `mobile/app` | License and copyright |
|---|---|---|
| Pretendard 1.3.9 (https://github.com/orioncactus/pretendard), Regular, Medium and SemiBold, the files of the npm package unchanged | `assets/fonts` | SIL Open Font License 1.1, `LICENSE.txt` in that folder. Copyright (c) 2021 Kil Hyung-jin, with Reserved Font Name Pretendard |

The Android app is built with these libraries, unchanged from Maven. `mobile/app/modules/nabla-connect/android/build.gradle` names them:

| Library | What it does | License and copyright |
|---|---|---|
| Tink 1.24.0 (`com.google.crypto.tink:tink-android`, https://github.com/tink-crypto/tink-java) | X25519 and Ed25519 | Apache-2.0. Copyright 2017 Google Inc. It holds a copy of Protocol Buffers, BSD-3-Clause, Copyright 2008 Google Inc. |
| ZXing 3.6.0 (`com.google.zxing:core`, https://github.com/zxing/zxing) | Reads QR codes | Apache-2.0. Copyright 2007 ZXing authors. Its NOTICE names Barcode4J, Copyright 2002-2010 Jeremias Märki, Copyright 2005-2006 Dietmar Bürkle |
| CameraX 1.6.2 (`androidx.camera`, https://developer.android.com/jetpack/androidx/releases/camera) | Shows the camera | Apache-2.0. Copyright 2019 The Android Open Source Project. It holds libyuv, BSD-3-Clause, Copyright 2011 The LibYuv Project Authors |
| OkHttp (`com.squareup.okhttp3:okhttp`, https://github.com/square/okhttp), the version that React Native brings | The WebSocket to the relay | Apache-2.0. Copyright 2019 Square, Inc. |

React Native, Expo and the other packages bring more libraries from Maven, and machine code inside them. `mobile/app/scripts/android-notices.mts`
lists every one with its license and copyright, and `mobile/app/notices` holds the texts as their projects wrote them. The build of the app stops
when something in it is not on that list. Most are under MIT, Apache-2.0 or BSD. These are not, or not only:

| Part | Comes with | License |
|---|---|---|
| PDFium, built by https://github.com/bblanchon/pdfium-binaries | `react-native-pdf-jsi` | BSD-3-Clause, with parts under Apache-2.0, MIT, BSD-2-Clause and Zlib |
| FreeType | PDFium | The FreeType License, which we choose of its two |
| ICU | PDFium | Unicode-3.0, and the licenses its text names |
| libjpeg-turbo | PDFium, Fresco | IJG, BSD-3-Clause, Zlib |
| libpng, libwebp | Fresco | libpng-2.0, BSD-3-Clause |
| libavif with dav1d and libyuv | Glide, for `expo-image` | BSD-2-Clause, BSD-3-Clause, IJG, Apache-2.0 |
| Boost | React Native | BSL-1.0 |
| Hermes with parts of LLVM and others | React Native | MIT, NCSA, Zlib, BSL-1.0 |
| C++ library of LLVM | Android's NDK | Apache-2.0 with the LLVM exception |
| Public Suffix List, unchanged | OkHttp | MPL-2.0. Its source is at https://publicsuffix.org |
| Tables made from Unicode's data | libghostty-vt, RaTeX | Unicode-3.0, Unicode-DFS-2016 |
| SQLite | `expo-sqlite` | Public domain |

All packages and all of these are listed inside the app, under Settings › Open source licenses. `mobile/app/scripts/third-party-licenses.mts`
makes that list from the lockfile and from `android-notices.mts`, and stops when a license is missing.

The Apache License, Version 2.0 is the text of this repository's `LICENSE`. The marks of agents and code hosts in `assets/context-chip-icons`,
`assets/link-icons` and `assets/antigravity.png` identify those products only and stay their owners' trademarks.

```
MIT License

Copyright (c) 2026 T3 Tools Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

The license file of Lucide:

```
ISC License

Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2026 as part of Feather (MIT). All other copyright (c) for Lucide are held by Lucide Contributors 2026.

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

---

The MIT License (MIT) (for portions derived from Feather)

Copyright (c) 2013-2026 Cole Bemis

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
