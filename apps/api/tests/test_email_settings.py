"""Settings of mailboxes, connections to their servers, and password links by email."""

import asyncio
import json
import re
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from httpx import AsyncClient
from sqlalchemy import func, select, text, update

from conftest import World
from mail_servers import PASSWORD, FakeImap, FakeSmtp
from supportapp.core.config import get_settings
from supportapp.core.db import transaction
from supportapp.core.jobs import job_app
from supportapp.modules.email import oauth, outbox, tasks
from supportapp.modules.email.models import Mailbox, OutgoingEmail
from supportapp.modules.email.passwords import MAX_PER_EMAIL, answer_request
from supportapp.modules.identity.models import PasswordLink, User

URL = "/api/v1/email/mailboxes"
SEND_ONLY: dict[str, object] = {
    "address": "Support@Example.com",
    "name": "Support",
    "smtp_host": "127.0.0.1",
    "smtp_port": 25,
    "smtp_tls": "none",
}
BOTH: dict[str, object] = SEND_ONLY | {
    "project": "SUP",
    "imap_host": "127.0.0.1",
    "imap_tls": "none",
    "sign_in": "password",
    "secret": PASSWORD,
}


async def add(world: World, settings: dict[str, object]) -> dict[str, Any]:
    response = await world["admin"].post(URL, json=settings)
    assert response.status_code == 201, response.text
    mailbox: dict[str, Any] = response.json()
    return mailbox


async def check(world: World, settings: dict[str, object]) -> tuple[str | None, str | None]:
    """The errors of SMTP and IMAP."""
    mailbox = await add(world, settings | {"address": f"a{len(await rows())}@example.com"})
    response = await world["admin"].post(f"{URL}/{mailbox['id']}/check")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["sending_checked_at"]
    return result["sending_error"], result["receiving_error"]


async def rows() -> list[Mailbox]:
    async with transaction() as session:
        return list(await session.scalars(select(Mailbox)))


# Settings


async def test_secrets_are_encrypted_and_never_shown(world: World) -> None:
    mailbox = await add(world, BOTH)
    assert (mailbox["address"], mailbox["has_secret"]) == ("support@example.com", True)
    assert "secret" not in mailbox
    [row] = await rows()
    assert row.secret and PASSWORD not in row.secret
    assert PASSWORD not in (await world["admin"].get(URL)).text


async def test_a_stored_secret_only_goes_where_it_was_meant_for(world: World) -> None:
    mailbox = await add(world, BOTH)
    url = f"{URL}/{mailbox['id']}"
    same = BOTH | {"secret": None, "name": "Other name", "staff_can_reply": True}
    response = await world["admin"].put(url, json=same)
    assert (response.status_code, response.json()["has_secret"]) == (200, True)
    for change in (
        {"smtp_host": "evil.example"},
        {"imap_host": "evil.example"},
        {"smtp_port": 26},
        {"smtp_tls": "tls"},
        {"sign_in": "microsoft", "tenant_id": "t", "client_id": "c"},
    ):
        assert (await world["admin"].put(url, json=same | change)).status_code == 422, change
    moved = BOTH | {"smtp_host": "new.example"}
    assert (await world["admin"].put(url, json=moved)).status_code == 200

    none = SEND_ONLY | {"secret": PASSWORD}
    assert (await world["admin"].put(url, json=none)).json()["has_secret"] is False


async def test_settings_that_cannot_work_are_refused(world: World) -> None:
    for change in (
        {"project": None},
        {"project": "NOPE"},
        {"sign_in": "none"},
        {"secret": None},
        {"secret": ""},
        {"sign_in": "microsoft"},
        {"sign_in": "google"},
        {"sign_in": "google", "secret": '["client_email"]'},
        {"smtp_host": ""},
        {"smtp_host": "a b"},
        {"smtp_host": "http://mail"},
        {"smtp_port": 0},
        {"tenant_id": "../evil"},
        {"name": "Support\nBcc: x"},
        {"username": "a\r\nb"},
        {"secret": "a\r\nb"},
    ):
        response = await world["admin"].post(URL, json=BOTH | change)
        assert response.status_code in (404, 422), change
    assert await rows() == []
    await add(world, BOTH)
    assert (await world["admin"].post(URL, json=BOTH)).status_code == 409, "same address"


async def test_without_a_key_no_password_can_be_stored(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = await add(world, BOTH)
    key = type(get_settings().secret_key)
    monkeypatch.setattr(get_settings(), "secret_key", key(""))
    other = BOTH | {"address": "other@example.com"}
    assert (await world["admin"].post(URL, json=other)).status_code == 409
    monkeypatch.setattr(get_settings(), "secret_key", key("another key that is long enough for it"))
    response = await world["admin"].post(f"{URL}/{mailbox['id']}/check")
    assert "SUPPORTAPP_SECRET_KEY has changed" in response.json()["sending_error"]


async def test_there_is_one_default(world: World) -> None:
    async def defaults() -> list[str]:
        return [row.address for row in await rows() if row.is_default]

    one = await add(world, SEND_ONLY | {"address": "one@example.com"})
    assert one["is_default"], "there is no other"
    await add(world, SEND_ONLY | {"address": "two@example.com"})
    assert await defaults() == ["one@example.com"]
    await add(world, SEND_ONLY | {"address": "three@example.com", "is_default": True})
    assert await defaults() == ["three@example.com"]

    responses = await asyncio.gather(
        *(
            world["admin"].post(
                URL, json=SEND_ONLY | {"address": f"n{n}@example.com", "is_default": True}
            )
            for n in range(5)
        ),
        world["admin"].put(
            f"{URL}/{one['id']}",
            json=SEND_ONLY | {"address": "one@example.com", "is_default": True},
        ),
    )
    assert {response.status_code for response in responses} == {201, 200}
    assert len(await defaults()) == 1
    for row in await rows():
        assert (await world["admin"].delete(f"{URL}/{row.id}")).status_code == 204
    assert (await world["admin"].delete(f"{URL}/{one['id']}")).status_code == 404


async def test_receiving_starts_anew_for_another_folder(world: World) -> None:
    mailbox = await add(world, BOTH)
    async with transaction() as session:
        long_ago = datetime.now(UTC) - timedelta(days=9)
        await session.execute(
            update(Mailbox).values(uid_validity=5, last_uid=99, receive_since=long_ago)
        )
    url = f"{URL}/{mailbox['id']}"
    await world["admin"].put(url, json=BOTH | {"name": "Other"})
    [row] = await rows()
    assert (row.uid_validity, row.last_uid, row.receive_since) == (5, 99, long_ago)
    await world["admin"].put(url, json=BOTH | {"imap_folder": "Support"})
    [row] = await rows()
    assert (row.uid_validity, row.last_uid) == (None, 0)
    assert row.receive_since > datetime.now(UTC) - timedelta(minutes=10)


# Connections


def certificate(name: str, folder: Path) -> tuple[ssl.SSLContext, Path]:
    """A server's certificate that only those who are given it trust."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    signed = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = folder / f"{name}.pem", folder / f"{name}.key"
    cert_file.write_bytes(signed.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    return context, cert_file


@pytest.mark.parametrize("mode", ["tls", "starttls"])
async def test_encryption_checks_the_certificate(
    mode: str, world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, cert_file = certificate("localhost", tmp_path)
    smtp, imap = FakeSmtp(password=PASSWORD, tls=context), FakeImap(tls=context)
    implicit = mode == "tls"
    async with smtp.running(implicit_tls=implicit), imap.running(implicit_tls=implicit):
        settings = BOTH | {
            "smtp_host": "localhost", "smtp_port": smtp.port, "smtp_tls": mode,
            "imap_host": "localhost", "imap_port": imap.port, "imap_tls": mode,
        }  # fmt: skip
        for error in await check(world, settings):
            assert error and "certificate of localhost" in error

        monkeypatch.setenv("SSL_CERT_FILE", str(cert_file))
        assert await check(world, settings) == (None, None)
        # The same server under a name that the certificate does not have.
        other = settings | {"smtp_host": "127.0.0.1", "imap_host": "127.0.0.1"}
        for error in await check(world, other):
            assert error and "certificate of 127.0.0.1" in error


async def test_encryption_is_never_left_out(world: World) -> None:
    smtp, imap = FakeSmtp(password=PASSWORD), FakeImap()
    async with smtp.running(), imap.running():
        sending, _ = await check(world, BOTH | {"smtp_port": smtp.port, "smtp_tls": "starttls"})
        assert sending and "STARTTLS" in sending
        sending, receiving = await check(
            world,
            BOTH | {"smtp_port": smtp.port, "smtp_tls": "tls", "imap_port": imap.port,
                    "imap_tls": "tls"},
        )  # fmt: skip
        assert sending and "right port" in sending
        assert receiving and "right port" in receiving


async def test_errors_are_useful_and_hold_no_secrets(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    smtp, imap = FakeSmtp(password="other"), FakeImap(password="other")  # noqa: S106
    async with smtp.running(), imap.running():
        ports = {"smtp_port": smtp.port, "imap_port": imap.port}
        sending, receiving = await check(world, BOTH | ports)
        assert sending and "refused the sign-in: 535 5.7.8 wrong password ***" in sending
        assert receiving and "AUTHENTICATE failed" in receiving

        smtp.password = imap.password = PASSWORD
        assert await check(world, BOTH | ports) == (None, None)
        imap.plain = False  # An old server, which only has LOGIN.
        assert await check(world, BOTH | ports) == (None, None)
        assert smtp.sent == []
        smtp.answers["MAIL"] = "550 5.7.60 you cannot send as this address"
        sending, receiving = await check(world, BOTH | ports | {"imap_folder": "Nope"})
        assert sending and "cannot send as" in sending
        assert receiving and "folder Nope cannot be opened" in receiving

    closed = BOTH | ports
    sending, receiving = await check(world, closed)
    assert sending and "no connection to 127.0.0.1" in sending
    assert receiving and "no connection to 127.0.0.1" in receiving
    sending, _ = await check(world, closed | {"smtp_host": "does-not-exist.invalid"})
    assert sending == "does-not-exist.invalid cannot be found"
    sending, receiving = await check(
        world, closed | {"smtp_host": "169.254.169.254", "imap_host": "::ffff:169.254.169.254"}
    )
    assert sending == "169.254.169.254 is not an allowed address"
    assert receiving and receiving.endswith("is not an allowed address")
    monkeypatch.setattr(get_settings(), "allow_private_addresses", False)
    sending, receiving = await check(world, closed)
    assert sending == receiving == "127.0.0.1 is not an allowed address"


async def test_a_server_that_says_nothing_is_given_up(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("supportapp.modules.email.service.CHECK_TIMEOUT_SECONDS", 0.2)
    done = asyncio.Event()

    async def silent(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await done.wait()
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    errors = await check(world, BOTH | {"smtp_port": port, "imap_port": port})
    done.set()
    server.close()
    assert errors == (f"127.0.0.1:{port} did not answer in time",) * 2


# Access tokens


@pytest.fixture
def tokens(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Requests to the token endpoints, which give "good-token"."""
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        form = parse_qs(request.content.decode())
        if form.get("client_secret") == ["expired"]:
            error = {"error": "invalid_client", "error_description": "AADSTS7000222: expired"}
            return httpx.Response(401, json=error)
        return httpx.Response(200, json={"access_token": "good-token", "expires_in": 3599})

    monkeypatch.setattr(
        oauth, "outbound_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer))
    )
    oauth.forget_tokens()
    return requests


async def test_microsoft(world: World, tokens: list[httpx.Request]) -> None:
    smtp, imap = FakeSmtp(token="good-token"), FakeImap(token="good-token")  # noqa: S106
    async with smtp.running(), imap.running():
        settings = BOTH | {
            "smtp_port": smtp.port, "imap_port": imap.port, "sign_in": "microsoft",
            "tenant_id": "contoso.example", "client_id": "app", "secret": "client-secret",
            "is_default": True,
        }  # fmt: skip
        assert await check(world, settings) == (None, None)
        assert str(tokens[0].url) == (
            "https://login.microsoftonline.com/contoso.example/oauth2/v2.0/token"
        )
        assert parse_qs(tokens[0].content.decode()) == {
            "grant_type": ["client_credentials"],
            "client_id": ["app"],
            "client_secret": ["client-secret"],
            "scope": ["https://outlook.office365.com/.default"],
        }
        assert len(tokens) == 2, "a check does not rely on old tokens"
        await world.ticket()
        await world.ticket()
        async with transaction() as session:
            ids = list(await session.scalars(select(OutgoingEmail.id)))
        for message_id in ids:
            await outbox.send_queued(message_id)
        assert (len(smtp.sent), len(tokens)) == (2, 2), "but sending does"

        smtp.token = imap.token = "new"  # noqa: S105
        sending, receiving = await check(world, settings)
        assert sending and "refused the sign-in" in sending
        assert "good-token" not in sending
        assert receiving and "AUTHENTICATE failed" in receiving
    sending, _ = await check(world, settings | {"secret": "expired"})
    assert sending == "login.microsoftonline.com gave no access token: AADSTS7000222: expired"


async def test_google(world: World, tokens: list[httpx.Request]) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    account = {
        "type": "service_account", "client_email": "mail@project.iam.gserviceaccount.com",
        "private_key": pem, "token_uri": "https://evil.example/token",
    }  # fmt: skip
    smtp, imap = FakeSmtp(token="good-token"), FakeImap(token="good-token")  # noqa: S106
    async with smtp.running(), imap.running():
        settings = BOTH | {
            "smtp_port": smtp.port, "imap_port": imap.port, "sign_in": "google",
            "username": "support@example.com", "secret": json.dumps(account, indent=2),
        }  # fmt: skip
        assert await check(world, settings) == (None, None)
    assert str(tokens[0].url) == "https://oauth2.googleapis.com/token"
    form = parse_qs(tokens[0].content.decode())
    assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
    claims = jwt.decode(
        form["assertion"][0],
        key.public_key(),
        algorithms=["RS256"],
        audience="https://oauth2.googleapis.com/token",
    )
    assert claims["iss"] == account["client_email"]
    assert claims["sub"] == "support@example.com"
    assert claims["scope"] == "https://mail.google.com/"
    assert claims["exp"] - claims["iat"] <= 3600
    broken = settings | {"secret": json.dumps(account | {"private_key": "nonsense"})}
    sending, _ = await check(world, broken)
    assert sending == "the private key of the service account cannot be used"


# Password links

FORGOT = "/api/v1/auth/forgot-password"


async def _send_all() -> None:
    assert tasks.forgot_password.name in job_app.tasks
    async with job_app.open_async():
        for _ in range(2):  # The first job queues the second.
            await job_app.run_worker_async(
                wait=False, install_signal_handlers=False, delete_jobs="always"
            )


async def test_a_forgotten_password(world: World, client: AsyncClient) -> None:
    assert (await client.get(FORGOT)).json() == {"available": False}
    assert (await client.post(FORGOT, json={"email": "a@b"})).status_code == 409
    smtp = FakeSmtp()
    async with smtp.running():
        await add(world, SEND_ONLY | {"smtp_port": smtp.port})
        assert (await client.get(FORGOT)).json() == {"available": True}
        known = await client.post(FORGOT, json={"email": "Customer@example.com"})
        unknown = await client.post(FORGOT, json={"email": "nobody@example.com"})
        assert (known.status_code, known.content) == (unknown.status_code, unknown.content)
        assert known.status_code == 204
        async with transaction() as session:
            assert await session.scalar(select(func.count()).select_from(OutgoingEmail)) == 0, (
                "whether there is an account is found out later"
            )
        await _send_all()

        [message] = smtp.sent
        assert message["To"] == "customer <customer@example.com>"
        part = message.get_body(("plain",))
        assert part
        links = re.findall(r"<http://localhost:8080/set-password#(.+)>", part.get_content())
        assert len(links) == 1
        async with transaction() as session:
            stored = await session.execute(text("SELECT o::text FROM outgoing_email o"))
            assert links[0] not in stored.scalar_one()
            assert (await session.scalars(select(PasswordLink))).one().expires_at
        new = {"token": links[0], "new_password": "correct horse battery"}
        assert (await client.post("/api/v1/auth/password-link", json=new)).status_code == 204
        login = {"email": "customer@example.com", "password": "correct horse battery"}
        assert (await client.post("/api/v1/auth/login", json=login)).status_code == 200


async def test_requests_are_limited(world: World, client: AsyncClient) -> None:
    await add(world, SEND_ONLY)
    for email in ("customer@example.com", "nobody@example.com"):
        answers = await asyncio.gather(
            *(client.post(FORGOT, json={"email": email}) for _ in range(MAX_PER_EMAIL + 3))
        )
        codes = sorted(answer.status_code for answer in answers)
        assert codes == [204] * MAX_PER_EMAIL + [429] * 3
    codes = [
        (await client.post(FORGOT, json={"email": f"n{n}@example.com"})).status_code
        for n in range(60)
    ]
    assert codes[0] == 204
    assert codes[-1] == 429


async def test_who_gets_no_link(world: World) -> None:
    await add(world, SEND_ONLY)
    async with transaction() as session:
        await session.execute(
            update(User).where(User.email == "agent@example.com").values(oidc_subject="1")
        )
        await session.execute(
            update(User).where(User.email == "loner@example.com").values(is_active=False)
        )
    for name in ("agent", "loner", "nobody"):
        await answer_request(f"{name}@example.com")
    async with transaction() as session:
        assert await session.scalar(select(func.count()).select_from(OutgoingEmail)) == 0


async def test_invitations(world: World) -> None:
    url = f"/api/v1/users/{world.ids['customer']}/password-email"
    assert (await world["admin"].post(url)).status_code == 409
    smtp = FakeSmtp()
    async with smtp.running():
        await add(world, SEND_ONLY | {"smtp_port": smtp.port})
        assert (await world["admin"].post(url)).status_code == 204
        await _send_all()
    [message] = smtp.sent
    assert message["Subject"] == "Your account (localhost)"
    assert "set-password#" in message.as_string()
