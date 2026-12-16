"""Suppliers: /api/v1/suppliers."""

from datetime import datetime

import pytest
from sqlalchemy import func, select

from app.models import Role, Supplier
from app.services import suppliers as service
from tests.helpers import assert_error, assert_unauthorized, headers_for

MAINLAND = {
    "name": "Mainland Pharma Distributors Ltd",
    "phone": "+234 803 555 0142",
    "email": "orders@mainland-pharma.example.com",
    "address": "14 Ikorodu Road, Yaba, Lagos",
}
EKO = {"name": "Eko Medical Supplies", "phone": "0802 555 0177"}


@pytest.fixture
def pharmacy(make_pharmacy):
    return make_pharmacy("Ada Pharmacy")


@pytest.fixture
def other_pharmacy(make_pharmacy):
    return make_pharmacy("Other Pharmacy")


@pytest.fixture
def owner(pharmacy, make_user):
    return make_user(pharmacy, role=Role.OWNER)


@pytest.fixture
def manager(pharmacy, make_user):
    return make_user(pharmacy, role=Role.MANAGER)


@pytest.fixture
def staff(pharmacy, make_user):
    return make_user(pharmacy, role=Role.STAFF)


def create(client, user, body):
    return client.post("/api/v1/suppliers", json=body, headers=headers_for(user))


def count_suppliers(db) -> int:
    return db.scalar(select(func.count()).select_from(Supplier))


def when(timestamp: str) -> datetime:
    return datetime.fromisoformat(timestamp)


# --- Create and read -------------------------------------------------------------


def test_create_supplier(client, owner, db):
    response = create(client, owner, MAINLAND)

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"id", "name", "phone", "email", "address", "is_active", "created_at", "updated_at"}
    assert {k: body[k] for k in MAINLAND} == MAINLAND
    assert body["is_active"] is True
    assert db.get(Supplier, body["id"]).pharmacy_id == owner.pharmacy_id


def test_only_name_is_required(client, owner):
    body = create(client, owner, {"name": "Eko Medical Supplies"}).json()

    assert (body["phone"], body["email"], body["address"]) == (None, None, None)


def test_email_is_stored_lowercase(client, owner, db):
    body = create(client, owner, MAINLAND | {"email": "Orders@Mainland-PHARMA.example.com"}).json()

    assert body["email"] == "orders@mainland-pharma.example.com"
    assert db.get(Supplier, body["id"]).email == "orders@mainland-pharma.example.com"


def test_text_fields_are_trimmed(client, owner):
    body = create(client, owner, {"name": "  Eko Medical  ", "phone": " 0802 555 0177 ", "address": " Yaba "}).json()

    assert (body["name"], body["phone"], body["address"]) == ("Eko Medical", "0802 555 0177", "Yaba")


def test_get_supplier_including_archived(client, staff, pharmacy, make_supplier):
    supplier = make_supplier(pharmacy, is_active=False)

    response = client.get(f"/api/v1/suppliers/{supplier.id}", headers=headers_for(staff))

    assert response.status_code == 200
    assert response.json()["is_active"] is False


def test_unknown_supplier_is_404(client, staff):
    response = client.get("/api/v1/suppliers/00000000-0000-0000-0000-000000000000", headers=headers_for(staff))

    assert_error(response, 404, "not_found", "Supplier not found")


def test_suppliers_are_never_deleted(client, owner, pharmacy, make_supplier):
    supplier = make_supplier(pharmacy)

    response = client.delete(f"/api/v1/suppliers/{supplier.id}", headers=headers_for(owner))

    assert_error(response, 405, "method_not_allowed")


# --- Roles -----------------------------------------------------------------------


def test_staff_can_list_and_read(client, staff, pharmacy, make_supplier):
    supplier = make_supplier(pharmacy)
    headers = headers_for(staff)

    assert client.get("/api/v1/suppliers", headers=headers).json()["total"] == 1
    assert client.get(f"/api/v1/suppliers/{supplier.id}", headers=headers).status_code == 200


def test_staff_get_403_on_create_and_update(client, staff, pharmacy, make_supplier, db):
    supplier = make_supplier(pharmacy)
    headers = headers_for(staff)

    assert_error(client.post("/api/v1/suppliers", json=EKO, headers=headers), 403, "forbidden")
    response = client.patch(f"/api/v1/suppliers/{supplier.id}", json={"name": "Renamed"}, headers=headers)
    assert_error(response, 403, "forbidden")
    db.expire_all()
    assert count_suppliers(db) == 1
    assert db.get(Supplier, supplier.id).name == "Mainland Pharma Distributors Ltd"


@pytest.mark.parametrize("role", [Role.OWNER, Role.MANAGER])
def test_owner_and_manager_can_do_everything(client, pharmacy, make_user, role):
    headers = headers_for(make_user(pharmacy, role=role))

    created = client.post("/api/v1/suppliers", json=MAINLAND, headers=headers)
    assert created.status_code == 201
    supplier_id = created.json()["id"]
    assert client.get("/api/v1/suppliers", headers=headers).json()["total"] == 1
    assert client.get(f"/api/v1/suppliers/{supplier_id}", headers=headers).status_code == 200
    updated = client.patch(f"/api/v1/suppliers/{supplier_id}", json={"phone": "0802 555 0199"}, headers=headers)
    assert updated.json()["phone"] == "0802 555 0199"


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/api/v1/suppliers"),
        ("POST", "/api/v1/suppliers"),
        ("GET", "/api/v1/suppliers/00000000-0000-0000-0000-000000000000"),
        ("PATCH", "/api/v1/suppliers/00000000-0000-0000-0000-000000000000"),
    ],
)
def test_not_logged_in_gets_401(client, method, path):
    assert_unauthorized(client.request(method, path, json=EKO))


# --- Duplicate names -------------------------------------------------------------


@pytest.mark.parametrize(
    "second_name",
    ["Mainland Pharma Distributors Ltd", "MAINLAND PHARMA DISTRIBUTORS LTD", "mainland pharma distributors ltd"],
    ids=["same", "upper", "lower"],
)
def test_same_name_ignoring_case_in_same_pharmacy_is_409(client, owner, db, second_name):
    first = create(client, owner, MAINLAND).json()

    response = create(client, owner, {"name": second_name})

    error = assert_error(response, 409, "conflict", service.DUPLICATE_NAME_MESSAGE)
    assert error["details"] == [{"field": "name", "supplier_id": first["id"]}]
    assert count_suppliers(db) == 1


def test_surrounding_spaces_dont_make_a_new_name(client, owner):
    create(client, owner, EKO)

    assert_error(create(client, owner, {"name": "  eko medical supplies  "}), 409, "conflict")


def test_same_name_in_two_pharmacies_is_allowed(client, owner, other_pharmacy, make_user):
    other_owner = make_user(other_pharmacy, role=Role.OWNER)

    assert create(client, owner, MAINLAND).status_code == 201
    assert create(client, other_owner, MAINLAND).status_code == 201


def test_duplicate_caught_by_the_unique_index_is_409(client, owner, db, monkeypatch):
    # Two requests at the same moment: both pass the check before saving,
    # and the database's unique index on lower(name) stops the second
    create(client, owner, MAINLAND)
    monkeypatch.setattr(service, "_check_name_free", lambda *args, **kwargs: None)

    response = create(client, owner, {"name": "MAINLAND pharma distributors LTD"})

    assert_error(response, 409, "conflict", service.DUPLICATE_NAME_MESSAGE)
    assert count_suppliers(db) == 1


def test_renaming_to_a_name_in_use_is_409(client, owner):
    create(client, owner, MAINLAND)
    eko = create(client, owner, EKO).json()

    response = client.patch(
        f"/api/v1/suppliers/{eko['id']}", json={"name": "mainland PHARMA distributors ltd"}, headers=headers_for(owner)
    )

    assert_error(response, 409, "conflict")


def test_changing_only_the_case_of_your_own_name_is_fine(client, owner):
    supplier = create(client, owner, EKO).json()

    response = client.patch(
        f"/api/v1/suppliers/{supplier['id']}", json={"name": "EKO Medical Supplies"}, headers=headers_for(owner)
    )

    assert response.json()["name"] == "EKO Medical Supplies"


def test_archived_supplier_still_holds_its_name(client, owner, pharmacy, make_supplier):
    make_supplier(pharmacy, name="Eko Medical Supplies", is_active=False)

    assert_error(create(client, owner, EKO), 409, "conflict")


# --- Update ----------------------------------------------------------------------


def test_update_any_field(client, owner):
    supplier = create(client, owner, MAINLAND).json()
    changes = EKO | {"email": "sales@eko-medical.example.com", "address": "Apapa, Lagos"}

    body = client.patch(f"/api/v1/suppliers/{supplier['id']}", json=changes, headers=headers_for(owner)).json()

    assert {k: body[k] for k in changes} == changes


def test_optional_fields_can_be_cleared_with_null(client, owner):
    supplier = create(client, owner, MAINLAND).json()

    body = client.patch(
        f"/api/v1/suppliers/{supplier['id']}",
        json={"phone": None, "email": None, "address": None},
        headers=headers_for(owner),
    ).json()

    assert (body["phone"], body["email"], body["address"]) == (None, None, None)
    assert body["name"] == MAINLAND["name"]


def test_archive_and_restore(client, owner, staff):
    supplier = create(client, owner, MAINLAND).json()
    path = f"/api/v1/suppliers/{supplier['id']}"

    assert client.patch(path, json={"is_active": False}, headers=headers_for(owner)).json()["is_active"] is False
    assert client.get("/api/v1/suppliers", headers=headers_for(staff)).json()["total"] == 0
    assert client.patch(path, json={"is_active": True}, headers=headers_for(owner)).json()["is_active"] is True
    assert client.get("/api/v1/suppliers", headers=headers_for(staff)).json()["total"] == 1


def test_updated_at_changes_and_created_at_does_not(client, owner):
    supplier = create(client, owner, MAINLAND).json()

    body = client.patch(
        f"/api/v1/suppliers/{supplier['id']}", json={"phone": "0802 555 0199"}, headers=headers_for(owner)
    ).json()

    assert body["created_at"] == supplier["created_at"]
    assert when(body["updated_at"]) > when(supplier["updated_at"])


# --- Validation ------------------------------------------------------------------


@pytest.mark.parametrize(
    "body, field",
    [
        ({"name": "   "}, "name"),
        ({"name": "x" * 201}, "name"),
        ({"name": "Eko", "phone": "call me"}, "phone"),
        ({"name": "Eko", "phone": "+-()"}, "phone"),
        ({"name": "Eko", "phone": "0" * 31}, "phone"),
        ({"name": "Eko", "email": "not-an-email"}, "email"),
        ({"name": "Eko", "address": ""}, "address"),
        ({"name": "Eko", "address": "x" * 501}, "address"),
        ({"name": "Eko", "pharmacy_id": "00000000-0000-0000-0000-000000000000"}, "pharmacy_id"),
        ({"name": "Eko", "is_active": False}, "is_active"),
        ({}, "name"),
    ],
    ids=[
        "blank-name", "long-name", "letters-phone", "no-digit-phone", "long-phone", "bad-email",
        "empty-address", "long-address", "pharmacy_id", "is_active-on-create", "missing-name",
    ],
)  # fmt: skip
def test_create_validation(client, owner, db, body, field):
    error = assert_error(create(client, owner, body), 422, "validation_error")

    assert [d["field"] for d in error["details"]] == [field]
    assert count_suppliers(db) == 0


@pytest.mark.parametrize(
    "body",
    [{}, {"name": None}, {"is_active": None}, {"name": "  "}, {"email": "nope"}, {"pharmacy_id": None}],
    ids=["empty", "null-name", "null-active", "blank-name", "bad-email", "pharmacy_id"],
)
def test_update_validation(client, owner, pharmacy, make_supplier, db, body):
    supplier = make_supplier(pharmacy)

    response = client.patch(f"/api/v1/suppliers/{supplier.id}", json=body, headers=headers_for(owner))

    assert_error(response, 422, "validation_error")
    db.expire_all()
    assert db.get(Supplier, supplier.id).name == "Mainland Pharma Distributors Ltd"


# --- Tenant isolation ------------------------------------------------------------


@pytest.fixture
def other_supplier(other_pharmacy, make_supplier):
    return make_supplier(other_pharmacy, name="Zenith Searchable Wholesale")


def test_other_pharmacys_suppliers_never_appear_in_list_or_search(
    client, staff, pharmacy, make_supplier, other_supplier
):
    mine = make_supplier(pharmacy)
    headers = headers_for(staff)

    listed = client.get("/api/v1/suppliers", headers=headers, params={"limit": 100}).json()
    assert [item["id"] for item in listed["items"]] == [str(mine.id)]
    assert listed["total"] == 1
    for params in ({"q": "Zenith"}, {"q": "Searchable"}, {"is_active": "false"}):
        found = client.get("/api/v1/suppliers", headers=headers, params=params).json()
        assert (found["items"], found["total"]) == ([], 0), params


@pytest.mark.parametrize("role", [Role.OWNER, Role.MANAGER, Role.STAFF])
def test_other_pharmacys_supplier_is_404_on_every_route(client, pharmacy, make_user, other_supplier, db, role):
    headers = headers_for(make_user(pharmacy, role=role))

    assert_error(client.get(f"/api/v1/suppliers/{other_supplier.id}", headers=headers), 404, "not_found")
    if role != Role.STAFF:  # staff get 403 on PATCH before the supplier is even looked up
        response = client.patch(f"/api/v1/suppliers/{other_supplier.id}", json={"name": "Hijacked"}, headers=headers)
        assert_error(response, 404, "not_found", "Supplier not found")
    db.expire_all()
    assert db.get(Supplier, other_supplier.id).name == "Zenith Searchable Wholesale"


def test_created_supplier_always_joins_the_callers_pharmacy(client, owner, other_pharmacy, db):
    supplier_id = create(client, owner, MAINLAND).json()["id"]

    assert db.get(Supplier, supplier_id).pharmacy_id == owner.pharmacy_id != other_pharmacy.id


# --- Listing: paging, search, filters, sorting -------------------------------------


@pytest.fixture
def suppliers(pharmacy, make_supplier):
    """Five active suppliers and one archived one."""
    return [
        make_supplier(pharmacy, "Mainland Pharma Distributors Ltd"),
        make_supplier(pharmacy, "Eko Medical Supplies"),
        make_supplier(pharmacy, "Apapa Drug Wholesale"),
        make_supplier(pharmacy, "Ikeja Healthcare Partners"),
        make_supplier(pharmacy, "100% Pure_Generics"),
        make_supplier(pharmacy, "Old Closed Wholesaler", is_active=False),
    ]


def names(client, user, **params):
    response = client.get("/api/v1/suppliers", headers=headers_for(user), params={"limit": 100} | params)
    assert response.status_code == 200, response.text
    return [item["name"] for item in response.json()["items"]]


def test_archived_hidden_by_default_and_shown_with_is_active_false(client, staff, suppliers):
    assert "Old Closed Wholesaler" not in names(client, staff)
    assert len(names(client, staff)) == 5
    assert names(client, staff, is_active="false") == ["Old Closed Wholesaler"]


def test_search_name_case_insensitively(client, staff, suppliers):
    assert names(client, staff, q="EKO") == ["Eko Medical Supplies"]
    assert set(names(client, staff, q="wholesale")) == {"Apapa Drug Wholesale"}
    assert names(client, staff, q="wholesale", is_active="false") == ["Old Closed Wholesaler"]


def test_search_takes_percent_and_underscore_literally(client, staff, suppliers):
    assert names(client, staff, q="%") == ["100% Pure_Generics"]
    assert names(client, staff, q="_") == ["100% Pure_Generics"]
    assert names(client, staff, q="a_a") == []  # "_" is not a wildcard ("Apapa" doesn't match)


def test_paging_total_counts_every_match(client, staff, suppliers):
    headers = headers_for(staff)

    pages = [
        client.get("/api/v1/suppliers", headers=headers, params={"limit": 2, "offset": o}).json() for o in (0, 2, 4)
    ]

    assert [p["total"] for p in pages] == [5, 5, 5]
    assert [len(p["items"]) for p in pages] == [2, 2, 1]
    assert len({item["id"] for p in pages for item in p["items"]}) == 5


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"sort": "phone"}, {"sort": "email"}, {"q": ""}]
)
def test_bad_paging_sort_or_search_is_422(client, staff, params):
    assert_error(client.get("/api/v1/suppliers", headers=headers_for(staff), params=params), 422, "validation_error")


def database_order(db, pharmacy, sort: str) -> list[str]:
    column = getattr(Supplier, sort.removeprefix("-"))
    order = column.desc() if sort.startswith("-") else column.asc()
    query = select(Supplier.name).where(Supplier.pharmacy_id == pharmacy.id, Supplier.is_active.is_(True))
    return list(db.scalars(query.order_by(order, Supplier.id)))


@pytest.mark.parametrize("sort", ["name", "-name", "created_at", "-created_at"])
def test_every_sort_field_works(client, staff, suppliers, db, pharmacy, sort):
    assert names(client, staff, sort=sort) == database_order(db, pharmacy, sort)


def test_default_sort_is_name(client, staff, suppliers, db, pharmacy):
    assert names(client, staff) == database_order(db, pharmacy, "name")
