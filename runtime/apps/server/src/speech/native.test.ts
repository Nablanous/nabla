// @effect-diagnostics nodeBuiltinImport:off - verifies isolated native worker processes and their exit events.
import * as NodeFS from "node:fs";
import * as NodeOS from "node:os";
import * as NodePath from "node:path";
import * as NodeVM from "node:vm";

import { expect, it } from "vite-plus/test";

import { createSpeechAudio } from "./audio.ts";
import { loadNativeSpeechModel, speechLoadOptions } from "./native.ts";

const fixture = (transcribe: string, maxAudioMs = 0, supportsVocabulary = false) =>
  `data:text/javascript,${encodeURIComponent(`export const TranscribeModel = { load: async () => ({ capabilities: { supportsStreaming: false, maxAudioMs: ${maxAudioMs}, languages: ["en-US", "de-DE"] }, supports: (feature) => feature === "vocabulary" && ${supportsVocabulary}, transcribe: ${transcribe} }) };`)}`;

const fixtureWithUnrelatedIpcMessage = () =>
  `data:text/javascript,${encodeURIComponent(`
    process.send?.({ type: "unrelated-control-message" });
    export const TranscribeModel = {
      load: async () => ({ capabilities: { supportsStreaming: false }, supports: () => false, transcribe: async () => ({ text: "hello" }) }),
    };
  `)}`;

const streamingFixture = (feed: string, supportsVocabulary = false) =>
  `data:text/javascript,${encodeURIComponent(`
  export const TranscribeModel = { load: async () => ({
    capabilities: { supportsStreaming: true },
    supports: (feature) => feature === "vocabulary" && ${supportsVocabulary},
    createSession: () => ({
      dispose() {},
      stream: async (opts) => ({
        feed: ${feed},
        finalize: async () => {},
        text: { full: opts.vocabulary?.join(" / ") ?? opts.language ?? "hello world", committed: "hello ", tentative: "world" },
        reset() {},
      }),
    }),
  }) };
`)}`;

it("returns transcription from an isolated process and disposes it", async () => {
  const model = await loadNativeSpeechModel(
    "unused.gguf",
    new AbortController().signal,
    fixture("async (pcm) => ({ text: String(pcm[0]) })"),
  );
  try {
    expect(model.languages).toEqual(["en-US", "de-DE"]);
    expect(
      await model.transcribe(
        new Float32Array([0.25]),
        { timestamps: "none", language: "en" },
        false,
      ),
    ).toEqual({ text: "0.25" });
  } finally {
    await model.dispose();
  }
});

// The worker embeds these by source text, and a minified bundle renames module bindings.
it("evaluates the worker's embedded functions in an empty context", () => {
  const embedded = <T>(fn: T): T => NodeVM.runInNewContext(`(${String(fn)})`) as T;
  const audio = embedded(createSpeechAudio)({
    frameSamples: 512,
    filterSilence: false,
    nativeStreaming: false,
    longForm: false,
    maxAudioMs: 0,
  });
  audio.append(new Float32Array(512).fill(0.5));
  expect(audio.samples()).toBe(512);
  expect(embedded(speechLoadOptions)('gpu:["vulkan","gone"]', () => [])).toEqual({
    backend: "auto",
  });
});

it("loads a saved GPU the environment no longer has as Auto and a present one on its device", async () => {
  const backends = `data:text/javascript,${encodeURIComponent(`
    export const getAvailableBackends = () => [
      { deviceType: "cpu", kind: "cpu", name: "CPU" },
      { deviceType: "gpu", kind: "vulkan", deviceId: "0", name: "Vulkan0" },
    ];
    export const TranscribeModel = { load: async (_path, options) => ({
      backend: JSON.stringify(options), capabilities: { supportsStreaming: false }, supports: () => false,
    }) };
  `)}`;
  for (const [acceleration, backend, applied] of [
    ['gpu:["vulkan","gone"]', { backend: "auto" }, "auto"],
    [
      'gpu:["vulkan","0"]',
      { device: { deviceType: "gpu", kind: "vulkan", deviceId: "0", name: "Vulkan0" } },
      'gpu:["vulkan","0"]',
    ],
    ["cpu", { backend: "cpu" }, "cpu"],
  ] as const) {
    const model = await loadNativeSpeechModel(
      "unused.gguf",
      new AbortController().signal,
      backends,
      acceleration,
    );
    try {
      expect(JSON.parse(model.backend)).toEqual(backend);
      expect(model.acceleration).toBe(applied);
    } finally {
      await model.dispose();
    }
  }
});

// Placement other than the CPU fails, as a broken GPU driver does: with an error, or by taking
// the worker down. `gpu` is the only device the host lists.
const gpuFailing = (failure: string) =>
  `data:text/javascript,${encodeURIComponent(`
    export const getAvailableBackends = () => [{ deviceType: "gpu", kind: "vulkan", deviceId: "0", name: "Vulkan0" }];
    export const TranscribeModel = { load: async (_path, options) => {
      if (options.backend !== "cpu") ${failure};
      return { backend: "CPU", capabilities: { supportsStreaming: false }, supports: () => false };
    } };
  `)}`;

it("retries on the CPU when a saved GPU this host lacks ran as Auto and failed or crashed loading", async () => {
  for (const failure of ['throw new Error("GPU setup failed")', "process.exit(1)"]) {
    for (const acceleration of ['gpu:["vulkan","gone"]', "gpu:x"]) {
      const model = await loadNativeSpeechModel(
        "unused.gguf",
        new AbortController().signal,
        gpuFailing(failure),
        acceleration,
      );
      try {
        expect([model.backend, model.acceleration]).toEqual(["CPU", "cpu"]);
      } finally {
        await model.dispose();
      }
    }
  }
  // A GPU the host has, and the person chose, reports its failure instead.
  await expect(
    loadNativeSpeechModel(
      "unused.gguf",
      new AbortController().signal,
      gpuFailing("process.exit(1)"),
      'gpu:["vulkan","0"]',
    ),
  ).rejects.toThrow("Voice transcription stopped. Try again.");
});

it("probes generic vocabulary support and delivers ordered terms to offline inference", async () => {
  for (const supported of [false, true]) {
    const model = await loadNativeSpeechModel(
      "unused.gguf",
      new AbortController().signal,
      fixture("async (_pcm, options) => ({ text: JSON.stringify(options) })", 0, supported),
    );
    try {
      expect(model.supportsVocabulary).toBe(supported);
      const options = {
        timestamps: "none" as const,
        language: "en",
        ...(supported ? { vocabulary: ["Nabla", "GitHub"] } : {}),
      };
      const result = await model.transcribe(new Float32Array([0.25]), options, false);
      expect(JSON.parse(result.text)).toEqual(options);
    } finally {
      await model.dispose();
    }
  }
});

it("ignores IPC messages that do not belong to the speech protocol", async () => {
  const model = await loadNativeSpeechModel(
    "unused.gguf",
    new AbortController().signal,
    fixtureWithUnrelatedIpcMessage(),
  );
  try {
    await expect(
      model.transcribe(new Float32Array([0.25]), { timestamps: "none", language: "en" }, false),
    ).resolves.toEqual({ text: "hello" });
  } finally {
    await model.dispose();
  }
});

it("terminates hung native inference when the service shuts down", async () => {
  const controller = new AbortController();
  const model = await loadNativeSpeechModel(
    "unused.gguf",
    controller.signal,
    fixture("async () => { while (true) {} }"),
  );
  const pending = model.transcribe(
    new Float32Array([0.25]),
    {
      timestamps: "none",
      language: "en",
    },
    false,
  );
  const rejected = expect(pending).rejects.toThrow();
  controller.abort();
  await model.dispose();
  await rejected;
});

it("returns streaming previews and final text from an isolated process", async () => {
  const model = await loadNativeSpeechModel(
    "unused.gguf",
    new AbortController().signal,
    streamingFixture(
      "async () => ({ revision: 1, committedChanged: true, tentativeChanged: true })",
      true,
    ),
  );
  try {
    expect(model.supportsStreaming).toBe(true);
    await model.begin({ timestamps: "none" }, false);
    expect(await model.feed(new Float32Array(512).fill(0.25))).toEqual({
      revision: 1,
      text: { committed: "hello ", tentative: "world" },
    });
    expect(await model.finish()).toBe("hello world");
    await model.begin({ timestamps: "none", language: "fr" }, false);
    await model.reset();
    await model.begin({ timestamps: "none", language: "fr" }, false);
    await model.feed(new Float32Array(512));
    expect(await model.finish()).toBe("fr");
    await model.begin(
      { timestamps: "none", language: "fr", vocabulary: ["Nabla", "GitHub"] },
      false,
    );
    await model.feed(new Float32Array(512).fill(0.25));
    expect(await model.finish()).toBe("Nabla / GitHub");
  } finally {
    await model.dispose();
  }
});

it("kills a hung streaming feed without waiting for native cleanup", async () => {
  const controller = new AbortController();
  const model = await loadNativeSpeechModel(
    "unused.gguf",
    controller.signal,
    streamingFixture("async () => { while (true) {} }"),
  );
  await model.begin({ timestamps: "none" }, false);
  const rejected = expect(model.feed(new Float32Array(512).fill(0.25))).rejects.toThrow();
  controller.abort();
  await model.dispose();
  await rejected;
});

it("skips process exit teardown when the backend dies during native inference", async () => {
  const directory = NodeFS.mkdtempSync(
    NodePath.join(NodeOS.tmpdir(), "nabla-engine-speech-orphan-"),
  );
  const marker = NodePath.join(directory, "exit-teardown");
  // The exit hook stands in for native atexit teardown; the interval for the threadpool call.
  const model = await loadNativeSpeechModel(
    "unused.gguf",
    new AbortController().signal,
    streamingFixture(`async () => {
      const { writeFileSync } = process.getBuiltinModule("node:fs");
      process.once("exit", () => writeFileSync(${JSON.stringify(marker)}, "ran"));
      setInterval(() => {}, 1 << 30);
      process.disconnect();
      return await new Promise(() => {});
    }`),
  );
  try {
    await model.begin({ timestamps: "none" }, false);
    await expect(model.feed(new Float32Array(512).fill(0.25))).rejects.toThrow(
      "Voice transcription stopped. Try again.",
    );
    expect(
      NodeFS.existsSync(marker),
      "orphaned worker ran exit teardown while native inference was in flight",
    ).toBe(false);
  } finally {
    await model.dispose();
    NodeFS.rmSync(directory, { recursive: true, force: true });
  }
});

const vadFixture = ({
  streaming = false,
  failVad = false,
  failVadLoad = false,
  failAsr = false,
  maxAudioMs = 4000,
} = {}) =>
  `data:text/javascript,${encodeURIComponent(`
    const summarize = pcm => String(pcm.length) + ":" + pcm[0].toFixed(2) + ":" + pcm[pcm.length - 1].toFixed(2);
    export const TranscribeModel = { load: async (path, options) => {
      if (path === "vad.gguf") {
        if (${failVadLoad}) throw new Error("VAD unavailable");
        if (options.backend !== "cpu") throw new Error("VAD must use CPU");
        return { vadInfo: { sampleRate: 16000, frameSamples: 512 }, dispose() {},
          createVadSession: ({ nThreads }) => {
            if (nThreads !== 1) throw new Error("VAD thread count");
            let pending = []; let at = 0;
            const score = final => {
              const firstFrame = at;
              const probs = [];
              while (pending.length >= 512 || final && pending.length) {
                probs.push(pending[0] > 0.5 ? 0.9 : 0);
                pending.splice(0, 512); at++;
              }
              return { firstFrame, probs };
            };
            return { dispose() {}, streamReset: async () => { pending = []; at = 0; },
              streamFeed: async pcm => {
                if (${failVad} && pcm[0] < 0) throw new Error("VAD fixture failed");
                pending.push(...pcm); return score(false);
              },
              streamFlush: async () => score(true),
            };
          },
        };
      }
      return { backend: "CPU", supports: () => false,
        capabilities: { supportsStreaming: ${streaming}, maxAudioMs: ${maxAudioMs} },
        transcribe: async pcm => { if (${failAsr}) throw new Error("ASR fixture failed"); return { text: summarize(pcm) }; },
        createSession: () => {
          let all = [];
          return { dispose() {}, stream: async () => ({
            feed: async pcm => { all.push(...pcm); return { committedChanged: true }; },
            finalize: async () => {}, reset() { all = []; },
            get text() { const full = summarize(all); return { committed: full, tentative: "", full }; },
          }) };
        },
      };
    }};
  `)}`;

it("filters silence and preserves partial speech through the production worker and resets between recordings", async () => {
  for (const streaming of [false, true]) {
    const model = await loadNativeSpeechModel(
      "asr.gguf",
      new AbortController().signal,
      vadFixture({ streaming }),
      "cpu",
    );
    try {
      expect(
        await model.transcribe(new Float32Array(2000), { timestamps: "none" }, true, "vad.gguf"),
      ).toEqual({ text: "" });
      expect(
        await model.transcribe(
          new Float32Array([0.8, 0.6]),
          { timestamps: "none" },
          true,
          "vad.gguf",
        ),
      ).toEqual({ text: "2:0.80:0.60" });
      expect(
        await model.transcribe(new Float32Array(2000), { timestamps: "none" }, false, "vad.gguf"),
      ).toEqual({ text: "2000:0.00:0.00" });
      for (const cancel of [true, false]) {
        await model.begin({ timestamps: "none" }, true, "vad.gguf");
        await model.feed(new Float32Array(600));
        expect(await model.finish()).toBe("");
        await model.begin({ timestamps: "none" }, true, "vad.gguf");
        await model.feed(new Float32Array(511).fill(0.8));
        if (cancel) await model.reset();
        else expect(await model.finish()).toBe("511:0.80:0.80");
      }
    } finally {
      await model.dispose();
    }
  }
});

it("decodes complete stable chunks before Stop and returns the ordered final tail", async () => {
  const model = await loadNativeSpeechModel(
    "asr.gguf",
    new AbortController().signal,
    vadFixture(),
    "cpu",
  );
  try {
    await model.begin({ timestamps: "none" }, false, "vad.gguf");
    await model.feed(new Float32Array(16000).fill(0.1));
    await model.feed(new Float32Array(16000).fill(0.2));
    const update = await model.feed(new Float32Array(16000).fill(0.3));
    expect(update.text).toEqual({ committed: "32000:0.10:0.20", tentative: "" });
    await model.feed(new Float32Array([0.4, 0.5]));
    expect(await model.finish()).toBe("32000:0.10:0.20 16002:0.30:0.50");
  } finally {
    await model.dispose();
  }
});

it("preserves withheld audio on VAD failure while keeping ASR failures distinct", async () => {
  for (const streaming of [false, true]) {
    const model = await loadNativeSpeechModel(
      "asr.gguf",
      new AbortController().signal,
      vadFixture({ streaming, failVad: true }),
      "cpu",
    );
    try {
      await model.begin({ timestamps: "none" }, true, "vad.gguf");
      await model.feed(new Float32Array(512).fill(0.1));
      await model.feed(new Float32Array(512).fill(-0.2));
      expect(await model.finish()).toBe("1024:0.10:-0.20");
      await model.begin({ timestamps: "none" }, true, "vad.gguf");
      await model.feed(new Float32Array(512));
      expect(await model.finish()).toBe("");
    } finally {
      await model.dispose();
    }
  }
  const unavailable = await loadNativeSpeechModel(
    "asr.gguf",
    new AbortController().signal,
    vadFixture({ failVadLoad: true }),
    "cpu",
  );
  try {
    expect(
      await unavailable.transcribe(
        new Float32Array(2000).fill(0.1),
        { timestamps: "none" },
        true,
        "vad.gguf",
      ),
    ).toEqual({ text: "2000:0.10:0.10" });
  } finally {
    await unavailable.dispose();
  }
  const model = await loadNativeSpeechModel(
    "asr.gguf",
    new AbortController().signal,
    vadFixture({ failAsr: true }),
    "cpu",
  );
  try {
    await expect(
      model.transcribe(new Float32Array(512).fill(0.8), { timestamps: "none" }, true, "vad.gguf"),
    ).rejects.toThrow("ASR fixture failed");
  } finally {
    await model.dispose();
  }
});
