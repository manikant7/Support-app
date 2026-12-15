# 9. Features react to tickets through subscribers

**Status:** accepted

**Context.** Email, notifications, automation, webhooks and sync all react to the same events. The tickets module must
not know them, and no reaction may be lost or happen without its cause.

**Decision.** The ticket service announces each event inside its transaction. Subscribers write rows and queue jobs
in the same transaction (see ADR 2), and do everything else in those jobs. Each event says what caused it, and whether
it is only a copy of something old.

**Consequences**
- A change and its effects are saved together or not at all.
- A feature can be removed by deleting one import.
- Loops end at the origin: automation ignores itself, and a connection ignores what came through it.
- A slow or broken subscriber harms the request, so they must stay small.
- Every subscriber that tells people something must skip imports. `test_together.py` checks this for the existing ones.
