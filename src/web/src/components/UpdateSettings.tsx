// The version the instance runs and how it is updated, for the instance admin alone: Sibillo never checks for new
// versions itself, so that it sends nothing out, and says so (UX-048, OBS-002, ADR-0149).
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { api, unwrap } from "../api/client";
import { Card, Group, Loading, Notice, Page, Row } from "../ui";

const RELEASES = "https://github.com/sibillo-ai/sibillo/releases";
// Commands are not translated: the operator types them as they are.
const UPDATE_COMMANDS = "docker compose pull\ndocker compose up --detach --wait";
const NEW_COMPOSE_COMMAND = "docker compose run --rm init";

export function UpdatesSection() {
  const { t } = useTranslation();
  const health = useQuery({ queryKey: ["health", "version"], queryFn: async () => unwrap(await api.GET("/health")) });
  const version = health.data?.version;
  return (
    <Page title={t("updates.title")} description={t("updates.hint")}>
      <Card rows>
        <Row title={t("updates.version")}>
          <span className="font-mono text-body">{version ?? (health.isError ? t("errors.internal_error") : <Loading />)}</span>
        </Row>
        <Row title={t("updates.releasesTitle")} description={t("updates.releasesHint")}>
          <a className="font-semibold text-ink underline underline-offset-2" href={RELEASES} target="_blank" rel="noopener noreferrer">
            {t("updates.releases")}
          </a>
        </Row>
      </Card>
      <Notice title={t("updates.privacyTitle")}>{t("updates.privacy")}</Notice>
      <Group title={t("updates.howTitle")} role="group">
        <Card>
          <div className="flex flex-col gap-3 p-4">
            <p className="text-small text-ink-2">{t("updates.how")}</p>
            <pre tabIndex={0} className="overflow-auto rounded-sm bg-hover p-3 font-mono text-small whitespace-pre-wrap break-words">
              {UPDATE_COMMANDS}
            </pre>
            <p className="text-small text-ink-2">{t("updates.newCompose")}</p>
            <pre tabIndex={0} className="overflow-auto rounded-sm bg-hover p-3 font-mono text-small whitespace-pre-wrap break-words">
              {NEW_COMPOSE_COMMAND}
            </pre>
          </div>
        </Card>
      </Group>
    </Page>
  );
}
