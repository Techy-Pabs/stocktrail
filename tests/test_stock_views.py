"""Viewing stock: quantity_on_hand on products, a product's batches
(/api/v1/products/{id}/batches) and the ledger (/api/v1/stock/movements)."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

from app.main import app
from app.models import Pharmacy, Role
from app.services.stock import batch_quantities, pharmacy_today
from tests.helpers import assert_error, assert_unauthorized, headers_for, new_key, statements_about

TODAY = pharmacy_today()
MISSING_ID = "00000000-0000-0000-0000-000000000000"
BARCODE = "2012345678903"


@pytest.fixture
def pharmacy(make_pharmacy):
    return make_pharmacy("Ada Pharmacy")


@pytest.fixture
def owner(pharmacy, make_user):
    return make_user(pharmacy, role=Role.OWNER, full_name="Ada Owner")


@pytest.fixture
def manager(pharmacy, make_user):
    return make_user(pharmacy, role=Role.MANAGER, full_name="Musa Manager")


@pytest.fixture
def staff(pharmacy, make_user):
    return make_user(pharmacy, role=Role.STAFF)


@pytest.fixture
def other_owner(make_pharmacy, make_user):
    return make_user(make_pharmacy("Other Pharmacy"), role=Role.OWNER)


@pytest.fixture
def paracetamol(pharmacy, make_product):
    return make_product(pharmacy, "Paracetamol 500 mg Tablets", barcode=BARCODE)


@pytest.fixture
def amoxicillin(pharmacy, make_product):
    return make_product(pharmacy, "Amoxicillin Suspension")


def get(client, user, path, **params):
    response = client.get(f"/api/v1{path}", headers=headers_for(user), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def batches(client, user, product, **params):
    return get(client, user, f"/products/{product.id}/batches", **params)


def numbers(page):
    return [item["batch_number"] for item in page["items"]]


def days(n):
    return TODAY + timedelta(days=n)


# --- quantity_on_hand on every product response ----------------------------------------


def test_quantity_after_several_receipts_everywhere(client, owner, staff, paracetamol, amoxicillin, make_receipt):
    make_receipt(owner, [{"product": paracetamol, "quantity": 50}, {"product": amoxicillin, "quantity": 24}])
    make_receipt(owner, [{"product": paracetamol, "quantity": 30, "batch_number": "PA2612"}])
    make_receipt(owner, [{"product": paracetamol, "quantity": 7, "batch_number": "PA2701"}])

    listed = {item["name"]: item["quantity_on_hand"] for item in get(client, staff, "/products")["items"]}
    assert listed == {"Paracetamol 500 mg Tablets": 87, "Amoxicillin Suspension": 24}
    assert get(client, staff, f"/products/{paracetamol.id}")["quantity_on_hand"] == 87
    assert get(client, staff, f"/products/barcode/{BARCODE}")["quantity_on_hand"] == 87

    updated = client.patch(
        f"/api/v1/products/{paracetamol.id}", json={"reorder_level": 5}, headers=headers_for(owner)
    ).json()
    assert (updated["reorder_level"], updated["quantity_on_hand"]) == (5, 87)


def test_quantity_counts_every_kind_of_movement(client, owner, paracetamol, make_receipt, add_movement):
    receipt = make_receipt(owner, [{"product": paracetamol, "quantity": 50}])
    batch_id = receipt["lines"][0]["batch_id"]
    for movement_type, quantity in [("sold", -20), ("returned", 1), ("written_off", -3), ("adjusted", -2)]:
        add_movement(batch_id, paracetamol.id, owner.pharmacy_id, owner.id, movement_type, quantity)

    assert get(client, owner, f"/products/{paracetamol.id}")["quantity_on_hand"] == 26


def test_products_with_no_movements_have_0(client, owner, paracetamol):
    created = client.post(
        "/api/v1/products",
        json={"name": "Gauze Roll", "form": "other", "selling_price_kobo": 30000},
        headers=headers_for(owner),
    )

    assert created.status_code == 201
    assert created.json()["quantity_on_hand"] == 0
    assert [item["quantity_on_hand"] for item in get(client, owner, "/products")["items"]] == [0, 0]


def test_quantity_on_hand_cant_be_set(client, owner, paracetamol):
    response = client.patch(
        f"/api/v1/products/{paracetamol.id}", json={"quantity_on_hand": 999}, headers=headers_for(owner)
    )

    assert_error(response, 422, "validation_error")


def test_product_list_uses_the_same_queries_for_1_or_50_products(
    client, engine, owner, pharmacy, make_product, make_receipt
):
    products = [make_product(pharmacy, f"Product {n:02d}") for n in range(50)]
    make_receipt(owner, [{"product": product, "quantity": n} for n, product in enumerate(products, start=1)])

    with statements_about(engine) as for_one:
        one = get(client, owner, "/products", limit=1)
    with statements_about(engine) as for_fifty:
        fifty = get(client, owner, "/products", limit=50)

    assert [item["quantity_on_hand"] for item in one["items"]] == [1]
    assert [item["quantity_on_hand"] for item in fifty["items"]] == list(range(1, 51))
    assert len(for_one) == len(for_fifty)
    # Exactly one of them adds up the ledger
    assert len([statement for statement in for_fifty if "stock_movements" in statement]) == 1


# --- Batches: the FEFO order --------------------------------------------------------------


def test_batches_come_soonest_expiry_first_then_oldest_received(client, owner, staff, paracetamol, make_receipt):
    def receive(batch_number, expiry_date, days_ago):
        make_receipt(
            owner,
            [{"product": paracetamol, "quantity": 5, "batch_number": batch_number, "expiry_date": expiry_date}],
            received_at=datetime.now(UTC) - timedelta(days=days_ago),
        )

    # Saved in an order that matches neither the expiry nor the received dates
    receive("NEVER-NEW", None, 1)
    receive("LATE", days(300), 30)
    receive("SOON-NEW", days(40), 2)
    receive("NEVER-OLD", None, 9)
    receive("SOON-OLD", days(40), 8)
    receive("SOONEST", days(20), 0)

    expected = ["SOONEST", "SOON-OLD", "SOON-NEW", "LATE", "NEVER-OLD", "NEVER-NEW"]
    assert numbers(batches(client, owner, paracetamol)) == expected
    assert numbers(batches(client, staff, paracetamol)) == expected
    # Paging follows the same order
    pages = [batches(client, owner, paracetamol, limit=2, offset=offset) for offset in (0, 2, 4)]
    assert [number for page in pages for number in numbers(page)] == expected
    assert {page["total"] for page in pages} == {6}


def test_equal_expiry_and_received_dates_are_ordered_by_id(client, db, owner, paracetamol, make_receipt):
    make_receipt(
        owner,
        [{"product": paracetamol, "quantity": 1, "batch_number": f"B{n}", "expiry_date": days(50)} for n in range(8)],
    )

    ids = [item["id"] for item in batches(client, owner, paracetamol)["items"]]
    assert ids == sorted(ids)
    # The service function Milestone 3 will sell with gives the same order
    assert [str(b.batch_id) for b in batch_quantities(db, owner.pharmacy_id, paracetamol.id)] == ids


# --- Batches: contents ---------------------------------------------------------------------


def test_batch_fields_for_owner_manager_and_staff(client, owner, manager, staff, paracetamol, make_receipt):
    receipt = make_receipt(
        owner,
        [{"product": paracetamol, "quantity": 50, "expiry_date": days(90), "unit_cost_kobo": 35000}],
        received_at=datetime(2026, 1, 5, 9, 0, tzinfo=UTC),
    )
    expected = {
        "id": str(receipt["lines"][0]["batch_id"]),
        "batch_number": "PA2611",
        "expiry_date": days(90).isoformat(),
        "days_until_expiry": 90,
        "quantity_left": 50,
        "received_at": "2026-01-05T09:00:00Z",
        "receipt_id": str(receipt["id"]),
        "sellable": True,
    }

    page = {"total": 1, "limit": 20, "offset": 0}
    with_cost = {"items": [expected | {"unit_cost_kobo": 35000}]} | page
    assert batches(client, owner, paracetamol) == with_cost
    assert batches(client, manager, paracetamol) == with_cost
    # Left out entirely, not null
    assert batches(client, staff, paracetamol) == {"items": [expected]} | page


def test_in_stock_filter(client, staff, owner, paracetamol, make_receipt, add_movement):
    receipt = make_receipt(
        owner,
        [
            {"product": paracetamol, "quantity": 10, "batch_number": "EMPTY", "expiry_date": days(10)},
            {"product": paracetamol, "quantity": 10, "batch_number": "PARTLY", "expiry_date": days(20)},
            {"product": paracetamol, "quantity": 10, "batch_number": "FULL", "expiry_date": days(30)},
        ],
    )
    empty, partly, _ = (line["batch_id"] for line in receipt["lines"])
    add_movement(empty, paracetamol.id, owner.pharmacy_id, owner.id, "sold", -10)
    add_movement(partly, paracetamol.id, owner.pharmacy_id, owner.id, "sold", -9)

    for page in (batches(client, staff, paracetamol), batches(client, staff, paracetamol, in_stock=True)):
        assert [(b["batch_number"], b["quantity_left"]) for b in page["items"]] == [("PARTLY", 1), ("FULL", 10)]
        assert page["total"] == 2
    everything = batches(client, staff, paracetamol, in_stock=False)
    assert [(b["batch_number"], b["quantity_left"]) for b in everything["items"]] == [
        ("EMPTY", 0),
        ("PARTLY", 1),
        ("FULL", 10),
    ]
    assert everything["total"] == 3


def test_only_this_products_batches_are_listed(client, owner, paracetamol, amoxicillin, make_receipt):
    make_receipt(
        owner,
        [
            {"product": paracetamol, "quantity": 1, "batch_number": "P"},
            {"product": amoxicillin, "quantity": 1, "batch_number": "A"},
        ],
    )

    assert numbers(batches(client, owner, paracetamol)) == ["P"]


def test_product_with_no_batches_is_an_empty_page(client, owner, staff, paracetamol):
    for user in (owner, staff):
        assert batches(client, user, paracetamol) == {"items": [], "total": 0, "limit": 20, "offset": 0}


def test_archived_products_still_show_their_batches(client, staff, owner, paracetamol, make_receipt):
    make_receipt(owner, [{"product": paracetamol, "quantity": 3}])
    client.patch(f"/api/v1/products/{paracetamol.id}", json={"is_active": False}, headers=headers_for(owner))

    assert batches(client, staff, paracetamol)["items"][0]["quantity_left"] == 3


def test_batches_use_the_same_queries_for_1_or_50_batches(client, engine, owner, paracetamol, make_receipt):
    make_receipt(owner, [{"product": paracetamol, "quantity": 1, "batch_number": f"B{n}"} for n in range(50)])

    with statements_about(engine) as for_one:
        assert len(batches(client, owner, paracetamol, limit=1)["items"]) == 1
    with statements_about(engine) as for_fifty:
        assert len(batches(client, owner, paracetamol, limit=50)["items"]) == 50

    assert len(for_one) == len(for_fifty)


# --- days_until_expiry around midnight in Lagos ------------------------------------------------

EXPIRY = days(60)


def utc(day: date, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute, second), tzinfo=UTC)


@pytest.mark.parametrize(
    "now, expected",
    [
        # Midnight in Lagos (UTC+1) is 23:00 UTC the evening before
        (utc(EXPIRY - timedelta(days=2), 22, 59, 59), 2),
        (utc(EXPIRY - timedelta(days=2), 23, 0), 1),
        (utc(EXPIRY - timedelta(days=1), 22, 59, 59), 1),
        (utc(EXPIRY - timedelta(days=1), 23, 0), 0),  # still the day before in UTC
        (utc(EXPIRY, 22, 59, 59), 0),
        (utc(EXPIRY, 23, 0), -1),
    ],
)
def test_days_until_expiry_changes_at_midnight_in_lagos(
    client, staff, owner, paracetamol, make_receipt, freeze_now, now, expected
):
    make_receipt(owner, [{"product": paracetamol, "quantity": 5, "expiry_date": EXPIRY}])
    freeze_now(now)

    assert batches(client, staff, paracetamol)["items"][0]["days_until_expiry"] == expected


def test_days_until_expiry_is_null_without_an_expiry_date(client, staff, owner, paracetamol, make_receipt):
    make_receipt(owner, [{"product": paracetamol, "quantity": 5}])

    item = batches(client, staff, paracetamol)["items"][0]
    assert (item["expiry_date"], item["days_until_expiry"]) == (None, None)


# --- Staff never see costs ------------------------------------------------------------------------


def keys_in(node) -> set[str]:
    if isinstance(node, dict):
        return set(node) | {key for value in node.values() for key in keys_in(value)}
    if isinstance(node, list):
        return {key for item in node for key in keys_in(item)}
    return set()


def test_staff_never_see_a_cost_on_any_get_route(
    client, owner, staff, paracetamol, make_supplier, pharmacy, make_receipt
):
    """Calls every GET route in the API as staff, so it covers routes added in
    later slices too (a new kind of id in a path must be added here)."""
    receipt = make_receipt(owner, [{"product": paracetamol, "quantity": 5}])
    ids = {
        "product_id": paracetamol.id,
        "code": BARCODE,
        "supplier_id": make_supplier(pharmacy).id,
        "receipt_id": receipt["id"],
        "user_id": staff.id,
        "customer_id": client.post(
            "/api/v1/customers", json={"full_name": "Chidinma Eze"}, headers=headers_for(staff)
        ).json()["id"],
    }
    # Staff can only open their own sales
    sale = client.post(
        "/api/v1/sales",
        json={"payment_method": "cash", "lines": [{"product_id": str(paracetamol.id), "quantity": 1}]},
        headers=headers_for(staff) | new_key(),
    ).json()
    ids["sale_id"] = sale["id"]
    # Only owners and managers can make returns (staff get 403 reading them)
    ids["return_id"] = client.post(
        f"/api/v1/sales/{sale['id']}/returns",
        json={"reason": "Unopened", "lines": [{"sale_line_id": sale["lines"][0]["id"], "quantity": 1}]},
        headers=headers_for(owner) | new_key(),
    ).json()["id"]
    readable = set()
    for path, operations in app.openapi()["paths"].items():
        if "get" not in operations:
            continue
        response = client.get(path.format(**ids), headers=headers_for(staff))
        assert response.status_code in (200, 403), f"{path}: {response.text}"
        if response.status_code == 200:
            readable.add(path)
        costs = {key for key in keys_in(response.json()) if "cost" in key}
        assert not costs, f"{path} shows staff {costs}"

    assert {"/api/v1/products/{product_id}/batches", "/api/v1/sales/{sale_id}", "/api/v1/sales"} <= readable
    # The same check does find the cost in an owner's response
    assert "unit_cost_kobo" in keys_in(batches(client, owner, paracetamol))


# --- Tenant isolation and access --------------------------------------------------------------------


def test_another_pharmacys_product_batches_are_404(client, owner, other_owner, paracetamol, make_receipt):
    make_receipt(owner, [{"product": paracetamol, "quantity": 5}])

    for product_id in (paracetamol.id, MISSING_ID):
        response = client.get(f"/api/v1/products/{product_id}/batches", headers=headers_for(other_owner))
        assert_error(response, 404, "not_found", "Product not found")


def test_quantities_dont_mix_between_pharmacies(
    client, db, owner, other_owner, paracetamol, make_product, make_receipt
):
    # Both pharmacies have the same product, with the same barcode
    theirs = make_product(db.get(Pharmacy, other_owner.pharmacy_id), paracetamol.name, barcode=BARCODE)
    make_receipt(owner, [{"product": paracetamol, "quantity": 5}])
    make_receipt(other_owner, [{"product": theirs, "quantity": 900}])

    assert get(client, owner, f"/products/barcode/{BARCODE}")["quantity_on_hand"] == 5
    assert get(client, other_owner, f"/products/barcode/{BARCODE}")["quantity_on_hand"] == 900
    assert [item["quantity_on_hand"] for item in get(client, owner, "/products")["items"]] == [5]


def test_new_routes_need_a_login(client, paracetamol):
    for path in (f"/api/v1/products/{paracetamol.id}/batches", "/api/v1/stock/movements"):
        assert_unauthorized(client.get(path))


def test_ledger_is_for_owners_and_managers(client, owner, manager, staff):
    assert_error(client.get("/api/v1/stock/movements", headers=headers_for(staff)), 403, "forbidden")
    for user in (owner, manager):
        assert get(client, user, "/stock/movements")["items"] == []


# --- The ledger ------------------------------------------------------------------------------------------


def ledger(client, user, **params):
    return get(client, user, "/stock/movements", **params)


def test_ledger_row(client, owner, manager, paracetamol, make_receipt, add_movement):
    receipt = make_receipt(manager, [{"product": paracetamol, "quantity": 50}])
    batch_id = receipt["lines"][0]["batch_id"]
    add_movement(batch_id, paracetamol.id, owner.pharmacy_id, owner.id, "adjusted", -2, reason="Counted 48")

    page = ledger(client, owner)

    assert (page["total"], page["limit"], page["offset"]) == (2, 20, 0)
    adjusted, received = page["items"]
    same = {
        "product_id": str(paracetamol.id),
        "product_name": "Paracetamol 500 mg Tablets",
        "batch_id": str(batch_id),
        "batch_number": "PA2611",
    }
    assert {k: v for k, v in received.items() if k not in ("id", "created_at")} == same | {
        "movement_type": "received",
        "quantity": 50,
        "reason": None,
        "receipt_id": str(receipt["id"]),
        "created_by": {"id": str(manager.id), "full_name": "Musa Manager"},
    }
    assert {k: v for k, v in adjusted.items() if k not in ("id", "created_at")} == same | {
        "movement_type": "adjusted",
        "quantity": -2,
        "reason": "Counted 48",
        "receipt_id": None,
        "created_by": {"id": str(owner.id), "full_name": "Ada Owner"},
    }
    assert datetime.fromisoformat(received["created_at"]).tzinfo is not None


@pytest.fixture
def dated_ledger(owner, paracetamol, make_receipt, add_movement):
    """One batch with a movement on each side of both ends of 10 June 2026 in
    Lagos (UTC+1), where that day runs from 23:00 UTC on the 9th to 23:00 UTC
    on the 10th. The quantity identifies each movement."""
    batch_id = make_receipt(owner, [{"product": paracetamol, "quantity": 100}])["lines"][0]["batch_id"]
    for quantity, created_at in [
        (-1, datetime(2026, 6, 9, 22, 59, 59, 999999, tzinfo=UTC)),
        (-2, datetime(2026, 6, 9, 23, 0, tzinfo=UTC)),
        (-3, datetime(2026, 6, 10, 22, 59, 59, 999999, tzinfo=UTC)),
        (-4, datetime(2026, 6, 10, 23, 0, tzinfo=UTC)),
    ]:
        add_movement(batch_id, paracetamol.id, owner.pharmacy_id, owner.id, "sold", quantity, created_at=created_at)


@pytest.mark.parametrize(
    "params, expected",
    [
        ({"from_date": "2026-06-10", "to_date": "2026-06-10"}, [-3, -2]),
        ({"to_date": "2026-06-09"}, [-1]),
        ({"to_date": "2026-06-10"}, [-3, -2, -1]),
        ({"from_date": "2026-06-11", "to_date": "2026-06-30"}, [-4]),
        ({"from_date": "2026-06-10", "movement_type": "sold"}, [-4, -3, -2]),
        ({"from_date": "2026-06-12", "to_date": "2026-06-12"}, []),
        # The first and last dates there are
        ({"from_date": "0001-01-01", "to_date": "9999-12-31"}, [100, -4, -3, -2, -1]),
    ],
)
def test_ledger_dates_are_whole_days_in_lagos(client, owner, dated_ledger, params, expected):
    page = ledger(client, owner, **params)

    assert [item["quantity"] for item in page["items"]] == expected
    assert page["total"] == len(expected)


def test_receipt_dates_also_accept_the_last_date_there_is(client, owner, paracetamol, make_receipt):
    make_receipt(owner, [{"product": paracetamol, "quantity": 1}])

    assert get(client, owner, "/stock/receipts", received_from="0001-01-01", received_to="9999-12-31")["total"] == 1


def test_ledger_dates_the_wrong_way_round_are_422(client, owner):
    response = client.get(
        "/api/v1/stock/movements",
        params={"from_date": "2026-06-11", "to_date": "2026-06-10"},
        headers=headers_for(owner),
    )

    assert assert_error(response, 422, "validation_error")["details"] == [
        {"location": "query", "field": "to_date", "message": "to_date can't be before from_date"}
    ]


def test_ledger_sorting_and_paging(client, owner, dated_ledger):
    newest_first = [100, -4, -3, -2, -1]

    assert [item["quantity"] for item in ledger(client, owner)["items"]] == newest_first
    assert [item["quantity"] for item in ledger(client, owner, sort="created_at")["items"]] == newest_first[::-1]
    second = ledger(client, owner, limit=2, offset=2)
    assert [item["quantity"] for item in second["items"]] == [-3, -2]
    assert second["total"] == 5


def test_ledger_rows_from_the_same_moment_are_ordered_by_id(client, owner, paracetamol, make_receipt):
    # One receipt's movements all share created_at
    make_receipt(owner, [{"product": paracetamol, "quantity": 1, "batch_number": f"B{n}"} for n in range(9)])

    whole = [item["id"] for item in ledger(client, owner)["items"]]
    paged = [item["id"] for offset in (0, 3, 6) for item in ledger(client, owner, limit=3, offset=offset)["items"]]
    assert whole == sorted(whole) == paged


def test_ledger_filters(client, owner, paracetamol, amoxicillin, make_receipt, add_movement):
    receipt = make_receipt(
        owner,
        [
            {"product": paracetamol, "quantity": 10, "batch_number": "P1"},
            {"product": paracetamol, "quantity": 20, "batch_number": "P2"},
            {"product": amoxicillin, "quantity": 30, "batch_number": "A1"},
        ],
    )
    p1 = receipt["lines"][0]["batch_id"]
    add_movement(p1, paracetamol.id, owner.pharmacy_id, owner.id, "sold", -4)

    def quantities(**params):
        return sorted(item["quantity"] for item in ledger(client, owner, **params)["items"])

    assert quantities() == [-4, 10, 20, 30]
    assert quantities(product_id=paracetamol.id) == [-4, 10, 20]
    assert quantities(batch_id=p1) == [-4, 10]
    assert quantities(movement_type="sold") == [-4]
    assert quantities(movement_type="received", batch_id=p1) == [10]
    # A batch of a different product: both filters apply
    assert quantities(product_id=amoxicillin.id, batch_id=p1) == []


@pytest.mark.parametrize(
    "params",
    [
        {"movement_type": "stolen"},
        {"product_id": "not-an-id"},
        {"from_date": "10/06/2026"},
        {"sort": "quantity"},
        {"limit": 101},
    ],
)
def test_bad_ledger_parameters_are_422(client, owner, params):
    response = client.get("/api/v1/stock/movements", params=params, headers=headers_for(owner))

    assert_error(response, 422, "validation_error")


def test_ledger_never_shows_another_pharmacys_rows(client, owner, other_owner, paracetamol, make_receipt):
    receipt = make_receipt(owner, [{"product": paracetamol, "quantity": 50}])
    batch_id = receipt["lines"][0]["batch_id"]

    for params in (
        {},
        {"product_id": paracetamol.id},
        {"batch_id": batch_id},
        {"product_id": paracetamol.id, "batch_id": batch_id},
        {"movement_type": "received"},
        {"from_date": "2000-01-01", "to_date": "2100-01-01"},
    ):
        assert ledger(client, other_owner, **params) == {"items": [], "total": 0, "limit": 20, "offset": 0}
    # The owner's own list has the row, so the filters above had something to find
    assert ledger(client, owner, product_id=paracetamol.id, batch_id=batch_id)["total"] == 1


def test_ledger_uses_the_same_queries_for_1_or_50_rows(client, engine, owner, pharmacy, make_product, make_receipt):
    # 50 different products and batches, so loading names row by row would show up
    products = [make_product(pharmacy, f"Product {n:02d}") for n in range(50)]
    make_receipt(owner, [{"product": product, "quantity": 1} for product in products])

    with statements_about(engine) as for_one:
        assert len(ledger(client, owner, limit=1)["items"]) == 1
    with statements_about(engine) as for_fifty:
        assert len({item["product_name"] for item in ledger(client, owner, limit=50)["items"]}) == 50

    assert len(for_one) == len(for_fifty)


# --- Docs ---------------------------------------------------------------------------------------------------


def test_docs_show_both_batch_shapes():
    operation = app.openapi()["paths"]["/api/v1/products/{product_id}/batches"]["get"]
    content = operation["responses"]["200"]["content"]["application/json"]

    owners, staff = (content["examples"][name]["value"]["items"] for name in ("owner_or_manager", "staff"))
    assert [set(with_cost) - set(without) for with_cost, without in zip(owners, staff, strict=True)] == [
        {"unit_cost_kobo"},
        {"unit_cost_kobo"},
    ]
    assert len(content["schema"]["anyOf"]) == 2
