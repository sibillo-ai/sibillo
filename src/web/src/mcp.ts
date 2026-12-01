// Remote MCP servers: each user's own, with the tools they reviewed (UX-029, ADR-0099, ADR-0100, ADR-0157).
import { useQuery } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./api/client";

export type McpServer = Schemas["McpServer"];
export type McpServerTool = Schemas["McpServerTool"];
export type McpServerEventType = Schemas["McpServerEventType"];
export type McpServerAuth = Schemas["McpServerAuth"];
export type McpSettings = Schemas["McpSettings"];

export const MCP_SERVERS = ["mcp-servers"] as const;
export const MCP_SETTINGS = ["tenant", "mcp-settings"] as const;
// Separates a server's prefix from its tool's name; no tool of Sibillo has it (ADR-0099).
const SEPARATOR = "__";

/** A server as runs and tasks use it: its accepted tools and event types, and whether it is taken away. */
export interface UsableServer {
  id: string;
  name: string;
  prefix: string;
  host: string;
  auth: McpServerAuth;
  credential: McpServer["credential"];
  /** The household turned servers off, or a tool permission takes them away from the user (AGT-029). */
  denied: boolean;
  tools: { model_name: string; title: string | null; description: string | null }[];
  event_types: { name: string; description: string | null; input_schema: Record<string, unknown>; payload_schema: Record<string, unknown> | null }[];
}

/** The host of an address, which a server's calls reach. */
export function hostOf(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

/** Whether a server has accepted tools or event types that changed or are gone: it waits for its owner's review (AGT-028). */
export function needsReview(server: McpServer): boolean {
  return [...server.tools, ...server.event_types].some((item) => item.status === "changed" || item.status === "gone");
}

function usable(server: McpServer, denied: boolean): UsableServer {
  return {
    id: server.id,
    name: server.name,
    prefix: server.prefix,
    host: hostOf(server.url),
    auth: server.auth,
    credential: server.credential,
    denied,
    tools: server.tools.flatMap((tool) =>
      tool.status === "accepted" && tool.accepted ? [{ model_name: tool.model_name, title: tool.accepted.title, description: tool.accepted.description }] : [],
    ),
    event_types: server.event_types.flatMap((type) =>
      type.status === "accepted" && type.accepted
        ? [{ name: type.name, description: type.accepted.description, input_schema: type.accepted.input_schema, payload_schema: type.accepted.payload_schema }]
        : [],
    ),
  };
}

/** The user's servers, with every tool and event type for their review, and what the household decided. */
export function useMcpServerList() {
  return useQuery({ queryKey: MCP_SERVERS, queryFn: async () => unwrap(await api.GET("/mcp-servers")) });
}

/** The user's servers as runs and tasks use them. */
export function useMcpServers() {
  return useQuery({
    queryKey: MCP_SERVERS,
    queryFn: async () => unwrap(await api.GET("/mcp-servers")),
    select: (list) => list.items.map((server) => usable(server, !list.allowed || list.denied)),
  });
}

/** Whether the household's users may use servers, and its internal origins, for its admins (AGT-029, AGT-041). */
export function useMcpSettings() {
  return useQuery({ queryKey: MCP_SETTINGS, queryFn: async () => unwrap(await api.GET("/tenant/mcp-settings")) });
}

/** A server's tool, by the name the model calls it by: its title and its server's name, or `null` for another tool. */
export function useServerTool(name: string): { title: string; server: string } | null {
  const servers = useMcpServers();
  if (!name.includes(SEPARATOR)) return null;
  for (const server of servers.data ?? []) {
    if (!name.startsWith(`${server.prefix}${SEPARATOR}`)) continue;
    const tool = server.tools.find((item) => item.model_name === name);
    return { title: tool?.title ?? name.slice(server.prefix.length + SEPARATOR.length), server: server.name };
  }
  return null;
}

/** A prefix proposed from a server's name: lowercase letters and digits joined by single underscores (UX-029). */
export function proposedPrefix(name: string): string {
  const words = name
    .normalize("NFKD")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
    .split(" ")
    .filter((word) => word !== "");
  let prefix = words.join("_").slice(0, 20).replace(/_+$/, "");
  prefix = prefix.replace(/^[^a-z]+/, "");
  return prefix || "server";
}
