import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import type { NablaProjectCreated } from "./native/payloads";
import {
  NABLA_PROJECT_ADD_TIMEOUT_MS,
  NABLA_PROJECT_ADDED_TOAST,
  makeNablaProjectAdder,
} from "./nablaProjectAdd.logic";

interface Project {
  readonly id: string;
}

const CREATED: NablaProjectCreated = { projectId: "proj_1", workspaceRoot: "/home/me/app" };

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function setup(input: {
  readonly listedNow?: Project | null;
  readonly listedLater?: Promise<Project | null>;
  readonly opens?: boolean;
}) {
  const calls = {
    register: vi.fn(async (_environmentId: string, _root: string): Promise<void> => undefined),
    openNewDraft: vi.fn((_project: Project) => undefined),
    notify: vi.fn((_title: string) => undefined),
    waits: [] as number[],
    requestIds: [] as string[],
  };
  const adder = makeNablaProjectAdder<Project>({
    openNablaSource: (_source, requestId) => {
      calls.requestIds.push(requestId);
      return input.opens ?? true;
    },
    engineEnvironment: async () => "env-1",
    listedProject: async (_created, _environmentId, timeoutMs) => {
      calls.waits.push(timeoutMs);
      if (timeoutMs === 0) return input.listedNow ?? null;
      return (await input.listedLater) ?? null;
    },
    register: calls.register,
    openNewDraft: calls.openNewDraft,
    notify: calls.notify,
  });
  const reply = (overrides: Partial<NablaProjectCreated> = {}): NablaProjectCreated => ({
    ...CREATED,
    ...(calls.requestIds.at(-1) === undefined ? {} : { requestId: calls.requestIds.at(-1)! }),
    ...overrides,
  });
  return { adder, calls, reply };
}

describe("makeNablaProjectAdder", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("ignores a created project that no Source asked Nabla for", async () => {
    const { adder, calls } = setup({ listedNow: { id: "p" } });
    await adder.created({ ...CREATED, requestId: "project-add-1" });
    expect(calls.openNewDraft).not.toHaveBeenCalled();
    expect(calls.notify).not.toHaveBeenCalled();
    expect(calls.waits).toEqual([]);
  });

  it("opens a new draft in a project the shell names, without taking a waiting row's answer", async () => {
    const { adder, calls, reply } = setup({ listedNow: { id: "p" } });
    const target = { pickProject: vi.fn((_project: Project) => undefined) };
    adder.request("local", target);
    await adder.open(CREATED);
    expect(calls.openNewDraft).toHaveBeenCalledExactlyOnceWith({ id: "p" });
    expect(target.pickProject).not.toHaveBeenCalled();
    await adder.created(reply());
    expect(target.pickProject).toHaveBeenCalledExactlyOnceWith({ id: "p" });
    expect(calls.openNewDraft).toHaveBeenCalledTimes(1);
  });

  it("adds the folder of a named project the engine does not know", async () => {
    const later = deferred<Project | null>();
    const { adder, calls } = setup({ listedLater: later.promise });
    const opened = adder.open(CREATED);
    await vi.waitFor(() =>
      expect(calls.register).toHaveBeenCalledExactlyOnceWith("env-1", "/home/me/app"),
    );
    later.resolve({ id: "new" });
    await opened;
    expect(calls.openNewDraft).toHaveBeenCalledExactlyOnceWith({ id: "new" });
  });

  it("moves the draft whose picker named a project of Nabla's there, opening no new one", async () => {
    const later = deferred<Project | null>();
    const { adder, calls } = setup({ listedLater: later.promise });
    const target = { pickProject: vi.fn((_project: Project) => undefined) };
    const opened = adder.open(CREATED, target);
    await vi.waitFor(() => expect(calls.register).toHaveBeenCalledTimes(1));
    later.resolve({ id: "new" });
    await opened;
    expect(target.pickProject).toHaveBeenCalledExactlyOnceWith({ id: "new" });
    expect(calls.openNewDraft).not.toHaveBeenCalled();
  });

  it("keeps nothing pending when the shell was not asked", async () => {
    const { adder, calls, reply } = setup({ listedNow: { id: "p" }, opens: false });
    adder.request("local", null);
    await adder.created(reply());
    expect(calls.openNewDraft).not.toHaveBeenCalled();
  });

  it("moves the draft that asked to a project the engine already lists, adding nothing", async () => {
    const project = { id: "engine-project" };
    const { adder, calls, reply } = setup({ listedNow: project });
    const pickProject = vi.fn((_project: Project) => undefined);
    adder.request("new", { pickProject });
    await adder.created(reply());
    expect(pickProject).toHaveBeenCalledWith(project);
    expect(calls.register).not.toHaveBeenCalled();
    expect(calls.openNewDraft).not.toHaveBeenCalled();
    // One message, one answer.
    await adder.created(reply());
    expect(pickProject).toHaveBeenCalledTimes(1);
  });

  it("adds a folder the engine does not know, shows it adding, then opens a new draft there", async () => {
    const later = deferred<Project | null>();
    const { adder, calls, reply } = setup({ listedLater: later.promise });
    const registered = deferred<void>();
    calls.register.mockImplementation(async () => registered.resolve());
    const changes = vi.fn();
    adder.subscribe(changes);
    adder.request("url", null);
    const done = adder.created(reply());
    await registered.promise;
    expect(calls.register).toHaveBeenCalledWith("env-1", "/home/me/app");
    expect(adder.isAdding()).toBe(true);
    expect(calls.waits).toEqual([0, NABLA_PROJECT_ADD_TIMEOUT_MS]);
    later.resolve({ id: "registered" });
    await done;
    expect(calls.openNewDraft).toHaveBeenCalledWith({ id: "registered" });
    expect(adder.isAdding()).toBe(false);
    expect(changes).toHaveBeenCalledTimes(2);
  });

  it("only tells the person to pick it when the engine never lists it", async () => {
    const { adder, calls, reply } = setup({ listedLater: Promise.resolve(null) });
    const pickProject = vi.fn((_project: Project) => undefined);
    adder.request("github", { pickProject });
    await adder.created(reply({ projectId: "proj_1", workspaceRoot: null }));
    expect(calls.register).not.toHaveBeenCalled();
    expect(pickProject).not.toHaveBeenCalled();
    expect(calls.notify).toHaveBeenCalledWith(NABLA_PROJECT_ADDED_TOAST);
    expect(adder.isAdding()).toBe(false);
  });

  it("gives up after the deadline even when adding the folder never answers", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { adder, calls, reply } = setup({ listedLater: new Promise<never>(() => undefined) });
    calls.register.mockImplementation(() => new Promise<never>(() => undefined));
    const pickProject = vi.fn((_project: Project) => undefined);
    adder.request("local", { pickProject });
    const done = adder.created(reply());
    await vi.advanceTimersByTimeAsync(NABLA_PROJECT_ADD_TIMEOUT_MS - 1);
    expect(calls.register).toHaveBeenCalledWith("env-1", "/home/me/app");
    expect(adder.isAdding()).toBe(true);
    expect(calls.notify).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    await done;
    expect(calls.notify).toHaveBeenCalledWith(NABLA_PROJECT_ADDED_TOAST);
    expect(pickProject).not.toHaveBeenCalled();
    expect(adder.isAdding()).toBe(false);
  });

  it("ignores a stale created reply from an earlier request after a second request starts", async () => {
    const requestIds: string[] = [];
    const pickA = vi.fn((_project: Project) => undefined);
    const pickB = vi.fn((_project: Project) => undefined);
    const adder = makeNablaProjectAdder<Project>({
      openNablaSource: (_source, requestId) => {
        requestIds.push(requestId);
        return true;
      },
      engineEnvironment: async () => "env-1",
      listedProject: async (created, _environmentId, timeoutMs) =>
        timeoutMs === 0 ? { id: created.projectId } : null,
      register: async () => undefined,
      openNewDraft: () => undefined,
      notify: () => undefined,
    });
    adder.request("local", { pickProject: pickA });
    adder.request("local", { pickProject: pickB });
    const reqA = requestIds[0]!;
    const reqB = requestIds[1]!;
    // Untracked or stale reply from request A must not consume request B.
    await adder.created({ projectId: "proj_untagged", workspaceRoot: "/home/me/u" });
    await adder.created({ projectId: "proj_a", workspaceRoot: "/home/me/a", requestId: reqA });
    expect(pickA).not.toHaveBeenCalled();
    expect(pickB).not.toHaveBeenCalled();
    await adder.created({ projectId: "proj_b", workspaceRoot: "/home/me/b", requestId: reqB });
    expect(pickA).not.toHaveBeenCalled();
    expect(pickB).toHaveBeenCalledWith({ id: "proj_b" });
  });

  it("lets a newer request's project win over an older one still being listed", async () => {
    const first = deferred<Project | null>();
    const projects = [first.promise, Promise.resolve({ id: "second" })];
    const requestIds: string[] = [];
    const pickFirst = vi.fn((_project: Project) => undefined);
    const pickSecond = vi.fn((_project: Project) => undefined);
    const adder = makeNablaProjectAdder<Project>({
      openNablaSource: (_source, requestId) => {
        requestIds.push(requestId);
        return true;
      },
      engineEnvironment: async () => "env-1",
      listedProject: async (_created, _environmentId, timeoutMs) =>
        timeoutMs === 0 ? null : await projects.shift()!,
      register: async () => undefined,
      openNewDraft: () => undefined,
      notify: () => undefined,
    });
    adder.request("local", { pickProject: pickFirst });
    const older = adder.created({ ...CREATED, requestId: requestIds[0]! });
    adder.request("local", { pickProject: pickSecond });
    await adder.created({
      projectId: "proj_2",
      workspaceRoot: "/home/me/other",
      requestId: requestIds[1]!,
    });
    first.resolve({ id: "first" });
    await older;
    expect(pickSecond).toHaveBeenCalledWith({ id: "second" });
    expect(pickFirst).not.toHaveBeenCalled();
    expect(adder.isAdding()).toBe(false);
  });
});
