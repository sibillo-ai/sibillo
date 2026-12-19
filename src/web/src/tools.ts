// The assistant's tools, what applies to each for the user, and how a call was decided (AGT-002, UX-023, ADR-0090).
import { useQuery } from "@tanstack/react-query";
import type { TFunction } from "i18next";

import { api, unwrap, type ApprovalOutcome, type ApprovalRequest, type ApprovalScope, type ToolName } from "./api/client";

export const TOOLS = ["tools"] as const;

/** Every tool, with its classes and what applies to it for the user. */
export function useTools() {
  return useQuery({ queryKey: TOOLS, queryFn: async () => unwrap(await api.GET("/tools")).items });
}

/** The tools a tenant admin turned off: switched off and locked (CNV-013). */
export function useLockedTools(): Set<ToolName> {
  const tools = useTools();
  return new Set((tools.data ?? []).filter((tool) => tool.effective === "deny").map((tool) => tool.name));
}

/** A tool's label, or its own name for a tool without one, such as the output limits' (ADR-0090). */
export function toolLabel(t: TFunction, name: string): string {
  return t(`assistant.toolNames.${name}`, { defaultValue: name });
}

/** How a call was decided, in a few words (UX-023). */
export function outcomeLabel(t: TFunction, outcome: ApprovalOutcome, scope: ApprovalScope | null | undefined): string {
  if ((outcome === "approved" || outcome === "allowed") && scope === "conversation") return t("approvals.outcomes.inChat");
  if ((outcome === "approved" || outcome === "allowed") && scope === "turn") return t("approvals.outcomes.forTurn");
  return t(`approvals.outcomes.${outcome}`);
}

/** The tools of devices, whose approval names the device (UX-046). */
const DEVICE_TOOLS = new Set([
  "current_location",
  "take_photo",
  "pick_file",
  "device_run_command",
  "device_read_file",
  "device_write_file",
  "device_edit_file",
  "device_list_directory",
  "device_find_files",
  "device_search_text",
]);
const SANDBOX_COMMANDS = new Set(["run_command", "start_command"]);
const TASK_TOOLS = new Set(["propose_task", "update_task"]);

/**
 * What a call does and where its data goes, as an approval request says them, in the interface language
 * (I18N-001, UX-022): the client's own words for the tools Sibillo defines, and the server's for the others, such
 * as a remote MCP server's or a memory item's. `device` is the name of the device the call names, if any.
 */
export function approvalWords(
  t: TFunction,
  request: Pick<ApprovalRequest, "tool" | "arguments" | "destination"> & Partial<Pick<ApprovalRequest, "action" | "skill">>,
  device?: string,
): { action: string; destination: string } {
  const { tool, arguments: args } = request;
  if (DEVICE_TOOLS.has(tool) && device !== undefined) {
    return { action: t(`approvals.actions.${tool}`, { device }), destination: t("approvals.destinations.device", { device }) };
  }
  if (SANDBOX_COMMANDS.has(tool)) {
    const said = typeof args.description === "string" ? args.description : typeof args.purpose === "string" ? args.purpose : "";
    const action = t(`approvals.actions.${tool}`);
    // The description is the model's own: quoted as the assistant's, never as Sibillo's (ADR-0127).
    return { action: said ? t("approvals.actions.said", { action, said }) : action, destination: t("approvals.destinations.sandbox") };
  }
  if (tool === "web_search") return { action: t("approvals.actions.web_search"), destination: t("approvals.destinations.search") };
  if (tool === "read_page") {
    const address = typeof args.url === "string" ? args.url : "";
    let host = address;
    try {
      host = new URL(address).hostname || address;
    } catch {
      // Not an address: the server's words name it as given.
    }
    return { action: t("approvals.actions.read_page"), destination: t("approvals.destinations.page", { host }) };
  }
  if (TASK_TOOLS.has(tool)) return { action: t(`approvals.actions.${tool}`), destination: t("approvals.destinations.tasks") };
  if (tool === "save_skill" && request.skill) {
    return {
      action: t("approvals.actions.save_skill", { name: request.skill.name }),
      destination: t(request.skill.replaces ? "approvals.destinations.skillsReplacing" : "approvals.destinations.skills"),
    };
  }
  return { action: request.action ?? "", destination: request.destination };
}
