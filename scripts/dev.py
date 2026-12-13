"""Development tasks. Needs only Python 3.10+ and Docker, on any operating system.

    python scripts/dev.py up         run the app with hot reload
    python scripts/dev.py check      run every linter, type checker and test
    python scripts/dev.py format     format the code and apply safe lint fixes
    python scripts/dev.py generate   regenerate the TypeScript API client
    python scripts/dev.py e2e        run the browser tests in a separate, temporary stack
    python scripts/dev.py smoke      check that a running stack with demo data works
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ["docker", "compose", "-f", "compose.yaml", "-f", "deploy/compose/dev.yaml"]
PYTHON = [".", "/repo/packages"]
CLIENT = ROOT / "packages" / "api-client"
OPENAPI = CLIENT / "openapi.json"
SCHEMA = CLIENT / "src" / "schema.d.ts"


def compose(*args: str) -> None:
    subprocess.run([*COMPOSE, *args], cwd=ROOT, check=True)


def in_container(service: str, *command: str, options: tuple[str, ...] = ()) -> None:
    compose("run", "--rm", "--no-deps", "-T", *options, service, *command)


def capture(service: str, *command: str, stdin: str = "") -> str:
    result = subprocess.run(
        [*COMPOSE, "run", "--rm", "--no-deps", "-T", service, *command],
        cwd=ROOT,
        check=True,
        input=stdin.encode(),
        stdout=subprocess.PIPE,
    )
    return result.stdout.decode()


def build_client() -> dict[Path, str]:
    """The generated files, as they should be for the current API code."""
    openapi = capture("api", "python", "-m", "supportapp.openapi")
    script = (
        "cat > /tmp/openapi.json && cd packages/api-client"
        " && node_modules/.bin/openapi-typescript /tmp/openapi.json -o /tmp/schema.d.ts"
        # Fields with a default may be left out of requests.
        " --default-non-nullable=false >&2"
        " && cat /tmp/schema.d.ts"
    )
    return {OPENAPI: openapi, SCHEMA: capture("web", "sh", "-c", script, stdin=openapi)}


def up() -> None:
    compose("--profile", "demo", "up", "--build")


def generate() -> None:
    compose("build", "api", "web")
    for path, content in build_client().items():
        path.write_bytes(content.encode())


def format_code() -> None:
    compose("build", "api", "web")
    # Root, because on Linux the mounted files belong to the host user.
    as_root = ("--user", "root")
    in_container("api", "ruff", "check", "--fix", "--exit-zero", *PYTHON, options=as_root)
    in_container("api", "ruff", "format", *PYTHON, options=as_root)
    in_container("web", "pnpm", "run", "format")


def check() -> None:
    compose("build", "api", "web")
    compose("up", "--detach", "--wait", "postgres")
    failed = []
    for service, command in [
        ("api", ["ruff", "format", "--check", *PYTHON]),
        ("api", ["ruff", "check", *PYTHON]),
        ("api", ["mypy"]),
        ("api", ["lint-imports"]),
        ("api", ["pytest"]),
        ("web", ["pnpm", "run", "format:check"]),
        ("web", ["pnpm", "run", "check"]),
    ]:
        print(f"\n== {service}: {' '.join(command)}", flush=True)
        try:
            in_container(service, *command)
        except subprocess.CalledProcessError:
            failed.append(f"{service}: {' '.join(command)}")

    print("\n== API client is up to date", flush=True)
    for path, expected in build_client().items():
        if path.read_bytes().decode().replace("\r\n", "\n") != expected:
            failed.append(f"{path.name} is stale: run `python scripts/dev.py generate`")

    if failed:
        sys.exit("\nFailed:\n  " + "\n  ".join(failed))
    print("\nAll checks passed.")


def e2e() -> None:
    stack = ["docker", "compose", "-p", "support-app-e2e", "-f", "compose.yaml"]
    stack += ["-f", "deploy/compose/e2e.yaml", "--profile", "demo"]

    def run(*args: str, check: bool = True) -> None:
        subprocess.run([*stack, *args], cwd=ROOT, check=check)

    (ROOT / "apps" / "e2e" / "results").mkdir(exist_ok=True)
    run("down", "--volumes", "--remove-orphans")
    try:
        run("--profile", "e2e", "build")
        run("up", "--wait", "--wait-timeout", "300")
        run("run", "--rm", "--no-deps", "-T", "e2e")
    except subprocess.CalledProcessError:
        run("logs", "--no-color", "--tail", "100", "api", "worker", "web", "dex", check=False)
        raise
    finally:
        run("down", "--volumes", "--remove-orphans", check=False)


def smoke() -> None:
    base = os.environ.get("BASE_URL", "http://127.0.0.1:8080")
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
    with opener.open(base + "/agent", timeout=10) as response:
        if b'<div id="root">' not in response.read():
            sys.exit("The web app did not serve its page.")

    credentials = {"email": "admin@example.com", "password": "demo-password"}
    login = urllib.request.Request(
        base + "/api/v1/auth/login",
        data=json.dumps(credentials).encode(),
        headers={"Content-Type": "application/json"},
    )
    opener.open(login, timeout=15).close()

    deadline = time.monotonic() + 90
    status: object = None
    while time.monotonic() < deadline:
        try:
            with opener.open(base + "/api/v1/system/status", timeout=15) as response:
                status = json.load(response)
            if all(status[name] == "ok" for name in ("database", "storage", "worker")):
                print("Smoke test passed:", status)
                return
        except urllib.error.URLError as error:
            status = error
        time.sleep(2)
    sys.exit(f"Not healthy after 90 seconds: {status}")


COMMANDS = {
    "up": up,
    "check": check,
    "format": format_code,
    "generate": generate,
    "e2e": e2e,
    "smoke": smoke,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        sys.exit(__doc__)
    try:
        COMMANDS[sys.argv[1]]()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except KeyboardInterrupt:
        sys.exit(130)
