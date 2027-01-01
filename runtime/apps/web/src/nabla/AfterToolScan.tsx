import { type ReactNode, useEffect, useState } from "react";

import { useSettingsScope } from "../components/settings/SettingsScopeContext";
import { useEnvironmentQuery } from "../state/query";
import { sourceControlEnvironment } from "../state/sourceControl";

/** A tool that does not answer holds the settings below it no longer than this. */
const LONGEST_HOLD_MS = 2_000;

/**
 * Settings that stand below the tool list of Projects & Git. The first scan decides how tall that
 * list is, so they wait for it: drawn earlier, they would move under the pointer.
 */
export function AfterToolScan({ children }: { readonly children: ReactNode }) {
  const { environment } = useSettingsScope();
  const environmentId =
    environment?.connection.phase === "connected" ? environment.environmentId : null;
  const { data, isPending } = useEnvironmentQuery(
    environmentId === null
      ? null
      : sourceControlEnvironment.discovery({ environmentId, input: {} }),
  );
  const scanning = isPending && data === null;
  const [late, setLate] = useState(false);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- a timer ends the wait, and runs only while the scan does
  useEffect(() => {
    if (!scanning) return;
    const timer = setTimeout(() => setLate(true), LONGEST_HOLD_MS);
    return () => {
      clearTimeout(timer);
      setLate(false);
    };
  }, [scanning]);
  return scanning && !late ? null : children;
}
