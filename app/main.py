"""The web server: REST API for the web app, plus the MCP server at /mcp."""
import asyncio
from contextlib import aclosing, asynccontextmanager
from typing import Annotated, Literal

import anyio
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from app import auth, genie, search, shop, simulator
from app.config import MCP_URL, WEB_DIR
from app.db import session
from app.errors import ShopError
from app.mcp_server import mcp, mcp_app
from app.models import User
from app.schemas import (CartItemIn, CartResult, ChatIn, EvalProfileIn, LoginIn, MenuResult, OrderResult,
                         PlaceOrderIn, PreviewResult, Profile, ProfileUpdate, QuantityIn, SearchResult, SignupIn, TokenOut)
from app.seed import seed


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed()
    simulation = asyncio.create_task(simulator.run_forever())
    async with mcp.session_manager.run():
        yield
    simulation.cancel()


# Ask proxies not to collect a stream before passing it on.
NO_BUFFER = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)


@app.exception_handler(ShopError)
async def show_shop_error(_: Request, error: ShopError):
    return JSONResponse({"error": error.code, "message": error.message}, error.http_status)


def get_db():
    with session() as db:
        yield db


# scope="function" commits before the answer is sent, so the next request always sees the change.
Db = Annotated[Session, Depends(get_db, scope="function")]
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]


def current_user(db: Db, credentials: Bearer) -> User:
    user_id = auth.user_id_for_token(db, credentials.credentials) if credentials else None
    if not user_id:
        raise ShopError("NOT_SIGNED_IN", "Sign in first.", 401)
    return db.get(User, user_id)


Me = Annotated[User, Depends(current_user)]


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


# ---------- accounts ----------

@app.post("/api/auth/signup", status_code=201)
def signup(data: SignupIn, db: Db) -> TokenOut:
    return TokenOut(token=auth.sign_up(db, data))


@app.post("/api/auth/login")
def login(data: LoginIn, db: Db) -> TokenOut:
    return TokenOut(token=auth.log_in(db, data.email, data.password))


@app.post("/api/auth/logout", status_code=204)
def logout(db: Db, _: Me, credentials: Bearer) -> None:
    auth.revoke_token(db, credentials.credentials)


@app.post("/api/tokens", status_code=201)
def create_mcp_token(db: Db, me: Me) -> TokenOut:
    """A long-lived token to paste into an MCP client."""
    return TokenOut(token=auth.issue_token(db, me, "mcp"))


@app.post("/api/eval/token")
def eval_token(data: EvalProfileIn, db: Db) -> TokenOut:
    """Contract for the automated tests: a fresh user with this profile."""
    return TokenOut(token=auth.create_eval_user(db, data))


@app.get("/api/me")
def get_me(me: Me) -> Profile:
    return Profile.model_validate(me, from_attributes=True)


@app.patch("/api/me")
def patch_me(data: ProfileUpdate, me: Me) -> Profile:
    return Profile.model_validate(auth.update_profile(me, data), from_attributes=True)


# ---------- shop ----------

@app.get("/api/restaurants")
def restaurants(db: Db, me: Me, query: str = "", cuisine: str = "", max_price: int | None = None,
                min_rating: float | None = None, max_eta_minutes: int | None = None, min_spice: int | None = None,
                max_spice: int | None = None, veg_only: bool = False,
                sort_by: Literal["best", "rating", "price", "eta"] = "best",
                limit: Annotated[int, Query(ge=1, le=20)] = 20) -> SearchResult:
    return search.search(db, me, query=query, cuisine=cuisine, max_price=max_price, min_rating=min_rating,
                         max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice,
                         veg_only=veg_only, sort_by=sort_by, limit=limit)


@app.get("/api/restaurants/{restaurant_id}/menu")
def restaurant_menu(restaurant_id: str, db: Db, me: Me) -> MenuResult:
    return search.menu(db, me, restaurant_id)


@app.get("/api/cart")
def get_cart(db: Db, me: Me) -> CartResult:
    return shop.view_cart(db, me)


@app.post("/api/cart/items")
def add_item(data: CartItemIn, db: Db, me: Me) -> CartResult:
    return shop.add_to_cart(db, me, data.dish_id, data.quantity, max_total=data.max_total,
                            avoid_allergens=data.avoid_allergens, start_new_cart=data.start_new_cart)


@app.put("/api/cart/items/{dish_id}")
def set_item(dish_id: str, data: QuantityIn, db: Db, me: Me) -> CartResult:
    return shop.set_quantity(db, me, dish_id, data.quantity, data.max_total)


@app.post("/api/orders/preview")
def preview(db: Db, me: Me) -> PreviewResult:
    return shop.preview_order(db, me)


@app.post("/api/orders", status_code=201)
def place(data: PlaceOrderIn, db: Db, me: Me) -> OrderResult:
    return shop.place_order(db, me, data.confirmation_id)


@app.get("/api/orders")
def orders(db: Db, me: Me) -> list[OrderResult]:
    return shop.list_orders(db, me)


@app.get("/api/orders/{order_id}")
def track(order_id: str, db: Db, me: Me) -> OrderResult:
    return shop.track_order(db, me, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id: str, db: Db, me: Me) -> OrderResult:
    return shop.cancel_order(db, me, order_id)


@app.get("/api/orders/{order_id}/live")
async def live(order_id: str, me: Me) -> StreamingResponse:
    """Pushes the order each time its status changes, until it is delivered or cancelled."""
    def current() -> OrderResult:
        with session() as db:
            return shop.track_order(db, db.get(User, me.id), order_id)

    first = await anyio.to_thread.run_sync(current)

    async def updates():
        order, last_status = first, None
        while True:
            if order.status != last_status:
                last_status = order.status
                yield genie.as_sse(order.model_dump(mode="json"))
            if order.status in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(2)
            order = await anyio.to_thread.run_sync(current)
    return StreamingResponse(updates(), media_type="text/event-stream", headers=NO_BUFFER)


# ---------- Genie ----------

@app.post("/api/chat")
async def chat(data: ChatIn, request: Request, me: Me, credentials: Bearer) -> StreamingResponse:
    mcp_url = MCP_URL or f"http://127.0.0.1:{request.scope['server'][1]}/mcp"
    events = genie.chat(me.id, credentials.credentials, mcp_url, data.message, data.conversation_id)
    first = await anext(events)  # problems such as an unknown chat become a normal error answer

    async def stream():
        async with aclosing(events):
            yield genie.as_sse(first)
            async for event in events:
                yield genie.as_sse(event)
    return StreamingResponse(stream(), media_type="text/event-stream", headers=NO_BUFFER)


# ---------- web page ----------

if WEB_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"))

    @app.get("/", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

# Last, because it catches every path that is not listed above.
app.mount("/", mcp_app)
