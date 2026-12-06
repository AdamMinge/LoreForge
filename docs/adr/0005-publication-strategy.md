# ADR-0005: Publication strategy: explicit snapshots, one audience predicate, protected assets

- **Date:** 2026-12-07
- **Status:** Accepted for Phase 0 (validated by P0-03 tests). To be frozen at the Phase 0 exit gate; the Phase 1 entity registry replaces the `lore_entry` spike source.
- **Requirements / decisions:** WEB-005, WEB-008; 03-domain "Knowledge and visibility" and "Authority matrix"; 04-ai (player search is a distinct projection); 07-ux "Publishing and editing"; 10-acceptance SEC-03, SEC-04, SEC-05, SEC-08; roadmap P0-03

## Context

Players may see only what the GM explicitly published to them. The spec requires:
- previewable snapshots with selected safe fields
- audiences of all players or selected members
- private edits that never leak
- explicit republish and unpublish
- protected images
- player search and relationships that reveal nothing hidden

The same must hold for every read path: fields, assets, search, relationships, errors and refresh.

## Decision

1. **Snapshots, not live projections of source rows.** `publication` stores a JSONB snapshot of **allowlisted** fields copied at publish time:
   - `title` is always included.
   - `summary` and `body` are opt-in.
   - `gm_secret` is not in the allowlist at all, so a request that names it fails validation with 422.

   `search_text` and its generated `tsvector` are derived from the snapshot only. Source edits bump the source `revision` and never touch a snapshot. The GM view reports `stale = source.revision > publication.source_revision`, and the GM republishes deliberately. Republish takes the current source plus newly chosen fields and audience and creates a new publication revision.
2. **Preview equals the stored projection, and publishing confirms the preview.**
   - `POST …/publications/preview` runs the same snapshot and content functions as publish and persists nothing. It returns `{source_revision, player_view}`, and a test asserts the preview equals the stored `player_view`.
   - Publish and republish must send that `expected_source_revision`. If the source changed after the preview (for example, another tab saved new text), the request fails with 409 `source_changed`, so unseen text is never published (07-ux steps 2–3).
   - The web client enables Publish/Republish only after a preview, and Republish goes through the same form, prefilled, which also lets the GM adjust the audience.
3. **Audience.** `audience` is `all_players` or `selected`; `publication_audience(publication_id, membership_id, campaign_id)` holds targets.
   - **Scope:** composite foreign keys keep the publication, the membership and the asset in one campaign.
   - **Validation:** a targeted audience must consist of 1–100 **active** members of the same campaign (422 `invalid_audience` otherwise).
   - **Revocation:** revoking a membership deletes its audience rows, bumps the affected publications' revisions and audits the change. Reinstatement does not restore them, consistent with character assignments.
4. **One SQL predicate for every player read.** `publication.reads._visible_to(access, …)` requires:
   - the campaign in the path
   - `status = 'published'`
   - either `audience = 'all_players'` or an audience row for **the caller's current active membership**

   The predicate is applied in the `WHERE` clause before ordering, limits, full-text matching and hashing, so hidden rows cannot influence results, counts or ETags. The GM sees every published item through the same paths.

   **The player DTO has no revision.** The publication revision also counts audience changes, which are GM-private: a co-recipient would otherwise see a handout "change" when someone else is added or revoked. `published_at` changes only on publish and republish.
5. **Separate player routes.**
   - GM management lives under `/campaigns/{cid}/publications` and `/lore` (`MANAGE_*` actions, GM-only).
   - Players read `/campaigns/{cid}/feed`, `/handouts/{pid}`, `/handouts/search?q=`, `/handouts/{pid}/related` and `/handouts/{pid}/asset`.
   - The player handlers can only build `HandoutView` / `RelatedHandoutView` from snapshots, and no player handler loads a lore row into a response.
   - Hidden, unpublished, foreign-campaign, source-ID and nonexistent IDs all return the same 404.
6. **Relationships.** A player sees a relation only if it is `player_visible` **and** the other end has a publication visible to that player. Links carry the other end's **publication ID** and snapshot title, never source IDs or GM labels of hidden relations.

   *Known spike limitation:* relation **labels** are read live, not from a snapshot, so marking a relation `player_visible` takes effect without a preview step, and there is no edit or delete route yet. Phase 1 must snapshot relation labels at publish time and add an audited visibility toggle.
7. **Assets.**
   - **Upload:** GM-only, as a raw request body. Authorization is checked **before** the body is read, and the request's database connection is released while the body streams, so players cannot tie up connections. The size is capped while streaming (10 MiB default, 413 `asset_too_large`). All database sessions set `idle_in_transaction_session_timeout=30s`. Body-read timeouts at the proxy are P0-07.
   - **Sniffing:** Pillow sniffs the format; only PNG, JPEG and WebP are accepted, and the client's `Content-Type` is ignored.
   - **Pixel limit:** checked from the header before decoding (40 MP default; decompression bombs get 422 `invalid_image`).
   - **Re-encode:** the EXIF orientation is applied first, then pixels are copied into a **new** image and re-encoded, so EXIF/GPS, text chunks, comments and profiles cannot survive. A mutation check showed that re-encoding the `convert()` result directly would keep metadata.
   - **Storage:** files are written atomically under `LOREFORGE_ASSET_DIR` (0600 files in 0700 directories) and named by UUIDs only. The API mounts no static routes.
   - **Player access:** only through a handout visible to them, with:
     - `Content-Type` from server-side sniffing
     - `X-Content-Type-Options: nosniff`, which is now on every response
     - `Content-Disposition: inline`
     - `Cache-Control: no-store`
     - `Content-Security-Policy: default-src 'none'; sandbox`
     - `Cross-Origin-Resource-Policy: same-origin`

   GM-only images (map originals) stay reachable only through GM routes. A player-safe derivative is a separate asset. The client adds `?v=<published_at>` to the image URL so a republished image is never shown from cache.
8. **Audit and concurrency.**
   - **Audit:** publish, republish, audience change, unpublish, lore and asset writes are audited with structure only (revision, status, audience, field names), never titles or text.
   - **Expected revisions:** GM writes take `expected_revision` (409 `revision_conflict`).
   - **Lock order:** memberships (shared, during audience validation) before publication rows, matching revocation, so the two cannot deadlock. Revocation locks publications in ID order, so concurrent revocations cannot deadlock either.

## Options considered

- **Live projection of the source row with a field mask** was rejected. Source edits would publish immediately, which violates 03-domain ("snapshot updates require GM republishing"), and every new source field would be one mask bug away from a leak.
- **A separate search index per player** was rejected for Phase 0. Filtering first, then matching with PostgreSQL FTS over snapshot text, is enough at MVP scale and cannot index secrets.
- **Multipart upload** was not needed: a raw body avoids an extra parser dependency and its edge cases.
- **Serving assets via static files or signed URLs** was rejected. Every fetch re-checks visibility on the server, and revocation and unpublish take effect immediately.

## Consequences / follow-ups

- **Unpublish keeps the snapshot (GM-only).** It removes the publication from every player read path, and the GM still sees what was last published. Deletion of sources or publications and dependency handling are Phase 1 (03-domain).
- **Full-text search uses the `simple` configuration.** It is language-agnostic, has no stemming, and works for mixed Polish/English text. Language-aware search is a later decision.
- **The `lore_entry` and `lore_relation` tables are spike stand-ins.** The Phase 1 entity registry must feed the same snapshot mechanism.
- **Player-initiated writes still do not exist.** The `FOR SHARE` membership-lock rule (ADR-0004) is therefore still to be exercised (P0-04).

## Validation

See [evidence/P0-03.md](../progress/evidence/P0-03.md):
- `tests/test_publication_gm.py` (22)
- `tests/test_publication_player.py` (21, including a sweep over every player read path, assets included, × 4 actors × 7 IDs)
- `tests/test_assets.py` (20)
- `tests/test_schema.py` scope tests
- the Playwright journey `e2e/tests/p0-03-publication.spec.ts`
