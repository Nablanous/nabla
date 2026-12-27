// @effect-diagnostics nodeBuiltinImport:off
import * as NodeFS from "node:fs";
import * as NodePath from "node:path";

interface Package {
  readonly dir: string;
  readonly name: string;
  readonly dependencies: ReadonlyArray<string>;
}

// 이 모노레포에는 독립 엔진의 CI 디렉터리가 없다. 설치된 패키지 대신 추적하는 매니페스트를 읽는다.
export function readWorkspace(): Package[] {
  const root = NodePath.resolve(import.meta.dirname, "../..");
  const dirs = [
    "scripts",
    "oxlint-plugin-engine",
    ...["apps", "packages"]
      .filter((parent) => NodeFS.existsSync(NodePath.join(root, parent)))
      .flatMap((parent) =>
        NodeFS.readdirSync(NodePath.join(root, parent)).map((dir) => parent + "/" + dir),
      ),
  ];
  return dirs.flatMap((dir) => {
    const file = NodePath.join(root, dir, "package.json");
    if (!NodeFS.existsSync(file)) return [];
    const manifest = JSON.parse(NodeFS.readFileSync(file, "utf8")) as {
      name: string;
      dependencies?: Record<string, string>;
      devDependencies?: Record<string, string>;
      peerDependencies?: Record<string, string>;
    };
    return [
      {
        dir,
        name: manifest.name,
        dependencies: Object.keys({
          ...manifest.dependencies,
          ...manifest.devDependencies,
          ...manifest.peerDependencies,
        }),
      },
    ];
  });
}

export function decide(
  files: ReadonlyArray<string>,
  packages: ReadonlyArray<Package>,
  full: boolean,
) {
  const selected = new Set<string>();
  const all = () => packages.forEach((pkg) => selected.add(pkg.name));
  if (full) all();
  for (const file of files) {
    if (file === "docs/user/nabla-engine-connect-troubleshooting.md")
      selected.add("@nabla-engine/server");
    if (file.startsWith("docs/") || /^[^/]+\.md$/u.test(file)) continue;
    const owner = packages.find((pkg) => file.startsWith(pkg.dir + "/"));
    if (
      !owner ||
      file.startsWith("oxlint-plugin-engine/") ||
      file.startsWith("scripts/lib/") ||
      file.startsWith("packages/shared/src/testing/") ||
      file === "packages/shared/src/HostProcess.ts"
    )
      all();
    else selected.add(owner.name);
  }
  // 역방향 의존성의 전이 폐쇄를 구한다. Set 순회는 순회 중 추가한 원소도 방문한다.
  for (const name of selected) {
    for (const pkg of packages) if (pkg.dependencies.includes(name)) selected.add(pkg.name);
  }
  const affected = [...selected].sort();
  const desktop = files.some(
    (file) =>
      !file.includes(".test.") &&
      /^(?:apps\/server\/src\/(?:orchestration-v2\/ThreadSettlementService|persistence\/Migrations\/.*Settle)|apps\/web\/src\/components\/sidebar\/|apps\/desktop\/src\/(?:backend|electron)\/|packages\/contracts\/src\/settings\.ts|scripts\/fixtures\/desktop-launch\/)/u.test(
        file,
      ),
  );
  return {
    affected,
    outputs: {
      test_server: selected.has("@nabla-engine/server"),
      test_web: selected.has("@nabla-engine/web"),
      test: affected.length > 0,
      test_packages:
        affected.length === packages.length
          ? ""
          : affected
              .filter((name) =>
                packages.some((pkg) => pkg.name === name && pkg.dir.startsWith("packages/")),
              )
              .join(" "),
      build: affected.length > 0,
      desktop_launch: full || desktop,
      rust: full || files.some((file) => file.startsWith("native/")),
      release_smoke:
        full ||
        files.some(
          (file) =>
            file.startsWith("scripts/") ||
            file.endsWith("package.json") ||
            file.startsWith("pnpm-"),
        ),
    },
  };
}
