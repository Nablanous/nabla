import { plainErrorLine, presentErrorText } from "@nabla-engine/client-runtime/errors";
import { useAtomValue } from "@effect/atom-react";
import {
  isAtomCommandInterrupted,
  squashAtomCommandFailure,
} from "@nabla-engine/client-runtime/state/runtime";
import {
  AuthSettingsWriteScope,
  type EnvironmentId,
  ProviderInstanceId,
  type ProviderInstanceConfig,
} from "@nabla-engine/contracts";
import { useBlocker, useNavigate, useParams } from "@tanstack/react-router";
import * as Arr from "effect/Array";
import * as Result from "effect/Result";
import { useState } from "react";

import { ProviderInstanceIcon } from "../components/chat/ProviderInstanceIcon";
import { AddProviderInstanceDialog } from "../components/settings/AddProviderInstanceDialog";
import {
  CodexManagedRuntimeFields,
  CodexSetupSection,
} from "../components/settings/CodexSetupSection";
import { ProviderAuthenticationSection } from "../components/settings/ProviderAuthenticationSection";
import {
  ProviderSetupSection,
  readAntigravityAuthMethod,
} from "../components/settings/ProviderSetupSection";
import { ProviderInstanceCard } from "../components/settings/ProviderInstanceCard";
import { useSecretSources } from "../components/settings/SecretSourceInput";
import { SettingsGroup } from "../components/settings/SettingsGroup";
import { SettingsRow } from "../components/settings/settingsLayout";
import { providerClients } from "../components/settings/providerDriverMeta";
import { getProviderSummary } from "../components/settings/providerStatus";
import { Button } from "../components/ui/button";
import { toastManager } from "../components/ui/toast";
import {
  useEnvironmentSettings,
  usePersistEnvironmentProviderInstanceMutation,
  useToggleEnvironmentModelFavorite,
  useUpdateEnvironmentModelPreferences,
} from "../hooks/useSettings";
import { useProjects } from "../state/entities";
import { useEnvironment, usePrimaryEnvironmentId } from "../state/environments";
import { providersIgnoringCheckedAtAtom, serverEnvironment } from "../state/server";
import { useEnvironmentScope } from "../state/session";
import { useAtomCommand } from "../state/use-atom-command";
import {
  canResetEngine,
  engineInstanceKind,
  engineSetupNavigationAllowed,
  engineSetupView,
  keepNablaSwitch,
  resetKeepingNablaSwitch,
} from "./engineSetup.logic";
import { NablaErrorFold } from "./ui/NablaErrorDetails";

const NO_PROVIDERS = [] as const;
const NO_MODELS: ReadonlyArray<string> = [];

/** The frame Nabla's Agent Hub shows: no sidebar, no top bar, the page's own scroll. */
function FramedPage({
  title,
  children,
}: {
  readonly title: string;
  readonly children: React.ReactNode;
}) {
  useBlocker({
    enableBeforeUnload: false,
    shouldBlockFn: ({ current, next }) =>
      !engineSetupNavigationAllowed(current.pathname, next.pathname),
  });
  return (
    <main
      data-nabla-engine-page=""
      className="h-dvh min-h-0 w-full overflow-y-auto bg-background text-foreground scrollbar-gutter-both"
    >
      <div className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-5 sm:px-6">
        <h1 className="text-base font-semibold">{title}</h1>
        {children}
      </div>
    </main>
  );
}

function Notice({ title, description }: { readonly title: string; readonly description: string }) {
  return (
    <SettingsGroup>
      <SettingsRow title={title} description={description} />
    </SettingsGroup>
  );
}

function NoticeRow({
  title,
  description,
}: {
  readonly title: string;
  readonly description?: string;
}) {
  return <SettingsRow title={title} description={description} />;
}

/** A destructive action that asks once more in place: the frame has no dialog of the shell's. */
function ConfirmedAction({
  title,
  description,
  action,
  confirmLabel,
  onConfirm,
}: {
  readonly title: string;
  readonly description: string;
  readonly action: string;
  readonly confirmLabel: string;
  readonly onConfirm: () => Promise<void>;
}) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  return (
    <SettingsRow
      title={title}
      description={description}
      control={
        asking ? (
          <span className="flex items-center gap-2">
            <Button size="xs" variant="outline" disabled={busy} onClick={() => setAsking(false)}>
              Cancel
            </Button>
            <Button
              size="xs"
              variant="destructive"
              disabled={busy}
              onClick={() => {
                setBusy(true);
                void onConfirm().finally(() => {
                  setBusy(false);
                  setAsking(false);
                });
              }}
            >
              {confirmLabel}
            </Button>
          </span>
        ) : (
          <Button size="xs" variant="outline" onClick={() => setAsking(true)}>
            {action}
          </Button>
        )
      }
    />
  );
}

function binaryPathOf(config: unknown): string {
  return config !== null && typeof config === "object" && "binaryPath" in config
    ? String((config as { readonly binaryPath?: unknown }).binaryPath ?? "")
    : "";
}

function EngineSetup({
  environmentId,
  instanceId,
}: {
  readonly environmentId: EnvironmentId;
  readonly instanceId: ProviderInstanceId;
}) {
  const environmentLabel = useEnvironment(environmentId)?.label ?? "This computer";
  const settings = useEnvironmentSettings(environmentId);
  const providers = useAtomValue(providersIgnoringCheckedAtAtom(environmentId)) ?? NO_PROVIDERS;
  const persist = usePersistEnvironmentProviderInstanceMutation(environmentId);
  const provider = providers.find((candidate) => candidate.instanceId === instanceId);
  const configured = Object.hasOwn(settings.providerInstances ?? {}, instanceId)
    ? settings.providerInstances[instanceId]
    : undefined;
  // A default instance nobody configured has only its driver; the probe reports it.
  const instance: ProviderInstanceConfig | undefined =
    configured ?? (provider === undefined ? undefined : { driver: provider.driver });
  const view = engineSetupView({ instanceId, instance, provider });
  const driverLabel =
    instance === undefined
      ? undefined
      : (providerClients.get(instance.driver)?.label ?? String(instance.driver));
  const name = instance?.displayName ?? provider?.displayName ?? driverLabel ?? instanceId;
  const summary = getProviderSummary(provider);
  const canWriteSettings = useEnvironmentScope(environmentId, AuthSettingsWriteScope);
  const secretSources = useSecretSources(environmentId);
  const allProjects = useProjects();
  const updateModelPreferences = useUpdateEnvironmentModelPreferences(environmentId);
  const toggleModelFavorite = useToggleEnvironmentModelFavorite(environmentId);
  const uninstallAcpRegistryManagedBinary = useAtomCommand(
    serverEnvironment.uninstallAcpRegistryManagedBinary,
    { reportFailure: false },
  );

  if (view.kind === "agent") {
    return (
      <FramedPage title="Set up an agent">
        <Notice
          title="This agent is set up in Agent Hub"
          description="Specialized agents get their account and model from Agent Hub."
        />
      </FramedPage>
    );
  }
  if (view.kind === "missing" || instance === undefined) {
    return (
      <FramedPage title="Set up an agent">
        <Notice
          title="This agent is not in Chat"
          description="Turn on Use in Chat for it in Agent Hub, then open its setup again."
        />
      </FramedPage>
    );
  }

  const kind = engineInstanceKind(instanceId, instance.driver);
  const persistEdit = async (next: ProviderInstanceConfig, failureTitle: string) => {
    const result = await persist({
      operation: "upsert",
      instanceId,
      instance: keepNablaSwitch(instance, next),
    });
    if (result._tag === "Failure" && !isAtomCommandInterrupted(result)) {
      const error = squashAtomCommandFailure(result);
      toastManager.add({
        type: "error",
        title: failureTitle,
        description: error instanceof Error ? error.message : "The settings update failed.",
      });
    }
    return result._tag !== "Failure";
  };

  // The sign-in part: rows, so the card's Setup section or the account's group holds them.
  const signIn = (() => {
    switch (view.kind) {
      case "off":
        return (
          <NoticeRow
            title="Turn it on in Agent Hub"
            description="Use in Chat is off for this agent"
          />
        );
      case "antigravity":
        return (
          <ProviderSetupSection
            environmentId={environmentId}
            environmentLabel={environmentLabel}
            instanceId={instanceId}
            provider={provider}
            binaryPath={binaryPathOf(instance.config)}
            authMethod={readAntigravityAuthMethod(instance.config)}
            enabled
            readOnly={false}
            onEnable={() => undefined}
          />
        );
      case "codex-managed":
        return (
          <CodexSetupSection
            environmentId={environmentId}
            instanceId={instanceId}
            provider={provider}
            mode="managed"
            enabled
            onModeChange={(setupMode) =>
              void persistEdit(
                {
                  ...instance,
                  config: {
                    ...(instance.config !== null && typeof instance.config === "object"
                      ? instance.config
                      : {}),
                    setupMode,
                  },
                },
                "Could not change how Codex signs in",
              )
            }
          />
        );
      case "sign-in":
        return provider === undefined ? null : (
          <ProviderAuthenticationSection
            environmentId={environmentId}
            environmentLabel={environmentLabel}
            instanceId={instanceId}
            provider={provider}
            readOnly={false}
          />
        );
      case "cursor-api-key":
        return (
          <NoticeRow
            title="Cursor account"
            description="Using CURSOR_API_KEY. Remove it from Environment on this page to sign in with the browser."
          />
        );
      case "not-in-build":
        return <NoticeRow title={plainErrorLine(view.message)} />;
      case "outside":
        return (
          <NoticeRow
            title="Signs in with its own tool"
            description="Use Sign in on its card in Agent Hub"
          />
        );
    }
  })();

  // Nabla's list keeps a second account and a harness as they are (8a): no editor here.
  if (kind === "second" || kind === "harness") {
    const defaultName = driverLabel ?? String(instance.driver);
    return (
      <FramedPage title={`Set up ${name}`}>
        <SettingsGroup>
          <SettingsRow
            title={
              <span className="inline-flex min-w-0 items-center gap-2">
                <ProviderInstanceIcon
                  driverKind={instance.driver}
                  displayName={name}
                  accentColor={instance.accentColor}
                  acpRegistryIconUrl={provider?.iconUrl}
                  size="compact"
                />
                <span className="truncate">{name}</span>
              </span>
            }
            description={view.kind === "off" ? "Off in Chat" : summary.headline}
            status={
              view.kind !== "off" && summary.detail ? (
                <NablaErrorFold text={presentErrorText(summary.detail)} />
              ) : null
            }
          />
        </SettingsGroup>
        <SettingsGroup>{signIn}</SettingsGroup>
        {kind === "second" ? (
          <Notice
            title="Settings"
            description={`This account uses the settings of ${defaultName}`}
          />
        ) : null}
      </FramedPage>
    );
  }

  const modelPreferences = settings.providerModelPreferences?.[instanceId];
  const favoriteModels = Arr.filterMap(settings.favorites, (favorite) =>
    favorite.provider === instanceId ? Result.succeed(favorite.model) : Result.failVoid,
  );
  const changedModels = (current: ReadonlyArray<string>, next: ReadonlyArray<string>) => {
    const before = new Set(current);
    const after = new Set(next.map((model) => model.trim()).filter(Boolean));
    return [...new Set([...before, ...after])]
      .filter((model) => before.has(model) !== after.has(model))
      .map((model) => ({ model, selected: after.has(model) }));
  };

  const removeAdded = async () => {
    const result = await persist({ operation: "remove", instanceId });
    if (result._tag === "Failure") {
      if (isAtomCommandInterrupted(result)) return;
      const error = squashAtomCommandFailure(result);
      toastManager.add({
        type: "error",
        title: "Could not remove the agent from Chat",
        description: error instanceof Error ? error.message : "The settings update failed.",
      });
      return;
    }
    // A registry agent's managed files go with it, as Settings does.
    const config =
      instance.config !== null && typeof instance.config === "object"
        ? (instance.config as Readonly<Record<string, unknown>>)
        : {};
    if (
      instance.driver === "acpRegistry" &&
      config.source !== "local" &&
      typeof config.agentId === "string"
    ) {
      const uninstalled = await uninstallAcpRegistryManagedBinary({
        environmentId,
        input: { agentId: config.agentId },
      });
      if (uninstalled._tag === "Failure" && !isAtomCommandInterrupted(uninstalled)) {
        toastManager.add({
          type: "warning",
          title: "Agent removed, but its downloaded files remain",
          description: "Removing its managed files failed.",
        });
      }
    }
  };

  return (
    <FramedPage title={`Set up ${name}`}>
      <ProviderInstanceCard
        mode="editor"
        hideDisplayName
        environmentId={environmentId}
        instanceId={instanceId}
        instance={instance}
        driverOption={providerClients.get(instance.driver)}
        liveProvider={provider}
        readOnly={false}
        canWriteSettings={canWriteSettings}
        secretSources={secretSources}
        acpProjects={
          provider?.driver === "acpRegistry"
            ? allProjects.filter((project) => project.environmentId === environmentId)
            : undefined
        }
        setup={signIn}
        runtime={
          view.kind === "codex-managed" ? (
            <CodexManagedRuntimeFields
              environmentId={environmentId}
              instanceId={instanceId}
              provider={provider}
            />
          ) : undefined
        }
        onUpdate={(next) => persistEdit(next, "Could not save the agent's settings")}
        hiddenModels={modelPreferences?.hiddenModels ?? NO_MODELS}
        favoriteModels={favoriteModels}
        modelOrder={modelPreferences?.modelOrder ?? NO_MODELS}
        onHiddenModelsChange={(next, affectedModels) => {
          const hidden = new Set(next);
          void updateModelPreferences({
            setModelsHidden: affectedModels.map((model) => ({
              provider: instanceId,
              model,
              hidden: hidden.has(model),
            })),
          });
        }}
        onToggleFavorite={(model, savedAs) => {
          void toggleModelFavorite(instanceId, model, savedAs);
        }}
        onFavoriteModelsChange={(next) => {
          void updateModelPreferences({
            setModelFavorites: changedModels(favoriteModels, next).map(({ model, selected }) => ({
              provider: instanceId,
              model,
              favorite: selected,
            })),
          });
        }}
        onModelOrderChange={(nextOrder) => {
          void updateModelPreferences({
            setProviderModelOrder: { provider: instanceId, modelOrder: nextOrder },
          });
        }}
      />
      {kind === "added" ? (
        <SettingsGroup>
          <ConfirmedAction
            title="Remove from Chat"
            description="Removes this agent and its settings from Chat."
            action="Remove from Chat"
            confirmLabel="Remove"
            onConfirm={removeAdded}
          />
        </SettingsGroup>
      ) : canResetEngine(configured) ? (
        <SettingsGroup>
          <ConfirmedAction
            title="Reset"
            description="Clears its runtime, environment and custom models"
            action="Reset"
            confirmLabel="Reset settings"
            onConfirm={async () => {
              await persistEdit(resetKeepingNablaSwitch(instance), "Could not reset the agent");
            }}
          />
        </SettingsGroup>
      ) : null}
    </FramedPage>
  );
}

/** `/nabla/engines/<instanceId>`: one engine's sign-in, framed by Nabla's Agent Hub (6c). */
function NablaEngineSetupPage({ instanceId }: { readonly instanceId: string }) {
  const environmentId = usePrimaryEnvironmentId();
  if (environmentId === null) {
    return (
      <FramedPage title="Set up an agent">
        <Notice title="Connecting" description="Chat is starting" />
      </FramedPage>
    );
  }
  return (
    <EngineSetup
      key={`${environmentId}:${instanceId}`}
      environmentId={environmentId}
      instanceId={ProviderInstanceId.make(instanceId)}
    />
  );
}

/** The route's component: the `$instanceId` it matched. */
export function NablaEngineSetupRoute() {
  const { instanceId } = useParams({ from: "/_chat/nabla/engines/$instanceId" });
  return <NablaEngineSetupPage instanceId={instanceId} />;
}

/**
 * `/nabla/engines/add`: the engine's add-instance wizard, framed by Agent Hub's "From the agent
 * registry". A created instance continues on its setup page.
 */
export function NablaEngineAddPage() {
  const environmentId = usePrimaryEnvironmentId();
  const environmentLabel = useEnvironment(environmentId)?.label ?? "This computer";
  const navigate = useNavigate();
  const [open, setOpen] = useState(true);
  if (environmentId === null) {
    return (
      <FramedPage title="Add an agent">
        <Notice title="Connecting" description="Chat is starting" />
      </FramedPage>
    );
  }
  return (
    <FramedPage title="Add an agent">
      <Notice
        title="Add an agent to Chat"
        description="Pick an agent from the agent registry or another tool this computer runs."
      />
      {open ? null : (
        <div>
          <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
            Add an agent
          </Button>
        </div>
      )}
      {open ? (
        <AddProviderInstanceDialog
          open
          environmentId={environmentId}
          environmentLabel={environmentLabel}
          showMoreProviders
          nablaAgentHub
          onOpenChange={setOpen}
          onCreated={(instanceId) =>
            void navigate({
              to: "/nabla/engines/$instanceId",
              params: { instanceId },
              replace: true,
            })
          }
        />
      ) : null}
    </FramedPage>
  );
}
