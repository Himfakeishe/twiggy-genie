"""Sign-up, login and tokens."""
import hashlib
import secrets
import time
from collections import defaultdict
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import rules
from app.config import CITY_CENTRES, TOKEN_DAYS
from app.errors import ShopError
from app.models import AuthToken, Cart, User, now
from app.schemas import EvalProfileIn, ProfileUpdate, SignupIn

_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("not a real password")
_failures: dict[str, list[float]] = defaultdict(list)
MAX_FAILURES, FAILURE_WINDOW = 8, 300


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db: Session, user: User, kind: str) -> str:
    token = f"twg_{secrets.token_urlsafe(32)}"
    db.add(AuthToken(token_hash=_hash_token(token), user_id=user.id, kind=kind,
                     expires_at=now() + timedelta(days=TOKEN_DAYS[kind])))
    return token


def user_id_for_token(db: Session, token: str) -> int | None:
    row = db.get(AuthToken, _hash_token(token))
    return row.user_id if row and row.expires_at > now() else None


def revoke_token(db: Session, token: str) -> None:
    row = db.get(AuthToken, _hash_token(token))
    if row:
        db.delete(row)


def _create_user(db: Session, **fields) -> User:
    user = User(**fields)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        raise ShopError("EMAIL_TAKEN", "An account with this email already exists.", 409) from None
    db.add(Cart(user_id=user.id, avoid_allergens=[]))
    return user


def sign_up(db: Session, data: SignupIn) -> str:
    city = rules.clean_city(data.city)
    lat, lng = (data.lat, data.lng) if data.lat is not None and data.lng is not None else CITY_CENTRES[city]
    user = _create_user(
        db, email=data.email.lower(), password_hash=_hasher.hash(data.password), name=data.name, city=city,
        address=data.address, lat=lat, lng=lng, diet=rules.clean_diet(data.diet),
        allergens=rules.clean_allergens(data.allergens), budget=data.budget)
    return issue_token(db, user, "session")


def log_in(db: Session, email: str, password: str) -> str:
    email = email.lower()
    recent = _failures[email] = [t for t in _failures[email] if time.time() - t < FAILURE_WINDOW]
    if len(recent) >= MAX_FAILURES:
        raise ShopError("TOO_MANY_ATTEMPTS", "Too many failed logins. Try again in a few minutes.", 429)
    user = db.scalar(select(User).where(User.email == email))
    try:
        # Check something even when the user does not exist, so timing does not reveal who has an account.
        _hasher.verify(user.password_hash if user and user.password_hash else _DUMMY_HASH, password)
        ok = bool(user and user.password_hash)
    except (VerifyMismatchError, InvalidHashError):
        ok = False
    if not ok:
        recent.append(time.time())
        raise ShopError("BAD_LOGIN", "Wrong email or password.", 401)
    _failures.pop(email, None)
    return issue_token(db, user, "session")


def create_eval_user(db: Session, data: EvalProfileIn) -> str:
    """A fresh user for automated tests. It has no password and shares nothing with other users."""
    city = rules.clean_city(data.city)
    lat, lng = CITY_CENTRES[city]
    user = _create_user(
        db, email=f"eval-{secrets.token_hex(10)}@test.invalid", password_hash=None, name="Test user", city=city,
        address=f"City centre, {city}", lat=lat, lng=lng, diet=rules.clean_diet(data.diet),
        allergens=rules.clean_allergens(data.allergens), budget=data.budget)
    return issue_token(db, user, "eval")


def update_profile(user: User, data: ProfileUpdate) -> User:
    changes = data.model_dump(exclude_unset=True)
    lat, lng = changes.pop("lat", None), changes.pop("lng", None)
    if changes.get("city"):
        city = rules.clean_city(changes.pop("city"))
        if city != user.city:
            if not changes.get("address"):
                raise ShopError("ADDRESS_NEEDED", "Give the new address together with the new city.", 422)
            user.city = city
            user.lat, user.lng = CITY_CENTRES[city]
    if lat is not None and lng is not None:
        user.lat, user.lng = lat, lng
    if changes.get("diet"):
        user.diet = rules.clean_diet(changes["diet"])
    if changes.get("allergens") is not None:
        user.allergens = rules.clean_allergens(changes["allergens"])
    if changes.get("address"):
        user.address = changes["address"]
    if changes.get("name") is not None:
        user.name = changes["name"]
    if "budget" in changes:
        user.budget = changes["budget"]
    return user
