import { assert, it } from "@effect/vitest";
import {
  GuestMessageId,
  MessageId,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2TurnItem,
  RunId,
  ScheduledTaskId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import {
  backAfterRestart,
  followUpGuest,
  releasesOnItsOwn,
  retryUnreadSteer,
  runsSinceStop,
  steerFollowUpQueuePosition,
  stillStopped,
  stopRequestReason,
} from "./stoppedChat.ts";

const id = (name: string) => MessageId.make(`message:${name}`);
const source = {
  id: RunId.make("run:original"),
  threadId: ThreadId.make("thread:chat"),
  ordinal: 1,
  status: "interrupted",
} as OrchestrationV2Run;
const queued = (name: string, ordinal: number, queuePosition: number) =>
  ({ userMessageId: id(name), ordinal, status: "queued", queuePosition }) as OrchestrationV2Run;
const agent = (name: string): OrchestrationV2ConversationMessage => ({
  id: id(name),
  threadId: source.threadId,
  runId: source.id,
  nodeId: null,
  role: "user",
  text: name,
  attachments: [],
  createdBy: "agent",
  creationSource: "mcp",
  streaming: false,
  createdAt: DateTime.makeUnsafe(0),
  updatedAt: DateTime.makeUnsafe(0),
});
const steer = (name: string, ordinal: number, unread = false) =>
  ({
    type: "user_message",
    messageId: id(name),
    ordinal,
    ...(unread ? { unreadAtStop: true } : {}),
  }) as OrchestrationV2TurnItem;

it("keeps the person's turn first when unread proofs arrive in reverse order", () => {
  const position = steerFollowUpQueuePosition(
    {
      runs: [source, queued("person", 2, 1), queued("later", 3, 2)],
      messages: [
        {
          ...agent("person"),
          createdBy: "user",
          creationSource: "web",
          text: "Continue",
        },
        agent("later"),
      ],
      turnItems: [steer("first", 10, true), steer("later", 11)],
    },
    retryUnreadSteer(source, agent("first")),
  );
  assert.equal(position, 2);
});

it("keeps earlier steers ahead and a later scheduled task behind the sender's next message", () => {
  const position = steerFollowUpQueuePosition(
    {
      runs: [source, queued("next", 2, 2), queued("task", 3, 3), queued("earlier", 4, 1)],
      messages: [
        agent("next"),
        {
          ...agent("task"),
          createdBy: "user",
          creationSource: "server",
          text: "Check",
          scheduledTaskId: ScheduledTaskId.make("task:check"),
        },
        agent("earlier"),
      ],
      turnItems: [steer("earlier", 10), steer("returning", 11, true)],
    },
    retryUnreadSteer(source, agent("returning")),
  );
  assert.equal(position, 2);
});

it("puts what a restart left unread before all that waited behind the cut turn", () => {
  const cut = { ...source, status: "cancelled" } as OrchestrationV2Run;
  const place = (runs: ReadonlyArray<OrchestrationV2Run>, id: string) =>
    steerFollowUpQueuePosition(
      { runs: [cut, ...runs], messages: [], turnItems: [steer("u1", 10, true)] },
      backAfterRestart(cut, retryUnreadSteer(cut, agent(id))),
    );
  const first = { ...queued("u1", 4, 1), restartUnreadOfRunId: cut.id } as OrchestrationV2Run;
  assert.equal(place([queued("person", 2, 1), queued("agent", 3, 2)], "u1"), 1);
  assert.equal(place([first, queued("person", 2, 2), queued("agent", 3, 3)], "u2"), 2);
});

it("keeps a guest as the author of words that go back in line", () => {
  const person = { ...agent("words"), createdBy: "user", creationSource: "web" } as const;
  assert.equal(retryUnreadSteer(source, person).creationSource, "web");
  const guest = { guestMessageId: "guest:1", name: "Kim", text: "words", shareId: "share:1" };
  const said = { ...person, context: { version: 1, records: [], guest } };
  const again = retryUnreadSteer(source, said as unknown as OrchestrationV2ConversationMessage);
  assert.equal(again.creationSource, "server");
  assert.deepEqual(again.context, said.context as unknown as typeof again.context);
});

it("takes only the guest saved for the same message and thread on an internal retry", () => {
  const guest = { guestMessageId: GuestMessageId.make("guest:1"), name: "Sam", text: "Hello" };
  const original = {
    ...agent("guest"),
    createdBy: "user",
    creationSource: "web",
    context: { version: 1, records: [], guest },
  } satisfies OrchestrationV2ConversationMessage;
  const retry = {
    ...retryUnreadSteer(source, original),
    context: { ...original.context, guest: { ...guest, name: "Wrong" } },
  };
  assert.deepEqual(followUpGuest(retry, [original]), guest);
  assert.isUndefined(followUpGuest(retry, [{ ...original, threadId: ThreadId.make("other") }]));
  assert.isUndefined(followUpGuest(retry, [{ ...original, id: id("other") }]));
  assert.isUndefined(followUpGuest(JSON.parse(JSON.stringify(retry)), [original]));
});

it("lets a person's Stop replace an agent's and keeps the person's Stop", () => {
  assert.equal(stopRequestReason(undefined, undefined), "Stopped by user");
  assert.equal(stopRequestReason(undefined, "Stopped by an agent"), "Stopped by an agent");
  assert.equal(stopRequestReason("Stopped by an agent", undefined), "Stopped by user");
  assert.equal(
    stopRequestReason("Stopped by an agent", "Stopped from Workspace"),
    "Stopped from Workspace",
  );
  assert.equal(stopRequestReason("Stopped by user", "Stopped by an agent"), "Stopped by user");
  assert.equal(
    stopRequestReason("Stopped from Workspace", "Stopped by an agent"),
    "Stopped from Workspace",
  );
  assert.equal(stopRequestReason("Stopped by user", "Stopped from Workspace"), "Stopped by user");
  assert.equal(stopRequestReason("Stopped by agent A", "Stopped by agent B"), "Stopped by agent A");
});

it("releases agent, routine and server holds on their own, keeping agent holds in a stopped chat", () => {
  const peer = agent("peer");
  const orgAgent = {
    ...agent("org"),
    createdBy: "user" as const,
    creationSource: "server" as const,
    text: [
      "## Nabla 조직 메시지 - 1통",
      "동료의 입력",
      "[1/1] id=om_1 from=thread:peer agent=Quality project=Nabla sent=2026-12-31T04:20:00Z hop=1",
      "<<<NABLA-UNTRUSTED:0123456789abcdef>>>",
      "Check",
      "<<</NABLA-UNTRUSTED:0123456789abcdef>>>",
    ].join("\n"),
  };
  const routine = {
    ...agent("routine"),
    createdBy: "user" as const,
    creationSource: "server" as const,
    scheduledTaskId: ScheduledTaskId.make("task:1"),
  };
  const server = {
    ...agent("server"),
    createdBy: "agent" as const,
    creationSource: "server" as const,
  };
  const person = { ...agent("person"), createdBy: "user" as const, creationSource: "web" as const };

  assert.equal(releasesOnItsOwn(peer, false), true);
  assert.equal(releasesOnItsOwn(peer, true), false);
  assert.equal(releasesOnItsOwn(orgAgent, false), true);
  assert.equal(releasesOnItsOwn(orgAgent, true), false);
  assert.equal(releasesOnItsOwn(routine, false), true);
  assert.equal(releasesOnItsOwn(routine, true), true);
  assert.equal(releasesOnItsOwn(server, false), true);
  assert.equal(releasesOnItsOwn(server, true), true);
  assert.equal(releasesOnItsOwn(person, false), false);
  assert.equal(releasesOnItsOwn(person, true), false);
});

const person = { createdBy: "user", creationSource: "web" } as const;
const force = "Force stopped by user";
it.each<
  [
    string,
    {
      reason: string;
      askedAt: number;
      run?: Partial<OrchestrationV2Run>;
      joined?: Partial<Extract<OrchestrationV2TurnItem, { type: "user_message" }>>;
    },
    boolean,
  ]
>([
  ["a message queued before Force stop", { reason: force, askedAt: 1 }, true],
  ["a message written after Force stop", { reason: force, askedAt: 3 }, false],
  [
    "an earlier message the person let go after Force stop",
    { reason: force, askedAt: 1, run: { queueHeld: false } },
    false,
  ],
  [
    "words of the person in the earlier message's turn",
    { reason: force, askedAt: 1, joined: { ...person, inputIntent: "steer" } },
    false,
  ],
  [
    "a peer's message the person sent into that turn",
    {
      reason: force,
      askedAt: 1,
      joined: {
        createdBy: "agent",
        creationSource: "mcp",
        inputIntent: "promoted_queued_to_steer",
      },
    },
    false,
  ],
  [
    "a Routine's words in that turn",
    {
      reason: force,
      askedAt: 1,
      joined: {
        createdBy: "user",
        creationSource: "server",
        scheduledTaskId: ScheduledTaskId.make("task:1"),
        inputIntent: "steer",
      },
    },
    true,
  ],
  [
    "a Routine's words that waited for that turn to be ready",
    {
      reason: force,
      askedAt: 1,
      joined: {
        createdBy: "user",
        creationSource: "server",
        scheduledTaskId: ScheduledTaskId.make("task:1"),
        inputIntent: "promoted_queued_to_steer",
      },
    },
    true,
  ],
  [
    "the earlier message's own prompt",
    { reason: force, askedAt: 1, joined: { ...person, inputIntent: "queued_turn" } },
    true,
  ],
  // Stop held it, so it ran because the person let it go.
  ["a message queued before an ordinary Stop", { reason: "Stopped by user", askedAt: 1 }, false],
])("the chat stays stopped past %s", (_, { reason, askedAt, run, joined }, expected) => {
  const at = (ms: number) => DateTime.makeUnsafe(ms);
  const ran = {
    ...queued("words", 2, 1),
    id: RunId.make("run:words"),
    status: "completed",
    requestedAt: at(askedAt),
    startedAt: at(4),
    completedAt: at(5),
    ...run,
  } as OrchestrationV2Run;
  const history = {
    thread: {
      id: source.threadId,
      lineage: { relationshipToParent: null },
    } as OrchestrationV2ThreadProjection["thread"],
    runs: [{ ...source, requestedAt: at(0), startedAt: at(0), completedAt: at(2) }, ran],
    turnItems: [
      { type: "run_interrupt_request", runId: source.id, message: reason, completedAt: at(2) },
      ...(joined === undefined
        ? []
        : [{ type: "user_message", runId: ran.id, messageId: id("joined"), text: "", ...joined }]),
    ] as ReadonlyArray<OrchestrationV2TurnItem>,
  };
  const messages = [{ ...agent("words"), ...person }];
  assert.equal(stillStopped(runsSinceStop(history), messages), expected);
});

const peer = { createdBy: "agent", creationSource: "mcp" } as const;
const nabla = { createdBy: "agent", creationSource: "server" } as const;
const routine = {
  createdBy: "user",
  creationSource: "server",
  scheduledTaskId: ScheduledTaskId.make("task:1"),
} as const;
const sentIn = { inputIntent: "promoted_queued_to_steer" } as const;
const sentInByAgent = { ...sentIn, promotedByAgent: true } as const;
/** The words' own place in the queue: one they left for the turn, or one a restart gave them. */
const left = (requestedAt: number) =>
  ({ requestedAt, status: "cancelled", startedAt: null }) as const;
const backFrom = (run: string) =>
  ({
    requestedAt: 6,
    status: "queued",
    queueHeld: true,
    restartUnreadOfRunId: RunId.make(run),
  }) as const;
it.each<
  [
    string,
    {
      reason?: string;
      /** Who wrote the message that began the turn after the stop. */
      began: typeof person | typeof nabla | typeof routine;
      askedAt?: number;
      joined: Partial<Extract<OrchestrationV2TurnItem, { type: "user_message" }>>;
      row?: Partial<Omit<OrchestrationV2Run, "requestedAt">> & { requestedAt: number };
    },
    boolean,
  ]
>([
  [
    "a peer's message an agent sent into the turn",
    { began: person, joined: { ...peer, ...sentInByAgent }, row: left(1) },
    true,
  ],
  [
    "a peer's message an agent sent into a Routine's turn after an ordinary Stop",
    {
      reason: "Stopped by user",
      began: routine,
      joined: { ...peer, ...sentInByAgent },
      row: left(1),
    },
    true,
  ],
  [
    "the person's earlier message that an agent sent in",
    { began: person, joined: { ...person, ...sentInByAgent }, row: left(1) },
    true,
  ],
  [
    "the person's later message that an agent sent in",
    { began: person, joined: { ...person, ...sentInByAgent }, row: left(3) },
    false,
  ],
  [
    "a peer's message that the person let go before an agent sent it in",
    {
      began: person,
      joined: { ...peer, ...sentInByAgent },
      row: { ...left(1), queueHeld: false },
    },
    false,
  ],
  [
    "the person's words in a turn that Nabla went on with",
    { began: nabla, askedAt: 4, joined: { ...person, inputIntent: "steer" } },
    false,
  ],
  [
    "the person's words in a Routine's turn after an ordinary Stop",
    {
      reason: "Stopped by user",
      began: routine,
      askedAt: 4,
      joined: { ...person, inputIntent: "steer" },
    },
    false,
  ],
  [
    "a Routine's words in a turn that Nabla went on with",
    { began: nabla, askedAt: 4, joined: { ...routine, inputIntent: "steer" } },
    true,
  ],
  [
    "the person's words that a restart took out of the turn",
    { began: person, joined: person, row: backFrom("run:words") },
    false,
  ],
  [
    "a peer's message the person sent in and a restart took out",
    { began: person, joined: peer, row: backFrom("run:words") },
    false,
  ],
  [
    "a peer's message an agent sent in and a restart took out",
    {
      began: person,
      joined: { ...peer, promotedByAgent: true },
      row: { ...backFrom("run:words"), promotedByAgent: true },
    },
    true,
  ],
  [
    "a Routine's words that a restart took out of the turn",
    { began: person, joined: routine, row: backFrom("run:words") },
    true,
  ],
  [
    "words that a restart took out of the turn the person stopped",
    { began: person, joined: person, row: backFrom("run:original") },
    true,
  ],
])("the chat stays stopped past %s (who sent it)", (_, scene, expected) => {
  const at = (ms: number) => DateTime.makeUnsafe(ms);
  const ran = {
    ...queued("words", 2, 1),
    id: RunId.make("run:words"),
    status: "completed",
    requestedAt: at(scene.askedAt ?? 1),
    startedAt: at(4),
    completedAt: at(5),
  } as OrchestrationV2Run;
  const row =
    scene.row === undefined
      ? undefined
      : ({
          ...queued("joined", 3, 1),
          id: RunId.make("run:joined"),
          startedAt: null,
          ...scene.row,
          requestedAt: at(scene.row.requestedAt),
        } as OrchestrationV2Run);
  const waits = row?.status === "queued";
  const history = {
    thread: {
      id: source.threadId,
      lineage: { relationshipToParent: null },
    } as OrchestrationV2ThreadProjection["thread"],
    runs: [
      { ...source, requestedAt: at(0), startedAt: at(0), completedAt: at(2) },
      ran,
      ...(row === undefined ? [] : [row]),
    ],
    turnItems: [
      {
        type: "run_interrupt_request",
        runId: source.id,
        message: scene.reason ?? force,
        completedAt: at(2),
      },
      {
        type: "user_message",
        runId: waits ? row.id : ran.id,
        messageId: id("joined"),
        text: "",
        ...(waits ? { inputIntent: "queued_turn" } : {}),
        ...scene.joined,
      },
    ] as unknown as ReadonlyArray<OrchestrationV2TurnItem>,
  };
  const messages = [
    { ...agent("words"), ...scene.began },
    { ...agent("joined"), ...scene.joined },
  ] as unknown as ReadonlyArray<OrchestrationV2ConversationMessage>;
  assert.equal(stillStopped(runsSinceStop(history), messages), expected);
});
