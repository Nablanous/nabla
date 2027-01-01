import { createMemoryHistory, RouterProvider } from "@tanstack/react-router";
import {
  type CSSProperties,
  type ReactNode,
  useEffect,
  useState,
  useSyncExternalStore,
} from "react";

import { I18nProvider } from "../../i18n/I18nProvider";
import { getRouter, type AppRouter } from "../../router";
import { AppAtomRegistryProvider } from "../../rpc/atomRegistry";
import { type NablaTitlebarState, readNablaHost } from "./host";
import { readNativeRuntime } from "./runtime";

export type RuntimeViewProps =
  | { readonly kind: "chat" }
  /** A page Nabla places outside its chat (`/nabla/settings/<page>`, `/nabla/engines/<id>`). */
  | { readonly kind: "framed"; readonly path: string };

const NO_TITLEBAR: NablaTitlebarState = { active: false, insetRight: 0, height: 0 };
const noTitlebar = () => NO_TITLEBAR;
const noSubscription = () => () => undefined;

/**
 * One view of Nabla's native runtime, in Nabla's React tree. Every view shares the page's one
 * session and connection; the chat keeps the runtime's router, a framed page gets its own. A
 * framed view reads `path` once, so the caller keys it by path.
 */
export function RuntimeView(props: RuntimeViewProps) {
  const runtime = readNativeRuntime();
  if (runtime === null) return null;
  return props.kind === "chat" ? (
    <ChatView router={runtime.router} />
  ) : (
    <FramedView path={props.path} ready={runtime.ready} />
  );
}

function ChatView({ router }: { readonly router: AppRouter }) {
  const titlebar = readNablaHost()?.titlebar;
  const state = useSyncExternalStore(
    titlebar?.subscribe ?? noSubscription,
    titlebar?.current ?? noTitlebar,
  );
  return (
    <RuntimeContainer kind="chat" titlebar={state}>
      <I18nProvider>
        <AppAtomRegistryProvider>
          <RouterProvider router={router} />
        </AppAtomRegistryProvider>
      </I18nProvider>
    </RuntimeContainer>
  );
}

function FramedView({
  path,
  ready,
}: {
  readonly path: string;
  readonly ready: () => Promise<void>;
}) {
  const [router] = useState(() =>
    getRouter(createMemoryHistory({ initialEntries: [path] }), { basepath: "/" }),
  );
  const [loaded, setLoaded] = useState(false);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- waits for the page's one session, then loads this view's own router before it renders
  useEffect(() => {
    let live = true;
    void ready()
      .then(() => router.load())
      .then(
        () => {
          if (live) setLoaded(true);
        },
        () => undefined,
      );
    return () => {
      live = false;
    };
  }, [ready, router]);
  return (
    <RuntimeContainer kind="framed" titlebar={NO_TITLEBAR}>
      {loaded ? (
        <I18nProvider>
          <AppAtomRegistryProvider>
            <RouterProvider router={router} />
          </AppAtomRegistryProvider>
        </I18nProvider>
      ) : null}
    </RuntimeContainer>
  );
}

function RuntimeContainer({
  kind,
  titlebar,
  children,
}: {
  readonly kind: RuntimeViewProps["kind"];
  readonly titlebar: NablaTitlebarState;
  readonly children: ReactNode;
}) {
  const style = titlebar.active
    ? ({
        "--nabla-titlebar-inset-right": `${titlebar.insetRight}px`,
        "--nabla-titlebar-height": `${titlebar.height}px`,
      } as CSSProperties)
    : undefined;
  return (
    // A click on the runtime's empty surface focuses the view, so its keys stay the runtime's.
    <div
      data-nabla-runtime=""
      data-kind={kind}
      data-nabla-titlebar={titlebar.active ? (titlebar.insetRight > 0 ? "wco" : "drag") : undefined}
      style={style}
      tabIndex={-1}
    >
      {children}
    </div>
  );
}
