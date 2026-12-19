// Voice turns: dictation, reading aloud, and hands-free mode with its large button, media buttons and
// sounds (UX-005, ADR-0088). Hands-free mode lives above the routes, so that a turn spoken on the
// new-chat screen carries on in the conversation it creates. An approval request that ends a hands-free
// turn is heard, with a sound of its own and a sentence of the client, and answered only by its buttons
// (UX-041, ADR-0113).
import { Headphones, LoaderCircle, Mic, Volume2, X } from "lucide-react";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { type TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import { ApiError, type ModelOption } from "./api/client";
import { findModel, refusedBy, useModels } from "./models";
import { useNotify } from "./notices";
import { type Pose, Sprite } from "./components/Sprite";
import { VoiceLevel } from "./components/VoiceLevel";
import { Button, cx } from "./ui";
import { Progress } from "./ui/Panel";
import { VoiceAnswerButton, VoiceButton } from "./ui/Voice";
import { type Cue, playCue, Reader, type ReadingLeft, type ReadingStep, Recorder, roundedLeft, silenceUrl, speakable, speakableSoFar, type SpokenNames } from "./speech";

export type VoiceState = "idle" | "listening" | "transcribing" | "waiting" | "reading" | "failed" | "asking";

/** An approval request in hands-free mode: the client's sentence for it, and its answers, Deny first (UX-041). */
export interface SpokenRequest {
  key: string;
  sentence: string;
  answers: { label: string; choose: () => void }[];
}

/** Which step a hands-free turn is at, since when, and, while it is read, which piece (UX-005). */
export interface Step {
  kind: "listening" | "transcribing" | "writing" | "preparing" | "reading";
  since: number;
  part?: number;
  total?: number;
}

// How long the sound of a turn starting lasts, before the microphone opens, in milliseconds.
const CUE_MS = 260;
// How often the assistant says it is still working, in milliseconds.
const TICK_MS = 3000;
// The media buttons that act as the large button.
const MEDIA_ACTIONS: MediaSessionAction[] = ["nexttrack", "previoustrack", "play", "pause"];
const MEDIA_KEYS = new Set(["MediaTrackNext", "MediaTrackPrevious", "MediaPlayPause", "MediaPlay", "MediaPause"]);

// How a message came, when it was not typed: the assistant is told (ADR-0088).
export type VoiceMode = "dictated" | "hands_free";
type Sender = (text: string, voice: VoiceMode) => void;

interface Voice {
  transcription: ModelOption | undefined;
  speech: ModelOption | undefined;
  /** Whether the user's data egress policy refuses the tenant's speech models (MOD-003, UX-024). */
  transcriptionRefused: boolean;
  speechRefused: boolean;
  handsFree: boolean;
  state: VoiceState;
  cue: Cue | null;
  press: () => void;
  open: () => void;
  close: () => void;
  /** The message box that sends a hands-free turn: the one in view. */
  register: (sender: Sender) => () => void;
  /** The answer to the hands-free turn while it is written, read as it is (ADR-0162); `complete` once it ends. */
  answering: (markdown: string, complete?: boolean) => void;
  /** The answer to the hands-free turn, or its failure. */
  answered: (markdown: string) => void;
  /** The approval request the hands-free turn ended with, said aloud and shown with its answers (UX-041). */
  requested: (request: SpokenRequest) => void;
  asking: SpokenRequest | null;
  choose: (index: number) => void;
  /** What the run in view is doing, for the sprite of hands-free mode (UX-013). */
  showRun: (pose: Pose) => void;
  runPose: Pose;
  /** The microphone's sound while a hands-free turn is open, and what was said in it so far (ADR-0163). */
  stream: MediaStream | null;
  heard: string;
  /** The step the hands-free turn is at, and why the last one failed. */
  step: Step | null;
  /** How long the reading still lasts, while an answer is read (ADR-0165). */
  left: () => ReadingLeft | null;
  failure: string | null;
  failed: () => void;
  /** Reading one answer aloud, outside hands-free mode. */
  reading: string | null;
  readAloud: (key: string, markdown: string) => void;
  stopReading: () => void;
}

const VoiceContext = createContext<Voice | null>(null);

export function useVoice(): Voice | null {
  return useContext(VoiceContext);
}

function useNames(): SpokenNames {
  const { t } = useTranslation();
  return useMemo(() => ({ code: t("voice.said.code"), table: t("voice.said.table"), image: t("voice.said.image"), diagram: t("voice.said.diagram") }), [t]);
}

export function VoiceProvider({ children }: { children: ReactNode }) {
  const models = useModels();
  const names = useNames();
  const settings = models.data?.speech;
  const transcription = findModel(models.data?.items, settings?.transcription);
  const speech = findModel(models.data?.items, settings?.speech);
  const transcriptionRefused = refusedBy(models.data?.egress.effective, transcription);
  const speechRefused = refusedBy(models.data?.egress.effective, speech);
  const [handsFree, setHandsFree] = useState(false);
  const [state, setState] = useState<VoiceState>("idle");
  const [cue, setCue] = useState<Cue | null>(null);
  const [reading, setReading] = useState<string | null>(null);
  const [runPose, setRunPose] = useState<Pose>("waiting");
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [heard, setHeard] = useState("");
  const [step, setStep] = useState<Step | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [asking, setAsking] = useState<SpokenRequest | null>(null);
  const askingRef = useRef<SpokenRequest | null>(null);
  const { t } = useTranslation();
  const notify = useNotify();
  const begin = useCallback((kind: Step["kind"], part?: { part: number; total?: number }) => {
    setFailure(null);
    setStep((now) => (now?.kind === kind && now.part === part?.part ? now : { kind, since: Date.now(), ...part }));
  }, []);
  // Why a step failed, in words the user can act on.
  const reasonOf = useCallback(
    (error: unknown) =>
      error instanceof ApiError
        ? typeof error.problem.detail === "string"
          ? error.problem.detail
          : t(`errors.${error.code.replace(".", "_")}`, { defaultValue: error.code })
        : error instanceof Error && error.message === "audio.unplayable"
          ? t("voice.errors.unplayable")
          : error instanceof Error && error.message === "voice.nothing"
            ? t("voice.errors.nothing")
            : error instanceof DOMException
              ? t("voice.errors.microphone")
              : error instanceof Error && error.message
                ? error.message
                : t("errors.internal_error"),
    [t],
  );
  const fail = useCallback((error: unknown) => {
    setFailure(reasonOf(error));
    stateRef.current = "failed";
    setState("failed");
    playCue("error");
    setCue("error");
  }, [reasonOf]);
  const senders = useRef<Sender[]>([]);
  const recorder = useRef(new Recorder());
  const reader = useRef<Reader | null>(null);
  // The reading of the hands-free answer that is being written, and whether it was read to its end.
  const streaming = useRef<{ reader: Reader; done: Promise<boolean> } | null>(null);
  const awaiting = useRef(false);
  const stateRef = useRef<VoiceState>("idle");
  const silence = useRef<HTMLAudioElement | null>(null);

  const go = useCallback((next: VoiceState, sound?: Cue) => {
    stateRef.current = next;
    setState(next);
    if (sound) {
      playCue(sound);
      setCue(sound);
    }
  }, []);

  const stopReading = useCallback(() => {
    reader.current?.stop();
    reader.current = null;
    streaming.current = null;
    setReading(null);
  }, []);

  const read = useCallback(
    async (markdown: string, progress?: (step: ReadingStep) => void): Promise<boolean> => {
      const current = new Reader();
      reader.current = current;
      try {
        await current.read(speakable(markdown, names), progress);
        return reader.current === current;
      } finally {
        if (reader.current === current) reader.current = null;
      }
    },
    [names],
  );

  const listen = useCallback(async () => {
    // The sound first: a phone may quiet its speaker while it opens the microphone (ADR-0088). Presses
    // meanwhile wait.
    stateRef.current = "waiting";
    playCue("start");
    await new Promise((resolve) => window.setTimeout(resolve, CUE_MS));
    try {
      setHeard("");
      await recorder.current.start(setHeard);
      setStream(recorder.current.stream);
      stateRef.current = "listening";
      setState("listening");
      setCue("start");
      begin("listening");
    } catch (error) {
      fail(error);
    }
  }, [begin, fail]);

  // A request is said, and said again on a media button; a speech model that fails leaves it on the screen.
  const say = useCallback(
    (sentence: string) => {
      stopReading();
      void read(sentence).catch(() => undefined);
    },
    [read, stopReading],
  );

  // The large button, and the media buttons: start the turn, end it, or stop the reading and talk. While a
  // request waits, they say it again: the microphone stays closed (UX-041).
  const press = useCallback(async () => {
    const now = stateRef.current;
    if (now === "asking") {
      if (askingRef.current) say(askingRef.current.sentence);
      return;
    }
    if (now === "idle" || now === "failed") return listen();
    if (now === "reading") {
      stopReading();
      return listen();
    }
    if (now !== "listening") return;
    go("transcribing", "end");
    begin("transcribing");
    setStream(null);
    try {
      const said = (await recorder.current.stop()).trim();
      setHeard(said);
      const send = senders.current.at(-1);
      if (!said || !send) throw new Error("voice.nothing");
      awaiting.current = true;
      go("waiting");
      begin("writing");
      send(said, "hands_free");
    } catch (error) {
      awaiting.current = false;
      fail(error);
    }
  }, [begin, fail, go, listen, say, stopReading]);

  const left = useCallback(() => reader.current?.left() ?? null, []);

  const progress = useCallback((now: ReadingStep) => begin(now.phase, { part: now.part, ...(now.total === undefined ? {} : { total: now.total }) }), [begin]);

  const answering = useCallback(
    (markdown: string, complete = false) => {
      if (!awaiting.current) return;
      const text = complete ? speakable(markdown, names) : speakableSoFar(markdown, names);
      if (streaming.current === null) {
        // The reading starts with the first sentence written, with its sound (ADR-0162).
        if (!text.trim() || stateRef.current !== "waiting") return;
        const current = new Reader();
        reader.current = current;
        go("reading", "answer");
        begin("preparing", { part: 1 });
        const done = current.stream(progress).then(
          () => reader.current === current,
          (error: unknown) => {
            if (reader.current === current) fail(error);
            return false;
          },
        );
        void done.finally(() => {
          if (reader.current === current) reader.current = null;
        });
        streaming.current = { reader: current, done };
      }
      streaming.current.reader.feed(text, complete);
    },
    [begin, fail, go, names, progress],
  );

  const requested = useCallback(
    (request: SpokenRequest) => {
      // The turn's own request, or the next of its requests.
      if (!awaiting.current && stateRef.current !== "asking") return;
      awaiting.current = false;
      const ask = () => {
        askingRef.current = request;
        setAsking(request);
        setStep(null);
        go("asking", "request");
        say(request.sentence);
      };
      // What the turn said before it asked is read to its end first (UX-041, ADR-0162).
      const before = streaming.current;
      streaming.current = null;
      if (before === null) ask();
      else {
        before.reader.feed("", true);
        void before.done.then((finished) => {
          if (finished && stateRef.current === "reading") ask();
        });
      }
    },
    [go, say],
  );

  const choose = useCallback(
    (index: number) => {
      const request = askingRef.current;
      const answer = request?.answers[index];
      if (!request || !answer || stateRef.current !== "asking") return;
      stopReading();
      askingRef.current = null;
      setAsking(null);
      // The turn goes on as any other: its answer is read aloud (UX-041).
      awaiting.current = true;
      go("waiting");
      begin("writing");
      answer.choose();
    },
    [begin, go, stopReading],
  );

  const answered = useCallback(
    (markdown: string) => {
      if (!awaiting.current) return;
      const before = streaming.current;
      streaming.current = null;
      awaiting.current = false;
      // The next turn starts once the answer is complete and read (ADR-0162).
      const listenAfter = (finished: boolean) => {
        if (finished && stateRef.current === "reading") void listen();
      };
      if (before !== null) {
        before.reader.feed(speakable(markdown, names), true);
        void before.done.then(listenAfter);
        return;
      }
      go("reading", "answer");
      begin("preparing", { part: 1 });
      void read(markdown, progress)
        .then((finished) => {
          // The conversation goes on: the next turn starts by itself, with its sound (ADR-0088).
          if (finished && stateRef.current === "reading") void listen();
        })
        .catch(fail);
    },
    [begin, fail, go, listen, names, progress, read],
  );

  const failed = useCallback(() => {
    if (!awaiting.current) return;
    awaiting.current = false;
    stopReading();
    fail(new Error(t("voice.errors.answer")));
  }, [fail, stopReading, t]);

  const close = useCallback(() => {
    setHandsFree(false);
    awaiting.current = false;
    askingRef.current = null;
    setAsking(null);
    stopReading();
    recorder.current.cancel();
    go("idle");
    silence.current?.pause();
    silence.current = null;
  }, [go, stopReading]);

  const open = useCallback(() => {
    stopReading();
    setHandsFree(true);
    go("idle");
    // Playing silence gives the page the media buttons of a headset or a car (ADR-0088).
    const audio = new Audio(silenceUrl());
    audio.loop = true;
    audio.volume = 0.01;
    silence.current = audio;
    void audio.play().catch(() => undefined);
  }, [go, stopReading]);

  // The media buttons and keys, while hands-free mode is on.
  useEffect(() => {
    if (!handsFree) return;
    const session = "mediaSession" in navigator ? navigator.mediaSession : null;
    for (const action of MEDIA_ACTIONS) {
      try {
        session?.setActionHandler(action, () => {
          void silence.current?.play().catch(() => undefined);
          void press();
        });
      } catch {
        // An action this browser does not know.
      }
    }
    if (session && "MediaMetadata" in window) session.metadata = new MediaMetadata({ title: "Sibillo" });
    const key = (event: KeyboardEvent) => {
      if (!MEDIA_KEYS.has(event.key)) return;
      event.preventDefault();
      void press();
    };
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("keydown", key);
      for (const action of MEDIA_ACTIONS) {
        try {
          session?.setActionHandler(action, null);
        } catch {
          // As above.
        }
      }
    };
  }, [handsFree, press]);

  // Still working: a soft tick every few seconds, also while nothing written is left to read (ADR-0162).
  const writing = state === "reading" && step?.kind === "writing";
  useEffect(() => {
    if (!handsFree || (state !== "waiting" && state !== "transcribing" && !writing)) return;
    const timer = window.setInterval(() => {
      playCue("tick");
      setCue("tick");
    }, TICK_MS);
    return () => window.clearInterval(timer);
  }, [handsFree, state, writing]);

  const register = useCallback((sender: Sender) => {
    senders.current.push(sender);
    return () => {
      senders.current = senders.current.filter((item) => item !== sender);
    };
  }, []);

  const readAloud = useCallback(
    (key: string, markdown: string) => {
      stopReading();
      setReading(key);
      void read(markdown)
        .catch((error: unknown) => notify({ kind: "error", title: t("voice.errors.notRead"), text: reasonOf(error) }))
        .finally(() => setReading((now) => (now === key ? null : now)));
    },
    [notify, read, reasonOf, stopReading, t],
  );

  const voice = useMemo<Voice>(
    () => ({
      transcription,
      speech,
      transcriptionRefused,
      speechRefused,
      handsFree,
      state,
      cue,
      press: () => void press(),
      showRun: setRunPose,
      runPose,
      stream,
      heard,
      step,
      left,
      failure,
      open,
      close,
      register,
      answering,
      answered,
      requested,
      asking,
      choose,
      failed,
      reading,
      readAloud,
      stopReading,
    }),
    [transcription, speech, transcriptionRefused, speechRefused, handsFree, state, cue, press, runPose, stream, heard, step, left, failure, open, close, register, answering, answered, requested, asking, choose, failed, reading, readAloud, stopReading],
  );

  return <VoiceContext.Provider value={voice}>{children}</VoiceContext.Provider>;
}

/** Hands-free mode over the content, while it is on. */
export function HandsFreeOverlay() {
  const voice = useVoice();
  if (!voice?.handsFree) return null;
  return (
    <HandsFree
      state={voice.state}
      cue={voice.cue}
      runPose={voice.runPose}
      stream={voice.stream}
      heard={voice.heard}
      step={voice.step}
      left={voice.left}
      failure={voice.failure}
      asking={voice.asking}
      onChoose={voice.choose}
      onPress={voice.press}
      onClose={voice.close}
      transcription={voice.transcription}
      speech={voice.speech}
    />
  );
}

/** Hands-free mode: one large button that a stray touch does not miss, over the conversation (UX-005). */
function HandsFree(props: {
  state: VoiceState;
  cue: Cue | null;
  runPose: Pose;
  stream: MediaStream | null;
  heard: string;
  step: Step | null;
  left: () => ReadingLeft | null;
  failure: string | null;
  asking: SpokenRequest | null;
  onChoose: (index: number) => void;
  onPress: () => void;
  onClose: () => void;
  transcription: ModelOption | undefined;
  speech: ModelOption | undefined;
}) {
  const { t } = useTranslation();
  const remote = [props.transcription, props.speech].find((model) => model?.location === "remote");
  const { state } = props;
  const busy = state === "transcribing" || state === "waiting";
  // The sprite acts out what happens: listening, the run's work, reading aloud (UX-013).
  const pose: Pose = state === "listening" ? "listening" : state === "transcribing" ? "thinking" : state === "waiting" ? props.runPose : state === "reading" ? "answering" : state === "failed" ? "error" : "waiting";
  const { asking } = props;
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") props.onClose();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [props]);
  return (
    <section aria-label={t("voice.handsFree")} className="absolute inset-0 z-30 flex flex-col gap-3 bg-canvas px-4 pt-4 pb-safe text-ink">
      <div className="flex items-center gap-2">
        <h2 className="flex flex-1 items-center gap-2 text-body font-semibold">
          <Headphones className="size-5" aria-hidden="true" />
          {t("voice.handsFree")}
        </h2>
        <Button variant="ghost" onClick={props.onClose}>
          <X aria-hidden="true" />
          {t("voice.leave")}
        </Button>
      </div>
      {/* The upper half: the sprite, the step the turn is at, and what a press does. */}
      <div className="flex min-h-0 flex-4 items-center justify-center">
        <Sprite pose={pose} className="h-full max-h-72 w-auto" />
      </div>
      <StepLine state={state} step={props.step} left={props.left} failure={props.failure} />
      {/* What the user has said so far, a piece at a time while the turn is open (ADR-0163). */}
      {(state === "listening" || state === "transcribing") && props.heard && (
        <p className="line-clamp-4 text-center text-reading text-pretty text-ink-2">{props.heard}</p>
      )}
      <p id="hands-free-hint" className="text-center text-small text-ink-2">
        {t("voice.hint")} {remote ? t("voice.remote", { connection: remote.connection_name }) : t("voice.local")}
      </p>
      {/* The lower half: a request's answers, Deny first and none chosen, in place of the large button (UX-041). */}
      {state === "asking" && asking ? (
        <div role="group" aria-label={t("approvals.title")} data-voice-request="" data-voice-state={state} data-voice-cue={props.cue ?? undefined} className="flex min-h-52 flex-5 flex-col gap-4">
          <p className="text-center text-reading font-semibold text-pretty">{asking.sentence}</p>
          {asking.answers.map((answer, index) => (
            <VoiceAnswerButton key={answer.label} onClick={() => props.onChoose(index)}>
              {answer.label}
            </VoiceAnswerButton>
          ))}
        </div>
      ) : (
      <div className="relative flex min-h-52 flex-5">
        <VoiceButton onClick={props.onPress} disabled={busy} active={state === "listening"} data-voice-state={state} data-voice-cue={props.cue ?? undefined} aria-describedby="hands-free-hint">
          {state === "listening" ? (
            // Room for the bars that show the microphone hears, laid over the button.
            <span className="h-16" aria-hidden="true" />
          ) : busy ? (
            <LoaderCircle className="animate-spin" aria-hidden="true" />
          ) : state === "reading" ? (
            <Volume2 aria-hidden="true" />
          ) : (
            <Mic aria-hidden="true" />
          )}
          <span aria-live="polite">{t(`voice.states.${state}`)}</span>
        </VoiceButton>
        {/* That the microphone hears, as when dictating; beside the button, so that it has a name of its own. */}
        {state === "listening" && props.stream && (
          <VoiceLevel stream={props.stream} label={t("voice.capturing")} className="pointer-events-none absolute inset-x-0 top-1/2 mx-auto mt-2 h-16 w-3/5 -translate-y-full text-on-accent" />
        )}
      </div>
      )}
    </section>
  );
}

/** The time left in words: "45 s", "1 min 20 s". */
function duration(t: TFunction, seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  if (minutes === 0) return t("voice.durationSeconds", { seconds: rest });
  return rest === 0 ? t("voice.durationMinutes", { minutes }) : t("voice.durationMinutesSeconds", { minutes, seconds: rest });
}

/**
 * Which step the turn is at, in words, with how long it has taken, or while it reads, how long the reading of the
 * whole answer still lasts, with a bar of how much of it is behind; or which step failed, and why (UX-005, ADR-0165).
 */
function StepLine({ state, step, left, failure }: { state: VoiceState; step: Step | null; left: () => ReadingLeft | null; failure: string | null }) {
  const { t } = useTranslation();
  const [now, setNow] = useState(() => Date.now());
  const going = state !== "idle" && state !== "failed" && step !== null;
  useEffect(() => {
    if (!going) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [going]);
  const name = step ? t(`voice.steps.${step.kind}`) : "";
  const reading = going && step.kind === "reading" ? left() : null;
  const remaining = reading === null ? "" : t(reading.complete ? "voice.left" : "voice.leftAtLeast", { time: duration(t, roundedLeft(reading.seconds)) });
  return (
    <div className="flex w-full max-w-sm flex-col items-center gap-2">
      <p role="status" className={cx("min-h-8 text-center text-reading font-semibold tabular-nums", state === "failed" ? "text-danger" : "text-ink")}>
        {state === "failed"
          ? `${t("voice.failedStep", { step: name || t("voice.steps.listening") })} ${failure ?? ""}`
          : reading !== null
            ? `${name} · ${remaining}`
            : going
              ? `${name} · ${t("voice.seconds", { count: Math.max(0, Math.floor((now - step.since) / 1000)) })}`
              : ""}
      </p>
      {reading !== null && (
        <div className="w-full">
          <Progress label={t("voice.readSoFar")} value={reading.behind + reading.seconds > 0 ? (100 * reading.behind) / (reading.behind + reading.seconds) : 0} text={remaining} />
        </div>
      )}
    </div>
  );
}
