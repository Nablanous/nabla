import { useRouter } from "@tanstack/react-router";
import { type ReactNode, useEffect, useState } from "react";

import { useScratchProject } from "../hooks/useScratchProject";
import { useAllEnvironmentShellsBootstrapped } from "../state/entities";
import { createQuickChatStarter } from "./quickChat";

/**
 * Where the quick window begins (D841): a conversation without a project. `otherwise` is Chat's own
 * first page, for an engine that offers none and for a start that failed.
 */
export function QuickWindowLanding({ otherwise }: { readonly otherwise: ReactNode }) {
  const router = useRouter();
  const bootstrapped = useAllEnvironmentShellsBootstrapped();
  const { scratchEnvironmentId } = useScratchProject();
  const offered = scratchEnvironmentId(null) !== null;
  const [tried, setTried] = useState(false);

  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- opens the window's first conversation once the engine can take it
  useEffect(() => {
    if (!offered || tried) return;
    let left = false;
    void createQuickChatStarter(router)().finally(() => {
      if (!left) setTried(true);
    });
    return () => {
      left = true;
    };
  }, [offered, router, tried]);

  return tried || (bootstrapped && !offered) ? otherwise : null;
}
