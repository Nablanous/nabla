import { describe, expect, it } from "vite-plus/test";

import { NABLA_FRAME_ANCESTORS_ENV } from "./nablaIdentity.ts";
import { DEV_RUNNER_HANDOFF_ENV } from "./nablaLiveInstallGuard.ts";
import {
  NABLA_APP_ORIGINS_ENV,
  NABLA_ENGINE_ENV_NAMES,
  NABLA_PROVIDER_LOGIN_READS_ENV,
  NABLA_SHELL_ENV_PREPARED_ENV,
  nablaEngineEnvironment,
  providerLoginReadsAllowed,
  takeNablaEngineEnvironment,
  withoutNablaVariables,
} from "./nablaProviderEnvironment.ts";
import {
  NABLA_CONNECT_DIRECT_MODE_ENV,
  NABLA_CONNECT_TUNNEL_SECRET_FILE_ENV,
  NABLA_REMOTE_LOGINS_ENV,
  NABLA_REMOTE_ORIGIN_ENV,
} from "./nablaRemoteAccess.ts";

describe("the engine's own NABLA_* names", () => {
  it("cover every name the engine reads, and nothing of the owner's", () => {
    expect(NABLA_ENGINE_ENV_NAMES).toContain(DEV_RUNNER_HANDOFF_ENV);
    expect(NABLA_ENGINE_ENV_NAMES).toContain(NABLA_FRAME_ANCESTORS_ENV);
    expect(NABLA_ENGINE_ENV_NAMES).toContain(NABLA_APP_ORIGINS_ENV);
    expect(NABLA_ENGINE_ENV_NAMES).toContain("NABLA_ENGINE_INSTANCE");
    expect(NABLA_ENGINE_ENV_NAMES).toContain(NABLA_REMOTE_ORIGIN_ENV);
    expect(NABLA_ENGINE_ENV_NAMES).toContain(NABLA_REMOTE_LOGINS_ENV);
    expect(NABLA_ENGINE_ENV_NAMES).toContain(NABLA_CONNECT_TUNNEL_SECRET_FILE_ENV);
    expect(NABLA_ENGINE_ENV_NAMES).toContain(NABLA_CONNECT_DIRECT_MODE_ENV);
    expect(NABLA_ENGINE_ENV_NAMES).toContain(NABLA_PROVIDER_LOGIN_READS_ENV);
    expect(NABLA_ENGINE_ENV_NAMES).toContain(NABLA_SHELL_ENV_PREPARED_ENV);
    expect(NABLA_ENGINE_ENV_NAMES).not.toContain("NABLA_VAULT");
    expect(NABLA_ENGINE_ENV_NAMES).not.toContain("NABLA_ROOT");
  });

  it("leave an environment without them, in any case, and keep the owner's", () => {
    const environment = {
      PATH: "/usr/bin",
      NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100",
      nabla_connection_key_file: "C:/nabla/engine.key",
      Nabla_Embed_Secret_File: "C:/nabla/embed.secret",
      NABLA_REMOTE_ORIGIN: "https://my-pc.my-tailnet.ts.net:8444",
      nabla_remote_logins: "synthetic-owner@example.com",
      NABLA_CONNECT_TUNNEL_SECRET_FILE: "C:/nabla/connect/tunnel-secret",
      nabla_connect_direct_mode: "private",
      NABLA_VAULT: "C:/vault",
      NABLAISH: "kept",
    };
    expect(withoutNablaVariables(environment)).toEqual({
      PATH: "/usr/bin",
      NABLA_VAULT: "C:/vault",
      NABLAISH: "kept",
    });
    expect(environment.NABLA_CONTROL_PLANE_URL).toBe("http://127.0.0.1:8100");
    const clean = { PATH: "/usr/bin", NABLA_VAULT: "C:/vault" };
    expect(withoutNablaVariables(clean)).toBe(clean);
  });

  it("move out of the environment they are taken from, into the values the engine reads", () => {
    const env: NodeJS.ProcessEnv = {
      PATH: "/usr/bin",
      NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100",
      nabla_agent_poll_seconds: "3",
      NABLA_REMOTE_ORIGIN: "https://my-pc.my-tailnet.ts.net:8444",
      Nabla_Remote_Logins: "synthetic-owner@example.com",
      NABLA_VAULT: "C:/vault",
    };
    takeNablaEngineEnvironment(env);

    expect(env).toEqual({ PATH: "/usr/bin", NABLA_VAULT: "C:/vault" });
    expect(nablaEngineEnvironment()).toEqual({
      NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100",
      NABLA_AGENT_POLL_SECONDS: "3",
      NABLA_REMOTE_ORIGIN: "https://my-pc.my-tailnet.ts.net:8444",
      NABLA_REMOTE_LOGINS: "synthetic-owner@example.com",
    });
  });
});

describe("providerLoginReadsAllowed", () => {
  it("is off under Nabla unless the owner turns it on, and on for an engine on its own", () => {
    const underNabla = { NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100" };
    expect(providerLoginReadsAllowed({})).toBe(true);
    expect(providerLoginReadsAllowed({ NABLA_CONTROL_PLANE_URL: "  " })).toBe(true);
    expect(providerLoginReadsAllowed(underNabla)).toBe(false);
    expect(providerLoginReadsAllowed({ ...underNabla, NABLA_PROVIDER_LOGIN_READS: "off" })).toBe(
      false,
    );
    expect(providerLoginReadsAllowed({ ...underNabla, NABLA_PROVIDER_LOGIN_READS: " On " })).toBe(
      true,
    );
    expect(providerLoginReadsAllowed({ ...underNabla, NABLA_PROVIDER_LOGIN_READS: "yes" })).toBe(
      false,
    );
  });

  it("reads what the server took at entry, and is a name no child sees", () => {
    const env: NodeJS.ProcessEnv = {
      NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100",
      nabla_provider_login_reads: "on",
    };
    takeNablaEngineEnvironment(env);
    expect(env).toEqual({});
    expect(providerLoginReadsAllowed()).toBe(true);
    takeNablaEngineEnvironment({ NABLA_CONTROL_PLANE_URL: "http://127.0.0.1:8100" });
    expect(providerLoginReadsAllowed()).toBe(false);
    takeNablaEngineEnvironment({});
    expect(providerLoginReadsAllowed()).toBe(true);
  });
});
