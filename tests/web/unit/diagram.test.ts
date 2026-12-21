// Diagrams written in Mermaid, drawn without links or images and in the app's colors (ART-002, ART-003, ADR-0166).
import { describe, expect, it } from "vitest";

import { type DiagramColors, drawDiagram } from "../../../src/web/src/diagram";

const COLORS: DiagramColors = {
  bg: "#ffffff",
  fg: "#1f1b18",
  muted: "#6b625a",
  line: "#6b625a",
  surface: "#f2efe9",
  "surface-alt": "#faf8f5",
  border: "#d1cabe",
  accent: "#b3301f",
};

const KINDS: Record<string, string> = {
  flowchart: "graph TD\n  Shop --> Cook",
  sequence: "sequenceDiagram\n  Anna->>Sibillo: Cook",
  class: "classDiagram\n  Cook : +pan()",
  state: "stateDiagram-v2\n  [*] --> Cook",
  er: "erDiagram\n  Cook ||--o{ PAN : has",
  gantt: "gantt\n  dateFormat YYYY-MM-DD\n  section Home\n  Cook :a, 2026-01-01, 3d",
  pie: 'pie title Bills\n  "Cook" : 45\n  "Gas" : 30',
  mindmap: "mindmap\n  root((Home))\n    Cook",
  timeline: "timeline\n  2026 : Cook",
};

describe("drawDiagram", () => {
  for (const [kind, text] of Object.entries(KINDS)) {
    it(`draws a ${kind}`, async () => {
      const svg = await drawDiagram(text, COLORS);
      expect(new DOMParser().parseFromString(svg, "image/svg+xml").documentElement.nodeName).toBe("svg");
      expect(svg).toContain("Cook");
    });
  }

  it("draws no links, images or scripts", async () => {
    const svg = await drawDiagram(
      'graph TD\n  A["<img src=x onerror=alert(1)><script>alert(1)</script>Shop"] --> B\n' +
        '  B@{ img: "https://attacker.example/pixel.png", label: "Cook" }\n' +
        '  click A "https://attacker.example/" "Open"\n  click B call alert()',
      COLORS,
    );
    const drawn = new DOMParser().parseFromString(svg, "image/svg+xml");
    for (const name of ["a", "image", "img", "script", "foreignObject", "iframe"]) {
      expect(drawn.getElementsByTagName(name)).toHaveLength(0);
    }
    expect([...drawn.querySelectorAll("*")].flatMap((element) => element.getAttributeNames()).filter((name) => /^on|href$/i.test(name))).toEqual([]);
    expect(svg).not.toContain("attacker.example");
  });

  it("carries the app's colors, which an image cannot take from the page", async () => {
    const svg = await drawDiagram(KINDS.flowchart ?? "", { ...COLORS, fg: "#123456" });
    expect(svg).toContain("--pele-fg:#123456");
  });

  it("fails on a text that is no diagram", async () => {
    await expect(drawDiagram("buy basil", COLORS)).rejects.toThrow();
  });
});
