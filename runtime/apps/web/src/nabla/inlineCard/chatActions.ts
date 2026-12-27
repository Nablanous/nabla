import { useAtomValue } from "@effect/atom-react";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  type EnvironmentId,
  NablaCapabilityActionCard,
  type ThreadId,
} from "@nabla-engine/contracts";
import { nablaCapabilityActions } from "@nabla-engine/shared/nablaCapabilityActions";
import { useRouter } from "@tanstack/react-router";
import * as Schema from "effect/Schema";
import { useSyncExternalStore } from "react";

import { writeLocalStorageValue } from "../../hooks/useLocalStorage";
import { primaryEnvironmentIdAtom } from "../../state/primaryEnvironment";
import type { NablaBuilder } from "../builder/builderHost";
import { createBuilderActions } from "../builder/capabilityActions";
import { openChatTakesActions } from "../builder/capabilityScope";
import { readNablaHost } from "../native/host";
import { createNablaAgentOpener } from "../openAgent";

type Actions = ReturnType<typeof nablaCapabilityActions>;
export type CardHandle = ReturnType<Actions["proposal"]>;

// 채팅 화면의 빌더에는 Studio 저장 경로(saveStudio)가 없다. 스킬·툴 항목은 Nabla 승인 요청으로 간다.
const NO_STUDIO_TOOLS: ReadonlySet<string> = new Set();

/** A card this device saw settle. Nabla records a decision but has no way to read it back. */
export const StoredCard = Schema.NullOr(NablaCapabilityActionCard);

export const storedCardKey = (
  message: { readonly threadId: string; readonly messageId: string },
  environmentId: string,
  cardId: string,
) => `nabla:inline-card:v1:${environmentId}:${message.threadId}:${message.messageId}:${cardId}`;

/** One chat's action cards: the cards a turn item shows, and the handles their presses run through. */
export interface ChatActions {
  readonly actions: Actions;
  readonly exposed: () => ReadonlySet<string>;
  /** Nabla, when a press here can reach it: only on this computer, inside Nabla. */
  readonly builder: NablaBuilder | null;
  /**
   * The handle for one card, kept by its storage key once pressed. A card not yet pressed gets a new
   * handle when what it would decide changes; null where nothing can be decided here.
   */
  readonly handle: (
    key: string,
    signature: string,
    make: ((actions: Actions) => CardHandle) | null,
  ) => CardHandle | null;
}

const NO_APPS = {
  connect: async () => {
    throw new Error("Open on this chat's computer");
  },
  catalog: { current: () => null },
};
const NO_BUILDER = {};
const chats = new WeakMap<object, Map<string, ChatActions>>();

/** The actions of one chat, made once per Nabla builder so a card's handle outlives its row. */
function chatActions(
  builder: NablaBuilder | null,
  environmentId: EnvironmentId,
  threadId: ThreadId,
  openAgent: (agentId: string) => void,
): ChatActions {
  const owner = builder ?? NO_BUILDER;
  let threads = chats.get(owner);
  if (threads === undefined) chats.set(owner, (threads = new Map()));
  const known = threads.get(`${environmentId}\n${threadId}`);
  if (known !== undefined) return known;
  const exposed = () => NO_STUDIO_TOOLS;
  const session = {
    threadId,
    exposed,
    openAgent,
    canWrite: () =>
      builder !== null &&
      readNablaHost()?.builder === builder &&
      openChatTakesActions(environmentId, threadId),
  };
  const actions =
    builder === null
      ? nablaCapabilityActions({ ...session, apps: NO_APPS })
      : createBuilderActions(builder, session);
  const handles = new Map<string, { readonly handle: CardHandle; readonly signature: string }>();
  const chat: ChatActions = {
    actions,
    exposed,
    builder,
    handle: (key, signature, make) => {
      if (builder === null) return null;
      const held = handles.get(key);
      if (held && (held.signature === signature || held.handle.current().status !== "pending")) {
        return held.handle;
      }
      if (make === null) return null;
      let handle: CardHandle;
      try {
        handle = make(actions);
      } catch {
        return null;
      }
      handles.set(key, { handle, signature });
      handle.subscribe(() => {
        const card = handle.current();
        if (card.status === "succeeded" || card.status === "declined") {
          writeLocalStorageValue(key, card, null, StoredCard);
        }
      });
      return handle;
    },
  };
  threads.set(`${environmentId}\n${threadId}`, chat);
  return chat;
}

/** This chat's actions, for a row of its timeline. */
export function useChatActions(environmentId: EnvironmentId, threadId: ThreadId): ChatActions {
  const router = useRouter();
  const primary = useAtomValue(primaryEnvironmentIdAtom);
  const builder = environmentId === primary ? (readNablaHost()?.builder ?? null) : null;
  return chatActions(
    builder,
    environmentId,
    threadId,
    createNablaAgentOpener(router, {
      waitForAgent: true,
      fresh: true,
      from: scopeThreadRef(environmentId, threadId),
    }),
  );
}

const noSubscription = () => () => {};
const noCard = () => undefined;

/** A handle's card as it changes; undefined without a handle. */
export function useHandleCard(handle: CardHandle | null) {
  return useSyncExternalStore<NablaCapabilityActionCard | undefined>(
    handle?.subscribe ?? noSubscription,
    handle?.current ?? noCard,
  );
}
