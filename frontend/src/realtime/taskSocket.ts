import type { EventEnvelope } from "../api/types";
import type { ConnectionState } from "./types";

export interface TaskSocketOptions {
  taskId: string;
  initialAfterSeq?: number;
  onEvent: (envelope: EventEnvelope) => void;
  onStateChange?: (state: ConnectionState) => void;
  wsFactory?: (url: string) => WebSocket;
}

const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled", "interrupted"]);

export class TaskSocket {
  private readonly taskId: string;
  private lastSeq: number;
  private readonly onEvent: (envelope: EventEnvelope) => void;
  private readonly onStateChange?: (state: ConnectionState) => void;
  private readonly wsFactory: (url: string) => WebSocket;

  private ws: WebSocket | null = null;
  private closed = false;
  private finished = false;
  private attempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(options: TaskSocketOptions) {
    this.taskId = options.taskId;
    this.lastSeq = options.initialAfterSeq ?? 0;
    this.onEvent = options.onEvent;
    this.onStateChange = options.onStateChange;
    this.wsFactory = options.wsFactory ?? ((url) => new WebSocket(url));
  }

  connect(): void {
    if (this.closed || this.finished) return;
    this.setState(this.attempt === 0 ? "connecting" : "reconnecting");

    const proto = typeof window !== "undefined" && window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = typeof window !== "undefined" ? window.location.host : "localhost:5173";
    const url = `${proto}//${host}/api/ws/tasks/${this.taskId}?after_seq=${this.lastSeq}`;

    const ws = this.wsFactory(url);
    this.ws = ws;

    ws.onopen = () => {
      this.attempt = 0;
      this.setState("connected");
    };

    ws.onmessage = (msg) => {
      try {
        const data = JSON.parse(String(msg.data)) as Record<string, unknown>;
        if (data.type === "ping") {
          return;
        }
        const env = data as unknown as EventEnvelope;
        if (typeof env.seq !== "number" || env.seq <= this.lastSeq) {
          return;
        }
        this.lastSeq = env.seq;
        this.onEvent(env);
        if (
          env.type === "task_finished" &&
          TERMINAL_STATUSES.has(String(env.payload?.status ?? ""))
        ) {
          this.finished = true;
          this.close();
        }
      } catch {
        // Ignore malformed frame
      }
    };

    ws.onclose = () => {
      this.ws = null;
      if (this.closed || this.finished) {
        this.setState("disconnected");
        return;
      }
      this.scheduleReconnect();
    };

    ws.onerror = () => {
      // onclose will handle reconnect
    };
  }

  private scheduleReconnect(): void {
    if (this.closed || this.finished) return;
    const baseMs = Math.min(15_000, 400 * Math.pow(2, this.attempt));
    const jitter = Math.floor(Math.random() * 250);
    this.attempt += 1;
    this.setState("reconnecting");
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, baseMs + jitter);
  }

  private setState(state: ConnectionState): void {
    this.onStateChange?.(state);
  }

  close(): void {
    this.closed = true;
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
    this.setState("disconnected");
  }
}
