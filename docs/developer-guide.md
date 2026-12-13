# Developer guide

This guide is for people who change, extend, fork or operate support-app. It assumes that you know
Python or TypeScript and have used Docker. The [README](../README.md) is the short version, and the
[user guide](user-guide.md) explains the same features from the outside.

**Contents**

1. [Set up](#1-set-up)
2. [Daily work](#2-daily-work)
3. [Architecture](#3-architecture)
4. [Backend](#4-backend)
5. [Data model](#5-data-model)
6. [Rules that must hold](#6-rules-that-must-hold)
7. [How the main features work](#7-how-the-main-features-work)
8. [Frontend](#8-frontend)
9. [Using the API](#9-using-the-api)
10. [Testing](#10-testing)
11. [Walkthroughs](#11-walkthroughs): an endpoint, a table, a job, a ticket field, a page, a language
12. [Configuration](#12-configuration)
13. [Deploy and operate](#13-deploy-and-operate)
14. [Debugging](#14-debugging)
15. [Fork and contribute](#15-fork-and-contribute)

## 1. Set up

### What you need

| | For |
|---|---|
| Docker with Compose | Everything. All tools, including linters and tests, run in containers |
| Python 3.10 or later | `scripts/dev.py`, which has no dependencies. On Windows, use `py` if `python` is not found |
| [uv](https://docs.astral.sh/uv/), Node 24 and pnpm | Optional: completion and type checking in your editor |
| kind, kubectl and Helm | Only for testing the Helm chart |

Give Docker at least 4 GB of memory. The browser tests need a Chromium image of about 2 GB.

### First start

```
python scripts/dev.py up
```

This builds the development images, migrates the database, loads example data and follows the logs.
When the API logs "Application startup complete", open http://localhost:8080.

All example accounts have the password `demo-password`:

| Account | Role |
|---|---|
| `admin@example.com` | Administrator |
| `manager@example.com` | Manager |
| `agent@example.com`, `agent2@example.com` | Agents in all projects |
| `ops@example.com` | Agent limited to the project OPS |
| `lena@example.com`, `omar@example.com` | Customers of two different organisations |

| Address | What it is |
|---|---|
| http://localhost:8080 | Web app, served by Vite with hot reload |
| http://localhost:8000/api/docs | API reference, where you can try requests |
| http://localhost:8025 | Mailpit, which catches email. Nothing sends any yet |
| `localhost:5432` | PostgreSQL: user, password and database are all `supportapp` |

Changes to Python files restart the API and the worker. Changes to the frontend appear without reloading.
After changing dependencies, `pyproject.toml`, `package.json` or a Dockerfile, run `up` again.

### Editor support

```
uv sync --all-packages      # creates .venv with Python 3.14
pnpm install                # needs Node 24
```

Choose `.venv` as the interpreter. On Windows, the formatters need no extra settings: `.gitattributes` and
`.editorconfig` keep line endings as LF.

## 2. Daily work

| Command | What it does |
|---|---|
| `python scripts/dev.py up` | Runs the app with hot reload |
| `python scripts/dev.py check` | Everything CI checks except containers and browsers: Ruff, mypy, import rules, pytest, ESLint, TypeScript, Prettier, Vitest, and whether the API client is up to date |
| `python scripts/dev.py format` | Formats the code and applies safe lint fixes |
| `python scripts/dev.py generate` | Rebuilds the TypeScript client after a change to the API |
| `python scripts/dev.py e2e` | Browser tests in a separate stack with its own data. Takes a few minutes |
| `python scripts/dev.py smoke` | Checks that a running stack with example data works. `BASE_URL` chooses another one |

For single tools, define this shortcut. In PowerShell, use
`function dc { docker compose -f compose.yaml -f deploy/compose/dev.yaml @args }`.

```
alias dc='docker compose -f compose.yaml -f deploy/compose/dev.yaml'
```

| Task | Command |
|---|---|
| One test file | `dc run --rm --no-deps api pytest tests/test_sla.py` |
| One test | `dc run --rm --no-deps api pytest -k waiting_pauses` |
| Types only | `dc run --rm --no-deps api mypy` |
| Frontend tests only | `dc run --rm --no-deps web pnpm --filter @support-app/web test` |
| Migrate the development database | `dc run --rm migrate` |
| SQL prompt | `dc exec postgres psql -U supportapp` |
| Start again with fresh example data | `dc --profile demo down --volumes`, then `up` |

The tests need PostgreSQL. If the stack is not running, start it with `dc up --detach --wait postgres`.

## 3. Architecture

```
Browser ─► web (nginx, React) ─► api (FastAPI) ─► PostgreSQL ◄─► worker
                                       └──► object storage ◄──────┘
```

| Part | Technology | Notes |
|---|---|---|
| `web` | React 19, TypeScript, Vite, Tailwind, TanStack Router and Query | Static files. In production, nginx serves them and passes `/api` on, so browser and API share one origin |
| `api` | Python 3.14, FastAPI, Pydantic 2, SQLAlchemy 2 (async), psycopg 3 | Holds no state, so you can run any number |
| `worker` | The same image with another command, using Procrastinate | Takes jobs from PostgreSQL |
| Database | PostgreSQL 18 | Data, job queue, search and notifications between processes. There is no Redis or message broker |
| Files | obstore: S3, Azure Blob Storage, Google Cloud Storage | SeaweedFS in Compose |

The main choices are explained in [docs/adr](adr). In short: one backend that is divided into modules with
enforced borders, because microservices would make self-hosting harder without helping at this size.

### The repository

```
apps/api/src/supportapp/     backend
  core/                      configuration, database, jobs, events, storage, logging
  modules/<name>/            features
  main.py worker.py cli.py   the three ways to start it
  demo.py models.py          example data; imports all tables
apps/api/migrations/         Alembic
apps/api/tests/
apps/web/src/                frontend
apps/e2e/tests/              Playwright
packages/api-client/         TypeScript client, generated
deploy/compose/              additions to compose.yaml for development and browser tests
deploy/helm/                 chart and its test
scripts/dev.py               development tasks
docs/
```

Python packages form a uv workspace with one `uv.lock`, and TypeScript packages a pnpm workspace with one
`pnpm-lock.yaml`.

## 4. Backend

### Modules

```
system    catalog    kb          system status; service catalogue; knowledge base
            │
         tickets                 tickets, comments, files, history, timers, live events
            │
           sla                   business calendars, service level policies
            │
         projects                projects, workflow, types, custom fields, access to projects
            │
         identity                people, sessions, single sign-on, teams, customer organisations
            │
          core                   no knowledge of any feature
```

A module may import from those below it, never from those above or beside it. `lint-imports` fails
otherwise; the rules are at the end of `apps/api/pyproject.toml`. If a lower module must set off something in
a higher one, queue a job by its name: the `sla` module queues `tickets.recalculate_due_times`.

Each module has the files it needs out of these:

| File | Contains |
|---|---|
| `models.py` | Tables |
| `schemas.py` | Pydantic models for requests and responses |
| `router.py` | Endpoints. Thin: who may call it, then one or two calls to the service |
| `service.py` | What the feature does. Takes a session and returns table rows |
| `access.py` | What a user can see |
| `tasks.py` | Background jobs |

### The life of a request

1. `core/http.py` refuses writes that a browser sends from another site, and forbids caching.
2. `CurrentUser`, `Staff`, `Manager` or `Admin` in the endpoint's parameters looks up the session cookie and
   checks the role.
3. `SessionDep` opens a transaction. The endpoint and the checks share it.
4. The transaction is committed **before** the response is sent. An exception rolls it back.

So services never commit. They use `session.flush()` when they need an ID or want a constraint to be checked.
Everything in a request happens completely or not at all, including its jobs and live events.

### Database conventions

- All primary keys are UUID version 7, which sort by time. People see ticket keys such as `SUP-12`.
- Relationships use `lazy="raise"`. Load what you need with `joinedload` or `selectinload`. This turns
  accidental extra queries into errors.
- Enums are stored as text with `enum_column`, so adding a value needs no migration.
- Times are `timestamptz` and UTC. Ruff refuses `datetime.now()` without a time zone.
- Constraint names follow the naming convention in `core/db.py`.
- For errors from constraints, wrap the statement in `conflict_if_duplicate` or `conflict_if_in_use`, which
  answer 409.

### Two people at once

`Ticket` and `Article` have a `version`. Clients send the version they were editing, and get 409 if it is
no longer current. On the server, read the row with a lock first (`get_ticket(..., lock=True)`), then compare
and change it.

Project settings (workflow, types, fields, service levels) are replaced as a whole document. They have no
version: the last one to save wins.

### Jobs

Define a task in `tasks.py`, import that file in `worker.py`, and queue it in the transaction that makes it
necessary:

```python
await enqueue(session, send_something, ticket_id=str(ticket.id))
```

If the transaction fails, the job never existed. If it commits, the job cannot be lost, even if everything
crashes a moment later.

- **Tasks can run more than once**, because the job of a worker that dies is run again. Make them safe to repeat.
- Arguments must be JSON: pass IDs, not objects.
- Jobs with the same `lock` never run at the same time.
- `@job_app.periodic(cron="17 * * * *")` runs a task on a schedule, once for all workers together. Times are UTC.

### Live events

`core/events.publish` sends a PostgreSQL NOTIFY with the transaction. Each API process listens, and passes events
on to the browsers that are connected to `GET /api/v1/events`. An event only says `{"kind": "ticket", "key": "SUP-12"}`.
The browser then fetches the ticket through the normal API, so permissions are checked in one place.
See [ADR 6](adr/0006-live-updates.md).

## 5. Data model

| Module | Tables |
|---|---|
| identity | `user`, `customer_org`, `team`, `team_member`, `user_session`, `password_link`, `failed_login` |
| projects | `project`, `status`, `status_transition`, `ticket_type`, `custom_field`, `project_access` |
| sla | `business_calendar`, `sla_policy` |
| tickets | `ticket`, `ticket_comment`, `ticket_attachment`, `ticket_event` (history), `sla_timer` |
| catalog, kb | `catalog_item`; `kb_article`, `kb_revision` |
| system | `job_heartbeat`, which shows whether the worker is alive |
| Procrastinate | `procrastinate_*`, created by its own SQL in the first migration |

Worth knowing:

- **`ticket.status_category`** copies the category of its status, so that lists need no join. `_apply` in
  `tickets/service.py` keeps it right. Never set one without the other.
- **`ticket.custom_fields`** is JSONB, by field ID. Values of deleted fields stay there and are ignored.
- **`ticket.next_due_at`** is the earliest `due_at` of its timers, for sorting.
- **`ticket.customer_org_id`** is set from the requester on creation and then stays.
- **`ticket.search`** and the article's search column are computed by PostgreSQL.
- **`ticket_event`** is only ever added to. It stores names as they were, plus the IDs of things that can be
  renamed. Changes of custom fields have the field name `custom:<name>`.
- `priority` is stored as a number, so that the database can sort by it. The API uses names.

## 6. Rules that must hold

Breaking one of these is a security or data bug, even if all tests pass.

1. **Read tickets only through `tickets/access.py`**: `get_ticket`, `visible_tickets`, `visible_entries`. They apply
   project access and what customers may see.
2. **Read everything else that belongs to a project with `in_visible_project`** from `projects/access.py`.
   It is the only place that knows about limited staff. See [ADR 7](adr/0007-project-access.md).
3. **Not being allowed to see something looks like it not existing.** Answer 404, never 403.
4. **Customers never get internal notes, history, timers, impact, urgency or private fields.** `show_ticket` and
   `show_summary` leave them out. Return tickets only through these.
5. **Visibility has no default** in `CommentCreate`, so that a note is never published by omission.
6. **Every endpoint is listed in `tests/test_permissions.py`** with the roles that may call it. The test fails if one
   is missing.
7. **Text from users is Markdown, and never HTML.** Show it with the `Markdown` component, which does not interpret
   HTML or load images.
8. **No secrets in URLs, logs or events.**

## 7. How the main features work

### Signing in

Sessions are rows in the database. The cookie holds a random token, and the database only its hash. A session ends after
7 days without use or 30 days in total. Passwords use Argon2. Too many failures for an address, a network or both
together block further attempts for 15 minutes. Single sign-on is OpenID Connect with PKCE in `identity/oidc.py`.
See [single sign-on](single-sign-on.md).

### Project access

Administrators see everything. Other staff see everything if `user.all_projects` is true, and otherwise what is in
`project_access`. Customers see projects with `customer_visible`.

An open event stream keeps the access it started with, for at most 10 minutes. It only carries ticket keys.

### Workflow

Every status belongs to one of five fixed **categories**: new, open, waiting, resolved, closed. Code looks only at categories,
and people only at names. So anyone can rename and add statuses without breaking timers, views or the coming
connectors.

`choose_status` applies a project's transition rules to changes made by staff. A customer's reply moves a ticket to
the first open status without asking these rules, because it is not a decision by staff.

### Priority

If impact and urgency are both set, `_PRIORITIES` in `tickets/service.py` determines the priority. Setting
the priority directly is then refused with 422.

### Service levels

`sla/business_time.py` does the arithmetic. It walks through local days and converts to UTC only for differences,
which makes daylight saving time right. `tickets/timers.py` decides when timers run.

A running timer stores when it started (`running_since`), the working time used before that (`consumed_seconds`), and when
it will be due (`due_at`). So nothing has to be updated while time passes, and there is no job that looks for overdue tickets.
Its state is calculated when someone looks. See [ADR 8](adr/0008-service-level-timers.md).

After a calendar has changed, `tickets.recalculate_due_times` updates the running timers in batches. Working time that was
already counted stays as it is.

### Catalogue and requests

A catalogue item holds which fields to ask for, and the type, priority and team of new tickets. Both
`POST /catalog/{id}/requests` and `POST /tickets` end in `open_ticket`, the only function that creates tickets.

### Files

Uploads go through the API into object storage, and are read back through it, so access is checked every time. Downloads
are always sent as attachments, and only known image types keep their content type, so that an uploaded page can never run here. The limit is `SUPPORTAPP_MAX_ATTACHMENT_MB`.

### Search

Tickets: PostgreSQL full-text search over title and description, plus trigrams to find parts of words in titles, plus keys.
Articles: any word may match, ranked, with titles counting more. Both use the English configuration, which also works passably for
other languages but does not know their word forms. To change it, change the computed columns in a migration **and** the
configuration name in the queries, or the indexes are not used.

## 8. Frontend

```
src/api.ts            client, types, shared queries, error handling
src/router.tsx        all routes, who may open them, and their search parameters
src/live.ts           live updates
src/components/       parts without knowledge of a feature
src/features/<name>/  pages
src/i18n/en.json      all visible text
src/styles.css        colours
```

### Data

All data comes through TanStack Query. `unwrap(api.GET(...))` gives a promise of the data, or fails with an
`ApiError` that has the status. Queries that several pages need are in `api.ts`.

| Query key | Contains |
|---|---|
| `["me"]` | The signed-in user |
| `["tickets", filters]` | Lists of tickets |
| `["ticket", key, "detail" / "timeline"]` | One ticket |
| `["projects"]`, `["projects", key, …]` | Projects and their settings |
| `["articles", …]`, `["catalog"]`, `["calendars"]`, `["teams"]`, `["users", …]` | The rest |

A live event invalidates `["tickets"]` and `["ticket", key]`. Keep to these keys, and a new view of tickets is live
without more work. Customers have no live updates; their pages fetch every 30 seconds.

### Forms

Most forms are uncontrolled: read them with `FormData` on submit, and use state only for what changes while
typing. Show failures with `ErrorAlert`, whose `messages` give a status a meaning in this form.

The editors for project settings are different, because rows can be added and moved before saving. They use
`useRows`, `SettingsForm` and `useEditSession`. An editor starts with settings fetched after the page was
opened, ignores later refetches, and starts again after saving.

Details of a ticket save at once. Longer texts have an edit button and remember the version from when editing began, so that a
colleague's change is noticed.

### Text, colours, accessibility

- Put every visible word into `en.json`. Keys are typed, so a misspelt one is a type error.
- Use the semantic colours from `styles.css`, such as `text-muted` and `bg-surface`. They exist for light and dark, and have enough contrast.
- Use the fields in `components/ui.tsx`, which connect labels and hints. Give buttons that look alike different
  labels: "Edit Application support", not five times "Edit".
- `crypto.randomUUID` and the clipboard only work on secure pages. Many people run this on plain HTTP inside a network.
- The content security policy in `nginx.conf.template` allows no inline scripts and nothing from other hosts. The
  development server does not have it, but the browser tests do.

## 9. Using the API

http://localhost:8000/api/docs describes every endpoint. All of them start with `/api/v1`. Until version 1.0,
they can change without notice.

There are no API tokens yet, so programs sign in like people. Use an account of its own, with the role and projects it needs:

```
curl -c cookies.txt -H 'Content-Type: application/json' \
  -d '{"email":"agent@example.com","password":"demo-password"}' \
  http://localhost:8080/api/v1/auth/login

curl -b cookies.txt 'http://localhost:8080/api/v1/tickets?status=new&sort=due&limit=10'

curl -b cookies.txt -H 'Content-Type: application/json' \
  -d '{"project":"SUP","title":"Created by a script"}' \
  http://localhost:8080/api/v1/tickets
```

| Answer | Meaning |
|---|---|
| 401 | Not signed in |
| 403 | Your role may not do this, or the request came from another site |
| 404 | It does not exist, or you cannot see it |
| 409 | Someone else was faster, the name is taken, or it is still in use. `detail` says which |
| 413 | The file is too large |
| 422 | A value is not valid. `detail` says which |
| 429 | Too many failed sign-ins |

- **Pages:** pass `next_cursor` of one answer as `cursor` to get the next. Keep the filters the same.
- **Changes:** `PATCH` changes only what you send, and `null` empties a field. Tickets need the `version` you read.
- **Statuses, types and custom fields** are addressed by ID. `GET /projects/{key}/config` lists them.

In TypeScript, `packages/api-client` gives you all of this with types.

## 10. Testing

| Kind | Where | What for |
|---|---|---|
| Backend | `apps/api/tests` | Behaviour through the HTTP API, on real PostgreSQL. Most tests belong here |
| Frontend | `apps/web/src/**/*.test.tsx` | Logic in the browser, with a faked server |
| Browser | `apps/e2e/tests` | Main journeys of each role on the production images, with accessibility and phone layout |
| Chart | `deploy/helm/ci/test.sh` | Install and upgrade on a temporary Kubernetes cluster |

### Backend

`conftest.py` creates the database `supportapp_test`, runs all migrations, and empties the tables before each test. The `world` fixture
has a signed-in client for every kind of user and two projects, SUP (open to customers) and OPS:

```python
async def test_customers_cannot_assign(world: World) -> None:
    key = await world.ticket("customer")
    response = await world["customer"].patch(
        f"/api/v1/tickets/{key}", json={"version": 1, "assignee_id": world.ids["agent"]}
    )
    assert response.status_code == 403
```

`ops` and `ops_manager` are limited to OPS, `colleague` is in the same organisation as `customer`, `outsider` in
another, and `loner` in none. For a feature that shows data, test at least `outsider` and `ops`.

Warnings are errors. For tests about time, see the `clock` fixture in `test_sla.py`. `test_migrations.py` fails if models and migrations
differ.

### Browser

The tests share one database and run one after the other, so create what you change, and do not count rows
that other tests may add to. A test fails if the page logs an error. After a failure, see
`apps/e2e/results`: screenshots of every page, and a trace that you can open at https://trace.playwright.dev, which
reads it in your browser.

When adding a page, also add it to "pages are accessible and fit a phone".

## 11. Walkthroughs

### Add an endpoint

Example: read one team.

1. In `modules/identity/service.py`:

   ```python
   async def get_team(session: AsyncSession, team_id: UUID) -> Team:
       statement = select(Team).where(Team.id == team_id).options(selectinload(Team.members))
       team = await session.scalar(statement)
       if team is None:
           raise HTTPException(status.HTTP_404_NOT_FOUND, "no such team")
       return team
   ```

2. In `modules/identity/router.py`. The function name becomes the operation's name, and must be unique:

   ```python
   @router.get("/teams/{team_id}")
   async def get_team(team_id: UUID, _: Staff, session: SessionDep) -> TeamOut:
       return TeamOut.model_validate(await service.get_team(session, team_id))
   ```

3. In `tests/test_permissions.py`, add `"GET /api/v1/teams/{team_id}": STAFF`. Then write a test of what it does.
4. Run `python scripts/dev.py generate`, and commit the generated files.

### Add a table or column

1. Change `models.py`. For a new module, also import its models in `supportapp/models.py`.
2. Start the development stack, then create the migration:

   ```
   dc run --rm --user root api alembic revision --autogenerate -m "add team email"
   ```

3. **Read and edit the file.** Autogenerate does not see renames, which become a drop and an add. A new column that is
   `NOT NULL` needs a server default or a step that fills it. Run `python scripts/dev.py format`.
4. Apply it with `dc run --rm migrate`, and try it on a copy of real data if it changes any.

During an upgrade, old and new code run at the same time. A migration must therefore work with the previous release:
add first, and remove in a later release. Creating an index on a large table needs
`postgresql_concurrently=True` in an `autocommit_block`. Migration 0003 breaks this rule, because nothing had been released before it.

Downgrades are optional. Say so in `downgrade()` if data would be lost.

### Add a background job

1. Write the task in the module's `tasks.py`. Open your own transaction with `async with transaction() as session`.
2. A new `tasks.py` must be imported in `worker.py`.
3. Queue it with `enqueue`.
4. Test the function by calling it, and test that calling it twice does no harm.

Renaming a task breaks jobs that are queued during an upgrade. Keep the old name for one release.

### Add a field to tickets

Is it only for some projects? Then use a custom field, which needs no code. Otherwise:

1. Add the column and a migration.
2. `tickets/schemas.py`: add it to `TicketOut`, `TicketCreate` and `TicketUpdate`.
3. `tickets/service.py`: pass it to `open_ticket`, and handle it in `update_ticket`. The history follows by itself.
4. Decide whether customers see it. If not, leave it out in `show_ticket`. If they may set it, add it to `CUSTOMERS_MAY_SEND`.
5. Frontend: `TicketPage.tsx`, `NewTicketPage.tsx`, `en.json`, and `fieldLabels` in `Timeline.tsx`.

### Add a page

1. Write the component in `src/features/<name>/`. Set the `<title>`, use one `h1`, and wrap data in `Loaded`.
2. Add a route in `router.tsx`, with `beforeLoad: allow(...)` if it is not for everyone. Check search parameters in
   `validateSearch`, because people can type anything into the address.
3. Link to it from `AppShell.tsx`.
4. Add it to the accessibility test.

`allow` is only for convenience. The API decides what anyone can do.

### Add a language

1. Copy `i18n/en.json`, for example to `de.json`, and translate the values. Keep the names in `{{…}}`.
2. Load it in `i18n/index.ts` under `resources`, and choose `lng`. There is no language selection in the interface yet.
3. Set `lang` in `index.html`.

Dates and numbers follow the language by themselves. Names of statuses, types, fields and articles are data, so each organisation
writes them in its own language.

## 12. Configuration

The backend reads environment variables that start with `SUPPORTAPP_`. They are defined in `core/config.py`, and the process does not start if
one is wrong.

| Variable | Default | Meaning |
|---|---|---|
| `SUPPORTAPP_DATABASE_URL` | Required | `postgresql://user:password@host:5432/database`. Percent-encode special characters |
| `SUPPORTAPP_STORAGE_URL` | Required | `s3://bucket`, `gs://bucket` or `az://container` |
| `SUPPORTAPP_PUBLIC_URL` | `http://localhost:8080` | What people open. Used in links. With `https://`, cookies need secure connections |
| `SUPPORTAPP_MAX_ATTACHMENT_MB` | `25` | nginx allows 50 MB per request. To go higher, also change `client_max_body_size` |
| `SUPPORTAPP_OIDC_ISSUER` | Empty | Turns on [single sign-on](single-sign-on.md) |
| `SUPPORTAPP_OIDC_CLIENT_ID`, `SUPPORTAPP_OIDC_CLIENT_SECRET` | Empty | |
| `SUPPORTAPP_OIDC_NAME` | `single sign-on` | Text on the button |
| `SUPPORTAPP_OIDC_DEFAULT_ROLE` | `none` | `customer` or `agent` creates accounts for people without one |
| `SUPPORTAPP_OIDC_TRUST_EMAIL` | `false` | Read the warning in the single sign-on guide first |
| `SUPPORTAPP_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `SUPPORTAPP_LOG_FORMAT` | `json` | `console` is easier to read |
| `SUPPORTAPP_DB_POOL_SIZE` | `5` | Connections per process. Up to 10 more are opened under load |
| `SUPPORTAPP_WORKER_CONCURRENCY` | `10` | Jobs at the same time per worker |

Storage credentials use the cloud's own variables: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION`, `AWS_ENDPOINT`,
`GOOGLE_*` or `AZURE_*`. Workload identity needs none.

The web container reads `API_UPSTREAM`, the address of the API.

**Compose** reads `.env`, described in `.env.example`, and passes it on under shorter names. For a setting that is not there, add
a `compose.override.yaml`:

```yaml
services:
  api:
    environment:
      SUPPORTAPP_MAX_ATTACHMENT_MB: "40"
```

## 13. Deploy and operate

### Images

```
docker build -f apps/api/Dockerfile --target runtime -t REGISTRY/support-app-api:TAG .
docker build -f apps/web/Dockerfile --target runtime -t REGISTRY/support-app-web:TAG .
```

Build from the root of the repository. Both run without root privileges. None are published yet.

| Process | Command in the API image | How many |
|---|---|---|
| API | The default | Any number |
| Worker | `python -m supportapp.worker` | At least one |
| Migration | `alembic upgrade head` | Before each upgrade. Several at once do no harm |

### One server

Use `compose.yaml` with your own passwords in `.env`, and a proxy with TLS in front. Set `PUBLIC_URL` to its address. The
proxy must not buffer responses, must allow 30 seconds without data for live updates, and must allow request bodies of 50 MB.

### Kubernetes

See [Kubernetes](kubernetes.md). The chart has been tested on kind only. Guides for each cloud, autoscaling and network policies are
planned for version 1.0.

### Health

| Check | Says |
|---|---|
| `GET /healthz` on the API | The process is alive. For restarting |
| `GET /readyz` on the API | It can reach what it needs. For sending traffic |
| `python -m supportapp.worker --check` | The worker in this container is alive |
| `GET /api/v1/system/status` | Database, storage and worker, for administrators |

Logs go to the standard error stream, one JSON object per line.

### Administration commands

Run them in the API container: `docker compose exec api python -m supportapp.cli …`, or
`kubectl exec deployment/RELEASE-api -- python -m supportapp.cli …`.

| Command | What it does |
|---|---|
| `create-admin EMAIL [--name NAME]` | Creates an administrator and prints a password link. For an existing address, restores access and the role |
| `demo --password PASSWORD` | Adds example data, only if there are no users |

### Back up and upgrade

Back up the **database** and the **bucket**. The database refers to files in the bucket, so back up the database first.
Then every file it refers to is in the later copy of the bucket.

```
docker compose exec -T postgres pg_dump -U supportapp --format=custom supportapp > backup.dump
docker compose exec -T postgres pg_restore -U supportapp --dbname supportapp --clean --if-exists < backup.dump
```

In PowerShell 5.1, `>` damages binary output, so run these in Git Bash or Command Prompt. Stop `api` and `worker` before restoring. Afterwards, `docker compose up --wait` starts them again and waits until they are ready.

To upgrade: back up, get the new code, then run `docker compose up --build --wait`, or `helm upgrade` with new images. Migrations run first. There
is no way back to an older version except restoring the backup.

> **From M1 to M2** (migration 0003), the API of the old version stops working once the migration has run. On Kubernetes, expect errors until
> the new pods are ready.

### Scale

The API and the worker can be added to freely. Each API process holds up to 15 pooled connections and one for
notifications, so compare the total with `max_connections`. A connection pooler must be in session mode, because
transaction mode breaks LISTEN/NOTIFY.

Load tests with many users are planned for version 1.0. So far, lists and searches were measured with a million tickets and one user: almost all took under 200 ms.

## 14. Debugging

| Symptom | Look at |
|---|---|
| A page stays empty or shows an error | The browser's console and network tab, then `dc logs api` |
| "The server answered with 422" | `detail` in the response names the field |
| `'X.y' is not available due to lazy='raise'` | A relationship was not loaded. Add `joinedload` or `selectinload` to the query |
| `greenlet_spawn has not been called` | A column was read after it expired. Refresh the row, or read it before |
| A job does not run | `dc logs worker`. Is its `tasks.py` imported in `worker.py`? Then `SELECT id, task_name, status, attempts FROM procrastinate_jobs` |
| A job failed | It stays in that table with the status `failed`. The worker's log has the traceback |
| Live updates do not arrive | Is `/api/v1/events` open in the network tab? If so, a proxy is probably buffering |
| A due time looks wrong | Check the calendar's time zone, then `SELECT * FROM sla_timer WHERE ticket_id = …` |
| `check` says the client is stale | Run `python scripts/dev.py generate` |
| `port is already allocated` | Another program uses 8080, 8000, 8025 or 5432. `WEB_PORT` in `.env` changes the first |
| Sign-in works, but the next page asks again | `PUBLIC_URL` is `https://`, but you use `http://` |

To see all SQL statements, set `echo=True` in `get_engine` in `core/db.py` for a while.

To use a debugger, add `breakpoint()` to a test, and run that test without `-T`: `dc run --rm --no-deps api pytest -s -k NAME`.

## 15. Fork and contribute

The licence is Apache-2.0. You can change, host and sell it. Keep the licence and the notices, and say
which files you changed.

To keep taking over changes from this project, keep yours in places that rarely change here:

- A new backend module, with one line each in `main.py`, `models.py`, `worker.py` and the import rules
- Workflows, fields and the catalogue, which are data and need no code
- The name: `app.name` in `en.json`, `index.html`, and the title in `main.py`
- The colours: `styles.css`

Your own migrations will clash with ours, because both follow the same one. After merging, run `alembic merge heads`.

Connectors will be packages of their own, which are found when they are installed. The interface comes with Jira sync.
See [ADR 4](adr/0004-connector-sync.md) and the [roadmap](roadmap.md).

To contribute, read [CONTRIBUTING](../CONTRIBUTING.md). Before opening a pull request:

- [ ] `python scripts/dev.py check` passes, and `e2e` too if you changed what people see
- [ ] New behaviour has a test, including who may not use it
- [ ] Text is in `en.json`
- [ ] The user guide or this guide says what changed
- [ ] A significant technical choice has a short record in `docs/adr`
- [ ] Commits are signed off with `git commit -s`
