import { EnvironmentId } from "@nabla-engine/contracts";
import { afterEach, expect, it, vi } from "vite-plus/test";

import { AWAY_PREFIX } from "./builder/buildItem";
import { composerMessageId } from "./composerMessageId";
import { setNablaHost } from "./native/host";

const HERE = EnvironmentId.make("this-computer");
const THERE = EnvironmentId.make("another-computer");
const LAPTOP = { environmentId: THERE, name: "Laptop" };
vi.mock("../state/environments", () => ({ readPrimaryEnvironmentId: () => "this-computer" }));

afterEach(() => setNablaHost(null));

it("says which messages were written where the chat's cards can't be pressed", () => {
  const away = (environmentId: EnvironmentId) =>
    composerMessageId(environmentId).startsWith(AWAY_PREFIX);
  setNablaHost({ builder: {} } as never);
  expect([HERE, THERE].map(away)).toEqual([false, true]);
  setNablaHost({ builder: null } as never);
  expect([HERE, THERE].map(away)).toEqual([true, true]);
  // Nabla can ask the other computer, unless that one isn't listed or this host is older.
  const listed = (computers: ReadonlyArray<object>, builderFor?: unknown) =>
    setNablaHost({
      builder: {},
      computers: { current: () => computers, subscribe: () => () => {} },
      builderFor,
    } as never);
  listed([LAPTOP], (id: EnvironmentId) => (id === THERE ? {} : null));
  expect([HERE, THERE].map(away)).toEqual([false, false]);
  listed([], () => ({}));
  expect([HERE, THERE].map(away)).toEqual([false, true]);
  listed([LAPTOP], () => null);
  expect([HERE, THERE].map(away)).toEqual([false, true]);
  listed([LAPTOP]);
  expect([HERE, THERE].map(away)).toEqual([false, true]);
  // The engine's own page, outside Nabla.
  setNablaHost(null);
  expect([HERE, THERE].map(away)).toEqual([true, true]);
  expect(composerMessageId(HERE)).not.toBe(composerMessageId(HERE));
});
