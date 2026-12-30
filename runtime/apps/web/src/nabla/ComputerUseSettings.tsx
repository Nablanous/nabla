import { DEFAULT_SERVER_SETTINGS } from "@nabla-engine/contracts";
import type { ComputerUseDriver } from "@nabla-engine/contracts";
import { XIcon } from "lucide-react";

import { ScopedSwitch } from "../components/settings/ScopedSwitch";
import { useSettingsScope } from "../components/settings/SettingsScopeContext";
import {
  SettingResetButton,
  SettingsPageContainer,
  SettingsRow,
  SettingsSection,
} from "../components/settings/settingsLayout";
import { searchableSetting } from "../components/settings/settingsSearch";
import {
  useScopedSettings,
  useUpdateScopedSettings,
} from "../components/settings/useScopedSettings";
import { Button, InlineButton } from "../components/ui/button";
import { useComputerUseDriver } from "./useNablaComputerUse";

const megabytes = (bytes: number) => Math.round(bytes / 1_000_000);

/** What the driver still needs. Nothing while it is ready or about to be fetched. */
function DriverStatus({
  driver,
  onRetry,
}: {
  readonly driver: ComputerUseDriver;
  readonly onRetry: () => void;
}) {
  switch (driver.status) {
    case "unsupported":
      return "Windows only";
    case "missing":
    case "ready":
      return null;
    case "installing": {
      const detail = `${megabytes(driver.receivedBytes)} of ${megabytes(driver.totalBytes)} MB`;
      const percent = Math.min(100, Math.round((driver.receivedBytes / driver.totalBytes) * 100));
      return (
        <span className="flex items-center gap-2">
          <span
            role="progressbar"
            aria-label="Computer use download"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent}
            aria-valuetext={detail}
            data-nabla-progress=""
            className="h-1 w-32 overflow-hidden rounded-full bg-muted"
          >
            <span
              className="block h-full bg-primary transition-[width] duration-200"
              style={{ width: `${percent}%` }}
            />
          </span>
          <span className="tabular-nums">{detail}</span>
        </span>
      );
    }
    case "failed":
      return (
        <span className="flex flex-wrap items-baseline gap-x-2">
          <span role="alert" className="text-destructive-foreground">
            {driver.message}
          </span>
          <InlineButton onClick={onRetry}>Retry</InlineButton>
        </span>
      );
  }
}

/** Whether agents may use this computer's apps, and the apps they need not ask for again. */
export function ComputerUseSettingsPanel() {
  const { environment } = useSettingsScope();
  const settings = useScopedSettings();
  const updateSettings = useUpdateScopedSettings();
  const { driver, install } = useComputerUseDriver(environment?.environmentId ?? null);
  const enabled = settings.enableAgentComputerAccess;
  const unsupported = driver?.status === "unsupported";

  return (
    <SettingsPageContainer>
      <SettingsSection id="computer-use" title="Computer use">
        <SettingsRow
          serverScoped
          settingKeys={["enableAgentComputerAccess"]}
          {...searchableSetting("agent-computer-access")}
          description="In new chats, Full access lets agents use apps without asking first"
          status={
            driver !== null && (enabled || unsupported) ? (
              <DriverStatus driver={driver} onRetry={install} />
            ) : null
          }
          resetAction={
            enabled !== DEFAULT_SERVER_SETTINGS.enableAgentComputerAccess ? (
              <SettingResetButton
                label="computer use"
                onClick={() =>
                  updateSettings({
                    enableAgentComputerAccess: DEFAULT_SERVER_SETTINGS.enableAgentComputerAccess,
                  })
                }
              />
            ) : null
          }
          control={
            <ScopedSwitch
              settingKeys={["enableAgentComputerAccess"]}
              aria-label="Agents can use apps"
              checked={enabled}
              disabled={unsupported && !enabled}
              onCheckedChange={(next) => updateSettings({ enableAgentComputerAccess: next })}
            />
          }
        />
      </SettingsSection>
      {settings.computerUseApps.length > 0 ? (
        <SettingsSection id="computer-use-apps" title="Always allowed">
          {settings.computerUseApps.map((app) => (
            <SettingsRow
              key={app.id}
              serverScoped
              title={app.name}
              description={app.id}
              control={
                <Button
                  size="icon-xs"
                  variant="ghost-muted"
                  aria-label={`Remove ${app.name}`}
                  onClick={() =>
                    updateSettings({
                      computerUseApps: settings.computerUseApps.filter(({ id }) => id !== app.id),
                    })
                  }
                >
                  <XIcon />
                </Button>
              }
            />
          ))}
        </SettingsSection>
      ) : null}
    </SettingsPageContainer>
  );
}
