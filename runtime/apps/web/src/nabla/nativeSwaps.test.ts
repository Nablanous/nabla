// @effect-diagnostics nodeBuiltinImport:off -- reads the app's own sources.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

import { ANTIGRAVITY_DEFAULT_MODEL, ProviderDriverKind } from "@nabla-engine/contracts";
import { createElement, type FC } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vite-plus/test";

import { CORE_BRAND_ICONS, NATIVE_SWAPS, type NativeSwap } from "../../vite/nablaSwaps";
import * as originalMenu from "../components/chat/ComposerCommandMenu";
import * as originalPicker from "../components/chat/ModelPickerContent";
import * as originalPalette from "../themePalette";
import * as menu from "./composerCommandMenuSwap";
import * as picker from "./modelPickerContentSwap";
import * as palette from "./nativeThemePaletteStub";

const SRC = NodePath.resolve(import.meta.dirname, "..");
const read = (path: string) => NodeFS.readFileSync(NodePath.join(SRC, path), "utf8");
const load = (path: string): Promise<Record<string, unknown>> =>
  import(/* @vite-ignore */ `../${path}`);

/** The names a file takes from a module, its types left out. */
function namesTaken(file: string, module: string): ReadonlyArray<string> {
  const name = NodePath.parse(module).name;
  return [...read(file).matchAll(/import\s*\{([^}]*)\}\s*from\s*"([^"]*)"/gu)]
    .filter(([, , from]) => from!.split("/").at(-1) === name)
    .flatMap(([, names]) => names!.split(","))
    .map((entry) => entry.trim())
    .filter((entry) => entry !== "" && !entry.startsWith("type "))
    .map((entry) => entry.split(/\s+as\s+/u)[0]!);
}

const title = ({ original }: NativeSwap) => original;

describe("the modules Nabla's native build replaces", () => {
  it("names files that exist", () => {
    expect(NATIVE_SWAPS.length).toBeGreaterThan(5);
    for (const { original, replacement, onlyIn = [] } of NATIVE_SWAPS) {
      for (const path of [original, replacement, ...onlyIn]) {
        expect(NodeFS.existsSync(NodePath.join(SRC, path)), path).toBe(true);
      }
    }
  });

  it.each(NATIVE_SWAPS.map((swap) => [title(swap), swap] as const))(
    "%s: the replacement has every name its importers read, and the same constants",
    async (_title, { original, replacement, onlyIn }) => {
      const [before, after] = await Promise.all([load(original), load(replacement)]);
      const wanted =
        onlyIn === undefined
          ? Object.keys(before)
          : [...new Set(onlyIn.flatMap((file) => namesTaken(file, original)))];
      expect(wanted.length).toBeGreaterThan(0);
      expect(Object.keys(after)).toEqual(expect.arrayContaining(wanted));
      for (const name of wanted) {
        const value = before[name];
        if (
          typeof value === "function" ||
          (typeof value === "object" && value !== null && "$$typeof" in value)
        ) {
          expect(after[name], name).toBeTypeOf("function");
        } else {
          expect(after[name], name).toEqual(value);
        }
      }
    },
    // One original brings the whole chat with it, which takes a busy PC longer than the usual 15 s.
    60_000,
  );

  it("draws the brand icons it takes from a smaller file as they are", async () => {
    const [before, after] = await Promise.all([
      load("components/Icons.tsx"),
      load("nabla/coreIcons.tsx"),
    ]);
    expect(Object.keys(after).toSorted()).toEqual(CORE_BRAND_ICONS.toSorted());
    for (const name of CORE_BRAND_ICONS) {
      const draw = (icons: Record<string, unknown>) =>
        renderToStaticMarkup(
          createElement(icons[name] as FC<{ className: string }>, { className: "size-4" }),
        );
      // Ids made for a gradient or a mask differ between two draws of the same icon.
      const shape = (markup: string) => markup.replaceAll(/_[Rr]_[0-9a-z]*_/gu, "id");
      expect(shape(draw(after)), name).toBe(shape(draw(before)));
    }
  });

  it("reads a color as the app's palette does", () => {
    const written = ["#d97757", "#0a0", "rgb(217, 119, 87)", "rgba(217, 119, 87, 0.5)"];
    for (const end of ["", " / 0.5", "/0.5", "/50%", "deg/0.5"]) {
      written.push(`oklch(0.488 0.217 264${end})`);
    }
    for (const color of [...written, "oklch(0.5 0.1: 30)", "no color"]) {
      expect(palette.contextChipAccentWithHueOf("model", color), color).toBe(
        originalPalette.contextChipAccentWithHueOf("model", color),
      );
    }
    expect(palette.contextChipAccentWithHueOf("model", written[0]!)).not.toBeNull();
  });

  it("finds a suggestion's element by the same id", () => {
    for (const item of ["plain", "with space", 'quote"and/slash', "한글"]) {
      expect(menu.composerSuggestionOptionId("list", item)).toBe(
        originalMenu.composerSuggestionOptionId("list", item),
      );
    }
  });

  it("names the model in use as the picker itself does", () => {
    const options = [
      { slug: ANTIGRAVITY_DEFAULT_MODEL, name: "Default", isDefault: false },
      { slug: "gone", name: "Gone", isDefault: true, isUnavailable: true },
      { slug: "fast", name: "Fast", isDefault: true },
      { slug: "deep", name: "Deep", isDefault: false, aliases: [ANTIGRAVITY_DEFAULT_MODEL] },
    ];
    const antigravity = ProviderDriverKind.make("antigravity");
    const codex = ProviderDriverKind.make("codex");
    for (const driverKind of [antigravity, codex, undefined]) {
      for (const model of [ANTIGRAVITY_DEFAULT_MODEL, "fast", "gone", "unknown"]) {
        for (const offered of [options, options.slice(0, 3), []]) {
          const input = { driverKind, model, options: offered };
          expect(picker.resolveModelPickerSelectedModel(input)).toEqual(
            originalPicker.resolveModelPickerSelectedModel(input),
          );
        }
      }
    }
  });
});
