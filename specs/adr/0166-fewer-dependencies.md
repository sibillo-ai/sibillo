# ADR-0166: Fewer dependencies in the web app and the sandbox

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** @tapionx
- **Related:** ADR-0067, ADR-0080, ADR-0086, ADR-0101, ADR-0112, ADR-0121, ART-002, ART-003, REPO-012, SBX-021, UX-001, UX-040, T-22, T-32

## Context

Every package that builds the web app can change what the app does, and every
package in the app runs with the user's session. Every package of the
sandbox's Python is code that parses files from elsewhere. Each also brings
advisories to read and updates to test. Before the first release we looked
at what each direct dependency brings with it:

- The web app's lock file has 813 packages. `vite-plugin-pwa`, with the
  Workbox libraries, accounts for 318 of them, for a list of files and a
  cache: the rest of the service worker is already the project's own
  (ADR-0101).
- `mermaid` brings 114, an HTML sanitizer and three layout engines among
  them, to draw `.mmd` files. Pele, by the makers of Obsidian, reads the same
  syntax, has no dependencies and works without the page's DOM.
- `@ag-ui/core` and `@testing-library/react` are used by nothing.
- The sandbox's Python environment has 44 packages. `markitdown` accounts for
  23, with a machine learning runtime that only guesses the type of a file.
  pandoc, openpyxl and python-pptx, already there, read the same office files.

We compared Pele 1.13 with Mermaid 12.2 on twelve types of diagram, as
images, in light and dark, in Chromium, and Pele alone in WebKit: it drew
all of them, and was easier to read in dark.

## Decision

1. **The project writes its own service worker cache.** A small plugin of the
   build lists the app's files with a hash of each, and the web app manifest
   is a file of the app; the service worker fetches the listed files into a cache of
   that version, answers for them and for the app's pages from it, never for
   the API, and deletes the caches of earlier versions, those Workbox made
   included. What ADR-0101, ADR-0102 and ADR-0112 decide does not change.
2. **Pele draws the diagrams.** Files stay Mermaid's (`.mmd`), and a diagram
   is still shown as an image, which runs no scripts (ART-003). Links and
   images in a diagram are turned off, and the app's colors are written into
   it, since an image does not see the page's styles. This amends ADR-0086
   point 4.
3. **`to-markdown` replaces markitdown.** A command of the sandbox image, kept
   by the project, turns Word and HTML files into Markdown with pandoc, Excel
   and PowerPoint files with openpyxl and python-pptx, and prints the text of
   a PDF with `pdftotext`. This amends ADR-0080 point 3.
4. **Packages that nothing uses go.** AG-UI's types come from the API's
   contract like the others; this amends ADR-0067 point 5.
5. **A fixed version is forced where a package still asks for a vulnerable
   one**, by an override of `src/web/pnpm-workspace.yaml` that says who asks
   for which version, until they ask for a fixed one: today KaTeX and parse5,
   which rehype-katex brings.

## Consequences

- About 440 packages fewer in the web app's lock file and 23 fewer in the
  sandbox, whose image is about 100 MB smaller; 13 of the 30 advisories open
  that day go without an update.
- A PDF is read as text, no longer as Markdown with headings and tables:
  `pdftotext -layout` keeps the columns, and models read them.
- The cache and the converter are code of the project, to test and maintain.
- Pele is young, and mostly the work of one person. It is used in one place,
  behind an image, so going back to Mermaid is a small change; its version
  13, a rewrite whose 38 packages are all its own, is the first alternative.
- Diagrams look different from Mermaid's.

## Alternatives considered

- **Updating everything and removing nothing:** the same advisories come
  back for packages that do little for the app.
- **`@mermaid-js/tiny`:** one package, with the same libraries bundled in it:
  they would leave the lock file and the advisories, not the app.
- **Mermaid 13:** published five days before this decision, a rewrite of
  everything; younger than the two weeks the lock file asks for.
- **No service worker:** notifications and sharing need one, and without the
  cache the app would open slower.
- **Removing pypdf:** it has no dependencies, runs only in the sandbox, and
  is what fills the forms of a PDF.
- **Reaching Gemini and Mistral without their SDKs:** ADR-0159 chose each
  provider's own protocol.
