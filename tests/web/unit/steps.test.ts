// A run's steps in compact lines: the argument a step's line previews, how a block folds, and what its folded line
// says (UX-043, ADR-0140).
import { describe, expect, it } from "vitest";

import { folded, previewOf, tally } from "../../../src/web/src/steps";

describe("previewOf", () => {
  it("shows the argument that tells a call apart", () => {
    expect(previewOf("web_search", { query: "tomato blight" })).toBe("tomato blight");
    expect(previewOf("read_page", { url: "https://example.org/garden" })).toBe("https://example.org/garden");
    expect(previewOf("browser_goto", { url: "https://example.org/a", wait_until: "load" })).toBe("https://example.org/a");
    expect(previewOf("read_file", { path: "/workspace/notes.md", offset: 3 })).toBe("/workspace/notes.md");
    expect(previewOf("browser_fill", { selector: "#q", value: "Riverside" })).toBe("Riverside");
    expect(previewOf("browser_click", { selector: "button.search" })).toBe("button.search");
  });

  it("shows a long address by its host", () => {
    const long = `https://shop.example.com/it/campaign/black-friday?${"tracking=abc&".repeat(10)}`;
    expect(previewOf("browser_goto", { url: long })).toBe("shop.example.com");
  });

  it("shows a command's first line", () => {
    expect(previewOf("run_command", { command: "ls -la\necho more", description: "Look around" })).toBe("ls -la");
  });

  it("never shows a script", () => {
    expect(previewOf("browser_evaluate", { script: "(() => { const links = [...document.links]; })()" })).toBe("");
    expect(previewOf("browser_run", { script: "const page = new Page();" })).toBe("");
  });

  it("falls back to the first argument that is a string", () => {
    expect(previewOf("garden__plant", { count: 3, crop: "basil" })).toBe("basil");
    expect(previewOf("garden__water", { litres: 2 })).toBe("");
  });
  it("names a call's device by its name, never by its ID", () => {
    const tablet = "01a22732-4419-769f-aee3-44cef6b7e7b1";
    const laptop = "01a22732-5555-769f-aee3-44cef6b7e7b2";
    const names = new Map([
      [tablet, "Hall tablet"],
      [laptop, "Work laptop"],
    ]);
    const nameOf = (id: string) => names.get(id);
    expect(previewOf("current_location", { device: tablet }, nameOf)).toBe("Hall tablet");
    expect(previewOf("take_photo", { device: tablet }, nameOf)).toBe("Hall tablet");
    expect(previewOf("device_read_file", { device: laptop, path: "/etc/hosts" }, nameOf)).toBe("Work laptop · /etc/hosts");
    expect(previewOf("device_run_command", { device: laptop, command: "uptime\nwho" }, nameOf)).toBe("Work laptop · uptime");
    // A device the user no longer has: its ID is not shown.
    expect(previewOf("current_location", { device: "01a22732-0000-769f-aee3-44cef6b7e7b3" }, nameOf)).toBe("");
    expect(previewOf("device_list_directory", { device: "01a22732-0000-769f-aee3-44cef6b7e7b3", path: "/home" })).toBe("/home");
  });
});

describe("folded", () => {
  const steps = ["a", "b", "c", "d", "e"];

  it("shows every step of a short block", () => {
    expect(folded(["a", "b", "c"], { running: false, open: false })).toEqual({ hidden: 0, shown: ["a", "b", "c"] });
  });

  it("folds a long block once the answer has ended", () => {
    expect(folded(steps, { running: false, open: false })).toEqual({ hidden: 5, shown: [] });
  });

  it("shows the last three steps of a long block while the run works", () => {
    expect(folded(steps, { running: true, open: false })).toEqual({ hidden: 2, shown: ["c", "d", "e"] });
  });

  it("shows every step of an opened block", () => {
    expect(folded(steps, { running: false, open: true })).toEqual({ hidden: 0, shown: steps });
    expect(folded(steps, { running: true, open: true })).toEqual({ hidden: 0, shown: steps });
  });
});

describe("tally", () => {
  it("counts each label in the order it first came", () => {
    expect(tally(["Searched the web", "Reasoning", "Used the browser", "Searched the web", "Used the browser"])).toEqual([
      { label: "Searched the web", count: 2 },
      { label: "Reasoning", count: 1 },
      { label: "Used the browser", count: 2 },
    ]);
  });
});
