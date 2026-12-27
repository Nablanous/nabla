import type { ComponentType } from "react";

import type { NablaHostSource } from "../native/host";

/** One app on one agent. `needs_sign_in` waits for the person, to sign in or paste a key. */
export type NablaAppStatus =
  | { readonly state: "idle" | "connecting" | "needs_sign_in" | "connected" | "cancelled" }
  | {
      readonly state: "failed";
      /** `agent_unsupported` when this agent has no way to use the app; trying again won't help. */
      readonly code: string;
      /** One line for the person. */
      readonly reason: string;
    };

export interface NablaApp {
  readonly id: string;
  readonly name: string;
  readonly icon: ComponentType<{ readonly size: number; readonly variant?: "bare" }>;
  readonly category: string;
  /** What the app is for, to search by: `docs`, `issues`, `files`. */
  readonly capabilities: ReadonlyArray<string>;
  /** Every use spends credits the person has with the app's maker. */
  readonly paid?: boolean;
  /** An agent can't use it before the person signs in to it or pastes a key. */
  readonly needsSignIn?: boolean;
  /**
   * Why no specialized agent can use the app, or null. An agent that only reads can still be
   * refused; its status in `agents` says why.
   */
  readonly unavailable: string | null;
  /** Some agent already uses the app. */
  readonly connected: boolean;
  /** The status by agent id. An agent that isn't here is `idle`. */
  readonly agents: Readonly<Record<string, NablaAppStatus>>;
}

export interface NablaAppTarget {
  readonly appId: string;
  /** The roster id, not the engine's `nabla-<id>`. */
  readonly agentId: string;
}

/** Connects apps to agents. Nabla implements it in `frontend/src/features/connect-apps`. */
export interface NablaAppConnections {
  /** Every app with its current status; null until Nabla has read them. */
  readonly catalog: NablaHostSource<ReadonlyArray<NablaApp> | null>;
  /**
   * Call it from a click, for agents that are saved. It opens the windows the person has to answer,
   * one at a time, and one app's failure doesn't reject it: read the results in `catalog`.
   */
  readonly connect: (
    targets: ReadonlyArray<NablaAppTarget>,
    /** Aborting `signal` skips the apps that are left. */
    options?: { readonly signal?: AbortSignal },
  ) => Promise<void>;
  /** Takes each app off its agent. Installed agents that share its settings lose it too. */
  readonly detach: (targets: ReadonlyArray<NablaAppTarget>) => Promise<void>;
  /** Opens the Connect Apps window, for this agent and on this app when they are given. */
  readonly openMarketplace: (at?: Partial<NablaAppTarget>) => void;
}
