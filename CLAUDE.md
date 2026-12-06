# Claude Code instructions — Loreforge

Read [AGENTS.md](AGENTS.md) first; it is the shared engineering instruction set.
Read [README.md](README.md), then the numbered specification documents in docs/01-product.md–docs/10-acceptance.md, plus any relevant ADRs. Follow the roadmap and its acceptance gates.

When beginning in an empty repository, start Phase 0; when beginning in an existing repository, inspect what is already implemented, reconcile progress with the specification, and continue the earliest unfinished approved slice. Do not scaffold over existing work.

For each iteration: state the bounded objective, validate assumptions, implement the smallest testable slice, run checks, update progress, and report actual evidence. Never allow a browser client, player, or AI output to bypass server-side authority. Do not silently expand the scope.
