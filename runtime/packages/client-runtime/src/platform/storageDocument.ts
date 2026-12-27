import { EnvironmentId } from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";

import {
  type ConnectionCatalogEntry,
  type ConnectionRegistration,
  type ConnectionRoute,
  ConnectionCredential,
  ConnectionProfile,
  connectionRegistrationCatalogEntry,
} from "../connection/catalog.ts";
import { type ConnectionTarget, PersistedConnectionTarget } from "../connection/model.ts";
import * as TokenStore from "../authorization/tokenStore.ts";
import { StoredPullRequestRoutingPermission } from "../connection/pullRequestRoutingPermissions.ts";
import {
  type ReportedEndpoint,
  connectionRouteId,
  credentialConnectionId,
  entryWithRoutes,
  findRouteToSameAddress,
  mergeLearnedRoutes,
  routesAfterRemoving,
  upsertRoute,
} from "../connection/routes.ts";

export const StoredConnectionCredential = Schema.Struct({
  connectionId: Schema.String,
  credential: ConnectionCredential,
});
export type StoredConnectionCredential = typeof StoredConnectionCredential.Type;

export const ConnectionCatalogDocument = Schema.Struct({
  schemaVersion: Schema.Literal(1),
  targets: Schema.Array(PersistedConnectionTarget),
  profiles: Schema.Array(ConnectionProfile),
  credentials: Schema.Array(StoredConnectionCredential),
  remoteDpopTokens: Schema.Array(TokenStore.RemoteDpopAccessToken),
  // Pull request routing grants. The field name predates the rename and stays, so older and
  // newer clients sharing this document keep reading and revoking the same grants.
  githubRoutingPermissions: Schema.optionalKey(Schema.Array(StoredPullRequestRoutingPermission)),
  disabledEnvironmentIds: Schema.Array(EnvironmentId).pipe(
    Schema.withDecodingDefaultKey(Effect.succeed([])),
  ),
});
export type ConnectionCatalogDocument = typeof ConnectionCatalogDocument.Type;

export const EMPTY_CONNECTION_CATALOG_DOCUMENT: ConnectionCatalogDocument = Object.freeze({
  schemaVersion: 1,
  targets: [],
  profiles: [],
  credentials: [],
  remoteDpopTokens: [],
  disabledEnvironmentIds: [],
});

export function replaceCatalogValue<A>(
  values: ReadonlyArray<A>,
  key: (value: A) => string,
  next: A,
): ReadonlyArray<A> {
  const nextKey = key(next);
  return [...values.filter((value) => key(value) !== nextKey), next];
}

export function removeCatalogValue<A>(
  values: ReadonlyArray<A>,
  key: (value: A) => string,
  removedKey: string,
): ReadonlyArray<A> {
  return values.filter((value) => key(value) !== removedKey);
}

function connectionIdOf(target: ConnectionTarget): string | null {
  switch (target._tag) {
    case "PrimaryConnectionTarget":
    case "RelayConnectionTarget":
      return null;
    case "BearerConnectionTarget":
    case "SshConnectionTarget":
      return target.connectionId;
  }
}

function routeKey(target: ConnectionTarget): string {
  return connectionIdOf(target) ?? target._tag;
}

function removeRouteMetadata(
  document: ConnectionCatalogDocument,
  removed: ReadonlyArray<ConnectionTarget>,
): ConnectionCatalogDocument {
  const connectionIds = new Set(removed.flatMap((target) => connectionIdOf(target) ?? []));
  const relayRemoved = removed.some((target) => target._tag === "RelayConnectionTarget");
  const environmentIds = new Set(removed.map((target) => target.environmentId));
  return {
    ...document,
    profiles: document.profiles.filter((value) => !connectionIds.has(value.connectionId)),
    credentials: document.credentials.filter((value) => !connectionIds.has(value.connectionId)),
    remoteDpopTokens: relayRemoved
      ? document.remoteDpopTokens.filter((value) => !environmentIds.has(value.environmentId))
      : document.remoteDpopTokens,
  };
}

export function catalogRoutes(
  document: ConnectionCatalogDocument,
  environmentId: EnvironmentId,
): ReadonlyArray<PersistedConnectionTarget> {
  return document.targets.filter((target) => target.environmentId === environmentId);
}

/**
 * Records owned by a dropped route go with it; the environment keeps its
 * position in the catalog. An empty list leaves the environment's other records
 * in place; use `removeConnectionFromCatalog` to forget the environment.
 */
export function setRoutesInCatalog(
  document: ConnectionCatalogDocument,
  environmentId: EnvironmentId,
  routes: ReadonlyArray<PersistedConnectionTarget>,
): ConnectionCatalogDocument {
  const kept = new Set(routes.map(routeKey));
  const dropped = catalogRoutes(document, environmentId).filter(
    (target) => !kept.has(routeKey(target)),
  );
  const firstIndex = document.targets.findIndex((target) => target.environmentId === environmentId);
  const others = document.targets.filter((target) => target.environmentId !== environmentId);
  const insertAt =
    firstIndex === -1
      ? others.length
      : document.targets.slice(0, firstIndex).filter((t) => t.environmentId !== environmentId)
          .length;
  return {
    ...removeRouteMetadata(document, dropped),
    targets: [...others.slice(0, insertAt), ...routes, ...others.slice(insertAt)],
  };
}

export function registerConnectionInCatalog(
  document: ConnectionCatalogDocument,
  registration: ConnectionRegistration,
  routes: ReadonlyArray<PersistedConnectionTarget> = [registration.target],
): ConnectionCatalogDocument {
  const next = setRoutesInCatalog(document, registration.target.environmentId, routes);

  switch (registration._tag) {
    case "RelayConnectionRegistration":
      return next;
    case "BearerConnectionRegistration":
    case "SshConnectionRegistration":
      return {
        ...next,
        profiles: replaceCatalogValue(
          next.profiles,
          (value) => value.connectionId,
          registration.profile,
        ),
        credentials: replaceCatalogValue(next.credentials, (value) => value.connectionId, {
          connectionId: registration.target.connectionId,
          credential: registration.credential,
        }),
      };
  }
}

function catalogConnectionRoutes(
  document: ConnectionCatalogDocument,
  environmentId: EnvironmentId,
): ReadonlyArray<ConnectionRoute> {
  const profilesById = new Map(
    document.profiles.map((profile) => [profile.connectionId, profile] as const),
  );
  const loaded = catalogRoutes(document, environmentId).map((target) => {
    const connectionId = connectionIdOf(target);
    const profile =
      connectionId === null ? Option.none() : Option.fromUndefinedOr(profilesById.get(connectionId));
    return { target, profile } satisfies ConnectionRoute;
  });
  const seen = new Set<string>();
  const usable = loaded.filter((route) => {
    const id = connectionRouteId(route.target);
    if (seen.has(id)) return false;
    seen.add(id);
    return !(id.startsWith("learned:") && Option.isNone(route.profile));
  });
  return usable.length > 0 ? usable : loaded.slice(0, 1);
}

/**
 * Merges a new or updated route registration against the latest persisted routes for its
 * environment inside one atomic catalog update so sibling frames adding distinct routes to the
 * same environment never overwrite each other's routes, profiles, or credentials.
 */
export function mergeRegistrationInCatalog(
  document: ConnectionCatalogDocument,
  registration: ConnectionRegistration,
  options?: { readonly knownAddressOnly?: boolean },
): {
  readonly document: ConnectionCatalogDocument;
  readonly rejectedLabel?: string;
} {
  const registered = connectionRegistrationCatalogEntry(registration);
  const environmentId = registered.target.environmentId;
  const route: ConnectionRoute = { target: registered.target, profile: registered.profile };
  const existing = catalogConnectionRoutes(document, environmentId);
  if (
    options?.knownAddressOnly === true &&
    existing.length > 0 &&
    findRouteToSameAddress(existing, route) === undefined
  ) {
    return {
      document,
      rejectedLabel: existing[0]!.target.label,
    };
  }
  const routes =
    existing.length === 0
      ? [route]
      : (() => {
          const sameAddress = findRouteToSameAddress(existing, route);
          const filtered = existing.filter(
            (candidate) =>
              candidate !== sameAddress ||
              connectionRouteId(candidate.target) === connectionRouteId(route.target),
          );
          return upsertRoute(filtered, route);
        })();
  return {
    document: registerConnectionInCatalog(
      document,
      registration,
      routes.map((candidate) => candidate.target as PersistedConnectionTarget),
    ),
  };
}

/**
 * Removes one route against the latest persisted routes for an environment inside one atomic
 * catalog update, preserving any sibling route added concurrently and deleting the environment
 * only if no routes remain in the latest persisted document.
 */
export function removeRouteFromCatalog(
  document: ConnectionCatalogDocument,
  environmentId: EnvironmentId,
  routeId: string,
): ConnectionCatalogDocument {
  const existing = catalogConnectionRoutes(document, environmentId);
  if (existing.length === 0) return document;
  const remaining = routesAfterRemoving(existing, routeId);
  if (remaining.length === existing.length) return document;
  if (remaining.length === 0) {
    return removeConnectionFromCatalog(document, environmentId);
  }
  return setRoutesInCatalog(
    document,
    environmentId,
    remaining.map((candidate) => candidate.target as PersistedConnectionTarget),
  );
}

/**
 * Reorders known routes against the latest persisted routes for an environment inside one atomic
 * catalog update while keeping any concurrently added route (and its credentials) intact.
 */
export function reorderRoutesInCatalog(
  document: ConnectionCatalogDocument,
  environmentId: EnvironmentId,
  routeIds: ReadonlyArray<string>,
): ConnectionCatalogDocument {
  const existing = catalogConnectionRoutes(document, environmentId);
  if (existing.length === 0) return document;
  const byId = new Map(existing.map((route) => [connectionRouteId(route.target), route] as const));
  const placed = new Set<string>();
  const reordered: Array<ConnectionRoute> = [];
  for (const id of routeIds) {
    const match = byId.get(id);
    if (match === undefined || placed.has(id)) continue;
    placed.add(id);
    reordered.push(match);
  }
  for (const route of existing) {
    const id = connectionRouteId(route.target);
    if (!placed.has(id)) {
      reordered.push(route);
    }
  }
  return setRoutesInCatalog(
    document,
    environmentId,
    reordered.map((candidate) => candidate.target as PersistedConnectionTarget),
  );
}

/**
 * Merges learned direct routes against the latest persisted routes for an environment inside one
 * atomic catalog update so concurrent route registrations in sibling frames are never dropped and
 * late reports from a route/credential already removed in another frame are ignored.
 */
export function mergeLearnedRoutesInCatalog(
  document: ConnectionCatalogDocument,
  input: {
    readonly environmentId: EnvironmentId;
    readonly activeRoute: ConnectionRoute;
    readonly reported: ReadonlyArray<ReportedEndpoint>;
    readonly allowInsecure: boolean;
  },
): { readonly document: ConnectionCatalogDocument; readonly changed: boolean } {
  const existing = catalogConnectionRoutes(document, input.environmentId);
  const first = existing[0];
  if (first === undefined) {
    return { document, changed: false };
  }
  const activeRouteId = connectionRouteId(input.activeRoute.target);
  const liveActiveRoute = existing.find(
    (route) => connectionRouteId(route.target) === activeRouteId,
  );
  if (liveActiveRoute === undefined) {
    return { document, changed: false };
  }
  if (liveActiveRoute.target._tag === "BearerConnectionTarget") {
    const liveProfile = Option.getOrNull(liveActiveRoute.profile);
    if (liveProfile?._tag !== "BearerConnectionProfile") {
      return { document, changed: false };
    }
    if (liveProfile.authorization === "nabla-engine-connect") {
      if (!existing.some((route) => route.target._tag === "RelayConnectionTarget")) {
        return { document, changed: false };
      }
    } else {
      const sharedCredentialId = credentialConnectionId(liveActiveRoute.target.connectionId);
      const ownerRouteExists = existing.some(
        (route) => connectionRouteId(route.target) === sharedCredentialId,
      );
      const credentialExists = document.credentials.some(
        (entry) => entry.connectionId === sharedCredentialId,
      );
      if (!ownerRouteExists || !credentialExists) {
        return { document, changed: false };
      }
    }
  } else if (liveActiveRoute.target._tag !== "RelayConnectionTarget") {
    return { document, changed: false };
  }
  const entry: ConnectionCatalogEntry = entryWithRoutes(
    {
      target: first.target,
      profile: first.profile,
      enabled: !document.disabledEnvironmentIds.includes(input.environmentId),
    },
    existing,
  );
  const merged = mergeLearnedRoutes({
    entry,
    activeRoute: liveActiveRoute,
    reported: input.reported,
    allowInsecure: input.allowInsecure,
  });
  if (merged === null) {
    return { document, changed: false };
  }
  let nextDoc = setRoutesInCatalog(
    document,
    input.environmentId,
    merged.map((route) => route.target as PersistedConnectionTarget),
  );
  for (const route of merged) {
    const profile = Option.getOrNull(route.profile);
    if (profile === null) continue;
    nextDoc = {
      ...nextDoc,
      profiles: replaceCatalogValue(nextDoc.profiles, (value) => value.connectionId, profile),
    };
  }
  return { document: nextDoc, changed: true };
}

export function removeConnectionFromCatalog(
  document: ConnectionCatalogDocument,
  environmentId: EnvironmentId,
): ConnectionCatalogDocument {
  const next = setRoutesInCatalog(document, environmentId, []);
  return {
    ...next,
    remoteDpopTokens: removeCatalogValue(
      next.remoteDpopTokens,
      (value) => value.environmentId,
      environmentId,
    ),
    disabledEnvironmentIds: removeCatalogValue(
      next.disabledEnvironmentIds,
      (value) => value,
      environmentId,
    ),
    ...(next.githubRoutingPermissions === undefined
      ? {}
      : {
          githubRoutingPermissions: next.githubRoutingPermissions.filter(
            (permission) => permission.environmentId !== environmentId,
          ),
        }),
  };
}

export function setConnectionEnabledInCatalog(
  document: ConnectionCatalogDocument,
  environmentId: EnvironmentId,
  enabled: boolean,
): ConnectionCatalogDocument {
  const registered = document.targets.some((target) => target.environmentId === environmentId);
  const without = removeCatalogValue(
    document.disabledEnvironmentIds,
    (value) => value,
    environmentId,
  );
  return {
    ...document,
    disabledEnvironmentIds: registered && !enabled ? [...without, environmentId] : without,
  };
}

export function putRemoteDpopTokenInCatalog(
  document: ConnectionCatalogDocument,
  token: TokenStore.RemoteDpopAccessToken,
): ConnectionCatalogDocument {
  const registered = document.targets.some(
    (target) =>
      target._tag === "RelayConnectionTarget" && target.environmentId === token.environmentId,
  );
  if (!registered) {
    return document;
  }
  return {
    ...document,
    remoteDpopTokens: replaceCatalogValue(
      document.remoteDpopTokens,
      (value) => value.environmentId,
      token,
    ),
  };
}
