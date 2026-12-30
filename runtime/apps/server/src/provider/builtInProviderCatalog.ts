import type {
  NablaFolderAgent,
  ProviderDriverKind,
  ProviderInstanceId,
  ServerProvider,
} from "@nabla-engine/contracts";
import type * as Stream from "effect/Stream";
import type { ManagedServerProvider } from "@nabla-engine/provider-core/server/snapshot";

export type ProviderSnapshotSource = {
  readonly instanceId: ProviderInstanceId;
  readonly driverKind: ProviderDriverKind;
  readonly getSnapshot: ManagedServerProvider["getSnapshot"];
  readonly refresh: ManagedServerProvider["refresh"];
  readonly streamChanges: Stream.Stream<ServerProvider>;
  /** Nabla: see `ProviderAdapterV2.folderAgent`. */
  readonly folderAgent: NablaFolderAgent | undefined;
};
