# ADR-0006: Live refresh by scoped conditional polling (SSE not built)

- **Date:** 2026-12-07
- **Status:** Accepted for Phase 0, based on the P0-03 measurement. Re-evaluate with live session and combat state (Phase 3) or if the measurement in P0-07's remote deployment misses the target.
- **Requirements / decisions:** 02-architecture "Concurrent clients" (3–5 s refresh target; SSE only if justified); 07-ux stale and offline states; 10-acceptance SEC-03/SEC-04; roadmap P0-03

## Decision

- **Polling.** Player clients poll `GET /api/v1/campaigns/{cid}/feed` every **3 s**. The feed returns the caller's complete authorized handout list with a strong `ETag`, a hash of exactly that response body. A request carrying a matching `If-None-Match` gets `304` with no body.
- **ETag scope.** The ETag is computed from the caller's own payload after the audience predicate (ADR-0005), so it cannot reveal hidden changes. The test shows Bob's ETag stays identical while the GM republishes a handout targeted to Alice and edits a source Bob can see.
- **Client states.**
  - "Last updated hh:mm:ss" after each successful poll.
  - On a network or server failure: "Connection lost — showing last known view. Retrying…", keeping the last view and retrying.
  - On `404` (revoked or never accessible): clear all campaign state held in memory and show "You no longer have access to this campaign." Polling then stops.
  - On `401` (signed out in another tab or session expired): clear the view and stop. The client signals `unauthenticated` app-wide and returns to the sign-in form.
- **No hidden-change signal for co-recipients.** The feed payload carries no publication revision, because audience-only changes bump it (ADR-0005).
- **No server push.** No SSE or WebSocket endpoint exists.

## Measurement (2026-12-07, local compose stack via the Vite dev proxy, Chrome 157)

| Metric | Result |
|---|---|
| Publish → visible in another player's browser (10 runs) | min 2337 ms, **median 2839 ms**, p95/max 3338 ms. Target ≤ 5000 ms: met |
| Feed poll, unchanged (`304`, 50 requests) | median 7 ms, p95 9 ms |
| Feed poll, full (`200`, 50 requests) | median 7 ms, p95 11 ms |

Expected latency with polling is about interval/2 plus round trip (≈ 1.5–3 s), and the observed values match.

**Server cost.** The MVP has 1 GM and a handful of players, about 2–3 requests/s at a 3 s interval for 6 clients. That is well within one API process. `304` saves bandwidth but not query cost, since the server still evaluates the authorized query to compute the ETag.

## Options considered

- **Server-Sent Events:**
  - **Gain:** latency would drop by about 1.5 s on average.
  - **Costs:**
    - a long-lived connection per client through the proxy
    - per-connection authorization re-checks on every event (revocation)
    - fan-out that must apply the same audience predicate per recipient
    - reconnect/resume semantics

  Polling already meets the target, so SSE is **not justified** now (02-architecture: "evaluate SSE only if justified").
- **WebSockets** were rejected: bidirectional transport is not needed, and they bring the same costs as SSE plus a framing protocol.
- **A per-campaign version counter for cheap 304s** was rejected. A global or campaign-level counter changes when the GM publishes to *someone else*, which would leak a hidden-update signal unless computed per audience. The payload hash is correct by construction.

## Consequences

- **Interval.** The 3 s interval is a client constant (`Handouts` `intervalMs`). Live-session state in Phase 3 may need a shorter interval or SSE; re-measure then, including through the HTTPS proxy (P0-07).
- **Rate limiting.** Polls are not rate-limited yet. P0-07 should add a generous per-session limit at the proxy or API.
- **Hidden tabs.** The client polls while the tab is open even if hidden. Pausing on `visibilitychange` is a cheap later optimisation.
