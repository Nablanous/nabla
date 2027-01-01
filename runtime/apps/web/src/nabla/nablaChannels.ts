import { useSyncExternalStore } from "react";

import type { NablaHostSource } from "./native/host";

/** The channel of one of the person's organization projects, as Nabla lists it (Nabla D910). */
export interface NablaChannel {
  /** Its project's id, which the page's address carries. */
  readonly id: string;
  readonly name: string;
  /** Its organization's name, only where two channels have the same name. */
  readonly organization: string | null;
  /** Someone else spoke in it since the person last had it open. */
  readonly unread: boolean;
}

/** How many channels the sidebar shows before the rest wait behind one row. */
export const CHANNEL_ROWS = 5;

const CHANNELS_MAX = 100;
const CHANNEL_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/;
const STORAGE_KEY = "nabla-engine:nabla-channels:v1";

export function isNablaChannelId(value: unknown): value is string {
  return typeof value === "string" && CHANNEL_ID_RE.test(value);
}

function readName(value: unknown): string | null {
  return typeof value === "string" ? value.trim().slice(0, 120) || null : null;
}

/** The host's rows in its own order, without the ones that name no channel. */
export function readNablaChannelsPayload(raw: unknown): ReadonlyArray<NablaChannel> {
  if (!Array.isArray(raw)) return [];
  const rows = new Map<string, NablaChannel>();
  for (const item of raw.slice(0, CHANNELS_MAX)) {
    if (typeof item !== "object" || item === null) continue;
    const { id, name, organization, unread } = item as Record<string, unknown>;
    const title = readName(name);
    if (!isNablaChannelId(id) || title === null || rows.has(id)) continue;
    rows.set(id, {
      id,
      name: title,
      organization: readName(organization),
      unread: unread === true,
    });
  }
  return [...rows.values()];
}

/** The channels this browser last saw from the engine `environmentId`; none of another engine's. */
function readRememberedNablaChannels(environmentId: string | null): ReadonlyArray<NablaChannel> {
  if (environmentId === null) return [];
  try {
    const stored: unknown = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null");
    if (typeof stored !== "object" || stored === null) return [];
    const record = stored as Record<string, unknown>;
    return record.environmentId === environmentId ? readNablaChannelsPayload(record.channels) : [];
  } catch {
    return [];
  }
}

/** Keeps the list for this browser's next start; no channels leave nothing behind. */
function rememberNablaChannels(
  environmentId: string | null,
  channels: ReadonlyArray<NablaChannel>,
): void {
  try {
    if (environmentId === null || channels.length === 0) {
      window.localStorage.removeItem(STORAGE_KEY);
    } else {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ environmentId, channels }));
    }
  } catch {
    // Storage is blocked or full: the next start waits for the host's answer.
  }
}

/**
 * The rows the closed list shows: the first ones, and beyond them each with news and the one on
 * screen, so that neither hides behind the row that opens the rest.
 */
export function shownNablaChannels(
  channels: ReadonlyArray<NablaChannel>,
  shownId: string | null,
): ReadonlyArray<NablaChannel> {
  // A row that would open a single channel takes the place that channel needs.
  if (channels.length <= CHANNEL_ROWS + 1) return channels;
  return channels.filter(
    (channel, index) => index < CHANNEL_ROWS || channel.unread || channel.id === shownId,
  );
}

let current: ReadonlyArray<NablaChannel> = [];
const listeners = new Set<() => void>();

export function setNablaChannels(next: ReadonlyArray<NablaChannel>): void {
  if (JSON.stringify(current) === JSON.stringify(next)) return;
  current = next;
  for (const listener of listeners) listener();
}

/**
 * Follows the host's channels. While it does not know them yet (`null`) the rows this browser last
 * saw from the same engine stand in; every other value, no channels too, takes their place. Returns
 * the call that reads both again once `engineId` answers differently.
 */
export function followNablaChannels(
  source: NablaHostSource<unknown>,
  engineId: () => string | null,
): () => void {
  const show = () => {
    const value = source.current();
    if (value === null) {
      setNablaChannels(readRememberedNablaChannels(engineId()));
      return;
    }
    const channels = readNablaChannelsPayload(value);
    setNablaChannels(channels);
    rememberNablaChannels(engineId(), channels);
  };
  show();
  source.subscribe(show);
  return show;
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export const readNablaChannels = () => current;

export function useNablaChannels(): ReadonlyArray<NablaChannel> {
  return useSyncExternalStore(subscribe, readNablaChannels, readNablaChannels);
}
