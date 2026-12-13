# support-app

An open source service desk for software maintenance teams. It aims to combine flexible
workflows, dependable service levels and a fast, friendly interface, and to work alongside
Jira and ServiceNow through two-way sync. You run it yourself, in containers, on any cloud.

> **Status: early development.** The service desk itself works: tickets with live updates, workflows
> and fields for each project, service levels on working time, a customer portal with a catalogue, and
> a knowledge base. Email and the Jira and ServiceNow connectors do not exist yet. See the
> [roadmap](docs/roadmap.md).

- **[User guide](docs/user-guide.md)** for customers, agents, managers and administrators
- **[Developer guide](docs/developer-guide.md)** for changing, extending and operating it

## Run it

You need Docker with Compose. From the repository root:

```
docker compose --profile demo up --build --wait
```

This includes example data. Open http://localhost:8080 and sign in with the password `demo-password`:

| Account | What you see |
|---|---|
| `lena@example.com` | The customer portal |
| `agent@example.com` | Tickets. For live updates, open the same one as `agent2@example.com` in a private window |
| `ops@example.com` | An agent who is limited to one project |
| `manager@example.com` | Also the settings of projects |
| `admin@example.com` | Everything |

| Address | What it is |
|---|---|
| http://localhost:8080 | Web app. **Administration → System status** shows the state of each component |
| http://localhost:8000/api/docs | API reference |
| http://localhost:8025 | Outgoing email, caught for inspection |

To change ports or passwords, copy `.env.example` to `.env`. Stop with `docker compose down`,
which keeps your data. Adding `--volumes` deletes it.

### Start without example data

Anyone can sign in to the example accounts, so use an empty database for real work. Set your own
passwords in `.env`, then:

```
docker compose up --build --wait
docker compose exec api python -m supportapp.cli create-admin you@example.com
```

The second command prints a link for choosing your password. Then add a project and your
colleagues under **Administration**. If you started with example data, delete it first with
`docker compose --profile demo down --volumes`.

- [Single sign-on](docs/single-sign-on.md) with Microsoft Entra ID, Google, Okta, Keycloak and others
- [Kubernetes](docs/kubernetes.md) with the Helm chart

## How it fits together

```
Browser ─► web (nginx, React) ─► api (FastAPI) ─► PostgreSQL ◄─► worker
                                       └──► object storage ◄──────┘
```

`api` and `worker` are the same image in two roles, so each can be scaled separately.
PostgreSQL holds both the data and the job queue. Files go to S3, Azure Blob Storage or Google
Cloud Storage; Compose includes SeaweedFS for local use.

| Path | Contents |
|---|---|
| `apps/api` | Backend and worker (Python) |
| `apps/web` | Frontend (TypeScript) |
| `apps/e2e` | Browser tests |
| `packages/api-client` | TypeScript client, generated from the API |
| `deploy` | Compose files and Helm chart |
| `docs/adr` | Why the main technical choices were made |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities as described in
[SECURITY.md](SECURITY.md).

## Licence

[Apache-2.0](LICENSE)
