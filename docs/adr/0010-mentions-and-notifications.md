# 10. Mentions are links, and recipients are chosen by a job

**Status:** accepted

**Context.** Mentioning someone must stay fast with many users, must not reveal who exists, and must not let anyone
read what they otherwise could not.

**Decision.** A mention is a Markdown link with the person's ID. The server checks all mentions of a comment
with one query, and turns those that are not allowed into plain text. Suggestions come from the server, at most 8 at a time.
One job per transaction finds everyone to tell with a fixed number of queries.

**Consequences**
- The text stays readable without support-app, and no table of mentions is needed.
- A name in an old comment stays as it was when someone is renamed.
- Text that leaves for email, webhooks or other systems must have its mentions replaced by names.
- The browser never holds a list of all users.
- A notification arrives a moment after the comment, and respects access at that time.
