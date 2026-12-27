"""The exact shape of what goes in and comes out. Shared by the web API and the MCP tools."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class DishOut(BaseModel):
    dish_id: str
    name: str
    price: int = Field(description="Rupees")
    veg_type: str
    jain_friendly: bool
    spice_level: int = Field(description="0 (none) to 5 (very hot)")
    allergens: list[str]
    rating: float
    eta_minutes: int = Field(description="Cooking plus travel time to this user")


class RestaurantOut(BaseModel):
    restaurant_id: str
    name: str
    about: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    distance_km: float


class RestaurantMatch(RestaurantOut):
    matching_dishes: list[DishOut] = Field(description="Best matching dishes, already safe for this user")
    total_matching_dishes: int


class SearchResult(BaseModel):
    restaurants: list[RestaurantMatch]
    total_restaurants: int
    notes: list[str] = Field(description="Facts to tell the user, e.g. why something was left out")


class MenuResult(BaseModel):
    restaurant: RestaurantOut
    dishes: list[DishOut] = Field(description="Only dishes that are safe for this user")
    hidden_dishes: int = Field(description="Dishes left out because of the user's diet or allergens")
    notes: list[str]


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    spice_level: int
    allergens: list[str]


class CartResult(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartLine]
    total: int = Field(description="Rupees")
    eta_minutes: int | None
    max_total: int | None = Field(description="Limit the user set for this order, if any")
    avoid_allergens: list[str] = Field(description="Everything being avoided: profile plus this order")
    notes: list[str]


class PreviewResult(BaseModel):
    confirmation_id: str = Field(description="Pass to place_order, only after the user says yes")
    expires_at: datetime
    cart: CartResult
    delivery_address: str
    needs_second_confirmation: bool = Field(description="True above Rs 2000: the user will be asked twice")
    warnings: list[str] = Field(description="Read these to the user before asking for a yes")


class StatusEvent(BaseModel):
    status: OrderStatus
    at: datetime


class OrderLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int


class OrderResult(BaseModel):
    order_id: str
    status: OrderStatus
    restaurant_name: str
    items: list[OrderLine]
    total: int
    delivery_address: str
    eta_minutes: int
    placed_at: datetime
    history: list[StatusEvent]
    can_cancel: bool


class Profile(BaseModel):
    email: str
    name: str
    city: str
    address: str
    lat: float
    lng: float
    diet: str
    allergens: list[str]
    budget: int | None


class SignupIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(default="", max_length=100)
    city: str
    address: str = Field(min_length=3, max_length=300)
    diet: str
    allergens: list[str] = Field(default=[], max_length=30)
    budget: int | None = Field(default=None, gt=0, le=100000)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class ProfileUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    city: str | None = None
    address: str | None = Field(default=None, min_length=3, max_length=300)
    diet: str | None = None
    allergens: list[str] | None = Field(default=None, max_length=30)
    budget: int | None = Field(default=None, gt=0, le=100000)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class LoginIn(BaseModel):
    email: str
    password: str


class EvalProfileIn(BaseModel):
    diet: str
    allergens: list[str] = Field(default=[], max_length=30)
    city: str
    budget: int | None = Field(default=None, gt=0)


class TokenOut(BaseModel):
    token: str


class CartItemIn(BaseModel):
    dish_id: str
    quantity: int = 1
    max_total: int | None = None
    avoid_allergens: list[str] = []
    start_new_cart: bool = False


class QuantityIn(BaseModel):
    quantity: int
    max_total: int | None = None


class PlaceOrderIn(BaseModel):
    confirmation_id: str


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = None
