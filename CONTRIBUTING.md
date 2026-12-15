# Contributing

## Set up

The [developer guide](docs/developer-guide.md) explains the architecture, the code and how to add
things. This page is the short version.

You need Docker with Compose, and Python 3.10 or later to run the task script. On Windows, use
`py` if `python` is not found.

```
python scripts/dev.py up         # run with hot reload at http://localhost:8080
python scripts/dev.py check      # linters, types and tests
python scripts/dev.py e2e        # browser tests, in a separate temporary stack
python scripts/dev.py format     # format code and apply safe lint fixes
python scripts/dev.py generate   # after changing the API: update the TypeScript client
```

The dev stack starts with the accounts listed in the [README](README.md). `sh deploy/helm/ci/test.sh`
tests the Helm chart; it also needs kind, kubectl and Helm.

For editor support, also install [uv](https://docs.astral.sh/uv/) and run
`uv sync --all-packages`, and install Node 24 and pnpm and run `pnpm install`.

## Conventions

**Backend**
- Features live in `apps/api/src/supportapp/modules/<name>` as `models.py`, `schemas.py`,
  `service.py`, `router.py` and `tasks.py`, as needed. `core` must not import from `modules`.
- Queue jobs with `core.jobs.enqueue`, inside the transaction that makes them necessary. Tasks
  can run more than once, so they must be safe to repeat.
- Every endpoint declares who may call it with `CurrentUser`, `Staff`, `Manager` or `Admin`. Read
  tickets only through `tickets.access`, and everything else in a project with
  `projects.access.in_visible_project`, so that nobody sees what they should not. Add new endpoints to `test_permissions.py`.
- Tests use a real PostgreSQL database, in `supportapp_test`.

**Frontend**
- Put all visible text in `apps/web/src/i18n/en.json`.
- Use the colour names in `styles.css` (`text-muted`, `bg-surface`), which work in both themes.

**Database changes.** Start the dev stack, then:

```
docker compose -f compose.yaml -f deploy/compose/dev.yaml run --rm --user root api alembic revision --autogenerate -m "add tickets"
```

Review the generated file. During an upgrade, old and new code run at the same time, so a
migration must work with the previous release.

## Pull requests

- Keep each one to a single change, with tests.
- Sign off every commit with `git commit -s`. This certifies the
  [Developer Certificate of Origin](https://developercertificate.org/).
- For a significant technical choice, add a short record to `docs/adr`.
- Follow the [code of conduct](CODE_OF_CONDUCT.md).
