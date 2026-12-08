"""Tests never use Supabase, Langfuse or another service, whatever is in .env."""

import pytest

OUTSIDE = ("DATABASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")


@pytest.fixture(autouse=True)
def no_outside_services(monkeypatch):
    for name in OUTSIDE:
        monkeypatch.delenv(name, raising=False)
