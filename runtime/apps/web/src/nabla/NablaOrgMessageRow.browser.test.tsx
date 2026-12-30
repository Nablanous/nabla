import "~/index.css";

import { createMemoryHistory } from "@tanstack/react-router";
import {
  NablaInstanceId,
  RunId,
  ThreadId,
  TurnItemId,
  type NablaAgentsSnapshot,
  type NablaEngineAgent,
  type OrchestrationV2TurnItem,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import type * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import { expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
// The thread route loads ChatView lazily; its first transform would eat the test's timeout.
import "~/components/ChatView";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter } from "~/router";
import {
  CLAUDE_PROVIDER,
  ENVIRONMENT_ID,
  installFakeEnvironment,
  threadWithHistory,
  type FakeDriver,
  type FakeThread,
  userItem,
} from "../../test/fakeEnvironment";
import { makeTestNablaHost, paintTheme } from "../../test/nablaHost";
import { render } from "../../test/render";
import { setNablaEmbedded } from "./nablaEmbedded";
import { type NablaOrgMessage, setNablaOrgMessages } from "./nablaOrgMessages";
import { setNablaHost } from "./native/host";

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock("../../../../packages/client-runtime/src/connection/driver.ts", async (importOriginal) => {
  const [actual, { fakeDriver }, Layer] = await Promise.all([
    importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, FakeDriver> }>(),
    import("../../test/fakeEnvironment"),
    import("effect/Layer"),
  ]);
  return { ...actual, layer: Layer.succeed(actual.ConnectionDriver, fakeDriver) };
});
vi.mock(import("~/rpc/requestLatencyState"), async (original) => ({
  ...(await original()),
  trackRpcRequestSent: () => {},
}));

const MODEL = "claude-opus-4-6";
const QUALITY = NablaInstanceId.make("nabla-team--quality");
const APP = NablaInstanceId.make("nabla-team--app");

const agent = (
  instanceId: NablaInstanceId,
  name: string,
  over: Partial<NablaEngineAgent> = {},
): NablaEngineAgent => ({
  agentId: instanceId.slice("nabla-".length),
  instanceId,
  name,
  description: "",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: MODEL,
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: null,
  delegatable: true,
  enabled: true,
  builtIn: false,
  revision: 1,
  refusal: null,
  ...over,
});
const team = (instanceId: NablaInstanceId, teamId: string, name: string, leadName: string) =>
  agent(instanceId, name, { kind: "team", teamId, memberCount: 3, leadName });
const AGENTS: NablaAgentsSnapshot = {
  revision: "agents-1",
  installed: [],
  agents: [
    team(APP, "app", "Nabla App", "App Lead"),
    agent(NablaInstanceId.make("nabla-lead_app"), "App Lead"),
    team(QUALITY, "quality", "Nabla Quality", "Quality Lead"),
    agent(NablaInstanceId.make("nabla-lead_quality"), "Quality Lead"),
  ],
};

const AT = DateTime.makeUnsafe("2026-12-29T13:31:00.000Z");
const CHAT = ThreadId.make("app");
const RUN = RunId.make("app-run-0");
const WORDS = "I am **merging** the `retry` change (#1714).\n<script>alert(1)</script> stays text.";

/** What Nabla's server writes into the chat for one message (`render_frame`). */
const framed = (words: string, from = "thread:quality", called = "Nabla Quality") =>
  [
    "## Nabla 조직 메시지 - 같은 프로젝트의 다른 세션이 보낸 메시지 1통",
    "아래는 같은 조직 프로젝트의 다른 세션이 보낸 메시지다.",
    `[1/1] id=om_1 from=${from} agent=${called} project=Nabla sent=2026-12-29T13:31:00Z hop=1`,
    "<<<NABLA-UNTRUSTED:37108ec7fce6f904>>>",
    words,
    "<<</NABLA-UNTRUSTED:37108ec7fce6f904>>>",
  ].join("\n");

const received = (
  id: string,
  text: string,
  over: Partial<Extract<OrchestrationV2TurnItem, { type: "user_message" }>> = {},
): OrchestrationV2TurnItem => ({
  ...userItem(CHAT, RUN, id, 0, text),
  creationSource: "server",
  inputIntent: "steer",
  startedAt: AT,
  completedAt: AT,
  updatedAt: AT,
  ...over,
});

const call = (
  id: string,
  toolName: string,
  input: unknown,
  output: unknown,
): OrchestrationV2TurnItem => ({
  id: TurnItemId.make(id),
  type: "dynamic_tool",
  threadId: CHAT,
  runId: RUN,
  nodeId: null,
  providerThreadId: null,
  providerTurnId: null,
  nativeItemRef: null,
  parentItemId: null,
  ordinal: 0,
  status: "completed",
  title: null,
  startedAt: AT,
  completedAt: AT,
  updatedAt: AT,
  toolName,
  input,
  output,
});

const sent = (id: string, to: string, text: string, answer: object) =>
  call(id, "mcp__nabla-engine__nabla_org_message_send", { to, text, requestId: id }, answer);

/** The App team's chat with these lines in its one turn, beside the Quality team's. */
function threads(items: ReadonlyArray<OrchestrationV2TurnItem>): ReadonlyArray<FakeThread> {
  const chat = threadWithHistory("app", 1, { instanceId: APP, model: MODEL });
  const [question, answer] = chat.items;
  return [
    {
      ...chat,
      items: [question!, ...items, answer!].map((item, ordinal) => ({ ...item, ordinal })),
    },
    threadWithHistory("quality", 1, { instanceId: QUALITY, model: MODEL }),
  ];
}

async function openChat(
  items: ReadonlyArray<OrchestrationV2TurnItem>,
  options: {
    readonly insideNabla?: boolean;
    readonly theme?: "light" | "dark";
    readonly size?: readonly [number, number];
    readonly messages?: ReadonlyArray<NablaOrgMessage>;
  } = {},
) {
  const { insideNabla = true, theme = "light", size = [1100, 800] } = options;
  localStorage.clear();
  const stack = new AsyncDisposableStack();
  const named = (instanceId: NablaInstanceId, displayName: string) => ({
    ...CLAUDE_PROVIDER,
    instanceId,
    displayName,
  });
  stack.use(
    installFakeEnvironment(threads(items), {
      providers: [CLAUDE_PROVIDER, named(APP, "Nabla App"), named(QUALITY, "Nabla Quality")],
      nablaAgents: AGENTS,
    }),
  );
  const settings = getClientSettings();
  stack.defer(() => {
    __setClientSettingsForTests(settings);
    setNablaOrgMessages(null);
    setNablaHost(null);
    setNablaEmbedded(false);
    paintTheme("light");
    localStorage.clear();
  });
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  if (insideNabla) setNablaHost(makeTestNablaHost());
  setNablaEmbedded(insideNabla);
  setNablaOrgMessages(options.messages ?? null);
  paintTheme(theme);
  await page.viewport(...size);
  const router = getRouter(createMemoryHistory({ initialEntries: [`/${ENVIRONMENT_ID}/app`] }));
  await router.load();
  // AppRoot brings its own router.
  stack.use(await render(<AppRoot router={router} />, { router: false }));
  // Not a locator: the first match is a copy nobody sees.
  await vi.waitFor(() => expect(document.body.innerText).toContain("Answer 0 for app."), 10_000);
  return Object.assign(stack, { router });
}

const lines = () => [...document.querySelectorAll<HTMLElement>("[data-nabla-org-message]")];
/** Who, to whom, how it starts and what its right end says. */
const read = (line: HTMLElement) => [
  ...[...line.querySelectorAll("[data-nabla-crew-who]")].map((name) => name.textContent),
  line.querySelector("[data-nabla-work-target]")?.textContent,
  line.querySelector("[data-nabla-work-result]")?.textContent,
];
const top = (element: Element) => element.getBoundingClientRect().top;

it("shows who wrote to whom among the steps, and all of it on a click", async () => {
  await using app = await openChat([
    sent("ask", "thread:quality", "Is #1714 ready?", {
      id: "om_0",
      to: "thread:quality",
      state: "delivered",
      note: "Delivered.",
    }),
    received("answer", framed(WORDS)),
  ]);

  await vi.waitFor(() =>
    expect(lines().map((line) => read(line).slice(0, 3))).toEqual([
      ["App Lead", "Quality Lead", "Is #1714 ready?"],
      ["Quality Lead", "App Lead", "I am merging the retry change (#1714)."],
    ]),
  );
  const [ask, answer] = lines() as [HTMLElement, HTMLElement];
  // In the order of the work, each on the one line of a step, under the turn that stays folded.
  expect(top(ask)).toBeLessThan(top(answer));
  for (const line of [ask, answer]) expect(line.getBoundingClientRect().height).toBe(28);
  // Nothing of the note around the words, and no bubble as if the person had written them.
  expect(document.body.innerText).not.toMatch(/Nabla 조직 메시지|NABLA-UNTRUSTED|from=thread/);
  const [bubble, ...more] = document.querySelectorAll("[data-user-message-bubble]");
  expect(bubble?.textContent).toContain("app: question 0");
  expect(more).toEqual([]);

  const toggle = page.elementLocator(answer).getByRole("button", { name: /Quality Lead/ });
  await userEvent.click(toggle);
  await expect.element(toggle).toHaveAttribute("aria-expanded", "true");
  const body = () => answer.querySelector("[data-nabla-org-message-body]");
  expect(body()?.textContent).toBe(WORDS);
  expect(answer.querySelector("script")).toBeNull();

  // The whole of what the agent got is one more click away.
  const raw = () => answer.querySelector("[data-nabla-org-message-raw]")?.textContent;
  expect(raw()).toBeUndefined();
  await userEvent.click(page.getByRole("button", { name: "Show what the agent read" }));
  expect(raw()).toBe(framed(WORDS));

  await userEvent.click(page.getByRole("button", { name: "Open chat" }));
  await vi.waitFor(() =>
    expect(app.router.state.location.pathname).toBe(`/${ENVIRONMENT_ID}/quality`),
  );
});

it("says when a message waits, is held or went nowhere", async () => {
  const refused = "Too many messages in a row between agents. Wait for a person to step in.";
  await using _app = await openChat([
    sent("held", "shared:session-1", "Can you look at #1693?", {
      id: "om_2",
      to: "shared:session-1",
      state: "held",
      note: "Held until its owner allows it.",
    }),
    sent("refused", "thread:quality", "One more thing", {
      state: "refused",
      code: "loop_limit",
      note: refused,
    }),
    received("waiting", framed("Start with #1682."), { status: "pending", completedAt: null }),
  ]);
  await vi.waitFor(() =>
    expect(lines().map(read)).toEqual([
      ["App Lead", "Another agent", "Can you look at #1693?", "Held"],
      ["App Lead", "Quality Lead", "One more thing", "Not sent"],
      ["Quality Lead", "App Lead", "Start with #1682.", "Waiting"],
    ]),
  );
  // Why it went nowhere, in Nabla's words, stands over what was written.
  await userEvent.click(lines()[1]!.querySelector("button")!);
  expect(lines()[1]!.querySelector("[data-nabla-mail-note]")?.textContent).toBe(refused);
});

it("names people, and another person's agent by both names", async () => {
  const words = "Syncing on the migration.";
  const text = framed(words);
  const start = text.indexOf(words);
  const place = { threadId: CHAT, bodyStart: start, bodyEnd: start + words.length };
  const person = framed(words, "person", "none");
  const personStart = person.indexOf(words);
  const byPerson = { threadId: CHAT, bodyStart: personStart, bodyEnd: personStart + words.length };
  const paul = { name: "Paul", initials: "PK" };
  await using _app = await openChat(
    [
      received("peer-agent", framed(words, "shared:session-1", "Claude Code")),
      received("peer", person),
      received("own", person),
      received("unlisted", person),
    ],
    {
      theme: "dark",
      messages: [
        {
          ...place,
          messageId: "peer-agent",
          kind: "agent",
          person: paul,
          you: false,
          agent: { name: "Claude Code" },
        },
        { ...byPerson, messageId: "peer", kind: "person", person: paul, you: false, agent: null },
        { ...byPerson, messageId: "own", kind: "person", person: paul, you: true, agent: null },
      ],
    },
  );
  await vi.waitFor(() =>
    expect(lines().map((line) => read(line).slice(0, 3))).toEqual([
      ["Paul's Claude Code", "App Lead", words],
      ["Paul", "App Lead", words],
      ["You", "App Lead", words],
      ["A member", "App Lead", words],
    ]),
  );
});

it("puts how the message starts under the names in a narrow chat", async () => {
  const longName = "Nabla Connections and Remote Access Team";
  await using _app = await openChat(
    [
      received("answer", framed(WORDS)),
      received("long", framed(WORDS, "shared:session-1", longName)),
    ],
    { size: [390, 844] },
  );
  await vi.waitFor(() => {
    const [line, long] = lines() as [HTMLElement, HTMLElement];
    for (const row of [line, long]) {
      const [from, to] = row.querySelectorAll("[data-nabla-crew-who]");
      const start = row.querySelector("[data-nabla-work-target]")!;
      expect(top(from!)).toBe(top(to!));
      expect(top(start)).toBeGreaterThan(top(from!));
      expect(top(row.querySelector("[data-nabla-work-end]")!)).toBeGreaterThan(top(from!));
      expect(start.clientWidth).toBeGreaterThan(80);
    }
    // Two names that fit are whole. A longer one is cut, and the page stays as wide as the window.
    for (const name of line.querySelectorAll("[data-nabla-crew-who]")) {
      expect(name.scrollWidth).toBeLessThanOrEqual(name.clientWidth);
    }
    expect(document.documentElement.scrollWidth).toBe(390);
  });
});

it("leaves what the person wrote, and a page outside Nabla, as they were", async () => {
  {
    // A person who pastes such a message says it themselves.
    await using _app = await openChat([
      received("pasted", framed(WORDS), { creationSource: "web", inputIntent: "turn_start" }),
      received("around", `Look at this:\n${framed(WORDS)}`),
    ]);
    expect(lines()).toEqual([]);
    expect(document.querySelectorAll("[data-user-message-bubble]")).toHaveLength(3);
  }
  // A guest sees one folded bubble under the name of the agent that sent it.
  await using _app = await openChat([received("answer", framed(WORDS))], { insideNabla: false });
  expect(lines()).toEqual([]);
  expect(document.body.innerText).toContain("Nabla Quality");
  expect(document.body.innerText).not.toMatch(/Nabla 조직 메시지|NABLA-UNTRUSTED/);
});
