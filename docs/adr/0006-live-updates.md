# 6. Live updates only say what changed

**Status:** accepted

**Context.** Agents must see each other's work at once, with several API replicas running.

**Decision.** A ticket change sends a PostgreSQL NOTIFY in its own transaction. Each API process
holds one LISTEN connection and passes the notification to browsers as a server-sent event. It names
the changed ticket and carries no content. Browsers then fetch what they are showing through the
normal API.

**Consequences**
- Permissions are checked in one place, the normal API.
- Missed events do no harm: browsers fetch everything again when they reconnect.
- Each change causes several small requests. Load tests will show whether these need to be spread out.
- Only staff receive events about tickets. Events about notifications go to one person, and also reach customers.
