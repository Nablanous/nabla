import { EnvironmentId } from "@nabla-engine/contracts";

/**
 * The engine this browser last reached under Nabla's page (D783). Its threads and settings are
 * already kept here by environment id, so knowing the id lets the chat show them while the engine
 * still starts. It holds no credential: the id, this computer's name and the page's own addresses.
 */
export interface RememberedPrimary {
  readonly environmentId: EnvironmentId;
  readonly label: string;
}

interface PrimaryAddress {
  readonly httpBaseUrl: string;
  readonly wsBaseUrl: string;
}

const STORAGE_KEY = "nabla-engine:nabla-primary:v1";
const MAX_ID_LENGTH = 256;
const MAX_LABEL_LENGTH = 512;

function text(value: unknown, max: number): string | null {
  return typeof value === "string" && value.length > 0 && value.length <= max ? value : null;
}

/** What this browser remembers of the engine at `address`; null for another address or no record. */
export function readRememberedPrimary(address: PrimaryAddress): RememberedPrimary | null {
  try {
    const stored: unknown = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null");
    if (typeof stored !== "object" || stored === null) return null;
    const record = stored as Record<string, unknown>;
    if (record.httpBaseUrl !== address.httpBaseUrl || record.wsBaseUrl !== address.wsBaseUrl) {
      return null;
    }
    const environmentId = text(record.environmentId, MAX_ID_LENGTH);
    const label = text(record.label, MAX_LABEL_LENGTH);
    return environmentId === null || label === null
      ? null
      : { environmentId: EnvironmentId.make(environmentId), label };
  } catch {
    return null;
  }
}

/** Keeps the engine that answered at `address`; whether the record now names it. */
export function rememberPrimary(address: PrimaryAddress, primary: RememberedPrimary): boolean {
  const kept = readRememberedPrimary(address);
  if (kept?.environmentId === primary.environmentId && kept.label === primary.label) return true;
  try {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        httpBaseUrl: address.httpBaseUrl,
        wsBaseUrl: address.wsBaseUrl,
        environmentId: primary.environmentId,
        label: primary.label,
      }),
    );
  } catch {
    return false;
  }
  return readRememberedPrimary(address)?.environmentId === primary.environmentId;
}
