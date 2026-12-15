# Roadmap

| | Deliverable | State |
|---|---|---|
| M0 | Foundation: project structure, containers, CI | Built |
| M1 | Login, roles, projects, tickets, comments, attachments, agent inbox, live updates | Built |
| M2 | Workflows, custom fields, SLAs, service catalogue, customer portal, knowledge base, limiting staff to certain projects | Built |
| M3 | Email, notifications, mentions, automation rules, canned replies, outgoing webhooks | Built. Microsoft 365 and Google are not tested with real mailboxes yet |
| M4 | Connector SDK and two-way Jira Cloud sync | Built. Not tested with a real site yet |
| M5 | Two-way ServiceNow sync | Built. Not tested with a real instance yet |
| M6 | v1.0: complete Helm chart, Terraform for AWS, Azure and GCP, reports, load and security testing | Next |

Planned before v1 but not yet assigned to a milestone: API tokens, saved filters, a command
palette, a rich text editor, showing when a colleague is replying, filtering by custom fields, a
choice of language, and OpenTelemetry.

Later for connectors: Jira Data Center, edited and deleted comments, labels and fields with several values.

**After v1:** problem and change management, agile boards, asset management, chat and Git
integrations, and optional AI assistance.

**Not planned for v1:** hosting several organisations in one deployment, live chat, mobile apps.
