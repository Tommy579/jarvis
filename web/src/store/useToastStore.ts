import { create } from "zustand";

export type ToastTone = "ok" | "error" | "info";

export interface Toast {
  id: number;
  message: string;
  tone: ToastTone;
}

interface ToastState {
  toasts: Toast[];
  push: (message: string, tone?: ToastTone) => void;
  dismiss: (id: number) => void;
}

let seq = 0;
const timers = new Map<number, number>();

export const useToastStore = create<ToastState>((set, get) => ({
  toasts: [],
  push: (message, tone = "ok") => {
    const id = ++seq;
    set((s) => {
      const evicted = s.toasts.length >= 4 ? s.toasts.slice(0, s.toasts.length - 3) : [];
      for (const old of evicted) {
        const oldTimer = timers.get(old.id);
        if (oldTimer !== undefined) {
          window.clearTimeout(oldTimer);
          timers.delete(old.id);
        }
      }
      return { toasts: [...s.toasts.slice(-3), { id, message, tone }] };
    });
    const timeoutId = window.setTimeout(() => {
      timers.delete(id);
      get().dismiss(id);
    }, tone === "error" ? 7000 : 4000);
    timers.set(id, timeoutId);
  },
  dismiss: (id) => {
    const timer = timers.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timers.delete(id);
    }
    set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
  },
}));

export const toast = {
  ok: (m: string) => useToastStore.getState().push(m, "ok"),
  error: (m: string) => useToastStore.getState().push(m, "error"),
  info: (m: string) => useToastStore.getState().push(m, "info"),
};

export function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}
