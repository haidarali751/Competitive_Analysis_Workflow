"""Does any real credential appear outside .env?

A grep for key *prefixes* (AIza, GOCSPX-, tvly-) is the usual check and it is
nearly useless here: this repo deliberately contains those prefixes in the log
redaction filter, in the workflow harness's leak assertion, and in the notes
describing both. Every run is a false positive, so the check gets ignored, which
is worse than not having it.

This asks the question that actually matters instead: take the real values out
of .env and see whether any of them appears in another file. No patterns, no
guessing at key formats, and no false positives to learn to skip past.

Skipped when .env is absent, so a fresh clone and CI stay green.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
ENV = REPO / ".env"

SKIP_DIRS = {".venv", "venv", ".git", "node_modules", "__pycache__",
             ".pytest_cache", ".mypy_cache", ".ruff_cache", "logs", "staticfiles"}

# Binary or generated files whose contents are not reviewable as text.
SKIP_SUFFIXES = {".ttf", ".pdf", ".sqlite", ".sqlite-wal", ".sqlite-shm",
                 ".pyc", ".png", ".jpg", ".ico", ".woff", ".woff2"}

# Settings whose values are long but are not credentials. Each is a name the
# project is *supposed* to repeat in compose and in the docs, so listing them
# here is a statement about the variable, not a loophole.
NOT_A_SECRET = {
    "POSTGRES_DB",            # a database name
    "POSTGRES_USER",          # a dev-only role name, defaulted in compose
    "POSTGRES_PASSWORD",      # the dev-only default, also in compose on purpose
    "N8N_EXTRA_NODES",        # an npm package name, documented in n8n/README.md
    "N8N_ENCRYPTION_KEY",     # dev-only default, pinned in compose for repeatability
    "AUTH_JWT_ALGORITHM",     # "HS256"
    "CORS_ORIGINS",
    "DJANGO_ALLOWED_HOSTS",
    "GOOGLE_REDIRECT_URI",    # a URL, and it has to match the docs
}

MIN_LENGTH = 16


def _credentials() -> dict[str, str]:
    """The values in .env that are genuinely secret."""
    found: dict[str, str] = {}
    for raw in ENV.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if name in NOT_A_SECRET or len(value) < MIN_LENGTH:
            continue
        if value.startswith(("http://", "https://", "postgresql")):
            continue
        found[name] = value
    return found


def _text_files():
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for filename in files:
            path = Path(root) / filename
            if path.name == ".env" or path.suffix in SKIP_SUFFIXES:
                continue
            yield path


@pytest.mark.skipif(not ENV.exists(), reason="no .env in this checkout")
def test_no_credential_from_env_appears_in_another_file():
    credentials = _credentials()
    assert credentials, ".env holds no credential-shaped values — is it populated?"

    leaks = []
    for path in _text_files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for name, value in credentials.items():
            if value in text:
                # The value itself is never put in the failure message.
                leaks.append(f"{name} appears in {path.relative_to(REPO)}")

    assert not leaks, "credentials leaked outside .env:\n  " + "\n  ".join(leaks)


@pytest.mark.skipif(not ENV.exists(), reason="no .env in this checkout")
def test_env_example_lists_every_variable_with_no_values():
    """A committed example file must document the names and leak none of them."""
    example = (REPO / ".env.example").read_text(encoding="utf-8")

    def names(text: str) -> set[str]:
        out = set()
        for raw in text.splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                out.add(line.partition("=")[0].strip())
        return out

    for raw in example.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            name, _, value = line.partition("=")
            assert value.strip() == "", f".env.example assigns a value to {name.strip()}"

    missing = names(ENV.read_text(encoding="utf-8")) - names(example)
    assert not missing, f".env.example does not document: {sorted(missing)}"


def test_the_gitignore_excludes_the_env_file():
    """The guard everything else depends on."""
    gitignore = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    entries = {line.strip() for line in gitignore}
    assert ".env" in entries, ".gitignore does not exclude .env"
    # .dockerignore matters just as much: COPY . . would bake .env into a layer
    # that `docker history` then hands to anyone holding the image.
    docker = (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in {line.strip() for line in docker}, ".dockerignore does not exclude .env"
