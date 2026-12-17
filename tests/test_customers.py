"""Customers: /api/v1/customers."""

import pytest

from app.models import Customer, Role
from tests.helpers import assert_error, assert_unauthorized, headers_for

CHIDINMA = {"full_name": "Chidinma Eze", "phone": "+234 803 555 0163", "email": "chidinma.eze@example.com"}
MISSING_ID = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def pharmacy(make_pharmacy):
    return make_pharmacy("Ada Pharmacy")


@pytest.fixture
def owner(pharmacy, make_user):
    return make_user(pharmacy, role=Role.OWNER)


@pytest.fixture
def manager(pharmacy, make_user):
    return make_user(pharmacy, role=Role.MANAGER)


@pytest.fixture
def staff(pharmacy, make_user):
    return make_user(pharmacy, role=Role.STAFF)


@pytest.fixture
def other_owner(make_pharmacy, make_user):
    return make_user(make_pharmacy("Other Pharmacy"), role=Role.OWNER)


def create(client, user, body):
    return client.post("/api/v1/customers", json=body, headers=headers_for(user))


def created(client, user, body=CHIDINMA):
    response = create(client, user, body)
    assert response.status_code == 201, response.text
    return response.json()


def listed(client, user, **params):
    response = client.get("/api/v1/customers", headers=headers_for(user), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def names(page):
    return [item["full_name"] for item in page["items"]]


# --- Create and read ------------------------------------------------------------------


@pytest.mark.parametrize("role", ["owner", "manager", "staff"])
def test_everyone_can_add_a_customer(client, db, request, role):
    user = request.getfixturevalue(role)

    body = created(client, user)

    assert set(body) == {"id", "full_name", "phone", "email", "is_active", "created_at", "updated_at"}
    assert {k: body[k] for k in CHIDINMA} == CHIDINMA
    assert body["is_active"] is True
    assert db.get(Customer, body["id"]).pharmacy_id == user.pharmacy_id


def test_only_full_name_is_required_and_text_is_trimmed(client, staff):
    body = created(client, staff, {"full_name": "  Emeka Nwosu  "})

    assert (body["full_name"], body["phone"], body["email"]) == ("Emeka Nwosu", None, None)


def test_email_is_stored_lowercase(client, staff):
    assert created(client, staff, CHIDINMA | {"email": "Chidinma.Eze@EXAMPLE.com"})["email"] == (
        "chidinma.eze@example.com"
    )


def test_two_customers_can_share_a_name(client, staff):
    assert created(client, staff)["id"] != created(client, staff)["id"]


@pytest.mark.parametrize(
    "body, field",
    [
        ({"full_name": "   "}, "full_name"),
        ({"full_name": "x" * 201}, "full_name"),
        ({}, "full_name"),
        (CHIDINMA | {"phone": "call me"}, "phone"),
        (CHIDINMA | {"email": "not-an-email"}, "email"),
        # Nothing medical: there is no field for it, and unknown fields are refused
        (CHIDINMA | {"notes": "Allergic to penicillin"}, "notes"),
        (CHIDINMA | {"pharmacy_id": MISSING_ID}, "pharmacy_id"),
    ],
)
def test_invalid_customers_are_422(client, staff, body, field):
    error = assert_error(create(client, staff, body), 422, "validation_error")

    assert field in [detail["field"] for detail in error["details"]]


def test_get_customer(client, staff, owner):
    customer = created(client, owner)

    response = client.get(f"/api/v1/customers/{customer['id']}", headers=headers_for(staff))

    assert response.status_code == 200
    assert response.json() == customer


def test_customers_need_a_login(client):
    assert_unauthorized(client.get("/api/v1/customers"))
    assert_unauthorized(client.post("/api/v1/customers", json=CHIDINMA))


def test_customers_are_never_deleted(client, owner):
    customer = created(client, owner)

    response = client.delete(f"/api/v1/customers/{customer['id']}", headers=headers_for(owner))
    assert_error(response, 405, "method_not_allowed")


# --- List ----------------------------------------------------------------------------------


@pytest.fixture
def customers(client, owner):
    for body in [
        CHIDINMA,
        {"full_name": "Emeka Nwosu", "phone": "0805 555 0191"},
        {"full_name": "Aisha Bello", "email": "aisha@bello.example.com"},
        {"full_name": "Femi Gone"},
    ]:
        created(client, owner, body)
    gone = listed(client, owner, q="Femi")["items"][0]
    client.patch(f"/api/v1/customers/{gone['id']}", json={"is_active": False}, headers=headers_for(owner))


def test_list_is_active_customers_by_name(client, staff, customers):
    page = listed(client, staff)

    assert names(page) == ["Aisha Bello", "Chidinma Eze", "Emeka Nwosu"]
    assert page["total"] == 3
    assert names(listed(client, staff, is_active=False)) == ["Femi Gone"]


@pytest.mark.parametrize(
    "q, expected",
    [
        ("chidinma", ["Chidinma Eze"]),  # name, ignoring case
        ("0191", ["Emeka Nwosu"]),  # phone
        ("BELLO.example", ["Aisha Bello"]),  # email
        ("e", ["Aisha Bello", "Chidinma Eze", "Emeka Nwosu"]),
        ("%", []),  # taken literally, not as "anything"
    ],
)
def test_search(client, staff, customers, q, expected):
    assert names(listed(client, staff, q=q)) == expected


def test_sort_and_page(client, staff, customers):
    assert names(listed(client, staff, sort="-full_name")) == ["Emeka Nwosu", "Chidinma Eze", "Aisha Bello"]
    assert names(listed(client, staff, sort="created_at")) == ["Chidinma Eze", "Emeka Nwosu", "Aisha Bello"]
    page = listed(client, staff, limit=1, offset=1)
    assert (names(page), page["total"]) == (["Chidinma Eze"], 3)
    assert_error(
        client.get("/api/v1/customers", params={"sort": "phone"}, headers=headers_for(staff)), 422, "validation_error"
    )


# --- Update ----------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["owner", "manager"])
def test_owners_and_managers_can_update(client, request, staff, role):
    user = request.getfixturevalue(role)
    customer = created(client, staff)

    response = client.patch(
        f"/api/v1/customers/{customer['id']}", json={"phone": "0805 555 0100", "email": None}, headers=headers_for(user)
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["phone"], body["email"], body["full_name"]) == ("0805 555 0100", None, "Chidinma Eze")
    assert body["updated_at"] > customer["updated_at"]


def test_archive_and_restore(client, owner):
    customer = created(client, owner)
    url = f"/api/v1/customers/{customer['id']}"

    assert client.patch(url, json={"is_active": False}, headers=headers_for(owner)).json()["is_active"] is False
    assert listed(client, owner)["total"] == 0
    # Still readable by id
    assert client.get(url, headers=headers_for(owner)).json()["is_active"] is False
    assert client.patch(url, json={"is_active": True}, headers=headers_for(owner)).json()["is_active"] is True


def test_staff_cant_update_or_archive(client, db, staff):
    customer = created(client, staff)

    for change in ({"phone": "0805 555 0100"}, {"is_active": False}):
        response = client.patch(f"/api/v1/customers/{customer['id']}", json=change, headers=headers_for(staff))
        assert_error(response, 403, "forbidden")
    assert db.get(Customer, customer["id"]).is_active is True


@pytest.mark.parametrize("body", [{}, {"full_name": None}, {"is_active": None}, {"notes": "x"}])
def test_invalid_updates_are_422(client, owner, body):
    customer = created(client, owner)

    response = client.patch(f"/api/v1/customers/{customer['id']}", json=body, headers=headers_for(owner))
    assert_error(response, 422, "validation_error")


# --- Other pharmacies ------------------------------------------------------------------------------


def test_another_pharmacys_customer_is_404_everywhere(client, owner, other_owner):
    customer = created(client, owner)
    url = f"/api/v1/customers/{customer['id']}"

    assert_error(client.get(url, headers=headers_for(other_owner)), 404, "not_found", "Customer not found")
    response = client.patch(url, json={"full_name": "Taken Over"}, headers=headers_for(other_owner))
    assert_error(response, 404, "not_found", "Customer not found")
    assert listed(client, other_owner)["total"] == 0
    assert listed(client, other_owner, q="Chidinma")["total"] == 0
    for missing in (MISSING_ID,):
        assert_error(client.get(f"/api/v1/customers/{missing}", headers=headers_for(owner)), 404, "not_found")
    assert client.get(url, headers=headers_for(owner)).json()["full_name"] == "Chidinma Eze"
