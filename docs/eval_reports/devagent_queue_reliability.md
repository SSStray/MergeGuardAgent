# Review queue reliability

PostgreSQL 16.16 ran all eight Spring integration tests on a disposable cluster.
The database started with legacy status constraints and applied the review queue migration before startup.
The engine was mocked. Saved calls count avoided engine reviews, each of which could make multiple model calls.

| Scenario | Observed results |
|---|---|
| contention | completed = 20, double claims = 0, drafts = 20, workers = 4 |
| crash | duplicate drafts = 0, lost tasks = 0, replacement token = 2 |
| force push | drafts = 1, engine calls = 2, reviews avoided = 48, superseded = 49, webhooks = 50 |
| governance | author denials = 1, stale rejections = 1, writes = 0 |
| heartbeat | blocked ms = 1100, drafts = 1, lease ms = 750 |
| restart | memory dropped = 18, memory stuck = 2, persistent completed = 20, persistent dropped = 0, persistent stuck = 0 |
| skip locked | completed = 2, locked first row skipped = True |
| throttle | backoff ms = [60, 120], cap = 3, dead letter = 1, peak = 3, recovered = 11 |

The restart test interrupts two blocked executor threads with shutdownNow and counts discarded work.
The durable run abandons two claims and starts fresh pollers after lease expiry. The database stays online.
The push storm overlaps one blocked request with 49 newer heads. The rate test uses two 429s per recoverable job and a persistent 503.

Reproduce with `python platform-service/scripts/run_pg_reliability_eval.py`.
