// Remote MCP servers in the app: each user's own, added, connected and reviewed in one path, and the household's
// settings of servers (UX-029, ADR-0099, ADR-0100, ADR-0157).
import { useQueryClient } from "@tanstack/react-query";
import { Plug, Plus, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useParams, useSearchParams } from "react-router";

import { api, ApiError, ok, unwrap, type Schemas } from "../api/client";
import { hostOf, MCP_SERVERS, MCP_SETTINGS, needsReview, proposedPrefix, useMcpServerList, useMcpServers, useMcpSettings, type McpServer, type McpServerAuth, type McpServerEventType, type McpServerTool, type UsableServer } from "../mcp";
import { useBusy } from "../busy";
import { useNotify } from "../notices";
import { Badge, Button, Card, Checkbox, Dialog, EmptyState, FormField, Group, IconButton, Loading, Notice, Page, Row, Select, TextInput, Tile, TopBar } from "../ui";
import { MenuButton } from "./Shell";
import { Switch } from "./AssistantSettings";

type Auth = McpServerAuth | "auto";
const AUTHS: Auth[] = ["auto", "none", "token", "oauth"];

/** What went wrong, from an error of the API: its detail when it gives one. */
function problemText(error: unknown, fallback: string): string {
  if (error instanceof ApiError && typeof error.problem.detail === "string" && error.problem.detail) return error.problem.detail;
  return fallback;
}

/** Whether the server needs the user's account, and has none that works. */
function needsAccount(server: McpServer): boolean {
  return server.auth !== "none" && server.credential !== "valid";
}

// --- The user's own servers (AGT-019, AGT-028 to AGT-031) ---

/** The user's servers: add one in one path, connect their account, review its tools, refresh and remove it. */
export function ServicesSection() {
  const { t } = useTranslation();
  const list = useMcpServerList();
  const queries = useQueryClient();
  const [search, setSearch] = useSearchParams();
  const [adding, setAdding] = useState(false);
  // Back from a sign-in, the server's tools wait for review (UX-029).
  const [reviewing, setReviewing] = useState<string | null>(() => search.get("review"));
  const [removing, setRemoving] = useState<McpServer | null>(null);
  const notify = useNotify();
  const { busy, run } = useBusy();

  useEffect(() => {
    if (!search.has("review")) return;
    const next = new URLSearchParams(search);
    next.delete("review");
    setSearch(next, { replace: true });
  }, [search, setSearch]);

  async function changed() {
    await queries.invalidateQueries({ queryKey: MCP_SERVERS });
  }

  async function remove(server: McpServer) {
    try {
      ok(await api.DELETE("/mcp-servers/{server_id}", { params: { path: { server_id: server.id } } }));
    } catch (error) {
      notify({ kind: "error", title: t("errors.title"), text: problemText(error, t("assistant.notSaved")) });
    }
    setRemoving(null);
    await changed();
  }

  const servers = list.data?.items;
  const mayAdd = list.data !== undefined && list.data.allowed && !list.data.denied;
  const current = servers?.find((server) => server.id === reviewing) ?? null;
  const add = mayAdd ? (
    <Button onClick={() => setAdding(true)}>
      <Plus aria-hidden="true" />
      {t("mcp.services.add")}
    </Button>
  ) : undefined;
  return (
    <Page title={t("mcp.services.title")} description={t("mcp.services.hint")}>
      <div className="flex flex-col items-start gap-3">
        {list.data && !list.data.allowed && <Notice tone="warn">{t("mcp.services.off")}</Notice>}
        {list.data && list.data.allowed && list.data.denied && <Notice tone="warn">{t("mcp.services.denied")}</Notice>}
        {list.isPending && (
          <div className="w-full">
            <Card>
              <Loading />
            </Card>
          </div>
        )}
        {servers && (
          <div className="w-full">
            <Card rows>
              {servers.length === 0 && (
                <EmptyState icon={<Plug />} title={t("mcp.services.none")} action={add}>
                  {t("mcp.services.noneHint")}
                </EmptyState>
              )}
              {servers.map((server) => (
                <Service key={server.id} server={server} connectable={mayAdd} onReview={() => setReviewing(server.id)} onRemove={() => setRemoving(server)} onChanged={changed} />
              ))}
            </Card>
          </div>
        )}
        {/* An empty list offers it in its place. */}
        {servers?.length !== 0 && add}
      </div>
      {adding && <AddServer onClose={() => setAdding(false)} onChanged={changed} />}
      {current && <ReviewDialog key={current.id} server={current} onClose={() => setReviewing(null)} onSaved={changed} />}
      {removing && (
        <Dialog
          asks
          size="sm"
          onClose={() => setRemoving(null)}
          title={t("mcp.services.removeTitle", { name: removing.name })}
          description={t("mcp.services.removeBody")}
          footer={
            <>
              <Button onClick={() => setRemoving(null)}>{t("connection.cancel")}</Button>
              <Button variant="danger-solid" busy={busy("remove")} onClick={() => void run("remove", () => remove(removing))}>
                {t("settings.remove")}
              </Button>
            </>
          }
        />
      )}
    </Page>
  );
}

/** One server of the user's: its account, its tools, and what can be done with it. */
function Service({
  server,
  connectable,
  onReview,
  onRemove,
  onChanged,
}: {
  server: McpServer;
  connectable: boolean;
  onReview: () => void;
  onRemove: () => void;
  onChanged: () => Promise<void>;
}) {
  const { t } = useTranslation();
  const notify = useNotify();
  const heading = useId();
  const { busy, run } = useBusy();

  async function refresh() {
    try {
      unwrap(await api.POST("/mcp-servers/{server_id}/refresh", { params: { path: { server_id: server.id } } }));
      notify({ kind: "info", title: t("mcp.services.refreshed", { name: server.name }) });
    } catch (error) {
      notify({ kind: "error", title: t("mcp.services.notRefreshed"), text: problemText(error, t("errors.title")) });
    } finally {
      await onChanged();
    }
  }

  async function disconnect() {
    try {
      ok(await api.DELETE("/mcp-servers/{server_id}/credential", { params: { path: { server_id: server.id } } }));
    } finally {
      await onChanged();
    }
  }

  const accepted = server.tools.filter((tool) => tool.status === "accepted");
  const acceptedEvents = server.event_types.filter((type) => type.status === "accepted");
  const review = needsReview(server);
  const connected = server.credential === "valid";
  return (
    // A region named by the server.
    <section aria-labelledby={heading}>
      <Row
        leading={
          <Tile>
            <Plug />
          </Tile>
        }
        title={
          <>
            <span id={heading}>{server.name}</span>
            <code className="font-mono text-caption font-normal text-ink-2">{server.prefix}__…</code>
            {review && <Badge tone="warn">{t("mcp.services.needsReview")}</Badge>}
          </>
        }
        description={
          <>
            <span className="block break-all">{hostOf(server.url)}</span>
            <span className="block">{accepted.length > 0 ? t("mcp.services.tools", { tools: accepted.map((tool) => tool.accepted?.title ?? tool.name).join(", ") }) : t("mcp.services.noTools")}</span>
            {/* Only a server with the MCP Events extension has event types (TSK-008). */}
            {server.event_types.length > 0 && (
              <span className="block">{acceptedEvents.length > 0 ? t("mcp.services.events", { events: acceptedEvents.map((type) => type.name).join(", ") }) : t("mcp.services.noEvents")}</span>
            )}
            {/* A client given by hand is registered at the service with this server's own callback (ADR-0122). */}
            {server.oauth?.client_registration === "given" && (
              <span className="block">
                {t("mcp.services.callback")} <code className="font-mono break-all">{server.oauth.redirect_uri}</code>
              </span>
            )}
          </>
        }
        below={
          <div className="flex flex-col gap-3">
            {connectable && needsAccount(server) && <Connect server={server} onConnected={onChanged} />}
            <div className="flex flex-wrap gap-2">
              <Button size="sm" {...(review ? { variant: "primary" as const } : {})} aria-label={t("mcp.services.reviewLabel", { name: server.name })} onClick={onReview}>
                {t("mcp.services.review")}
              </Button>
              {connectable && (
                <Button size="sm" busy={busy("refresh")} aria-label={t("mcp.services.refreshLabel", { name: server.name })} onClick={() => void run("refresh", refresh)}>
                  {busy("refresh") ? t("mcp.services.refreshing") : t("mcp.services.refresh")}
                </Button>
              )}
              {server.auth !== "none" && server.credential !== "missing" && (
                <Button size="sm" busy={busy("disconnect")} onClick={() => void run("disconnect", disconnect)}>
                  {t("mcp.services.disconnect")}
                </Button>
              )}
              <Button size="sm" variant="danger" aria-label={t("mcp.services.removeLabel", { name: server.name })} onClick={onRemove}>
                {t("settings.remove")}
              </Button>
            </div>
            {server.auth === "oauth" && server.credential !== "missing" && <p className="text-small text-ink-2">{t("mcp.services.revokeHint")}</p>}
          </div>
        }
      >
        {server.auth !== "none" && <Badge tone={connected ? "ok" : server.credential === "expired" ? "warn" : "neutral"}>{t(`mcp.services.state.${server.credential}`)}</Badge>}
      </Row>
    </section>
  );
}

/** The user's account on a server: a token they enter, or a sign-in at the service (AGT-030, AGT-031). */
function Connect({ server, onConnected }: { server: McpServer; onConnected: (server: McpServer) => Promise<void> | void }) {
  const { t } = useTranslation();
  const notify = useNotify();
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState<"connect" | "signIn" | null>(null);

  async function connect(event: React.FormEvent) {
    event.preventDefault();
    // A form inside a dialog's form submits only itself.
    event.stopPropagation();
    setBusy("connect");
    try {
      const connected = unwrap(await api.PUT("/mcp-servers/{server_id}/credential", { params: { path: { server_id: server.id } }, body: { token } }));
      setToken("");
      await onConnected(connected);
    } catch (error) {
      notify({ kind: "error", title: t("mcp.services.notConnectedError"), text: problemText(error, t("errors.title")) });
    } finally {
      setBusy(null);
    }
  }

  async function signIn() {
    setBusy("signIn");
    try {
      const started = unwrap(await api.POST("/mcp-servers/{server_id}/sign-in", { params: { path: { server_id: server.id } } }));
      window.location.assign(started.authorization_url);
    } catch (error) {
      notify({ kind: "error", title: t("mcp.services.notConnectedError"), text: problemText(error, t("errors.title")) });
      setBusy(null);
    }
  }

  if (server.auth === "oauth") {
    return (
      <div>
        <Button busy={busy === "signIn"} disabled={busy !== null} onClick={() => void signIn()}>
          {t("mcp.services.signIn")}
        </Button>
      </div>
    );
  }
  return (
    <form onSubmit={(event) => void connect(event)}>
      <FormField label={t("mcp.services.token")} hint={t("mcp.services.leastRights")}>
        {(ties) => (
          <div className="flex gap-2">
            <TextInput {...ties} type="password" autoComplete="off" required value={token} onChange={(event) => setToken(event.target.value)} />
            <Button type="submit" busy={busy === "connect"} disabled={busy !== null}>
              {t("mcp.services.connect")}
            </Button>
          </div>
        )}
      </FormField>
    </form>
  );
}

/**
 * Adding a server in one path: what it is, then the user's account when it needs one, then its tools for review, so that it
 * is ready when the dialog closes (UX-029, ADR-0157).
 */
function AddServer({ onClose, onChanged }: { onClose: () => void; onChanged: () => Promise<void> }) {
  const { t } = useTranslation();
  const [server, setServer] = useState<McpServer | null>(null);

  async function reached(next: McpServer) {
    setServer(next);
    await onChanged();
  }

  if (server === null) return <AddServerDialog onClose={onClose} onAdded={reached} />;
  if (needsAccount(server)) {
    return (
      <Dialog
        onClose={onClose}
        title={t("mcp.add.connectTitle", { name: server.name })}
        description={t("mcp.add.connectHint", { name: server.name })}
        footer={<Button onClick={onClose}>{t("mcp.add.later")}</Button>}
      >
        <Connect server={server} onConnected={reached} />
      </Dialog>
    );
  }
  return <ReviewDialog server={server} onClose={onClose} onSaved={onChanged} />;
}

function AddServerDialog({ onClose, onAdded }: { onClose: () => void; onAdded: (server: McpServer) => Promise<void> }) {
  const { t } = useTranslation();
  const [auth, setAuth] = useState<Auth>("auto");
  const [name, setName] = useState("");
  const [prefix, setPrefix] = useState("");
  // The prefix follows the name until the user changes it.
  const [prefixTouched, setPrefixTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function add(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (field: string) => String(form.get(field) ?? "").trim();
    const clientId = text("oauth_client_id");
    const clientSecret = text("oauth_client_secret");
    setBusy(true);
    setProblem(null);
    try {
      const added = unwrap(
        await api.POST("/mcp-servers", {
          body: {
            name: name.trim(),
            prefix,
            url: text("url"),
            ...(auth === "auto" ? {} : { auth }),
            ...(auth === "oauth" && clientId ? { oauth_client_id: clientId } : {}),
            ...(auth === "oauth" && clientId && clientSecret ? { oauth_client_secret: clientSecret } : {}),
          },
        }),
      );
      await onAdded(added);
    } catch (error) {
      setProblem(problemText(error, error instanceof ApiError && error.status === 409 ? t("mcp.add.taken") : t("mcp.add.notAdded")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      onClose={onClose}
      title={t("mcp.add.title")}
      description={t("mcp.add.hint")}
      onSubmit={(event) => void add(event)}
      footer={
        <>
          <Button onClick={onClose}>{t("connection.cancel")}</Button>
          <Button type="submit" variant="primary" busy={busy}>
            {t("mcp.add.button")}
          </Button>
        </>
      }
    >
      <FormField label={t("mcp.add.name")}>
        {(ties) => (
          <TextInput
            {...ties}
            name="name"
            required
            maxLength={100}
            value={name}
            onChange={(event) => {
              setName(event.target.value);
              if (!prefixTouched) setPrefix(event.target.value.trim() ? proposedPrefix(event.target.value) : "");
            }}
          />
        )}
      </FormField>
      <FormField label={t("mcp.add.address")} hint={t("mcp.add.addressHint")}>
        {(ties) => <TextInput {...ties} name="url" type="url" required />}
      </FormField>
      <FormField label={t("mcp.add.prefix")} hint={t("mcp.add.prefixHint")}>
        {(ties) => (
          <TextInput
            {...ties}
            name="prefix"
            required
            maxLength={20}
            pattern="[a-z][a-z0-9]*(_[a-z0-9]+)*"
            autoComplete="off"
            mono
            value={prefix}
            onChange={(event) => {
              setPrefix(event.target.value);
              setPrefixTouched(true);
            }}
          />
        )}
      </FormField>
      <FormField label={t("mcp.add.signIn")} hint={t(`mcp.add.authHints.${auth}`)}>
        {(ties) => (
          <Select {...ties} value={auth} onChange={(event) => setAuth(event.target.value as Auth)}>
            {AUTHS.map((item) => (
              <option key={item} value={item}>
                {t(`mcp.auth.${item}`)}
              </option>
            ))}
          </Select>
        )}
      </FormField>
      {auth === "oauth" && (
        <>
          <FormField label={t("mcp.add.clientId")} hint={t("mcp.add.clientIdHint")}>
            {(ties) => <TextInput {...ties} name="oauth_client_id" autoComplete="off" />}
          </FormField>
          <FormField label={t("mcp.add.clientSecret")}>{(ties) => <TextInput {...ties} name="oauth_client_secret" type="password" autoComplete="off" />}</FormField>
        </>
      )}
      {busy && <Notice role="status">{t("mcp.add.connecting")}</Notice>}
      {problem && <Notice tone="error">{problem}</Notice>}
    </Dialog>
  );
}

function ToolDetails({ tool }: { tool: McpServerTool }) {
  const { t } = useTranslation();
  const listed = tool.listed;
  const accepted = tool.accepted;
  return (
    <div className="flex flex-col gap-2 text-small">
      <code className="font-mono text-caption text-ink-2">{tool.model_name}</code>
      {tool.status === "changed" && accepted && (
        <div className="rounded-md bg-hover px-3 py-2">
          <p className="font-semibold">{t("mcp.review.whenAccepted")}</p>
          <p className="whitespace-pre-wrap">{accepted.description}</p>
        </div>
      )}
      {listed ? (
        <>
          {tool.status === "changed" && <p className="font-semibold">{t("mcp.review.now")}</p>}
          <p className="whitespace-pre-wrap">{listed.description || t("mcp.review.noDescription")}</p>
          <details>
            <summary className="cursor-pointer font-semibold text-ink-2">{t("mcp.review.schema")}</summary>
            <pre className="mt-1 max-h-60 overflow-auto rounded-sm bg-hover p-2 font-mono text-caption">{JSON.stringify(listed.input_schema, null, 2)}</pre>
          </details>
          {listed.annotations && Object.keys(listed.annotations).length > 0 && (
            <p className="text-ink-2">
              {t("mcp.review.hints")} <code className="font-mono text-caption">{JSON.stringify(listed.annotations)}</code>
            </p>
          )}
        </>
      ) : (
        <p className="text-ink-2">{t("mcp.review.goneHint")}</p>
      )}
    </div>
  );
}

/** An event type as its server lists it: its description, and the schemas of a subscription's arguments and of its data. */
function EventTypeDetails({ type }: { type: McpServerEventType }) {
  const { t } = useTranslation();
  const listed = type.listed;
  const accepted = type.accepted;
  return (
    <div className="flex flex-col gap-2 text-small">
      {type.status === "changed" && accepted && (
        <div className="rounded-md bg-hover px-3 py-2">
          <p className="font-semibold">{t("mcp.review.whenAccepted")}</p>
          <p className="whitespace-pre-wrap">{accepted.description}</p>
        </div>
      )}
      {listed ? (
        <>
          {type.status === "changed" && <p className="font-semibold">{t("mcp.review.now")}</p>}
          <p className="whitespace-pre-wrap">{listed.description || t("mcp.review.noDescription")}</p>
          <details>
            <summary className="cursor-pointer font-semibold text-ink-2">{t("mcp.review.arguments")}</summary>
            <pre className="mt-1 max-h-60 overflow-auto rounded-sm bg-hover p-2 font-mono text-caption">{JSON.stringify(listed.input_schema, null, 2)}</pre>
          </details>
          {listed.payload_schema && (
            <details>
              <summary className="cursor-pointer font-semibold text-ink-2">{t("mcp.review.payload")}</summary>
              <pre className="mt-1 max-h-60 overflow-auto rounded-sm bg-hover p-2 font-mono text-caption">{JSON.stringify(listed.payload_schema, null, 2)}</pre>
            </details>
          )}
        </>
      ) : (
        <p className="text-ink-2">{t("mcp.review.eventGoneHint")}</p>
      )}
    </div>
  );
}

/** Whether a tool or an event type can be accepted: listed, and without a problem. */
const usableTool = (item: McpServerTool | McpServerEventType) => item.listed !== null && item.problem === null;

/** What the review chooses at first: every usable item when none was ever accepted, as on a server just added; else those accepted. */
function initiallyChosen(items: (McpServerTool | McpServerEventType)[]): Set<string> {
  const fresh = items.every((item) => item.accepted === null);
  return new Set(items.filter((item) => (fresh ? usableTool(item) : item.status === "accepted")).map((item) => item.name));
}

/** A set with a name added or taken away. */
function toggled(chosen: Set<string>, name: string, on: boolean): Set<string> {
  const next = new Set(chosen);
  if (on) next.add(name);
  else next.delete(name);
  return next;
}

/**
 * Every tool a server lists, each accepted or not by its owner, as the model would read it (AGT-028), and every event type,
 * which a task's trigger may use once accepted (TSK-008). Tools never accepted, as on a server just added or signed in to,
 * are all chosen when usable; later, the tools accepted. Event types are chosen the same way, apart from the tools.
 */
function ReviewDialog({ server, onClose, onSaved }: { server: McpServer; onClose: () => void; onSaved: () => Promise<void> }) {
  const { t } = useTranslation();
  const notify = useNotify();
  const fresh = server.tools.every((tool) => tool.accepted === null);
  const events = server.event_types;
  const [chosen, setChosen] = useState(() => initiallyChosen(server.tools));
  const [chosenEvents, setChosenEvents] = useState(() => initiallyChosen(events));
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    const picked = <T extends McpServerTool | McpServerEventType>(items: T[], names: Set<string>) =>
      items.filter((item) => names.has(item.name) && usableTool(item) && item.digest !== null).map((item) => ({ name: item.name, digest: item.digest ?? "" }));
    const path = { params: { path: { server_id: server.id } } };
    let fallback = t("mcp.review.listedAgain");
    try {
      unwrap(await api.PUT("/mcp-servers/{server_id}/accepted-tools", { ...path, body: { tools: picked(server.tools, chosen) } }));
      // A server without the MCP Events extension lists none, and has none accepted (TSK-008).
      if (events.length > 0) {
        fallback = t("mcp.review.eventsListedAgain");
        unwrap(await api.PUT("/mcp-servers/{server_id}/accepted-event-types", { ...path, body: { event_types: picked(events, chosenEvents) } }));
      }
      await onSaved();
      onClose();
    } catch (error) {
      notify({ kind: "error", title: t("mcp.review.notSaved"), text: problemText(error, fallback) });
      await onSaved();
    } finally {
      setBusy(false);
    }
  }

  const tools = (
    <Card rows>
      {server.tools.length === 0 && (
        <EmptyState icon={<Plug />} title={t("mcp.review.noTools")}>
          {t("mcp.review.noToolsHint")}
        </EmptyState>
      )}
      {server.tools.map((tool) => {
        const label = tool.listed?.title ?? tool.accepted?.title ?? tool.name;
        const usable = usableTool(tool);
        return (
          <Row
            key={tool.name}
            leading={<Checkbox aria-label={t("mcp.review.accept", { name: label })} checked={usable && chosen.has(tool.name)} disabled={!usable} onChange={(event) => setChosen(toggled(chosen, tool.name, event.target.checked))} />}
            title={
              <>
                {label}
                {tool.status !== "not_accepted" && <Badge tone={tool.status === "accepted" ? "ok" : "warn"}>{t(`mcp.review.status.${tool.status}`)}</Badge>}
              </>
            }
            description={tool.problem ? <span className="text-danger">{t(`mcp.review.problems.${tool.problem}`)}</span> : undefined}
            below={<ToolDetails tool={tool} />}
          />
        );
      })}
    </Card>
  );

  return (
    <Dialog
      size="lg"
      onClose={onClose}
      title={t(events.length > 0 ? "mcp.review.titleWithEvents" : "mcp.review.title", { name: server.name })}
      description={t("mcp.review.hint")}
      footer={
        <>
          <Button onClick={onClose}>{fresh ? t("mcp.add.later") : t("conversationMenu.cancel")}</Button>
          <Button variant="primary" busy={busy} onClick={() => void save()}>
            {events.length > 0 ? t("mcp.review.useWithEvents") : t("mcp.review.use")}
          </Button>
        </>
      }
    >
      {events.length === 0 ? (
        tools
      ) : (
        <>
          <Group title={t("mcp.review.tools")}>{tools}</Group>
          <Group title={t("mcp.review.events")} description={t("mcp.review.eventsHint")}>
            <Card rows>
              {events.map((type) => {
                const usable = usableTool(type);
                return (
                  <Row
                    key={type.name}
                    leading={
                      <Checkbox
                        aria-label={t("mcp.review.acceptEvent", { name: type.name })}
                        checked={usable && chosenEvents.has(type.name)}
                        disabled={!usable}
                        onChange={(event) => setChosenEvents(toggled(chosenEvents, type.name, event.target.checked))}
                      />
                    }
                    title={
                      <>
                        <code className="font-mono">{type.name}</code>
                        {type.status !== "not_accepted" && <Badge tone={type.status === "accepted" ? "ok" : "warn"}>{t(`mcp.review.status.${type.status}`)}</Badge>}
                      </>
                    }
                    description={type.problem ? <span className="text-danger">{t(`mcp.review.eventProblems.${type.problem}`)}</span> : undefined}
                    below={<EventTypeDetails type={type} />}
                  />
                );
              })}
            </Card>
          </Group>
        </>
      )}
    </Dialog>
  );
}

/** Where a sign-in to a service comes back: completes it, then shows the server's tools for review (ADR-0100, point 4). */
export function McpSignIn() {
  const { t } = useTranslation();
  const [search] = useSearchParams();
  // Each server has its own redirect address; the API checks the sign-in was for it (ADR-0122).
  const { serverId } = useParams();
  const navigate = useNavigate();
  const queries = useQueryClient();
  const notify = useNotify();
  const started = useRef(false);
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    // Once, even when React runs effects twice: a sign-in is used once.
    if (started.current) return;
    started.current = true;
    const state = search.get("state");
    void (async () => {
      try {
        if (!state || !serverId) throw new Error("no state");
        // What the redirect carried, as it carried it, and where it came back (ADR-0100, point 5, ADR-0122).
        const body: Schemas["CompleteMcpSignInRequest"] = { server_id: serverId, state };
        for (const name of ["code", "iss", "error", "error_description"] as const) {
          const found = search.get(name);
          if (found) body[name] = found;
        }
        const server = unwrap(await api.POST("/mcp-sign-in", { body }));
        await queries.invalidateQueries({ queryKey: MCP_SERVERS });
        notify({ kind: "info", title: t("mcp.services.signedIn", { name: server.name }) });
        await navigate(`/settings?section=services&review=${encodeURIComponent(server.id)}`, { replace: true });
      } catch (error) {
        setFailed(problemText(error, t("mcp.services.signInFailed")));
      }
    })();
  }, [search, serverId, navigate, queries, notify, t]);

  const back = () => void navigate("/settings?section=services", { replace: true });
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* On a phone the top bar is the only way to the conversation list (UX-039). */}
      <TopBar className="md:hidden" start={<MenuButton />} />
      <div className="mx-auto w-full max-w-form p-6">
        <Page title={t("mcp.services.signingIn")}>
          {failed ? (
            <Notice tone="error" action={<Button size="sm" onClick={back}>{t("mcp.services.back")}</Button>}>
              {failed}
            </Notice>
          ) : (
            <Notice role="status">{t("mcp.services.completing")}</Notice>
          )}
        </Page>
      </div>
    </div>
  );
}

// --- The household's settings of servers (AGT-029, AGT-041) ---

/** Whether the household's members may use servers, and the internal origins, which only the instance admin changes. */
export function McpServersSection({ instanceAdmin }: { instanceAdmin: boolean }) {
  const { t } = useTranslation();
  const settings = useMcpSettings();
  const queries = useQueryClient();
  const notify = useNotify();
  const [draft, setDraft] = useState<string[] | null>(null);
  // The switch shows the choice at once, while it is stored.
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [adding, setAdding] = useState(false);
  const [origin, setOrigin] = useState("");
  const { busy, run } = useBusy();

  async function store(next: Schemas["McpSettings"]) {
    try {
      unwrap(await api.PUT("/tenant/mcp-settings", { body: next }));
      setDraft(null);
      setAdding(false);
      setOrigin("");
    } catch (error) {
      notify({ kind: "error", title: t("mcp.household.notSaved"), text: problemText(error, t("errors.title")) });
    }
    await queries.invalidateQueries({ queryKey: MCP_SETTINGS });
    await queries.invalidateQueries({ queryKey: MCP_SERVERS });
  }

  const current = settings.data;
  const origins = draft ?? current?.internal_origins ?? [];
  const pending = origin.trim() ? [...origins, origin.trim()] : origins;
  return (
    <Page title={t("mcp.household.title")} description={t("mcp.household.hint")}>
      {settings.isPending && (
        <Card>
          <Loading />
        </Card>
      )}
      {current && (
        <>
          <Card rows>
            <Switch
              label={t("mcp.household.allowed")}
              description={t("mcp.household.allowedHint")}
              checked={allowed ?? current.servers_allowed}
              onChange={(on) => {
                setAllowed(on);
                void run("allowed", async () => {
                  await store({ servers_allowed: on, internal_origins: current.internal_origins });
                  setAllowed(null);
                });
              }}
            />
          </Card>
          <Group title={t("mcp.household.origins")} description={t("mcp.household.originsHint")}>
            <Card rows>
              {origins.length === 0 && <Row title={t("mcp.household.noOrigins")} />}
              {origins.map((item) => (
                <Row key={item} title={<code className="font-mono font-normal">{item}</code>}>
                  {instanceAdmin && (
                    <IconButton label={t("mcp.household.removeOrigin", { origin: item })} onClick={() => setDraft(origins.filter((other) => other !== item))}>
                      <X />
                    </IconButton>
                  )}
                </Row>
              ))}
            </Card>
            {instanceAdmin && (
              <div className="flex flex-col items-start gap-3">
                {adding ? (
                  <div className="w-full">
                    <FormField label={t("mcp.household.origin")} hint={t("mcp.household.originHint")}>
                      {(ties) => <TextInput {...ties} value={origin} autoComplete="off" mono onChange={(event) => setOrigin(event.target.value)} />}
                    </FormField>
                  </div>
                ) : (
                  <Button size="sm" onClick={() => setAdding(true)}>
                    <Plus aria-hidden="true" />
                    {t("mcp.household.addOrigin")}
                  </Button>
                )}
                {(draft !== null || origin.trim() !== "") && (
                  <Button variant="primary" busy={busy("origins")} onClick={() => void run("origins", () => store({ servers_allowed: current.servers_allowed, internal_origins: pending }))}>
                    {t("mcp.household.saveOrigins")}
                  </Button>
                )}
              </div>
            )}
          </Group>
        </>
      )}
    </Page>
  );
}

// --- Switches (AGT-029) ---

/**
 * One switch per server of the user's, with its accepted tools: rows for the card that holds them, beside the tool switches.
 * Servers taken away from the user, by the household or a tool permission, are off and locked (ADR-0157).
 */
export function ServerSwitches({ off, onChange }: { off: string[]; onChange: (off: string[]) => void }) {
  const { t } = useTranslation();
  const servers = useMcpServers();
  const list = useMcpServerList();
  if (!servers.data || servers.data.length === 0) return null;
  const isOn = (server: UsableServer) => !off.includes(server.id) && !server.denied;
  const changed = new Set((list.data?.items ?? []).filter(needsReview).map((server) => server.id));
  return (
    <>
      {servers.data.map((server) => (
        <Switch
          key={server.id}
          label={server.name}
          description={
            <>
              {server.tools.length > 0 ? server.tools.map((tool) => tool.title ?? tool.model_name).join(", ") : t("mcp.switches.noTools")}
              {server.denied && <span className="block">{t("permissions.lockedByAdmin")}</span>}
              {!server.denied && server.auth !== "none" && server.credential !== "valid" && <span className="block">{t("mcp.switches.notConnected")}</span>}
              {!server.denied && changed.has(server.id) && <span className="block">{t("mcp.switches.needsReview")}</span>}
            </>
          }
          checked={isOn(server)}
          locked={server.denied}
          strong
          onChange={(checked) => onChange(checked ? off.filter((id) => id !== server.id) : [...off.filter((id) => id !== server.id), server.id])}
        />
      ))}
    </>
  );
}
