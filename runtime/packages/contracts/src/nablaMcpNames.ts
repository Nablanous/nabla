// Legacy team tool name map and argument normalizer kept in a small leaf module so browser
// bundles do not pull server-only MCP schemas from nablaMcp.ts / orchestratorMcp.ts.
export const LEGACY_NABLA_TEAM_TOOLS: ReadonlyMap<string, string> = new Map([
  ["nabla_squads_list", "nabla_teams_list"],
  ["nabla_squad_run", "nabla_team_run"],
  ["nabla_build_squad", "nabla_build_team"],
]);

export function teamToolArguments(
  name: string,
  input: Record<string, unknown>,
): Record<string, unknown> {
  switch (name) {
    case "nabla_build_team":
    case "nabla_build_squad": {
      const workflow = input.workflow;
      return {
        ...input,
        ...(input.mode === "team" ? { mode: "dynamic" } : {}),
        ...(workflow &&
        typeof workflow === "object" &&
        "mode" in workflow &&
        workflow.mode === "fixed"
          ? { workflow: { ...workflow, mode: "workflow" } }
          : {}),
      };
    }
    case "nabla_build_workflow":
      return input.mode === "fixed" ? { ...input, mode: "workflow" } : input;
    case "nabla_build_summary": {
      if (!Object.hasOwn(input, "squad")) return input;
      const { squad, ...rest } = input;
      return { team: squad, ...rest };
    }
    case "nabla_team_run":
    case "nabla_squad_run":
    case "nabla_routine_create":
    case "nabla_routine_update": {
      if (!Object.hasOwn(input, "squadId")) return input;
      const { squadId, ...rest } = input;
      return { teamId: squadId, ...rest };
    }
    case "nabla_memory_read":
    case "nabla_memory_forget": {
      if (!Object.hasOwn(input, "id")) return input;
      const { id, ...rest } = input;
      return { entryId: id, ...rest };
    }
    case "nabla_tasks_list": {
      const result = { ...input };
      if (result.kind === "squad") result.kind = "team";
      for (const key of ["manager", "executor"]) {
        const ref = result[key];
        if (typeof ref === "string" && ref.startsWith("squad:"))
          result[key] = `team:${ref.slice(6)}`;
      }
      return result;
    }
    default:
      return input;
  }
}
