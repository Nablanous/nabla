import {
  EnvironmentId,
  ProviderDriverKind,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";

import { makeTestFolderTrust, makeTestNablaHost } from "../../test/nablaHost";
import { act, fakeTimers, render } from "../../test/render";
import { Menu, MenuPopup, MenuTrigger } from "../components/ui/menu";
import { deriveProviderInstanceEntries } from "../providerInstances";
import { AppAtomRegistryProvider } from "../rpc/atomRegistry";
import { readThreadShell } from "../state/entities";
import { usePrimaryEnvironmentId } from "../state/environments";
import {
  needsTrust,
  readFolderTrust,
  reopenFolderQuestion,
  useFolderQuestion,
} from "./folderTrust";
import { LIST_STANDS_MS, NablaFolderTrustCard, NablaFolderTrustItem } from "./NablaFolderTrust";
import { NablaThreadRequests } from "./NablaThreadRequests";
import { type NablaThreadRequestsProps, setNablaHost } from "./native/host";

vi.mock("../state/entities", { spy: true });
vi.mock("../state/environments", { spy: true });

const THIS_PC = EnvironmentId.make("this-pc");
const PARENTS: Record<string, string> = {
  child: "conversation",
  grandchild: "child",
  loop: "loop",
};
const ASKED = ["conversation", "child", "grandchild", "elsewhere", "loop"];

/** Inside a Nabla that lists which of `ASKED` belong to the conversation it is given. */
function insideNabla() {
  vi.mocked(usePrimaryEnvironmentId).mockReturnValue(THIS_PC);
  vi.mocked(readThreadShell).mockImplementation(({ threadId }) =>
    threadId in PARENTS
      ? ({ lineage: { parentThreadId: PARENTS[threadId]! } } as ReturnType<typeof readThreadShell>)
      : null,
  );
  const threadRequests = ({ within, live }: NablaThreadRequestsProps) => (
    <p data-live={live}>{ASKED.filter(within).join(" ")}</p>
  );
  setNablaHost(
    makeTestNablaHost({
      views: { inbox: () => null, tasks: () => null, team: null, threadRequests },
    }),
  );
  return { [Symbol.dispose]: () => setNablaHost(null) };
}

const on = (environmentId: EnvironmentId) => ({
  environmentId,
  threadId: ThreadId.make("conversation"),
});

it("gives Nabla the conversation and every thread its agents opened", async () => {
  using _host = insideNabla();
  await using screen = await render(<NablaThreadRequests threadRef={on(THIS_PC)} live />);
  await expect.element(screen.getByText("conversation child grandchild")).toBeVisible();
  expect(screen.container.querySelector("[data-live='true']")).not.toBeNull();
});

it("draws nothing for another computer's conversation, an unsent draft or a page outside Nabla", async () => {
  {
    using _host = insideNabla();
    await using screen = await render(
      <>
        <NablaThreadRequests threadRef={on(EnvironmentId.make("studio-pc"))} live />
        <NablaThreadRequests threadRef={null} live={false} />
      </>,
    );
    expect(screen.container.textContent).toBe("");
  }
  await using screen = await render(<NablaThreadRequests threadRef={on(THIS_PC)} live />);
  expect(screen.container.textContent).toBe("");
});

const FOLDER = "C:/work/app";
const TITLE = "This project starts programs by itself";
const HOOK = {
  key: "hook-1",
  kind: "hook",
  file: ".claude/settings.json",
  name: "SessionStart",
  what: "node notify.js",
  trust: null as boolean | null,
};
const SERVER = {
  key: "server-1",
  kind: "server",
  file: ".mcp.json",
  name: "notes",
  what: "npx notes-mcp",
  trust: null as boolean | null,
};
const PLUGIN = {
  key: "plugin-1",
  kind: "plugin",
  file: ".opencode/plugins/notify.js",
  name: "notify.js",
  what: "",
  trust: null as boolean | null,
};

/** What Nabla's own page hands over: the agents' states and what was found (contract 4.15). */
const found = (state: string, things: ReadonlyArray<object>) => ({
  folder: FOLDER,
  agents: { claude: state, opencode: state, codex: "none", antigravity: state },
  things: things.map((thing) => ({ known: true, agents: ["claude", "opencode"], ...thing })),
});
const agent = (folderAgent: string, displayName: string) =>
  deriveProviderInstanceEntries([
    {
      instanceId: ProviderInstanceId.make(folderAgent),
      driver: ProviderDriverKind.make(folderAgent),
      displayName,
      folderAgent,
      enabled: true,
      installed: true,
      version: "1.0.0",
      status: "ready",
      auth: { status: "authenticated" },
      checkedAt: "2026-03-17T19:12:28.000Z",
      models: [],
      slashCommands: [],
      skills: [],
    },
  ]);
const CLAUDE = agent("claude", "Claude Code");

/** Inside a Nabla that found this in the project; the question somebody opened again is closed. */
function inProject(data: unknown) {
  vi.mocked(usePrimaryEnvironmentId).mockReturnValue(THIS_PC);
  const folderTrust = makeTestFolderTrust(data);
  setNablaHost(makeTestNablaHost({ folderTrust }));
  return {
    ...folderTrust,
    [Symbol.dispose]: () => {
      reopenFolderQuestion(null);
      setNablaHost(null);
    },
  };
}

interface ChatProps {
  readonly picked?: typeof CLAUDE;
  readonly working?: boolean;
  readonly environmentId?: EnvironmentId;
  readonly folder?: string;
}
const Chat = (props: ChatProps) => (
  <AppAtomRegistryProvider>
    <Card {...props} />
  </AppAtomRegistryProvider>
);
function Card(props: ChatProps) {
  const { picked = CLAUDE, working = false, environmentId = THIS_PC, folder = FOLDER } = props;
  return (
    <NablaFolderTrustCard
      question={useFolderQuestion({ environmentId, folder, picked, working })}
    />
  );
}
/** Each line of the card's list: what starts, where from, and whether it is new. */
const lines = (card: Element) =>
  [...card.querySelectorAll("li")].map((line) =>
    [...line.querySelectorAll("code, span")].map((part) => part.textContent),
  );

it("shows what a project starts, and keeps the person's answer to all of it", async () => {
  using project = inProject(found("ask", [HOOK, SERVER, PLUGIN]));
  await using screen = await render(<Chat />);
  const card = screen.getByRole("group", { name: TITLE });
  await expect.element(card).toBeVisible();
  expect(project.follow).toHaveBeenCalledWith(FOLDER);
  // The command as written, then what it is and its file.
  expect(lines(card.element())).toEqual([
    ["node notify.js", "Hook in .claude/settings.json"],
    ["npx notes-mcp", "MCP server in .mcp.json"],
    ["notify.js", "Plugin in .opencode/plugins/notify.js"],
  ]);
  await expect.element(card.getByText("3 items")).toBeVisible();
  await expect.element(card.getByRole("button", { name: "Close" })).not.toBeInTheDocument();
  await card.getByRole("button", { name: "Use without them" }).click();
  expect(project.answer.mock.calls).toEqual([[FOLDER, ["hook-1", "server-1", "plugin-1"], false]]);
  await act(() =>
    project.say(
      found(
        "without",
        [HOOK, SERVER, PLUGIN].map((thing) => ({ ...thing, trust: false })),
      ),
    ),
  );
  await expect.element(card).not.toBeInTheDocument();
});

it("asks again when something was added, and shows that first", async () => {
  using project = inProject(
    found("ask", [
      { ...HOOK, trust: true },
      { ...SERVER, trust: null },
    ]),
  );
  await using screen = await render(<Chat />);
  const card = screen.getByRole("group", { name: TITLE });
  await expect.element(card).toBeVisible();
  expect(lines(card.element())).toEqual([
    ["npx notes-mcp", "MCP server in .mcp.json", "New"],
    ["node notify.js", "Hook in .claude/settings.json"],
  ]);
  await card.getByRole("button", { name: "Trust and use" }).click();
  expect(project.answer.mock.calls).toEqual([[FOLDER, ["server-1", "hook-1"], true]]);
});

it("says that its list changed, and takes a trust only after that list stood for a moment", async () => {
  using project = inProject(found("ask", [HOOK]));
  await using screen = await render(<Chat />);
  const card = screen.getByRole("group", { name: TITLE });
  const trust = card.getByRole("button", { name: "Trust and use" });
  const changed = card.getByRole("status");
  await expect.element(trust).toBeEnabled();
  await expect.element(changed).not.toBeInTheDocument();
  expect(card.element().textContent).not.toContain("items");
  using _timers = fakeTimers();
  await act(() => project.say(found("ask", [HOOK, SERVER])));
  expect(changed.element().textContent).toBe("This list changed while it was open.");
  expect(trust.element()).toHaveProperty("disabled", true);
  // Leaving them out is never the wrong press.
  expect(card.getByRole("button", { name: "Use without them" }).element()).toHaveProperty(
    "disabled",
    false,
  );
  // Another change starts the wait anew.
  await act(() => vi.advanceTimersByTime(LIST_STANDS_MS - 1));
  await act(() => project.say(found("ask", [HOOK, SERVER, PLUGIN])));
  await act(() => vi.advanceTimersByTime(LIST_STANDS_MS - 1));
  expect(trust.element()).toHaveProperty("disabled", true);
  await act(() => vi.advanceTimersByTime(1));
  expect(trust.element()).toHaveProperty("disabled", false);
  expect(changed.elements()).toHaveLength(1);
  // The wait of a list that is gone again does not count for the one that came back.
  await act(() => project.say(found("ask", [HOOK])));
  await act(() => project.say(found("ask", [HOOK, SERVER, PLUGIN])));
  await act(() => vi.advanceTimersByTime(LIST_STANDS_MS));
  expect(trust.element()).toHaveProperty("disabled", false);
});

it("opens another project's question as a new one", async () => {
  using project = inProject(found("ask", [HOOK]));
  await using screen = await render(<Chat />);
  const card = screen.getByRole("group", { name: TITLE });
  await expect.element(card).toBeVisible();
  await act(() => project.say(found("ask", [HOOK, SERVER])));
  await expect.element(card.getByRole("status")).toBeVisible();
  // The other project's list was not open before, so it has not changed either.
  await screen.rerender(<Chat folder="C:/work/another" />);
  await expect.element(card.getByRole("status")).not.toBeInTheDocument();
  await expect.element(card.getByRole("button", { name: "Trust and use" })).toBeEnabled();
});

it("asks nothing where the picked agent starts nothing, on another computer or outside Nabla", async () => {
  {
    using project = inProject(found("ask", [HOOK]));
    await using screen = await render(
      <>
        <Chat picked={agent("codex", "Codex")} />
        <Chat picked={[]} />
        <Chat environmentId={EnvironmentId.make("studio-pc")} />
      </>,
    );
    expect(screen.container.textContent).toBe("");
    // The other computer's folder is not even looked at here.
    expect(project.follow).toHaveBeenCalledTimes(2);
    await act(() => project.say(found("trusted", [{ ...HOOK, trust: true }])));
    await screen.rerender(<Chat />);
    expect(screen.container.textContent).toBe("");
    await act(() => project.say(null));
    expect(screen.container.textContent).toBe("");
  }
  await using screen = await render(<Chat />);
  expect(screen.container.textContent).toBe("");
});

it("keeps the way to the question in the permissions menu, also where only another agent starts something", async () => {
  using project = inProject(found("ask", [HOOK]));
  const codex = agent("codex", "Codex");
  const InMenu = ({ picked }: Required<Pick<ChatProps, "picked">>) => (
    <AppAtomRegistryProvider>
      <Card picked={picked} />
      <Menu>
        <MenuTrigger>Permissions</MenuTrigger>
        <MenuPopup>
          <NablaFolderTrustItem environmentId={THIS_PC} folder={FOLDER} picked={picked} />
        </MenuPopup>
      </Menu>
    </AppAtomRegistryProvider>
  );
  await using screen = await render(<InMenu picked={codex} />);
  const card = screen.getByRole("group", { name: TITLE });
  const row = screen.getByRole("menuitem");
  const menu = screen.getByRole("button", { name: "Permissions" });
  // This chat's agent starts nothing here, so nothing is asked. A team's step may start another.
  await expect.element(card).not.toBeInTheDocument();
  await menu.click();
  await expect.element(row).toHaveTextContent("This project's programsNot decided");
  await row.click();
  await expect.element(card.getByText("Not decided")).toBeVisible();
  await card.getByRole("button", { name: "Trust and use" }).click();
  expect(project.answer.mock.calls).toEqual([[FOLDER, ["hook-1"], true]]);
  await act(() => project.say(found("trusted", [{ ...HOOK, trust: true }])));
  await expect.element(card).not.toBeInTheDocument();
  await menu.click();
  await expect.element(row).toHaveTextContent("This project's programsTrusted");

  // The open question itself is above the composer, and what starts nothing needs no row.
  await act(() => project.say(found("ask", [HOOK])));
  await screen.rerender(<InMenu picked={CLAUDE} />);
  await expect.element(row).not.toBeInTheDocument();
  await screen.rerender(<InMenu picked={codex} />);
  await expect.element(row).toBeVisible();
  await act(() => project.say(found("none", [HOOK])));
  await expect.element(row).not.toBeInTheDocument();
});

it("cannot trust what Nabla could not read, and names the agent that has no way without it", async () => {
  const unreadable = {
    key: "file-1",
    kind: "unreadable",
    file: ".agents/hooks.json",
    name: "",
    what: "Nabla could not read it.",
    trust: null,
    known: false,
    agents: ["antigravity"],
  };
  using project = inProject(found("ask", [unreadable]));
  await using screen = await render(<Chat picked={agent("antigravity", "Antigravity")} />);
  const card = screen.getByRole("group", { name: TITLE });
  await expect
    .element(card.getByRole("listitem"))
    .toHaveTextContent(".agents/hooks.jsonNabla could not read it.");
  await expect
    .element(card.getByText("Nabla can't read all of it, so it can't be trusted."))
    .toBeVisible();
  await expect.element(card.getByText("Antigravity can't run here without them.")).toBeVisible();
  await expect.element(card.getByRole("button", { name: "Trust and use" })).toBeDisabled();
  await card.getByRole("button", { name: "Use without them" }).click();
  expect(project.answer.mock.calls).toEqual([[FOLDER, ["file-1"], false]]);
});

it("a part that Nabla could not read keeps only the agents that read it from being trusted", async () => {
  const things = (trust: boolean | null) => [
    { ...HOOK, trust },
    {
      key: "file-1",
      kind: "unreadable",
      file: ".gemini/settings.json",
      name: "settings.json",
      what: "Nabla could not read it.",
      known: false,
      agents: ["gemini"],
      trust: trust === null ? null : false,
    },
  ];
  const say = (claude: string, gemini: string, trust: boolean | null) => ({
    ...found("none", things(trust)),
    agents: { claude, gemini, codex: "none" },
  });
  const cannot = "Nabla can't read all of it, so it can't be trusted.";
  using project = inProject(say("ask", "ask", null));
  await using screen = await render(<Chat />);
  const card = screen.getByRole("group", { name: TITLE });
  const trust = card.getByRole("button", { name: "Trust and use" });
  const leave = card.getByRole("button", { name: "Use without them" });
  await expect.element(trust).toBeEnabled();
  await expect.element(card.getByText(cannot)).not.toBeInTheDocument();
  // Together with the agent that reads it the answer would not hold for both.
  await screen.rerender(<Chat picked={[...CLAUDE, ...agent("gemini", "Gemini CLI")]} />);
  await expect.element(trust).toBeDisabled();
  await expect.element(card.getByText(cannot)).toBeVisible();
  await screen.rerender(<Chat />);
  await trust.click();
  expect(project.answer.mock.calls).toEqual([[FOLDER, ["hook-1", "file-1"], true]]);

  await act(() => {
    project.say(say("trusted", "without", true));
    reopenFolderQuestion(FOLDER);
  });
  await expect.element(card.getByText("Trusted", { exact: true })).toBeVisible();
  await expect.element(trust).not.toBeInTheDocument();
  await screen.rerender(<Chat picked={agent("codex", "Codex")} />);
  await expect.element(card.getByText("Trusted", { exact: true })).toBeVisible();
  await screen.rerender(<Chat picked={agent("gemini", "Gemini CLI")} />);
  await expect.element(card.getByText("Left out", { exact: true })).toBeVisible();
  await expect.element(trust).toBeDisabled();
  // The other agent's trust can be taken back from here as well.
  await expect.element(leave).toBeEnabled();
  // Trusted for one of two agents is not trusted for both.
  await screen.rerender(<Chat picked={[...CLAUDE, ...agent("gemini", "Gemini CLI")]} />);
  await expect.element(card.getByText("Left out", { exact: true })).toBeVisible();

  // From an agent that starts nothing here, one that can be trusted is enough to choose again.
  await screen.rerender(<Chat picked={agent("codex", "Codex")} />);
  await act(() => project.say(say("without", "without", false)));
  await expect.element(card.getByText("Left out", { exact: true })).toBeVisible();
  await expect.element(leave).not.toBeInTheDocument();
  await expect.element(trust).toBeEnabled();
  // Nothing here can be trusted by anybody.
  await act(() =>
    project.say({ ...found("none", things(false).slice(1)), agents: { gemini: "without" } }),
  );
  await expect.element(card.getByText(cannot)).toBeVisible();
  await expect.element(card.getByText("Left out", { exact: true })).toBeVisible();
  await expect.element(leave).not.toBeInTheDocument();
  await expect.element(trust).toBeDisabled();
});

it("takes no second answer while the first is being kept", async () => {
  using project = inProject(found("ask", [HOOK]));
  let kept = () => {};
  project.answer.mockReturnValueOnce(
    new Promise<void>((resolve) => {
      kept = resolve;
    }),
  );
  await using screen = await render(<Chat />);
  const trust = screen.getByRole("button", { name: "Trust and use" });
  const leave = screen.getByRole("button", { name: "Use without them" });
  await trust.click();
  await expect.element(trust).toBeDisabled();
  await expect.element(leave).toBeDisabled();
  await act(() => kept());
  await expect.element(trust).toBeEnabled();
  await expect.element(leave).toBeEnabled();
});

it("an answer that was not kept says why and leaves the question open", async () => {
  using project = inProject(found("ask", [HOOK]));
  project.answer.mockRejectedValueOnce(
    new Error("Couldn't save your answer — it changed, so look at it again"),
  );
  await using screen = await render(<Chat />);
  const trust = screen.getByRole("button", { name: "Trust and use" });
  await trust.click();
  await expect
    .element(screen.getByRole("alert"))
    .toHaveTextContent("Couldn't save your answer — it changed, so look at it again");
  await expect.element(trust).toBeEnabled();
  await trust.click();
  await expect.element(screen.getByRole("alert")).not.toBeInTheDocument();
  expect(project.answer).toHaveBeenCalledTimes(2);
});

it("opened again, it shows the answer and only the other choice", async () => {
  using project = inProject(found("trusted", [{ ...HOOK, trust: true }]));
  await using screen = await render(<Chat />);
  await act(() => reopenFolderQuestion("C:/work/another"));
  expect(screen.container.textContent).toBe("");
  const card = screen.getByRole("group", { name: TITLE });
  await act(() => reopenFolderQuestion(FOLDER));
  await expect.element(card.getByText("Trusted", { exact: true })).toBeVisible();
  await expect.element(card.getByRole("button", { name: "Trust and use" })).not.toBeInTheDocument();
  await card.getByRole("button", { name: "Close" }).click();
  await expect.element(card).not.toBeInTheDocument();

  await act(() => reopenFolderQuestion(FOLDER));
  await card.getByRole("button", { name: "Use without them" }).click();
  expect(project.answer.mock.calls).toEqual([[FOLDER, ["hook-1"], false]]);
  await expect.element(card).not.toBeInTheDocument();

  // One part left out is enough: an answer given earlier to another part does not make it trusted.
  // That other part can still be taken back.
  await act(() => {
    project.say(
      found("without", [
        { ...HOOK, trust: false },
        { ...SERVER, trust: true },
      ]),
    );
    reopenFolderQuestion(FOLDER);
  });
  await expect.element(card.getByText("Left out", { exact: true })).toBeVisible();
  await expect.element(card.getByRole("button", { name: "Use without them" })).toBeEnabled();
  // So it is where the picked agent starts none of it.
  await screen.rerender(<Chat picked={agent("codex", "Codex")} />);
  await expect.element(card.getByText("Left out", { exact: true })).toBeVisible();
  await screen.rerender(<Chat />);
  await act(() => project.say(found("without", [{ ...HOOK, trust: false }])));
  await expect
    .element(card.getByRole("button", { name: "Use without them" }))
    .not.toBeInTheDocument();
  await expect.element(card.getByRole("button", { name: "Trust and use" })).toBeEnabled();
});

it("looks at the project again when the agent has finished", async () => {
  using project = inProject(found("trusted", [{ ...HOOK, trust: true }]));
  await using screen = await render(<Chat />);
  await screen.rerender(<Chat working />);
  expect(project.refresh).not.toHaveBeenCalled();
  await screen.rerender(<Chat />);
  await vi.waitFor(() => expect(project.refresh).toHaveBeenCalledTimes(1));
});

it("reads only what it knows, and takes a state it does not know for an open question", () => {
  const read = (data: unknown) => readFolderTrust({ phase: "ready", data, error: null });
  for (const nothing of [null, [], "x", {}, { agents: {} }, { agents: [], things: [] }]) {
    expect(read(nothing)).toBeNull();
  }
  expect(readFolderTrust(null)).toBeNull();
  const now = read({
    agents: { claude: "later", codex: "none", grok: "without", kimi: "trusted" },
    things: [null, { kind: "hook" }, { ...HOOK, kind: "robot", trust: "yes", agents: ["claude"] }],
  })!;
  expect([...now.agents]).toEqual([
    ["claude", "ask"],
    ["grok", "without"],
    ["kimi", "trusted"],
  ]);
  // Nothing said that all of it is here, and an answer that is no answer counts as none.
  expect(now.things).toEqual([
    {
      key: "hook-1",
      what: "node notify.js",
      where: "robot in .claude/settings.json",
      trust: null,
      known: false,
      agents: ["claude"],
    },
  ]);
});

it("knows the sentences of an agent that would not start without a project's programs", () => {
  // What the engine and its adapters write (`folderStart`, `nablaHarness.ts`).
  for (const message of [
    "This agent can't leave out this project's programs. Trust the project or pick another agent.",
    "Update Gemini CLI to 0.57 or later, or trust this project.",
    "Nabla could not read Grok Build's trusted_folders.toml. Fix it, or trust this project.",
    "Grok Build itself trusts this project. Trust it in Nabla too, or pick another agent.",
    'Nabla keeps "/hooks-trust" back here. Trust this project in Nabla on its computer instead.',
  ]) {
    expect([message, needsTrust(message)]).toEqual([message, true]);
  }
  for (const message of [
    "The model provider stopped the response.",
    "Do not trust this projector.",
    'Nabla keeps "/always-approve" back here. Choose Full access in this chat to use it.',
  ]) {
    expect([message, needsTrust(message)]).toEqual([message, false]);
  }
});
