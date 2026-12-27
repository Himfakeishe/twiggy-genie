"""Pretends to be the restaurant and the rider: moves orders forward as time passes.

An order's stage depends only on how long ago it was placed, so nothing is lost if the server restarts.
"""
import asyncio
import logging
from datetime import datetime, timedelta

import anyio
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import SIMULATOR_SPEED
from app.db import session
from app.models import Order, OrderEvent, now

# (stage, seconds after placing the order at normal speed)
TIMELINE = [("PLACED", 0), ("ACCEPTED", 15), ("PREPARING", 35), ("OUT_FOR_DELIVERY", 75), ("DELIVERED", 120)]
STAGES = [stage for stage, _ in TIMELINE]
CANCELLABLE = ("PLACED", "ACCEPTED")


def move(db: Session, order: Order, allowed_from: tuple[str, ...], to: str, at: datetime) -> bool:
    """Change the status only if it is still one we expect. This keeps 'cancel' and the simulator from clashing."""
    changed = db.execute(update(Order).where(Order.id == order.id, Order.status.in_(allowed_from)).values(status=to)
                         .execution_options(synchronize_session=False)).rowcount == 1
    if changed:
        db.add(OrderEvent(order_id=order.id, status=to, at=at))
        db.flush()
    db.refresh(order)
    return changed


def advance(db: Session, order: Order) -> Order:
    """Bring an order up to date, one stage at a time, never skipping one."""
    while order.status in STAGES[:-1]:
        stage, seconds = TIMELINE[STAGES.index(order.status) + 1]
        due = order.placed_at + timedelta(seconds=seconds / SIMULATOR_SPEED)
        if due > now():
            break
        move(db, order, (order.status,), stage, due)
    return order


def advance_all() -> None:
    with session() as db:
        for order in db.scalars(select(Order).where(Order.status.in_(STAGES[:-1]))).all():
            advance(db, order)


async def run_forever() -> None:
    while True:
        try:
            await anyio.to_thread.run_sync(advance_all)
        except Exception:
            logging.exception("Simulator step failed; trying again")
        await asyncio.sleep(3)
