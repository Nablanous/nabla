// @effect-diagnostics nodeBuiltinImport:off
import type * as Acp from "@nabla-engine/effect-acp/compat";
import { AcpRequestError, AcpTransportError } from "@nabla-engine/effect-acp/errors";
import * as Effect from "effect/Effect";
import { randomUUID } from "node:crypto";
import * as fs from "node:fs/promises";
import * as path from "node:path";
import {
  acpCanonicalPathForContainment,
  acpPathIsWithinRoot,
  acpPermissionDisposition,
  type AcpRuntimePolicy,
} from "./clientPolicy.ts";

const denied =
  "The file was not changed: this content was not allowed in this chat. Read the file again, then ask for the edit again.";
export const denyWrite = () => Effect.fail(AcpRequestError.internalError(denied));

export function projectWriteRoot(cwd: string) {
  const root = acpCanonicalPathForContainment(cwd);
  return root === undefined
    ? Effect.fail(
        new AcpTransportError({
          detail: "Cannot resolve the project folder. Check that it is accessible and try again.",
          cause: "Unresolved project folder",
        }),
      )
    : Effect.succeed(root);
}

function projectFile(cwd: string | null, name: string) {
  if (!cwd || !name || name !== name.trim()) return;
  // Check the spelling before any filesystem access, including on a shared project drive.
  const file = path.resolve(cwd, name);
  if (!acpPathIsWithinRoot(file, cwd)) return;
  const root = acpCanonicalPathForContainment(cwd);
  const target = acpCanonicalPathForContainment(file);
  if (!root || !target || !acpPathIsWithinRoot(target, root)) return;
  return { file, target };
}

async function save(file: string, content: string) {
  const before = await fs.stat(file).catch((error: NodeJS.ErrnoException) => {
    if (error.code === "ENOENT") return undefined;
    throw error;
  });
  if (before) {
    await fs.access(file, fs.constants.W_OK);
    if (before.nlink > 1) {
      await fs.writeFile(file, content, "utf8");
      return;
    }
  }
  const temporary = path.join(path.dirname(file), ".nabla-" + randomUUID() + ".tmp");
  const handle = await fs.open(temporary, "wx", before?.mode);
  try {
    try {
      await handle.writeFile(content, "utf8");
      if (before) await handle.chmod(before.mode);
    } finally {
      await handle.close();
    }
    await fs.rename(temporary, file);
  } catch (error) {
    await fs.unlink(temporary).catch(() => {});
    throw error;
  }
}

// Gemini asks with LF and may send the file's original line endings when it writes.
const comparable = (text: string) => text.replaceAll("\r\n", "\n");

export class AllowedWrites {
  private readonly edits: Array<{ file: string; target: string; content: string }> = [];

  private readonly sessionId: string;
  private readonly policy: AcpRuntimePolicy;

  constructor(sessionId: string, policy: AcpRuntimePolicy) {
    this.sessionId = sessionId;
    this.policy = policy;
  }

  approve(request: Acp.RequestPermissionRequest) {
    if (request.sessionId !== this.sessionId) return;
    for (const diff of request.toolCall.content ?? []) {
      if (diff.type !== "diff" || !("newText" in diff)) continue;
      const file = projectFile(this.policy.cwd, diff.path);
      if (file) this.edits.push({ ...file, content: comparable(diff.newText) });
    }
  }

  write(request: Acp.WriteTextFileRequest) {
    if (request.sessionId !== this.sessionId) return denyWrite();
    const resolved = projectFile(this.policy.cwd, request.path);
    if (!resolved) return denyWrite();
    const { file, target } = resolved;
    const content = comparable(request.content);
    const index = this.edits.findIndex(
      (edit) =>
        path.relative(edit.file, file) === "" &&
        path.relative(edit.target, target) === "" &&
        edit.content === content,
    );
    if (index !== -1) {
      this.edits.splice(index, 1);
    } else if (
      acpPermissionDisposition(this.policy, {
        sessionId: request.sessionId,
        toolCall: { toolCallId: "write", kind: "edit", locations: [{ path: file }] },
        options: [],
      }) !== "allow"
    ) {
      return denyWrite();
    }
    return Effect.tryPromise({
      try: () => save(target, request.content),
      catch: (error) =>
        AcpRequestError.internalError(error instanceof Error ? error.message : String(error)),
    }).pipe(Effect.as({}));
  }
}
