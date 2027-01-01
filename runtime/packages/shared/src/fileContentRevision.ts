// Upstream #62524 (34f109c0), MIT. See LICENSE and NOTICE in the engine root.
import { sha256 } from "@noble/hashes/sha2";
import { bytesToHex, utf8ToBytes } from "@noble/hashes/utils";

/** Use the same revision on the server and in browsers without crypto.subtle on plain HTTP. */
export function fileContentRevision(contents: string): string {
  return `${contents.length}:${bytesToHex(sha256(utf8ToBytes(contents)))}`;
}
