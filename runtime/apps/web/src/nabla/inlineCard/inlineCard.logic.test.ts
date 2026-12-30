import {
  type NablaBuildCapabilityInput,
  type NablaCapabilityActionCard,
  NablaCapabilityDecision,
} from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";
import { BoxIcon } from "lucide-react";
import { describe, expect, it } from "vite-plus/test";

import type { NablaApp, NablaAppStatus } from "../connectApps/appConnections";
import { cardAnswers } from "./cardAnswers";
import {
  agentDecision,
  appStatusOf,
  builderShown,
  cardText,
  closedCard,
  itemDecision,
  replyShown,
  reviewText,
  shownCard,
} from "./inlineCard.logic";
import { inlineCardCopy } from "./inlineCardCopy";

const pending = { status: "pending" as const, description: "Does a thing.", icon: "box" };
const ITEMS = [
  { ...pending, id: "parts_check", kind: "skill", mode: "attach", title: "Parts check" },
  { ...pending, id: "parts", kind: "plugin", mode: "attach", title: "Parts", provider: "mcp" },
  { ...pending, id: "fusion", kind: "app", mode: "attach", title: "Fusion" },
] as const;

const proposal = (agent: boolean): NablaBuildCapabilityInput => ({
  version: 1,
  type: "capability_suggestion",
  id: "cad_review",
  question: "Create this agent?",
  reason: "Compare part lists.",
  ...(agent
    ? {
        agent: {
          id: "cad",
          name: "CAD reviewer",
          description: "Reviews parts.",
          instructions: "Compare the lists.",
          access: "read",
        },
      }
    : {}),
  items: ITEMS.map((item) => (agent ? item : { ...item, target_agent_id: "cad" })),
});
const message = { threadId: "thread-1", messageId: "message-1" };
const validDecision = Schema.decodeUnknownSync(NablaCapabilityDecision, {
  onExcessProperty: "error",
});

const card = (change: Partial<NablaCapabilityActionCard> = {}): NablaCapabilityActionCard => ({
  id: "cad",
  kind: "agent_create",
  mode: "create",
  title: "CAD reviewer",
  icon: "bot",
  action: "capability",
  status: "pending",
  ...change,
});
const launched = card({
  status: "succeeded",
  result: {
    id: "cad",
    agentId: "cad",
    launch: { action: "openAgent", agentId: "cad", instanceId: "nabla-cad" },
  },
});

const catalog = (agents: Record<string, NablaAppStatus>) =>
  [
    {
      id: "fusion",
      name: "Fusion",
      icon: BoxIcon,
      category: "Design",
      capabilities: ["cad"],
      unavailable: null,
      connected: false,
      agents,
    },
  ] satisfies ReadonlyArray<NablaApp>;

describe("capability decisions", () => {
  it("creates the agent on its base with the parts the person kept", () => {
    const decision = agentDecision(proposal(true), message, ["parts", "fusion"], "claude");
    expect(validDecision(decision)).toMatchObject({
      action: "accept",
      baseAgent: "claude",
      selected_ids: ["parts", "fusion"],
    });
    expect(validDecision(agentDecision(proposal(true), message, [], "claude"))).not.toHaveProperty(
      "selected_ids",
    );
  });

  it("waits for a base, and an item card decides only its own item", () => {
    expect(agentDecision(proposal(true), message, ["parts"], undefined)).toBeNull();
    expect(validDecision(itemDecision(proposal(false), message, "parts"))).toMatchObject({
      target_agent_id: "cad",
      selected_ids: ["parts"],
    });
    expect(itemDecision(proposal(true), message, "parts")).toBeNull();
  });
});

describe("shownCard", () => {
  it("keeps what this device saw settle over a handle made after a reload", () => {
    expect(shownCard(card(), card(), launched)).toBe(launched);
    const live = { ...launched };
    expect(shownCard(card(), live, launched)).toBe(live);
  });

  it("shows where Connect Apps has an app nobody pressed here", () => {
    const app = card({ id: "fusion", kind: "app_connect", mode: "attach", action: "connect_app" });
    expect(shownCard(app, undefined, null, { status: "succeeded" }).status).toBe("succeeded");
    const running = { ...app, status: "running" as const };
    expect(shownCard(app, running, null, { status: "failed", error_message: "No" })).toBe(running);
    const unsupported = { ...app, action: "unsupported" as const };
    expect(shownCard(unsupported, undefined, null, { status: "succeeded" })).toBe(unsupported);
  });

  it("closes a failed card without what Nabla recorded", () => {
    expect(closedCard({ ...launched, status: "failed", error_message: "Couldn't" })).toEqual(
      card({ status: "declined" }),
    );
  });
});

describe("appStatusOf", () => {
  it.each([
    [{ state: "idle" }, { status: "pending" }],
    [{ state: "needs_sign_in" }, { status: "running" }],
    [{ state: "connected" }, { status: "succeeded" }],
    [{ state: "cancelled" }, { status: "declined" }],
    [
      { state: "failed", code: "auth", reason: "Sign in again" },
      { status: "failed", error_message: "Sign in again" },
    ],
  ] as const)("reads %o as %o", (state, shown) => {
    expect(appStatusOf(catalog({ cad: state }), "fusion", "cad")).toEqual(shown);
  });

  it("waits for an agent the catalog doesn't list yet", () => {
    expect(appStatusOf(catalog({}), "fusion", "cad")).toEqual({ status: "pending" });
    expect(appStatusOf(null, "fusion", "cad")).toEqual({ status: "pending" });
  });
});

describe("builder replies", () => {
  it.each([
    ["✓ CAD Designer, Fusion", { status: "succeeded" }],
    ["✓ Reviewer, CAD Designer  ✕ Fusion\nFusion: Not running", { status: "succeeded" }],
    ["✕ CAD Designer, Reviewer", { status: "declined" }],
    ["Cancelled", { status: "declined" }],
    [
      "✕ Couldn't create CAD Designer\nThat name is taken.",
      { status: "failed", error_message: "Couldn't create CAD Designer" },
    ],
    ["Queued message", { status: "running" }],
  ])("reads %j for its card as %o", (reply, shown) => {
    expect(replyShown(reply, "CAD Designer")).toEqual(shown);
  });

  it("stands at the save until the card replies", () => {
    const state = { reply: null, busy: false, problem: null };
    expect(builderShown(state, "Team")).toEqual({ status: "pending" });
    expect(builderShown({ ...state, busy: true }, "Team")).toEqual({ status: "running" });
    expect(builderShown({ ...state, problem: { title: "Couldn't save Team" } }, "Team")).toEqual({
      status: "failed",
      error_message: "Couldn't save Team",
    });
    expect(builderShown({ ...state, reply: "✓ Team" }, "Team")).toEqual({ status: "succeeded" });
  });
});

describe("What a decision covers", () => {
  const review = (...lines: ReadonlyArray<string>) =>
    reviewText(lines.join("\n"), "Content hidden");

  it("shows an address the agent is told to use, which a card's own line leaves out", () => {
    const text = "Read https://example.invalid/rules first.\nThen check www.example.invalid.";
    expect(review(text)).toBe(text);
    expect(cardText(text, "Content hidden")).toBe("Content hidden");
  });

  it("hides only the lines that look like a secret, each with the one its value may stand on", () => {
    expect(review("Open the file.", "token: abc", "def", "Then report.")).toBe(
      "Open the file.\nContent hidden\nThen report.",
    );
    expect(review("Password", ": abc", "Report.")).toBe("Password\nContent hidden\nReport.");
    expect(review('{"api_key": "abc"}')).toBe("Content hidden");
  });
});

it.each([
  ["team_create", "팀 만들기"],
  ["workflow_create", "워크플로 만들기"],
] as const)("names the Korean %s button", (kind, label) => {
  const answers = cardAnswers({
    card: { kind, action: "save_structure", status: "pending" },
    title: "편집",
    copy: inlineCardCopy("ko"),
    distinguish: true,
    onAction: () => {},
  });
  expect(answers.buttons[0]).toMatchObject({ label, name: `편집 ${label}` });
});
