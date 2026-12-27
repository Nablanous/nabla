import { isLocalLoopbackHost } from "@nabla-engine/shared/hostClassification";

/**
 * The host a picture in a message would be fetched from, or null when nothing leaves this computer for it.
 *
 * An agent that was tricked by something it read can put what it knows into the address of a picture. Drawing the picture
 * would send it, before anybody has read the answer. So a message fetches from another host only after a click.
 */
export function outsideMediaHost(uri: string, pageOrigin: string): string | null {
  let url: URL;
  try {
    url = new URL(uri.startsWith("//") ? `https:${uri}` : uri);
  } catch {
    return null;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return null;
  if (url.origin === pageOrigin || isLocalLoopbackHost(url.hostname)) return null;
  return url.host;
}

/** Second levels under which a country's registry gives out names, as in `example.co.kr`. */
const REGISTRY_SECOND_LEVELS = new Set(
  "ac co com ed edu go gob gov gouv ltd me mil ne net nom or org plc re sch".split(" "),
);

/**
 * The part of a host its owner registered. The icon beside a link is asked for by this name alone: the labels in front of it
 * are free text, and asking for them would tell the icon service, and the site's name server, what the answer says.
 */
export function registeredDomain(host: string): string {
  const labels = host.split(".");
  if (labels.length <= 2 || host.includes(":") || /^[\d.]+$/.test(host)) return host;
  const [secondLevel = "", topLevel = ""] = labels.slice(-2);
  const own = topLevel.length === 2 && REGISTRY_SECOND_LEVELS.has(secondLevel) ? 3 : 2;
  return labels.slice(-own).join(".");
}
