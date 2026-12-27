// @effect-diagnostics nodeBuiltinImport:off - Reads the installed font package and the notice config.
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";
import * as NodeURL from "node:url";

import { describe, expect, it } from "vite-plus/test";

import { sourceArchive } from "./liberation-source.ts";
import { readRecipe } from "./public-tree.ts";

const repoRoot = NodeURL.fileURLToPath(new URL("../..", import.meta.url));
const fontsRoot = NodeFS.realpathSync(
  NodePath.join(repoRoot, "apps", "web", "node_modules", "@betteroffice", "fonts"),
);

interface NoticeOverride {
  readonly name?: string;
  readonly version?: string;
  readonly generatedNotices?: ReadonlyArray<{
    readonly licenseId: string;
    readonly copyrights?: ReadonlyArray<string>;
  }>;
}

/** The copyright statements an OFL file puts before its licence text; a tab-indented line continues one. */
function oflCopyrights(text: string): Array<string> {
  const preamble = text.split("This Font Software is licensed")[0] ?? "";
  const statements: Array<string> = [];
  for (const line of preamble.split(/\r?\n/u)) {
    if (line.trim() === "") continue;
    if (/^\s/u.test(line) && statements.length > 0) {
      statements[statements.length - 1] = `${statements.at(-1)} ${line.trim()}`;
    } else statements.push(line.trim());
  }
  return statements;
}

describe("@betteroffice/fonts notice", () => {
  const config = JSON.parse(
    NodeFS.readFileSync(NodePath.join(repoRoot, "third-party-licenses.config.json"), "utf8"),
  ) as { readonly packageOverrides: ReadonlyArray<NoticeOverride> };
  const override = config.packageOverrides.find((entry) => entry.name === "@betteroffice/fonts");
  const ofl = override?.generatedNotices?.find((notice) => notice.licenseId === "OFL-1.1");
  const installed = JSON.parse(
    NodeFS.readFileSync(NodePath.join(fontsRoot, "package.json"), "utf8"),
  ) as { readonly version: string };

  it("is written for the installed version", () => {
    expect(override?.version).toBe(installed.version);
  });

  it("names the copyright of every OFL face the package ships, Liberation among them", () => {
    const licenses = NodeFS.readdirSync(NodePath.join(fontsRoot, "LICENSES")).filter((name) =>
      /^OFL-.*\.txt$/u.test(name),
    );
    expect(licenses).toContain("OFL-Liberation.txt");
    const missing = licenses.flatMap((name) =>
      oflCopyrights(NodeFS.readFileSync(NodePath.join(fontsRoot, "LICENSES", name), "utf8"))
        .filter((statement) => !ofl?.copyrights?.includes(statement))
        .map((statement) => `${name}: ${statement}`),
    );
    expect(missing).toEqual([]);
    expect(ofl?.copyrights).toContain(
      "Copyright (c) 2012 Red Hat, Inc. with Reserved Font Name Liberation.",
    );
  });
});

describe("pdf.js Liberation Sans notice", () => {
  const config = JSON.parse(
    NodeFS.readFileSync(NodePath.join(repoRoot, "third-party-licenses.config.json"), "utf8"),
  ) as {
    readonly customNotices: ReadonlyArray<{
      readonly name: string;
      readonly version?: string;
      readonly license: string;
      readonly bundles?: ReadonlyArray<string>;
      readonly noticeFiles?: ReadonlyArray<string>;
    }>;
  };
  const notice = config.customNotices.find(
    (entry) => entry.name === "Liberation Sans (pdf.js standard fonts)",
  );
  const kept = readRecipe().kept?.find((entry) => entry.id === "pdfjs-liberation-fonts");
  const archive = sourceArchive();

  it("names the four files as Liberation Sans 1.07.4 under GPLv2 with the font exception", () => {
    expect(notice).toMatchObject({ version: "1.07.4", bundles: ["web"] });
    expect(notice?.license).toMatch(/^GPL-2\.0-only WITH /u);
    expect(notice?.license).not.toMatch(/OFL/u);
    const [own, licence] = notice?.noticeFiles ?? [];
    const text = NodeFS.readFileSync(NodePath.join(repoRoot, own ?? ""), "utf8");
    for (const file of kept?.files ?? []) {
      const name = NodePath.posix.basename(file.path);
      if (name.endsWith(".ttf")) expect(text).toContain(name);
    }
    expect(text).toContain("Liberation Sans 1.07.4");
    expect(text).toContain(
      "GNU General Public License version 2 with the Liberation font exception",
    );
    expect(text).not.toMatch(/Open Font License|OFL/u);
    // The licence text is pdf.js's own file, the one the recipe keeps beside the fonts.
    expect(licence).toBe(
      kept?.files.find((file) => file.path.endsWith("/LICENSE_LIBERATION"))?.path,
    );
  });

  it("says in one line where the corresponding source is", () => {
    const text = NodeFS.readFileSync(
      NodePath.join(repoRoot, notice?.noticeFiles?.[0] ?? ""),
      "utf8",
    );
    const lines = text.split(/\r?\n/u).filter((line) => line.includes(archive.file));
    expect(lines).toHaveLength(1);
    expect(lines[0]).toContain(archive.sha1);
    expect(lines[0]).toContain(archive.size.toLocaleString("en-US"));
    expect(lines[0]).toContain("attached to each Nabla release");
  });
});
