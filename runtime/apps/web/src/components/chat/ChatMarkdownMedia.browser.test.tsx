import type { PreparedConnection } from "@nabla-engine/client-runtime/connection";
import { MISSING_FILE_ACCESS_MESSAGE } from "@nabla-engine/client-runtime/state/assets";
import { EnvironmentId, ThreadId } from "@nabla-engine/contracts";
import remarkParse from "remark-parse";
import { unified } from "unified";
import { describe, expect, it, vi } from "vite-plus/test";

import "~/index.css";

import { render } from "../../../test/render";
import { ChatMarkdownAssetImage, markdownImageCopy } from "./ChatMarkdownMedia";
import { ViewedImagesTimelineRow } from "./TimelineWorkEntryRow";
import { TimelineRowCtx } from "./timelineRowContext";

// Every evaluation of the URL query is one mint: the first read, then one per refresh.
const assetQuery = vi.hoisted(() => ({
  mints: 0,
  canReadFiles: true,
  resultMode: "ok" as "ok" | "fail" | "broken-image",
}));
vi.mock(import("~/state/assets"), async (original) => {
  const { Cause } = await import("effect");
  const { AsyncResult, Atom } = await import("effect/reactivity");
  const createUrl = Atom.family((_key: string) =>
    Atom.make(() => {
      assetQuery.mints += 1;
      if (assetQuery.resultMode === "fail") {
        return AsyncResult.failure<{ readonly relativeUrl: string; readonly expiresAt: number }>(
          Cause.die(new Error("not found")),
        );
      }
      if (assetQuery.resultMode === "broken-image") {
        return AsyncResult.success({
          relativeUrl: "data:image/png;base64,not-valid-image-bytes",
          expiresAt: Number.MAX_SAFE_INTEGER,
        });
      }
      return AsyncResult.success({
        relativeUrl:
          "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7",
        expiresAt: Number.MAX_SAFE_INTEGER,
      });
    }).pipe(Atom.keepAlive),
  );
  const actual = await original();
  return {
    ...actual,
    assetEnvironment: {
      ...actual.assetEnvironment,
      createUrl: (target: { readonly input: unknown }) => createUrl(JSON.stringify(target.input)),
    },
  };
});
vi.mock(import("~/state/session"), async (original) => {
  const { Option } = await import("effect");
  const { PrimaryConnectionTarget } = await import("@nabla-engine/client-runtime/connection");
  const { EnvironmentId } = await import("@nabla-engine/contracts");
  const target = new PrimaryConnectionTarget({
    environmentId: EnvironmentId.make("environment-1"),
    label: "Local",
    httpBaseUrl: "http://localhost:1",
    wsBaseUrl: "ws://localhost:1",
  });
  const prepared: PreparedConnection = {
    environmentId: target.environmentId,
    label: target.label,
    httpBaseUrl: target.httpBaseUrl,
    socketUrl: target.wsBaseUrl,
    httpAuthorization: null,
    target,
  };
  return {
    ...(await original()),
    usePreparedConnection: () => Option.some(prepared),
  };
});
vi.mock(import("~/state/filesystem"), async (original) => ({
  ...(await original()),
  useFilesystemReadAccess: () => ({
    canReadFiles: assetQuery.canReadFiles,
    isPending: false,
    error: null,
  }),
}));

function setup(overrides: Partial<Pick<typeof assetQuery, "canReadFiles" | "resultMode">> = {}) {
  assetQuery.mints = 0;
  assetQuery.canReadFiles = overrides.canReadFiles ?? true;
  assetQuery.resultMode = overrides.resultMode ?? "ok";
}

describe("ChatMarkdownAssetImage", () => {
  it("does not re-mint an unchanged workspace image's URL on remount", async () => {
    setup();
    const image = (
      <ChatMarkdownAssetImage
        environmentId={EnvironmentId.make("environment-1")}
        resource={{
          _tag: "workspace-file",
          threadId: ThreadId.make("thread-1"),
          path: "docs/diagram.png",
        }}
        alt="diagram"
        workspaceMutationId="mutation-1"
      />
    );

    {
      await using screen = await render(image);
      await expect.element(screen.getByRole("img", { name: "diagram" })).toBeInTheDocument();
    }
    // The first mount at a known revision re-mints the cached URL once.
    expect(assetQuery.mints).toBe(2);

    await using screen = await render(<ChatMarkdownAssetImage {...image.props} />);
    await expect.element(screen.getByRole("img", { name: "diagram" })).toBeInTheDocument();
    expect(assetQuery.mints).toBe(2);
  });

  it("keeps showing Image unavailable for a missing message picture", async () => {
    setup({ resultMode: "fail" });
    await using screen = await render(
      <ChatMarkdownAssetImage
        environmentId={EnvironmentId.make("environment-1")}
        resource={{
          _tag: "media-file",
          threadId: ThreadId.make("thread-msg-gone"),
          path: "/tmp/message-missing.png",
        }}
        alt="message-missing.png"
      />,
    );
    await expect
      .element(screen.getByRole("alert"))
      .toHaveTextContent("Image unavailable · message-missing.png");
  });

  it("hides gone pictures in ViewedImagesTimelineRow with no red box and no gap", async () => {
    setup({ resultMode: "fail" });
    await using screen = await render(
      <TimelineRowCtx
        value={
          {
            threadRef: {
              environmentId: EnvironmentId.make("environment-1"),
              threadId: ThreadId.make("thread-strip-gone"),
            },
            workspaceRoot: "/repo",
            onImageExpand: () => {},
          } as never
        }
      >
        <ViewedImagesTimelineRow
          row={{
            kind: "viewed-images",
            id: "viewed-gone",
            createdAt: "2026-03-17T19:12:28.000Z",
            paths: ["/tmp/gone-1.png", "/tmp/gone-2.png"],
          }}
        />
      </TimelineRowCtx>,
    );
    await vi.waitFor(() => {
      const strip = screen.container.querySelector("[data-image-gallery]");
      expect(strip).not.toBeNull();
      expect(strip!.children).toHaveLength(0);
      expect(strip!.getBoundingClientRect().height).toBe(0);
    });
    expect(screen.container.textContent).not.toContain("Image unavailable");
  });

  it("hides a viewed picture that gets a URL but then fails to load", async () => {
    setup({ resultMode: "broken-image" });
    await using screen = await render(
      <TimelineRowCtx
        value={
          {
            threadRef: {
              environmentId: EnvironmentId.make("environment-1"),
              threadId: ThreadId.make("thread-strip-broken"),
            },
            workspaceRoot: "/repo",
            onImageExpand: () => {},
          } as never
        }
      >
        <ViewedImagesTimelineRow
          row={{
            kind: "viewed-images",
            id: "viewed-broken",
            createdAt: "2026-03-17T19:12:28.000Z",
            paths: ["/tmp/broken-load.png"],
          }}
        />
      </TimelineRowCtx>,
    );
    await vi.waitFor(() => {
      const strip = screen.container.querySelector("[data-image-gallery]");
      expect(strip).not.toBeNull();
      expect(strip!.children).toHaveLength(0);
      expect(strip!.getBoundingClientRect().height).toBe(0);
    });
    expect(screen.container.textContent).not.toContain("Image unavailable");
  });

  it("still shows missing-file-access in ViewedImagesTimelineRow", async () => {
    setup({ canReadFiles: false });
    await using screen = await render(
      <TimelineRowCtx
        value={
          {
            threadRef: {
              environmentId: EnvironmentId.make("environment-1"),
              threadId: ThreadId.make("thread-strip-no-access"),
            },
            workspaceRoot: "/repo",
            onImageExpand: () => {},
          } as never
        }
      >
        <ViewedImagesTimelineRow
          row={{
            kind: "viewed-images",
            id: "viewed-no-access",
            createdAt: "2026-03-17T19:12:28.000Z",
            paths: ["/tmp/no-access.png"],
          }}
        />
      </TimelineRowCtx>,
    );
    await expect
      .element(screen.getByRole("alert"))
      .toHaveTextContent(`Image unavailable · no-access.png · ${MISSING_FILE_ACCESS_MESSAGE}`);
  });
});

describe("markdownImageCopy", () => {
  it("copies an image whose path has a space as Markdown that is still that image", () => {
    // Raw HTML <img> and <picture> sources reach the copy with the space unencoded.
    const copied = markdownImageCopy("Shot", "/work/my shot.png", undefined);
    const [block] = unified().use(remarkParse).parse(copied).children;
    const images =
      block?.type === "paragraph" ? block.children.filter((node) => node.type === "image") : [];
    expect(images.map((image) => decodeURI(image.url))).toEqual(["/work/my shot.png"]);
  });
});
