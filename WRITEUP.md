# Talent Market Scout Agent

## Architecture

I split the work at two decisions a recruiter should be able to inspect. Is the request specific enough to search? Have we collected enough relevant postings?

FastAPI queues a run in PostgreSQL. One worker runs a LangGraph `StateGraph` so closing the browser doesn’t cancel the work. Its [typed state](backend/app/agent/state.py) keeps the original request and preference snapshot separate from the changing scope, answers, search attempts, posting IDs, batch results and final brief. This makes it possible to explain how the request became a result.

In the [graph](backend/app/agent/graph.py), intake routes to clarification, planning or a stop. Planning fixes the location, allowed titles, time window and target. Gemini chooses a bound LangChain tool call. Python validates its arguments, fetches Adzuna pages and filters duplicates and irrelevant postings. After filtering, the graph can finish or widen the window twice. Widening rechecks older postings before spending another request.

The graph partitions eligible IDs, analyses batches of up to 20 and merges validated rows. Python computes statistics across postings so a small batch carries no extra weight. Gemini orders the findings. One Pydantic brief supplies both output formats.

## Human-in-the-loop

The [clarify node](backend/app/agent/nodes/clarify.py) builds a repeatable question set and calls `interrupt()` before any jobs search. LangGraph saves progress through `AsyncPostgresSaver` using the run UUID as `thread_id`. The worker is free to handle other requests while the user thinks.

The UI posts the pause ID and answers keyed by question ID to `/api/v1/runs/{id}/resume`. FastAPI validates them under a row lock and records a receipt so a repeated submission can’t advance the run twice. The worker checks the saved checkpoint and invokes `Command(resume={interrupt_id: response})` on the same thread. LangGraph restarts the node, so everything before the interrupt is side-effect free. The node appends the exchange and intake reassesses the scope. Two rounds and three questions total bound the loop.

## Failure modes

One provider can miss employers, repeat adverts or truncate descriptions. Gemini can miss skills or return unsupported text. The agent checks quotes, allows a bounded retry and reports failed or skipped rows. If only report ordering fails, Python supplies a deterministic order.

Search budgets and quota limits can leave a small sample. The [Pune run](samples/ambiguous/brief.md) used all six requests, then gained 28 matches by widening locally to 45 days. Five adverts disclosed pay, but none had verified units for annual comparison. The brief withheld the band. An interrupted search with no usable evidence fails instead of reporting zero demand.

Hiring outlook uses recent advertising and employer spread. We can’t observe candidate supply. When ranking or coverage undermines that comparison, the brief marks “Competitive” as a low-confidence planning assumption.

## What's next

I’d try LangGraph `Send` for parallel batches with a shared quota limit and deterministic merging. That could reduce latency but increase throttling. Optional plan approval could prevent expensive searches at the cost of another pause. A second source could improve pay coverage, provided we can reconcile units, deduplicate across providers and meet both licences.
