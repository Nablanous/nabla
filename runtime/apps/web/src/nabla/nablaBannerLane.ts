import { THREAD_DETAILS_CARD_GAP } from "../components/chat/threadDetailsCardLayout";

/**
 * Where the chat's banner lane ends, from the canvas's right edge: before the thread details card
 * while that card floats on the canvas, so the card never covers a banner's text or its dismiss
 * button; otherwise where the chat lane ends.
 */
export function nablaBannerLaneInsetEnd(input: {
  readonly containerWidth: number;
  /** The chat lane's own end inset (`--chat-lane-inset-end`). */
  readonly laneInsetEnd: number;
  /** The floating card's left edge in the canvas, or null while no card floats there. */
  readonly detailsCardLeft: number | null;
}): number {
  if (input.detailsCardLeft === null) return input.laneInsetEnd;
  return Math.max(
    input.laneInsetEnd,
    input.containerWidth - input.detailsCardLeft + THREAD_DETAILS_CARD_GAP,
  );
}
