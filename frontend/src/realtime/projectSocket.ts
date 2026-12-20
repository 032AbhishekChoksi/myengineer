export interface ProjectChannelFrame {
  v: number;
  type: "task_status_changed" | "files_changed" | "ping";
  ts?: string;
  payload?: Record<string, unknown>;
}

export class ProjectSocket {
  private readonly projectId: string;
  private readonly onMessage: (frame: ProjectChannelFrame) => void;
  private ws: WebSocket | null = null;
  private closed = false;
  private attempt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor(projectId: string, onMessage: (frame: ProjectChannelFrame) => void) {
    this.projectId = projectId;
    this.onMessage = onMessage;
  }

  connect(): void {
    if (this.closed) return;
    const proto = typeof window !== "undefined" && window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = typeof window !== "undefined" ? window.location.host : "localhost:5173";
    const url = `${proto}//${host}/api/ws/projects/${this.projectId}`;
    const ws = new WebSocket(url);
    this.ws = ws;

    ws.onopen = () => {
      this.attempt = 0;
    };

    ws.onmessage = (ev) => {
      try {
        const frame = JSON.parse(String(ev.data)) as ProjectChannelFrame;
        if (frame.type === "ping") return;
        this.onMessage(frame);
      } catch {
        // Ignore malformed
      }
    };

    ws.onclose = () => {
      this.ws = null;
      if (this.closed) return;
      const delay = Math.min(15_000, 500 * Math.pow(2, this.attempt));
      this.attempt += 1;
      this.timer = setTimeout(() => {
        this.timer = null;
        this.connect();
      }, delay);
    };
  }

  close(): void {
    this.closed = true;
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }
}
