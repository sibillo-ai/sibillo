// What an answer sounds like when it is read aloud, and how long it still lasts (UX-005, ADR-0088, ADR-0162, ADR-0165).
import { describe, expect, it } from "vitest";

import { pieces, readingLeft, readingPieces, roundedLeft, speakable, speakableSoFar } from "../../../src/web/src/speech";

const NAMES = { code: "There is a code block.", table: "There is a table.", image: "There is an image.", diagram: "There is a diagram." };

describe("speakable", () => {
  it("keeps prose, without its Markdown", () => {
    expect(speakable("# Plan\n\nFirst **buy** the _tickets_, then `pack`.", NAMES)).toBe("Plan\n\nFirst buy the tickets, then pack.");
  });

  it("names code, tables, images and diagrams instead of reading them", () => {
    const text = speakable(
      "Run this:\n\n```python\nprint('x')\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n![chart](chart.png)\n\n```mermaid\ngraph TD; A-->B\n```\n\nDone.",
      NAMES,
    );
    expect(text).toBe("Run this:\n\nThere is a code block.\n\nThere is a table.\n\nThere is an image.\n\nThere is a diagram.\n\nDone.");
  });

  it("says a link by its text", () => {
    expect(speakable("See [the docs](https://example.com/very/long/path) or https://example.com.", NAMES)).toBe("See the docs or example.com.");
  });

  it("reads list items as sentences", () => {
    expect(speakable("Steps:\n\n- one\n- two\n1. three", NAMES)).toBe("Steps:\n\none\ntwo\nthree");
  });
});

describe("pieces", () => {
  it("keeps a short text whole", () => {
    expect(pieces("Hello. World.", 4000)).toEqual(["Hello. World."]);
  });

  it("splits at paragraphs, then sentences, within the limit", () => {
    const sentence = "This is a sentence of words. ";
    const paragraph = sentence.repeat(10).trim();
    const result = pieces(`${paragraph}\n\n${paragraph}`, 400);
    expect(result.every((piece) => piece.length <= 400)).toBe(true);
    expect(result.join(" ").replace(/\s+/g, " ")).toBe(`${paragraph} ${paragraph}`);
    expect(result.every((piece) => piece.endsWith("."))).toBe(true);
  });

  it("cuts a sentence longer than the limit at a space", () => {
    const result = pieces("word ".repeat(30).trim(), 50);
    expect(result.every((piece) => piece.length <= 50 && !piece.startsWith(" "))).toBe(true);
  });

  it("makes the first piece short, since the reading waits for it", () => {
    const sentence = "This is a sentence of words. ";
    const result = pieces(sentence.repeat(40).trim(), 4000, 100);
    expect((result[0] ?? "").length).toBeLessThanOrEqual(100);
    expect(result.length).toBe(2);
    expect(result.join(" ").replace(/\s+/g, " ")).toBe(sentence.repeat(40).trim());
  });

  it("drops empty text", () => {
    expect(pieces("  \n\n ", 4000)).toEqual([]);
  });
});

describe("readingPieces", () => {
  it("grows its pieces from 200 characters, doubling, up to 1,000, cut at sentences", () => {
    const sentence = "This is one sentence of a long answer. ";
    const text = sentence.repeat(120).trim();
    const result = readingPieces(text);
    result.forEach((piece, index) => {
      expect(piece.length).toBeLessThanOrEqual(Math.min(200 * 2 ** index, 1000));
      expect(piece.endsWith(".")).toBe(true);
    });
    expect(result.length).toBeGreaterThan(4);
    expect(result.slice(4).some((piece) => piece.length > 800)).toBe(true);
    expect(result.join(" ").replace(/\s+/g, " ")).toBe(text);
  });

  it("keeps a short answer whole", () => {
    expect(readingPieces("Yes. It works.")).toEqual(["Yes. It works."]);
  });
});

describe("speakableSoFar", () => {
  it("reads only the sentences that are complete", () => {
    expect(speakableSoFar("First sentence. Second sent", NAMES)).toBe("First sentence.");
    expect(speakableSoFar("Not a sentence yet", NAMES)).toBe("");
  });

  it("names a block of code once it has ended, and nothing of one still written", () => {
    expect(speakableSoFar("Intro.\n\n```python\nprint('no')\n", NAMES)).toBe("Intro.");
    expect(speakableSoFar("Intro.\n\n```python\nprint('no')\n```\n\nAfter", NAMES)).toBe(`Intro.\n\n${NAMES.code}`);
  });

  it("waits for a table to end", () => {
    expect(speakableSoFar("Here it is.\n\n| a | b |\n|---|---|\n| 1 | 2 |", NAMES)).toBe("Here it is.");
  });

  it("only grows, as the answer does, into what the whole answer reads", () => {
    const answer =
      "# Plan\n\nFirst **buy** the tickets. Then pack! Is it late?\n\n```sh\nls\n```\n\n- one item.\n- two items.\n\nThat is all.";
    const whole = speakable(answer, NAMES);
    let before = "";
    for (let end = 0; end <= answer.length; end += 1) {
      const now = speakableSoFar(answer.slice(0, end), NAMES);
      expect(whole.startsWith(now)).toBe(true);
      expect(now.startsWith(before)).toBe(true);
      before = now;
    }
  });
});

describe("readingLeft", () => {
  it("adds the audio not yet heard to the text not yet spoken, at the pace of the voice so far", () => {
    // 300 characters took 20 seconds: 15 a second; 600 more take 40, after the 5 seconds still queued.
    expect(readingLeft({ queued: 5, characters: 600, heard: { characters: 300, seconds: 20 } })).toBe(45);
    expect(readingLeft({ queued: 0, characters: 600, heard: { characters: 300, seconds: 10 } })).toBe(20);
  });

  it("guesses 15 characters a second before any audio has arrived", () => {
    expect(readingLeft({ queued: 0, characters: 150, heard: { characters: 0, seconds: 0 } })).toBe(10);
  });

  it("is the audio still queued once all the text is audio", () => {
    expect(readingLeft({ queued: 7.5, characters: 0, heard: { characters: 900, seconds: 60 } })).toBe(7.5);
  });
});

describe("roundedLeft", () => {
  it("rounds up to 5 seconds under a minute, to 10 above", () => {
    expect(roundedLeft(0.2)).toBe(5);
    expect(roundedLeft(41)).toBe(45);
    expect(roundedLeft(45)).toBe(45);
    expect(roundedLeft(59.5)).toBe(60);
    expect(roundedLeft(61)).toBe(70);
    expect(roundedLeft(80)).toBe(80);
  });

  it("is nothing once nothing is left", () => {
    expect(roundedLeft(0)).toBe(0);
  });
});
