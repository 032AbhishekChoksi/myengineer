import { useEffect, useReducer, useState } from "react";
import { apiClient } from "../api/client";
import { createInitialTaskViewState, taskEventsReducer } from "./reducer";
import { TaskSocket } from "./taskSocket";
import type { ConnectionState, TaskViewState } from "./types";

export function useTaskStream(taskId: string | null): {
  state: TaskViewState;
  connectionState: ConnectionState;
} {
  const [state, dispatch] = useReducer(
    taskEventsReducer,
    taskId,
    (id) => createInitialTaskViewState(id),
  );
  const [connectionState, setConnectionState] = useState<ConnectionState>("idle");

  useEffect(() => {
    if (!taskId) {
      dispatch({ type: "reset", taskId: null });
      setConnectionState("idle");
      return;
    }

    let cancelled = false;
    dispatch({ type: "reset", taskId });

    // Rehydrate task metadata, pending approvals, and file changes on load/reload
    void apiClient
      .getTask(taskId)
      .then((task) => {
        if (cancelled) return;
        dispatch({
          type: "reset",
          taskId: task.id,
          goal: task.goal,
          model: task.model,
          status: task.status,
        });
        for (const appr of task.pending_approvals ?? []) {
          dispatch({ type: "hydrate_approval", approval: appr });
        }
        for (const clar of task.pending_clarifications ?? []) {
          dispatch({ type: "hydrate_clarification", clarification: clar });
        }
      })
      .catch(() => {});

    void apiClient
      .getTaskChanges(taskId)
      .then((changes) => {
        if (!cancelled) {
          dispatch({ type: "hydrate_changes", changes });
        }
      })
      .catch(() => {});

    const socket = new TaskSocket({
      taskId,
      initialAfterSeq: 0,
      onEvent: (envelope) => {
        if (!cancelled) {
          dispatch({ type: "event", envelope });
        }
      },
      onStateChange: (cs) => {
        if (!cancelled) {
          setConnectionState(cs);
        }
      },
    });
    socket.connect();

    return () => {
      cancelled = true;
      socket.close();
    };
  }, [taskId]);

  return { state, connectionState };
}
