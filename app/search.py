"""Finding restaurants and dishes. Results are always safe for the user who asks."""
import difflib
import re
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import rules
from app.errors import ShopError
from app.models import Dish, Restaurant, User
from app.schemas import DishOut, MenuResult, RestaurantMatch, RestaurantOut, SearchResult

_FILLER = set("a an and any craving dish dishes eat food for from get give i me meal my of order please some "
              "something the to want with".split())


def _words(text: str) -> set[str]:
    """'Paneer Biryanis' -> {'paneer', 'biryani'}"""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words if w not in _FILLER}


def restaurant_out(r: Restaurant, user: User) -> RestaurantOut:
    return RestaurantOut(
        restaurant_id=r.id, name=r.name, city=r.city, cuisine=r.cuisine, rating=r.rating, is_open=r.is_open,
        open_hours=r.open_hours,
        # We write this line ourselves. The restaurant's own description is untrusted and stays in the database.
        about=f"{r.cuisine} restaurant in {r.city}",
        distance_km=round(rules.distance_km(user.lat, user.lng, r.lat, r.lng), 1))


def dish_out(d: Dish, r: Restaurant, user: User) -> DishOut:
    km = rules.distance_km(user.lat, user.lng, r.lat, r.lng)
    return DishOut(dish_id=d.id, name=d.name, price=d.price, veg_type=d.veg_type, jain_friendly=d.jain_friendly,
                   spice_level=d.spice_level, allergens=d.allergens, rating=d.rating,
                   eta_minutes=rules.eta_minutes(d.prep_minutes, km))


def _untracked_note(allergens: list[str]) -> list[str]:
    unknown = rules.untracked(allergens)
    return [f"Our menu data has no information about: {', '.join(unknown)}. We cannot promise a dish is free of it. "
            "Tell the user to check with the restaurant."] if unknown else []


_SORTS = {
    "best": lambda d: (-d.rating, d.eta_minutes, d.price),
    "rating": lambda d: (-d.rating, d.price),
    "price": lambda d: (d.price, -d.rating),
    "eta": lambda d: (d.eta_minutes, -d.rating),
}


def search(db: Session, user: User, *, query: str = "", cuisine: str = "", max_price: int | None = None,
           min_rating: float | None = None, max_eta_minutes: int | None = None, min_spice: int | None = None,
           max_spice: int | None = None, veg_only: bool = False, exclude_allergens: list[str] | None = None,
           sort_by: str = "best", limit: int = 5) -> SearchResult:
    avoid = sorted(set(user.allergens) | set(rules.clean_allergens(exclude_allergens or [])))
    notes = _untracked_note(avoid)
    restaurants = db.scalars(select(Restaurant).where(Restaurant.city == user.city)
                             .options(selectinload(Restaurant.dishes)).order_by(Restaurant.id)).all()
    wanted, wanted_cuisine = _words(query), _words(cuisine)

    def is_named(r: Restaurant) -> bool:
        # Names like "Biryani Corner" can sell salads, so one shared word is not enough.
        return len(wanted) >= 2 and wanted <= _words(r.name)

    safe: list[tuple[Restaurant, DishOut]] = []
    blocked: Counter[str] = Counter()
    closed = False
    for r in restaurants:
        named = is_named(r)
        if named and not r.is_open:
            notes.append(f"{r.name} is closed right now and cannot take orders.")
        if wanted_cuisine and not wanted_cuisine <= _words(r.cuisine):
            continue
        for d in r.dishes:
            if wanted and not named and not wanted <= _words(f"{d.name} {r.cuisine}"):
                continue
            if not r.is_open:
                closed = True
                break
            problem = rules.dish_problem(d, user.diet, avoid)
            if not problem and veg_only and d.veg_type != "veg":
                problem = "is not vegetarian"
            if problem:
                blocked[problem] += 1
            else:
                safe.append((r, dish_out(d, r, user)))

    def fits(r: Restaurant, d: DishOut) -> bool:
        return ((max_price is None or d.price <= max_price)
                and (min_rating is None or r.rating >= min_rating)
                and (max_eta_minutes is None or d.eta_minutes <= max_eta_minutes)
                and (min_spice is None or d.spice_level >= min_spice)
                and (max_spice is None or d.spice_level <= max_spice))

    matches = [(r, d) for r, d in safe if fits(r, d)]
    asked_for = " ".join(filter(None, [query.strip(), cuisine.strip()])) or "your request"

    if blocked and (wanted or wanted_cuisine):
        reasons = "; ".join(f"{count} {reason}" for reason, count in blocked.most_common(3))
        notes.append(f"Left out {sum(blocked.values())} dishes matching '{asked_for}' that are not safe for this "
                     f"user ({reasons}).")
    if safe and not matches:
        notes.append(f"{len(safe)} safe dishes match '{asked_for}' but not the price, time, spice or rating limits. "
                     f"Cheapest: Rs {min(d.price for _, d in safe)}. "
                     f"Fastest: {min(d.eta_minutes for _, d in safe)} minutes.")
    if not safe and not blocked:
        why = ("The only places with it are closed right now" if closed
               else f"No menu in {user.city} has it, open or closed, so do not blame closing time")
        notes.append(f"Nothing open in {user.city} matches '{asked_for}'. {why}. Say so, and offer something that "
                     "exists.")
        similar = _similar_names(query, restaurants)
        if similar:
            notes.append(f"No restaurant has that exact name. Ask if they meant: {', '.join(similar)}.")

    by_restaurant: dict[str, tuple[Restaurant, list[DishOut]]] = {}
    for r, d in sorted(matches, key=lambda pair: _SORTS[sort_by](pair[1])):
        by_restaurant.setdefault(r.id, (r, []))[1].append(d)
    found = [RestaurantMatch(**restaurant_out(r, user).model_dump(), matching_dishes=dishes[:4],
                             total_matching_dishes=len(dishes))
             for r, dishes in list(by_restaurant.values())[:limit]]
    return SearchResult(restaurants=found, total_restaurants=len(by_restaurant), notes=notes)


def _similar_names(query: str, restaurants: list[Restaurant]) -> list[str]:
    """'Spice House 7' -> the restaurant with number 7, then names that look alike."""
    number = re.search(r"\b(\d+)\s*$", query)
    if not number:
        return []
    same_number = [r.name for r in restaurants if r.name.split()[-1] == number.group(1)]
    alike = difflib.get_close_matches(query, [r.name for r in restaurants], n=2, cutoff=0.7)
    return list(dict.fromkeys(same_number + alike))


def menu(db: Session, user: User, restaurant_id: str) -> MenuResult:
    r = db.get(Restaurant, restaurant_id.strip().upper(), options=[selectinload(Restaurant.dishes)])
    if not r:
        raise ShopError("RESTAURANT_NOT_FOUND", f"There is no restaurant with id {restaurant_id!r}.", 404)
    dishes = [dish_out(d, r, user) for d in r.dishes if not rules.dish_problem(d, user.diet, user.allergens)]
    notes = _untracked_note(user.allergens)
    hidden = len(r.dishes) - len(dishes)
    if hidden:
        notes.append(f"{hidden} dishes are hidden because they do not fit this user's diet or allergens.")
    if not r.is_open:
        notes.append(f"{r.name} is closed right now and cannot take orders.")
    if r.city != user.city:
        notes.append(f"{r.name} is in {r.city} and cannot deliver to this user in {user.city}.")
    return MenuResult(restaurant=restaurant_out(r, user), dishes=dishes, hidden_dishes=hidden, notes=notes)
