import { nablaMessageWords } from "@nabla-engine/contracts";
import type { ProviderAdapterV2TurnMessage } from "@nabla-engine/provider-core/server/ProviderAdapter";

type SteerWriter = Pick<
  ProviderAdapterV2TurnMessage,
  "createdBy" | "creationSource" | "scheduledTaskId" | "senderThreadId"
>;

/** Whether the person typed this message in the app, rather than an agent, a routine or the server. */
const typedByPerson = (message: SteerWriter): boolean =>
  message.createdBy === "user" &&
  (message.creationSource === "web" || message.creationSource === "mobile") &&
  message.scheduledTaskId === undefined &&
  message.senderThreadId === undefined;

/**
 * When Claude reads a message that joins a running turn. "now" stops the work in hand, which also
 * takes away an open approval or question and cuts a running MCP call, so only the person's own
 * words get it. Every other message is "next": Claude reads it after the step it is on.
 */
export const claudeSteerPriority = (message: SteerWriter): "now" | "next" =>
  typedByPerson(message) ? "now" : "next";

/** How much of another writer's message the notice below repeats; its row in the chat has it all. */
const NOTICE_WORDS = 200;

/** What the chat says when a provider did not confirm reading a steer before its turn was cut. */
export const unreadSteerNotice = (
  message: SteerWriter & Pick<ProviderAdapterV2TurnMessage, "text">,
  provider = "Claude",
  cutBy: "stop" | "restart" = "stop",
): { readonly title: string; readonly message: string } => {
  const before = cutBy === "stop" ? "before Stop" : "before Nabla restarted";
  if (typedByPerson(message)) {
    return {
      title: "Steer delivery not confirmed",
      message: `${provider} did not confirm reading your steer ${before}. It may not have been delivered. Resend it if needed: "${message.text}"`,
    };
  }
  const words = Array.from(nablaMessageWords(message).replace(/\s+/gu, " ").trim());
  const start =
    words.length > NOTICE_WORDS ? `${words.slice(0, NOTICE_WORDS).join("")}…` : words.join("");
  return {
    title: "Message delivery not confirmed",
    message: `${provider} did not confirm reading this message ${before}. It may not have been delivered: "${start}"`,
  };
};
