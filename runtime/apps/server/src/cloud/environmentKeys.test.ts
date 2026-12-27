// @effect-diagnostics-next-line nodeBuiltinImport:off
import * as NodeCrypto from "node:crypto";
import * as EffectNodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as PlatformError from "effect/PlatformError";

import * as ServerSecretStore from "../auth/ServerSecretStore.ts";
import * as ServerConfig from "../config.ts";
import {
  EnvironmentSigningKey,
  getOrCreateEnvironmentKeyPairFromSecretStore,
  layer,
} from "./environmentKeys.ts";

const layerServerSecretStore = () =>
  ServerSecretStore.layer.pipe(
    Layer.provide(
      ServerConfig.layerTest(process.cwd(), { prefix: "nabla-engine-environment-keys-test-" }),
    ),
  );

const unusedSecretStoreOperation = () => Effect.die("unused secret-store operation");

it.layer(Layer.mergeAll(NodeServices.layer, EffectNodeCrypto.layer))(
  "getOrCreateEnvironmentKeyPairFromSecretStore",
  (it) => {
    it.effect("persists one atomic keypair secret and reuses it", () =>
      Effect.gen(function* () {
        const secretStore = yield* ServerSecretStore.ServerSecretStore;

        const first = yield* getOrCreateEnvironmentKeyPairFromSecretStore(secretStore);
        const second = yield* getOrCreateEnvironmentKeyPairFromSecretStore(secretStore);

        assert.deepEqual(second, first);
        assert.isTrue(Option.isSome(yield* secretStore.get("cloud-link-ed25519-key-pair")));
        assert.isTrue(Option.isNone(yield* secretStore.get("cloud-link-ed25519-private-key")));
        assert.isTrue(Option.isNone(yield* secretStore.get("cloud-link-ed25519-public-key")));

        // Raw public key and raw Ed25519 signing verify cleanly via node:crypto and remain stable across reloads.
        const signingKey1 = yield* EnvironmentSigningKey.pipe(Effect.provide(layer));
        const signingKey2 = yield* EnvironmentSigningKey.pipe(Effect.provide(layer));
        const rawPub1 = yield* signingKey1.getRawPublicKeyBase64Url();
        const rawPub2 = yield* signingKey2.getRawPublicKeyBase64Url();
        assert.strictEqual(rawPub1, rawPub2);
        assert.isTrue(/^[A-Za-z0-9_-]{43}$/u.test(rawPub1));
        assert.strictEqual(Buffer.from(rawPub1, "base64url").byteLength, 32);

        const payload = Buffer.from("nabla-direct-v1|env-test|challenge_12345678", "utf8");
        const sigBytes = yield* signingKey1.signRaw(payload);
        assert.strictEqual(sigBytes.byteLength, 64);
        const pubKeyObj = NodeCrypto.createPublicKey({
          key: { kty: "OKP", crv: "Ed25519", x: rawPub1 },
          format: "jwk",
        });
        assert.isTrue(NodeCrypto.verify(null, payload, pubKeyObj, Buffer.from(sigBytes)));
      }).pipe(Effect.provide(layerServerSecretStore())),
    );

    it.effect("migrates a legacy keypair into the atomic secret", () =>
      Effect.gen(function* () {
        const secretStore = yield* ServerSecretStore.ServerSecretStore;
        yield* secretStore.set(
          "cloud-link-ed25519-private-key",
          new TextEncoder().encode("private"),
        );
        yield* secretStore.set("cloud-link-ed25519-public-key", new TextEncoder().encode("public"));

        assert.deepEqual(yield* getOrCreateEnvironmentKeyPairFromSecretStore(secretStore), {
          privateKey: "private",
          publicKey: "public",
        });
        assert.isTrue(Option.isSome(yield* secretStore.get("cloud-link-ed25519-key-pair")));

        // Unparseable key material must fail signing, not the layer every server starts.
        const signingKey = yield* EnvironmentSigningKey.pipe(Effect.provide(layer));
        assert.strictEqual(signingKey.publicKey, "public");
        const error = yield* Effect.flip(signingKey.sign({ typ: "test+jwt", payload: {} }));
        assert.strictEqual(error._tag, "RelayJwtError");
        const rawPubErr = yield* Effect.flip(signingKey.getRawPublicKeyBase64Url());
        assert.strictEqual(rawPubErr._tag, "RelayJwtError");
        const signRawErr = yield* Effect.flip(
          signingKey.signRaw(new TextEncoder().encode("payload")),
        );
        assert.strictEqual(signRawErr._tag, "RelayJwtError");
      }).pipe(Effect.provide(layerServerSecretStore())),
    );

    it.effect("uses the persisted keypair when a concurrent creator wins", () =>
      Effect.gen(function* () {
        const winner = new TextEncoder().encode(
          '{"privateKey":"winner-private","publicKey":"winner-public"}',
        );
        let createAttempted = false;
        const secretStore = {
          get: (name) =>
            Effect.sync(() =>
              name === "cloud-link-ed25519-key-pair" && createAttempted
                ? Option.some(winner)
                : Option.none(),
            ),
          set: unusedSecretStoreOperation,
          create: () =>
            Effect.sync(() => {
              createAttempted = true;
            }).pipe(
              Effect.flatMap(() =>
                Effect.fail(
                  new ServerSecretStore.SecretStorePersistError({
                    resource: "environment signing key pair",
                    cause: PlatformError.systemError({
                      _tag: "AlreadyExists",
                      module: "FileSystem",
                      method: "open",
                      pathOrDescriptor: "cloud-link-ed25519-key-pair.bin",
                    }),
                  }),
                ),
              ),
            ),
          getOrCreateRandom: unusedSecretStoreOperation,
          remove: unusedSecretStoreOperation,
        } satisfies ServerSecretStore.ServerSecretStore["Service"];

        assert.deepEqual(yield* getOrCreateEnvironmentKeyPairFromSecretStore(secretStore), {
          privateKey: "winner-private",
          publicKey: "winner-public",
        });
      }),
    );
  },
);
