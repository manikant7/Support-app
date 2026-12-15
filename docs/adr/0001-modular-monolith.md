# 1. One backend, divided into modules

**Status:** accepted

**Context.** People will fork this project and run it themselves, often with a small team. It
must still scale to hundreds of agents.

**Decision.** Build one backend image and run it as `api` or `worker`. Divide the code into
feature modules that use each other only through services. `import-linter` enforces the layers.

**Consequences.** There is one thing to build, deploy and debug, and a change can span modules in
one transaction. Both roles scale by adding replicas. Modules cannot be released separately.
