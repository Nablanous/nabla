import * as Layer from "effect/Layer";
import { HttpRouter } from "effect/http";

import * as OrchestratorMcpService from "../mcp/OrchestratorMcpService.ts";
import * as CommandReceiptStore from "../orchestration-v2/CommandReceiptStore.ts";
import * as ProjectionStore from "../orchestration-v2/ProjectionStore.ts";
import * as ProviderAdapterRegistry from "../orchestration-v2/ProviderAdapterRegistry.ts";
import * as EmbedTicket from "./EmbedTicket.ts";
import * as NablaAdmission from "./NablaAdmission.ts";
import * as NablaAgentDirectory from "./NablaAgentDirectory.ts";
import * as NablaAgentOverlayResolver from "./NablaAgentOverlayResolver.ts";
import * as NablaChatStart from "./NablaChatStart.ts";
import * as NablaConfig from "./NablaConfig.ts";
import * as NablaControlPlane from "./NablaControlPlane.ts";
import * as NablaEngineApi from "./NablaEngineApi.ts";
import * as NablaFolderTrust from "./NablaFolderTrust.ts";
import * as NablaMemoryCapturer from "./NablaMemoryCapturer.ts";
import * as NablaOrgDirectory from "./NablaOrgDirectory.ts";
import * as NablaRemoteAccess from "./NablaRemoteAccess.ts";
import * as NablaTaskThreads from "./NablaTaskThreads.ts";
import * as NablaThreadApi from "./NablaThreadApi.ts";
import * as NablaThreadLaunches from "./NablaThreadLaunches.ts";
import * as NablaUsageReporter from "./NablaUsageReporter.ts";
import * as AntigravityCliSignIn from "./antigravityCliSignIn.ts";
import * as NablaHttp from "./http.ts";
import * as OpenCards from "./openCards.ts";
import * as RestartPauseRoutes from "./restartPauseRoutes.ts";

/**
 * Nabla services under the runtime, so a bad NablaConfig stops startup. The session manager,
 * thread tools and thread API share these task marks, the thread tools and cost door these launch
 * records, the embed ticket route and browser sign-in these remembered tickets (6b), and the
 * Antigravity instances and the engine listing this computer's Google sign-in (6c).
 */
export const layerServices = NablaChatStart.layer.pipe(
  Layer.provideMerge(
    Layer.merge(
      Layer.mergeAll(
        NablaAgentOverlayResolver.hostLayer.pipe(
          Layer.provideMerge(NablaAgentOverlayResolver.layer),
        ),
        NablaOrgDirectory.layer,
        NablaFolderTrust.layer,
      ).pipe(
        Layer.provideMerge(
          Layer.mergeAll(
            NablaControlPlane.layer,
            NablaAgentDirectory.layer,
            NablaRemoteAccess.layer,
          ),
        ),
        Layer.provideMerge(NablaConfig.layer),
      ),
      Layer.mergeAll(NablaTaskThreads.layer, NablaThreadLaunches.layer, AntigravityCliSignIn.layer),
    ),
  ),
);

/** The remote browser gate (interface 6b), in front of every route the server serves. */
export const layerRemoteGate = NablaRemoteAccess.layerGate;

/**
 * The cost door. It reads provider instance settings, so the server provides it above its
 * settings and `layerServices`, and below everything that calls a model.
 */
export const layerAdmission = NablaAdmission.layer;

/**
 * The thread API (interface 6a) over the services the WebSocket and the agents' MCP tools use. It
 * reads and waits through the agents' thread tools, built here as `/mcp` builds them, on the same
 * adapter registry layer, which layers memoize by reference. Command receipts are read through
 * their own repository layer; the runtime keeps its store internal and the rows are SQL.
 */
const layerThreadApi = NablaThreadApi.layer.pipe(
  Layer.provide(OrchestratorMcpService.layer),
  Layer.provide(ProviderAdapterRegistry.layerFromProviderInstanceRegistry),
  Layer.provide(CommandReceiptStore.layer),
  Layer.provide(ProjectionStore.layer),
);

const layerOpenCards = OpenCards.layer;

/**
 * The `/api/nabla/*` routes, served beside the server's own, and the turn usage reporter
 * (interface 4.3b), which follows the same thread services the routes read.
 */
export const layerRoutes = Layer.mergeAll(
  Layer.mergeAll(
    NablaHttp.layer,
    NablaHttp.layerConnectRoutes,
    NablaThreadApi.layerRoutes,
    NablaEngineApi.layerRoutes,
    RestartPauseRoutes.layer,
    OpenCards.layerRoutes,
  ).pipe(
    HttpRouter.provideRequest(Layer.mergeAll(EmbedTicket.layer, layerThreadApi, layerOpenCards)),
  ),
  OpenCards.layerWatcher.pipe(Layer.provide(layerOpenCards)),
  NablaUsageReporter.layer,
  NablaMemoryCapturer.layer,
);
