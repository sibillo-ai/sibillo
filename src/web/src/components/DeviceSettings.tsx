// The user's connected devices (UX-046, UX-047, DEV-001, DEV-002, DEV-006, DEV-008, DEV-014, ADR-0147, ADR-0148):
// each signed-in web app and each paired device service, with whether it is online, its latest status and its
// connections of the last 30 days, a name the user may change, and a way to revoke it; the pairing of a device
// service with the code it shows; and the events a paired device delivered (UX-049, DEV-016, ADR-0150).
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Laptop, Server, Smartphone, TriangleAlert } from "lucide-react";
import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, unwrap, type Schemas } from "../api/client";
import { DEVICES, useDevices } from "../device";
import { useNotify } from "../notices";
import { Badge, Button, Card, Dialog, EmptyState, FormField, Loading, Notice, Page, Row, TextInput, Tile } from "../ui";

type Device = Schemas["Device"];
type PairingRequest = Schemas["PairingRequest"];

interface ReportedStatus {
  os?: string;
  browser?: string;
  visible?: boolean;
  battery?: { level: number; charging: boolean };
  version?: string;
  account?: string;
  sudo?: boolean;
  events_dropped?: number;
}

export function DevicesSection() {
  const { t } = useTranslation();
  const devices = useDevices();
  return (
    <Page title={t("devices.title")} description={t("devices.hint")}>
      <PairDevice />
      {devices.isPending && (
        <Card>
          <Loading />
        </Card>
      )}
      {devices.data && (
        <Card rows>
          {devices.data.length === 0 && (
            <EmptyState icon={<Smartphone />} title={t("devices.none")}>
              {t("devices.hint")}
            </EmptyState>
          )}
          {devices.data.map((device) => (
            <DeviceRow key={device.id} device={device} />
          ))}
        </Card>
      )}
    </Page>
  );
}

/** Pairing a device service: the code it shows, what it said of itself, and a name (DEV-001, UX-047). */
function PairDevice() {
  const { t, i18n } = useTranslation();
  const queries = useQueryClient();
  const notify = useNotify();
  const heading = useId();
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState("");
  const [found, setFound] = useState<PairingRequest | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });

  function failed(problem: unknown) {
    if (problem instanceof ApiError && problem.status === 429) setError(t("devices.tooManyAttempts"));
    else if (problem instanceof ApiError && problem.status === 404) setError(t("devices.lookUpFailed"));
    else setError(t("devices.pairFailed"));
  }

  function reset() {
    setOpen(false);
    setCode("");
    setFound(null);
    setName("");
    setError(null);
  }

  async function lookUp(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const request = unwrap(await api.POST("/me/devices/pairings/lookup", { body: { code: code.trim() } }));
      setFound(request);
      setName(request.hostname.slice(0, 60));
    } catch (problem) {
      failed(problem);
    } finally {
      setBusy(false);
    }
  }

  async function confirm(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const paired = unwrap(await api.POST("/me/devices/pairings/confirm", { body: { code: code.trim(), name: name.trim() } }));
      await queries.invalidateQueries({ queryKey: DEVICES });
      notify({ kind: "info", title: t("devices.paired", { name: paired.name }) });
      reset();
    } catch (problem) {
      failed(problem);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <div className="flex flex-col items-start gap-2">
        <Button onClick={() => setOpen(true)}>{t("devices.pair")}</Button>
      </div>
    );
  }
  return (
    <Card>
      <div className="flex flex-col gap-4 p-4">
        <p className="max-w-prose text-small text-ink-2">{t("devices.pairHint")}</p>
        {found === null ? (
          <form onSubmit={(event) => void lookUp(event)} className="flex flex-col gap-3">
            <FormField label={t("devices.pairingCode")} error={error ?? undefined}>
              {(ties) => (
                <div className="flex flex-wrap gap-2">
                  <TextInput
                    {...ties}
                    mono
                    required
                    autoComplete="off"
                    spellCheck={false}
                    maxLength={20}
                    value={code}
                    onChange={(event) => setCode(event.target.value)}
                  />
                  <Button type="submit" busy={busy} disabled={busy || code.trim() === ""}>
                    {t("devices.lookUp")}
                  </Button>
                  <Button variant="ghost" onClick={reset}>
                    {t("devices.cancel")}
                  </Button>
                </div>
              )}
            </FormField>
          </form>
        ) : (
          <section aria-labelledby={heading} className="flex flex-col gap-3">
            <h2 id={heading} className="text-title">
              {t("devices.confirmTitle")}
            </h2>
            {/* What the device said of itself: untrusted, shown and never followed (DEV-001). */}
            <div className="flex flex-col gap-1 text-small">
              <p className="break-words font-mono">{found.hostname}</p>
              <p className="break-words text-ink-2">{t("devices.requestFrom", { os: found.os, version: found.version })}</p>
              <p className="text-ink-2">
                {found.source_address
                  ? t("devices.requestSource", { address: found.source_address, date: date.format(new Date(found.requested_at)) })
                  : t("devices.requestSourceUnknown", { date: date.format(new Date(found.requested_at)) })}
              </p>
            </div>
            <Notice tone="warn" role="note" icon={<TriangleAlert aria-hidden="true" />}>
              {t("devices.pairWarning")}
            </Notice>
            <form onSubmit={(event) => void confirm(event)} className="flex flex-col gap-3">
              <FormField label={t("devices.name")} error={error ?? undefined}>
                {(ties) => <TextInput {...ties} required maxLength={60} value={name} onChange={(event) => setName(event.target.value)} />}
              </FormField>
              <div className="flex flex-wrap gap-2">
                <Button type="submit" variant="primary" busy={busy} disabled={busy || name.trim() === ""}>
                  {t("devices.pairConfirm")}
                </Button>
                <Button variant="ghost" onClick={reset}>
                  {t("devices.cancel")}
                </Button>
              </div>
            </form>
          </section>
        )}
      </div>
    </Card>
  );
}

function DeviceRow({ device }: { device: Device }) {
  const { t, i18n } = useTranslation();
  const queries = useQueryClient();
  const notify = useNotify();
  const heading = useId();
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(device.name);
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState(false);
  const [revoking, setRevoking] = useState(false);
  const [events, setEvents] = useState(false);
  const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
  const reported = (device.status ?? {}) as ReportedStatus;
  const phone = /Android|iOS/.test(reported.os ?? "");
  const service = device.kind === "sibillo-device";
  const Icon = service ? Server : phone ? Smartphone : Laptop;
  const icon = <Icon />;

  async function revoke() {
    setRevoking(false);
    setBusy(true);
    try {
      unwrap(await api.DELETE("/me/devices/{device_id}", { params: { path: { device_id: device.id } } }));
      await queries.invalidateQueries({ queryKey: DEVICES });
    } catch {
      notify({ kind: "error", title: t("devices.revokeFailed") });
    } finally {
      setBusy(false);
    }
  }

  async function rename(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      unwrap(await api.PATCH("/me/devices/{device_id}", { params: { path: { device_id: device.id } }, body: { name: name.trim() } }));
      await queries.invalidateQueries({ queryKey: DEVICES });
      setRenaming(false);
    } catch {
      notify({ kind: "error", title: t("devices.renameFailed") });
    } finally {
      setBusy(false);
    }
  }

  const facts = service
    ? [
        reported.os ? t("devices.deviceService", { version: reported.version ?? "", os: reported.os }) : undefined,
        reported.account ? t(reported.sudo ? "devices.runsAsSudo" : "devices.runsAs", { account: reported.account }) : undefined,
        reported.events_dropped ? t("devices.eventsDropped", { count: reported.events_dropped }) : undefined,
      ].filter(Boolean)
    : [
        reported.browser && reported.os ? t("devices.browserOn", { browser: reported.browser, os: reported.os }) : (reported.browser ?? reported.os),
        reported.battery ? t(reported.battery.charging ? "devices.batteryCharging" : "devices.battery", { level: Math.round(reported.battery.level * 100) }) : undefined,
      ].filter(Boolean);
  return (
    <section aria-labelledby={heading}>
      <Row
        leading={<Tile>{icon}</Tile>}
        title={
          <>
            <span id={heading} className="min-w-0 break-words">
              {device.name}
            </span>
            {device.current && <Badge tone="accent">{t("devices.thisDevice")}</Badge>}
          </>
        }
        description={
          <>
            <span className="block">
              {device.online
                ? t("devices.online")
                : device.last_seen_at
                  ? t("devices.lastSeen", { date: date.format(new Date(device.last_seen_at)) })
                  : t(service ? "devices.neverConnectedPaired" : "devices.neverConnected")}
            </span>
            {facts.length > 0 && <span className="block">{facts.join(" · ")}</span>}
            {device.needs_update && (
              <span className="block text-warn">{t(device.needs_update === "instance" ? "devices.needsUpdateInstance" : "devices.needsUpdateDevice")}</span>
            )}
          </>
        }
        below={
          <div className="flex flex-col gap-3">
            {renaming ? (
              <form onSubmit={(event) => void rename(event)}>
                <FormField label={t("devices.name")}>
                  {(ties) => (
                    <div className="flex gap-2">
                      <TextInput {...ties} required maxLength={60} value={name} onChange={(event) => setName(event.target.value)} />
                      <Button type="submit" busy={busy} disabled={busy || name.trim() === ""}>
                        {t("devices.save")}
                      </Button>
                    </div>
                  )}
                </FormField>
              </form>
            ) : (
              <div className="flex flex-wrap gap-2">
                <Button size="sm" onClick={() => setRenaming(true)}>
                  {t("devices.rename")}
                </Button>
                <Button size="sm" variant="ghost" aria-expanded={history} onClick={() => setHistory(!history)}>
                  {t("devices.connections")}
                </Button>
                {service && (
                  <Button size="sm" variant="ghost" onClick={() => setEvents(true)}>
                    {t("devices.events")}
                  </Button>
                )}
                <Button size="sm" variant="ghost" busy={busy} onClick={() => setRevoking(true)}>
                  {t("devices.revoke")}
                </Button>
              </div>
            )}
            {history && <Connections device={device} />}
            {events && <DeviceEvents device={device} onClose={() => setEvents(false)} />}
            {revoking && (
              <Dialog
                size="sm"
                onClose={() => setRevoking(false)}
                title={t("devices.revokeTitle", { device: device.name })}
                description={t(device.current ? "devices.revokeThisBody" : "devices.revokeBody")}
                footer={
                  <>
                    <Button onClick={() => setRevoking(false)}>{t("devices.cancel")}</Button>
                    <Button variant="danger-solid" onClick={() => void revoke()}>
                      {t("devices.revoke")}
                    </Button>
                  </>
                }
              />
            )}
          </div>
        }
      >
        <Badge tone={device.online ? "ok" : "neutral"}>{t(device.online ? "devices.onlineBadge" : "devices.offlineBadge")}</Badge>
      </Row>
    </section>
  );
}

/** A device's connections of the last 30 days, newest first (DEV-002). */
function Connections({ device }: { device: Device }) {
  const { t, i18n } = useTranslation();
  const connections = useQuery({
    queryKey: [...DEVICES, device.id, "connections"],
    queryFn: async () => unwrap(await api.GET("/me/devices/{device_id}/connections", { params: { path: { device_id: device.id } } })).items,
  });
  const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
  if (connections.isPending) return <Loading />;
  const items = connections.data ?? [];
  if (items.length === 0) return <p className="text-small text-ink-2">{t("devices.noConnections")}</p>;
  return (
    <ul aria-label={t("devices.connectionsOf", { device: device.name })} className="flex flex-col gap-1 text-small text-ink-2 tabular-nums">
      {items.map((item) => (
        <li key={item.id}>
          {item.closed_at
            ? t("devices.connectedFromTo", { from: date.format(new Date(item.opened_at)), to: date.format(new Date(item.closed_at)) })
            : t("devices.connectedSince", { from: date.format(new Date(item.opened_at)) })}
        </li>
      ))}
    </ul>
  );
}

/** The events a paired device delivered in the last 30 days, newest first, and what each did (DEV-016, UX-049). */
function DeviceEvents({ device, onClose }: { device: Device; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const events = useQuery({
    queryKey: [...DEVICES, device.id, "events"],
    queryFn: async () => unwrap(await api.GET("/me/devices/{device_id}/events", { params: { path: { device_id: device.id } } })).items,
  });
  const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
  const items = events.data ?? [];
  return (
    <Dialog onClose={onClose} title={t("devices.eventsOf", { device: device.name })} description={t("devices.eventsHint")}>
      {events.isPending && <Loading />}
      {!events.isPending && items.length === 0 && <p className="text-small text-ink-2">{t("devices.noEvents")}</p>}
      {items.length !== 0 && (
        <ul aria-label={t("devices.eventsOf", { device: device.name })} className="flex flex-col gap-4">
          {items.map((item) => (
            <DeviceEventItem key={item.id} item={item} when={date.format(new Date(item.emitted_at))} />
          ))}
        </ul>
      )}
    </Dialog>
  );
}

function DeviceEventItem({ item, when }: { item: Schemas["DeviceEvent"]; when: string }) {
  const { t } = useTranslation();
  const [shown, setShown] = useState(false);
  const data = useId();
  return (
    <li className="flex flex-col gap-1 text-small">
      {/* What a script of the device wrote: untrusted, shown and never followed (DEV-010). */}
      <p className="break-words font-semibold text-body">{item.description}</p>
      <p className="text-ink-2 tabular-nums">{t("devices.eventEmitted", { date: when, account: item.account })}</p>
      {item.outcomes.length === 0 ? (
        <p className="text-ink-2">{t("devices.eventNoTask")}</p>
      ) : (
        item.outcomes.map((outcome) => (
          <p key={outcome.task_id} className={outcome.outcome === "fired" ? "text-ink" : "text-warn"}>
            {t(`devices.eventOutcomes.${outcome.outcome}`, { task: outcome.task_name ?? t("devices.eventDeletedTask") })}
          </p>
        ))
      )}
      {item.data !== "" && (
        <div className="flex flex-col items-start gap-1">
          <Button size="sm" variant="ghost" aria-expanded={shown} aria-controls={data} onClick={() => setShown(!shown)}>
            {t(shown ? "devices.hideData" : "devices.showData")}
          </Button>
          {shown && (
            <pre id={data} tabIndex={0} className="max-h-64 w-full overflow-auto rounded-sm bg-hover p-3 font-mono text-small whitespace-pre-wrap break-words">
              {item.data}
            </pre>
          )}
        </div>
      )}
    </li>
  );
}
