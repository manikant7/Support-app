# 7. One filter decides which projects people see

**Status:** accepted

**Context.** Some staff may only work in certain projects. Projects own tickets, files, settings,
catalogue entries and articles, and more will follow.

**Decision.** A member of staff has either all projects, including future ones, or a list of them. One
function, `in_visible_project`, turns that into a condition for a database query. Everything that
belongs to a project is read with it. Administrators always see everything.

**Consequences**
- A new feature is protected by using one function. Forgetting it is the risk, so tests include a
  limited agent and a limited manager.
- Access is checked for each request and takes effect at once. Open live streams keep their access for up to
  ten minutes, but only carry ticket keys.
- A role applies to all of someone's projects. Being a manager in one and an agent in another is
  not possible.
- People, teams, customer organisations and calendars are shared by all projects.
