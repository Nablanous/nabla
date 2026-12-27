import {
  EnvironmentId,
  type PreviewAutomationControlReason,
  PreviewAutomationControlInterruptedError,
  type PreviewAutomationError,
  PreviewAutomationExecutionError,
  PreviewAutomationInvalidSelectorError,
  type PreviewAutomationOperation,
  type PreviewAutomationSnapshotMetadata,
  type PreviewAutomationStatus,
  PreviewAutomationTargetNotEditableError,
  PreviewTabId,
  ProviderInstanceId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";

import type { McpThreadInvocationScope } from "../../mcp/McpInvocationContext.ts";
import {
  PreviewAutomationBroker,
  type PreviewAutomationInvokeInput,
} from "../../mcp/PreviewAutomationBroker.ts";
import type { PageLook } from "./pageWatch.ts";

/** One element of a made-up page. A test changes it as a page would. */
export interface FakeElement {
  readonly role: string;
  name?: string;
  /** Text directly inside. The value, for a field. */
  text?: string;
  url?: string;
  states?: ReadonlyArray<string>;
  children?: ReadonlyArray<FakeElement>;
  onClick?: () => void;
}

export const heading = (text: string): FakeElement => ({
  role: "heading",
  text,
  states: ["level=1"],
});
export const status = (text: string): FakeElement => ({ role: "status", text });
export const paragraph = (text: string): FakeElement => ({ role: "paragraph", text });
export const link = (name: string, url: string): FakeElement => ({ role: "link", name, url });
export const button = (name: string, onClick?: () => void): FakeElement => ({
  role: "button",
  name,
  ...(onClick === undefined ? {} : { onClick }),
});
export const textbox = (name: string, text?: string): FakeElement => ({
  role: "textbox",
  name,
  ...(text === undefined ? {} : { text }),
});
/** The browser's own drop-down. */
export const select = (name: string, ...options: ReadonlyArray<string>): FakeElement => ({
  role: "combobox",
  name,
  children: options.map((option, index) => ({
    role: "option",
    name: option,
    ...(index === 0 ? { states: ["selected"] } : {}),
  })),
});

export interface FakePage {
  readonly title: string;
  readonly elements: ReadonlyArray<FakeElement>;
}

type Entries = Pick<PreviewAutomationSnapshotMetadata, "consoleEntries" | "networkEntries">;
type Download = NonNullable<PreviewAutomationStatus["downloads"]>[number];

export interface FakeTab extends Entries {
  readonly tabId: PreviewTabId;
  readonly openerTabId: PreviewTabId | undefined;
  url: string;
  title: string;
  elements: ReadonlyArray<FakeElement>;
  /** What the page does once it had the time for it, such as when its server has answered. */
  readonly later: Array<() => void>;
  /** Runs before every look, for a page that changes by itself. */
  beforeLook: () => void;
  unanswered: boolean;
  saving: ReadonlyArray<string>;
  downloads: ReadonlyArray<Download>;
  dialog: PreviewAutomationStatus["dialog"];
  fileChooser: PreviewAutomationStatus["fileChooser"];
  controlledByPerson: boolean;
  consoleEntries: PreviewAutomationSnapshotMetadata["consoleEntries"];
  networkEntries: PreviewAutomationSnapshotMetadata["networkEntries"];
}

/** The page's state as the watcher in a real one counts it. */
interface Counted {
  document: number;
  changes: number;
  gone: number;
  tree: string;
}

const VIEWPORT = { width: 1_280, height: 800 };
/** Half as wide as the window, so that points in it have to be scaled. */
const PICTURE = { width: 640, height: 400 };
const TYPED_INTO: ReadonlySet<string> = new Set(["textbox", "searchbox", "spinbutton"]);

export const agentScope = (providerSessionId = "agent-1"): McpThreadInvocationScope => ({
  environmentId: EnvironmentId.make("environment-browser-test"),
  requestNamespace: providerSessionId,
  thread: {
    threadId: ThreadId.make("thread-browser-test"),
    providerSessionId,
    providerInstanceId: ProviderInstanceId.make("codex"),
  },
  client: undefined,
  capabilities: new Set(["preview"]),
  issuedAt: 1,
});

/** A browser with made-up pages, behind the operations that the real one offers. */
export const makeFakeBrowser = (pages: Readonly<Record<string, () => FakePage>> = {}) => {
  const tabs: Array<FakeTab> = [];
  const did: Array<string> = [];
  const looks: Array<PageLook> = [];
  const refs = new WeakMap<FakeElement, string>();
  const counted = new WeakMap<FakeTab, Counted>();
  const current = new Map<string, PreviewTabId>();
  const failures: Array<{
    readonly operation: PreviewAutomationOperation;
    readonly reason: string;
  }> = [];
  let lastRef = 0;
  let lastTab = 0;

  const refOf = (element: FakeElement) => {
    const ref = refs.get(element) ?? `e${++lastRef}`;
    refs.set(element, ref);
    return ref;
  };
  /** The text of the tree as Playwright writes it, each element in a line of its own on the screen. */
  const treeOf = ({ elements }: FakeTab) => {
    const lines: Array<string> = [];
    const write = (element: FakeElement, depth: number, y: number) => {
      const { children = [], name, role, states = [], text, url } = element;
      const marks = [...states, `ref=${refOf(element)}`, `box=8,${y},300,20`];
      const inside = text === undefined ? "" : ` ${JSON.stringify(text)}`;
      const indent = "  ".repeat(depth);
      lines.push(
        `${indent}- ${role}${name === undefined ? "" : ` ${JSON.stringify(name)}`} ${marks.map((mark) => `[${mark}]`).join(" ")}${inside === "" && url === undefined && children.length === 0 ? "" : `:${inside}`}`,
      );
      if (url !== undefined) lines.push(`${indent}  - /url: ${url}`);
      for (const child of children) write(child, depth + 1, y);
    };
    elements.forEach((element, index) => write(element, 0, index * 50));
    return lines.join("\n");
  };
  const count = (tab: FakeTab) => {
    const counts = counted.get(tab)!;
    const tree = treeOf(tab);
    if (tree !== counts.tree) {
      const now = new Set(tree.split("\n"));
      counts.changes += 1;
      if (counts.tree.split("\n").some((line) => !now.has(line))) counts.gone += 1;
      counts.tree = tree;
    }
    return counts;
  };
  const show = (tab: FakeTab, url: string, { elements, title }: FakePage) => {
    counted.set(tab, { ...counted.get(tab)!, document: counted.get(tab)!.document + 1 });
    Object.assign(tab, { url, title, elements });
  };

  const openTab = (openerTabId?: PreviewTabId): FakeTab => {
    const tab: FakeTab = {
      tabId: PreviewTabId.make(`tab_${++lastTab}_0f`),
      openerTabId,
      url: "about:blank",
      title: "",
      elements: [],
      later: [],
      beforeLook: () => {},
      unanswered: false,
      saving: [],
      downloads: [],
      dialog: null,
      fileChooser: null,
      controlledByPerson: false,
      consoleEntries: [],
      networkEntries: [],
    };
    tabs.push(tab);
    counted.set(tab, { document: 1, changes: 0, gone: 0, tree: "" });
    return tab;
  };
  const closeTab = (tab: FakeTab) => void tabs.splice(tabs.indexOf(tab), 1);

  const statusOf = (tab: FakeTab | undefined): PreviewAutomationStatus => ({
    available: true,
    visible: true,
    tabId: tab?.tabId ?? null,
    url: tab?.url ?? null,
    title: tab?.title ?? null,
    loading: false,
    dialog: tab?.dialog ?? null,
    fileChooser: tab?.fileChooser ?? null,
    downloads: tab?.downloads ?? [],
    ...(tab === undefined
      ? {}
      : {
          control: {
            owner: tab.controlledByPerson ? "human" : "agent",
            ownedByCaller: !tab.controlledByPerson,
            generation: 1,
          },
        }),
    tabs: tabs.map(({ openerTabId, tabId, url }) => ({
      tabId,
      url: url === "about:blank" ? null : url,
      ...(openerTabId === undefined ? {} : { openerTabId }),
    })),
  });

  const answer = (
    { input: given, operation, scope, tabId }: PreviewAutomationInvokeInput,
    refuse: (error: {
      readonly control?: PreviewAutomationControlReason;
      readonly reason?: string;
      readonly stale?: true;
      readonly locked?: true;
    }) => never,
  ): unknown => {
    const session = scope.thread.providerSessionId;
    const failing = failures.findIndex((failure) => failure.operation === operation);
    if (failing >= 0) {
      const [{ reason }] = failures.splice(failing, 1) as [(typeof failures)[number]];
      if (reason === "stale") refuse({ stale: true });
      refuse({ reason });
    }
    if (operation === "open") {
      const tab = openTab();
      current.set(session, tab.tabId);
      did.push("open a tab");
      return statusOf(tab);
    }
    const named = tabId ?? current.get(session);
    const tab = named === undefined ? tabs.at(-1) : tabs.find((open) => open.tabId === named);
    if (operation === "status") {
      if (tab === undefined) current.delete(session);
      return statusOf(tab);
    }
    if (tab === undefined) return refuse({ control: "closed" });
    current.set(session, tab.tabId);
    const input = given as Readonly<Record<string, any>>;

    if (operation === "snapshot") {
      const look = input.look as PageLook;
      looks.push(look);
      if (look.rest !== "now") for (const change of tab.later.splice(0)) change();
      tab.beforeLook();
      if (tab.dialog !== null) refuse({ control: "dialogPending" });
      const { changes, document, gone, tree } = count(tab);
      const [id, oldChanges, oldGone] = look.since?.split(":") ?? [];
      const name = `d${document}:${changes}:${gone}`;
      const same =
        look.rest === "now" &&
        id === `d${document}` &&
        (look.untilGone === true ? oldGone === String(gone) : oldChanges === String(changes));
      const { saving, unanswered } = tab;
      if (same || look.glance === true) return { same, look: name, saving, unanswered };
      const { consoleEntries, networkEntries, title, url } = tab;
      const pixels = input.pixelsRequired === true ? { mimeType: "image/png", data: "AAEC" } : {};
      return {
        same: false,
        look: name,
        saving,
        unanswered,
        url,
        title,
        accessibilityTree: tree,
        consoleEntries,
        networkEntries,
        viewport: VIEWPORT,
        screenshot: { ...PICTURE, ...pixels },
      };
    }

    if (tab.controlledByPerson) refuse({ control: "humanControl" });
    if (tab.dialog !== null && operation !== "dialog" && operation !== "close") {
      refuse({ control: "dialogPending" });
    }
    const all = (elements: ReadonlyArray<FakeElement>): ReadonlyArray<FakeElement> =>
      elements.flatMap((element) => [element, ...all(element.children ?? [])]);
    const elementAt = (locator: unknown) =>
      all(tab.elements).find((element) => `aria-ref=${refOf(element)}` === locator) ??
      refuse({ stale: true });
    const spot = (at: Readonly<Record<string, any>>) => {
      if (at.locator === undefined) return `${at.x},${at.y}`;
      const { name, role, text } = elementAt(at.locator);
      return name ?? text ?? role;
    };
    switch (operation) {
      case "navigate": {
        did.push(`open ${input.url}`);
        const page = pages[input.url as string];
        if (page === undefined)
          refuse({ reason: `Navigation to ${input.url} failed: ERR_ABORTED` });
        show(tab, input.url as string, page!());
        return statusOf(tab);
      }
      case "click": {
        const how = input.clickCount === 2 ? "double-click" : `${input.button ?? "left"} click`;
        did.push(`${how} ${spot(input)}`);
        if (input.locator !== undefined) elementAt(input.locator).onClick?.();
        return {};
      }
      case "type": {
        if (input.locator === undefined) {
          did.push(`type ${input.text}`);
          return {};
        }
        const field = elementAt(input.locator);
        if (!TYPED_INTO.has(field.role)) refuse({ locked: true });
        field.text = input.clear === true ? input.text : `${field.text ?? ""}${input.text}`;
        did.push(`${input.clear === true ? "fill" : "type"} ${field.name} = ${field.text}`);
        return {};
      }
      case "select": {
        const field = elementAt(input.locator);
        for (const option of field.children ?? []) {
          option.states = input.values.includes(option.name) ? ["selected"] : [];
        }
        did.push(`select ${field.name} = ${input.values.join(", ")}`);
        return {};
      }
      case "hover":
        did.push(`hover ${spot(input)}`);
        return {};
      case "press":
        did.push(`press ${[...input.modifiers, input.key].join("+")}`);
        return {};
      case "drag":
        did.push(
          input.source === undefined
            ? `drag ${spot(input.from)} to ${spot(input.to)}`
            : `drag ${spot({ locator: input.source })} to ${spot({ locator: input.target })}`,
        );
        return {};
      case "upload":
        if (input.locator === undefined && tab.fileChooser === null) {
          refuse({ reason: "No file chooser is open." });
        }
        if (input.locator !== undefined && elementAt(input.locator).name !== "File") {
          refuse({ reason: "This is no file input." });
        }
        tab.fileChooser = null;
        did.push(`upload ${input.paths.join(", ")}`);
        return {};
      case "evaluate":
        did.push(/^\(\(\)/u.test(input.expression) ? "scroll" : input.expression);
        return true;
      case "dialog":
        if (tab.dialog === null) refuse({ reason: "No dialog is pending." });
        tab.dialog = null;
        did.push(`${input.accept ? "accept" : "dismiss"} ${input.promptText ?? ""}`.trim());
        return {};
      case "close":
        closeTab(tab);
        did.push("close the tab");
        return {};
      default:
        return refuse({ reason: `The made-up browser has no ${operation}.` });
    }
  };

  const invoke = (request: PreviewAutomationInvokeInput) =>
    Effect.suspend((): Effect.Effect<unknown, PreviewAutomationError> => {
      const about = {
        operation: request.operation,
        environmentId: request.scope.environmentId,
        ...request.scope.thread,
        clientId: "server-browser",
        connectionId: "connection-1",
        requestId: "request-1",
        timeoutMs: request.timeoutMs ?? 15_000,
        remoteTag: "Error",
        remoteMessageLength: 0,
        cause: undefined,
      };
      let failure: PreviewAutomationError | undefined;
      try {
        return Effect.succeed(
          answer(request, ({ control, locked, reason, stale }) => {
            failure = stale
              ? new PreviewAutomationInvalidSelectorError({ ...about, staleRef: true })
              : locked
                ? new PreviewAutomationTargetNotEditableError(about)
                : control === undefined
                  ? new PreviewAutomationExecutionError({ ...about, reason: reason ?? "" })
                  : new PreviewAutomationControlInterruptedError({ ...about, reason: control });
            throw failure;
          }),
        );
      } catch (cause) {
        return failure === undefined ? Effect.die(cause) : Effect.fail(failure);
      }
    });

  return {
    layer: Layer.mock(PreviewAutomationBroker)({
      invoke: invoke as PreviewAutomationBroker["Service"]["invoke"],
    }),
    tabs,
    /** What was done in the pages, in order. */
    did,
    looks,
    openTab,
    closeTab,
    show,
    /** Lets the next operation of this kind fail, as `stale` or for a reason of the browser's. */
    failNext: (operation: PreviewAutomationOperation, reason: string) =>
      void failures.push({ operation, reason }),
  };
};
export type FakeBrowser = ReturnType<typeof makeFakeBrowser>;
