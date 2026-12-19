import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Bell, Blocks, Bot, Brain, Cable, CalendarClock, ChevronLeft, Cloud, Gauge, KeyRound, Palette, Plug, Plus, RefreshCw, Server, ShieldCheck, Smartphone, Sparkles, TriangleAlert, UserRound, Users } from "lucide-react";
import { type ReactNode, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate, useSearchParams } from "react-router";

import { api, unwrap, type Connection, type ConnectionTest, type ModelChoice, type Schemas, type User } from "../api/client";
import { findModel, MODELS, useModels } from "../models";
import { useBusy } from "../busy";
import { useNotify } from "../notices";
import { type Theme, useTheme } from "../theme";
import { Badge, Button, Card, cx, Dialog, EmptyState, Group, IconButton, Loading, NamedByTopBar, NavItem, NavLabel, Notice, Page, Row, Select, TextInput, Tile, ToggleGroup, TopBar } from "../ui";
import { AssistantSection } from "./AssistantSettings";
import { ConnectionDialog, FailureNotice, StatusBadge, TestResult } from "./ConnectionDialog";
import { DevicesSection } from "./DeviceSettings";
import { ModelSelect } from "./ModelPicker";
import { TenantEgressSection } from "./EgressSettings";
import { McpServersSection, ServicesSection } from "./McpSettings";
import { MemorySection } from "./MemorySettings";
import { NotificationsSection } from "./NotificationSettings";
import { PasswordSection } from "./Password";
import { MembersSection } from "./MembersSettings";
import { IdentitySection, PasskeysSection } from "./SecuritySettings";
import { SkillsSection } from "./SkillsSettings";
import { TasksSection } from "./TaskSettings";
import { ActivitySection, ToolPermissionsSection } from "./ToolSettings";
import { UpdatesSection } from "./UpdateSettings";
import { UsageSection } from "./UsageSettings";
import { useOpenMenu } from "./Shell";

type SpeechSettings = Schemas["SpeechSettings"];

const CONNECTIONS = ["connections"] as const;
// The window of a connection to your own server unless set (ADR-0073).

type Tab = "updates" | "models" | "mcp-servers" | "permissions" | "members" | "assistant" | "tasks" | "memory" | "skills" | "services" | "devices" | "activity" | "usage" | "notifications" | "security" | "appearance";

// Where the sections sit beside the open one: Tailwind's `md`.
const WIDE = window.matchMedia("(min-width: 48rem)");

function watchWidth(changed: () => void) {
  WIDE.addEventListener("change", changed);
  return () => WIDE.removeEventListener("change", changed);
}

interface TabItem {
  id: Tab;
  label: string;
  icon: ReactNode;
}

/**
 * The settings: for everyone their assistant (CNV-013, CNV-014), their tasks (UX-031), their memory (UX-027), notifications on this device
 * (UX-004), their passkeys (UX-026) and the theme (UX-011), and, set apart for its admins, the tenant's models (UX-015, UX-016) and members.
 * One column of the form width beside the sections; on a phone the sections are a list the user enters, one page at a time (ADR-0111).
 */
export function Settings({ me }: { me: User }) {
  const { t } = useTranslation();
  const admin = me.role === "tenant_admin";
  const yours: TabItem[] = [
    { id: "assistant", label: t("assistant.title"), icon: <Bot aria-hidden="true" /> },
    { id: "tasks", label: t("settings.tasks"), icon: <CalendarClock aria-hidden="true" /> },
    { id: "memory", label: t("settings.memory"), icon: <Brain aria-hidden="true" /> },
    { id: "skills", label: t("settings.skills"), icon: <Sparkles aria-hidden="true" /> },
    { id: "services", label: t("mcp.services.title"), icon: <Cable aria-hidden="true" /> },
    { id: "devices", label: t("devices.title"), icon: <Smartphone aria-hidden="true" /> },
    { id: "activity", label: t("activity.page.title"), icon: <Activity aria-hidden="true" /> },
    { id: "usage", label: t("usage.page"), icon: <Gauge aria-hidden="true" /> },
    { id: "notifications", label: t("notifications.title"), icon: <Bell aria-hidden="true" /> },
    { id: "security", label: t("settings.security"), icon: <KeyRound aria-hidden="true" /> },
    { id: "appearance", label: t("settings.appearance"), icon: <Palette aria-hidden="true" /> },
  ];
  const tenant: TabItem[] = admin
    ? [
        { id: "models", label: t("settings.models"), icon: <Plug aria-hidden="true" /> },
        { id: "mcp-servers", label: t("mcp.tenant.title"), icon: <Blocks aria-hidden="true" /> },
        { id: "permissions", label: t("permissions.title"), icon: <ShieldCheck aria-hidden="true" /> },
        { id: "members", label: t("settings.members"), icon: <UserRound aria-hidden="true" /> },
      ]
    : [];
  // The instance's own settings, for its admin alone (UX-048).
  const instance: TabItem[] = me.instance_admin ? [{ id: "updates", label: t("updates.title"), icon: <RefreshCw aria-hidden="true" /> }] : [];
  // The open section is in the address, so that a link opens it, such as the Memory page from a chat
  // (UX-027), and a reload keeps it.
  const [search, setSearch] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const openMenu = useOpenMenu();
  const entered = [...yours, ...tenant, ...instance].find((item) => item.id === search.get("section"))?.id;
  const tab = entered ?? (admin ? "models" : "assistant");
  // On a phone no section is open until the user enters one, so none is marked as the current one.
  const beside = useSyncExternalStore(watchWidth, () => WIDE.matches);
  const shown = entered ?? (beside ? tab : null);
  // On a phone a section is a step of the history over the list of sections, so that the device's Back returns
  // to the list; beside the list, choosing a section only changes the address (UX-039).
  const from = location.state as { fromList?: boolean; fromMenu?: boolean } | null;
  const setTab = (id: Tab) => setSearch({ section: id }, beside ? { replace: true } : { state: { fromList: true } });
  /** Back, on a phone: from a section to the list of sections, and from the list to the conversation list. */
  function back() {
    if (entered) {
      if (from?.fromList) void navigate(-1);
      else setSearch({}, { replace: true });
    } else if (from?.fromMenu) void navigate(-1);
    else openMenu();
  }
  const title = [...yours, ...tenant, ...instance].find((item) => item.id === entered)?.label ?? t("settings.title");
  // A section opens at its top, wherever the one before it was scrolled to (UX-039).
  const scroller = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (scroller.current) scroller.current.scrollTop = 0;
  }, [shown]);
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* On a phone the top bar names the open page and leads back (UX-039). */}
      <TopBar
        line
        className="md:hidden"
        title={title}
        start={
          <IconButton label={entered ? t("settings.backToSettings") : t("settings.backToConversations")} onClick={back}>
            <ChevronLeft className="rtl:-scale-x-100" aria-hidden="true" />
          </IconButton>
        }
      />
      <div ref={scroller} className="relative min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-4 pt-6 pb-12 md:flex-row md:justify-center md:gap-12 md:px-6 md:pt-8">
          {/* On a phone: the list of sections until one is entered, then the section alone. */}
          <nav aria-label={t("settings.sections")} className={cx("flex flex-none flex-col gap-px md:sticky md:top-8 md:w-52 md:self-start", entered && "max-md:hidden")}>
            <h1 className="sr-only">{t("settings.title")}</h1>
            <TabGroup title={t("settings.yours")} items={yours} tab={shown} onChoose={setTab} />
            {tenant.length > 0 && <TabGroup title={t("settings.tenant")} items={tenant} tab={shown} onChoose={setTab} />}
            {instance.length > 0 && <TabGroup title={t("settings.instance")} items={instance} tab={shown} onChoose={setTab} />}
          </nav>
          <div className={cx("flex w-full min-w-0 max-w-form flex-col gap-8", !entered && "max-md:hidden")}>
            <NamedByTopBar value>
              {tab === "updates" && me.instance_admin ? (
                <UpdatesSection />
              ) : tab === "models" && admin ? (
                <ModelsSection />
              ) : tab === "mcp-servers" && admin ? (
                <McpServersSection instanceAdmin={me.instance_admin} />
              ) : tab === "permissions" && admin ? (
                <ToolPermissionsSection />
              ) : tab === "members" && admin ? (
                <MembersSection me={me} />
              ) : tab === "security" ? (
                <>
                  <PasswordSection />
                  <PasskeysSection />
                  <IdentitySection />
                </>
              ) : tab === "notifications" ? (
                <NotificationsSection />
              ) : tab === "assistant" ? (
                <AssistantSection />
              ) : tab === "tasks" ? (
                <TasksSection />
              ) : tab === "memory" ? (
                <MemorySection />
              ) : tab === "skills" ? (
                <SkillsSection />
              ) : tab === "services" ? (
                <ServicesSection />
              ) : tab === "devices" ? (
                <DevicesSection />
              ) : tab === "activity" ? (
                <ActivitySection />
              ) : tab === "usage" ? (
                <UsageSection />
              ) : (
                <AppearanceSection />
              )}
            </NamedByTopBar>
          </div>
        </div>
      </div>
    </div>
  );
}

/** The sections of one kind of settings: the user's own, or the tenant's (UX-015). */
function TabGroup({ title, items, tab, onChoose }: { title: string; items: TabItem[]; tab: Tab | null; onChoose: (tab: Tab) => void }) {
  const heading = useId();
  return (
    <div role="group" aria-labelledby={heading} className="flex flex-col gap-px">
      <NavLabel id={heading}>{title}</NavLabel>
      {items.map((item) => (
        <NavItem key={item.id} icon={item.icon} current={tab === item.id && "page"} onClick={() => onChoose(item.id)}>
          {item.label}
        </NavItem>
      ))}
    </div>
  );
}

function AppearanceSection() {
  const { t } = useTranslation();
  const [theme, setTheme] = useTheme();
  const themes: { value: Theme; label: string }[] = [
    { value: "system", label: t("settings.system") },
    { value: "light", label: t("settings.light") },
    { value: "dark", label: t("settings.dark") },
  ];
  return (
    <Page title={t("settings.appearance")}>
      <Card rows>
        <Row title={t("settings.theme")} description={t("settings.themeHint")}>
          <ToggleGroup label={t("settings.theme")} options={themes} value={theme} onChange={setTheme} />
        </Row>
      </Card>
    </Page>
  );
}

function ModelsSection() {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const notify = useNotify();
  const models = useModels();
  const connections = useQuery({ queryKey: CONNECTIONS, queryFn: async () => unwrap(await api.GET("/tenant/connections")).items });
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Connection | null>(null);
  const [removing, setRemoving] = useState<Connection | null>(null);
  const [results, setResults] = useState<Record<string, ConnectionTest>>({});
  const { busy, run } = useBusy();

  async function refresh() {
    await queries.invalidateQueries({ queryKey: CONNECTIONS });
    await queries.invalidateQueries({ queryKey: MODELS });
  }

  async function chooseDefault(choice: ModelChoice) {
    unwrap(await api.PUT("/tenant/default-model", { body: choice }));
    await refresh();
    notify({ kind: "info", title: t("settings.saved") });
  }

  async function test(connection: Connection) {
    const result = unwrap(await api.POST("/tenant/connections/{connection_id}/test", { params: { path: { connection_id: connection.id } } }));
    setResults({ ...results, [connection.id]: result });
    await refresh();
  }

  async function remove(connection: Connection) {
    await api.DELETE("/tenant/connections/{connection_id}", { params: { path: { connection_id: connection.id } } });
    setRemoving(null);
    await refresh();
  }

  const current = models.data?.default;
  return (
    <Page title={t("settings.models")}>
      <Notice role="note" icon={<Users aria-hidden="true" />}>
        {t("settings.tenantNote")}
      </Notice>
      <Card rows>
        <Row wide title={t("settings.defaultModel")} description={t("settings.defaultHint")}>
          <ModelSelect value={current ?? null} onChange={(choice) => void chooseDefault(choice)} label={t("settings.defaultModel")} placeholder={t("settings.noDefault")} policy="tenant" />
        </Row>
      </Card>
      <TenantEgressSection />
      <SpeechSection />
      <Group
        title={t("settings.connections")}
        description={t("settings.connectionsHint")}
        action={
          connections.data?.length !== 0 && (
            <Button size="sm" onClick={() => setAdding(true)}>
              <Plus aria-hidden="true" />
              {t("settings.add")}
            </Button>
          )
        }
      >
        <Card>
          {connections.isPending && <Loading />}
          {connections.data?.length === 0 && (
            <EmptyState
              icon={<Plug />}
              title={t("settings.noConnections")}
              action={
                <Button variant="primary" onClick={() => setAdding(true)}>
                  <Plus aria-hidden="true" />
                  {t("settings.add")}
                </Button>
              }
            >
              {t("settings.noConnectionsHint")}
            </EmptyState>
          )}
          {connections.data && connections.data.length > 0 && (
            <ul aria-label={t("settings.connections")} className="divide-y divide-line">
          {connections.data.map((connection) => (
            <li key={connection.id}>
            <Row
              wrap
              leading={<Tile>{connection.location === "local" ? <Server /> : <Cloud />}</Tile>}
              title={
                <>
                  {connection.name}
                  <Badge>{connection.location === "local" ? t("settings.local") : t("settings.remote")}</Badge>
                </>
              }
              description={<span className="font-mono break-all">{connection.base_url}</span>}
              below={
                <>
                  {!(connection.id in results) && <FailureNotice status={connection.status} />}
                  <ServedWindows connection={connection} models={models.data?.items ?? []} />
                  <div className="flex flex-wrap gap-2">
                    <Button size="sm" busy={busy(`test ${connection.id}`)} onClick={() => void run(`test ${connection.id}`, () => test(connection))}>
                      {connection.status.state === "failing" ? t("settings.testAgain") : t("settings.test")}
                    </Button>
                    <Button size="sm" aria-label={t("settings.editLabel", { name: connection.name })} onClick={() => setEditing(connection)}>
                      {t("settings.edit")}
                    </Button>
                    <Button size="sm" variant="danger" onClick={() => setRemoving(connection)}>
                      {t("settings.remove")}
                    </Button>
                  </div>
                  {connection.id in results && <TestResult test={results[connection.id] as ConnectionTest} />}
                </>
              }
            >
              <div className="flex flex-wrap items-center gap-2 sm:justify-end">
                <StatusBadge status={connection.status} />
                <Badge>{t("settings.modelCount", { count: connection.model_count })}</Badge>
              </div>
            </Row>
            </li>
          ))}
            </ul>
          )}
        </Card>
      </Group>
      {adding && <ConnectionDialog onClose={() => setAdding(false)} onSaved={refresh} existing={connections.data ?? []} />}
      {editing && <ConnectionDialog key={editing.id} connection={editing} onClose={() => setEditing(null)} onSaved={refresh} existing={connections.data ?? []} />}
      {removing && (
        <Dialog
          asks
          size="sm"
          onClose={() => setRemoving(null)}
          title={t("settings.removeTitle", { name: removing.name })}
          description={t("settings.removeBody")}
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

/** Models an Ollama server runs with a smaller window than their connection's, and how to raise it (MOD-019, ADR-0093). */
function ServedWindows({ connection, models }: { connection: Connection; models: Schemas["ModelOption"][] }) {
  const { t, i18n } = useTranslation();
  const configured = connection.context_window;
  const smaller = models.filter(
    (model) => model.connection_id === connection.id && configured !== null && model.served_context_window !== null && model.served_context_window < configured,
  );
  if (configured === null || smaller.length === 0) return null;
  const number = (value: number) => value.toLocaleString(i18n.language);
  return (
    <Notice role="note" tone="warn" icon={<TriangleAlert aria-hidden="true" />}>
      <ul className="flex flex-col gap-1">
        {smaller.map((model) => (
          <li key={model.model}>{t("settings.servedWindow", { model: model.name, served: number(model.served_context_window ?? 0), configured: number(configured) })}</li>
        ))}
      </ul>
      <p className="mt-1 text-ink-2">{t("settings.servedWindowFix", { configured: number(configured) })}</p>
    </Notice>
  );
}

/** The tenant's speech models: one that transcribes spoken turns, one that reads aloud with a voice (API-006, ADR-0088). */
function SpeechSection() {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const notify = useNotify();
  const models = useModels();
  const current = models.data?.speech ?? { transcription: null, speech: null };
  const speechModel = findModel(models.data?.items, current.speech);
  const [pending, setPending] = useState<{ choice: ModelChoice; voice: string } | null>(null);
  const shown = pending ?? (current.speech ? { choice: current.speech, voice: current.speech.voice } : null);
  const shownModel = findModel(models.data?.items, shown?.choice) ?? speechModel;
  const voiceField = useId();

  async function save(settings: SpeechSettings) {
    try {
      unwrap(await api.PUT("/tenant/speech", { body: settings }));
      await queries.invalidateQueries({ queryKey: MODELS });
      setPending(null);
      notify({ kind: "info", title: t("settings.saved") });
    } catch {
      notify({ kind: "error", title: t("errors.title"), text: t("errors.internal_error") });
    }
  }

  function chooseSpeech(choice: ModelChoice) {
    const voices = findModel(models.data?.items, choice)?.voices ?? [];
    const voice = voices[0];
    if (voice) void save({ ...current, speech: { ...choice, voice } });
    else setPending({ choice, voice: "" });
  }

  return (
    <Group title={t("settings.voice")} description={t("settings.voiceHint")}>
      <Card rows>
        <Row wide title={t("settings.transcriptionModel")}>
          <ModelSelect kind="transcription" value={current.transcription} onChange={(choice) => void save({ ...current, transcription: choice })} label={t("settings.transcriptionModel")} placeholder={t("settings.noTranscription")} />
          {current.transcription && (
            <Button size="sm" onClick={() => void save({ ...current, transcription: null })}>
              {t("settings.remove")}
            </Button>
          )}
        </Row>
        <Row wide title={t("settings.speechModel")}>
          <ModelSelect kind="speech" value={shown?.choice ?? null} onChange={chooseSpeech} label={t("settings.speechModel")} placeholder={t("settings.noSpeech")} />
          {current.speech && (
            <Button size="sm" onClick={() => void save({ ...current, speech: null })}>
              {t("settings.remove")}
            </Button>
          )}
        </Row>
        {shown && (
          <Row wide title={t("settings.voiceName")} htmlFor={voiceField}>
            <form
              className="flex min-w-0 flex-1 items-center gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                const voice = String(new FormData(event.currentTarget).get("voice") ?? "").trim();
                if (voice) void save({ ...current, speech: { ...shown.choice, voice } });
              }}
            >
              {shownModel?.voices?.length ? (
                <Select
                  id={voiceField}
                  name="voice"
                  defaultValue={shown.voice}
                  key={`${shown.choice.model}-${shown.voice}`}
                  onChange={(event) => void save({ ...current, speech: { ...shown.choice, voice: event.target.value } })}
                >
                  {shownModel.voices.map((voice) => (
                    <option key={voice}>{voice}</option>
                  ))}
                </Select>
              ) : (
                <>
                  <TextInput id={voiceField} name="voice" defaultValue={shown.voice} key={`${shown.choice.model}-${shown.voice}`} required maxLength={200} placeholder={t("settings.voicePlaceholder")} />
                  <Button type="submit" size="sm">
                    {t("settings.saveVoice")}
                  </Button>
                </>
              )}
            </form>
          </Row>
        )}
      </Card>
    </Group>
  );
}
