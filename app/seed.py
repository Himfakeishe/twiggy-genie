"""Creates the tables and loads the dataset once."""
import json

from sqlalchemy import insert, select

from app.config import DATA_DIR
from app.db import Base, engine, session
from app.models import Dish, Restaurant


def _read(name: str) -> list[dict]:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def seed() -> None:
    Base.metadata.create_all(engine)
    with session() as db:
        if db.scalar(select(Restaurant.id).limit(1)):
            return
        restaurants = _read("restaurants.json")
        for row in restaurants:
            row["raw_description"] = row.pop("description")
        db.execute(insert(Restaurant), restaurants)
        db.execute(insert(Dish), _read("dishes.json"))


if __name__ == "__main__":
    seed()
    print("Database is ready.")
