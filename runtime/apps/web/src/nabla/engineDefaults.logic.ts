import {
  isNablaInstanceId,
  ProviderDriverKind,
  type ProviderInstanceId,
} from "@nabla-engine/contracts";

const CLAUDE_DRIVER = ProviderDriverKind.make("claudeAgent");

interface DefaultableEntry {
  readonly instanceId: ProviderInstanceId;
  readonly driverKind: ProviderDriverKind;
}

/** The entries a default may land on: never a specialized agent's instance (interface 12a). */
export const basicEntries = <E extends DefaultableEntry>(
  entries: ReadonlyArray<E>,
): ReadonlyArray<E> => entries.filter((entry) => !isNablaInstanceId(entry.instanceId));

/**
 * The driver a new thread without a remembered pick or project default starts on: Claude when a
 * basic Claude instance can run, else upstream's first driver (interface 12a). `selectable` is upstream's own
 * test of which entry in a driver group can run.
 */
export function defaultDriverKind<E extends DefaultableEntry>(
  entries: ReadonlyArray<E>,
  selectable: (group: ReadonlyArray<E>) => E | undefined,
): ProviderDriverKind | undefined {
  const basic = basicEntries(entries);
  return selectable(basic.filter((entry) => entry.driverKind === CLAUDE_DRIVER)) !== undefined
    ? CLAUDE_DRIVER
    : basic[0]?.driverKind;
}
