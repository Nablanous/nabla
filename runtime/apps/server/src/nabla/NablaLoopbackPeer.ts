// @effect-diagnostics-next-line nodeBuiltinImport:off -- the connector reads /proc synchronously, before a request is written.
import * as NodeFS from "node:fs";
import * as NodeModule from "node:module";
import type * as NodeNet from "node:net";
import * as NodeProcess from "node:process";

import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Schema from "effect/Schema";
import type * as Undici from "undici";

// Interface 3 and 4: before the engine sends its connection key to Nabla on loopback, the process
// that holds the other end of that TCP connection must belong to this OS user. Loopback does not
// separate users: while Nabla is down, another user's process can take its port and would receive
// the key. Nabla checks the same of the engine (its `backend/loopback_peer.py`).

/** One end of a TCP connection; addresses are normalized (no zone, IPv4-mapped IPv6 as IPv4). */
export interface NablaTcpEnd {
  readonly address: string;
  readonly port: number;
}

/** A row of the OS TCP table: Windows names the owning process id, Linux and macOS the user id. */
export interface NablaTcpRow {
  readonly local: NablaTcpEnd;
  readonly remote: NablaTcpEnd;
  readonly established: boolean;
  readonly owner: number;
}

/** A row of a Linux table: also whether the socket listens, and its inode (0 until accepted). */
export interface NablaProcTcpRow extends NablaTcpRow {
  readonly listening: boolean;
  readonly inode: number;
}

/** A row of macOS's table: its TCP state, and which process used the socket last. */
export interface NablaMacTcpRow extends NablaTcpRow {
  readonly state: number;
  readonly pid: number;
  /** False for a user-space TCP flow: it has a row but no socket, and its uid reads 0. */
  readonly kernel: boolean;
}

/** How one OS answers who holds a connection. Tests pass a fake one. */
export interface NablaPeerPlatform {
  readonly kind: "win32" | "linux" | "darwin" | "unsupported";
  /**
   * Every TCP connection of one address family; throws when the table cannot be read. `asked` is
   * the connection the check looks for, which only a fake table reads.
   */
  readonly connections: (
    family: 4 | 6,
    asked: { readonly ours: NablaTcpEnd; readonly theirs: NablaTcpEnd },
  ) => ReadonlyArray<NablaTcpRow>;
  /** Looks up a single connection's owner directly, where one row alone does not name it or is slow. */
  readonly findOwner?: (
    family: 4 | 6,
    asked: { readonly ours: NablaTcpEnd; readonly theirs: NablaTcpEnd },
  ) => number | undefined;
  /**
   * What identifies the owner until it restarts: on Windows the process id and its start time, on
   * Linux and macOS the user id. Undefined when it cannot tell; the answer for a key is cached.
   */
  readonly ownerKey: (owner: number) => string | undefined;
  /** Whether the owner is this OS user. Throws or answers false when it cannot tell. */
  readonly ownerIsMe: (owner: number) => boolean;
}

/** The ends of a connected socket, as node reports them. */
export interface NablaPeerSocket {
  readonly localAddress?: string | undefined;
  readonly localPort?: number | undefined;
  readonly remoteAddress?: string | undefined;
  readonly remotePort?: number | undefined;
}

/** The connector refused the connection; nothing was written to it. */
export class NablaPeerNotVerifiedError extends Schema.TaggedError<NablaPeerNotVerifiedError>()(
  "NablaPeerNotVerifiedError",
  {},
) {
  override get message(): string {
    return "The process on Nabla's loopback port does not belong to this computer user.";
  }
}

const isPeerNotVerifiedError = Schema.is(NablaPeerNotVerifiedError);

/** True when `cause`, or a cause under it (fetch wraps the connector's error), is the refusal. */
export const isPeerNotVerified = (cause: unknown): boolean => {
  let current = cause;
  for (let depth = 0; depth < 8 && typeof current === "object" && current !== null; depth++) {
    if (isPeerNotVerifiedError(current)) return true;
    current = (current as { readonly cause?: unknown }).cause;
  }
  return false;
};

const IPV4 = /^\d{1,3}(?:\.\d{1,3}){3}$/u;

const ipv6FromBytes = (bytes: Uint8Array): string => {
  if (
    bytes.subarray(0, 10).every((byte) => byte === 0) &&
    bytes[10] === 0xff &&
    bytes[11] === 0xff
  ) {
    return Array.from(bytes.subarray(12, 16)).join(".");
  }
  const groups: Array<string> = [];
  for (let index = 0; index < 16; index += 2) {
    groups.push(((bytes[index]! << 8) | bytes[index + 1]!).toString(16));
  }
  return normalizeAddress(groups.join(":"));
};

/** One spelling per address: no zone, lowercase, compressed IPv6, IPv4-mapped IPv6 as IPv4. */
export const normalizeAddress = (address: string): string => {
  const bare = address.split("%", 1)[0]!.toLowerCase();
  if (IPV4.test(bare)) return bare;
  const mapped = /^(?:0{0,4}:){0,5}(?:0{0,4}:)?ffff:(\d{1,3}(?:\.\d{1,3}){3})$/u.exec(bare);
  if (mapped !== null) return mapped[1]!;
  try {
    // The WHATWG URL parser compresses IPv6 and writes an IPv4-mapped one in hex.
    const host = new URL(`http://[${bare}]/`).hostname.slice(1, -1);
    const hexMapped = /^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/u.exec(host);
    if (hexMapped === null) return host;
    const high = Number.parseInt(hexMapped[1]!, 16);
    const low = Number.parseInt(hexMapped[2]!, 16);
    return [high >> 8, high & 0xff, low >> 8, low & 0xff].join(".");
  } catch {
    return bare;
  }
};

const MIB_TCP_STATE_ESTAB = 5;

/**
 * Zero-allocation scan over a `GetExtendedTcpTable(..., TCP_TABLE_OWNER_PID_ALL)` buffer for the
 * single server-end established row matching `(local = theirs, remote = ours)`. Filters by state
 * and 16-bit ports before ever decoding IP bytes.
 */
export const findWindowsTcpOwner = (
  bytes: Uint8Array,
  family: 4 | 6,
  ours: NablaTcpEnd,
  theirs: NablaTcpEnd,
): number | undefined => {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const count = view.getUint32(0, true);
  const rowSize = family === 4 ? 24 : 56;
  if (4 + count * rowSize > bytes.byteLength) {
    throw new Error("The TCP table is shorter than its row count.");
  }
  const theirPort = theirs.port;
  const ourPort = ours.port;
  if (family === 4) {
    const tParts = theirs.address.split(".");
    const oParts = ours.address.split(".");
    if (tParts.length !== 4 || oParts.length !== 4) return undefined;
    const th0 = Number(tParts[0]);
    const th1 = Number(tParts[1]);
    const th2 = Number(tParts[2]);
    const th3 = Number(tParts[3]);
    const ou0 = Number(oParts[0]);
    const ou1 = Number(oParts[1]);
    const ou2 = Number(oParts[2]);
    const ou3 = Number(oParts[3]);
    for (let index = 0; index < count; index++) {
      const offset = 4 + index * 24;
      if (
        view.getUint32(offset, true) === MIB_TCP_STATE_ESTAB &&
        view.getUint16(offset + 8, false) === theirPort &&
        view.getUint16(offset + 16, false) === ourPort &&
        bytes[offset + 4] === th0 &&
        bytes[offset + 5] === th1 &&
        bytes[offset + 6] === th2 &&
        bytes[offset + 7] === th3 &&
        bytes[offset + 12] === ou0 &&
        bytes[offset + 13] === ou1 &&
        bytes[offset + 14] === ou2 &&
        bytes[offset + 15] === ou3
      ) {
        return view.getUint32(offset + 20, true);
      }
    }
    return undefined;
  }
  for (let index = 0; index < count; index++) {
    const offset = 4 + index * 56;
    if (
      view.getUint32(offset + 48, true) === MIB_TCP_STATE_ESTAB &&
      view.getUint16(offset + 20, false) === theirPort &&
      view.getUint16(offset + 44, false) === ourPort &&
      ipv6FromBytes(bytes.subarray(offset, offset + 16)) === theirs.address &&
      ipv6FromBytes(bytes.subarray(offset + 24, offset + 40)) === ours.address
    ) {
      return view.getUint32(offset + 52, true);
    }
  }
  return undefined;
};

/**
 * `GetExtendedTcpTable(..., TCP_TABLE_OWNER_PID_ALL)`: a count, then `MIB_TCPROW_OWNER_PID` rows
 * (24 bytes) or `MIB_TCP6ROW_OWNER_PID` rows (56 bytes). Ports sit in network order in the low
 * word of their field.
 */
export const parseWindowsTcpTable = (
  bytes: Uint8Array,
  family: 4 | 6,
): ReadonlyArray<NablaTcpRow> => {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const count = view.getUint32(0, true);
  const rowSize = family === 4 ? 24 : 56;
  if (4 + count * rowSize > bytes.byteLength) {
    throw new Error("The TCP table is shorter than its row count.");
  }
  const rows: Array<NablaTcpRow> = [];
  for (let index = 0; index < count; index++) {
    const offset = 4 + index * rowSize;
    if (family === 4) {
      rows.push({
        local: {
          address: Array.from(bytes.subarray(offset + 4, offset + 8)).join("."),
          port: view.getUint16(offset + 8, false),
        },
        remote: {
          address: Array.from(bytes.subarray(offset + 12, offset + 16)).join("."),
          port: view.getUint16(offset + 16, false),
        },
        established: view.getUint32(offset, true) === MIB_TCP_STATE_ESTAB,
        owner: view.getUint32(offset + 20, true),
      });
    } else {
      rows.push({
        local: {
          address: ipv6FromBytes(bytes.subarray(offset, offset + 16)),
          port: view.getUint16(offset + 20, false),
        },
        remote: {
          address: ipv6FromBytes(bytes.subarray(offset + 24, offset + 40)),
          port: view.getUint16(offset + 44, false),
        },
        established: view.getUint32(offset + 48, true) === MIB_TCP_STATE_ESTAB,
        owner: view.getUint32(offset + 52, true),
      });
    }
  }
  return rows;
};

// The kernel prints each 32-bit word of an address in the machine's byte order.
const procAddress = (text: string, littleEndian: boolean): NablaTcpEnd => {
  const [host, port] = text.split(":");
  if (host === undefined || port === undefined || !/^[0-9A-Fa-f]+$/u.test(host + port)) {
    throw new Error("Unreadable /proc/net/tcp address.");
  }
  const raw = Uint8Array.from(host.match(/../gu)!.map((pair) => Number.parseInt(pair, 16)));
  const bytes = new Uint8Array(raw.length);
  for (let word = 0; word < raw.length; word += 4) {
    for (let index = 0; index < 4; index++) {
      bytes[word + index] = raw[word + (littleEndian ? 3 - index : index)]!;
    }
  }
  return {
    address: bytes.length === 4 ? Array.from(bytes).join(".") : ipv6FromBytes(bytes),
    port: Number.parseInt(port, 16),
  };
};

/**
 * `/proc/net/tcp` or `/proc/net/tcp6`: state `01` is established and `0A` listening, the eighth
 * field is the uid and the tenth the inode. Throws on a row it cannot read: that row could be
 * another user's listener.
 */
export const parseProcNetTcp = (
  text: string,
  littleEndian: boolean,
): ReadonlyArray<NablaProcTcpRow> => {
  const [header, ...lines] = text.split("\n");
  if (header?.trim().split(/\s+/u)[0] !== "sl") throw new Error("Not a /proc/net/tcp table.");
  return lines.flatMap((line) => {
    if (line.trim() === "") return [];
    const fields = line.trim().split(/\s+/u);
    const [owner, inode] = [Number(fields[7]), Number(fields[9])];
    if (!Number.isSafeInteger(owner) || !Number.isSafeInteger(inode)) {
      throw new Error("Unreadable /proc/net/tcp row.");
    }
    return [
      {
        local: procAddress(fields[1]!, littleEndian),
        remote: procAddress(fields[2]!, littleEndian),
        established: fields[3] === "01",
        listening: fields[3]?.toUpperCase() === "0A",
        owner,
        inode,
      },
    ];
  });
};

const sameEnd = (left: NablaTcpEnd, right: NablaTcpEnd) =>
  left.port === right.port && left.address === right.address;

/** The owner of the server end of our connection: local is their end, remote is ours. */
export const connectionOwner = (
  rows: ReadonlyArray<NablaTcpRow>,
  ours: NablaTcpEnd,
  theirs: NablaTcpEnd,
): number | undefined =>
  rows.find((row) => row.established && sameEnd(row.local, theirs) && sameEnd(row.remote, ours))
    ?.owner;

const WILDCARDS: ReadonlySet<string> = new Set(["0.0.0.0", "::"]);

/**
 * Linux prints uid 0 and inode 0 for a connection its server has not accepted yet, so the owner is
 * read from the port's listeners: all one user's, and the server end that user's or unaccepted.
 * The same rule as `_linux_owned` in Nabla's `backend/loopback_peer.py`.
 */
export const linuxConnectionOwner = (
  rows: ReadonlyArray<NablaProcTcpRow>,
  ours: NablaTcpEnd,
  theirs: NablaTcpEnd,
): number | undefined => {
  const listeners = rows.filter(
    (row) =>
      row.listening &&
      row.local.port === theirs.port &&
      (row.local.address === theirs.address || WILDCARDS.has(row.local.address)),
  );
  const served = rows.filter(
    (row) => row.established && sameEnd(row.local, theirs) && sameEnd(row.remote, ours),
  );
  const owner = listeners[0]?.owner;
  if (owner === undefined || served.length === 0) return undefined;
  if (!listeners.every((row) => row.owner === owner)) return undefined;
  return served.every((row) => row.owner === owner || (row.owner === 0 && row.inode === 0))
    ? owner
    : undefined;
};

// `sysctl net.inet.tcp.pcblist_n`, the table netstat reads, as xnu writes it (`in_pcblist.c`, with
// the structures of `in_pcb.h`, `sys/socketvar.h` and `tcp_var.h`; the same from macOS 13 to 26):
// a 24-byte `xinpgen`, six chunks a socket (address, socket, two buffers, statistics, TCP state),
// and a closing `xinpgen`. A chunk starts with its length and kind and sits on 8 bytes.
const MAC_TCP_TABLE = "net.inet.tcp.pcblist_n";
const MAC_TABLE_EDGE = 24;
const XSO_SOCKET = 0x001;
const XSO_INPCB = 0x010;
const XSO_TCPCB = 0x020;
const INP_IPV4 = 0x1;
const INP_IPV6 = 0x2;
const TCPS_SYN_RECEIVED = 3;
const TCPS_ESTABLISHED = 4;
const IPPROTO_TCP = 6;
// A socket takes about 600 bytes: room for 1,700 of them at first, and for 100,000 at most.
const MAC_TABLE_BYTES = 1 << 20;
const MAC_TABLE_BYTES_MAX = 1 << 26;

/**
 * The rows of macOS's TCP table whose ports `wanted` takes. The table is read to its end: a cut
 * chunk, a missing closing mark, or an address without its socket and state throws, so nothing is
 * judged from part of a table. A kind of chunk it does not know is skipped.
 */
export const parseMacTcpTable = (
  bytes: Uint8Array,
  wanted: (localPort: number, remotePort: number) => boolean = () => true,
): ReadonlyArray<NablaMacTcpRow> => {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const end = bytes.byteLength;
  if (end < 2 * MAC_TABLE_EDGE || view.getUint32(0, true) !== MAC_TABLE_EDGE) {
    throw new Error("Not a pcblist_n table.");
  }
  const addressAt = (inpcb: number, offset: number): string => {
    const field = bytes.subarray(inpcb + offset, inpcb + offset + 16);
    const onlyIpv4 = (bytes[inpcb + 44]! & (INP_IPV4 | INP_IPV6)) === INP_IPV4;
    return onlyIpv4 ? Array.from(field.subarray(12)).join(".") : ipv6FromBytes(field);
  };
  const rows: Array<NablaMacTcpRow> = [];
  let address: number | undefined;
  let owner: Pick<NablaMacTcpRow, "owner" | "pid" | "kernel"> | undefined;
  let at = MAC_TABLE_EDGE;
  while (at + 8 <= end) {
    const size = view.getUint32(at, true);
    const kind = view.getUint32(at + 4, true);
    if (size === MAC_TABLE_EDGE) {
      if (address !== undefined || at + size !== end) {
        throw new Error("The pcblist_n table ends early.");
      }
      return rows;
    }
    if (size < 32 || at + size > end) throw new Error("Cut pcblist_n chunk.");
    if (kind === XSO_INPCB) {
      if (address !== undefined || size < 80) throw new Error("Unreadable pcblist_n address.");
      address = at;
      owner = undefined;
    } else if (kind === XSO_SOCKET) {
      if (address === undefined || size < 72) throw new Error("Unreadable pcblist_n socket.");
      owner = {
        owner: view.getUint32(at + 64, true),
        pid: view.getInt32(at + 68, true),
        kernel:
          view.getBigUint64(at + 8, true) !== 0n && view.getInt32(at + 36, true) === IPPROTO_TCP,
      };
    } else if (kind === XSO_TCPCB) {
      if (address === undefined || owner === undefined || size < 40) {
        throw new Error("Unreadable pcblist_n state.");
      }
      const remotePort = view.getUint16(address + 16, false);
      const localPort = view.getUint16(address + 18, false);
      if (wanted(localPort, remotePort)) {
        const state = view.getInt32(at + 36, true);
        rows.push({
          local: { address: addressAt(address, 64), port: localPort },
          remote: { address: addressAt(address, 48), port: remotePort },
          established: state === TCPS_ESTABLISHED,
          state,
          ...owner,
        });
      }
      address = undefined;
      owner = undefined;
    }
    at += (size + 7) & ~7;
  }
  throw new Error("Cut pcblist_n table.");
};

/**
 * The user at the server end of our connection, by the rule of `_mac_owned` in Nabla's
 * `backend/loopback_peer.py`. The kernel copies it from the listener when it makes the connection
 * (xnu's `sonewconn_internal`), so an unaccepted one, even at SYN_RECEIVED, names it already.
 */
export const macConnectionOwner = (
  rows: ReadonlyArray<NablaMacTcpRow>,
  ours: NablaTcpEnd,
  theirs: NablaTcpEnd,
  self: { readonly uid: number; readonly pid: number },
): number | undefined => {
  if (sameEnd(ours, theirs)) return undefined;
  const mine = rows.filter((row) => sameEnd(row.local, ours) && sameEnd(row.remote, theirs));
  const served = rows.filter((row) => sameEnd(row.local, theirs) && sameEnd(row.remote, ours));
  const owner = served[0]?.owner;
  if (mine.length === 0 || owner === undefined) return undefined;
  // The layout is not a public interface: a later macOS that moves a field fails on our own row.
  const layoutHolds = mine.every(
    (row) => row.kernel && row.established && row.owner === self.uid && row.pid === self.pid,
  );
  if (!layoutHolds) return undefined;
  return served.every(
    (row) =>
      row.kernel && row.owner === owner && (row.established || row.state === TCPS_SYN_RECEIVED),
  )
    ? owner
    : undefined;
};

// Owners seen at most this often stay remembered; a restart gives its owner a new key.
const OWNER_CACHE_MAX = 64;

/**
 * Whether the process holding the other end of `socket` belongs to this OS user. Every question
 * it cannot answer (no table, no row, an owner it cannot read, another OS) is false.
 */
export const makePeerCheck = (platform: () => NablaPeerPlatform) => {
  const owners = new Map<string, boolean>();
  return (socket: NablaPeerSocket): boolean => {
    try {
      const host = platform();
      if (host.kind === "unsupported") return false;
      const { localAddress, localPort, remoteAddress, remotePort } = socket;
      if (
        localAddress === undefined ||
        localPort === undefined ||
        remoteAddress === undefined ||
        remotePort === undefined
      ) {
        return false;
      }
      const ours = { address: normalizeAddress(localAddress), port: localPort };
      const theirs = { address: normalizeAddress(remoteAddress), port: remotePort };
      const family = IPV4.test(theirs.address) && IPV4.test(ours.address) ? 4 : 6;
      // A dual-stack socket to an IPv4 address shows in the IPv4 table, an IPv6 one in its own.
      const owner =
        host.findOwner !== undefined
          ? host.findOwner(family, { ours, theirs })
          : connectionOwner(host.connections(family, { ours, theirs }), ours, theirs);
      // Windows names no process 0 a connection could belong to.
      if (owner === undefined || (host.kind === "win32" && owner === 0)) return false;
      const key = host.ownerKey(owner);
      if (key === undefined) return false;
      const known = owners.get(key);
      if (known !== undefined) return known;
      const mine = host.ownerIsMe(owner) === true;
      if (owners.size >= OWNER_CACHE_MAX) owners.clear();
      owners.set(key, mine);
      return mine;
    } catch {
      return false;
    }
  };
};

// Packages the server bundle keeps external load from disk only through `require`.
const requireNative = NodeModule.createRequire(import.meta.url);

const ERROR_INSUFFICIENT_BUFFER = 122;
const AF_INET6_WINDOWS = 23;
const TCP_TABLE_OWNER_PID_ALL = 5;
const PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
const TOKEN_QUERY = 0x0008;
const TOKEN_USER_CLASS = 1;
// TOKEN_USER is a SID_AND_ATTRIBUTES (a pointer and a DWORD, padded to 16 bytes on 64-bit
// Windows); GetTokenInformation writes the SID it points to right after it.
const TOKEN_USER_SID_OFFSET = 16;

/** The OS TCP table and process tokens through the Win32 API in this process, never a tool on PATH. */
const windowsPlatform = (architecture: NodeJS.Architecture): NablaPeerPlatform => {
  if (architecture !== "x64" && architecture !== "arm64") {
    throw new Error(`no process token layout for ${architecture}`);
  }
  const { DataType, load, open } = requireNative("ffi-rs") as typeof import("ffi-rs");
  open({ library: "nabla-iphlpapi", path: "iphlpapi.dll" });
  open({ library: "nabla-kernel32", path: "kernel32.dll" });
  open({ library: "nabla-advapi32", path: "advapi32.dll" });
  const call = (
    library: string,
    funcName: string,
    retType: (typeof DataType)[keyof typeof DataType],
    paramsType: Array<(typeof DataType)[keyof typeof DataType]>,
    paramsValue: Array<unknown>,
  ): unknown =>
    load({ library, funcName, retType, paramsType, paramsValue } as Parameters<typeof load>[0]);
  const { BigInt: Handle, I32, U32, U8Array: Out } = DataType;

  const table = (family: 4 | 6): Uint8Array => {
    const size = Buffer.alloc(4);
    let buffer = Buffer.alloc(65_536);
    for (let attempt = 0; attempt < 4; attempt++) {
      size.writeUInt32LE(buffer.length);
      const code = call(
        "nabla-iphlpapi",
        "GetExtendedTcpTable",
        U32,
        [Out, Out, I32, U32, I32, U32],
        [buffer, size, 0, family === 4 ? 2 : AF_INET6_WINDOWS, TCP_TABLE_OWNER_PID_ALL, 0],
      );
      if (code === 0) return buffer;
      if (code !== ERROR_INSUFFICIENT_BUFFER) throw new Error(`GetExtendedTcpTable: ${code}`);
      buffer = Buffer.alloc(size.readUInt32LE() + 1024);
    }
    throw new Error("The TCP table kept growing.");
  };

  const closeHandle = (handle: bigint) =>
    call("nabla-kernel32", "CloseHandle", I32, [Handle], [handle]);

  const withProcess = <A>(pid: number, use: (handle: bigint) => A): A | undefined => {
    const handle = call(
      "nabla-kernel32",
      "OpenProcess",
      Handle,
      [U32, I32, U32],
      [PROCESS_QUERY_LIMITED_INFORMATION, 0, pid],
    ) as bigint;
    // Another user's process usually cannot be opened at all: that is "not mine".
    if (handle === 0n) return undefined;
    try {
      return use(handle);
    } finally {
      closeHandle(handle);
    }
  };

  const userSid = (processHandle: bigint): Uint8Array | undefined => {
    const tokenOut = Buffer.alloc(8);
    if (
      call(
        "nabla-advapi32",
        "OpenProcessToken",
        I32,
        [Handle, U32, Out],
        [processHandle, TOKEN_QUERY, tokenOut],
      ) === 0
    ) {
      return undefined;
    }
    const token = tokenOut.readBigInt64LE();
    try {
      const needed = Buffer.alloc(4);
      call(
        "nabla-advapi32",
        "GetTokenInformation",
        I32,
        [Handle, I32, Out, U32, Out],
        [token, TOKEN_USER_CLASS, Buffer.alloc(4), 0, needed],
      );
      const length = needed.readUInt32LE();
      if (length <= TOKEN_USER_SID_OFFSET + 8 || length > 1024) return undefined;
      const info = Buffer.alloc(length);
      if (
        call(
          "nabla-advapi32",
          "GetTokenInformation",
          I32,
          [Handle, I32, Out, U32, Out],
          [token, TOKEN_USER_CLASS, info, length, needed],
        ) === 0
      ) {
        return undefined;
      }
      // A SID: revision 1, its count of sub-authorities, a 6-byte authority, 4 bytes each.
      const revision = info[TOKEN_USER_SID_OFFSET];
      const subAuthorities = info[TOKEN_USER_SID_OFFSET + 1]!;
      const sidLength = 8 + 4 * subAuthorities;
      if (revision !== 1 || subAuthorities > 15) return undefined;
      if (TOKEN_USER_SID_OFFSET + sidLength > length) return undefined;
      return Uint8Array.from(
        info.subarray(TOKEN_USER_SID_OFFSET, TOKEN_USER_SID_OFFSET + sidLength),
      );
    } finally {
      closeHandle(token);
    }
  };

  let mine: Uint8Array | undefined;
  const mySid = () => {
    mine ??= userSid(call("nabla-kernel32", "GetCurrentProcess", Handle, [], []) as bigint);
    return mine;
  };

  return {
    kind: "win32",
    connections: (family) => parseWindowsTcpTable(table(family), family),
    findOwner: (family, { ours, theirs }) =>
      findWindowsTcpOwner(table(family), family, ours, theirs),
    ownerKey: (pid) =>
      withProcess(pid, (handle) => {
        const created = Buffer.alloc(8);
        const unused = () => Buffer.alloc(8);
        return call(
          "nabla-kernel32",
          "GetProcessTimes",
          I32,
          [Handle, Out, Out, Out, Out],
          [handle, created, unused(), unused(), unused()],
        ) === 0
          ? undefined
          : `${pid}@${created.readBigUInt64LE()}`;
      }),
    ownerIsMe: (pid) => {
      const own = mySid();
      const theirs = withProcess(pid, userSid);
      return (
        own !== undefined &&
        theirs !== undefined &&
        own.length === theirs.length &&
        own.every((byte, index) => byte === theirs[index])
      );
    },
  };
};

/** Linux's tables, read by `read`, for the user `euid`; the real layer passes this process's. */
export const linuxPlatform = (
  read: (path: string) => string = (path) => NodeFS.readFileSync(path, "ascii"),
  euid: number | undefined = NodeProcess.geteuid?.(),
): NablaPeerPlatform => {
  const littleEndian = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;
  const table = (family: 4 | 6) => {
    try {
      return parseProcNetTcp(read(family === 4 ? "/proc/net/tcp" : "/proc/net/tcp6"), littleEndian);
    } catch (error) {
      // A kernel without IPv6 has no such table, so nothing listens there.
      if (family === 6 && (error as NodeJS.ErrnoException).code === "ENOENT") return [];
      throw error;
    }
  };
  return {
    kind: "linux",
    connections: table,
    findOwner: (_family, { ours, theirs }) =>
      linuxConnectionOwner([...table(4), ...table(6)], ours, theirs),
    ownerKey: (uid) => `uid:${uid}`,
    ownerIsMe: (uid) => euid !== undefined && uid === euid,
  };
};

/** Reads the kernel's TCP table through libSystem in this process, never a tool on PATH. */
const macTcpTable = (): (() => Uint8Array) => {
  const { DataType, load, open } = requireNative("ffi-rs") as typeof import("ffi-rs");
  // Not a file on disk: dyld answers this name from its shared cache.
  open({ library: "nabla-libsystem", path: "/usr/lib/libSystem.B.dylib" });
  return () => {
    for (let capacity = MAC_TABLE_BYTES; capacity <= MAC_TABLE_BYTES_MAX; capacity *= 2) {
      const buffer = Buffer.alloc(capacity);
      const size = Buffer.alloc(8);
      size.writeBigUInt64LE(BigInt(capacity));
      const code = load({
        library: "nabla-libsystem",
        funcName: "sysctlbyname",
        retType: DataType.I32,
        // name, old value, its size, and no new value (a null pointer of length 0).
        paramsType: [
          DataType.String,
          DataType.U8Array,
          DataType.U8Array,
          DataType.BigInt,
          DataType.BigInt,
        ],
        paramsValue: [MAC_TCP_TABLE, buffer, size, 0n, 0n],
      } as unknown as Parameters<typeof load>[0]) as unknown as number;
      // Any failure but a table larger than the buffer, which the kernel cuts, fails every time.
      if (code === 0) return buffer.subarray(0, Number(size.readBigUInt64LE()));
    }
    throw new Error("The TCP table could not be read.");
  };
};

/** macOS's table, read by `read`, for the user `euid` and process `pid`; the real layer's own. */
export const macPlatform = (
  read: () => Uint8Array = macTcpTable(),
  euid: number | undefined = NodeProcess.geteuid?.(),
  pid: number = NodeProcess.pid,
): NablaPeerPlatform => ({
  kind: "darwin",
  connections: () => parseMacTcpTable(read()),
  findOwner: (_family, { ours, theirs }) => {
    if (euid === undefined) return undefined;
    const rows = parseMacTcpTable(
      read(),
      (local, remote) =>
        (local === ours.port && remote === theirs.port) ||
        (local === theirs.port && remote === ours.port),
    );
    return macConnectionOwner(rows, ours, theirs, { uid: euid, pid });
  },
  ownerKey: (uid) => `uid:${uid}`,
  ownerIsMe: (uid) => euid !== undefined && uid === euid,
});

// Like Nabla's own check: every other OS has no table this reads, so nothing is sent.
const UNSUPPORTED: NablaPeerPlatform = {
  kind: "unsupported",
  connections: () => [],
  ownerKey: () => undefined,
  ownerIsMe: () => false,
};

/** The platform this OS answers with; loads its system API on first use, refusing if it cannot. */
const hostPeerPlatform = (
  platform: NodeJS.Platform,
  architecture: NodeJS.Architecture,
): (() => NablaPeerPlatform) => {
  let loaded: NablaPeerPlatform | undefined;
  return () => {
    if (loaded !== undefined) return loaded;
    try {
      loaded =
        platform === "win32"
          ? windowsPlatform(architecture)
          : platform === "linux"
            ? linuxPlatform()
            : platform === "darwin"
              ? macPlatform()
              : UNSUPPORTED;
    } catch {
      loaded = UNSUPPORTED;
    }
    return loaded;
  };
};

/**
 * The connector of every connection that carries Nabla's connection key: it connects as undici
 * does, then checks the owner of the other end before undici writes a byte of the request, and
 * refuses with `NablaPeerNotVerifiedError` when the check is not true.
 */
export class NablaLoopbackPeer extends Context.Service<
  NablaLoopbackPeer,
  {
    readonly ownedByMe: (socket: NablaPeerSocket) => boolean;
    readonly dispatcher: Undici.Dispatcher;
  }
>()("@nabla-engine/server/nabla/NablaLoopbackPeer") {}

/** The service over `platform`; the real layer passes the host's. */
export const layerWith = (platform: () => NablaPeerPlatform) =>
  Layer.effect(
    NablaLoopbackPeer,
    Effect.gen(function* () {
      const ownedByMe = makePeerCheck(platform);
      const undici = requireNative("undici") as typeof Undici;
      const connect = undici.buildConnector({});
      const dispatcher = yield* Effect.acquireRelease(
        Effect.sync(
          () =>
            new undici.Agent({
              allowH2: false,
              connect: (options, callback) =>
                connect(options, (...outcome: Parameters<Undici.buildConnector.Callback>) => {
                  if (outcome[0] !== null) return callback(outcome[0], null);
                  const socket: NodeNet.Socket = outcome[1];
                  if (ownedByMe(socket)) return callback(null, socket);
                  socket.destroy();
                  return callback(new NablaPeerNotVerifiedError(), null);
                }),
            }),
        ),
        (agent) => Effect.promise(() => agent.close()).pipe(Effect.ignore),
      );
      return NablaLoopbackPeer.of({ ownedByMe, dispatcher });
    }),
  );

export const layer = Layer.unwrap(
  Effect.gen(function* () {
    return layerWith(
      hostPeerPlatform(yield* HostProcess.Platform, yield* HostProcess.Architecture),
    );
  }),
);
