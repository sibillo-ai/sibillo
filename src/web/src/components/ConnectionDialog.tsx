import { Check, ExternalLink, Minus, X } from "lucide-react";
import { type FormEvent, Fragment, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError, api, unwrap, type Connection, type ConnectionTest, type Schemas } from "../api/client";
import { useNotify } from "../notices";
import { type ConnectionKind, PROVIDERS, type ProviderInfo, providerOf, siteOf } from "../providers";
import { Badge, Button, Checkbox, cx, Dialog, FormField, Group, Notice, Radio, TextArea, TextInput } from "../ui";

const DEFAULT_CONTEXT_WINDOW = 8192;
type Status = Schemas["ConnectionStatus"];

/** A provider's mark: two letters of its name on a tile, never its logo (UX-051). */
function Mark({ provider }: { provider: ProviderInfo }) {
  return (
    <span aria-hidden="true" className="grid size-6 flex-none place-items-center rounded-sm bg-hover text-caption font-semibold text-ink-2">
      {provider.mark || "…"}
    </span>
  );
}

/** The providers, remote and on the network, and any other server last (UX-051, ADR-0159). */
function ProviderPicker({ onChoose }: { onChoose: (kind: ConnectionKind) => void }) {
  const { t } = useTranslation();
  const tile = (provider: ProviderInfo) => (
    <li key={provider.kind}>
      <Button block onClick={() => onChoose(provider.kind)}>
        <Mark provider={provider} />
        <span className="min-w-0 flex-1 truncate text-start">{provider.name}</span>
      </Button>
    </li>
  );
  const groups = [
    { group: "remote" as const, title: t("connection.remoteProviders"), description: t("connection.remoteProvidersHint") },
    { group: "local" as const, title: t("connection.localProviders"), description: t("connection.localProvidersHint") },
  ];
  return (
    <>
      {groups.map(({ group, title, description }) => (
        <Group key={group} role="group" title={title} description={description}>
          <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2">{PROVIDERS.filter((provider) => provider.group === group).map(tile)}</ul>
        </Group>
      ))}
      <Button onClick={() => onChoose("openai_compatible")}>{t("connection.other")}</Button>
    </>
  );
}

/** How to start a server on the network so that Sibillo reaches it (UX-051, ADR-0159). */
function LocalSteps({ provider }: { provider: ProviderInfo }) {
  const { t } = useTranslation();
  return (
    <Notice role="note">
      <ol className="flex list-decimal flex-col gap-2 ps-6">
        <li>
          {provider.command ? t("connection.startCommand", { name: provider.name }) : t(`connection.howto.${provider.kind}`)}
          {provider.command && <pre className="mt-1 rounded-sm bg-hover p-2 font-mono text-caption break-all whitespace-pre-wrap">{provider.command}</pre>}
          {provider.command && t(`connection.howto.${provider.kind}`, { defaultValue: "" }) && <p className="mt-1 text-ink-2">{t(`connection.howto.${provider.kind}`)}</p>}
        </li>
        <li>{t("connection.networkAddress", { port: provider.port })}</li>
      </ol>
    </Notice>
  );
}

/** A connection test, step by step, with the model that answered, and the reason for a failure and how to fix it (UX-016, MOD-025). */
export function TestResult({ test }: { test: ConnectionTest }) {
  const { t } = useTranslation();
  const reason = test.reason;
  return (
    <div role={test.passed ? "status" : "alert"} className={cx("flex flex-col gap-3 rounded-md px-4 py-3 text-small", test.passed ? "bg-ok-soft" : "bg-danger-soft")}>
      <div className={cx("flex items-center gap-2 text-body font-semibold", test.passed ? "text-ok" : "text-danger")}>
        {test.passed ? <Check className="size-4" aria-hidden="true" /> : <X className="size-4" aria-hidden="true" />}
        {test.passed ? t("connection.passed") : t(`connection.reasons.${reason ?? "http_error"}`)}
      </div>
      <p>
        {test.passed ? t("connection.passedBody", { count: test.model_count ?? 0 }) : t(`connection.fixes.${reason ?? "http_error"}`)}
        {test.passed && test.model && <> {t(test.called_tool ? "connection.answeredTool" : "connection.answeredText", { model: test.model })}</>}
      </p>
      <ol className="flex flex-col gap-2">
        {test.steps.map((step) => (
          <li key={step.step} className={cx("flex items-start gap-2", step.outcome === "skipped" && "text-ink-3")}>
            <span className={cx("mt-px flex-none", step.outcome === "passed" ? "text-ok" : step.outcome === "failed" ? "text-danger" : "")} aria-hidden="true">
              {step.outcome === "passed" ? <Check className="size-4" /> : step.outcome === "failed" ? <X className="size-4" /> : <Minus className="size-4" />}
            </span>
            <span className="min-w-0 flex-1">
              <span className={step.outcome === "skipped" ? "font-medium" : "font-semibold"}>{t(`connection.steps.${step.step}`)}</span>
              <span className={cx("block font-mono text-caption break-all", step.outcome === "failed" ? "text-danger" : "text-ink-2")}>{step.detail}</span>
            </span>
            <span className="flex-none text-caption text-ink-3 tabular-nums">{step.duration_ms === null ? "" : step.duration_ms >= 1000 ? `${Math.round(step.duration_ms / 1000)} s` : `${step.duration_ms} ms`}</span>
          </li>
        ))}
      </ol>
      {test.technical_detail && (
        <details>
          <summary className="cursor-pointer font-semibold text-ink-2">{t("connection.technical")}</summary>
          <pre className="mt-2 rounded-sm bg-hover p-2 font-mono text-caption break-all whitespace-pre-wrap">{test.technical_detail}</pre>
        </details>
      )}
    </div>
  );
}

/** Whether a connection works: working, failing since a time and why, or not tested yet (UX-052, MOD-024). */
export function StatusBadge({ status }: { status: Status }) {
  const { t, i18n } = useTranslation();
  if (status.state === "working") {
    return (
      <Badge tone="ok">
        <Check aria-hidden="true" />
        {t("settings.working")}
      </Badge>
    );
  }
  if (status.state === "failing" && status.since) {
    const when = new Date(status.since).toLocaleString(i18n.language, { dateStyle: "medium", timeStyle: "short" });
    return (
      <Badge tone="danger">
        <X aria-hidden="true" />
        {t("settings.failingSince", { when })}
      </Badge>
    );
  }
  return <Badge>{t("settings.untested")}</Badge>;
}

/** Why a failing connection fails, and how to fix it (UX-052). */
export function FailureNotice({ status }: { status: Status }) {
  const { t } = useTranslation();
  if (status.state !== "failing" || !status.reason) return null;
  return (
    <Notice role="note" tone="error" icon={<X aria-hidden="true" />} title={t(`connection.reasons.${status.reason}`)}>
      {t(`connection.fixes.${status.reason}`)}
    </Notice>
  );
}

/** A name for a new connection: its provider's, numbered when the tenant has one already. */
function newName(provider: ProviderInfo, existing: Connection[]): string {
  const taken = new Set(existing.map((connection) => connection.name));
  let name = provider.name;
  for (let number = 2; taken.has(name); number += 1) name = `${provider.name} ${number}`;
  return name;
}

/**
 * Adds a connection from its provider, or changes one (UX-016, UX-025, UX-051); a change that fails its test is
 * not saved (MOD-013). It asks only for what the provider needs: a key for a remote provider, an address for a
 * server on the network, and a context window where the server does not say it.
 */
export function ConnectionDialog(props: { onClose: () => void; onSaved: () => Promise<void>; existing: Connection[]; connection?: Connection }) {
  const { t } = useTranslation();
  const notify = useNotify();
  const editing = props.connection;
  const [chosen, setChosen] = useState<ConnectionKind | null>(null);
  const kind = editing?.kind ?? chosen;
  const provider = kind === null ? null : providerOf(kind);
  const other = provider?.group === "other";
  const [result, setResult] = useState<ConnectionTest | null>(null);
  const [busy, setBusy] = useState<"test" | "save" | null>(null);
  // A stored key goes only to the address it was given for: a new address asks for it again (UX-025, ADR-0117).
  const [moved, setMoved] = useState(false);
  const [removingKey, setRemovingKey] = useState(false);
  const keyAgain = Boolean(editing?.has_api_key) && moved && !removingKey;

  function choose(next: ConnectionKind | null) {
    setChosen(next);
    setResult(null);
  }

  function request(form: HTMLFormElement, known: ProviderInfo): Schemas["CreateConnectionRequest"] {
    const data = new FormData(form);
    const field = (name: string) => String(data.get(name) ?? "").trim();
    if (known.group === "remote") return { name: newName(known, props.existing), kind: known.kind, api_key: field("api_key") };
    const key = field("api_key");
    const window = field("context_window");
    const seeing = named(field("image_models"));
    return {
      name: known.group === "other" ? field("name") : newName(known, props.existing),
      kind: known.kind,
      base_url: field("base_url"),
      ...(known.group === "other" ? { location: field("location") === "remote" ? ("remote" as const) : ("local" as const) } : {}),
      ...(window ? { context_window: Number(window) } : {}),
      ...(seeing.length > 0 ? { image_models: seeing } : {}),
      ...(key ? { api_key: key } : {}),
    };
  }

  /** Only what the admin changed; an empty key keeps the current one. */
  function changes(form: HTMLFormElement, connection: Connection, known: ProviderInfo): Schemas["UpdateConnectionRequest"] {
    const data = new FormData(form);
    const field = (name: string) => String(data.get(name) ?? "").trim();
    const update: Schemas["UpdateConnectionRequest"] = {};
    if (field("name") !== connection.name) update.name = field("name");
    const key = field("api_key");
    if (data.get("remove_key") === "on") update.api_key = null;
    else if (key) update.api_key = key;
    if (known.group !== "remote") {
      if (field("base_url") !== connection.base_url) update.base_url = field("base_url");
      if (data.has("location")) {
        const location = field("location") === "remote" ? "remote" : "local";
        if (location !== connection.location) update.location = location;
      }
      const window = Number(field("context_window"));
      if (field("context_window") && window !== connection.context_window) update.context_window = window;
      // A recognized server says which of its models see images, and the field is not shown (MOD-020).
      const seeing = named(field("image_models"));
      if (data.has("image_models") && seeing.join("\n") !== connection.image_models.join("\n")) update.image_models = seeing;
    }
    return update;
  }

  async function save(event: FormEvent<HTMLFormElement>, connection: Connection, known: ProviderInfo) {
    event.preventDefault();
    const update = changes(event.currentTarget, connection, known);
    if (Object.keys(update).length === 0) {
      props.onClose();
      return;
    }
    setBusy("save");
    setResult(null);
    try {
      const saved = unwrap(await api.PATCH("/tenant/connections/{connection_id}", { params: { path: { connection_id: connection.id } }, body: update }));
      await props.onSaved();
      props.onClose();
      notify({ kind: "info", title: t("connection.saved", { name: saved.name }) });
    } catch (error) {
      failed(error);
    } finally {
      setBusy(null);
    }
  }

  function failed(error: unknown) {
    // A connection that fails its test is not saved; its test says why (MOD-013).
    const test = error instanceof ApiError ? (error.problem.test as ConnectionTest | undefined) : undefined;
    if (test) setResult(test);
    else if (error instanceof ApiError && error.problem.title) notify({ kind: "error", title: t("errors.title"), text: String(error.problem.detail ?? error.problem.title) });
    else notify({ kind: "error", title: t("errors.title"), text: t("errors.internal_error") });
  }

  async function runTest(form: HTMLFormElement | null, known: ProviderInfo) {
    if (form === null || !form.reportValidity()) return;
    setBusy("test");
    setResult(null);
    try {
      setResult(unwrap(await api.POST("/tenant/connection-tests", { body: request(form, known) })));
    } finally {
      setBusy(null);
    }
  }

  async function connect(event: FormEvent<HTMLFormElement>, known: ProviderInfo) {
    event.preventDefault();
    setBusy("save");
    setResult(null);
    const body = request(event.currentTarget, known);
    try {
      const connection = unwrap(await api.POST("/tenant/connections", { body }));
      await props.onSaved();
      props.onClose();
      notify({ kind: "info", title: t("connection.connected", { name: connection.name }), text: t("connection.connectedBody", { count: connection.model_count }) });
    } catch (error) {
      failed(error);
    } finally {
      setBusy(null);
    }
  }

  if (provider === null) {
    return (
      <Dialog onClose={props.onClose} title={t("connection.title")} description={t("connection.kind")} descriptionHidden footer={<Button onClick={props.onClose}>{t("connection.cancel")}</Button>}>
        <ProviderPicker onChoose={choose} />
      </Dialog>
    );
  }
  const remote = provider.group === "remote";
  const title = editing ? t("connection.editTitle", { name: editing.name }) : other ? t("connection.other") : t("connection.addTitle", { name: provider.name });
  return (
    <Dialog
      onClose={props.onClose}
      title={title}
      description={editing ? t("connection.editDescription") : t("connection.kind")}
      descriptionHidden
      onSubmit={(event) => void (editing ? save(event, editing, provider) : connect(event, provider))}
      footerStart={
        !editing && (
          <Button busy={busy === "test"} disabled={busy !== null} onClick={(event) => void runTest(event.currentTarget.form, provider)}>
            {t("connection.test")}
          </Button>
        )
      }
      footer={
        <>
          <Button onClick={props.onClose}>{t("connection.cancel")}</Button>
          <Button type="submit" variant="primary" busy={busy === "save"} disabled={busy !== null}>
            {editing ? t("connection.save") : t("connection.connect")}
          </Button>
        </>
      }
    >
      {!editing && (
        <div>
          <Button size="sm" onClick={() => choose(null)}>
            {t("connection.another")}
          </Button>
        </div>
      )}
      {/* Keyed by the provider, so that choosing another empties the fields. */}
      <Fragment key={provider.kind}>
        {editing && <FormField label={t("connection.name")}>{(ties) => <TextInput {...ties} name="name" required maxLength={100} defaultValue={editing.name} />}</FormField>}
        {remote ? (
          <>
            {!editing && provider.keys && (
              <p className="text-body">
                <a href={provider.keys} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-semibold text-accent underline-offset-2 hover:underline">
                  {t("connection.createKey", { site: siteOf(provider.keys) })}
                  <ExternalLink className="size-4" aria-hidden="true" />
                </a>
              </p>
            )}
            <FormField label={editing ? t("connection.newApiKey") : t("connection.apiKey")} hint={editing ? t("connection.keepKeyHint") : t("connection.keyHint", { name: provider.name })}>
              {(ties) => <TextInput {...ties} name="api_key" type="password" autoComplete="off" required={!editing} />}
            </FormField>
          </>
        ) : (
          <>
            {!editing && !other && <LocalSteps provider={provider} />}
            {!editing && other && <FormField label={t("connection.name")}>{(ties) => <TextInput {...ties} name="name" required maxLength={100} />}</FormField>}
            <FormField label={t("connection.address")} hint={other ? t("connection.addressHint") : undefined}>
              {(ties) => (
                <TextInput
                  {...ties}
                  name="base_url"
                  type="url"
                  required
                  placeholder={provider.port ? `http://192.168.1.10:${provider.port}/v1` : undefined}
                  defaultValue={editing?.base_url}
                  onChange={(event) => setMoved(editing !== undefined && event.currentTarget.value.trim().replace(/\/+$/, "") !== editing.base_url)}
                />
              )}
            </FormField>
            {other && (
              <fieldset className="flex flex-col gap-2">
                <legend className="mb-2 text-small font-semibold">{t("connection.where")}</legend>
                <label className="flex items-center gap-2 text-body">
                  <Radio name="location" value="local" defaultChecked={(editing?.location ?? "local") === "local"} />
                  {t("connection.ownHardware")}
                </label>
                <label className="flex items-center gap-2 text-body">
                  <Radio name="location" value="remote" defaultChecked={editing?.location === "remote"} />
                  {t("connection.elsewhere")}
                </label>
              </fieldset>
            )}
            {(provider.window || editing) && (
              <FormField label={t("connection.contextWindow")} hint={t(provider.kind === "dwarfstar" ? "connection.contextWindowDwarfStar" : "connection.contextWindowHint")}>
                {(ties) => <TextInput {...ties} name="context_window" type="number" min={512} max={10000000} step={1} required defaultValue={editing?.context_window ?? DEFAULT_CONTEXT_WINDOW} />}
              </FormField>
            )}
            {(other || editing) && !editing?.server && (
              <FormField label={t("connection.imageModels")} hint={t("connection.imageModelsHint")}>
                {(ties) => <TextArea {...ties} name="image_models" rows={2} defaultValue={editing?.image_models.join("\n") ?? ""} />}
              </FormField>
            )}
            {(other || editing) && (
              <FormField label={editing ? t("connection.newApiKeyOptional") : t("connection.apiKeyOptional")} hint={keyAgain ? t("connection.newAddressKeyHint") : editing?.has_api_key ? t("connection.keepKeyHint") : undefined}>
                {(ties) => <TextInput {...ties} name="api_key" type="password" autoComplete="off" required={keyAgain} />}
              </FormField>
            )}
            {editing?.has_api_key && (
              <label className="flex items-center gap-2 text-body">
                <Checkbox name="remove_key" onChange={(event) => setRemovingKey(event.currentTarget.checked)} />
                {t("connection.removeKey")}
              </label>
            )}
          </>
        )}
      </Fragment>
      {busy && (
        <p role="status" className="live-text text-body">
          {t("connection.testing")}
        </p>
      )}
      {result && <TestResult test={result} />}
    </Dialog>
  );
}

/** The model names of a field, one per line, without repeats (MOD-020). */
function named(value: string): string[] {
  return [...new Set(value.split("\n").map((name) => name.trim()).filter(Boolean))];
}
