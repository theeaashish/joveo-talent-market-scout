import { EventSchema } from "@ag-ui/core/schemas";
import { z } from "zod";
import { runViewSchema, type Activity } from "../schemas";

const fields = runViewSchema.shape;
const progress = runViewSchema.pick({ stage: true, result_kind: true });
const snapshot = progress.extend({
  id: fields.id,
  status: fields.status,
  clarification: fields.pause,
  error_code: z.string().nullable(),
});
type Snapshot = z.infer<typeof snapshot>;

function check(condition: unknown): asserts condition {
  if (!condition) throw new Error("Unexpected research stream event.");
}

// One decoder per HTTP response. An execution ID is only meaningful within
// this connection, whereas the investigation ID survives clarification.
export function researchProtocol(
  id: string,
  handlers: {
    activity: (activities: Activity[]) => void;
    state: (state: Snapshot) => void;
  },
) {
  let execution: string | undefined;
  let state: Snapshot | undefined;
  let sequence = -1;

  return (data: string) => {
    const event = EventSchema.parse(JSON.parse(data));
    if (event.type === "RUN_STARTED") {
      check(!execution && event.threadId === id && event.runId);
      execution = event.runId;
      return;
    }
    check(execution);
    switch (event.type) {
      case "ACTIVITY_SNAPSHOT": {
        check(
          event.messageId === `research-activity-${id}` &&
            event.activityType === "research.timeline" &&
            event.replace === true,
        );
        const entries = fields.activities.parse(event.content.activities);
        const last = entries.at(-1)?.sequence ?? 0;
        check(last >= sequence);
        sequence = last;
        handlers.activity(entries);
        return;
      }
      case "STATE_SNAPSHOT":
        state = snapshot.parse(event.snapshot);
        check(
          sequence >= 0 &&
            state.id === id &&
            (state.status === "awaiting_clarification") ===
              Boolean(state.clarification),
        );
        handlers.state(state);
        return;
      case "CUSTOM": {
        const value = progress.parse(event.value);
        check(
          state &&
            event.name === `research.${state.status}` &&
            value.stage === state.stage &&
            value.result_kind === state.result_kind,
        );
        return;
      }
      case "RUN_FINISHED":
        check(
          event.threadId === id && event.runId === execution && event.outcome,
        );
        if (event.outcome.type === "interrupt") {
          check(
            state?.status === "awaiting_clarification" &&
              event.outcome.interrupts.some(
                (i) => i.id === state?.clarification?.pause_id,
              ),
          );
          return "interrupt";
        }
        check(
          event.outcome.type === "success" && state?.status === "completed",
        );
        return "success";
      case "RUN_ERROR":
        // The backend uses this for both failed research and lost observation.
        return "error";
      default:
        throw new Error("Unsupported research stream event.");
    }
  };
}
