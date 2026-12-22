// Diagrams written in Mermaid, drawn by Pele as an SVG to show as an image (ART-002, ART-003, ADR-0166).
import { renderAsync } from "pele/lazy";

/** Pele's colors, by the name of their CSS variable without its `--pele-`. */
export interface DiagramColors {
  bg: string;
  fg: string;
  muted: string;
  line: string;
  surface: string;
  "surface-alt": string;
  border: string;
  accent: string;
}

/** The app's colors, of the theme it shows now. */
export function appColors(): DiagramColors {
  const style = getComputedStyle(document.documentElement);
  const color = (name: string) => style.getPropertyValue(name).trim();
  return {
    bg: color("--surface"),
    fg: color("--ink"),
    muted: color("--ink-2"),
    line: color("--ink-2"),
    surface: color("--sunken"),
    "surface-alt": color("--canvas"),
    border: color("--line-strong"),
    accent: color("--accent"),
  };
}

/**
 * The diagram as an SVG, without links or images. An image does not see the page's styles, so the colors are
 * written into it. Fails when the text is no diagram.
 */
export async function drawDiagram(text: string, colors: DiagramColors): Promise<string> {
  const { svg } = await renderAsync(text, { links: false, images: false });
  const drawn = new DOMParser().parseFromString(svg, "image/svg+xml");
  const style = drawn.createElementNS("http://www.w3.org/2000/svg", "style");
  style.textContent = `.pele{${Object.entries(colors)
    .map(([name, value]) => `--pele-${name}:${value}`)
    .join(";")}}`;
  drawn.documentElement.prepend(style);
  return new XMLSerializer().serializeToString(drawn);
}
