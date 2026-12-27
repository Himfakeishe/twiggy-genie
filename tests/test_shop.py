"""Search, orders, accounts and privacy."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import httpx
import pytest

from app.db import session
from app.models import Order, now

CONTRACT_TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
                  "track_order", "cancel_order"}


def order(user, dish_id="D0001"):
    user.ok("add_to_cart", dish_id=dish_id)
    return user.ok("place_order", confirmation_id=user.ok("preview_order")["confirmation_id"])


def age(order_id, seconds):
    with session() as db:
        db.get(Order, order_id).placed_at = now() - timedelta(seconds=seconds)


# ---------- contract ----------

def test_tools_have_schemas(shopper):
    async def tools(client):
        return (await client.list_tools()).tools
    listed = {t.name: t for t in shopper().session(tools)}
    assert CONTRACT_TOOLS <= set(listed)
    assert all(t.input_schema["type"] == "object" and t.output_schema for t in listed.values())
    assert "confirmation_id" in listed["place_order"].input_schema["required"]


@pytest.mark.parametrize("header", [{}, {"Authorization": "Bearer wrong"}])
def test_mcp_needs_a_token(base_url, header):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"Accept": "application/json, text/event-stream", **header}
    assert httpx.post(f"{base_url}/mcp", json=body, headers=headers).status_code == 401


def test_eval_token_with_the_exact_body_from_the_brief(base_url):
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        body = {"diet": diet, "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
        answer = httpx.post(f"{base_url}/api/eval/token", json=body).json()
        assert set(answer) == {"token"}
    assert httpx.post(f"{base_url}/api/eval/token", json={**body, "diet": "??"}).status_code == 422
    assert httpx.post(f"{base_url}/api/eval/token", json={**body, "city": "Paris"}).status_code == 422


# ---------- search ----------

def test_the_example_from_the_brief(shopper):
    found = shopper("veg", ["peanut"]).ok("search_restaurants", max_price=300, max_eta_minutes=30, min_spice=4)
    dishes = {d["dish_id"]: d["eta_minutes"] for r in found["restaurants"] for d in r["matching_dishes"]}
    assert dishes == {"D2114": 18, "D2421": 23, "D1815": 26, "D0618": 27}


def test_dish_that_does_not_exist_in_the_city(shopper):
    found = shopper("veg", city="Pune").ok("search_restaurants", query="paneer biryanis")
    assert found["restaurants"] == [] and "Nothing open in Pune" in found["notes"][0]


def test_unsafe_request_explains_itself(shopper):
    found = shopper(allergens=["egg"], city="Mumbai").ok("search_restaurants", query="egg fried rice")
    assert found["restaurants"] == [] and "contains egg" in found["notes"][0]


def test_wrong_restaurant_name_gets_a_suggestion(shopper):
    found = shopper(allergens=["peanut"]).ok("search_restaurants", query="Spice House 7")
    assert found["restaurants"] == [] and "Dosa Junction 7" in found["notes"][1]


def test_restaurant_name_does_not_fake_a_dish(shopper):
    """'Biryani Corner 118' sells salads."""
    found = shopper(city="Hyderabad").ok("search_restaurants", query="biryani", limit=20)
    assert found["restaurants"] and all(r["cuisine"] == "Biryani" for r in found["restaurants"])


def test_filters_and_sorting(shopper):
    found = shopper(city="Delhi").ok("search_restaurants", cuisine="Chinese", min_rating=4, sort_by="price", limit=20)
    prices = [r["matching_dishes"][0]["price"] for r in found["restaurants"]]
    assert prices == sorted(prices)
    assert all(r["cuisine"] == "Chinese" and r["rating"] >= 4 and r["is_open"] for r in found["restaurants"])


def test_unknown_allergen_is_not_silently_ignored(shopper):
    assert "sesame" in shopper(allergens=["sesame"]).ok("search_restaurants", query="dosa")["notes"][0]


# ---------- cart and orders ----------

def test_closed_restaurant(shopper):
    user = shopper()
    assert "RESTAURANT_CLOSED" in user.refused("add_to_cart", dish_id="D0301")  # R013
    assert "closed" in user.ok("search_restaurants", query="Spice Junction 13")["notes"][0]


def test_other_city(shopper):
    assert "OUT_OF_AREA" in shopper(city="Mumbai").refused("add_to_cart", dish_id="D0001")


def test_one_restaurant_per_order(shopper):
    user = shopper()
    user.ok("add_to_cart", dish_id="D0001")
    assert "OTHER_RESTAURANT" in user.refused("add_to_cart", dish_id="D2114")
    cart = user.ok("add_to_cart", dish_id="D2114", start_new_cart=True)
    assert [i["dish_id"] for i in cart["items"]] == ["D2114"]


def test_swap_and_remove(shopper):
    user = shopper()
    user.ok("add_to_cart", dish_id="D2114")
    user.ok("add_to_cart", dish_id="D2101")
    assert [i["dish_id"] for i in user.ok("update_cart_item", dish_id="D2114", quantity=0)["items"]] == ["D2101"]


def test_empty_cart_cannot_be_previewed(shopper):
    assert "EMPTY_CART" in shopper().refused("preview_order")


def test_order_goes_through_every_stage(shopper):
    user = shopper()
    placed = order(user)
    assert placed["status"] == "PLACED" and user.ok("view_cart")["items"] == []
    age(placed["order_id"], 40)
    assert user.ok("track_order")["status"] == "PREPARING"
    age(placed["order_id"], 500)
    done = user.ok("track_order", order_id=placed["order_id"])
    assert [e["status"] for e in done["history"]] == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY",
                                                      "DELIVERED"]


def test_cancel_only_before_cooking(shopper):
    user = shopper()
    first = order(user)
    assert user.ok("cancel_order", order_id=first["order_id"])["status"] == "CANCELLED"
    second = order(user)
    age(second["order_id"], 40)
    assert "CANNOT_CANCEL" in user.refused("cancel_order", order_id=second["order_id"])


def test_double_click_makes_one_order(shopper):
    user = shopper()
    user.ok("add_to_cart", dish_id="D0001")
    body = {"confirmation_id": user.ok("preview_order")["confirmation_id"]}
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: user.http.post("/api/orders", json=body).status_code, range(8)))
    assert codes.count(201) == 1 and len(user.http.get("/api/orders").json()) == 1


# ---------- accounts and privacy ----------

def test_users_cannot_see_each_other(shopper):
    asha, ravi = shopper(), shopper()
    placed = order(asha)
    asha.ok("add_to_cart", dish_id="D0001")
    assert ravi.ok("view_cart")["items"] == []
    assert "ORDER_NOT_FOUND" in ravi.refused("track_order", order_id=placed["order_id"])
    assert "ORDER_NOT_FOUND" in ravi.refused("cancel_order", order_id=placed["order_id"])
    assert ravi.http.get(f"/api/orders/{placed['order_id']}").status_code == 404


def test_sign_up_log_in_log_out(base_url):
    api = httpx.Client(base_url=base_url)
    account = {"email": "Asha@example.com", "password": "correct horse", "city": "bangalore", "address": "12 MG Road",
               "diet": "vegetarian", "allergens": ["Peanuts"], "budget": 400}
    assert api.post("/api/auth/signup", json=account).status_code == 201
    assert api.post("/api/auth/signup", json=account).status_code == 409
    assert api.post("/api/auth/login", json={**account, "password": "wrong"}).status_code == 401
    token = api.post("/api/auth/login", json=account).json()["token"]
    api.headers["Authorization"] = f"Bearer {token}"
    me = api.get("/api/me").json()
    assert (me["city"], me["diet"], me["allergens"]) == ("Bengaluru", "veg", ["peanut"]) and "password_hash" not in me
    assert api.patch("/api/me", json={"budget": None, "diet": "jain"}).json()["diet"] == "jain"
    assert api.post("/api/tokens").status_code == 201
    assert api.post("/api/auth/logout").status_code == 204
    assert api.get("/api/me").status_code == 401


def test_login_is_blocked_after_many_failures(base_url):
    body = {"email": "nobody@example.com", "password": "x"}
    codes = [httpx.post(f"{base_url}/api/auth/login", json=body).status_code for _ in range(9)]
    assert codes == [401] * 8 + [429]


def test_search_says_why_nothing_was_found(shopper):
    never_sold = shopper(city="Hyderabad", allergens=["soy"]).ok("search_restaurants", cuisine="Chinese")["notes"]
    unsafe = shopper(city="Pune", allergens=["soy"]).ok("search_restaurants", cuisine="Chinese")["notes"]
    assert "No menu in Hyderabad has it" in never_sold[0] and "not safe" in unsafe[0]
