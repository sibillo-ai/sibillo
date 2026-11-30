// The user's passkeys (UX-026, AUTH-010, ADR-0094), the members' on their pages (MembersSettings); and the
// identity linked to the user's account (UX-050, AUTH-015, ADR-0152).
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, LogIn, Plus } from "lucide-react";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError, api, ok, unwrap, type Schemas } from "../api/client";
import { MY_IDENTITY, identityProblem, openProvider } from "../identity";
import { useNotify } from "../notices";
import { createPasskey, passkeysSupported } from "../passkeys";
import { Button, Card, Dialog, EmptyState, FormField, Group, Loading, Notice, Row, TextInput, Tile } from "../ui";

type Passkey = Schemas["Passkey"];

const PASSKEYS = ["me", "passkeys"] as const;

/** What a failed request means for the person typing their password. */
function problemText(t: (key: string) => string, error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return t("passkeys.wrongPassword");
    if (error.status === 429) return t("signIn.rateLimited");
    if (error.status === 503) return t("passkeys.unavailable");
    if (error.code === "auth.passkey_rejected") return t("passkeys.rejected");
  }
  return t("errors.internal_error");
}

/** The user's passkeys: listed, added and removed with the password (UX-026). */
export function PasskeysSection() {
  const { t, i18n } = useTranslation();
  const queries = useQueryClient();
  const passkeys = useQuery({ queryKey: PASSKEYS, queryFn: async () => unwrap(await api.GET("/me/passkeys")) });
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<Passkey | null>(null);
  const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium" });
  const refresh = () => queries.invalidateQueries({ queryKey: PASSKEYS });
  const available = passkeys.data?.available ?? true;
  const items = passkeys.data?.items ?? [];
  const add = available && passkeysSupported() && (
    <Button size="sm" onClick={() => setAdding(true)}>
      <Plus aria-hidden="true" />
      {t("passkeys.add")}
    </Button>
  );
  return (
    <Group role="region" title={t("passkeys.title")} description={t("passkeys.hint")} action={items.length > 0 && add}>
      {!available && <Notice role="note">{t("passkeys.unavailable")}</Notice>}
      {passkeys.isPending && (
        <Card>
          <Loading />
        </Card>
      )}
      {passkeys.data && (
        <Card>
          {items.length === 0 ? (
            <EmptyState icon={<KeyRound />} title={t("passkeys.none")} action={add || undefined}>
              {t("passkeys.noneHint")}
            </EmptyState>
          ) : (
            <ul aria-label={t("passkeys.title")} className="divide-y divide-line">
              {items.map((passkey) => (
                <li key={passkey.id}>
                  <Row
                    leading={
                      <Tile>
                        <KeyRound />
                      </Tile>
                    }
                    title={<span className="min-w-0 break-words">{passkey.name}</span>}
                    description={
                      <>
                        {t("passkeys.added", { date: date.format(new Date(passkey.created_at)) })}
                        {" · "}
                        {passkey.last_used_at === null ? t("passkeys.neverUsed") : t("passkeys.lastUsed", { date: date.format(new Date(passkey.last_used_at)) })}
                      </>
                    }
                  >
                    <Button variant="danger" size="sm" aria-label={t("passkeys.removeLabel", { name: passkey.name })} onClick={() => setRemoving(passkey)}>
                      {t("passkeys.remove")}
                    </Button>
                  </Row>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
      {adding && <AddPasskeyDialog onClose={() => setAdding(false)} onAdded={refresh} />}
      {removing && <RemovePasskeyDialog key={removing.id} passkey={removing} onClose={() => setRemoving(null)} onRemoved={refresh} />}
    </Group>
  );
}

function PasswordField() {
  const { t } = useTranslation();
  return <FormField label={t("signIn.password")}>{(ties) => <TextInput {...ties} name="password" type="password" autoComplete="current-password" required />}</FormField>;
}

function AddPasskeyDialog({ onClose, onAdded }: { onClose: () => void; onAdded: () => Promise<void> }) {
  const { t } = useTranslation();
  const notify = useNotify();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      const registration = unwrap(await api.POST("/me/passkeys/registrations", { body: { password: String(form.get("password") ?? "") } }));
      let credential: Record<string, unknown>;
      try {
        credential = await createPasskey(registration.options);
      } catch {
        setError(t("passkeys.notMade"));
        return;
      }
      unwrap(await api.POST("/me/passkeys", { body: { registration_id: registration.registration_id, name: String(form.get("name") ?? "").trim(), credential } }));
      await onAdded();
      notify({ kind: "info", title: t("passkeys.addedNotice") });
      onClose();
    } catch (failure) {
      setError(problemText(t, failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      onClose={onClose}
      title={t("passkeys.add")}
      description={t("passkeys.addHint")}
      size="sm"
      onSubmit={(event) => void add(event)}
      footer={
        <>
          <Button onClick={onClose}>{t("connection.cancel")}</Button>
          <Button type="submit" variant="primary" busy={busy}>
            {t("passkeys.confirmAdd")}
          </Button>
        </>
      }
    >
      <FormField label={t("passkeys.name")}>{(ties) => <TextInput {...ties} name="name" required maxLength={100} placeholder={t("passkeys.namePlaceholder")} />}</FormField>
      <PasswordField />
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}

function RemovePasskeyDialog({ passkey, onClose, onRemoved }: { passkey: Passkey; onClose: () => void; onRemoved: () => Promise<void> }) {
  const { t } = useTranslation();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function remove(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      const result = await api.POST("/me/passkeys/{passkey_id}/remove", {
        params: { path: { passkey_id: passkey.id } },
        body: { password: String(form.get("password") ?? "") },
      });
      if (!result.response.ok) unwrap(result);
      await onRemoved();
      onClose();
    } catch (failure) {
      setError(problemText(t, failure));
    } finally {
      setBusy(false);
    }
  }

  // A dialog, not one that only asks: it is a form that takes the password.
  return (
    <Dialog
      onClose={onClose}
      title={t("passkeys.removeLabel", { name: passkey.name })}
      description={t("passkeys.removeHint")}
      size="sm"
      onSubmit={(event) => void remove(event)}
      footer={
        <>
          <Button onClick={onClose}>{t("connection.cancel")}</Button>
          <Button type="submit" variant="danger-solid" busy={busy}>
            {t("passkeys.remove")}
          </Button>
        </>
      }
    >
      <PasswordField />
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}

// --- The identity provider (UX-050, AUTH-015, ADR-0152) ---

/** The identity linked to the user's account: shown with its label, linked and removed with the password. */
export function IdentitySection() {
  const { t, i18n } = useTranslation();
  const queries = useQueryClient();
  const status = useQuery({ queryKey: MY_IDENTITY, queryFn: async () => unwrap(await api.GET("/me/identity")) });
  const [linking, setLinking] = useState(false);
  const [removing, setRemoving] = useState(false);
  const fallback = t("identity.genericName");
  if (status.data === undefined) return null;
  const { provider, identity } = status.data;
  // Without a provider, only a link of an earlier one is shown, to remove it.
  if (provider === null && identity === null) return null;
  const name = provider ?? fallback;
  const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium" });
  const refresh = () => queries.invalidateQueries({ queryKey: MY_IDENTITY });
  const link = provider !== null && (
    <Button size="sm" onClick={() => setLinking(true)}>
      {t("identity.link", { name })}
    </Button>
  );
  return (
    <Group
      role="region"
      title={provider === null ? t("identity.titleWithout") : t("identity.title", { name })}
      description={provider === null ? undefined : t("identity.hint", { name })}
    >
      <Card>
        {identity === null ? (
          <EmptyState icon={<LogIn />} title={t("identity.notLinked")} action={link || undefined}>
            {t("identity.notLinkedHint", { name })}
          </EmptyState>
        ) : (
          <Row
            leading={
              <Tile>
                <LogIn />
              </Tile>
            }
            title={<span className="min-w-0 break-words">{identity.label}</span>}
            description={
              <>
                {t("identity.linked", { date: date.format(new Date(identity.created_at)) })}
                {" · "}
                {identity.last_used_at === null ? t("identity.neverUsed") : t("identity.lastUsed", { date: date.format(new Date(identity.last_used_at)) })}
                {!identity.usable && <span className="mt-1 block text-warn">{t("identity.unusable")}</span>}
              </>
            }
          >
            <Button variant="danger" size="sm" aria-label={t("identity.removeLabel", { name })} onClick={() => setRemoving(true)}>
              {t("identity.remove")}
            </Button>
          </Row>
        )}
      </Card>
      {linking && <LinkIdentityDialog name={name} onClose={() => setLinking(false)} />}
      {removing && <RemoveIdentityDialog name={name} onClose={() => setRemoving(false)} onRemoved={refresh} />}
    </Group>
  );
}

function LinkIdentityDialog({ name, onClose }: { name: string; onClose: () => void }) {
  const { t } = useTranslation();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      // The provider brings the browser back to the app, which completes the link (ADR-0152).
      openProvider(unwrap(await api.POST("/me/identity/link", { body: { password: String(form.get("password") ?? "") } })).authorization_url);
    } catch (failure) {
      setError(identityProblem(t, failure, name));
      setBusy(false);
    }
  }

  return (
    <Dialog
      onClose={onClose}
      title={t("identity.link", { name })}
      description={t("identity.linkHint", { name })}
      size="sm"
      onSubmit={(event) => void start(event)}
      footer={
        <>
          <Button onClick={onClose}>{t("connection.cancel")}</Button>
          <Button type="submit" variant="primary" busy={busy}>
            {t("identity.continue")}
          </Button>
        </>
      }
    >
      <PasswordField />
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}

function RemoveIdentityDialog({ name, onClose, onRemoved }: { name: string; onClose: () => void; onRemoved: () => Promise<void> }) {
  const { t } = useTranslation();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function remove(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      ok(await api.POST("/me/identity/remove", { body: { password: String(form.get("password") ?? "") } }));
      await onRemoved();
      onClose();
    } catch (failure) {
      setError(identityProblem(t, failure, name));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      onClose={onClose}
      title={t("identity.removeLabel", { name })}
      description={t("identity.removeHint")}
      size="sm"
      onSubmit={(event) => void remove(event)}
      footer={
        <>
          <Button onClick={onClose}>{t("connection.cancel")}</Button>
          <Button type="submit" variant="danger-solid" busy={busy}>
            {t("identity.remove")}
          </Button>
        </>
      }
    >
      <PasswordField />
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}
