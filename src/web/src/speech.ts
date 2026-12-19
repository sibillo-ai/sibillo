// Speech in the client: what an answer sounds like, recording a turn, reading aloud and the sounds of
// hands-free mode (UX-005, API-006, ADR-0088).
import { API_BASE, ApiError, REQUEST_HEADER, type Problem } from "./api/client";

/** What is said in place of what is not read out, in the user's language. */
export interface SpokenNames {
  code: string;
  table: string;
  image: string;
  diagram: string;
}

// The first piece of a reading, which it waits for, and the longest; each piece is at most twice the one
// before it (ADR-0162).
export const FIRST_PIECE_CHARS = 200;
export const PIECE_CHARS = 1000;
// How many pieces are asked for ahead of the one that plays.
const AHEAD = 2;

/** The most characters the piece at `index` of a reading takes. */
function room(index: number): number {
  return Math.min(FIRST_PIECE_CHARS * 2 ** index, PIECE_CHARS);
}

/** An answer's Markdown as it is read aloud: prose as it is, the rest named (ADR-0088). */
export function speakable(markdown: string, names: SpokenNames): string {
  const blocks: string[] = [];
  const lines = markdown.replace(/\r\n?/g, "\n").split("\n");
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length > 0) blocks.push(paragraph.join("\n"));
    paragraph = [];
  };
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index] ?? "";
    const fence = /^\s*(```+|~~~+)\s*([\w-]*)/.exec(line);
    if (fence) {
      flush();
      const close = fence[1] ?? "```";
      while (index + 1 < lines.length && !(lines[index + 1] ?? "").trim().startsWith(close)) index += 1;
      index += 1;
      blocks.push(fence[2] === "mermaid" ? names.diagram : names.code);
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line)) {
      flush();
      while (index + 1 < lines.length && /^\s*\|.*\|\s*$/.test(lines[index + 1] ?? "")) index += 1;
      blocks.push(names.table);
      continue;
    }
    if (/^\s*!\[[^\]]*\]\([^)]*\)\s*$/.test(line)) {
      flush();
      blocks.push(names.image);
      continue;
    }
    if (line.trim() === "") {
      flush();
      continue;
    }
    paragraph.push(inline(line));
  }
  flush();
  return blocks.filter((block) => block.trim() !== "").join("\n\n");
}

/** One line of prose without its Markdown: headings, emphasis, code spans, links and list marks. */
function inline(line: string): string {
  return line
    .replace(/^\s{0,3}#{1,6}\s+/, "")
    .replace(/^\s*>\s?/, "")
    .replace(/^\s*(?:[-*+]|\d+[.)])\s+/, "")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/<?https?:\/\/(?:www\.)?([^/\s>]+)[^\s>]*?>?(?=[\s.,;:!?)]*(?:\s|$))/g, "$1")
    .replace(/(\*\*|__)(.+?)\1/g, "$2")
    .replace(/(\*|_)(.+?)\1/g, "$2")
    .replace(/~~(.+?)~~/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .trim();
}

/**
 * A text in pieces of at most `limit` characters, the first of at most `first`, cut at paragraphs, then
 * sentences, then spaces.
 */
export function pieces(text: string, limit: number = PIECE_CHARS, first: number = limit): string[] {
  const result: string[] = [];
  let current = "";
  const room = () => (result.length === 0 ? first : limit);
  const add = (part: string, separator: string) => {
    if (current === "") current = part;
    else if (current.length + separator.length + part.length <= room()) current += separator + part;
    else {
      result.push(current);
      current = part;
    }
  };
  for (const paragraph of text.split(/\n{2,}/).map((part) => part.trim()).filter(Boolean)) {
    if (paragraph.length <= room()) {
      add(paragraph, "\n\n");
      continue;
    }
    for (const sentence of paragraph.match(/[^.!?]+[.!?]+["')\]]*|[^.!?]+$/g) ?? [paragraph]) {
      let rest = sentence.trim();
      while (rest.length > room()) {
        const cut = rest.lastIndexOf(" ", room());
        const at = cut > 0 ? cut : room();
        add(rest.slice(0, at).trim(), " ");
        rest = rest.slice(at).trim();
      }
      if (rest) add(rest, " ");
    }
  }
  if (current) result.push(current);
  return result;
}

/** Where the next piece of `text` ends, in at most `limit` characters: a paragraph's or sentence's end, else a space. */
function cutAt(text: string, limit: number): number {
  if (text.length <= limit) return text.length;
  const window = text.slice(0, limit + 1);
  let best = 0;
  for (const match of window.matchAll(/[.!?]+["')\]]*(?=\s)|(?=\n\s*\n)/g)) {
    const end = match.index + match[0].length;
    if (end <= limit) best = end;
  }
  if (best > 0) return best;
  const space = window.lastIndexOf(" ", limit);
  return space > 0 ? space : limit;
}

/** A text in the pieces it is read in: the first of at most 200 characters, each next one up to twice as long, up to 1,000. */
export function readingPieces(text: string): string[] {
  const result: string[] = [];
  let rest = text.trim();
  while (rest) {
    const cut = cutAt(rest, room(result.length));
    const piece = rest.slice(0, cut).trim();
    if (piece) result.push(piece);
    rest = rest.slice(cut).trim();
  }
  return result;
}

/**
 * What of an answer still being written can be read aloud, so that the reading grows into what the whole
 * answer reads: whole lines, the sentences complete in the line being written, and blocks, tables and images
 * once they have ended (ADR-0162).
 */
export function speakableSoFar(markdown: string, names: SpokenNames): string {
  const text = markdown.replace(/\r\n?/g, "\n");
  const end = text.lastIndexOf("\n");
  const lines = text.slice(0, end + 1).split("\n").slice(0, -1);
  let partial = text.slice(end + 1);
  let settled = lines.length;
  // A block of code not closed yet.
  for (let index = 0; index < lines.length; index += 1) {
    const fence = /^\s*(```+|~~~+)/.exec(lines[index] ?? "");
    if (!fence) continue;
    const close = fence[1] ?? "```";
    let after = index + 1;
    while (after < lines.length && !(lines[after] ?? "").trim().startsWith(close)) after += 1;
    if (after >= lines.length) {
      settled = index;
      partial = "";
      break;
    }
    index = after;
  }
  // A table that may go on.
  const row = /^\s*\|.*\|\s*$/;
  if (settled === lines.length && (partial === "" || /^\s*\|/.test(partial))) {
    let first = settled;
    while (first > 0 && row.test(lines[first - 1] ?? "")) first -= 1;
    if (first < settled) {
      settled = first;
      partial = "";
    }
  }
  const before = lines.slice(0, settled).join("\n");
  const done = speakable(before, names);
  // The line being written: only its complete sentences, and none of a block, table or image it may start.
  if (partial === "" || /^\s*(`|~|\||!)/.test(partial)) return done;
  const prose = inline(partial);
  let cut = 0;
  for (const match of prose.matchAll(/[.!?]+["')\]]*(?=\s)/g)) cut = match.index + match[0].length;
  let sentences = prose.slice(0, cut);
  // Markup not closed yet reads otherwise once it is: wait for it.
  const open = sentences.search(/[*_`[\]~<>]/);
  if (open >= 0) {
    let shorter = 0;
    for (const match of sentences.slice(0, open).matchAll(/[.!?]+["')\]]*(?=\s)/g)) shorter = match.index + match[0].length;
    sentences = sentences.slice(0, shorter);
  }
  if (!sentences.trim()) return done;
  // What joins it to what comes before it: as the whole answer will.
  const joined = speakable(`${before}\n\u0000`, names);
  return `${done}${joined.slice(done.length, -1)}${sentences}`;
}

async function problemOf(response: Response): Promise<ApiError> {
  const problem = (await response.json().catch(() => ({}))) as Partial<Problem>;
  return new ApiError(response.status, problem.code ?? "internal.error", problem);
}

/** The text of a recorded turn, from the tenant's transcription model. */
export async function transcribe(recording: Blob): Promise<string> {
  const form = new FormData();
  const extension = recording.type.includes("ogg") ? "ogg" : recording.type.includes("mp4") ? "mp4" : "webm";
  form.append("audio", recording, `turn.${extension}`);
  const response = await fetch(`${API_BASE}/speech/transcriptions`, { method: "POST", body: form, headers: REQUEST_HEADER, credentials: "same-origin" });
  if (!response.ok) throw await problemOf(response);
  return ((await response.json()) as { text: string }).text;
}

/** One piece of text as audio, from the tenant's speech model. */
export async function synthesize(text: string, signal?: AbortSignal): Promise<Blob> {
  const response = await fetch(`${API_BASE}/speech/synthesis`, {
    method: "POST",
    body: JSON.stringify({ text }),
    headers: { ...REQUEST_HEADER, "Content-Type": "application/json" },
    credentials: "same-origin",
    signal: signal ?? null,
  });
  if (!response.ok) throw await problemOf(response);
  return response.blob();
}

// A pause of the voice that closes a piece of a turn; past `LONG_PIECE_MS`, a shorter one (ADR-0163).
const PAUSE_MS = 800;
const SHORT_PAUSE_MS = 300;
const LONG_PIECE_MS = 25_000;
// How often the loudness of the voice is looked at.
const LISTEN_MS = 50;

/** The two texts, one after the other, as a message box joins them. */
export function joinedText(before: string, after: string): string {
  if (!after) return before;
  return before.trim() ? `${before.trimEnd()} ${after}` : after;
}

/**
 * A spoken turn, from start to stop. Each pause of the voice closes a piece of it, which is transcribed at
 * once; `onText` hears the text of the turn so far, in order, as the pieces return (ADR-0163).
 */
export class Recorder {
  private microphone: MediaStream | null = null;
  private recorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private type: string | undefined;
  private timer: number | null = null;
  // The voice's loudness comes through an audio context of its own: the page's output hears only silence from a
  // microphone opened after it.
  private listener: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private heard = false;
  private quietSince = 0;
  private pieceSince = 0;
  private floor = 0.01;
  private texts: (string | null)[] = [];
  private transcribing: Promise<void>[] = [];
  private failure: unknown = null;
  private onText: ((text: string) => void) | undefined;

  async start(onText?: (text: string) => void): Promise<void> {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    this.microphone = stream;
    this.type = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"].find((candidate) => MediaRecorder.isTypeSupported(candidate));
    this.onText = onText;
    this.texts = [];
    this.transcribing = [];
    this.failure = null;
    this.floor = 0.01;
    this.record();
    try {
      const audio = new AudioContext();
      this.listener = audio;
      void audio.resume();
      this.analyser = audio.createAnalyser();
      this.analyser.fftSize = 1024;
      audio.createMediaStreamSource(stream).connect(this.analyser);
      this.timer = window.setInterval(() => this.listen(), LISTEN_MS);
    } catch {
      // Without the loudness of the voice, the turn is one piece.
      this.analyser = null;
    }
  }

  get recording(): boolean {
    return this.recorder?.state === "recording";
  }

  /** The microphone's sound while it records, to show it. */
  get stream(): MediaStream | null {
    return this.microphone;
  }

  /** The text of the whole turn, once its last piece is transcribed; the microphone is released. */
  async stop(): Promise<string> {
    const last = this.close();
    // The last piece, if the voice was heard in it, or if it is the whole turn (ADR-0163).
    if (last !== null && (this.heard || !this.listening() || this.texts.length === 0)) this.transcribe(await last);
    await Promise.all(this.transcribing);
    this.release();
    if (this.failure !== null) throw this.failure;
    return this.text();
  }

  /** The turn ends without its text; the microphone is released. */
  cancel(): void {
    void this.close();
    this.release();
  }

  private record(): void {
    if (this.microphone === null) return;
    const chunks: Blob[] = [];
    const recorder = new MediaRecorder(this.microphone, this.type ? { mimeType: this.type } : undefined);
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) chunks.push(event.data);
    };
    recorder.start(250);
    this.recorder = recorder;
    this.chunks = chunks;
    this.heard = false;
    this.pieceSince = performance.now();
    this.quietSince = this.pieceSince;
  }

  /** Whether the loudness of the voice is followed: without it, a turn is one piece. */
  private listening(): boolean {
    return this.analyser !== null && this.listener?.state === "running";
  }

  private listen(): void {
    const analyser = this.analyser;
    if (analyser === null || this.recorder === null) return;
    const samples = new Float32Array(analyser.fftSize);
    analyser.getFloatTimeDomainData(samples);
    let sum = 0;
    for (const sample of samples) sum += sample * sample;
    const loudness = Math.sqrt(sum / samples.length);
    // The room's own noise: down at once, up slowly.
    this.floor = loudness < this.floor ? loudness : this.floor + (loudness - this.floor) * 0.002;
    const now = performance.now();
    if (loudness > Math.max(0.01, this.floor * 3)) {
      this.heard = true;
      this.quietSince = now;
      return;
    }
    const pause = now - this.pieceSince > LONG_PIECE_MS ? SHORT_PAUSE_MS : PAUSE_MS;
    if (this.heard && now - this.quietSince >= pause) {
      const piece = this.close();
      this.record();
      if (piece !== null) void piece.then((recording) => this.transcribe(recording));
    }
  }

  /** The piece being recorded, closed: its recording, once it is complete. */
  private close(): Promise<Blob> | null {
    const recorder = this.recorder;
    const chunks = this.chunks;
    this.recorder = null;
    if (recorder === null || recorder.state === "inactive") return null;
    return new Promise((resolve) => {
      recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType || "audio/webm" }));
      recorder.stop();
    });
  }

  /** A piece sent to be transcribed, its place in the turn kept. */
  private transcribe(recording: Blob): void {
    const index = this.texts.length;
    this.texts.push(null);
    this.transcribing.push(
      transcribe(recording).then(
        (said) => {
          this.texts[index] = said.trim();
          this.onText?.(this.text());
        },
        (error: unknown) => {
          this.failure ??= error;
        },
      ),
    );
  }

  /** The text of the pieces transcribed so far, up to the first that is not. */
  private text(): string {
    const done = this.texts.findIndex((text) => text === null);
    return (done < 0 ? this.texts : this.texts.slice(0, done)).filter((text): text is string => Boolean(text)).join(" ");
  }

  private release(): void {
    if (this.timer !== null) window.clearInterval(this.timer);
    this.timer = null;
    void this.listener?.close().catch(() => undefined);
    this.listener = null;
    this.analyser = null;
    for (const track of this.microphone?.getTracks() ?? []) track.stop();
    this.microphone = null;
  }
}

// Silence before the first piece: an idle audio output, often Bluetooth, wakes up during it instead of
// swallowing the first word.
const LEAD_IN_SECONDS = 0.35;

// The pace of a voice before any of its audio has arrived, in characters a second (ADR-0165).
const PACE = 15;

/**
 * How long a reading still lasts, in seconds: the audio received and not yet heard, plus the text not yet audio at
 * the pace of the audio received so far (ADR-0165).
 */
export function readingLeft({ queued, characters, heard }: { queued: number; characters: number; heard: { characters: number; seconds: number } }): number {
  const pace = heard.characters > 0 && heard.seconds > 0 ? heard.characters / heard.seconds : PACE;
  return queued + characters / pace;
}

/** The time left as it is shown, rounded up: to 5 seconds under a minute, to 10 above (ADR-0165). */
export function roundedLeft(seconds: number): number {
  if (seconds <= 0) return 0;
  const step = seconds <= 60 ? 5 : 10;
  return Math.ceil(seconds / step) * step;
}

/** How long a reading still lasts, how many seconds of it are behind, and whether all its text is known (ADR-0165). */
export interface ReadingLeft {
  seconds: number;
  behind: number;
  complete: boolean;
}

/** Where a reading is: which piece is being prepared or read, of how many once that is known, or waiting for more text. */
export interface ReadingStep {
  phase: "preparing" | "reading" | "writing";
  part: number;
  total?: number;
}

/**
 * Reads a text aloud piece by piece: it asks for the next two while one plays, and starts each as the one
 * before it ends (ADR-0162). The text may still be written: `feed` gives it more, until it is complete.
 */
export class Reader {
  private abort = new AbortController();
  private sources = new Set<AudioBufferSourceNode>();
  private stopped = false;
  private text = "";
  private taken = 0;
  private complete = false;
  private wake: (() => void) | null = null;
  // What is known of the audio: the output it plays on, when what is scheduled ends, and the characters and seconds
  // of the pieces scheduled (ADR-0165).
  private audio: AudioContext | null = null;
  private endsAt = 0;
  private heardCharacters = 0;
  private heardSeconds = 0;

  /** Read `text` aloud, saying through `progress` which piece is being prepared or read. */
  read(text: string, progress?: (step: ReadingStep) => void): Promise<void> {
    this.feed(text, true);
    return this.stream(progress);
  }

  /** The text so far, which only grows; `complete` once there is no more. */
  feed(text: string, complete = false): void {
    if (text.length > this.text.length) this.text = text;
    if (complete) this.complete = true;
    this.wake?.();
  }

  /** Read what it is fed, until it is complete and read. */
  async stream(progress?: (step: ReadingStep) => void): Promise<void> {
    const audio = output();
    await audio.resume();
    this.audio = audio;
    // Each piece asked for, with where its text ends in the text read.
    const ahead: { buffer: Promise<AudioBuffer>; end: number }[] = [];
    let count = 0;
    let played = 0;
    let endsAt = 0;
    const take = () => {
      while (ahead.length < AHEAD) {
        const rest = this.text.slice(this.taken);
        const body = rest.trimStart();
        if (!body) return;
        const cut = cutAt(body, room(count));
        this.taken += rest.length - body.length + cut;
        const piece = body.slice(0, cut).trim();
        if (!piece) continue;
        count += 1;
        const prepared = this.prepare(audio, piece);
        prepared.catch(() => undefined);
        ahead.push({ buffer: prepared, end: this.taken });
      }
    };
    const total = () => (this.complete && ahead.length === 0 && this.text.slice(this.taken).trim() === "" ? count : undefined);
    for (;;) {
      if (this.stopped) return;
      take();
      const next = ahead.shift();
      if (next === undefined) {
        if (this.complete) break;
        // Nothing to read yet: more text, or the end of what plays, whichever comes first.
        const woken = new Promise<boolean>((resolve) => {
          this.wake = () => resolve(true);
        });
        if (!(await Promise.race([woken, this.until(audio, endsAt).then(() => false)]))) {
          progress?.({ phase: "writing", part: played });
          await woken;
        }
        this.wake = null;
        continue;
      }
      if (audio.currentTime >= endsAt) progress?.({ phase: "preparing", part: played + 1, ...withTotal(total()) });
      let buffer: AudioBuffer;
      try {
        buffer = await next.buffer;
      } catch (error) {
        if (this.stopped) return;
        throw error;
      }
      if (this.stopped) return;
      take();
      const startAt = Math.max(endsAt, audio.currentTime + (played === 0 ? LEAD_IN_SECONDS : 0.02));
      this.schedule(audio, buffer, startAt);
      endsAt = startAt + buffer.duration;
      this.endsAt = endsAt;
      this.heardCharacters = next.end;
      this.heardSeconds += buffer.duration;
      played += 1;
      const part = played;
      await this.until(audio, startAt);
      if (this.stopped) return;
      progress?.({ phase: "reading", part, ...withTotal(total()) });
    }
    await this.until(audio, endsAt);
  }

  private async prepare(audio: AudioContext, piece: string): Promise<AudioBuffer> {
    const data = await (await synthesize(piece, this.abort.signal)).arrayBuffer();
    try {
      return await audio.decodeAudioData(data);
    } catch {
      throw new Error("audio.unplayable");
    }
  }

  private schedule(audio: AudioContext, buffer: AudioBuffer, at: number): void {
    const source = audio.createBufferSource();
    source.buffer = buffer;
    source.connect(audio.destination);
    this.sources.add(source);
    source.onended = () => this.sources.delete(source);
    source.start(at);
  }

  /** How long the reading still lasts, of all the text it has been fed; null before it starts or once stopped. */
  left(): ReadingLeft | null {
    if (this.audio === null || this.stopped) return null;
    const queued = Math.max(0, this.endsAt - this.audio.currentTime);
    const characters = this.text.slice(this.heardCharacters).trim().length;
    const seconds = readingLeft({ queued, characters, heard: { characters: this.heardCharacters, seconds: this.heardSeconds } });
    return { seconds, behind: Math.max(0, this.heardSeconds - queued), complete: this.complete };
  }

  /** Once the audio output reaches `at`, or the reading stops. */
  private until(audio: AudioContext, at: number): Promise<void> {
    return new Promise((resolve) => {
      const check = () => {
        if (this.stopped || audio.currentTime >= at) resolve();
        else window.setTimeout(check, Math.min(100, Math.max(10, (at - audio.currentTime) * 1000)));
      };
      check();
    });
  }

  stop(): void {
    this.stopped = true;
    this.abort.abort();
    for (const source of this.sources) {
      try {
        source.stop();
      } catch {
        // Not started yet, or already ended.
      }
    }
    this.sources.clear();
    this.wake?.();
  }
}

function withTotal(total: number | undefined): { total?: number } {
  return total === undefined ? {} : { total };
}

let context: AudioContext | null = null;

/** The page's audio output, shared by the reading and the sounds. */
function output(): AudioContext {
  context ??= new AudioContext();
  return context;
}

export type Cue = "start" | "end" | "tick" | "answer" | "error" | "request";

// Each sound: its notes, in hertz, and how long each lasts, in seconds (ADR-0088).
const CUES: Record<Cue, { notes: number[]; length: number; volume: number }> = {
  start: { notes: [660, 990], length: 0.09, volume: 0.25 },
  end: { notes: [880, 587], length: 0.09, volume: 0.25 },
  tick: { notes: [1320], length: 0.03, volume: 0.07 },
  answer: { notes: [784, 1047, 1319], length: 0.08, volume: 0.2 },
  error: { notes: [220, 196], length: 0.18, volume: 0.25 },
  // An approval request: a sound of its own, rising twice, unlike any of a turn (UX-041).
  request: { notes: [523, 784, 523, 784], length: 0.11, volume: 0.25 },
};

/** Play one of hands-free mode's sounds. */
export function playCue(cue: Cue): void {
  try {
    const context = output();
    void context.resume();
    const { notes, length, volume } = CUES[cue];
    let at = context.currentTime + 0.01;
    for (const frequency of notes) {
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      oscillator.type = "sine";
      oscillator.frequency.value = frequency;
      gain.gain.setValueAtTime(0, at);
      gain.gain.linearRampToValueAtTime(volume, at + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
      oscillator.connect(gain).connect(context.destination);
      oscillator.start(at);
      oscillator.stop(at + length + 0.02);
      at += length;
    }
  } catch {
    // A device without audio has no sounds to play.
  }
}

/** A second of silence, as a WAV file: playing it in a loop gives the page the media buttons. */
export function silenceUrl(): string {
  const rate = 8000;
  const samples = rate;
  const buffer = new ArrayBuffer(44 + samples);
  const view = new DataView(buffer);
  const write = (offset: number, text: string) => [...text].forEach((char, index) => view.setUint8(offset + index, char.charCodeAt(0)));
  write(0, "RIFF");
  view.setUint32(4, 36 + samples, true);
  write(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate, true);
  view.setUint16(32, 1, true);
  view.setUint16(34, 8, true);
  write(36, "data");
  view.setUint32(40, samples, true);
  for (let index = 0; index < samples; index += 1) view.setUint8(44 + index, 128);
  return URL.createObjectURL(new Blob([buffer], { type: "audio/wav" }));
}
