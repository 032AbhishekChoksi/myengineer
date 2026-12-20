import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EventEnvelope } from "../../api/types";
import { TaskSocket } from "../taskSocket";

class MockWebSocket {
  static instances: MockWebSocket[] = [];
  readonly url: string;
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  close() {
    this.closed = true;
    this.onclose?.();
  }

  emitOpen() {
    this.onopen?.();
  }

  emitFrame(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }

  drop() {
    this.onclose?.();
  }
}

describe("TaskSocket", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    MockWebSocket.instances = [];
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("reconnects with after_seq and deduplicates events across network drop", () => {
    const received: EventEnvelope[] = [];
    const states: string[] = [];

    const sock = new TaskSocket({
      taskId: "task-123",
      onEvent: (env) => received.push(env),
      onStateChange: (s) => states.push(s),
      wsFactory: (url) => new MockWebSocket(url) as unknown as WebSocket,
    });

    sock.connect();
    expect(MockWebSocket.instances).toHaveLength(1);
    expect(MockWebSocket.instances[0].url).toContain("after_seq=0");

    const ws1 = MockWebSocket.instances[0];
    ws1.emitOpen();
    ws1.emitFrame({ v: 1, type: "ping" });
    ws1.emitFrame({ v: 1, seq: 1, type: "task_started", ts: "t", payload: {} });
    ws1.emitFrame({ v: 1, seq: 2, type: "thought_delta", ts: "t", payload: { step: 1, delta: "a" } });

    // Simulate network drop
    ws1.drop();
    expect(states).toContain("reconnecting");

    // Advance timer for reconnect
    vi.advanceTimersByTime(1000);
    expect(MockWebSocket.instances).toHaveLength(2);
    const ws2 = MockWebSocket.instances[1];
    expect(ws2.url).toContain("after_seq=2");

    ws2.emitOpen();
    // Duplicate seq=2 and new seq=3
    ws2.emitFrame({ v: 1, seq: 2, type: "thought_delta", ts: "t", payload: { step: 1, delta: "a" } });
    ws2.emitFrame({
      v: 1,
      seq: 3,
      type: "task_finished",
      ts: "t",
      payload: { status: "completed" },
    });

    expect(received.map((e) => e.seq)).toEqual([1, 2, 3]);
    sock.close();
  });
});
