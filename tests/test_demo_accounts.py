"""Shared demo accounts (DEMO_ACCOUNT_EMAILS): nobody can change their
password, reset it, or change their role or active status, so one visitor
can't lock the others out. Everything else about them works normally."""

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import verify_password
from app.models import Role, User
from tests.conftest import DEFAULT_PASSWORD
from tests.helpers import assert_error, headers_for

NEW_PASSWORD = "a-brand-new-password"


@pytest.fixture
def pharmacy(make_pharmacy):
    return make_pharmacy("Demo Community Pharmacy")


@pytest.fixture
def demo_owner(pharmacy, make_user):
    return make_user(pharmacy, role=Role.OWNER, email="owner@demo.stocktrail.example")


@pytest.fixture
def demo_staff(pharmacy, make_user):
    return make_user(pharmacy, role=Role.STAFF, email="staff@demo.stocktrail.example")


@pytest.fixture
def real_owner(pharmacy, make_user):
    """An owner in the same pharmacy who is NOT a demo account."""
    return make_user(pharmacy, role=Role.OWNER, email="real.owner@example.com")


@pytest.fixture(autouse=True)
def demo_emails(monkeypatch):
    # Mixed case and spaces, as someone might type them into Render
    monkeypatch.setattr(
        settings, "demo_account_emails", " Owner@Demo.Stocktrail.example, staff@demo.stocktrail.example "
    )


def password_unchanged(db, user) -> bool:
    db.expire_all()
    return verify_password(DEFAULT_PASSWORD, db.scalar(select(User.password_hash).where(User.id == user.id)))


def assert_demo_refused(response):
    body = assert_error(response, 403, "demo_account")
    assert "shared demo account" in body["message"]


# --- Their own password ------------------------------------------------------


@pytest.mark.parametrize("current", [DEFAULT_PASSWORD, "a-wrong-password"], ids=["right", "wrong"])
def test_a_demo_account_cant_change_its_own_password(client, db, demo_staff, current):
    response = client.patch(
        "/api/v1/me/password",
        json={"current_password": current, "new_password": NEW_PASSWORD},
        headers=headers_for(demo_staff),
    )

    assert_demo_refused(response)
    assert password_unchanged(db, demo_staff)


def test_a_demo_owner_cant_change_its_own_password_either(client, db, demo_owner):
    response = client.patch(
        "/api/v1/me/password",
        json={"current_password": DEFAULT_PASSWORD, "new_password": NEW_PASSWORD},
        headers=headers_for(demo_owner),
    )

    assert_demo_refused(response)
    assert password_unchanged(db, demo_owner)


# --- Password reset by an owner ----------------------------------------------


@pytest.mark.parametrize("caller", ["demo_owner", "real_owner"])
def test_nobody_can_reset_a_demo_accounts_password(client, db, demo_staff, request, caller):
    owner = request.getfixturevalue(caller)

    response = client.post(
        f"/api/v1/users/{demo_staff.id}/reset-password",
        json={"new_password": NEW_PASSWORD},
        headers=headers_for(owner),
    )

    assert_demo_refused(response)
    assert password_unchanged(db, demo_staff)


# --- Role and active status --------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [{"role": "manager"}, {"role": "owner"}, {"is_active": False}, {"full_name": "New Name", "role": "manager"}],
    ids=["demote-or-promote", "make-owner", "deactivate", "name-and-role"],
)
def test_nobody_can_change_a_demo_accounts_role_or_active_status(client, db, demo_owner, demo_staff, change):
    response = client.patch(f"/api/v1/users/{demo_staff.id}", json=change, headers=headers_for(demo_owner))

    assert_demo_refused(response)
    db.expire_all()
    user = db.get(User, demo_staff.id)
    assert (user.role, user.is_active, user.full_name) == (Role.STAFF, True, demo_staff.full_name)


@pytest.mark.parametrize("change", [{"role": "staff"}, {"is_active": False}], ids=["demote", "deactivate"])
def test_another_owner_cant_demote_or_deactivate_the_demo_owner(client, db, demo_owner, real_owner, change):
    response = client.patch(f"/api/v1/users/{demo_owner.id}", json=change, headers=headers_for(real_owner))

    assert_demo_refused(response)
    db.expire_all()
    user = db.get(User, demo_owner.id)
    assert (user.role, user.is_active) == (Role.OWNER, True)


def test_a_demo_account_can_still_be_renamed(client, demo_owner, demo_staff):
    response = client.patch(
        f"/api/v1/users/{demo_staff.id}", json={"full_name": "Renamed Staff"}, headers=headers_for(demo_owner)
    )

    assert response.status_code == 200, response.text
    assert response.json()["full_name"] == "Renamed Staff"


def test_sending_the_same_role_and_status_is_not_a_change(client, demo_owner, demo_staff):
    response = client.patch(
        f"/api/v1/users/{demo_staff.id}", json={"role": "staff", "is_active": True}, headers=headers_for(demo_owner)
    )

    assert response.status_code == 200, response.text


# --- Everyone else is unaffected ---------------------------------------------


def test_a_demo_owner_can_still_manage_other_users(client, db, demo_owner, pharmacy, make_user):
    other = make_user(pharmacy, role=Role.STAFF, email="someone@example.com")
    headers = headers_for(demo_owner)

    assert client.patch(f"/api/v1/users/{other.id}", json={"role": "manager"}, headers=headers).status_code == 200
    response = client.post(
        f"/api/v1/users/{other.id}/reset-password", json={"new_password": NEW_PASSWORD}, headers=headers
    )
    assert response.status_code == 204, response.text


def test_an_account_not_on_the_list_can_change_its_password(client, real_owner):
    response = client.patch(
        "/api/v1/me/password",
        json={"current_password": DEFAULT_PASSWORD, "new_password": NEW_PASSWORD},
        headers=headers_for(real_owner),
    )

    assert response.status_code == 200, response.text


def test_with_no_demo_accounts_set_nothing_is_protected(client, monkeypatch, demo_owner, demo_staff):
    monkeypatch.setattr(settings, "demo_account_emails", "")

    response = client.patch(f"/api/v1/users/{demo_staff.id}", json={"role": "manager"}, headers=headers_for(demo_owner))

    assert response.status_code == 200, response.text
