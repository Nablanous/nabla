import { expect, it, vi } from "vite-plus/test";
import { userEvent } from "vite-plus/test/browser";
import { createBrowserPcmCapture } from "./browserPcmCapture";
import { requestMicrophone } from "./requestMicrophone";

/** A microphone that hears a steady tone, and a destination that answers when it is told to. */
async function openTone() {
  // Browsers play and hear nothing before the person has touched the page.
  await userEvent.click(document.body);
  const context = new AudioContext();
  const sink = context.createMediaStreamDestination();
  const tone = context.createOscillator();
  tone.connect(sink);
  tone.start();
  const microphone = vi
    .spyOn(navigator.mediaDevices, "getUserMedia")
    .mockResolvedValue(sink.stream);
  const onLevel = vi.fn();
  const feed = vi.fn<(pcm: Float32Array) => void>();
  let answer!: () => void;
  let refuse!: (error: Error) => void;
  const destination = new Promise<void>((resolve, reject) => {
    answer = resolve;
    refuse = reject;
  });
  const capture = createBrowserPcmCapture(
    { getMicrophoneId: () => "", onLevel, onDurationLimit: vi.fn(), onError: vi.fn() },
    async () => {
      await destination;
      return {
        locale: "en",
        transcribe: async () => "",
        streaming: { feed, finish: async () => "", cancel: vi.fn() },
      };
    },
  );
  return {
    capture,
    feed,
    answer,
    refuse,
    track: sink.stream.getTracks()[0]!,
    /** Twenty levels are measured in a second, and sound is handed on every half second. */
    hears: (levels: number) =>
      vi.waitFor(() => expect(onLevel.mock.calls.length).toBeGreaterThan(levels), {
        timeout: 10_000,
      }),
    async [Symbol.asyncDispose]() {
      microphone.mockRestore();
      await context.close();
    },
  };
}

it("keeps what is said before the destination has answered", async () => {
  await using tone = await openTone();
  const abort = new AbortController();
  const preparing = tone.capture.transcriber.prepare({ signal: abort.signal });
  await tone.hears(12);
  expect(tone.feed).not.toHaveBeenCalled();
  tone.answer();
  await preparing;
  expect(tone.feed).toHaveBeenCalled();
  expect(tone.feed.mock.calls[0]![0].some((sample) => Math.abs(sample) > 0.5)).toBe(true);

  const heard = tone.feed.mock.calls.length;
  await tone.capture.recorder.prepareToRecordAsync(abort.signal);
  tone.capture.recorder.record({ forDuration: 300 });
  await tone.capture.recorder.stop();
  expect(tone.feed.mock.calls.length).toBeGreaterThan(heard);
  expect(tone.track.readyState).toBe("ended");
});

it("lets go of the microphone when the destination refuses", async () => {
  await using tone = await openTone();
  const abort = new AbortController();
  const preparing = tone.capture.transcriber.prepare({ signal: abort.signal });
  await tone.hears(0);
  tone.refuse(new Error("unavailable"));
  await expect(preparing).rejects.toThrow("unavailable");
  abort.abort();
  expect(tone.track.readyState).toBe("ended");
  expect(tone.feed).not.toHaveBeenCalled();
});

it("records from the chosen microphone, cancels an unanswered prompt, and stops a late stream", async () => {
  let grantPermission!: (media: MediaStream) => void;
  const permission = new Promise<MediaStream>((resolve) => {
    grantPermission = resolve;
  });
  using microphone = vi.spyOn(navigator.mediaDevices, "getUserMedia").mockReturnValue(permission);
  const capture = createBrowserPcmCapture(
    {
      getMicrophoneId: async () => "blue-yeti",
      onLevel: vi.fn(),
      onDurationLimit: vi.fn(),
      onError: vi.fn(),
    },
    async () => ({ locale: "en", transcribe: async () => "" }),
  );
  const abort = new AbortController();
  await capture.transcriber.prepare({ signal: abort.signal });
  const rejected = vi.fn();
  const preparing = capture.recorder.prepareToRecordAsync(abort.signal).catch(rejected);
  await vi.waitFor(() =>
    expect(microphone).toHaveBeenCalledExactlyOnceWith({
      audio: { deviceId: { exact: "blue-yeti" } },
    }),
  );
  abort.abort();
  const stop = vi.fn();
  try {
    await vi.waitFor(() => expect(rejected).toHaveBeenCalledWith(abort.signal.reason));
  } finally {
    grantPermission({ getTracks: () => [{ stop }] } as unknown as MediaStream);
    await preparing;
  }
  await vi.waitFor(() => expect(stop).toHaveBeenCalledOnce());
});

it("falls back to the system default when the saved microphone is gone, and reports other failures", async () => {
  const media = {} as MediaStream;
  using microphone = vi
    .spyOn(navigator.mediaDevices, "getUserMedia")
    .mockRejectedValueOnce(new DOMException("gone", "OverconstrainedError"))
    .mockResolvedValueOnce(media);
  await expect(requestMicrophone("blue-yeti")).resolves.toBe(media);
  expect(microphone).toHaveBeenLastCalledWith({ audio: true });

  const denied = new DOMException("denied", "NotAllowedError");
  microphone.mockRejectedValueOnce(denied);
  await expect(requestMicrophone("blue-yeti")).rejects.toBe(denied);
  expect(microphone).toHaveBeenCalledTimes(3);
});
