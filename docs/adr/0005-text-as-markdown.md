# 5. Store text as Markdown

**Status:** accepted

**Context.** Descriptions and comments need formatting. They will also pass through email, Jira
(which uses its own document format) and ServiceNow (plain text or HTML).

**Decision.** Store Markdown. The browser renders it, without allowing raw HTML. A rich text editor
can be added later as another way of writing the same Markdown.

**Consequences**
- No stored HTML, so no HTML to sanitise before showing it.
- Text stays readable in search, email and API responses.
- Connectors must translate to and from Markdown. Formatting it cannot express is lost.
