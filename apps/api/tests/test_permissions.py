"""Which roles can call which endpoint. Every endpoint must be listed here.

Only the role check is tested here, so any answer except 401 and 403 counts as allowed.
"""

from itertools import product

import pytest
from httpx import AsyncClient

from conftest import World
from supportapp.main import app

NOBODY_ID = "00000000-0000-0000-0000-000000000000"
EVERYONE = {"anonymous", "customer", "agent", "manager", "admin"}
SIGNED_IN = EVERYONE - {"anonymous"}
STAFF = SIGNED_IN - {"customer"}
MANAGERS = {"manager", "admin"}
ADMINS = {"admin"}

ACCESS = {
    "GET /api/v1/auth/options": EVERYONE,
    "GET /api/v1/auth/me": SIGNED_IN,
    "POST /api/v1/auth/login": EVERYONE,
    "POST /api/v1/auth/logout": EVERYONE,
    "POST /api/v1/auth/password": SIGNED_IN,
    "POST /api/v1/auth/password-link": EVERYONE,
    "GET /api/v1/auth/oidc/login": EVERYONE,
    "GET /api/v1/auth/oidc/callback": EVERYONE,
    "GET /api/v1/users": STAFF,
    "POST /api/v1/users": STAFF,
    "PATCH /api/v1/users/{user_id}": ADMINS,
    "POST /api/v1/users/{user_id}/password-link": ADMINS,
    "GET /api/v1/customer-orgs": STAFF,
    "POST /api/v1/customer-orgs": STAFF,
    "PATCH /api/v1/customer-orgs/{org_id}": MANAGERS,
    "GET /api/v1/teams": STAFF,
    "POST /api/v1/teams": MANAGERS,
    "PATCH /api/v1/teams/{team_id}": MANAGERS,
    "GET /api/v1/projects": SIGNED_IN,
    "POST /api/v1/projects": MANAGERS,
    "PATCH /api/v1/projects/{key}": MANAGERS,
    "GET /api/v1/projects/{key}/config": STAFF,
    "GET /api/v1/projects/{key}/customer-fields": SIGNED_IN,
    "PUT /api/v1/projects/{key}/workflow": MANAGERS,
    "PUT /api/v1/projects/{key}/types": MANAGERS,
    "PUT /api/v1/projects/{key}/fields": MANAGERS,
    "GET /api/v1/projects/{key}/sla-policies": MANAGERS,
    "PUT /api/v1/projects/{key}/sla-policies": MANAGERS,
    "GET /api/v1/projects/{key}/catalog": MANAGERS,
    "POST /api/v1/projects/{key}/catalog": MANAGERS,
    "GET /api/v1/users/{user_id}/project-access": ADMINS,
    "PUT /api/v1/users/{user_id}/project-access": ADMINS,
    "GET /api/v1/calendars": MANAGERS,
    "POST /api/v1/calendars": MANAGERS,
    "PUT /api/v1/calendars/{calendar_id}": MANAGERS,
    "DELETE /api/v1/calendars/{calendar_id}": MANAGERS,
    "GET /api/v1/catalog": SIGNED_IN,
    "PUT /api/v1/catalog/{item_id}": MANAGERS,
    "DELETE /api/v1/catalog/{item_id}": MANAGERS,
    "POST /api/v1/catalog/{item_id}/requests": SIGNED_IN,
    "GET /api/v1/articles": SIGNED_IN,
    "POST /api/v1/articles": STAFF,
    "GET /api/v1/articles/{article_id}": SIGNED_IN,
    "PUT /api/v1/articles/{article_id}": STAFF,
    "GET /api/v1/articles/{article_id}/revisions": STAFF,
    "GET /api/v1/tickets": SIGNED_IN,
    "POST /api/v1/tickets": SIGNED_IN,
    "GET /api/v1/tickets/{key}": SIGNED_IN,
    "PATCH /api/v1/tickets/{key}": STAFF,
    "GET /api/v1/tickets/{key}/comments": SIGNED_IN,
    "POST /api/v1/tickets/{key}/comments": SIGNED_IN,
    "GET /api/v1/tickets/{key}/attachments": SIGNED_IN,
    "POST /api/v1/tickets/{key}/attachments": SIGNED_IN,
    "GET /api/v1/attachments/{attachment_id}/content": SIGNED_IN,
    "GET /api/v1/tickets/{key}/history": STAFF,
    "GET /api/v1/integrations/connectors": ADMINS,
    "GET /api/v1/integrations/connections": ADMINS,
    "POST /api/v1/integrations/connections": ADMINS,
    "GET /api/v1/integrations/connections/{connection_id}": ADMINS,
    "PATCH /api/v1/integrations/connections/{connection_id}": ADMINS,
    "DELETE /api/v1/integrations/connections/{connection_id}": ADMINS,
    "POST /api/v1/integrations/connections/{connection_id}/test": ADMINS,
    "GET /api/v1/integrations/connections/{connection_id}/scopes": ADMINS,
    "POST /api/v1/integrations/connections/{connection_id}/retry": ADMINS,
    "POST /api/v1/integrations/connections/{connection_id}/webhook": EVERYONE,
    "POST /api/v1/integrations/connections/{connection_id}/links": ADMINS,
    "GET /api/v1/integrations/connections/{connection_id}/people": ADMINS,
    "PUT /api/v1/integrations/people/{person_id}": ADMINS,
    "GET /api/v1/integrations/links/{link_id}": ADMINS,
    "PATCH /api/v1/integrations/links/{link_id}": ADMINS,
    "DELETE /api/v1/integrations/links/{link_id}": ADMINS,
    "GET /api/v1/integrations/links/{link_id}/mapping": ADMINS,
    "PUT /api/v1/integrations/links/{link_id}/mapping": ADMINS,
    "POST /api/v1/integrations/links/{link_id}/preview": ADMINS,
    "POST /api/v1/integrations/links/{link_id}/start": ADMINS,
    "GET /api/v1/integrations/log": ADMINS,
    "GET /api/v1/integrations/issues": ADMINS,
    "POST /api/v1/integrations/tickets/{external_link_id}/retry": ADMINS,
    "POST /api/v1/integrations/tickets/{external_link_id}/detach": ADMINS,
    "GET /api/v1/integrations/conflicts": ADMINS,
    "GET /api/v1/tickets/{key}/links": STAFF,
    "POST /api/v1/tickets/{key}/links/{external_link_id}/sync": STAFF,
    "POST /api/v1/tickets/{key}/conflicts/{conflict_id}": STAFF,
    "GET /api/v1/events": STAFF,
    "GET /api/v1/system/status": ADMINS,
}
BODIES: dict[str, dict[str, object]] = {
    # A wrong password would also answer 401, so this one is deliberately invalid.
    "POST /api/v1/auth/login": {},
    "POST /api/v1/auth/password": {"current_password": "x", "new_password": "long enough password"},
    "POST /api/v1/auth/password-link": {"token": "x", "new_password": "long enough password"},
    "POST /api/v1/users": {"email": "new@example.com", "name": "New", "role": "customer"},
    "POST /api/v1/customer-orgs": {"name": "New"},
    "PATCH /api/v1/customer-orgs/{org_id}": {"name": "New"},
    "POST /api/v1/teams": {"name": "New"},
    "POST /api/v1/projects": {"key": "NEW", "name": "New"},
    "POST /api/v1/tickets": {"project": "SUP", "title": "New"},
    "PATCH /api/v1/tickets/{key}": {"version": 1},
    "POST /api/v1/tickets/{key}/comments": {"body": "Hi", "visibility": "public"},
}


def test_every_endpoint_has_an_access_rule() -> None:
    endpoints = {
        f"{method.upper()} {path}"
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }
    assert endpoints == ACCESS.keys()


@pytest.mark.parametrize(("endpoint", "role"), list(product(ACCESS, sorted(EVERYONE))))
async def test_access(
    endpoint: str, role: str, world: World, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Otherwise the stream of events would never end.
    monkeypatch.setattr("supportapp.modules.tickets.router.MAX_STREAM_SECONDS", 0)
    key = await world.ticket()
    method, path = endpoint.split(" ")
    url = path.format(
        key="SUP" if "projects" in path else key,
        user_id=NOBODY_ID,
        org_id=NOBODY_ID,
        team_id=NOBODY_ID,
        attachment_id=NOBODY_ID,
        calendar_id=NOBODY_ID,
        item_id=NOBODY_ID,
        article_id=NOBODY_ID,
        connection_id=NOBODY_ID,
        link_id=NOBODY_ID,
        external_link_id=NOBODY_ID,
        conflict_id=NOBODY_ID,
        person_id=NOBODY_ID,
    )
    caller = client if role == "anonymous" else world[role]

    if endpoint == "POST /api/v1/tickets/{key}/attachments":
        response = await caller.post(
            url, files={"file": ("a.txt", b"hi")}, data={"visibility": "public"}
        )
    elif method == "GET":
        response = await caller.get(url)
    else:
        response = await caller.request(method, url, json=BODIES.get(endpoint, {}))

    if role in ACCESS[endpoint]:
        assert response.status_code not in (401, 403), response.text
        assert response.status_code < 500
    else:
        assert response.status_code == (401 if role == "anonymous" else 403)
