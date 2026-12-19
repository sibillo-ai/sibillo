// Messages written while the assistant works wait in a queue, kept on the device for each conversation until
// they are sent or removed (UX-054, ADR-0161).
import { useCallback, useRef, useState } from "react";

import type { VoiceMode } from "./voice";
import type { AttachedFile } from "./workspace";

/** A message that waits to be sent. */
export interface Queued {
  id: string;
  text: string;
  attachments: AttachedFile[];
  voice?: VoiceMode;
}

const keyOf = (conversationId: string) => `sibillo.queue.${conversationId}`;

function read(conversationId: string): Queued[] {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(keyOf(conversationId)) ?? "[]");
    return Array.isArray(stored) ? (stored as Queued[]).filter((item) => typeof item?.text === "string") : [];
  } catch {
    return [];
  }
}

function write(conversationId: string, items: Queued[]) {
  try {
    if (items.length === 0) localStorage.removeItem(keyOf(conversationId));
    else localStorage.setItem(keyOf(conversationId), JSON.stringify(items));
  } catch {
    // A queue that cannot be stored still works until the app is reloaded.
  }
}

/** The queued messages as one: their texts in order, a blank line apart, with every attachment of each. */
export function joined(items: Queued[]): { text: string; attachments: AttachedFile[]; voice?: VoiceMode } {
  const dictated = items.some((item) => item.voice === "dictated");
  return {
    text: items.map((item) => item.text).join("\n\n"),
    attachments: items.flatMap((item) => item.attachments),
    ...(dictated ? { voice: "dictated" as const } : {}),
  };
}

/** The conversation's queue: its messages, and how to add, remove and take them all. */
export function useQueue(conversationId: string) {
  const [state, setState] = useState(() => ({ conversationId, items: read(conversationId) }));
  // Another conversation has its own queue.
  const current = state.conversationId === conversationId ? state : { conversationId, items: read(conversationId) };
  if (current !== state) setState(current);
  // What the queue holds now, also between a change and the render that shows it.
  const latest = useRef(current);
  if (latest.current.conversationId !== conversationId) latest.current = current;

  const change = useCallback(
    (update: (items: Queued[]) => Queued[]) => {
      const next = { conversationId, items: update(latest.current.items) };
      latest.current = next;
      write(conversationId, next.items);
      setState(next);
    },
    [conversationId],
  );
  const add = useCallback((item: Omit<Queued, "id">) => change((was) => [...was, { ...item, id: crypto.randomUUID() }]), [change]);
  const remove = useCallback((id: string) => change((was) => was.filter((item) => item.id !== id)), [change]);
  /** Every queued message, which leaves the queue. */
  const take = useCallback((): Queued[] => {
    const taken = latest.current.items;
    change(() => []);
    return taken;
  }, [change]);
  return { items: current.items, add, remove, take };
}
