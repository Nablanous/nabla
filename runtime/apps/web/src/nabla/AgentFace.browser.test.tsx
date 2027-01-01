import "~/index.css";

import { EnvironmentId, nablaHarnessIconUrl, ProviderDriverKind } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";

import { makeTestNablaHost } from "../../test/nablaHost";
import { render } from "../../test/render";
import { Button } from "../components/ui/button";
import { usePrimaryEnvironmentId } from "../state/environments";
import { AgentFace, AgentModelLine, HarnessMark } from "./AgentFace";
import type { NablaAgentIdentity } from "./agentNames";
import { HarnessLogo } from "./harnessLogos";
import {
  setNablaHost,
  type NablaAgentIconProps,
  type NablaAgentMarkProps,
  type NablaHostViews,
  type NablaTeamIconProps,
} from "./native/host";

vi.mock("../state/environments", { spy: true });

const REVIEWER: NablaAgentIdentity = {
  agentId: "code_reviewer",
  name: "Reviewer",
  driverKind: ProviderDriverKind.make("codex"),
  kind: "agent",
  profileIcon: "review",
  profileColor: "teal",
  profileHead: "twin",
};

/** The page inside a Nabla that draws faces with `agentIcon`, and `views` besides. */
function insideNabla(
  agentIcon: NonNullable<NablaHostViews["agentIcon"]>,
  views: Partial<NablaHostViews> = {},
) {
  setNablaHost(
    makeTestNablaHost({
      views: { inbox: () => null, tasks: () => null, team: null, agentIcon, ...views },
    }),
  );
  return { [Symbol.dispose]: () => setNablaHost(null) };
}

it("asks Nabla for a specialized agent's face, also under a name this build does not know", async () => {
  const agentIcon = vi.fn((_props: NablaAgentIconProps) => <i data-host-face="" />);
  using _host = insideNabla(agentIcon);
  await using screen = await render(
    <AgentFace agent={{ ...REVIEWER, profileIcon: "astronaut" }} size={32} harness={false} />,
  );
  expect(agentIcon.mock.lastCall?.[0]).toEqual({
    agentId: "code_reviewer",
    driver: "codex",
    name: "Reviewer",
    profileIcon: "astronaut",
    profileColor: "teal",
    profileHead: "twin",
    size: 32,
    harness: false,
    away: false,
    fallback: expect.anything(),
  });
  const face = screen.container.querySelector(
    '[data-profile-icon="astronaut"][data-profile-head="twin"]',
  )!;
  expect(face.querySelector("[data-host-face]")).not.toBeNull();
  expect(face.getBoundingClientRect().width).toBe(32);

  // A team and Del keep marks of their own.
  await screen.rerender(
    <>
      <AgentFace agent={{ ...REVIEWER, kind: "team" }} size={32} />
      <AgentFace agent={{ ...REVIEWER, kind: "del" }} size={32} />
    </>,
  );
  expect(screen.container.querySelector("[data-host-face]")).toBeNull();
  expect(screen.container.querySelectorAll("[data-nabla-face] > svg")).toHaveLength(2);
});

it("draws a team with its agents' faces, and with a plain mark where Nabla has no picture of it", async () => {
  const crew = { ...REVIEWER, name: "Launch crew", kind: "team" as const, teamId: "launch" };
  const drawn = (container: Element) => [
    container.querySelectorAll("[data-team-picture]").length,
    container.querySelectorAll(".lucide-users").length,
  ];
  {
    await using ownPage = await render(<AgentFace agent={crew} size={36} />);
    expect(drawn(ownPage.container), "the engine's own page").toEqual([0, 1]);
  }
  const teamIcon = vi.fn((_props: NablaTeamIconProps) => <i data-team-picture="" />);
  using _host = insideNabla(() => null, { teamIcon });
  await using screen = await render(<AgentFace agent={crew} size={36} />);
  expect(teamIcon.mock.lastCall?.[0]).toEqual({ teamId: "launch", size: 36 });
  expect(drawn(screen.container)).toEqual([1, 0]);

  // A thread whose team was deleted knows no id.
  const { teamId: _gone, ...nameless } = crew;
  await screen.rerender(<AgentFace agent={nameless} size={36} />);
  expect(drawn(screen.container)).toEqual([0, 1]);
});

it("draws a team on another computer from the faces it brings along", async () => {
  const teamIcon = vi.fn((_props: NablaTeamIconProps) => <i data-team-picture="" />);
  using _host = insideNabla(() => null, { teamIcon });
  const { profileIcon, profileColor, profileHead } = REVIEWER;
  const faces = [{ agentId: "critic", driver: "codex", profileIcon, profileColor, profileHead }];
  const crew = { ...REVIEWER, kind: "team" as const, teamId: "launch", faces };
  await using screen = await render(<AgentFace agent={{ ...crew, away: true }} size={36} />);
  expect(teamIcon.mock.lastCall?.[0]).toEqual({ faces, size: 36 });
  expect(screen.container.querySelectorAll(".lucide-users")).toHaveLength(0);

  // Its own computer knows the team by its id.
  await screen.rerender(<AgentFace agent={crew} size={36} />);
  expect(teamIcon.mock.lastCall?.[0]).toEqual({ teamId: "launch", size: 36 });
});

it("says that an agent is on another computer, and draws no team of this one for a team there", async () => {
  const agentIcon = vi.fn((_props: NablaAgentIconProps) => <i data-host-face="" />);
  const teamIcon = vi.fn((_props: NablaTeamIconProps) => <i data-team-picture="" />);
  using _host = insideNabla(agentIcon, { teamIcon });
  await using screen = await render(
    <>
      <AgentFace agent={{ ...REVIEWER, away: true }} size={32} />
      <AgentFace agent={{ ...REVIEWER, kind: "team", teamId: "launch", away: true }} size={32} />
    </>,
  );
  expect(agentIcon.mock.lastCall?.[0]).toMatchObject({ agentId: "code_reviewer", away: true });
  expect(teamIcon).not.toHaveBeenCalled();
  expect(screen.container.querySelectorAll(".lucide-users")).toHaveLength(1);
});

it("draws nothing of this computer's agents for one that is on another", async () => {
  const here = EnvironmentId.make("here");
  vi.mocked(usePrimaryEnvironmentId).mockReturnValue(here);
  using stack = new DisposableStack();
  stack.defer(() => vi.mocked(usePrimaryEnvironmentId).mockReset());
  const agentIcon = vi.fn((_props: NablaAgentIconProps) => <i data-host-face="" />);
  const teamIcon = vi.fn((_props: NablaTeamIconProps) => <i data-team-picture="" />);
  const agentMark = vi.fn((_props: NablaAgentMarkProps) => <i data-maker="" />);
  stack.use(insideNabla(agentIcon, { teamIcon, agentMark }));
  const local = { ...REVIEWER, driverKind: ProviderDriverKind.make("localModel") };
  const on = (environmentId: EnvironmentId) => (
    <>
      <AgentFace agent={{ ...REVIEWER, environmentId }} size={32} />
      <AgentFace agent={{ ...REVIEWER, environmentId, kind: "team", teamId: "launch" }} size={32} />
      <HarnessMark agent={{ ...local, environmentId }} />
    </>
  );
  await using screen = await render(on(here));
  const drawn = () => [
    agentIcon.mock.lastCall?.[0].away,
    screen.container.querySelectorAll("[data-team-picture]").length,
    screen.container.querySelectorAll("[data-maker]").length,
    screen.container.querySelectorAll('[data-nabla-harness="localModel"]').length,
  ];
  expect(drawn()).toEqual([false, 1, 1, 1]);
  await screen.rerender(on(EnvironmentId.make("desk")));
  // Nabla draws the look it is given; the team's picture and the maker's logo it knows by id only.
  expect(drawn()).toEqual([true, 0, 0, 1]);
});

it("keeps a bot's eyes in place in a button, which sizes and pulls in its own icons", async () => {
  // Nabla lays the eyes over the whole face, from a layer under the button's utilities.
  const eyes =
    "@layer components { [data-eyes] { position: absolute; inset: 0; width: 100%; height: 100%; } }";
  using _host = insideNabla(({ size }) => (
    <span className="relative" style={{ width: size, height: size }}>
      <style>{eyes}</style>
      <svg data-eyes="" />
      <svg data-corner-logo="" style={{ width: 13, height: 13, margin: 1 }} />
    </span>
  ));
  await using screen = await render(
    <Button>
      <AgentFace agent={REVIEWER} size={24} />
      <svg data-own-icon="" />
    </Button>,
  );
  const rect = (selector: string) => {
    const { x, y, width, height } = screen.container
      .querySelector(selector)!
      .getBoundingClientRect();
    return { x, y, width, height };
  };
  expect(rect("[data-eyes]")).toEqual(rect("[data-nabla-face]"));
  expect(rect("[data-eyes]").width).toBe(24);
  expect(rect("[data-corner-logo]")).toMatchObject({ width: 13, height: 13 });
  expect(rect("[data-own-icon]").width, "the button still sizes its own icon").toBe(14);
});

it("draws an agent without a face as large as a default agent's logo in the same slot", async () => {
  using _host = insideNabla(({ fallback }) => <>{fallback}</>);
  await using screen = await render(<AgentFace agent={REVIEWER} size={32} />);
  const { width, height } = screen.container.querySelector("svg")!.getBoundingClientRect();
  // A thread row draws a default agent's logo at 22px in its 32px slot.
  expect([width, height]).toEqual([22, 22]);
});

it("stands in for the face with the base's logo, else a bot, on a page without a host", async () => {
  await using screen = await render(<AgentFace agent={REVIEWER} size={24} />);
  expect(screen.container.querySelector("svg")).not.toBeNull();
  expect(screen.container.querySelector(".lucide-bot")).toBeNull();
  await screen.rerender(<AgentFace agent={{ ...REVIEWER, driverKind: null }} size={24} />);
  expect(screen.container.querySelector(".lucide-bot")).not.toBeNull();
});

it("shows a harness's logo for a specialized agent only", async () => {
  await using screen = await render(<HarnessMark agent={REVIEWER} />);
  const mark = screen.container.querySelector('[data-nabla-harness="codex"]')!;
  expect(mark.getAttribute("aria-hidden")).toBe("true");
  expect(mark.querySelector("svg")!.getBoundingClientRect().width).toBe(12);

  for (const agent of [
    null,
    { ...REVIEWER, kind: "team" as const },
    { ...REVIEWER, kind: "del" as const },
    { ...REVIEWER, driverKind: null },
    { ...REVIEWER, driverKind: ProviderDriverKind.make("someday") },
  ]) {
    await screen.rerender(<HarnessMark agent={agent} />);
    expect(screen.container.querySelector("svg, [data-nabla-harness]")).toBeNull();
  }
});

it("shows DeepSeek for an agent on it, not the driver it shares with other coding agents", async () => {
  const agentIcon = vi.fn((props: NablaAgentIconProps) => <>{props.fallback}</>);
  using _host = insideNabla(agentIcon);
  const acp = { ...REVIEWER, driverKind: ProviderDriverKind.make("acpRegistry") };
  await using screen = await render(
    <>
      <AgentFace agent={{ ...acp, harness: "dsh" }} size={32} />
      <HarnessMark agent={{ ...acp, harness: "dsh" }} />
      <HarnessLogo iconUrl={nablaHarnessIconUrl("dsh")!} className="size-3" />
    </>,
  );
  // Nabla knows the agent's base by its own id, and draws that one's logo on the face.
  expect(agentIcon.mock.lastCall?.[0].driver).toBe("dsh");
  const drawn = [...screen.container.querySelectorAll("svg")].map((svg) => svg.innerHTML);
  expect(drawn).toHaveLength(3);
  expect(new Set(drawn).size, "one logo in the face, the mark and the settings").toBe(1);
  expect(screen.container.querySelector('[data-nabla-harness="dsh"]')).not.toBeNull();

  // The harness counts for that driver only: an older row may still say one.
  await screen.rerender(<HarnessMark agent={{ ...REVIEWER, harness: "dsh" }} />);
  expect(screen.container.querySelector('[data-nabla-harness="codex"]')).not.toBeNull();
});

it("asks Nabla for the maker's logo of an agent on a model of the person's own", async () => {
  const agentMark = vi.fn((props: NablaAgentMarkProps) => (
    <svg data-maker="" width={props.size} height={props.size} />
  ));
  using _host = insideNabla(() => null, { agentMark });
  const local = { ...REVIEWER, driverKind: ProviderDriverKind.make("localModel") };
  await using screen = await render(
    <Button>
      <HarnessMark agent={local} />
      <HarnessMark agent={REVIEWER} />
    </Button>,
  );
  expect(agentMark.mock.lastCall?.[0]).toEqual({
    agentId: "code_reviewer",
    driver: "localModel",
    size: 12,
  });
  const marks = [...screen.container.querySelectorAll("[data-nabla-harness]")];
  expect(marks.map((mark) => mark.querySelectorAll("[data-maker]").length)).toEqual([1, 0]);
  expect(
    marks.map((mark) => mark.getBoundingClientRect().width),
    "a button leaves the mark its own room",
  ).toEqual([12, 12]);
});

it("wraps a long name and keeps the harness's logo inside its line", async () => {
  const name = "Reviewer of every migration script in the monorepo";
  await using screen = await render(
    <div style={{ width: 120 }}>
      <AgentModelLine agent={{ ...REVIEWER, name }} model={null} />
    </div>,
  );
  const line = screen.container.firstElementChild!.getBoundingClientRect();
  const mark = screen.container.querySelector("[data-nabla-harness]")!.getBoundingClientRect();
  expect(mark.width).toBe(12);
  expect(mark.right).toBeLessThanOrEqual(line.right);
});
