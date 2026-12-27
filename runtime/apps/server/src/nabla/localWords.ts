import {
  type BranchNamingOptions,
  DEFAULT_TEXT_GENERATION_MODEL_BY_PROVIDER,
  type ModelSelection,
  ProviderDriverKind,
  type ProviderInstanceId,
  type ServerSettings,
} from "@nabla-engine/contracts";
import { formatGeneratedBranchName } from "@nabla-engine/shared/git";

const LOCAL_MODEL_DRIVER = "localModel";
const OPENCODE_DRIVER = ProviderDriverKind.make("opencode");
/** A branch reads as its chat's first words, about as long as a model would make it. */
const BRANCH_WORDS = 6;

/** Whether a driver asks local models: ones on this computer, or on one that Labs reaches. */
export const isLocalModelDriver = (driver: string): boolean => driver === LOCAL_MODEL_DRIVER;

/**
 * Whether an instance runs a local model. What is said to one goes to no other company
 * (docs/guide/labs.md), so no other provider may write such a chat's title, branch or digest.
 */
export const runsLocalModel = (
  settings: Pick<ServerSettings, "providerInstances">,
  instanceId: ProviderInstanceId,
): boolean => {
  const configured = Object.hasOwn(settings.providerInstances, instanceId)
    ? settings.providerInstances[instanceId]
    : undefined;
  return isLocalModelDriver(configured?.driver ?? instanceId);
};

/**
 * OpenCode's stand-in for short texts is a free model another company hosts, and nobody chose it.
 * A chat on OpenCode has the model it runs on write them instead.
 */
export const ownOpenCodeModel = (
  selection: ModelSelection,
  driver: string | undefined,
  chat: ModelSelection | undefined,
): ModelSelection =>
  driver === OPENCODE_DRIVER &&
  chat?.instanceId === selection.instanceId &&
  selection.model === DEFAULT_TEXT_GENERATION_MODEL_BY_PROVIDER[OPENCODE_DRIVER]
    ? { instanceId: chat.instanceId, model: chat.model }
    : selection;

/** A branch name from a message's own first words; none when they hold no Latin letter or digit. */
export const branchNameFromWords = (
  message: string,
  naming: BranchNamingOptions,
): string | undefined => {
  const words = message
    .split(/[\s/]+/)
    .filter((word) => /[a-z0-9]/i.test(word))
    .slice(0, BRANCH_WORDS);
  // Custom instructions are for a model to follow, and none is asked here.
  return words.length === 0
    ? undefined
    : formatGeneratedBranchName(words.join("-"), naming.mode === "custom" ? undefined : naming);
};
