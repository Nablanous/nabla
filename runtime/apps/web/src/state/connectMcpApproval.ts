import {
  type ConnectMcpApprovalCall,
  createConnectMcpApprovalCommand,
} from "@nabla-engine/client-runtime/state/connectMcpApproval";
import { squashAtomCommandFailure } from "@nabla-engine/client-runtime/state/runtime";
import type { EnvironmentId } from "@nabla-engine/contracts";
import * as Result from "effect/Result";

import { connectionAtomRuntime } from "../connection/runtime";
import { appAtomRegistry } from "../rpc/atomRegistry";

const connectMcpApproval = createConnectMcpApprovalCommand(connectionAtomRuntime);

/** One agent sign-in call to `environmentId`, sent with this account's Connect session. */
export async function runConnectMcpApproval(
  environmentId: EnvironmentId,
  call: ConnectMcpApprovalCall,
) {
  const result = await connectMcpApproval.run(appAtomRegistry, { environmentId, call });
  return result._tag === "Success"
    ? Result.succeed(result.value)
    : Result.fail(squashAtomCommandFailure(result));
}
