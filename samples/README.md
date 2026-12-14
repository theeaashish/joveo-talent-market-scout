# Saved research runs

These are completed runs from 14 December 2026 using `gemini-3.5-flash-lite` and [The Adzuna API](https://www.adzuna.co.uk/). The files preserve the stored Markdown and JSON values. The JSON is indented for reading. The frontend test fixtures are separate, synthetic examples.

| Run | Input and clarification | Output | Collection |
| --- | --- | --- | --- |
| Bengaluru | [Original request](clear/request.json) · no questions | [Brief](clear/brief.md) · [JSON](clear/brief.json) | 250 results across 5 pages, 7 duplicates, 128 excluded, 115 analysed |
| Pune | [Original request](ambiguous/request.json) · [question and answer](ambiguous/clarification.json) | [Brief](ambiguous/brief.md) · [JSON](ambiguous/brief.json) | 300 results across 6 pages, 2 duplicates, 194 excluded, 104 analysed |

Both runs targeted 100 postings with a six-request cap and 50 results per page. The tool finishes the page it is processing. In Pune the 30-day search had 76 eligible postings. Rechecking the same results over 45 days added 28 without another provider call.

## What was verified

- Bengaluru went from intake to a resolved scope with no pause or answer receipt. Its JSON has an empty `run_notes.exchanges` list.
- Pune recorded a clarification request, accepted answer and second intake on the same run before the first fetch. The saved receipt matches the exchange and the pause ID derived from the run UUID and first clarification round. The worker removes completed checkpoints, so verification used the persisted run record and activity history.
- Each brief validated against the backend and frontend schemas. Recomputing the 19 facts in each private evidence index from retained postings, pay fields and validated extractions reproduced the reported counts, confidence levels, recommendations and outlook. Rendering the JSON reproduced the Markdown content apart from ordering within metadata maps.

Both samples disclose pay in a few adverts but have no comparable annual amounts. Neither supports a salary range. Unknown provider ranking at the target also limits the outlook. See [confidence rules](../backend/README.md#confidence-and-hiring-outlook).

These exports contain aggregate reports and run-local references. Individual listings, raw provider responses, private evidence indexes and checkpoints stay out of the repository. The original snippets are unavailable for independent re-extraction. A new live search uses current data and may yield different results.
