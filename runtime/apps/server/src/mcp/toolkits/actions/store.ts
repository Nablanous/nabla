import { type ThreadId, type ProjectId } from "@nabla-engine/contracts";
import { writeFileStringAtomically } from "@nabla-engine/shared/atomicWrite";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as S from "effect/Schema";
import * as Semaphore from "effect/Semaphore";
import { ServerConfig } from "../../../config.ts";
import { encode, invalid, unavailable } from "./github.ts";

const State = S.Struct({
  links: S.Array(S.Struct({ scope: S.String, key: S.String, title: S.String })),
  entries: S.Array(S.Struct({ key: S.String, value: S.Json })),
  starts: S.Array(S.Struct({ key: S.String, workflow: S.String, runId: S.String })),
});
type State = typeof State.Type;
const decode = S.decodeEffect(S.fromJsonString(S.Record(S.String, State)));

const make = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const { stateDir } = yield* ServerConfig;
  const filePath = path.join(stateDir, "mcp-thread-actions.json");
  const lock = yield* Semaphore.make(1);
  const load = Effect.gen(function* () {
    if (!(yield* fs.exists(filePath))) return {};
    return yield* decode(yield* fs.readFileString(filePath));
  }).pipe(Effect.mapError(unavailable));
  // 파일명은 고정하고 스레드 키는 문서 안에서만 쓴다. 읽기와 변경을 같은 잠금으로 묶는다.
  const transaction = Effect.fn("ActionStore.transaction")(function* <A, E, R>(
    thread: { readonly id: ThreadId; readonly projectId: ProjectId },
    f: (state: State) => Effect.Effect<{ state?: State; result: A }, E, R>,
  ) {
    const all: Readonly<Record<string, State>> = yield* load;
    const key = yield* encode([thread.projectId, thread.id]);
    const { state, result } = yield* f(all[key] ?? { links: [], entries: [], starts: [] });
    if (state !== undefined) {
      const contents = yield* encode({ ...all, [key]: state });
      if (contents.length > 4_000_000) return yield* invalid("The thread action store is full.");
      yield* writeFileStringAtomically({ filePath, contents }).pipe(
        Effect.provideService(FileSystem.FileSystem, fs),
        Effect.provideService(Path.Path, path),
        Effect.mapError(unavailable),
      );
    }
    return result;
  }, lock.withPermits(1));
  return { transaction };
});
export class ActionStore extends Context.Service<ActionStore, Effect.Success<typeof make>>()(
  "@nabla-engine/server/mcp/toolkits/actions/store/ActionStore",
) {}
export const layer = Layer.effect(ActionStore, make);
