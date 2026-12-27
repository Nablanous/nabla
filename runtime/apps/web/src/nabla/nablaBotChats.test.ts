import { describe, expect, it } from "vite-plus/test";

import { readNablaBotChatsPayload } from "./nablaBotChats";

const chat = (botAvatarSrc: unknown) => ({ id: "chat-1", title: "Plan the week", botAvatarSrc });
const pictureOf = (src: unknown) => readNablaBotChatsPayload([chat(src)])[0]?.botAvatarSrc;
/** A picture file of this many bytes, as a data URL. */
const picture = (bytes: number) => `data:image/webp;base64,${"A".repeat(Math.ceil(bytes / 3) * 4)}`;

describe("the picture of a bot in the chat list", () => {
  it("is kept up to the 256 KB that Nabla accepts from a bot", () => {
    const largest = picture(256 * 1024);
    expect(pictureOf(largest)).toBe(largest);
  });

  it("is dropped when it is larger, or when it would be read from the web", () => {
    expect(pictureOf(picture(300 * 1024))).toBeNull();
    expect(pictureOf("https://example.com/bot.png")).toBeNull();
    expect(pictureOf(null)).toBeNull();
  });
});
