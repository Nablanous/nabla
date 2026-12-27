import { useSyncExternalStore } from "react";

export type NablaBotChatStatus = "waiting" | "running" | "other";

export interface NablaBotChatThread {
  readonly id: string;
  readonly title: string;
  readonly status: NablaBotChatStatus;
  readonly settled: boolean;
  readonly unread: boolean;
  readonly updatedAt: string | null;
  readonly botName: string;
  readonly botService: string;
  readonly botAccount: string | null;
  readonly botAvatarSrc: string | null;
  readonly botAvatarDarkInvert: boolean;
  readonly botAvatarFill: boolean;
  readonly connectionId: string;
}

const BOT_CHAT_SID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{2,80}$/;

export function isNablaBotChatSessionId(value: unknown): value is string {
  return typeof value === "string" && BOT_CHAT_SID_RE.test(value);
}

function cleanStr(value: unknown, max: number): string {
  if (typeof value !== "string") return "";
  return value.trim().slice(0, max);
}

// A bot's own picture is at most 256 KB, which is 349,528 characters as a data URL.
const PICTURE_MAX = 360_000;

function safeSrc(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > PICTURE_MAX) return null;
  if (trimmed.startsWith("data:image/") || trimmed.startsWith("/") || trimmed.startsWith("blob:")) {
    return trimmed;
  }
  return null;
}

function readRow(raw: unknown): NablaBotChatThread | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const item = raw as Record<string, unknown>;
  const id = cleanStr(item.id, 80);
  if (!isNablaBotChatSessionId(id)) return null;
  const status: NablaBotChatStatus =
    item.status === "waiting" || item.status === "running" ? item.status : "other";
  const botAccount = cleanStr(item.botAccount, 60) || null;
  const updatedAt = cleanStr(item.updatedAt, 40) || null;
  return {
    id,
    title: cleanStr(item.title, 120) || "Untitled chat",
    status,
    settled: item.settled === true,
    unread: item.unread === true,
    updatedAt,
    botName: cleanStr(item.botName, 80) || "Assistant",
    botService: cleanStr(item.botService, 40) || "other",
    botAccount,
    botAvatarSrc: safeSrc(item.botAvatarSrc),
    botAvatarDarkInvert: item.botAvatarDarkInvert === true,
    botAvatarFill: item.botAvatarFill === true,
    connectionId: cleanStr(item.connectionId, 64),
  };
}

export function readNablaBotChatsPayload(raw: unknown): ReadonlyArray<NablaBotChatThread> {
  if (!Array.isArray(raw)) return [];
  const out: NablaBotChatThread[] = [];
  const seen = new Set<string>();
  for (const item of raw) {
    const row = readRow(item);
    if (row && !seen.has(row.id)) {
      seen.add(row.id);
      out.push(row);
    }
    if (out.length >= 80) break;
  }
  return out;
}

let currentBotChats: ReadonlyArray<NablaBotChatThread> = [];
const listeners = new Set<() => void>();

export function setNablaBotChats(next: ReadonlyArray<NablaBotChatThread>): void {
  currentBotChats = next;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useNablaBotChats(): ReadonlyArray<NablaBotChatThread> {
  return useSyncExternalStore(
    subscribe,
    () => currentBotChats,
    () => currentBotChats,
  );
}
