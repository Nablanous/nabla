import { describe, expect, it } from "vite-plus/test";

import { setNablaEmbedded } from "./nablaEmbedded";
import {
  type NablaOrgMessage,
  nablaOrgMessageFirstLine,
  nablaOrgMessageFor,
  nablaOrgMessageLabel,
  nablaOrgMessageToggleLabel,
  readNablaOrgMessages,
  readNablaOrgMessagesPayload,
  setNablaOrgMessages,
} from "./nablaOrgMessages";

const agentEntry = (overrides: Record<string, unknown> = {}) => ({
  messageId: "msg-1",
  threadId: "thread-1",
  kind: "agent",
  person: { name: "Paul", initials: "PK" },
  you: false,
  agent: { name: "Claude Code" },
  bodyStart: 42,
  bodyEnd: 118,
  ...overrides,
});

const personEntry = (overrides: Record<string, unknown> = {}) => ({
  messageId: "msg-2",
  threadId: "thread-1",
  kind: "person",
  person: { name: "Mina", initials: "ML" },
  you: false,
  agent: null,
  bodyStart: 30,
  bodyEnd: 75,
  ...overrides,
});

const payload = (overrides: Record<string, unknown> = {}) => ({
  type: "nabla:org-messages",
  version: 1,
  messages: [agentEntry(), personEntry()],
  ...overrides,
});

describe("the nabla:org-messages reader", () => {
  it("reads a payload of the exact contract shape and allows an empty list", () => {
    expect(readNablaOrgMessagesPayload(payload())).toEqual([agentEntry(), personEntry()]);
    expect(readNablaOrgMessagesPayload(payload({ messages: [] }))).toEqual([]);
  });

  it("drops the whole payload for unexpected or missing keys at any level", () => {
    const { messages: _messages, ...withoutMessages } = payload();
    const { you: _you, ...withoutYou } = agentEntry();
    const malformed = [
      { ...payload(), extra: true },
      withoutMessages,
      payload({ messages: [{ ...agentEntry(), text: "should never travel" }] }),
      payload({ messages: [{ ...agentEntry(), address: "sess-1" }] }),
      payload({ messages: [withoutYou] }),
      payload({
        messages: [agentEntry({ person: { name: "Paul", initials: "PK", email: "p@acme.test" } })],
      }),
      payload({ messages: [agentEntry({ agent: { name: "Claude Code", id: "cc" } })] }),
    ];
    for (const data of malformed) {
      expect(readNablaOrgMessagesPayload(data)).toBeNull();
    }
  });

  it("drops the whole payload for wrong type, version, container, or prototype", () => {
    class CustomPayload {
      type = "nabla:org-messages";
      version = 1;
      messages: unknown[] = [];
    }
    const malformed = [
      payload({ type: "nabla:orgs" }),
      payload({ version: 2 }),
      payload({ version: "1" }),
      payload({ messages: {} }),
      payload({ messages: null }),
      [payload()],
      "nabla:org-messages",
      null,
      new CustomPayload(),
    ];
    for (const data of malformed) {
      expect(readNablaOrgMessagesPayload(data)).toBeNull();
    }
  });

  it("enforces list, code-point, offset, and duplicate messageId limits", () => {
    const batch = (count: number) =>
      Array.from({ length: count }, (_, index) => agentEntry({ messageId: `msg-${index}` }));
    expect(readNablaOrgMessagesPayload(payload({ messages: batch(500) }))).toHaveLength(500);
    expect(readNablaOrgMessagesPayload(payload({ messages: batch(501) }))).toBeNull();

    // Duplicate messageId drops the whole payload.
    expect(
      readNablaOrgMessagesPayload(
        payload({
          messages: [agentEntry({ messageId: "dup" }), personEntry({ messageId: "dup" })],
        }),
      ),
    ).toBeNull();

    // Exact upper bounds pass, counting code points rather than UTF-16 code units.
    expect(
      readNablaOrgMessagesPayload(
        payload({
          messages: [
            agentEntry({
              messageId: "m".repeat(512),
              threadId: "t".repeat(512),
              person: { name: "p".repeat(60), initials: "김민아" },
              agent: { name: "a".repeat(60) },
              bodyStart: 0,
              bodyEnd: 120_000,
            }),
          ],
        }),
      ),
    ).not.toBeNull();

    const overLimits = [
      agentEntry({ messageId: "m".repeat(513) }),
      agentEntry({ threadId: "t".repeat(513) }),
      agentEntry({ person: { name: "p".repeat(61), initials: "PK" } }),
      agentEntry({ person: { name: "Paul", initials: "ABCD" } }),
      agentEntry({ agent: { name: "a".repeat(61) } }),
      agentEntry({ bodyStart: -1, bodyEnd: 10 }),
      agentEntry({ bodyStart: 10, bodyEnd: 10 }),
      agentEntry({ bodyStart: 11, bodyEnd: 10 }),
      agentEntry({ bodyStart: 0, bodyEnd: 120_001 }),
      agentEntry({ bodyStart: 1.5, bodyEnd: 10 }),
      agentEntry({ bodyStart: 0, bodyEnd: Number.NaN }),
      agentEntry({ bodyStart: "0", bodyEnd: 10 }),
      agentEntry({ you: "false" }),
    ];
    for (const entry of overLimits) {
      expect(readNablaOrgMessagesPayload(payload({ messages: [entry] }))).toBeNull();
    }
  });

  it("enforces agent nullability by kind and rejects control, bidi, and edge-space text", () => {
    const invalidKindAgent = [
      agentEntry({ kind: "unknown" }),
      agentEntry({ kind: "agent", agent: null }),
      personEntry({ kind: "person", agent: { name: "Claude Code" } }),
      personEntry({ kind: "person", agent: undefined }),
    ];
    for (const entry of invalidKindAgent) {
      expect(readNablaOrgMessagesPayload(payload({ messages: [entry] }))).toBeNull();
    }

    const badStrings = [
      "",
      "   ",
      " Paul",
      "Paul ",
      "Paul\nKim",
      "Paul\u202eKim",
      "Paul\u2066Kim",
      "Paul\u2028Kim",
      "Paul\u0000Kim",
    ];
    for (const bad of badStrings) {
      expect(
        readNablaOrgMessagesPayload(
          payload({ messages: [agentEntry({ person: { name: bad, initials: "PK" } })] }),
        ),
        JSON.stringify(bad),
      ).toBeNull();
      expect(
        readNablaOrgMessagesPayload(payload({ messages: [agentEntry({ agent: { name: bad } })] })),
        JSON.stringify(bad),
      ).toBeNull();
      expect(
        readNablaOrgMessagesPayload(payload({ messages: [agentEntry({ messageId: bad })] })),
        JSON.stringify(bad),
      ).toBeNull();
    }
  });

  it("isolates lookups outside Nabla and checks threadId when supplied", () => {
    const list = readNablaOrgMessagesPayload(payload())!;
    setNablaOrgMessages(list);
    expect(readNablaOrgMessages()).toEqual(list);

    // Standalone: never returns an entry even if the store holds one.
    setNablaEmbedded(false);
    expect(nablaOrgMessageFor("msg-1")).toBeNull();
    expect(nablaOrgMessageFor("msg-1", "thread-1")).toBeNull();

    setNablaEmbedded(true);
    expect(nablaOrgMessageFor("msg-1")).toEqual(list[0]);
    expect(nablaOrgMessageFor("msg-1", "thread-1")).toEqual(list[0]);
    expect(nablaOrgMessageFor("msg-1", "other-thread")).toBeNull();
    expect(nablaOrgMessageFor("unlisted")).toBeNull();

    setNablaOrgMessages(null);
    setNablaEmbedded(false);
    expect(readNablaOrgMessages()).toBeNull();
  });

  it("formats all four sender labels, first line, and accessible toggle name", () => {
    const [peerAgent, peerPerson] = readNablaOrgMessagesPayload(payload())!;
    const ownAgent: NablaOrgMessage = { ...peerAgent!, you: true };
    const ownPerson: NablaOrgMessage = { ...peerPerson!, you: true };

    expect(nablaOrgMessageLabel(peerAgent!)).toBe("Paul's Claude Code agent sent a message");
    expect(nablaOrgMessageLabel(ownAgent)).toBe("Your Claude Code agent sent a message");
    expect(nablaOrgMessageLabel(peerPerson!)).toBe("Mina sent a message");
    expect(nablaOrgMessageLabel(ownPerson)).toBe("You sent a message");

    const first = nablaOrgMessageFirstLine("\n  Can you hold off on auth?  \nSecond line");
    expect(first).toBe("Can you hold off on auth?");
    expect(nablaOrgMessageToggleLabel(peerAgent!, first)).toBe(
      "Paul's Claude Code agent sent a message, Can you hold off on auth?",
    );
    expect(nablaOrgMessageToggleLabel(peerAgent!, "")).toBe(
      "Paul's Claude Code agent sent a message",
    );
  });
});
