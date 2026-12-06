# 01 — Product requirements

## Vision

Loreforge is a GM-led campaign knowledge base, preparation assistant and live session companion for tabletop RPGs. Its core loop is **prepare → play → debrief → update canon → prepare again**. It supports human-led play and physical dice; it does not replace the GM.

## Actors and deployment

- **GM / workspace owner:** creates and manages worlds, timelines, campaigns and sessions; controls all campaign canon, secrets, AI configuration, publication and mechanical overrides. One owner is the MVP operating model.
- **Player:** an authenticated invited campaign member. Sees only GM-published information for that campaign and their assigned characters; can submit allowed player actions and content. Cannot enumerate other campaigns or GM materials.
- **Server/worker:** trusted execution environment, not a user role. Enforces permissions, persists state and executes jobs. AI is never an autonomous authority.

Many browser clients can be logged in and used concurrently against the same self-hosted server. A single account may use multiple browser sessions. Start with one GM workspace and multiple campaigns/players; preserve workspace ownership boundaries so additional workspaces or delegated GM roles can be added later. Players can belong to more than one campaign only through explicit memberships.

## Requirements

| ID | Requirement | MVP scope |
|---|---|---|
| PR-01 | GM workspace, reusable worlds, independent/shared timelines, campaigns, sessions | CRUD, scoped entity links, campaign isolation; advanced reuse policies later |
| PR-02 | Characters, locations, factions, quests, items, maps, notes and typed relationships; flexible fields and types | Core entity registry, validated custom fields, search, attachments, relations |
| PR-03 | Prepare flexible scenes with contextual AI | Drafts, alternatives, selective approval; planned scenes do not imply occurrence |
| PR-04 | Generate NPCs, locations, quests, encounters, items, portraits and maps | Structured text generation; image workflow with one configured provider capability or manual upload; selective regeneration |
| PR-05 | Run live sessions in web browsers | GM notebook, combat, dice, maps, reference, player-visible handouts and authorized player submissions |
| PR-06 | Debrief from Polish/English typed notes and mechanical logs | Evidence-linked extraction, ambiguity resolution, versioned review and commit; no audio or ink subsystem |
| PR-07 | Objective facts, subjective beliefs, secrets, rumours, history | Typed assertions, audience publication, auditable revisions. Active simulation after MVP |
| PR-08 | English UI; Polish and English AI input | Both languages in test corpus; no requirement to translate all stored content |
| PR-09 | Restricted player access across concurrent browser sessions | Invitation, membership and character assignment; campaign player view, explicit shared content, permitted actions and revocation |
| PR-10 | Durable server operation and recovery | Server persistence, optimistic concurrency, retry safety, jobs, backups, restore and reconnect |
| PR-11 | GM control over visibility and changes | Explicit preview/publish/unpublish, proposal review, audited secret-safe updates |

## Player workflow (MVP)

1. Accept an invitation, sign in, and open the permitted campaign.
2. View a published campaign summary, session information, handouts/map images, visible character information and own assigned character sheet.
3. During an active session, make a manual dice report or request a server dice roll, submit a player note or propose an own-character change. Submissions are attributable; unrelated players cannot inspect private submissions. The GM sees submitted content and decides whether it becomes canon. Player self-editing of canonical sheets is not enabled by default.
4. View the GM-published current session state and approved shared updates without having to reload the entire application.
5. Lose access after membership is revoked. Cached copies or screenshots already obtained cannot be remotely recalled.

The MVP does not require player-to-player chat, matchmaking, private personal journals, tactical token control, automatic fog of war, collaborative rich-text editing or player AI chat. The GM may manually publish a sanitized view of any session information. Player UI functionality must be intentionally scoped, not simply the GM UI with buttons hidden.

## Non-goals / deferred
- Dedicated tablet/smartphone UI, native applications, stylus/vector ink, offline play, synchronization packages, background write queues. Desktop browsers are the supported target; other browsers may work but are not a supported milestone.
- Full multiplayer VTT: physics, movement enforcement, dynamic lighting, voice/video, audio transcription, live collaborative cursors or tactical automation.
- Public registration, marketplace, billing, delegated GM administration, multi-tenant SaaS deployment.
- Autonomous world simulation, unrestricted AI tools, full rules engine, advanced maps and deep library inheritance (see later milestones).

## Release acceptance

Using a synthetic campaign, a GM creates world/timeline/campaign data, invites two players, assigns separate characters, prepares a session with draft and secret information, publishes selected handouts, and runs an online session across three simultaneous browsers. Players see only assigned/published content; the GM records notes and resolves submissions, dice and combat. Reconnect and server restart recover committed data. Debrief generates evidence-linked proposed changes, GM selects and commits them, and next-session preparation uses updated canon. Cross-campaign, secret and revoked access attempts fail; no duplicate changes on retried requests; a backup restores the campaign.

See [08-roadmap.md](08-roadmap.md) and [10-acceptance.md](10-acceptance.md) for gates and exact tests.
