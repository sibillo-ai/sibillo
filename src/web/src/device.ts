// The web app as a connected device of its user (DEV-002, DEV-006, DEV-008, UX-046, ADR-0147).
//
// While the app is visible it opens the device connection, a WebSocket to the instance, and is the MCP server of
// it (specs/contracts/device-protocol.md): it answers `initialize` and `tools/list`, reports its status, and runs the
// calls the user approved. A photo or a file needs a press on the device: when the user approves such a call here,
// the same press opens the camera or the file picker, and what they chose waits for the call; a call approved
// elsewhere is shown here, with a button that opens it.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";

import { API_BASE, api, unwrap, type Schemas } from "./api/client";

type Device = Schemas["Device"];
type Tool = "current_location" | "take_photo" | "pick_file";

const KIND = "sibillo-web";
const VERSION = "1";
const STATUS_SECONDS = 60;
const RETRY_FIRST_SECONDS = 1;
const RETRY_LAST_SECONDS = 30;
const LOCATION_SECONDS = 20;
// Close codes of the device protocol.
const REVOKED = 4401;
const REPLACED = 4409;

export const DEVICES = ["devices"] as const;

/** The tools a browser offers, as the instance defines them; the descriptions are not read (DEV-004). */
const TOOLS = [
  { name: "current_location", description: "Where this device is.", inputSchema: { type: "object" } },
  { name: "take_photo", description: "A photo taken with this device.", inputSchema: { type: "object" } },
  { name: "pick_file", description: "A file picked on this device.", inputSchema: { type: "object" } },
];

/** A call the device received that waits for the user's press: a photo or a file (UX-046). */
export interface AskedCall {
  id: string;
  tool: Exclude<Tool, "current_location">;
  accept: string[];
}

interface McpMessage {
  jsonrpc?: string;
  id?: string | number;
  method?: string;
  params?: Record<string, unknown>;
  result?: unknown;
}

type ToolResult = Record<string, unknown>;

// What the user chose when approving here, by the call's ID, until the call reaches the device.
const prepared = new Map<string, Promise<File | null>>();
let asked: AskedCall[] = [];
const listeners = new Set<() => void>();

function changed() {
  for (const listener of listeners) listener();
}

/** The calls that wait here for the user's press, oldest first. */
export function useAskedCalls(): AskedCall[] {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => asked,
  );
}

/** The user's devices, as the instance lists them, and the origin the device connection accepts. */
export function useDeviceList() {
  return useQuery({ queryKey: DEVICES, queryFn: async () => unwrap(await api.GET("/me/devices")) });
}

/** The user's devices. */
export function useDevices() {
  const list = useDeviceList();
  return { ...list, data: list.data?.items };
}

/** This browser's own device. */
export function useThisDevice(): Device | undefined {
  return useDevices().data?.find((device) => device.current);
}

/** Open the camera or the file picker, within the press that asks: its file, or null when the user cancels. */
export function choose(tool: AskedCall["tool"], accept: string[] = []): Promise<File | null> {
  const input = document.createElement("input");
  input.type = "file";
  if (tool === "take_photo") {
    input.accept = "image/*";
    input.setAttribute("capture", "environment");
  } else if (accept.length > 0) {
    input.accept = accept.join(",");
  }
  const chosen = new Promise<File | null>((resolve) => {
    input.addEventListener("change", () => resolve(input.files?.[0] ?? null), { once: true });
    input.addEventListener("cancel", () => resolve(null), { once: true });
  });
  input.click();
  return chosen;
}

/** The user approved, here, a call to this device that needs a press: open the picker with the same press. */
export function prepareWithApproval(toolCallId: string, tool: AskedCall["tool"], accept: string[]) {
  prepared.set(toolCallId, choose(tool, accept));
}

function text(said: string): ToolResult {
  return { isError: true, content: [{ type: "text", text: said }] };
}

async function base64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  const step = 0x8000;
  for (let start = 0; start < bytes.length; start += step) binary += String.fromCharCode(...bytes.subarray(start, start + step));
  return btoa(binary);
}

async function fileResult(tool: AskedCall["tool"], file: File | null): Promise<ToolResult> {
  if (!file) return text("declined");
  const data = await base64(file);
  if (tool === "take_photo") {
    const mimeType = ["image/jpeg", "image/png", "image/webp"].includes(file.type) ? file.type : "image/jpeg";
    return { content: [{ type: "image", data, mimeType }] };
  }
  return { content: [{ type: "resource", resource: { uri: `file:///${encodeURIComponent(file.name)}`, mimeType: file.type || "application/octet-stream", blob: data } }] };
}

function locate(): Promise<ToolResult> {
  return new Promise((resolve) => {
    if (!("geolocation" in navigator)) {
      resolve(text("unavailable"));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (position) =>
        resolve({
          content: [{ type: "text", text: JSON.stringify({ latitude: position.coords.latitude, longitude: position.coords.longitude }) }],
          structuredContent: {
            latitude: position.coords.latitude,
            longitude: position.coords.longitude,
            accuracy_m: position.coords.accuracy,
            measured_at: new Date(position.timestamp).toISOString(),
          },
        }),
      (error) => resolve(text(error.code === error.PERMISSION_DENIED ? "permission_denied" : "unavailable")),
      { enableHighAccuracy: true, timeout: LOCATION_SECONDS * 1000, maximumAge: 60_000 },
    );
  });
}

/** The operating system and the browser, as the user agent tells them. */
function platform(): { os: string; browser: string } {
  const agent = navigator.userAgent;
  const os = /Android/.test(agent) ? "Android" : /iPhone|iPad|iPod/.test(agent) ? "iOS" : /Windows/.test(agent) ? "Windows" : /Mac OS X/.test(agent) ? "macOS" : /CrOS/.test(agent) ? "ChromeOS" : /Linux/.test(agent) ? "Linux" : "";
  const found = /(Edg|OPR|Firefox|Chrome|Version)\/(\d+)/.exec(agent);
  const names: Record<string, string> = { Edg: "Edge", OPR: "Opera", Version: "Safari" };
  const browser = found ? `${names[found[1] ?? ""] ?? found[1]} ${found[2]}` : "";
  return { os, browser };
}

interface BatteryManager {
  level: number;
  charging: boolean;
}

async function status(): Promise<Record<string, unknown>> {
  const { os, browser } = platform();
  const reported: Record<string, unknown> = { kind: KIND, version: VERSION, os, browser, visible: document.visibilityState === "visible" };
  const getBattery = (navigator as Navigator & { getBattery?: () => Promise<BatteryManager> }).getBattery;
  if (getBattery) {
    try {
      const battery = await getBattery.call(navigator);
      reported.battery = { level: battery.level, charging: battery.charging };
    } catch {
      // Not offered: the status says nothing of it.
    }
  }
  return reported;
}

/** One device connection, while the app is visible. */
class Connection {
  private socket: WebSocket | null = null;
  private timer: number | null = null;
  private retry: number | null = null;
  private delay = RETRY_FIRST_SECONDS;
  private stopped = false;
  private replaced = false;

  start() {
    this.stopped = false;
    if (this.socket || this.retry !== null) return;
    if (document.visibilityState !== "visible") return;
    const address = new URL(`${API_BASE}/devices/connect`, window.location.href);
    address.protocol = address.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(address, "mcp");
    this.socket = socket;
    socket.addEventListener("message", (event: MessageEvent<string>) => void this.received(event.data));
    socket.addEventListener("open", () => {
      this.delay = RETRY_FIRST_SECONDS;
    });
    socket.addEventListener("close", (event) => {
      this.socket = null;
      if (this.timer !== null) window.clearInterval(this.timer);
      this.timer = null;
      // A revoked session stops; a connection another tab replaced waits until this one is visible again.
      if (event.code === REVOKED) this.stopped = true;
      if (event.code === REPLACED) this.replaced = true;
      if (!this.stopped && !this.replaced) this.later();
    });
  }

  /** Close while the app is hidden, so that "online" means the user can act on the device (ADR-0147). */
  stop() {
    this.stopped = true;
    if (this.retry !== null) window.clearTimeout(this.retry);
    this.retry = null;
    this.socket?.close(1000);
    this.socket = null;
  }

  visible() {
    this.replaced = false;
    this.start();
  }

  private later() {
    const jitter = Math.random() * this.delay * 0.3;
    this.retry = window.setTimeout(() => {
      this.retry = null;
      this.start();
    }, (this.delay + jitter) * 1000);
    this.delay = Math.min(this.delay * 2, RETRY_LAST_SECONDS);
  }

  private send(message: McpMessage) {
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify({ jsonrpc: "2.0", ...message }));
  }

  private async report() {
    this.send({ method: "notifications/sibillo/status", params: await status() });
  }

  private async received(raw: string) {
    let message: McpMessage;
    try {
      message = JSON.parse(raw) as McpMessage;
    } catch {
      return;
    }
    const id = message.id;
    if (message.method === "initialize" && id !== undefined) {
      const version = typeof message.params?.protocolVersion === "string" ? message.params.protocolVersion : "2025-11-25";
      this.send({ id, result: { protocolVersion: version, serverInfo: { name: KIND, version: VERSION }, capabilities: { tools: {} } } });
    } else if (message.method === "notifications/initialized") {
      await this.report();
      this.timer = window.setInterval(() => void this.report(), STATUS_SECONDS * 1000);
    } else if (message.method === "tools/list" && id !== undefined) {
      this.send({ id, result: { tools: TOOLS } });
    } else if (message.method === "tools/call" && typeof id === "string") {
      const name = message.params?.name as Tool | undefined;
      const args = (message.params?.arguments ?? {}) as { accept?: unknown };
      const accept = Array.isArray(args.accept) ? args.accept.filter((item): item is string => typeof item === "string") : [];
      this.send({ id, result: await this.run(id, name, accept) });
    }
  }

  private async run(id: string, tool: Tool | undefined, accept: string[]): Promise<ToolResult> {
    if (tool === "current_location") return locate();
    if (tool !== "take_photo" && tool !== "pick_file") return text("unavailable");
    // The call's ID is `dev-` and the ID of the approved tool call.
    const toolCallId = id.replace(/^dev-/, "");
    const ready = prepared.get(toolCallId);
    if (ready) {
      prepared.delete(toolCallId);
      return fileResult(tool, await ready);
    }
    // Approved elsewhere: shown here until the user takes the photo, picks the file, or declines (UX-046).
    const file = await new Promise<File | null>((resolve) => {
      waiting.set(id, resolve);
      asked = [...asked.filter((call) => call.id !== id), { id, tool, accept }];
      changed();
    });
    return fileResult(tool, file);
  }
}

// The calls shown here, and how each is answered.
const waiting = new Map<string, (file: File | null) => void>();

/** Answer a call shown here: the file the user chose, or null to decline. */
export function answerAsked(id: string, file: File | null) {
  waiting.get(id)?.(file);
  waiting.delete(id);
  asked = asked.filter((call) => call.id !== id);
  changed();
}

const connection = new Connection();

/** Be a device of the user while the app is open and visible, at the origin the instance accepts (DEV-008, DEV-011). */
export function useDeviceConnection() {
  const origin = useDeviceList().data?.connect_origin;
  const here = origin === window.location.origin;
  useEffect(() => {
    if (typeof WebSocket === "undefined" || !here) return;
    const visibility = () => {
      if (document.visibilityState === "visible") connection.visible();
      else connection.stop();
    };
    document.addEventListener("visibilitychange", visibility);
    connection.visible();
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      connection.stop();
    };
  }, [here]);
}
