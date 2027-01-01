import type { ComponentType, ReactNode } from "react";

import type { NablaTeamMemberFace } from "../agentNames";
import type { NablaBuilder } from "../builder/builderHost";
import type { NablaReports } from "../reports/reportCard.logic";
import type { NablaOpenRequest } from "../nablaOpen";
import type { NablaView } from "../nablaViews";

/** A value Nabla owns and the runtime follows: read it now, hear when it changes. */
export interface NablaHostSource<T> {
  readonly current: () => T;
  readonly subscribe: (onChange: () => void) => () => void;
}

/** Desktop hidden-titlebar geometry Nabla measures for the chat's top edge. */
export interface NablaTitlebarState {
  readonly active: boolean;
  readonly insetRight: number;
  readonly height: number;
}

/** A change card keeps the face it reviewed, even if the id is later reused. */
export type AgentPicture =
  | { readonly icon: string; readonly color: string; readonly head: string }
  | { readonly image: string };

/** Props for drawing an agent's face, as Agent Hub shows it, inside the runtime tree. */
export interface NablaAgentIconProps {
  /** An explicit snapshot takes precedence over the live agent. */
  readonly picture?: AgentPicture | undefined;
  readonly agentId: string;
  /**
   * Its harness: the logo in the face's corner, and the face of an agent that has none. The
   * engine's driver, or the id in Nabla's catalog of a coding agent that Nabla starts, as `dsh`.
   */
  readonly driver?: string | null;
  readonly name?: string;
  /** The face of an agent Nabla has not saved. A name Nabla does not know reads as a default. */
  readonly profileIcon?: string | null;
  readonly profileColor?: string | null;
  readonly profileHead?: string | null;
  readonly size?: number;
  /**
   * From 28px up a face carries its harness's logo in the lower right corner; false where
   * something else sits in that corner. Default true.
   */
  readonly harness?: boolean;
  /** The agent is on another computer: one with the same id here is not it (Nabla D886). */
  readonly away?: boolean;
  /** Drawn for an agent that has no face, so its logo is the same as beside a default agent. */
  readonly fallback?: ReactNode;
}

/** Props for drawing the small logo after an agent's name. */
export interface NablaAgentMarkProps {
  readonly agentId: string;
  readonly driver: string;
  readonly size: number;
}

export interface NablaThreadRequestsProps {
  /** Whether a thread of this computer's engine is the conversation on screen, or one its agents opened. */
  readonly within: (threadId: string) => boolean;
  /** An agent is at work in the conversation, so a request may come at any moment. */
  readonly live: boolean;
}

/** Props for drawing the face of an assistant outside the chats, such as Claude Duet. */
export interface NablaAssistantIconProps {
  /** Its address on the Nabla network, as a message names its sender: `pa:<id>` or `chat:<id>`. */
  readonly address: string;
  /** What the message calls it; a service without a picture shows its initials. */
  readonly name: string;
  readonly size?: number;
}

/** Props for rendering a team's picture, its members' faces in one group, inside the runtime tree. */
export interface NablaTeamIconProps {
  /** A team saved on this computer. */
  readonly teamId?: string | undefined;
  /** Instead of `teamId`, for a team on another computer: the faces to draw, its lead's first. */
  readonly faces?: ReadonlyArray<NablaTeamMemberFace> | undefined;
  readonly size?: number;
}

/** Nabla's own views the runtime places on its `/nabla/*` pages, in the same React tree. */
export interface NablaHostViews {
  readonly inbox: ComponentType<{ readonly shown: boolean }>;
  readonly tasks: ComponentType<{ readonly shown: boolean }>;
  /** A teammate's session (Pro); null where Nabla has no team layer. */
  readonly team: ComponentType<{ readonly sessionId: string }> | null;
  /** A personal-assistant bot chat session rendered full-pane inside Chat. */
  readonly botChat?: ComponentType<{ readonly sessionId: string }> | null;
  /** The channel of an organization project (Pro): what people and agents say to each other there. */
  readonly channel?: ComponentType<{ readonly channelId: string }> | null;
  /** The end of that channel's header: the people in it and the way to its project. */
  readonly channelHead?: ComponentType<{ readonly channelId: string }> | null;
  /** An agent's face: its photo, else its 3D bot, else its harness's logo. Never on a plate. */
  readonly agentIcon?: ComponentType<NablaAgentIconProps> | null;
  /** The local conversation's work, below Agents or in the chat on narrow screens. */
  readonly assistantWork?: ComponentType<{ readonly threadId: string; readonly inline: boolean }> | null;
  /** An assistant's face beside a message it sent or got; without it a plain bot. */
  readonly assistantIcon?: ComponentType<NablaAssistantIconProps> | null;
  /** A saved team's picture, wherever the chat shows a team; without it a plain Users mark. */
  readonly teamIcon?: ComponentType<NablaTeamIconProps> | null;
  /**
   * The logo after the name of an agent on a model of the person's own: the mark of the model's
   * maker, which only Nabla knows. Without it such an agent has the mark all local models share.
   */
  readonly agentMark?: ComponentType<NablaAgentMarkProps> | null;
  /** A team run's agents, one conversation at a time: the step `asked` names, else who works now. */
  readonly teamRun?: ComponentType<{
    readonly runId: string;
    readonly asked: { readonly step: string | null };
  }> | null;
  /** What Nabla asks the person about the conversation on screen, such as to open a locked memory. */
  readonly threadRequests?: ComponentType<NablaThreadRequestsProps> | null;
}

/** The team runs a chat agent asked for, which Nabla holds (contract 4.6). */
export interface NablaTeamRuns {
  /** How a request stands: undefined until read, null when this Nabla has no such request. */
  readonly follow: (requestId: string) => NablaHostSource<unknown>;
  /** Shows Nabla's approval window for a request that waits. */
  readonly review: (requestId: string) => void;
}

/** The host keeps the mark paired with the displayed snapshot (D894). */
export interface NablaSetupSource extends NablaHostSource<unknown> {
  readonly retry: () => void;
  /**
   * Why the request couldn't be read, in one line for the person; null where nothing is known. It
   * changes with what `current` gives. Missing in an older host.
   */
  readonly trouble?: () => string | null;
  /** Merge with earlier picks and resolve once the server's new review is on the card. */
  readonly choose?: (set: {
    readonly permission?: string;
    readonly runtime_seconds?: number;
  }) => Promise<void>;
  readonly decide: (display: unknown, choice: "approve" | "decline") => Promise<void>;
}

/** Nabla's Routines, for the card of one that a chat agent saved (contract 4.10). */
export interface NablaRoutines {
  /**
   * Reviews and decides a setup request (D894, D918), only for the request's own conversation and
   * Routine. Missing in an older host.
   */
  readonly setup?: (requestId: string, routineId: string, threadId: string) => NablaSetupSource;
  /** A Routine as it is now: undefined until read, null when this Nabla has no such Routine. */
  readonly follow: (routineId: string) => NablaHostSource<unknown>;
  /** Lets it start by itself from here on: the person's own press, never the agent's. */
  readonly turnOn: (routineId: string) => Promise<void>;
  /** Starts it once, now. */
  readonly run: (routineId: string) => Promise<void>;
  /**
   * Why a Routine couldn't be read, in one line for the person; null where nothing is known. It
   * changes with what `follow` gives. Missing in an older host.
   */
  readonly trouble?: (routineId: string) => string | null;
}

/** What a project folder starts by itself, and the person's answer to it (Nabla D890). */
export interface NablaFolderTrust {
  /**
   * What Nabla found in a folder (`readFolderTrust`): read when a page first follows it, when Chat or
   * its window is shown again, and on `refresh`.
   */
  readonly follow: (
    folder: string,
  ) => NablaHostSource<unknown> & { readonly refresh: () => Promise<unknown> };
  /** Keeps the person's answer to everything the card showed, and rejects with one line to show. */
  readonly answer: (folder: string, keys: ReadonlyArray<string>, trust: boolean) => Promise<void>;
}

/**
 * What Nabla gives its native runtime (D685 Milestone 3, interface 6 "Native host API"). Values
 * flow in through sources; requests go out through calls. Nothing crosses a frame or a message.
 */
export interface NablaHost {
  readonly theme: NablaHostSource<"light" | "dark">;
  /** Inbox count and whether a Task runs, for the sidebar rows; null hides the rows. */
  readonly badges: NablaHostSource<unknown>;
  /** `{githubReady}` for the composer's Sources; null before Nabla knows. */
  readonly projectSources: NablaHostSource<unknown>;
  /** Nabla's projects with a folder on this computer (`readNablaProjects`); null before it knows. */
  readonly projects: NablaHostSource<unknown>;
  /** Organization region payload (Pro, `readNablaOrgsPayload`); null without one. */
  readonly orgs: NablaHostSource<unknown>;
  /**
   * The person's other computers whose organizations wait for one press here (Pro,
   * `readNablaOrgOffers`), and that press. Both are missing in an older host.
   */
  readonly orgOffers?: NablaHostSource<unknown>;
  readonly connectOrgs?: (id: string) => void;
  /** Organization message table (Pro, `readNablaOrgMessagesPayload`); null without one. */
  readonly orgMessages: NablaHostSource<unknown>;
  readonly assistantThreads?: NablaHostSource<readonly string[]>;
  /** Personal-assistant bot threads shown in the Chat sidebar (`readNablaBotChatsPayload`). */
  readonly botChats?: NablaHostSource<unknown>;
  /**
   * The channels of the person's organization projects (Pro, `readNablaChannelsPayload`); null
   * before Nabla knows them.
   */
  readonly channels?: NablaHostSource<unknown>;
  /** The person's other computers whose Nabla this one can ask (`readNablaComputers`). */
  readonly computers?: NablaHostSource<unknown>;
  readonly titlebar: NablaHostSource<NablaTitlebarState>;
  /** This page is the quick window (D841): one conversation, without the thread list or its header. */
  readonly quick?: boolean;
  readonly views: NablaHostViews;
  /** What the chat's builder cards read and save; null where Nabla has no such cards. */
  readonly builder: NablaBuilder | null;
  /**
   * The same for a chat on another of the person's computers (Nabla D886): it reads that computer and
   * saves there. Null for a computer Nabla can't ask. It lacks what is done in front of that computer
   * only, such as a provider's install. Missing in an older host.
   */
  readonly builderFor?: (environmentId: string) => NablaBuilder | null;
  /** What the chat's cards of team runs follow (`readNablaTeamRun`). */
  readonly teamRuns?: NablaTeamRuns | null;
  /** What the chat's cards of Routines follow and press (`readNablaRoutine`). */
  readonly routines?: NablaRoutines | null;
  readonly reports?: NablaReports | null;
  /** The same for a chat on another of the person's computers, as `builderFor` is of `builder`. */
  readonly routinesFor?: (environmentId: string) => NablaRoutines | null;
  /** What the chat asks before a project's own settings may start programs. */
  readonly folderTrust?: NablaFolderTrust | null;
  /** Opens one of Nabla's places; the runtime asks, Nabla decides. */
  readonly openPlace: (place: NablaOpenRequest, onRecovered?: () => void) => void | boolean;
  /** The Inbox or Tasks page the chat shows, or null. */
  readonly onView: (view: NablaView | null) => void;
  /** A one-time sign-in address from Nabla's server (`POST /api/engine/embed`). */
  readonly embed: () => Promise<{ readonly url?: unknown }>;
}

let currentHost: NablaHost | null = null;

/** The host of this page's native runtime; null on the runtime's own page. */
export function readNablaHost(): NablaHost | null {
  return currentHost;
}

export function setNablaHost(host: NablaHost | null): void {
  currentHost = host;
}

const RUNTIME_PREFIX = "/api/runtime";

/**
 * The sign-in credential in Nabla's one-time address (`/api/runtime/…#token=…`). Only an address
 * under Nabla's runtime path counts: the native runtime signs in to that server alone.
 */
export function readEmbedCredential(url: unknown, pageOrigin: string): string | null {
  if (typeof url !== "string" || !url.startsWith(RUNTIME_PREFIX)) return null;
  let parsed: URL;
  try {
    parsed = new URL(url, pageOrigin);
  } catch {
    return null;
  }
  if (parsed.origin !== new URL(pageOrigin).origin) return null;
  const path = parsed.pathname;
  if (path !== RUNTIME_PREFIX && !path.startsWith(`${RUNTIME_PREFIX}/`)) return null;
  const token = new URLSearchParams(parsed.hash.slice(1)).get("token")?.trim() ?? "";
  return token.length > 0 ? token : null;
}

/** Asks Nabla for a fresh sign-in credential. */
export async function fetchEmbedCredential(
  host: NablaHost,
  pageOrigin: string = window.location.origin,
): Promise<string> {
  const answer = await host.embed();
  const credential = readEmbedCredential(answer?.url, pageOrigin);
  if (credential === null) throw new Error("Nabla sent a sign-in address the chat can't use.");
  return credential;
}
