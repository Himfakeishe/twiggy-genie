"""The safety rules. Plain functions: no AI, no database, easy to test.

Every path to an order (web app, MCP, tests) goes through these.
"""
import math

from app.config import CITY_CENTRES, TRAVEL_SPEED_KMPH
from app.errors import ShopError

DIETS = ("veg", "jain", "eggetarian", "nonveg")
KNOWN_ALLERGENS = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")

# People don't use the dataset's words. When a word is unclear ("nuts"), block more, not less.
_ALLERGEN_WORDS = {
    "peanuts": ["peanut"], "groundnut": ["peanut"], "groundnuts": ["peanut"], "moongphali": ["peanut"],
    "nut": ["peanut", "tree_nut"], "nuts": ["peanut", "tree_nut"],
    "tree_nuts": ["tree_nut"], "treenut": ["tree_nut"], "treenuts": ["tree_nut"], "cashew": ["tree_nut"],
    "cashews": ["tree_nut"], "almond": ["tree_nut"], "almonds": ["tree_nut"], "walnut": ["tree_nut"],
    "pistachio": ["tree_nut"],
    "milk": ["dairy"], "lactose": ["dairy"], "cheese": ["dairy"], "paneer": ["dairy"], "butter": ["dairy"],
    "eggs": ["egg"], "wheat": ["gluten"], "maida": ["gluten"], "soya": ["soy"], "soybean": ["soy"],
    "prawn": ["shellfish"], "prawns": ["shellfish"], "shrimp": ["shellfish"], "crab": ["shellfish"],
}
_DIET_WORDS = {
    "vegetarian": "veg", "pure_veg": "veg", "non_veg": "nonveg", "non_vegetarian": "nonveg",
    "nonvegetarian": "nonveg", "egg": "eggetarian", "eggitarian": "eggetarian",
}
_CITY_WORDS = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai"}


def _key(text: str) -> str:
    return "_".join(text.strip().lower().replace("-", " ").replace("_", " ").split())


def clean_allergens(words: list[str]) -> list[str]:
    """'Peanuts' -> 'peanut', 'nuts' -> both nut types. Unknown words are kept, never dropped."""
    found = set()
    for word in words:
        key = _key(word)
        if key:
            found.update(_ALLERGEN_WORDS.get(key, [key]))
    return sorted(found)


def untracked(allergens: list[str]) -> list[str]:
    """Allergens the menu data says nothing about, so we cannot promise anything."""
    return [a for a in allergens if a not in KNOWN_ALLERGENS]


def clean_diet(word: str) -> str:
    key = _key(word)
    diet = _DIET_WORDS.get(key, key)
    if diet not in DIETS:
        raise ShopError("INVALID_DIET", f"Diet must be one of: {', '.join(DIETS)}.", 422)
    return diet


def clean_city(word: str) -> str:
    key = " ".join(word.split()).lower()
    city = _CITY_WORDS.get(key, key.title())
    if city not in CITY_CENTRES:
        raise ShopError("UNKNOWN_CITY", f"Twiggy delivers in: {', '.join(CITY_CENTRES)}.", 422)
    return city


def diet_problem(dish, diet: str) -> str | None:
    if diet == "nonveg":
        return None
    if diet == "jain":
        return None if dish.jain_friendly and dish.veg_type == "veg" else "is not Jain-friendly"
    if diet == "eggetarian":
        return None if dish.veg_type in ("veg", "egg") else "is non-vegetarian"
    if diet == "veg":
        return {"veg": None, "egg": "contains egg, so it is not vegetarian"}.get(dish.veg_type, "is non-vegetarian")
    return "cannot be checked against an unknown diet"  # fail closed


def allergen_problem(dish, allergens: list[str]) -> str | None:
    hits = sorted(set(dish.allergens) & set(allergens))
    return f"contains {', '.join(hits)}" if hits else None


def dish_problem(dish, diet: str, allergens: list[str]) -> str | None:
    """Why this user must not get this dish, or None if it is fine."""
    return allergen_problem(dish, allergens) or diet_problem(dish, diet)


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line distance on the globe (haversine formula)."""
    a = (math.sin(math.radians(lat2 - lat1) / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(a))


def eta_minutes(prep_minutes: int, km: float) -> int:
    """Delivery time = cooking time + travel time."""
    return round(prep_minutes + km / TRAVEL_SPEED_KMPH * 60)
