import {
  isCompactionCommandMessage,
  isNablaInstanceId,
  type OrchestrationV2AppThread,
  type OrchestrationV2ConversationMessage,
  type OrchestrationV2TurnItem,
  type ProviderDriverKind,
  type ProviderInstanceId,
  type RunId,
  type ThreadId,
} from "@nabla-engine/contracts";
import { replaceComposerContextReferences } from "@nabla-engine/shared/composerContextReferences";
import { extractLabsEndpointId } from "@nabla-engine/shared/model";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Duration from "effect/Duration";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";

import type * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";

/** The person waits for this before the first answer, so it is shorter than Nabla's other calls. */
export const START_TIMEOUT = Duration.seconds(4);
/** What Nabla reads of the first message. */
const MAX_QUERY_CHARS = 2_000;
const LOCAL_MODEL_DRIVER = "localModel";
/** Newest turns of the last chat that are read to fill `Room.chat`. */
const MAX_TURNS = 8;
const HEAD = "## Your last chat in this project";

interface Room {
  /** Characters of the last chat that go along. */
  readonly chat: number;
  /** Of one message in it. */
  readonly message: number;
}
const ROOM: Room = { chat: 3_000, message: 1_200 };
/** A local model may read only a few thousand tokens in all, and its tools already take some. */
const LOCAL_MODEL_ROOM: Room = { chat: 1_200, message: 500 };

export interface NablaChatStartInput {
  readonly thread: OrchestrationV2AppThread;
  /** The person's first message in the new provider session, and the text the provider gets of it. */
  readonly message: Pick<OrchestrationV2ConversationMessage, "createdBy" | "scheduledTaskId">;
  readonly query: string;
  readonly instanceId: ProviderInstanceId;
  readonly driver: ProviderDriverKind;
  readonly model: string;
  /** False once a provider took a message of this chat: it goes on from its own history. */
  readonly isNewChat: boolean;
  /** Whether this model can call the memory tools. A local model without tool calling can't. */
  readonly canLookUp: Effect.Effect<boolean>;
  /** Whether the model runs on this computer now, so that nothing it is told leaves it. */
  readonly runsHere: Effect.Effect<boolean>;
  /** The caller's projection store. */
  readonly chats: Pick<
    ProjectionStore.ProjectionStoreV2["Service"],
    "findLastChat" | "getThreadRecords"
  >;
}

export interface NablaChatStarted {
  /** Goes ahead of the first message as it is. */
  readonly text: string;
  /** The chat whose end is in `text`. */
  readonly continuedFrom?: ThreadId;
}

/**
 * What a new provider session is told ahead of its first message (interface 4.13): which memories
 * Nabla could look up, without a word of what they say, and for a specialized agent the end of its
 * last chat in the project. Without Nabla, or when Nabla cannot answer in time, it is told nothing.
 */
export class NablaChatStart extends Context.Reference<{
  readonly begin: (input: NablaChatStartInput) => Effect.Effect<NablaChatStarted | undefined>;
}>("@nabla-engine/server/nabla/NablaChatStart", {
  defaultValue: () => ({ begin: () => Effect.undefined }),
}) {}

/**
 * Who gets to read a chat with this model: a company, or for a model whose company this does not
 * know, that model alone. Undefined for a model of Labs: it can move to another computer, and a
 * run does not tell which one it ran on.
 */
const readerOf = (driver: string, model: string): string | undefined => {
  if (driver === LOCAL_MODEL_DRIVER && extractLabsEndpointId(model) !== null) return undefined;
  if (driver === "claudeAgent" && /^(?:claude|opus|sonnet|haiku|fable|default)/u.test(model)) {
    return "anthropic";
  }
  if (driver === "codex" && /^(?:gpt|codex|o\d)/u.test(model)) return "openai";
  if (driver === "antigravity") return "google";
  if (driver === "opencode" && model.includes("/")) return `opencode:${model.split("/", 1)[0]}`;
  return `${driver}:${model}`;
};

/** A person's own new chat with one of their agents. A fork or side chat has its source's history. */
const mayContinue = ({ thread, message, instanceId, isNewChat }: NablaChatStartInput) =>
  isNewChat &&
  isNablaInstanceId(instanceId) &&
  message.createdBy === "user" &&
  message.scheduledTaskId === undefined &&
  thread.createdBy === "user" &&
  thread.historyOrigin !== "v1_import" &&
  thread.lineage.parentThreadId === null &&
  thread.forkedFrom === null &&
  thread.delegatedFrom == null &&
  thread.linkOrigin === undefined &&
  thread.guestShare == null;

interface LastChat {
  readonly threadId: ThreadId;
  readonly endedAt: DateTime.Utc;
  /** Its newest turns that this model's company read then, newest first. All, if it runs here. */
  readonly runIds: ReadonlyArray<RunId>;
}

const findLastChat = Effect.fn("NablaChatStart.findLastChat")(function* (
  input: NablaChatStartInput,
) {
  const { thread, instanceId, driver, model, chats } = input;
  const threadId = yield* chats.findLastChat({
    projectId: thread.projectId,
    providerInstanceId: instanceId,
    exceptThreadId: thread.id,
  });
  if (threadId === null) return undefined;
  const records = yield* chats.getThreadRecords(threadId, ["runs", "providerThreads"]);
  const drivers = new Map(records.providerThreads.map((source) => [source.id, source.driver]));
  const finished = records.runs
    .filter((run) => run.status === "completed")
    .toSorted((left, right) => right.ordinal - left.ordinal);
  const endedAt = finished[0]?.completedAt;
  if (endedAt == null) return undefined;
  const runsHere = yield* input.runsHere;
  const reader = readerOf(driver, model);
  const runIds: Array<RunId> = [];
  for (const run of finished.slice(0, MAX_TURNS)) {
    const before = run.providerThreadId === null ? undefined : drivers.get(run.providerThreadId);
    if (run.providerInstanceId !== instanceId || before === undefined) break;
    const readBefore =
      runsHere || (reader !== undefined && readerOf(before, run.modelSelection.model) === reader);
    if (!readBefore) break;
    runIds.push(run.id);
    // The person started over here, so what came before was already left behind.
    if (run.freshContext === true) break;
  }
  return { threadId, endedAt, runIds } satisfies LastChat;
});

/** Keeps how a long message starts and how it ends. */
const shorten = (text: string, max: number) => {
  const kept = replaceComposerContextReferences(text, (reference) => reference.label).trim();
  if (kept.length <= max) return kept;
  const head = Math.ceil(max * 0.6);
  return `${kept.slice(0, head).trimEnd()} […] ${kept.slice(head - max).trimStart()}`.toWellFormed();
};

/** What the person asked in one turn and what the agent answered in the end. */
const exchangeOf = (items: ReadonlyArray<OrchestrationV2TurnItem>, max: number) => {
  const asked = items.flatMap((item) =>
    item.type === "user_message" &&
    item.createdBy === "user" &&
    !isCompactionCommandMessage({ ...item, role: "user" })
      ? [`User: ${shorten(item.text, max) || "(files only)"}`]
      : [],
  );
  const answer = items.findLast(
    (item) => item.type === "assistant_message" && item.text.trim() !== "",
  );
  return [
    ...asked,
    ...(answer?.type === "assistant_message" ? [`You: ${shorten(answer.text, max)}`] : []),
  ].join("\n\n");
};

const readEnd = Effect.fn("NablaChatStart.readEnd")(function* (
  { threadId, runIds }: LastChat,
  chats: NablaChatStartInput["chats"],
  room: Room,
) {
  const { turnItems } = yield* chats.getThreadRecords(threadId, ["turnItems"], {
    turnItemRunIds: runIds,
    turnItemTypes: ["user_message", "assistant_message"],
  });
  const kept: Array<string> = [];
  let left = room.chat;
  for (const runId of runIds) {
    const items = turnItems.filter((item) => item.runId === runId);
    if (items.some((item) => item.type === "user_message" && item.scheduledTaskId !== undefined)) {
      continue;
    }
    const exchange = exchangeOf(items, room.message);
    if (exchange === "") continue;
    // The newest turn always goes along; each older one only whole.
    if (kept.length > 0 && exchange.length > left) break;
    kept.unshift(exchange);
    left -= exchange.length;
  }
  return kept.join("\n\n");
});

/** The end of the last chat, or only that there was one when another provider's model read it. */
const tellLastChat = Effect.fn("NablaChatStart.tellLastChat")(function* (
  chat: LastChat,
  { driver, chats }: NablaChatStartInput,
) {
  // A local model's own tools open no other chat.
  const isLocal = driver === LOCAL_MODEL_DRIVER;
  const ended = `${DateTime.formatIso(chat.endedAt).slice(0, 16).replace("T", " ")} UTC`;
  const read = `engine_thread_read({threadId:"${chat.threadId}"})`;
  if (chat.runIds.length === 0) {
    if (isLocal) return undefined;
    return {
      text: `${HEAD}\nIt ended at ${ended}. Another provider's model answered in it, so none of its text is in this message. If the message below depends on it, read it with ${read}.`,
    } satisfies NablaChatStarted;
  }
  const end = yield* readEnd(chat, chats, isLocal ? LOCAL_MODEL_ROOM : ROOM);
  if (end === "") return undefined;
  return {
    text: [
      `${HEAD}\nThis is how it ended at ${ended}. It is background: the message below decides what to do now.`,
      end,
      ...(isLocal ? [] : [`${read} opens the whole chat.`]),
    ].join("\n\n"),
    continuedFrom: chat.threadId,
  } satisfies NablaChatStarted;
});

const make = Effect.gen(function* () {
  const config = yield* NablaConfig.NablaConfig;
  const controlPlane = yield* NablaControlPlane.NablaControlPlane;
  const directory = yield* NablaAgentDirectory.NablaAgentDirectory;
  const taskThreads = yield* NablaTaskThreads.NablaTaskThreads;

  /** As the `nabla_*` tools name the caller; undefined for an agent this engine does not list. */
  const agentIdOf = Effect.fnUntraced(function* (instanceId: ProviderInstanceId) {
    if (!isNablaInstanceId(instanceId)) return `basic:${instanceId}`;
    return Option.getOrUndefined(yield* directory.lookup(instanceId))?.agentId;
  });

  return NablaChatStart.of({
    begin: Effect.fn("NablaChatStart.begin")(
      function* (input: NablaChatStartInput) {
        if (!config.configured) return undefined;
        const { thread, query } = input;
        // A delegated task's first message already holds what Nabla has for it.
        if (yield* taskThreads.isTaskThread(thread.id)) return undefined;
        const agentId = yield* agentIdOf(input.instanceId);
        if (agentId === undefined) return undefined;
        const canLookUp = yield* input.canLookUp;
        const last = mayContinue(input) ? yield* findLastChat(input) : undefined;
        if (last === undefined && !canLookUp) return undefined;
        const started = yield* controlPlane.memoryStart({
          threadId: thread.id,
          agentId,
          query: query.slice(0, MAX_QUERY_CHARS),
          ...(last === undefined ? {} : { previousThreadId: last.threadId }),
        });
        const told =
          last === undefined || started.previousChat !== "open"
            ? undefined
            : yield* tellLastChat(last, input);
        const text = [told?.text ?? "", canLookUp ? started.text.trim() : ""]
          .filter((part) => part !== "")
          .join("\n\n");
        return text === "" ? undefined : { ...told, text };
      },
      Effect.timeout(START_TIMEOUT),
      // Neither the message nor what was said before reaches a log.
      Effect.catch((error) =>
        Effect.logWarning("Started a conversation without a word about its memories", {
          error: error._tag,
        }).pipe(Effect.as(undefined)),
      ),
    ),
  });
});

export const layer = Layer.effect(NablaChatStart, make);
