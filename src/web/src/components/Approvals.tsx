// Approval requests, at the end of the thread until the user answers them (UX-022, AGT-007, ADR-0090, ADR-0160),
// and the one request for internet access of a run (AGT-034, ADR-0113).
import { ChevronDown, ChevronRight, Globe, Server, ShieldAlert, TriangleAlert } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ApprovalScope, Interrupt } from "../api/client";
import type { ResumeEntry } from "../api/stream";
import { prepareWithApproval, useDevices, useThisDevice } from "../device";
import { mainArgument } from "../steps";
import { toolLabel } from "../tools";
import { Button, cx, Notice } from "../ui";
import { CodeBlock, Fact, Facts, RequestCard } from "../ui/RequestCard";

const SCOPE_ORDER: ApprovalScope[] = ["once", "turn", "conversation"];

/** The time left before a request is denied, in words. */
function useTimeLeft(expiresAt: string | undefined): string | null {
  const { t } = useTranslation();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  if (!expiresAt) return null;
  const minutes = Math.max(0, Math.round((Date.parse(expiresAt) - now) / 60_000));
  return minutes >= 60 ? t("approvals.deniedInHours", { count: Math.round(minutes / 60) }) : t("approvals.deniedInMinutes", { count: minutes });
}

/** The scopes an approval request offers, narrowest first. */
export function scopesOf(interrupt: Interrupt): ApprovalScope[] {
  const offered: ApprovalScope[] = interrupt.metadata?.internet_access?.scopes ?? interrupt.metadata?.approval?.scopes ?? [];
  return SCOPE_ORDER.filter((scope) => offered.includes(scope));
}

/** A request for internet access: what it lets the assistant do, what could go out, and the calls that wait. */
function InternetAccess({ interrupt }: { interrupt: Interrupt }) {
  const { t } = useTranslation();
  const request = interrupt.metadata?.internet_access;
  const timeLeft = useTimeLeft(interrupt.expiresAt);
  if (!request) return null;
  return (
    <div className="flex flex-col gap-2 text-body">
      <p className="flex items-center gap-2 font-semibold text-pretty">
        <Globe className="size-4 flex-none" aria-hidden="true" />
        {t("approvals.internet.title")}
      </p>
      <p className="text-pretty">{t("approvals.internet.does")}</p>
      <Notice role="note">{t("approvals.internet.sentOut")}</Notice>
      {/* Content from elsewhere in the run may be what asks (AGT-003). */}
      {request.untrusted_content && (
        <Notice tone="error" role="note" icon={<TriangleAlert aria-hidden="true" />}>
          <span className="font-semibold">{t("approvals.internet.untrusted")}</span>
        </Notice>
      )}
      {request.calls.length === 0 ? (
        <p className="text-small text-ink-2">{t("approvals.internet.asked")}</p>
      ) : (
        <>
          <p className="text-small font-semibold text-ink-2">{t("approvals.internet.waiting")}</p>
          {request.calls.map((call, index) => (
            <Facts key={index}>
              <Fact term={toolLabel(t, call.tool)} mono>
                {call.data}
              </Fact>
              <Fact term={t("approvals.destination")}>{call.destination}</Fact>
            </Facts>
          ))}
        </>
      )}
      {timeLeft && <p className="text-small text-ink-2">{timeLeft}</p>}
    </div>
  );
}

/** One approval request: what matters first, the device and the command in full, the rest one press away (UX-022, ADR-0160). */
function Request({ interrupt }: { interrupt: Interrupt }) {
  const { t } = useTranslation();
  const request = interrupt.metadata?.approval;
  const timeLeft = useTimeLeft(interrupt.expiresAt);
  const devices = useDevices().data;
  const [open, setOpen] = useState(false);
  const details = useId();
  if (interrupt.metadata?.internet_access) return <InternetAccess interrupt={interrupt} />;
  if (!request) return null;
  const args = request.arguments;
  // A call to a device names it, never by its ID (UX-043).
  const deviceId = typeof args.device === "string" ? args.device : undefined;
  const device = deviceId === undefined ? undefined : (devices?.find((item) => item.id === deviceId)?.name ?? t("approvals.unknownDevice"));
  const main = mainArgument(request.tool, args);
  const serverTool = request.tool.includes("__");
  return (
    <div className="flex flex-col gap-3 text-body">
      <p className={cx("text-pretty", device === undefined && "font-semibold")}>{request.action}</p>
      {device !== undefined && (
        <p className="flex items-center gap-2 text-title font-semibold break-words">
          <Server className="size-5 flex-none" aria-hidden="true" />
          <span className="min-w-0">{device}</span>
        </p>
      )}
      {/* A tool of a remote MCP server: where the call goes, in view (UX-029). */}
      {serverTool && <p className="font-semibold break-words">{request.destination}</p>}
      {/* The command, or the argument that tells the call apart, in full: wrapped, never scrolled (ADR-0160). */}
      {main && <pre className="rounded-md border border-line bg-sunken p-3 font-mono text-small break-words whitespace-pre-wrap">{main}</pre>}
      <p className="text-small text-pretty text-ink-2">{t(`approvals.reasons.${request.reason}`)}</p>
      {/* A proposed task from a chat with content from elsewhere may come from injected instructions (TSK-006). */}
      {request.reason === "task_proposal" && request.untrusted_content && (
        <Notice tone="error" role="note" icon={<TriangleAlert aria-hidden="true" />}>
          <span className="font-semibold">{t("approvals.proposalUntrusted")}</span>
        </Notice>
      )}
      {timeLeft && <p className="text-small text-ink-2">{timeLeft}</p>}
      {/* The tool's own name, what the call sends and where, and its arguments in full, one press away (UX-003). */}
      <div className="flex flex-col gap-2">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={open ? details : undefined}
          onClick={() => setOpen((was) => !was)}
          className="-mx-1 flex items-center gap-1 self-start rounded-sm px-1 text-small font-medium text-ink-2 hover:text-ink"
        >
          {open ? <ChevronDown className="size-4" aria-hidden="true" /> : <ChevronRight className="size-4 rtl:-scale-x-100" aria-hidden="true" />}
          {t("approvals.details")}
        </button>
        {open && (
          <div id={details} className="flex flex-col gap-2">
            <p>
              <code className="font-mono text-small text-ink-2">{request.tool}</code>
            </p>
            <Facts>
              <Fact term={t("approvals.data")} mono>
                {request.data}
              </Fact>
              <Fact term={t("approvals.destination")}>{request.destination}</Fact>
            </Facts>
            <p className="text-small font-semibold text-ink-2">{t("approvals.arguments")}</p>
            <CodeBlock>{JSON.stringify(args, null, 2)}</CodeBlock>
          </div>
        )}
      </div>
    </div>
  );
}

/** The pending approval requests, one at a time: Deny first, never chosen for the user (UX-022). */
export function ApprovalCard({ interrupts, onDecided }: { interrupts: Interrupt[]; onDecided: (resume: ResumeEntry[]) => void }) {
  const { t } = useTranslation();
  const [decisions, setDecisions] = useState<ResumeEntry[]>([]);
  const thisDevice = useThisDevice();
  const current = interrupts[decisions.length];
  if (!current) return null;
  const scopes = scopesOf(current);

  function decide(entry: ResumeEntry) {
    const all = [...decisions, entry];
    if (all.length >= interrupts.length) onDecided(all);
    else setDecisions(all);
  }

  const decideWith = (scope: ApprovalScope) => {
    // A photo or a file from this very device: the same press opens the camera or the picker (UX-046, ADR-0147).
    const request = current.metadata?.approval;
    const tool = request?.tool;
    const args = (request?.arguments ?? {}) as { device?: unknown; accept?: unknown };
    if ((tool === "take_photo" || tool === "pick_file") && current.toolCallId && thisDevice && args.device === thisDevice.id) {
      const accept = Array.isArray(args.accept) ? args.accept.filter((item): item is string => typeof item === "string") : [];
      prepareWithApproval(current.toolCallId, tool, accept);
    }
    decide({ interruptId: current.id, status: "resolved", payload: { approved: true, scope } });
  };
  // The narrowest answer the request offers is the action; the ones that last longer stand apart.
  const [narrowest, ...longer] = scopes;
  return (
    <RequestCard
      icon={<ShieldAlert aria-hidden="true" />}
      title={t("approvals.title")}
      step={interrupts.length > 1 ? { text: t("questions.counter", { number: decisions.length + 1, total: interrupts.length }) } : undefined}
      footer={
        <>
          <Button size="sm" onClick={() => decide({ interruptId: current.id, status: "resolved", payload: { approved: false } })}>
            {t("approvals.deny")}
          </Button>
          {narrowest && (
            <Button variant="primary" size="sm" onClick={() => decideWith(narrowest)}>
              {t(`approvals.allow.${narrowest}`)}
            </Button>
          )}
        </>
      }
      footerStart={
        longer.length > 0 &&
        longer.map((scope) => (
          <Button key={scope} variant="ghost" size="sm" onClick={() => decideWith(scope)}>
            {t(`approvals.allow.${scope}`)}
          </Button>
        ))
      }
    >
      <Request key={current.id} interrupt={current} />
    </RequestCard>
  );
}
