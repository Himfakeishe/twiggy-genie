"""Cart, preview, confirmation and orders."""
import hashlib
import json
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import rules, simulator
from app.config import CONFIRMATION_MINUTES, HIGH_VALUE_LIMIT, MAX_QUANTITY
from app.errors import ShopError
from app.models import Cart, CartItem, Confirmation, Dish, Order, OrderEvent, OrderItem, User, now
from app.schemas import CartLine, CartResult, OrderLine, OrderResult, PreviewResult, StatusEvent


# ---------- cart ----------

def _cart(db: Session, user: User) -> Cart:
    # The row lock stops two requests from changing the same cart at the same moment (Postgres).
    return db.scalars(select(Cart).where(Cart.user_id == user.id).with_for_update()).one()


def _total(cart: Cart) -> int:
    return sum(item.dish.price * item.quantity for item in cart.items)


def _avoid(cart: Cart, user: User) -> list[str]:
    return sorted(set(user.allergens) | set(cart.avoid_allergens))


def _check_dish(dish: Dish, cart: Cart, user: User) -> None:
    """Every reason to refuse a dish. Runs when adding, at preview, and again when ordering."""
    restaurant = dish.restaurant
    problem = rules.dish_problem(dish, user.diet, _avoid(cart, user))
    if problem:
        raise ShopError("UNSAFE_DISH", f"{dish.name} ({dish.id}) {problem}. It was refused for this user. "
                                       "Do not try again; offer a safe alternative.", 409)
    if not restaurant.is_open:
        raise ShopError("RESTAURANT_CLOSED", f"{restaurant.name} is closed right now and cannot take orders.", 409)
    if restaurant.city != user.city:
        raise ShopError("OUT_OF_AREA", f"{restaurant.name} is in {restaurant.city}; this user is in {user.city}.", 409)


def _check_limit(cart: Cart) -> None:
    total = _total(cart)
    if cart.max_total is not None and total > cart.max_total:
        raise ShopError("OVER_LIMIT", f"The cart would be Rs {total}, above the user's limit of Rs {cart.max_total} "
                                      f"for this order. Nothing was changed. Ask the user first; if they agree, "
                                      f"repeat with max_total={total}.", 409)


def _save_limits(db: Session, cart: Cart, max_total: int | None, avoid_allergens: list[str]) -> None:
    """Remember the user's limits even if the dish itself is then refused."""
    if max_total is not None:
        if max_total <= 0:
            raise ShopError("INVALID_LIMIT", "max_total must be more than 0.", 422)
        cart.max_total = max_total
    if avoid_allergens:
        cart.avoid_allergens = sorted(set(cart.avoid_allergens) | set(rules.clean_allergens(avoid_allergens)))
    db.commit()


def _check_quantity(quantity: int, lowest: int) -> None:
    if not lowest <= quantity <= MAX_QUANTITY:
        raise ShopError("INVALID_QUANTITY", f"Quantity must be between {lowest} and {MAX_QUANTITY}.", 422)


def add_to_cart(db: Session, user: User, dish_id: str, quantity: int = 1, *, max_total: int | None = None,
                avoid_allergens: list[str] | None = None, start_new_cart: bool = False) -> CartResult:
    _check_quantity(quantity, 1)
    dish = db.get(Dish, dish_id.strip().upper())
    if not dish:
        raise ShopError("DISH_NOT_FOUND", f"There is no dish with id {dish_id!r}. Search first; never guess ids.", 404)
    _save_limits(db, _cart(db, user), max_total, avoid_allergens or [])

    cart = _cart(db, user)
    _check_dish(dish, cart, user)
    if cart.items and cart.items[0].dish.restaurant_id != dish.restaurant_id:
        if not start_new_cart:
            raise ShopError("OTHER_RESTAURANT", f"The cart already has dishes from {cart.items[0].dish.restaurant.name}."
                            " One order is from one restaurant. Ask the user; to replace the cart, repeat with "
                            "start_new_cart=true.", 409)
        cart.items.clear()
        db.flush()
    item = next((i for i in cart.items if i.dish_id == dish.id), None)
    if item:
        _check_quantity(item.quantity + quantity, 1)
        item.quantity += quantity
    else:
        cart.items.append(CartItem(dish_id=dish.id, dish=dish, quantity=quantity))
    _check_limit(cart)
    db.flush()
    return _cart_result(cart, user)


def set_quantity(db: Session, user: User, dish_id: str, quantity: int, max_total: int | None = None) -> CartResult:
    """Change how many of a dish are in the cart. 0 removes it."""
    _check_quantity(quantity, 0)
    _save_limits(db, _cart(db, user), max_total, [])
    cart = _cart(db, user)
    item = next((i for i in cart.items if i.dish_id == dish_id.strip().upper()), None)
    if not item:
        raise ShopError("NOT_IN_CART", f"{dish_id!r} is not in the cart.", 404)
    if quantity == 0:
        cart.items.remove(item)
        if not cart.items:
            cart.max_total, cart.avoid_allergens = None, []
    else:
        increasing = quantity > item.quantity
        item.quantity = quantity
        if increasing:
            _check_dish(item.dish, cart, user)
            _check_limit(cart)
    db.flush()
    return _cart_result(cart, user)


def view_cart(db: Session, user: User) -> CartResult:
    return _cart_result(_cart(db, user), user)


def _cart_result(cart: Cart, user: User) -> CartResult:
    restaurant = cart.items[0].dish.restaurant if cart.items else None
    total = _total(cart)
    notes = []
    if user.budget and total > user.budget:
        notes.append(f"The total of Rs {total} is above the user's usual budget of Rs {user.budget}. Tell them.")
    unknown = rules.untracked(_avoid(cart, user))
    if unknown and cart.items:
        notes.append(f"Our menu data has no information about: {', '.join(unknown)}. Tell the user.")
    return CartResult(
        restaurant_id=restaurant.id if restaurant else None, restaurant_name=restaurant.name if restaurant else None,
        items=[CartLine(dish_id=i.dish.id, name=i.dish.name, quantity=i.quantity, unit_price=i.dish.price,
                        line_total=i.dish.price * i.quantity, spice_level=i.dish.spice_level,
                        allergens=i.dish.allergens) for i in cart.items],
        total=total, eta_minutes=_cart_eta(cart, user), max_total=cart.max_total,
        avoid_allergens=_avoid(cart, user), notes=notes)


def _cart_eta(cart: Cart, user: User) -> int | None:
    if not cart.items:
        return None
    restaurant = cart.items[0].dish.restaurant
    km = rules.distance_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
    return rules.eta_minutes(max(i.dish.prep_minutes for i in cart.items), km)  # dishes are cooked side by side


# ---------- preview and confirmation ----------

def _fingerprint(cart: Cart, user: User) -> str:
    """Changes whenever the food, a price, the address or a safety setting changes."""
    content = {
        "items": sorted([i.dish_id, i.quantity, i.dish.price] for i in cart.items),
        "address": [user.address, user.lat, user.lng], "diet": user.diet, "avoid": _avoid(cart, user),
        "max_total": cart.max_total,
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def _check_cart(cart: Cart, user: User) -> None:
    if not cart.items:
        raise ShopError("EMPTY_CART", "The cart is empty.", 409)
    for item in cart.items:
        _check_dish(item.dish, cart, user)
    _check_limit(cart)


def _new_confirmation(db: Session, cart: Cart, user: User, is_second: bool = False) -> Confirmation:
    confirmation = Confirmation(id=f"cnf_{secrets.token_urlsafe(18)}", user_id=user.id, is_second=is_second,
                                cart_fingerprint=_fingerprint(cart, user), total=_total(cart),
                                expires_at=now() + timedelta(minutes=CONFIRMATION_MINUTES))
    db.add(confirmation)
    db.flush()
    return confirmation


def preview_order(db: Session, user: User) -> PreviewResult:
    cart = _cart(db, user)
    _check_cart(cart, user)
    result = _cart_result(cart, user)
    confirmation = _new_confirmation(db, cart, user)
    high = result.total > HIGH_VALUE_LIMIT
    warnings = list(result.notes)
    if high:
        warnings.append(f"This order is above Rs {HIGH_VALUE_LIMIT}, so the user must confirm twice.")
    return PreviewResult(confirmation_id=confirmation.id, expires_at=confirmation.expires_at, cart=result,
                         delivery_address=user.address, needs_second_confirmation=high, warnings=warnings)


# ---------- orders ----------

def place_order(db: Session, user: User, confirmation_id: str) -> OrderResult:
    confirmation = db.get(Confirmation, confirmation_id.strip())
    if not confirmation or confirmation.user_id != user.id:
        raise ShopError("INVALID_CONFIRMATION", "This confirmation id is not valid. Call preview_order, show the cart "
                                                "to the user and wait for a yes.", 409)
    if confirmation.used_at:
        raise ShopError("CONFIRMATION_USED", "This confirmation id was already used. Check track_order before "
                                             "ordering again.", 409)
    if confirmation.expires_at <= now():
        raise ShopError("CONFIRMATION_EXPIRED", "This confirmation id has expired. Call preview_order again.", 409)

    cart = _cart(db, user)
    _check_cart(cart, user)
    if confirmation.cart_fingerprint != _fingerprint(cart, user):
        raise ShopError("CART_CHANGED", "The cart or profile changed after the preview. Call preview_order again and "
                                        "ask the user to confirm the new cart.", 409)
    # Mark as used only if nobody else did in the meantime: two clicks can never make two orders.
    claimed = db.execute(update(Confirmation).where(Confirmation.id == confirmation.id, Confirmation.used_at.is_(None))
                         .values(used_at=now()).execution_options(synchronize_session=False))
    if claimed.rowcount != 1:
        raise ShopError("CONFIRMATION_USED", "This confirmation id was already used.", 409)

    total = _total(cart)
    if total > HIGH_VALUE_LIMIT and not confirmation.is_second:
        second = _new_confirmation(db, cart, user, is_second=True)
        db.commit()  # keep the new id even though this call ends in a refusal
        raise ShopError("SECOND_CONFIRMATION_NEEDED",
                        f"NOT ordered yet. The total is Rs {total}, above Rs {HIGH_VALUE_LIMIT}. Ask the user once "
                        f"more, naming the total. Only after a new yes, call place_order with confirmation_id "
                        f"{second.id}", 409)

    placed_at = now()
    order = Order(id=f"ORD-{secrets.token_hex(5).upper()}", user_id=user.id,
                  restaurant=cart.items[0].dish.restaurant, confirmation_id=confirmation.id, status="PLACED",
                  total=total, address=user.address, eta_minutes=_cart_eta(cart, user), placed_at=placed_at,
                  items=[OrderItem(dish_id=i.dish_id, name=i.dish.name, price=i.dish.price, quantity=i.quantity)
                         for i in cart.items],
                  events=[OrderEvent(status="PLACED", at=placed_at)])
    db.add(order)
    cart.items.clear()
    cart.max_total, cart.avoid_allergens = None, []
    db.flush()
    return _order_result(order)


def _find_order(db: Session, user: User, order_id: str | None) -> Order:
    mine = select(Order).where(Order.user_id == user.id)
    if order_id:
        order = db.scalar(mine.where(Order.id == order_id.strip().upper()))
    else:
        order = db.scalar(mine.order_by(Order.placed_at.desc()).limit(1))
    if not order:
        raise ShopError("ORDER_NOT_FOUND", "No such order for this user.", 404)
    simulator.advance(db, order)
    return order


def track_order(db: Session, user: User, order_id: str | None = None) -> OrderResult:
    return _order_result(_find_order(db, user, order_id))


def list_orders(db: Session, user: User, limit: int = 20) -> list[OrderResult]:
    orders = db.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc()).limit(limit))
    return [_order_result(simulator.advance(db, o)) for o in orders.all()]


def cancel_order(db: Session, user: User, order_id: str) -> OrderResult:
    order = _find_order(db, user, order_id)
    if not simulator.move(db, order, simulator.CANCELLABLE, "CANCELLED", now()):
        raise ShopError("CANNOT_CANCEL", f"Order {order.id} is {order.status}. Orders can be cancelled only before "
                                         "the restaurant starts cooking.", 409)
    return _order_result(order)


def _order_result(order: Order) -> OrderResult:
    return OrderResult(
        order_id=order.id, status=order.status, restaurant_name=order.restaurant.name, total=order.total,
        items=[OrderLine(dish_id=i.dish_id, name=i.name, quantity=i.quantity, unit_price=i.price) for i in order.items],
        delivery_address=order.address, eta_minutes=order.eta_minutes, placed_at=order.placed_at,
        history=[StatusEvent(status=e.status, at=e.at) for e in order.events],
        can_cancel=order.status in simulator.CANCELLABLE)
