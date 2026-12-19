// The messages written while the assistant works, above the message box: each can be removed, or sent at once,
// which stops the answer (UX-054, ADR-0161).
import { Paperclip, X } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { Queued } from "../queue";
import { Button, IconButton } from "../ui";

export function QueuedMessages({ items, onRemove, onSendNow }: { items: Queued[]; onRemove: (id: string) => void; onSendNow: () => void }) {
  const { t } = useTranslation();
  if (items.length === 0) return null;
  return (
    <ul aria-label={t("queue.title")} className="mb-2 flex flex-col gap-1">
      {items.map((item) => (
        <li key={item.id} className="flex items-center gap-2 rounded-md border border-line bg-surface py-1 ps-3 pe-1 text-small">
          <span className="line-clamp-3 min-w-0 flex-1 break-words whitespace-pre-wrap text-ink-2">{item.text}</span>
          {item.attachments.length > 0 && (
            <span className="flex flex-none items-center gap-1 text-caption text-ink-3">
              <Paperclip className="size-3.5" aria-hidden="true" />
              {t("queue.files", { count: item.attachments.length })}
            </span>
          )}
          <Button size="sm" variant="ghost" onClick={onSendNow}>
            {t("queue.sendNow")}
          </Button>
          <IconButton label={t("queue.remove")} onClick={() => onRemove(item.id)}>
            <X aria-hidden="true" />
          </IconButton>
        </li>
      ))}
    </ul>
  );
}
