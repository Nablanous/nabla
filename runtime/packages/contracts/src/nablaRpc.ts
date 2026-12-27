import * as Schema from "effect/Schema";
import * as Rpc from "effect/rpc/Rpc";

import { EnvironmentAuthorizationError } from "./auth.ts";
import { NABLA_SUBSCRIBE_AGENTS_METHOD, NablaAgentsSnapshot } from "./nabla.ts";
import {
  ComputerUseAnswerInput,
  ComputerUseAnswerResult,
  ComputerUseSettingsError,
  ComputerUseSnapshot,
  NABLA_ANSWER_COMPUTER_USE_METHOD,
  NABLA_INSTALL_COMPUTER_USE_METHOD,
  NABLA_SUBSCRIBE_COMPUTER_USE_METHOD,
} from "./nablaComputerUse.ts";

/** The specialized agents the engine holds: the current list, then each new one. */
export const WsNablaSubscribeAgentsRpc = Rpc.make(NABLA_SUBSCRIBE_AGENTS_METHOD, {
  payload: Schema.Struct({}),
  success: NablaAgentsSnapshot,
  error: EnvironmentAuthorizationError,
  stream: true,
});

/** Whether agents can use this computer's apps, and the app one waits to use. */
export const WsNablaSubscribeComputerUseRpc = Rpc.make(NABLA_SUBSCRIBE_COMPUTER_USE_METHOD, {
  payload: Schema.Struct({}),
  success: ComputerUseSnapshot,
  error: EnvironmentAuthorizationError,
  stream: true,
});

export const WsNablaAnswerComputerUseRpc = Rpc.make(NABLA_ANSWER_COMPUTER_USE_METHOD, {
  payload: ComputerUseAnswerInput,
  success: ComputerUseAnswerResult,
  error: Schema.Union([ComputerUseSettingsError, EnvironmentAuthorizationError]),
});

export const WsNablaInstallComputerUseRpc = Rpc.make(NABLA_INSTALL_COMPUTER_USE_METHOD, {
  payload: Schema.Struct({}),
  success: Schema.Void,
  error: EnvironmentAuthorizationError,
});
