// The user's connected devices (UX-046, DEV-002, DEV-006, DEV-008, ADR-0147): each signed-in web app, with whether
// it is online, its latest status and its connections of the last 30 days, and a name the user may change.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Laptop, Smartphone } from "lucide-react";
import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap, type Schemas } from "../api/client";
import { DEVICES, useDevices } from "../device";
import { useNotify } from "../notices";
import { Badge, Button, Card, EmptyState, FormField, Loading, Page, Row, TextInput, Tile } from "../ui";

type Device = Schemas["Device"];

interface ReportedStatus {
  os?: string;
  browser?: string;
  visible?: boolean;
  battery?: { level: number; charging: boolean };
}

export function DevicesSection() {
  const { t } = useTranslation();
  const devices = useDevices();
  return (
    <Page title={t("devices.title")} description={t("devices.hint")}>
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

function DeviceRow({ device }: { device: Device }) {
  const { t, i18n } = useTranslation();
  const queries = useQueryClient();
  const notify = useNotify();
  const heading = useId();
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(device.name);
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState(false);
  const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
  const reported = (device.status ?? {}) as ReportedStatus;
  const phone = /Android|iOS/.test(reported.os ?? "");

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

  const facts = [
    reported.browser && reported.os ? t("devices.browserOn", { browser: reported.browser, os: reported.os }) : (reported.browser ?? reported.os),
    reported.battery ? t(reported.battery.charging ? "devices.batteryCharging" : "devices.battery", { level: Math.round(reported.battery.level * 100) }) : undefined,
  ].filter(Boolean);
  return (
    <section aria-labelledby={heading}>
      <Row
        leading={<Tile>{phone ? <Smartphone /> : <Laptop />}</Tile>}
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
                  : t("devices.neverConnected")}
            </span>
            {facts.length > 0 && <span className="block">{facts.join(" · ")}</span>}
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
              </div>
            )}
            {history && <Connections device={device} />}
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
