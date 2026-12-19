// What an approval request says a call does and where its data goes, in the interface language for the tools
// Sibillo defines, and in the server's words for the others (I18N-001, UX-022, UX-046).
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import i18n from "../../../src/web/src/i18n";
import { approvalWords } from "../../../src/web/src/tools";

// Paths, not URLs: in the jsdom environment `URL` is jsdom's, which Node's file functions refuse.
const LOCALES = join(dirname(fileURLToPath(import.meta.url)), "../../../src/web/src/locales");
// The app loads a language when it is chosen; the test loads Italian itself.
i18n.addResourceBundle("it", "translation", JSON.parse(readFileSync(join(LOCALES, "it.json"), "utf8")) as object, true, true);
const italian = i18n.getFixedT("it");
const english = i18n.getFixedT("en");
const DEVICE_TOOLS = [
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
];

function request(tool: string, args: Record<string, unknown>, action = "Server words", destination = "Server place") {
  return { tool, arguments: args, action, destination };
}

describe("approvalWords", () => {
  it("says a command on a device in the interface language, with the device's name", () => {
    const words = approvalWords(italian, request("device_run_command", { device: "id-1", command: "uptime" }, "Run a command on your device saturn"), "saturn");
    expect(words.action).toBe("Eseguire un comando sul tuo dispositivo saturn");
    expect(words.destination).toBe("Il tuo dispositivo saturn, poi l'assistente");
  });

  it("has its own words in Italian for every tool of a device", () => {
    for (const tool of DEVICE_TOOLS) {
      const said = approvalWords(italian, request(tool, { device: "id-1" }), "Garage NAS");
      expect(said.action).toContain("Garage NAS");
      expect(said.action).not.toBe(approvalWords(english, request(tool, { device: "id-1" }), "Garage NAS").action);
    }
  });

  it("says in English what the server says for the same call", () => {
    const words = approvalWords(english, request("device_run_command", { device: "id-1", command: "uptime" }), "saturn");
    expect(words.action).toBe("Run a command on your device saturn");
    expect(words.destination).toBe("Your device saturn, then the assistant");
    const command = approvalWords(english, request("run_command", { command: "ls", description: "Looking around" }));
    expect(command.action).toBe('Run a command in the sandbox; the assistant says: "Looking around"');
  });

  it("says the built-in tools in Italian", () => {
    expect(approvalWords(italian, request("web_search", { query: "meteo" })).action).toBe("Cercare sul web");
    expect(approvalWords(italian, request("read_page", { url: "https://example.org/a/b" })).destination).toBe(
      "example.org, dalla sandbox della conversazione",
    );
    expect(approvalWords(italian, request("run_command", { command: "ls" })).action).toBe("Eseguire un comando nella sandbox");
  });

  it("keeps the server's words for a tool it does not know, such as a remote MCP server's", () => {
    const words = approvalWords(italian, request("files__delete", { path: "/a" }, "Delete, a tool of Files", "files.example"));
    expect(words).toEqual({ action: "Delete, a tool of Files", destination: "files.example" });
  });
});
