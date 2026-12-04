"""Unit tests for the Leads Service API routes.

The database session is replaced through FastAPI's dependency override, so each
test controls exactly what the "database" returns.
"""
import sys
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from fastapi.testclient import TestClient

# Import after conftest mocks lynteronlib
from app.dependencies import get_session
from app.main import app
from app.models import Lead

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


def _saved(lead: Lead) -> Lead:
    """Fill the columns the database would set on INSERT."""
    lead.id = lead.id or 1
    lead.public_id = lead.public_id or uuid.uuid4()
    lead.created_at = lead.created_at or NOW
    lead.updated_at = lead.updated_at or NOW
    return lead


def _lead(**overrides) -> Lead:
    fields = dict(name="John Doe", email="john@example.com", status="new")
    fields.update(overrides)
    return _saved(Lead(**fields))


def _result(*, scalar=None, rows=None, one=None) -> MagicMock:
    result = MagicMock()
    result.scalar.return_value = scalar
    result.scalars.return_value.all.return_value = rows or []
    result.scalar_one_or_none.return_value = one
    return result


@pytest.fixture
def session():
    s = MagicMock()
    s.added = []
    s.add.side_effect = s.added.append
    s.flush = AsyncMock(side_effect=lambda: [_saved(obj) for obj in s.added])
    s.execute = AsyncMock()
    s.refresh = AsyncMock()
    s.commit = AsyncMock()
    s.rollback = AsyncMock()
    return s


@pytest.fixture
def client(session):
    async def _override():
        yield session

    app.dependency_overrides[get_session] = _override
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_create_lead_valid(client, session):
    response = client.post(
        "/leads/",
        json={
            "name": "John Doe",
            "email": "john@example.com",
            "phone": "555-1234",
            "organization": "Acme School",
            "role_title": "Principal",
            "school_size": "500",
            "message": "Interested in platform",
            "source": "website",
            "utm_source": "google",
            "utm_medium": "cpc",
            "utm_campaign": "summer-2026",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "John Doe"
    assert body["organization"] == "Acme School"
    assert body["status"] == "new"
    assert body["utm_campaign"] == "summer-2026"
    assert len(session.added) == 1


def test_create_lead_honeypot_triggered_is_dropped_silently(client, session):
    """A filled honeypot looks like success to the bot, but nothing is saved."""
    response = client.post(
        "/leads/",
        json={"name": "John Doe", "email": "john@example.com", "honeypot": "filled"},
    )

    assert response.status_code == 201
    assert response.json() == {"submitted": True}
    session.add.assert_not_called()


def test_list_and_update_routes_are_owner_or_admin_only():
    """Auth is enforced at the gateway; the routes still declare their roles."""
    require_roles = sys.modules["lynteronlib.auth"].require_roles
    assert call("OWNER", "ADMIN") in require_roles.call_args_list


def test_list_leads(client, session):
    session.execute.side_effect = [
        _result(scalar=2),
        _result(rows=[_lead(id=1), _lead(id=2, name="Jane Roe", email="jane@example.com")]),
    ]

    response = client.get("/leads/", params={"status": "new"})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [item["name"] for item in body["items"]] == ["John Doe", "Jane Roe"]


def test_update_lead_status(client, session):
    lead = _lead()
    session.execute.return_value = _result(one=lead)

    response = client.patch(f"/leads/{lead.public_id}", json={"status": "contacted"})

    assert response.status_code == 200
    assert response.json()["status"] == "contacted"
    session.refresh.assert_awaited_once_with(lead)


def test_update_lead_status_unknown_lead_is_404(client, session):
    session.execute.return_value = _result(one=None)

    response = client.patch(f"/leads/{uuid.uuid4()}", json={"status": "contacted"})

    assert response.status_code == 404


def test_update_lead_status_rejects_unknown_status(client):
    response = client.patch(f"/leads/{uuid.uuid4()}", json={"status": "maybe"})

    assert response.status_code == 422
