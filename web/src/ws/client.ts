import type { ClientWsEvent, ServerWsEvent } from "../types/generated";

export interface JarvisWsClientOptions {
  url: string;
  token?: string;
  baseDelayMs?: number;
  maxDelayMs?: number;
  onEvent: (event: ServerWsEvent) => void;
  onConnectionChange?: (connected: boolean) => void;
  onTtsChunk?: (audioBase64: string, seq: number, isLast: boolean) => void;
  WebSocketImpl?: typeof WebSocket;
}

export class JarvisWsClient {
  private url: string;
  private token?: string;
  private baseDelayMs: number;
  private maxDelayMs: number;
  private onEvent: (event: ServerWsEvent) => void;
  private onConnectionChange?: (connected: boolean) => void;
  private onTtsChunk?: (audioBase64: string, seq: number, isLast: boolean) => void;
  private WebSocketImpl: typeof WebSocket;

  private ws: WebSocket | null = null;
  private queue: ClientWsEvent[] = [];
  private readonly maxQueueSize = 50;
  private attempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private closedManually = false;

  constructor(options: JarvisWsClientOptions) {
    this.url = options.url;
    this.token = options.token;
    this.baseDelayMs = options.baseDelayMs ?? 400;
    this.maxDelayMs = options.maxDelayMs ?? 15000;
    this.onEvent = options.onEvent;
    this.onConnectionChange = options.onConnectionChange;
    this.onTtsChunk = options.onTtsChunk;
    this.WebSocketImpl = options.WebSocketImpl ?? WebSocket;
  }

  private buildUrl(): string {
    if (!this.token) return this.url;
    const sep = this.url.includes("?") ? "&" : "?";
    return `${this.url}${sep}token=${encodeURIComponent(this.token)}`;
  }

  connect(): void {
    this.closedManually = false;
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    const socket = new this.WebSocketImpl(this.buildUrl());
    this.ws = socket;

    socket.onopen = () => {
      if (this.ws !== socket) return;
      this.attempt = 0;
      this.onConnectionChange?.(true);
      this.flushQueue();
    };

    socket.onmessage = (msg) => {
      if (this.ws !== socket) return;
      try {
        const parsed: unknown = JSON.parse(String(msg.data));
        if (
          !parsed ||
          typeof parsed !== "object" ||
          Array.isArray(parsed) ||
          typeof (parsed as { type?: unknown }).type !== "string" ||
          !("payload" in parsed)
        ) {
          return;
        }
        const event = parsed as ServerWsEvent;
        if (event.type === "tts.chunk") {
          const p = event.payload as { audio?: unknown; seq?: unknown; is_last?: unknown };
          if (p && typeof p === "object" && typeof p.audio === "string") {
            this.onTtsChunk?.(p.audio, Number(p.seq) || 0, Boolean(p.is_last));
          }
        }
        this.onEvent(event);
      } catch {
        // Ignorer une trame malformee sans interrompre la session
      }
    };

    socket.onclose = (ev: CloseEvent) => {
      if (this.ws !== socket) return;
      this.ws = null;
      this.onConnectionChange?.(false);
      if (ev?.code === 4401) {
        this.closedManually = true;
        return;
      }
      if (!this.closedManually) {
        this.scheduleReconnect();
      }
    };

    socket.onerror = () => {
      // onclose gere la reconnexion exponentielle
    };
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    const delay = Math.min(this.maxDelayMs, this.baseDelayMs * Math.pow(2, this.attempt));
    this.attempt += 1;
    this.reconnectTimer = setTimeout(() => this.connect(), delay);
  }

  private flushQueue(): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    while (this.queue.length > 0) {
      const next = this.queue.shift();
      if (next) {
        this.ws.send(JSON.stringify(next));
      }
    }
  }

  send(event: ClientWsEvent): boolean {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(event));
      return true;
    }
    if (this.queue.length >= this.maxQueueSize) {
      this.queue.shift();
    }
    this.queue.push(event);
    return false;
  }

  queuedCount(): number {
    return this.queue.length;
  }

  disconnect(): void {
    this.closedManually = true;
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.ws?.close();
    this.ws = null;
    this.onConnectionChange?.(false);
  }
}
