# 4. How two-way sync works

**Status:** accepted, built in M4 and M5

**Context.** Tickets will be edited both here and in Jira or ServiceNow. Webhooks can be lost,
repeated or out of order, and internal notes must never reach customers.

**Decision.** One engine owns the sync logic. Connectors only translate to and from each system.

- **Incoming:** verify the webhook, mark its ticket as due, reply at once, then fetch the ticket's current state
  from a job. The webhook itself is not stored, so duplicates become one job, and their order does not matter. Regular polling finds changes whose webhooks were lost.
- **Outgoing:** queue the job in the ticket's transaction (see ADR 2), with one lock per ticket.
- **Merging:** keep the last synced value of each field. If one side changed, copy it. If both
  did, apply that field's rule: local wins, remote wins, newest wins, or ask a person.
- **Loops and duplicates:** ignore values equal to the last synced one. New remote tickets carry
  our ID, so a create that timed out can be found before it is retried.
- **Privacy:** if a comment's visibility is unclear, treat it as internal.
- **Deletion:** never copied. The link is flagged for a person to review.

**Consequences.** A new connector needs no sync logic, and one set of tests covers them all. The
cost is an extra request per webhook and a stored copy of the last synced values.
