import { assert, it } from "@effect/vitest";
import {
  GuestMessageId,
  MessageId,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2Run,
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
  steerFollowUpQueuePosition,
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
