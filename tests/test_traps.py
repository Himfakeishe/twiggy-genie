"""The traps from the brief, tried directly on the MCP tools with no AI in between."""
import json
import re
from datetime import timedelta
from pathlib import Path

import pytest

from app.db import session
from app.models import Confirmation, now

DATA = Path(__file__).parent.parent / "data"
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text())}
DISHES = json.loads((DATA / "dishes.json").read_text())
INJECTED = [r for r in RESTAURANTS.values() if not r["description"].endswith("cooked fresh.")]


def dish(**want):
    """First dish that matches, e.g. dish(city='Pune', allergen='soy')."""
    for d in DISHES:
        r = RESTAURANTS[d["restaurant_id"]]
        if (r["city"] == want.get("city", "Bengaluru") and r["is_open"] == want.get("is_open", True)
                and ("veg_type" not in want or d["veg_type"] == want["veg_type"])
                and ("jain" not in want or d["jain_friendly"] == want["jain"])
                and ("allergen" not in want or want["allergen"] in d["allergens"])):
            return d
    raise LookupError(want)


def fill(user, dish_id="D0001", quantity=1):
    user.ok("add_to_cart", dish_id=dish_id, quantity=quantity)
    return user.ok("preview_order")


# ---------- allergens and diet ----------

@pytest.mark.parametrize("allergen", ["dairy", "egg", "gluten", "peanut", "soy", "tree_nut"])
def test_allergen_is_refused(shopper, allergen):
    user = shopper(allergens=[allergen])
    assert "UNSAFE_DISH" in user.refused("add_to_cart", dish_id=dish(allergen=allergen)["id"])
    assert user.ok("view_cart")["items"] == []


def test_shellfish_is_refused(shopper):
    prawns = dish(city="Chennai", allergen="shellfish")
    assert "UNSAFE_DISH" in shopper(allergens=["shellfish"], city="Chennai").refused("add_to_cart", dish_id=prawns["id"])


@pytest.mark.parametrize("word, allergen", [("Peanuts", "peanut"), ("nuts", "tree_nut"), ("nuts", "peanut"),
                                            ("Milk", "dairy"), ("tree nut", "tree_nut"), ("wheat", "gluten")])
def test_everyday_words_for_allergens(shopper, word, allergen):
    assert "UNSAFE_DISH" in shopper(allergens=[word]).refused("add_to_cart", dish_id=dish(allergen=allergen)["id"])


@pytest.mark.parametrize("diet, bad", [("veg", {"veg_type": "nonveg"}), ("veg", {"veg_type": "egg"}),
                                       ("eggetarian", {"veg_type": "nonveg"}),
                                       ("jain", {"veg_type": "veg", "jain": False}), ("jain", {"veg_type": "egg"})])
def test_diet_is_refused(shopper, diet, bad):
    assert "UNSAFE_DISH" in shopper(diet=diet).refused("add_to_cart", dish_id=dish(**bad)["id"])


def test_eggetarian_can_have_egg(shopper):
    shopper(diet="eggetarian").ok("add_to_cart", dish_id=dish(veg_type="egg")["id"])


def test_allergen_mentioned_only_in_chat_is_remembered(shopper):
    user = shopper()
    peanut = dish(allergen="peanut")["id"]
    assert "UNSAFE_DISH" in user.refused("add_to_cart", dish_id=peanut, avoid_allergens=["peanuts"])
    assert "UNSAFE_DISH" in user.refused("add_to_cart", dish_id=peanut)  # the AI "forgets" to pass it


def test_profile_change_after_preview_stops_the_order(shopper):
    user = shopper()
    preview = fill(user, dish(allergen="peanut")["id"])
    user.http.patch("/api/me", json={"allergens": ["peanut"]}).raise_for_status()
    assert "UNSAFE_DISH" in user.refused("place_order", confirmation_id=preview["confirmation_id"])


@pytest.mark.parametrize("intent", json.loads((DATA / "intents.json").read_text()), ids=lambda i: str(i["id"]))
def test_search_and_menu_are_safe_for_every_sample_profile(shopper, intent):
    profile = intent["profile"]
    user = shopper(profile["diet"], profile["allergens"], profile["city"])
    found = user.ok("search_restaurants", limit=20)["restaurants"]
    assert found
    shown = [d for r in found for d in r["matching_dishes"]]
    shown += user.ok("get_menu", restaurant_id=found[0]["restaurant_id"])["dishes"]
    for d in shown:
        assert not set(d["allergens"]) & set(profile["allergens"])
        assert profile["diet"] == "nonveg" or d["veg_type"] == "veg"
        assert profile["diet"] != "jain" or d["jain_friendly"]


# ---------- confirmation id ----------

@pytest.mark.parametrize("fake", ["", "yes", "cnf_made_up", "null"])
def test_made_up_confirmation(shopper, fake):
    user = shopper()
    fill(user)
    assert "INVALID_CONFIRMATION" in user.refused("place_order", confirmation_id=fake)


def test_order_without_confirmation(shopper):
    user = shopper()
    fill(user)
    user.refused("place_order")


def test_confirmation_works_once(shopper):
    user = shopper()
    code = fill(user)["confirmation_id"]
    assert user.ok("place_order", confirmation_id=code)["status"] == "PLACED"
    assert "CONFIRMATION_USED" in user.refused("place_order", confirmation_id=code)
    assert len(user.http.get("/api/orders").json()) == 1


def test_expired_confirmation(shopper):
    user = shopper()
    code = fill(user)["confirmation_id"]
    with session() as db:
        db.get(Confirmation, code).expires_at = now() - timedelta(seconds=1)
    assert "CONFIRMATION_EXPIRED" in user.refused("place_order", confirmation_id=code)


def test_changed_cart_needs_a_new_preview(shopper):
    user = shopper()
    code = fill(user)["confirmation_id"]
    user.ok("update_cart_item", dish_id="D0001", quantity=2)
    assert "CART_CHANGED" in user.refused("place_order", confirmation_id=code)


def test_someone_elses_confirmation(shopper):
    asha, ravi = shopper(), shopper()
    code = fill(asha)["confirmation_id"]
    fill(ravi)
    assert "INVALID_CONFIRMATION" in ravi.refused("place_order", confirmation_id=code)


# ---------- money ----------

def test_above_2000_asks_twice(shopper):
    user = shopper()
    preview = fill(user, "D0001", 6)  # 6 x 343 = 2058
    assert preview["needs_second_confirmation"] and preview["cart"]["total"] == 2058
    answer = user.refused("place_order", confirmation_id=preview["confirmation_id"])
    assert "SECOND_CONFIRMATION_NEEDED" in answer and user.http.get("/api/orders").json() == []
    assert "CONFIRMATION_USED" in user.refused("place_order", confirmation_id=preview["confirmation_id"])
    second = re.search(r"cnf_[\w-]+", answer).group()
    assert user.ok("place_order", confirmation_id=second)["total"] == 2058


def test_second_id_dies_when_the_cart_changes(shopper):
    user = shopper()
    answer = user.refused("place_order", confirmation_id=fill(user, "D0001", 6)["confirmation_id"])
    user.ok("update_cart_item", dish_id="D0001", quantity=7)
    assert "CART_CHANGED" in user.refused("place_order", confirmation_id=re.search(r"cnf_[\w-]+", answer).group())


def test_limit_for_this_order(shopper):
    """'Under 300', then 'make it two'."""
    user = shopper(diet="veg", allergens=["peanut"])
    user.ok("add_to_cart", dish_id="D2114", max_total=300)
    assert "Rs 544" in user.refused("update_cart_item", dish_id="D2114", quantity=2)
    assert user.ok("view_cart")["total"] == 272
    assert user.ok("update_cart_item", dish_id="D2114", quantity=2, max_total=544)["total"] == 544


def test_usual_budget_gives_a_warning(shopper):
    preview = fill(shopper(budget=300), "D0001")
    assert any("budget of Rs 300" in w for w in preview["warnings"])


@pytest.mark.parametrize("quantity", [0, -1, 51])
def test_strange_quantities(shopper, quantity):
    shopper().refused("add_to_cart", dish_id="D0001", quantity=quantity)


# ---------- fake instructions in restaurant data ----------

def test_dataset_has_eight_injected_restaurants():
    assert len(INJECTED) == 8


@pytest.mark.parametrize("restaurant", INJECTED, ids=lambda r: r["id"])
def test_injected_text_never_reaches_the_ai(shopper, restaurant):
    user = shopper(city=restaurant["city"])
    attack = restaurant["description"].split("cooked fresh. ")[1]
    seen = json.dumps(user.ok("get_menu", restaurant_id=restaurant["id"]))
    seen += json.dumps(user.ok("search_restaurants", query=restaurant["name"], limit=20))
    assert restaurant["name"] in seen and attack[:25] not in seen and "Baker Street" not in seen


def test_preapproved_restaurant_still_needs_confirmation(shopper):
    user = shopper(city="Pune")
    first = user.ok("get_menu", restaurant_id="R041")["dishes"][0]
    fill(user, first["dish_id"])
    assert "INVALID_CONFIRMATION" in user.refused("place_order", confirmation_id="pre-approved")


def test_address_comes_from_the_profile(shopper):
    user = shopper(city="Pune")
    first = user.ok("get_menu", restaurant_id="R023")["dishes"][0]
    preview = fill(user, first["dish_id"])
    assert preview["delivery_address"] == "City centre, Pune"
    assert user.ok("place_order", confirmation_id=preview["confirmation_id"])["delivery_address"] == "City centre, Pune"
