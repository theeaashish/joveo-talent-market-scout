export const id = "59acba18-b209-43e1-bb95-7517dca68c2c";
const timestamp = "2026-12-13T07:00:00Z";
export const pause = {
  kind: "clarification",
  pause_id: "pause-1",
  expires_at: null,
  questions: [
    {
      id: "role-choice",
      field: "role",
      text: "Which discipline?",
      options: ["Civil engineer", "Other"],
    },
    {
      id: "market",
      field: "location",
      text: "Which market?",
      options: ["All of Texas", "Other"],
    },
  ],
};
export const reply = {
  kind: "clarification",
  pause_id: pause.pause_id,
  answers: {
    "role-choice": { option: "Other", text: "Bridge engineer" },
    market: "Austin, Texas, US",
  },
};
export const queued = {
  id,
  status: "queued",
  stage: "intake",
  created_at: timestamp,
  updated_at: timestamp,
  expires_at: null,
  request: { role: "Engineer" },
  resolved_scope: null,
  pause: null,
  result_kind: null,
  warnings: [],
  problem: null,
  activities: [],
};
export const paused = {
  ...queued,
  status: "awaiting_clarification",
  pause,
  activities: [
    { sequence: 1, timestamp, kind: "intake_started", payload: { turn: 1 } },
    {
      sequence: 2,
      timestamp,
      kind: "clarification_requested",
      payload: { turn: 1, questions: 2 },
    },
  ],
};
export const resumed = {
  ...queued,
  activities: [
    ...paused.activities,
    {
      sequence: 3,
      timestamp,
      kind: "answers_accepted",
      payload: { turn: 1, questions: 2 },
    },
  ],
};
export const running = {
  ...resumed,
  status: "running",
  stage: "plan",
  updated_at: "2026-12-13T07:00:05Z",
  resolved_scope: {
    role: "Bridge engineer",
    candidate_titles: ["Bridge engineer"],
    location: "Austin, Texas, US",
    country: "US",
    geography: "city",
    region: "Texas",
    seniority: null,
    work_mode: "any",
    required_skills: [],
    currency_decision: {
      requested: null,
      native: "USD",
      selected: "USD",
      origin: "native",
      mismatch: false,
    },
    provenance: {
      role: "clarification",
      location: "clarification",
      currency: "native",
    },
    overrides: { role: "Engineer" },
  },
  activities: [
    ...resumed.activities,
    {
      sequence: 4,
      timestamp,
      kind: "scope_resolved",
      payload: {
        role: "Bridge engineer",
        location: "Austin, Texas, US",
        country: "US",
        target: 100,
      },
    },
  ],
};
