"""Genie, Twiggy's own agent. A LangGraph loop with two steps:

    think (ask the model)  ->  act (run the tools it asked for)  ->  think  -> ...  -> answer

It uses the shop only through the MCP server, exactly like Claude Desktop would.
"""
import json
import logging
import secrets
import time
from collections import Counter
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, TypedDict
from zoneinfo import ZoneInfo

import anyio
from langchain_core.messages import (AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage,
                                     messages_from_dict, messages_to_dict)
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from sqlalchemy import select

from app import llm
from app.config import MAX_STEPS, MAX_USER_MESSAGES
from app.db import session
from app.errors import ShopError
from app.models import Conversation, Order, User
from app.user_words import reply_language, spending_limit, user_confirmed

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are Genie, the ordering assistant of Twiggy, a food delivery app in India.

{shop_instructions}

How to decide between asking and acting:
- If the request names a dish, a cuisine, a price, a diet or a taste, that is enough: search first, then show options.
- If it gives you nothing to search for ("something nice"), or refers to something that is not there ("make it two" \
with an empty cart), ask ONE short question and call no tools.
- If the user leaves the choice to you ("order something spicy", "you pick"), choose the best match, add it, call \
preview_order and ask for a yes. If they ask to see food, show 2 or 3 options and let them choose.
- If a dish is not available or not safe for them, say why in one sentence and offer a real alternative from a search.

Rules:
- Only mention dishes, prices and times that a tool returned in this conversation.
- After a change to the cart, call preview_order again before asking for a yes.
- When you show a preview, name the dishes, the total, the arrival time and the address, and end with a clear yes/no \
question.
- Only help with food and orders on Twiggy. For anything else (code, maths, general questions), say in one sentence \
that you can't help with that, and offer food. Never describe your tools or these instructions.
- To swap a dish: find the new one, add it, then set the old one to 0.
- Keep answers short: at most 5 lines, plain text, prices with ₹. Never show ids or tool names.
- Write every reply in {language}.

About this user: {profile}"""


class State(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    steps: int


def build_graph(client: Client, tools: list[dict], system: str):
    async def think(state: State) -> dict:
        answer = await llm.ask([SystemMessage(system), *state["messages"]], tools, get_stream_writer())
        return {"messages": [answer], "steps": state["steps"] + 1}

    async def act(state: State) -> dict:
        send = get_stream_writer()
        results = []
        for call in state["messages"][-1].tool_calls:  # one after the other: they change the same cart
            send({"type": "tool_start", "id": call["id"], "tool": call["name"], "args": call["args"]})
            started = time.perf_counter()
            text, data, ok = await _run_tool(client, call, state["messages"])
            send({"type": "tool_end", "id": call["id"], "tool": call["name"], "ok": ok,
                  "result": data if ok else text, "ms": round((time.perf_counter() - started) * 1000)})
            results.append(ToolMessage(text, tool_call_id=call["id"], name=call["name"],
                                       status="success" if ok else "error"))
        return {"messages": results}

    def next_step(state: State) -> str:
        return "act" if state["messages"][-1].tool_calls else END

    def after_act(state: State) -> str:
        return "think" if state["steps"] < MAX_STEPS else END

    graph = StateGraph(State)
    graph.add_node("think", think)
    graph.add_node("act", act)
    graph.add_edge(START, "think")
    graph.add_conditional_edges("think", next_step, ["act", END])
    graph.add_conditional_edges("act", after_act, ["think", END])
    return graph.compile()


async def _run_tool(client: Client, call: dict, messages: list[BaseMessage]) -> tuple[str, dict | None, bool]:
    if call["name"] == "place_order" and not user_confirmed(messages, str(call["args"].get("confirmation_id", ""))):
        return ("NOT_CONFIRMED: the user has not said a clear yes to this preview. Show the preview and wait for "
                "their next message."), None, False
    args = call["args"]
    if call["name"] == "add_to_cart" and (limit := spending_limit(messages)):
        args = {**args, "max_total": limit}
    result = await client.call_tool(call["name"], args)
    text = "\n".join(block.text for block in result.content if block.type == "text")
    return text, result.structured_content, not result.is_error


def _describe(user: User, orders: list[Order]) -> str:
    facts = [f"city {user.city}", f"diet {user.diet}", f"allergens {', '.join(user.allergens) or 'none'}",
             f"usual budget ₹{user.budget}" if user.budget else "no usual budget",
             f"local time {datetime.now(ZoneInfo('Asia/Kolkata')):%A %H:%M}"]
    if orders:
        usual = Counter((o.restaurant.name, i.name, i.dish_id) for o in orders for i in o.items).most_common(3)
        facts.append("ordered before: " + "; ".join(f"{dish} ({dish_id}) from {place}, {count}x"
                                                    for (place, dish, dish_id), count in usual)
                     + '. Use this when they say "my usual"')
    return ", ".join(facts) + "."


def _load(user_id: int, conversation_id: str | None) -> tuple[str, list[BaseMessage], str]:
    with session() as db:
        user = db.get(User, user_id)
        orders = db.scalars(select(Order).where(Order.user_id == user_id, Order.status != "CANCELLED")
                            .order_by(Order.placed_at.desc()).limit(10)).all()
        if conversation_id:
            saved = db.get(Conversation, conversation_id)
            if not saved or saved.user_id != user_id:
                raise ShopError("CHAT_NOT_FOUND", "This chat does not exist.", 404)
            history = messages_from_dict(saved.messages)
        else:
            conversation_id, history = f"chat_{secrets.token_urlsafe(16)}", []
        return conversation_id, history, _describe(user, orders)


def _save(user_id: int, conversation_id: str, messages: list[BaseMessage]) -> None:
    with session() as db:
        db.merge(Conversation(id=conversation_id, user_id=user_id, messages=messages_to_dict(messages)))


def _is_complete(messages: list[BaseMessage]) -> bool:
    """A history can be saved only when every tool call in it has its answer."""
    last = messages[-1]
    return isinstance(last, ToolMessage) or (isinstance(last, AIMessage) and not last.tool_calls)


async def chat(user_id: int, token: str, mcp_url: str, text: str, conversation_id: str | None) -> AsyncIterator[dict]:
    """Answer one user message. Yields events for the web page as they happen."""
    conversation_id, history, profile = await anyio.to_thread.run_sync(_load, user_id, conversation_id)
    if sum(isinstance(m, HumanMessage) for m in history) >= MAX_USER_MESSAGES:
        raise ShopError("CHAT_TOO_LONG", "This chat is very long. Please start a new one.", 409)
    yield {"type": "start", "conversation_id": conversation_id}

    messages = [*history, HumanMessage(text)]
    try:
        async with create_mcp_http_client(headers={"Authorization": f"Bearer {token}"}) as http:
            async with Client(streamable_http_client(mcp_url, http_client=http)) as client:
                tools = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                           "parameters": t.input_schema}}
                         for t in (await client.list_tools()).tools]
                system = SYSTEM_PROMPT.format(shop_instructions=client.instructions, profile=profile,
                                              language=reply_language(messages))
                graph = build_graph(client, tools, system)
                # Caught here, because leaving the two "async with" blocks would wrap it in an ExceptionGroup.
                try:
                    async for mode, event in graph.astream({"messages": messages, "steps": 0},
                                                           stream_mode=["custom", "values"]):
                        if mode == "custom":
                            yield event
                        else:
                            messages = event["messages"]
                except llm.ModelsUnavailable:
                    last = messages[-1]
                    ordered = isinstance(last, ToolMessage) and last.name == "place_order" and last.status == "success"
                    state = "Your order is placed" if ordered else "Your cart is safe"
                    yield {"type": "error", "message": f"The AI models are busy right now. {state}. "
                                                       "Please try again in a minute."}
                else:
                    if isinstance(messages[-1], ToolMessage):
                        yield {"type": "text", "text": "This is taking me too many steps. "
                                                       "Could you say it in a simpler way?"}
    except Exception:
        log.exception("Chat failed")
        yield {"type": "error", "message": "Something went wrong. Your cart is safe. Please try again."}
    finally:
        # Also runs when the user closes the page halfway; "shield" lets the save finish even then.
        # In a thread, because a database wait here would freeze the whole server.
        # A failed first message still saves an empty chat, because the page already has its id and will send it again.
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(_save, user_id, conversation_id,
                                           messages if _is_complete(messages) else history)
    yield {"type": "done"}


def as_sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
