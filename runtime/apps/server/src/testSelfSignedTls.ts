// @effect-diagnostics nodeBuiltinImport:off - test-only ephemeral self-signed localhost TLS generator.
import * as NodeCrypto from "node:crypto";

function derLen(len: number): Buffer {
  if (len < 0x80) return Buffer.from([len]);
  const bytes: number[] = [];
  let n = len;
  while (n > 0) {
    bytes.unshift(n & 0xff);
    n >>= 8;
  }
  return Buffer.from([0x80 | bytes.length, ...bytes]);
}

function derTag(tag: number, body: Buffer): Buffer {
  return Buffer.concat([Buffer.from([tag]), derLen(body.length), body]);
}

const derSeq = (...parts: ReadonlyArray<Buffer>): Buffer => derTag(0x30, Buffer.concat(parts));
const derSet = (...parts: ReadonlyArray<Buffer>): Buffer => derTag(0x31, Buffer.concat(parts));
const derOid = (bytes: ReadonlyArray<number>): Buffer => derTag(0x06, Buffer.from(bytes));
const derOctet = (body: Buffer): Buffer => derTag(0x04, body);
const derBitString = (body: Buffer): Buffer =>
  derTag(0x03, Buffer.concat([Buffer.from([0x00]), body]));

/**
 * Generates an ephemeral ECDSA P-256 keypair and self-signed X.509v3 certificate
 * valid for `127.0.0.1` so TLS tests never commit static private keys into git.
 */
export function generateEphemeralLocalhostTls(commonName = "127.0.0.1"): {
  readonly key: string;
  readonly cert: string;
} {
  const { privateKey, publicKey } = NodeCrypto.generateKeyPairSync("ec", {
    namedCurve: "prime256v1",
  });
  const spki = publicKey.export({ type: "spki", format: "der" }) as Buffer;

  // 1.2.840.10045.4.3.2 (ecdsa-with-SHA256)
  const sigAlg = derSeq(derOid([0x2a, 0x86, 0x48, 0xce, 0x3d, 0x04, 0x03, 0x02]));
  // 2.5.4.3 (commonName)
  const name = derSeq(
    derSet(derSeq(derOid([0x55, 0x04, 0x03]), derTag(0x0c, Buffer.from(commonName, "utf8")))),
  );
  const validity = derSeq(
    derTag(0x17, Buffer.from("250101000000Z", "ascii")),
    derTag(0x17, Buffer.from("491231235959Z", "ascii")),
  );
  // BasicConstraints (2.5.29.19) critical CA:TRUE + SAN (2.5.29.17) IP:127.0.0.1
  const basicConstraints = derSeq(
    derOid([0x55, 0x1d, 0x13]),
    derTag(0x01, Buffer.from([0xff])),
    derOctet(derSeq(derTag(0x01, Buffer.from([0xff])))),
  );
  const san = derSeq(
    derOid([0x55, 0x1d, 0x11]),
    derOctet(derSeq(derTag(0x87, Buffer.from([127, 0, 0, 1])))),
  );
  const extensions = derTag(0xa3, derSeq(basicConstraints, san));
  const tbs = derSeq(
    derTag(0xa0, derTag(0x02, Buffer.from([0x02]))), // v3
    derTag(0x02, Buffer.from([0x01])), // serial 1
    sigAlg,
    name,
    validity,
    name,
    spki,
    extensions,
  );
  const sig = NodeCrypto.sign("sha256", tbs, privateKey);
  const certDer = derSeq(tbs, sigAlg, derBitString(sig));
  const b64 = certDer.toString("base64").replace(/.{1,64}/g, "$&\n");
  return {
    key: privateKey.export({ type: "pkcs8", format: "pem" }).toString(),
    cert: `-----BEGIN CERTIFICATE-----\n${b64}-----END CERTIFICATE-----\n`,
  };
}
