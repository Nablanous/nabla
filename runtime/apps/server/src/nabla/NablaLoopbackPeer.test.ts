import { expect, it } from "@effect/vitest";
import { describe } from "vite-plus/test";

import {
  connectionOwner,
  findWindowsTcpOwner,
  isPeerNotVerified,
  linuxPlatform,
  macPlatform,
  makePeerCheck,
  type NablaPeerPlatform,
  NablaPeerNotVerifiedError,
  type NablaTcpEnd,
  type NablaTcpRow,
  normalizeAddress,
  parseMacTcpTable,
  parseProcNetTcp,
  parseWindowsTcpTable,
} from "./NablaLoopbackPeer.ts";

// A fake `GetExtendedTcpTable` answer: the count, then rows as Windows lays them out.
const windowsTable = (
  family: 4 | 6,
  rows: ReadonlyArray<{
    readonly local: readonly [ReadonlyArray<number>, number];
    readonly remote: readonly [ReadonlyArray<number>, number];
    readonly state: number;
    readonly pid: number;
  }>,
) => {
  const rowSize = family === 4 ? 24 : 56;
  const bytes = new Uint8Array(4 + rows.length * rowSize);
  const view = new DataView(bytes.buffer);
  view.setUint32(0, rows.length, true);
  rows.forEach((row, index) => {
    const offset = 4 + index * rowSize;
    if (family === 4) {
      view.setUint32(offset, row.state, true);
      bytes.set(row.local[0], offset + 4);
      view.setUint16(offset + 8, row.local[1], false);
      bytes.set(row.remote[0], offset + 12);
      view.setUint16(offset + 16, row.remote[1], false);
      view.setUint32(offset + 20, row.pid, true);
    } else {
      bytes.set(row.local[0], offset);
      view.setUint16(offset + 20, row.local[1], false);
      bytes.set(row.remote[0], offset + 24);
      view.setUint16(offset + 44, row.remote[1], false);
      view.setUint32(offset + 48, row.state, true);
      view.setUint32(offset + 52, row.pid, true);
    }
  });
  return bytes;
};

const LOOPBACK_4 = [127, 0, 0, 1];
const LOOPBACK_6 = [...Array.from({ length: 15 }, () => 0), 1];
const ESTABLISHED = 5;
const LISTEN = 2;

const ours = { address: "127.0.0.1", port: 50_000 };
const nabla = { address: "127.0.0.1", port: 8100 };

/** A fake table holding `rows`, and owners `mine` is true for. */
const fakePlatform = (
  rows: ReadonlyArray<NablaTcpRow>,
  mine: ReadonlySet<number>,
  starts: Map<number, number> = new Map(),
) => {
  const asked: Array<number> = [];
  const platform: NablaPeerPlatform = {
    kind: "win32",
    connections: () => rows,
    ownerKey: (pid) => `${pid}@${starts.get(pid) ?? 1}`,
    ownerIsMe: (pid) => (asked.push(pid), mine.has(pid)),
  };
  return { platform, asked };
};

const established = (owner: number, local = nabla, remote = ours): NablaTcpRow => ({
  local,
  remote,
  established: true,
  owner,
});

/** A `/proc/net/tcp` table holding `rows`, each from its local address on. */
const procTable = (rows: ReadonlyArray<string>) =>
  [
    "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode",
    ...rows.map((row, index) => `${String(index).padStart(4)}: ${row} 1 0 20 4 30 10 -1`),
    "",
  ].join("\n");
const listenRow = (address: string, uid: number) =>
  `${address}:1FA4 ${"0".repeat(address.length)}:0000 0A 0:0 0:0 0 ${uid} 0 51000`;
const servedRow = (uid: number, inode: number) =>
  `0100007F:1FA4 0100007F:C350 01 0:0 0:0 0 ${uid} 0 ${inode}`;
const served = (owner: number, inode: number) => ({
  local: nabla,
  established: true,
  listening: false,
  owner,
  inode,
});

// A fake `net.inet.tcp.pcblist_n` answer. Each field sits where xnu's structures put it, so the
// offsets here are written out, not taken from the module under test.
interface MacSocket {
  readonly local: NablaTcpEnd;
  readonly remote: NablaTcpEnd;
  readonly state: number;
  readonly uid: number;
  readonly pid: number;
  readonly handle: bigint;
  readonly vflag?: number;
}
const MAC_LISTEN = 1;
const MAC_SYN_SENT = 2;
const MAC_SYN_RECEIVED = 3;
const MAC_ESTABLISHED = 4;
const MAC_ME = 501;
const MAC_STRANGER = 502;
const ENGINE_PID = 4100;

const macEdge = (count: number) => {
  const bytes = new Uint8Array(24);
  const view = new DataView(bytes.buffer);
  view.setUint32(0, 24, true);
  view.setUint32(4, count, true);
  view.setBigUint64(8, 7n, true);
  return bytes;
};
const macChunk = (
  size: number,
  kind: number,
  write: (view: DataView, bytes: Uint8Array) => void,
) => {
  const bytes = new Uint8Array(Math.ceil(size / 8) * 8);
  const view = new DataView(bytes.buffer);
  view.setUint32(0, size, true);
  view.setUint32(4, kind, true);
  write(view, bytes);
  return bytes;
};
const macAddress = (text: string): ReadonlyArray<number> =>
  text === "::1"
    ? LOOPBACK_6
    : text.startsWith("::ffff:")
      ? [
          ...Array.from({ length: 10 }, () => 0),
          0xff,
          0xff,
          ...text.slice(7).split(".").map(Number),
        ]
      : [...Array.from({ length: 12 }, () => 0), ...text.split(".").map(Number)];
/** `xinpcb_n`, `xsocket_n`, the two `xsockbuf_n`, `xsockstat_n`, `xtcpcb_n` of one socket. */
const macSocket = (socket: MacSocket) => [
  macChunk(104, 0x010, (view, bytes) => {
    view.setUint16(16, socket.remote.port, false);
    view.setUint16(18, socket.local.port, false);
    bytes[44] = socket.vflag ?? (socket.local.address.includes(":") ? 0x2 : 0x1);
    bytes.set(macAddress(socket.remote.address), 48);
    bytes.set(macAddress(socket.local.address), 64);
  }),
  macChunk(104, 0x001, (view) => {
    view.setBigUint64(8, socket.handle, true);
    view.setInt32(36, 6, true);
    view.setInt32(40, 2, true);
    view.setUint32(64, socket.uid, true);
    view.setInt32(68, socket.pid, true);
  }),
  macChunk(32, 0x002, () => {}),
  macChunk(32, 0x004, () => {}),
  macChunk(136, 0x008, () => {}),
  macChunk(204, 0x020, (view) => view.setInt32(36, socket.state, true)),
];
const joined = (parts: ReadonlyArray<Uint8Array>) => new Uint8Array(Buffer.concat(parts));
const macTable = (sockets: ReadonlyArray<MacSocket>) =>
  joined([macEdge(sockets.length), ...sockets.flatMap(macSocket), macEdge(sockets.length)]);

/** The engine's own end of its connection to Nabla, and Nabla's end of it. */
const macMine = (changes: Partial<MacSocket> = {}): MacSocket => ({
  local: ours,
  remote: nabla,
  state: MAC_ESTABLISHED,
  uid: MAC_ME,
  pid: ENGINE_PID,
  handle: 0xdeadbeefn,
  ...changes,
});
const macServed = (changes: Partial<MacSocket> = {}): MacSocket =>
  macMine({ local: nabla, remote: ours, pid: 4242, ...changes });
const macListener = macMine({
  local: nabla,
  remote: { address: "0.0.0.0", port: 0 },
  state: MAC_LISTEN,
  pid: 4242,
});

describe("Nabla's loopback peer check", () => {
  it("reads the Windows TCP tables the way GetExtendedTcpTable lays them out", () => {
    const v4 = parseWindowsTcpTable(
      windowsTable(4, [
        { local: [LOOPBACK_4, 8100], remote: [[0, 0, 0, 0], 0], state: LISTEN, pid: 900 },
        { local: [LOOPBACK_4, 8100], remote: [LOOPBACK_4, 50_000], state: ESTABLISHED, pid: 4242 },
        { local: [LOOPBACK_4, 50_000], remote: [LOOPBACK_4, 8100], state: ESTABLISHED, pid: 17 },
      ]),
      4,
    );
    expect(v4[1]).toEqual({
      local: { address: "127.0.0.1", port: 8100 },
      remote: { address: "127.0.0.1", port: 50_000 },
      established: true,
      owner: 4242,
    });
    // The server end of our connection, never the listener or our own end.
    expect(connectionOwner(v4, ours, nabla)).toBe(4242);
    expect(connectionOwner(v4, { ...ours, port: 50_001 }, nabla)).toBeUndefined();
    const v4Bytes = windowsTable(4, [
      { local: [LOOPBACK_4, 8100], remote: [[0, 0, 0, 0], 0], state: LISTEN, pid: 900 },
      { local: [LOOPBACK_4, 8100], remote: [LOOPBACK_4, 50_000], state: ESTABLISHED, pid: 4242 },
      { local: [LOOPBACK_4, 50_000], remote: [LOOPBACK_4, 8100], state: ESTABLISHED, pid: 17 },
    ]);
    expect(findWindowsTcpOwner(v4Bytes, 4, ours, nabla)).toBe(4242);
    expect(findWindowsTcpOwner(v4Bytes, 4, { ...ours, port: 50_001 }, nabla)).toBeUndefined();

    const mapped = [...Array.from({ length: 10 }, () => 0), 0xff, 0xff, ...LOOPBACK_4];
    const v6Bytes = windowsTable(6, [
      { local: [LOOPBACK_6, 8100], remote: [LOOPBACK_6, 50_002], state: ESTABLISHED, pid: 77 },
      { local: [mapped, 8100], remote: [mapped, 50_003], state: ESTABLISHED, pid: 78 },
    ]);
    const v6 = parseWindowsTcpTable(v6Bytes, 6);
    expect(v6.map((row) => [row.local.address, row.remote.port, row.owner])).toEqual([
      ["::1", 50_002, 77],
      ["127.0.0.1", 50_003, 78],
    ]);
    expect(
      findWindowsTcpOwner(
        v6Bytes,
        6,
        { address: "::1", port: 50_002 },
        { address: "::1", port: 8100 },
      ),
    ).toBe(77);
    expect(findWindowsTcpOwner(v6Bytes, 6, { address: "127.0.0.1", port: 50_003 }, nabla)).toBe(78);
    expect(() => parseWindowsTcpTable(new Uint8Array([3, 0, 0, 0]), 4)).toThrow();
    expect(() => findWindowsTcpOwner(new Uint8Array([3, 0, 0, 0]), 4, ours, nabla)).toThrow();
  });

  it("reads /proc/net/tcp and tcp6 in the machine's byte order", () => {
    const v4 = parseProcNetTcp(
      procTable([
        "0100007F:1FA4 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 51000",
        "0100007F:1FA4 0100007F:C350 01 00000000:00000000 00:00000000 00000000  1000        0 51001",
        "0100007F:1FA4 0100007F:C351 01 00000000:00000000 00:00000000 00000000     0        0 0",
      ]),
      true,
    );
    expect(v4).toEqual([
      {
        local: nabla,
        remote: { address: "0.0.0.0", port: 0 },
        established: false,
        listening: true,
        owner: 1000,
        inode: 51_000,
      },
      { ...served(1000, 51_001), remote: ours },
      { ...served(0, 0), remote: { ...ours, port: 50_001 } },
    ]);

    const v6 = parseProcNetTcp(
      procTable([
        "00000000000000000000000001000000:1FA4 00000000000000000000000001000000:C352 01 0:0 0:0 0 1000 0 7",
        "0000000000000000FFFF00000100007F:1FA4 0000000000000000FFFF00000100007F:C353 01 0:0 0:0 0 1001 0 8",
      ]),
      true,
    );
    expect(v6.map((row) => [row.local.address, row.remote.port, row.owner])).toEqual([
      ["::1", 50_002, 1000],
      ["127.0.0.1", 50_003, 1001],
    ]);
    // A row it cannot read could be another user's listener.
    expect(() => parseProcNetTcp(procTable(["not-an-address"]), true)).toThrow();
    expect(() =>
      parseProcNetTcp(procTable(["zz:1FA4 0100007F:C350 01 0:0 0:0 0 1000 0 7"]), true),
    ).toThrow();
    expect(() => parseProcNetTcp("", true)).toThrow();
  });

  it("reads a Linux connection's owner from the port's listeners", () => {
    const me = 1000;
    const other = 1001;
    const socket = {
      localAddress: "127.0.0.1",
      localPort: 50_000,
      remoteAddress: "127.0.0.1",
      remotePort: 8100,
    };
    const passes = (
      v4: ReadonlyArray<string>,
      v6: ReadonlyArray<string> | "missing" | "unreadable" = [],
      user = me,
    ) =>
      makePeerCheck(() =>
        linuxPlatform((path) => {
          if (path === "/proc/net/tcp") return procTable(v4);
          if (typeof v6 !== "string") return procTable(v6);
          throw Object.assign(new Error(v6), { code: v6 === "missing" ? "ENOENT" : "EACCES" });
        }, user),
      )(socket);

    const mine = listenRow("0100007F", me);
    const waiting = servedRow(0, 0);
    // The server has not accepted the connection yet, then it has.
    expect(passes([mine, waiting])).toBe(true);
    expect(passes([mine, servedRow(me, 51_001)])).toBe(true);
    expect(passes([listenRow("00000000", me), waiting])).toBe(true);
    expect(passes([waiting], [listenRow("0".repeat(32), me)])).toBe(true);
    expect(passes([mine, waiting], "missing")).toBe(true);

    // Another user listens there, alone or beside this user's server, or accepted the connection.
    expect(passes([listenRow("0100007F", other), waiting])).toBe(false);
    expect(passes([mine, waiting], [listenRow("0".repeat(32), other)])).toBe(false);
    expect(passes([mine, servedRow(other, 51_001)])).toBe(false);
    expect(passes([mine, servedRow(0, 51_001)])).toBe(false);
    // Root does not pass because an unaccepted connection reads as uid 0.
    expect(passes([listenRow("0100007F", other), waiting], [], 0)).toBe(false);
    expect(passes([listenRow("0100007F", 0), waiting], [], 0)).toBe(true);

    // Nothing listens on the asked address, the connection is not there, or a table is unreadable.
    expect(passes([waiting])).toBe(false);
    expect(passes([listenRow("0200007F", me), waiting])).toBe(false);
    expect(passes([mine])).toBe(false);
    expect(passes([mine, waiting], "unreadable")).toBe(false);
  });

  describe("on macOS", () => {
    const socket = {
      localAddress: ours.address,
      localPort: ours.port,
      remoteAddress: nabla.address,
      remotePort: nabla.port,
    };
    const passes = (table: Uint8Array, euid: number | undefined = MAC_ME, asked = socket) =>
      makePeerCheck(() => macPlatform(() => table, euid, ENGINE_PID))(asked);

    it("reads the kernel's table the way pcblist_n lays it out", () => {
      const rows = parseMacTcpTable(
        macTable([
          macListener,
          macServed({ uid: MAC_STRANGER }),
          macMine({
            local: { address: "::1", port: 6000 },
            remote: { address: "::1", port: 6001 },
            handle: 0n,
          }),
        ]),
      );
      expect(rows).toEqual([
        {
          local: nabla,
          remote: { address: "0.0.0.0", port: 0 },
          established: false,
          state: MAC_LISTEN,
          owner: MAC_ME,
          pid: 4242,
          kernel: true,
        },
        {
          local: nabla,
          remote: ours,
          established: true,
          state: MAC_ESTABLISHED,
          owner: MAC_STRANGER,
          pid: 4242,
          kernel: true,
        },
        {
          local: { address: "::1", port: 6000 },
          remote: { address: "::1", port: 6001 },
          established: true,
          state: MAC_ESTABLISHED,
          owner: MAC_ME,
          pid: ENGINE_PID,
          kernel: false,
        },
      ]);
    });

    it("passes this user's listener before and after it accepts, and no other user's", () => {
      expect(passes(macTable([macListener, macMine(), macServed()]))).toBe(true);
      expect(
        passes(macTable([macListener, macMine(), macServed({ state: MAC_SYN_RECEIVED })])),
      ).toBe(true);
      expect(passes(macTable([macListener, macMine(), macServed({ uid: MAC_STRANGER })]))).toBe(
        false,
      );
      expect(passes(macTable([macListener, macMine(), macServed({ uid: 0 })]))).toBe(false);
      // Two rows that disagree are no answer, whichever comes first.
      const disagreeing = [macServed(), macServed({ uid: MAC_STRANGER })];
      expect(passes(macTable([macMine(), ...disagreeing]))).toBe(false);
      expect(passes(macTable([macMine(), ...disagreeing.toReversed()]))).toBe(false);
      for (const state of [0, MAC_LISTEN, MAC_SYN_SENT, 5, 6, 10]) {
        expect(passes(macTable([macListener, macMine(), macServed({ state })]))).toBe(false);
      }
    });

    it("needs both ends of this very connection in the table", () => {
      expect(passes(macTable([macListener, macMine()]))).toBe(false);
      expect(passes(macTable([macListener, macServed()]))).toBe(false);
      const other = { ...ours, port: ours.port + 1 };
      expect(
        passes(macTable([macMine(), macServed({ remote: other }), macMine({ local: other })])),
      ).toBe(false);
      // A connection to itself has no listener.
      expect(
        passes(macTable([macMine({ remote: ours })]), MAC_ME, {
          ...socket,
          remotePort: ours.port,
        }),
      ).toBe(false);
      expect(passes(macTable([macMine(), macServed()]), undefined)).toBe(true);
    });

    it("refuses a table whose own-end row does not say what this process knows", () => {
      for (const wrong of [
        macMine({ uid: MAC_STRANGER }),
        macMine({ pid: ENGINE_PID + 1 }),
        macMine({ handle: 0n }),
        macMine({ state: MAC_SYN_SENT }),
      ]) {
        expect(passes(macTable([macListener, wrong, macServed()]))).toBe(false);
      }
      // For root a field that moved reads as its own uid 0: the process id tells it apart.
      const root = (mine: Partial<MacSocket>, served: Partial<MacSocket>) =>
        passes(macTable([macMine({ uid: 0, ...mine }), macServed({ uid: 0, ...served })]), 0);
      expect(root({}, {})).toBe(true);
      expect(root({ pid: 0 }, {})).toBe(false);
      // A user-space flow's row carries no uid.
      expect(root({}, { handle: 0n })).toBe(false);
    });

    it("reads IPv6 and mapped addresses as the same connection", () => {
      const [a, b] = [
        { address: "::1", port: ours.port },
        { address: "::1", port: nabla.port },
      ];
      expect(
        passes(
          macTable([macMine({ local: a, remote: b }), macServed({ local: b, remote: a })]),
          MAC_ME,
          { ...socket, localAddress: "::1", remoteAddress: "::1" },
        ),
      ).toBe(true);
      const mapped = (end: NablaTcpEnd) => ({ ...end, address: `::ffff:${end.address}` });
      expect(
        passes(
          macTable([
            macMine({ local: mapped(ours), remote: mapped(nabla) }),
            macServed({ local: mapped(nabla), remote: mapped(ours) }),
          ]),
        ),
      ).toBe(true);
    });

    it("refuses a table it cannot read to the end", () => {
      const good = macTable([macListener, macMine(), macServed()]);
      const parts = [macMine(), macServed()].flatMap(macSocket);
      const around = (chunks: ReadonlyArray<Uint8Array>) =>
        joined([macEdge(2), ...chunks, macEdge(2)]);
      const lying = (size: number) => macChunk(104, 0x010, (view) => view.setUint32(0, size, true));
      const broken = {
        empty: new Uint8Array(),
        "head only": macEdge(0),
        "no tail": good.subarray(0, -24),
        "half a tail": good.subarray(0, -12),
        "more after the tail": joined([good, macEdge(1)]),
        "cut in a chunk": good.subarray(0, -100),
        "a wrong head": joined([Uint8Array.of(32, 0, 0, 0), good.subarray(4)]),
        "a chunk longer than the table": around([lying(1 << 20), ...parts.slice(1)]),
        "a chunk of no length": around([lying(0), ...parts]),
        "a socket without its address": around(parts.slice(1)),
        "a state without its socket": around([parts[0]!, ...parts.slice(2)]),
        "an address without its state": around(parts.slice(0, -1)),
      };
      for (const [name, table] of Object.entries(broken)) {
        expect(passes(table), name).toBe(false);
      }
      expect(
        makePeerCheck(() =>
          macPlatform(
            () => {
              throw new Error("sysctlbyname");
            },
            MAC_ME,
            ENGINE_PID,
          ),
        )(socket),
      ).toBe(false);
      expect(passes(good)).toBe(true);
    });

    it("skips a kind of chunk it does not know, and a structure that grew at its end", () => {
      const grown = [macMine(), macServed()].flatMap((entry) => {
        const [address, ...rest] = macSocket(entry);
        const longer = joined([address!, new Uint8Array(16)]);
        new DataView(longer.buffer).setUint32(0, longer.length, true);
        return [longer, ...rest.slice(0, -1), macChunk(40, 0x400, () => {}), rest.at(-1)!];
      });
      expect(passes(joined([macEdge(2), ...grown, macEdge(2)]))).toBe(true);
    });
  });

  it("writes every address one way", () => {
    expect(normalizeAddress("::ffff:127.0.0.1")).toBe("127.0.0.1");
    expect(normalizeAddress("0:0:0:0:0:0:0:1")).toBe("::1");
    expect(normalizeAddress("::1%lo")).toBe("::1");
    expect(normalizeAddress("::FFFF:7F00:1")).toBe("127.0.0.1");
  });

  it("passes only a connection whose server end this user's process holds", () => {
    const { platform } = fakePlatform(
      [established(4242), established(5150, nabla, { ...ours, port: 50_001 })],
      new Set([4242]),
    );
    const check = makePeerCheck(() => platform);
    const socket = {
      localAddress: "127.0.0.1",
      localPort: 50_000,
      remoteAddress: "127.0.0.1",
      remotePort: 8100,
    };
    expect(check(socket)).toBe(true);
    // IPv4 as a dual-stack socket reports it.
    expect(
      check({ ...socket, localAddress: "::ffff:127.0.0.1", remoteAddress: "::ffff:127.0.0.1" }),
    ).toBe(true);
    // Another user's process took the port, or the table has no row for the connection.
    expect(check({ ...socket, localPort: 50_001 })).toBe(false);
    expect(check({ ...socket, localPort: 50_002 })).toBe(false);
    expect(check({ ...socket, remoteAddress: undefined })).toBe(false);
  });

  it("fails closed wherever it cannot tell, and on an OS it has no table for", () => {
    const rows = [established(4242)];
    const socket = {
      localAddress: "127.0.0.1",
      localPort: 50_000,
      remoteAddress: "127.0.0.1",
      remotePort: 8100,
    };
    const unreadable: NablaPeerPlatform = {
      ...fakePlatform(rows, new Set([4242])).platform,
      connections: () => {
        throw new Error("GetExtendedTcpTable: 87");
      },
    };
    const unopenable: NablaPeerPlatform = {
      ...fakePlatform(rows, new Set([4242])).platform,
      ownerKey: () => undefined,
    };
    const tokenFails: NablaPeerPlatform = {
      ...fakePlatform(rows, new Set()).platform,
      ownerIsMe: () => {
        throw new Error("OpenProcessToken");
      },
    };
    // An OS without a table it reads is refused by design, as Nabla's own check refuses it.
    const anotherOs: NablaPeerPlatform = {
      ...fakePlatform(rows, new Set([4242])).platform,
      kind: "unsupported",
    };
    for (const platform of [unreadable, unopenable, tokenFails, anotherOs]) {
      expect(makePeerCheck(() => platform)(socket)).toBe(false);
    }
    expect(
      makePeerCheck(() => {
        throw new Error("ffi-rs did not load");
      })(socket),
    ).toBe(false);
  });

  it("asks the process token once per listener start", () => {
    const starts = new Map([[4242, 1]]);
    const { platform, asked } = fakePlatform([established(4242)], new Set([4242]), starts);
    const check = makePeerCheck(() => platform);
    const socket = {
      localAddress: "127.0.0.1",
      localPort: 50_000,
      remoteAddress: "127.0.0.1",
      remotePort: 8100,
    };
    expect([check(socket), check(socket)]).toEqual([true, true]);
    expect(asked).toEqual([4242]);
    // The process id came back on a new start: its owner is asked again.
    starts.set(4242, 2);
    expect(check(socket)).toBe(true);
    expect(asked).toEqual([4242, 4242]);
  });

  it("tells its refusal apart under fetch's wrapping", () => {
    expect(
      isPeerNotVerified(new TypeError("fetch failed", { cause: new NablaPeerNotVerifiedError() })),
    ).toBe(true);
    expect(
      isPeerNotVerified(new TypeError("fetch failed", { cause: new Error("ECONNREFUSED") })),
    ).toBe(false);
    expect(isPeerNotVerified(undefined)).toBe(false);
  });
});
