import * as Clock from "effect/Clock";
import * as Effect from "effect/Effect";

import { pickByName } from "../nameFit.ts";
import type { WindowHand } from "./windowHand.ts";
import type { WindowInput } from "./windowInput.ts";
import { isMenu, notInMenu, problemOf, PROBLEMS } from "./windowProblems.ts";
import {
  closeOpen,
  isInOpenMenu,
  isPlaced,
  type MenuEntry,
  menuItemsIn,
  menuPress,
  type WindowKind,
} from "./windowSteps.ts";
import type { NumberedRow } from "./windowUpdate.ts";

interface MenuWindow {
  readonly id: number;
  readonly pid: number;
  readonly kind: WindowKind;
  readonly rows: ReadonlyArray<NumberedRow>;
}

export interface WindowMenusOptions<View extends MenuWindow, InputError, LookError> {
  readonly hand: WindowHand;
  readonly input: Pick<WindowInput<InputError>, "runOne">;
  /** Reads what a window shows now, and says whether it is still there. */
  readonly look: (view: View) => Effect.Effect<boolean, LookError>;
}

/** How long an app may take to show a menu, which many fill only then. */
const OPEN_WAIT_MS = 1_200;
const POLL_MS = 60;

/** Goes through the menus of a window, one inside the other, to the entry at the end of a path. */
export const makeWindowMenus = <View extends MenuWindow, InputError, LookError>({
  hand,
  input,
  look,
}: WindowMenusOptions<View, InputError, LookError>) => {
  /**
   * Runs a command of the menu bar that Windows draws, which needs no menu to open. Undefined for a
   * window without such a bar.
   */
  const inBar = Effect.fn("WindowMenus.inBar")(function* (
    view: View,
    path: ReadonlyArray<MenuEntry>,
  ) {
    const names = path.map(({ name }) => name);
    const at: Array<number> = [];
    for (;;) {
      const menu = yield* hand.use(view, { hand: "menu", args: { at } });
      if (!menu.ok) {
        const { code = "nothing" } = menu;
        return code === "nothing" && at.length === 0 ? undefined : { problem: problemOf(code, "") };
      }
      const items = (menu.names ?? []).map((text, place) => ({ text, place }));
      // The lines between them have no name.
      const told = items.flatMap(({ text }) => (text === "" ? [] : [text]));
      const name = names[at.length];
      if (name === undefined) return { problem: isMenu(names, told) };
      const item = pickByName(items, name, ({ text }) => text, "command");
      if (item === undefined) return { problem: notInMenu(name, told) };
      at.push(item.place);
      if (at.length < path.length) continue;
      const { ok, code = "nothing" } = yield* hand.use(view, { hand: "command", args: { at } });
      if (ok) return { problem: undefined };
      // It has no command when it opens one more menu, whose names come next.
      if (code !== "nothing") return { problem: problemOf(code, "") };
    }
  });

  /** Opens one menu after the other as a person does. Says what is in the way. */
  const inWindow = Effect.fn("WindowMenus.inWindow")(function* (
    view: View,
    path: ReadonlyArray<MenuEntry>,
  ) {
    let above: NumberedRow | undefined;
    /** Leaves no menu open, which would stay in front of the person's windows. */
    const stop = (problem: string) =>
      input.runOne(view, closeOpen(view)).pipe(Effect.as<string>(problem));

    for (const [level, entry] of path.entries()) {
      const items = menuItemsIn(view.rows, above?.ref);
      const item =
        items.find(({ ref }) => ref !== undefined && ref === entry.ref) ??
        pickByName(items, entry.name, ({ name }) => name, "command");
      if (item?.ref === undefined) {
        const names = items.map(({ name }) => name);
        return yield* stop(notInMenu(entry.name, names));
      }
      const { ref } = item;
      const below = () => menuItemsIn(view.rows, ref);
      const isLast = level === path.length - 1;
      above = item;
      if (below().some(isPlaced)) continue;
      // With another menu open, the press would only close that.
      if (!isInOpenMenu(view.rows, item)) yield* input.runOne(view, closeOpen(view));
      if (item.states.includes("disabled")) return yield* stop(PROBLEMS.element_disabled);
      if (!isLast && !item.expands && below().length === 0) {
        return yield* stop(`is not possible, as "${item.name}" opens no menu.`);
      }
      const problem = isPlaced(item)
        ? yield* input.runOne(view, menuPress(view, item))
        : PROBLEMS.element_not_visible;
      if (problem !== undefined) return yield* stop(problem);
      if (isLast) return undefined;

      const startedAt = yield* Clock.currentTimeMillis;
      for (;;) {
        if (!(yield* look(view))) return PROBLEMS.window_target_not_found;
        if (below().some(isPlaced)) break;
        if ((yield* Clock.currentTimeMillis) - startedAt >= OPEN_WAIT_MS) {
          return yield* stop(`opened "${item.name}", which showed nothing.`);
        }
        yield* Effect.sleep(POLL_MS);
      }
    }
    return undefined;
  });

  return { inBar, inWindow };
};
