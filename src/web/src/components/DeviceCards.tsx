// Calls to the user's devices (DEV-005, UX-046, ADR-0147): a call that waits for a device says which one, and the
// user may give up on it; a call approved elsewhere is shown on the device it names, which the user answers there.
import { Camera, FileUp, Smartphone } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { Interrupt } from "../api/client";
import type { ResumeEntry } from "../api/stream";
import { answerAsked, choose, useAskedCalls } from "../device";
import { Button } from "../ui";
import { RequestCard } from "../ui/RequestCard";

/** The calls that wait for a device, in place of the message box, each with a way to give up on it. */
export function WaitingForDevice({ interrupts, onGiveUp }: { interrupts: Interrupt[]; onGiveUp: (resume: ResumeEntry[]) => void }) {
  const { t } = useTranslation();
  const calls = interrupts.flatMap((interrupt) => (interrupt.metadata?.device_call ? [{ id: interrupt.id, call: interrupt.metadata.device_call }] : []));
  if (calls.length === 0) return null;
  return (
    <RequestCard
      icon={<Smartphone aria-hidden="true" />}
      title={t("devices.waiting.title")}
      footer={
        <Button size="sm" onClick={() => onGiveUp(calls.map(({ id }) => ({ interruptId: id, status: "cancelled" })))}>
          {t("devices.waiting.giveUp")}
        </Button>
      }
    >
      <div className="flex flex-col gap-2 text-body">
        {calls.map(({ id, call }) => (
          <p key={id} className="text-pretty">
            {t(call.device_online ? "devices.waiting.online" : "devices.waiting.offline", { device: call.device_name, what: t(`devices.takes.${call.tool}`) })}
          </p>
        ))}
        <p className="text-small text-ink-2">{t("devices.waiting.hint")}</p>
      </div>
    </RequestCard>
  );
}

/** A call approved elsewhere that needs the user's press on this device: a photo or a file (UX-046). */
export function AskedOfThisDevice() {
  const { t } = useTranslation();
  const calls = useAskedCalls();
  const call = calls[0];
  if (!call) return null;
  const photo = call.tool === "take_photo";
  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-0 z-30 flex justify-center px-4 pb-safe">
      <div className="pointer-events-auto mb-4 w-full max-w-read">
        <RequestCard
          icon={photo ? <Camera aria-hidden="true" /> : <FileUp aria-hidden="true" />}
          title={t("devices.asked.title")}
          footer={
            <>
              <Button size="sm" onClick={() => answerAsked(call.id, null)}>
                {t("devices.asked.decline")}
              </Button>
              <Button variant="primary" size="sm" onClick={() => void choose(call.tool, call.accept).then((file) => answerAsked(call.id, file))}>
                {t(photo ? "devices.asked.takePhoto" : "devices.asked.chooseFile")}
              </Button>
            </>
          }
        >
          <p className="text-body text-pretty">{t(photo ? "devices.asked.photo" : "devices.asked.file")}</p>
        </RequestCard>
      </div>
    </div>
  );
}
