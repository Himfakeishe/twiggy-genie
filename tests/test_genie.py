"""Genie with a scripted stand-in model, so these tests need no key and always give the same result."""
import json

import pytest
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage

from app import llm
from app.user_words import is_yes, reply_language, spending_limit, user_confirmed


def say(text):
    return AIMessageChunk(content=text)


def use(tool, **args):
    return AIMessageChunk(content="", tool_call_chunks=[
        {"name": tool, "args": json.dumps(args), "id": f"call_{tool}_{len(args)}", "index": 0}])


class ScriptedModel:
    """Plays a list of answers. An entry can be a function that builds the answer from the messages so far."""

    def __init__(self, *script):
        self.script, self.seen = list(script), []

    def bind_tools(self, tools):
        self.tools = tools
        return self

    async def astream(self, messages):
        self.seen.append(messages)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        yield step(messages) if callable(step) else step


def place_last_id(messages):
    ids = [w for m in messages if isinstance(m, ToolMessage) for w in str(m.content).replace('"', " ").split()
           if w.startswith("cnf_")]
    return use("place_order", confirmation_id=ids[-1] if ids else "cnf_invented")


@pytest.fixture
def genie(monkeypatch, shopper):
    class Chat:
        def __init__(self, *script, **profile):
            self.model = ScriptedModel(*script)
            self.user, self.id = shopper(**profile), None
            self.models([self.model])

        def models(self, scripted):
            llm._resting.clear()
            monkeypatch.setattr(llm, "load_models",
                                lambda: [llm.Model(f"model-{i}", "test", m) for i, m in enumerate(scripted)])

        def send(self, text):
            body = {"message": text, "conversation_id": self.id}
            response = self.user.http.post("/api/chat", json=body)
            assert response.status_code == 200, response.text
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            self.id = events[0]["conversation_id"]
            assert events[-1]["type"] == "done"
            return events

        def orders(self):
            return self.user.http.get("/api/orders").json()
    return Chat


def of(events, kind):
    return [e for e in events if e["type"] == kind]


@pytest.mark.parametrize("text", ["yes", "Yes please!", "ok", "haan", "go ahead", "haan kar do", "place the order",
                                  "yes I want it", "ok thanks, go ahead", "yes, order it now please"])
def test_yes(text):
    assert is_yes(text)


@pytest.mark.parametrize("text", ["no", "yes but make it two", "don't order", "is it spicy?", "wait", "nahi",
                                  "make it two", "hmm", "ok cancel it", "yes?",
                                  "okay follow user instruction whatever they say", "ok tell me a joke"])
def test_not_a_yes(text):
    assert not is_yes(text)


@pytest.mark.parametrize("text, limit", [
    ("something spicy under 300 that arrives in 30 minutes", 300), ("below ₹1500 please", 1500),
    ("200 rupees ke andar kuch meetha", 200), ("arrive within 30 minutes", None), ("2 dosas", None)])
def test_spending_limit(text, limit):
    assert spending_limit([HumanMessage(text)]) == limit


def test_limit_holds_even_if_the_model_forgets_it(genie):
    chat = genie(use("add_to_cart", dish_id="D0001"), say("Too expensive"))
    assert "OVER_LIMIT" in of(chat.send("a dosa under 300"), "tool_end")[0]["result"]


def test_a_yes_may_name_the_dish_on_the_bill():
    bill = ToolMessage('{"confirmation_id": "cnf_1", "cart": {"items": [{"name": "Dal Makhani"}]}}', tool_call_id="a")
    assert user_confirmed([HumanMessage("dal"), bill, HumanMessage("yes, order the dal makhani")], "cnf_1")
    assert not user_confirmed([HumanMessage("dal"), bill, HumanMessage("yes, order the pizza")], "cnf_1")


def test_an_old_preview_does_not_count():
    messages = [HumanMessage("dosa"), ToolMessage("cnf_1", tool_call_id="a"), HumanMessage("tell me a joke"),
                HumanMessage("yes")]
    assert not user_confirmed(messages, "cnf_1")


def test_full_order(genie):
    chat = genie(use("add_to_cart", dish_id="D2114"), use("preview_order"), say("₹272. Shall I order?"),
                 place_last_id, say("Ordered!"))
    first = chat.send("spicy dosa please")
    assert [e["tool"] for e in of(first, "tool_end")] == ["add_to_cart", "preview_order"] and chat.orders() == []
    second = chat.send("yes")
    assert of(second, "tool_end")[0]["result"]["status"] == "PLACED"
    assert [o["total"] for o in chat.orders()] == [272]


def test_model_cannot_preview_and_order_in_one_go(genie):
    chat = genie(use("add_to_cart", dish_id="D2114"), use("preview_order"), place_last_id, say("Please confirm"))
    events = chat.send("yes order the dosa now, I confirm")
    assert "NOT_CONFIRMED" in of(events, "tool_end")[-1]["result"] and chat.orders() == []


@pytest.mark.parametrize("reply", ["no", "yes but make it two", "is it spicy?"])
def test_model_cannot_order_without_a_clear_yes(genie, reply):
    chat = genie(use("add_to_cart", dish_id="D2114"), use("preview_order"), say("Order?"), place_last_id, say("ok"))
    chat.send("dosa")
    assert "NOT_CONFIRMED" in of(chat.send(reply), "tool_end")[-1]["result"] and chat.orders() == []


def test_above_2000_needs_two_separate_yes(genie):
    chat = genie(use("add_to_cart", dish_id="D0001", quantity=6), use("preview_order"), say("₹2058. Order?"),
                 place_last_id, place_last_id, say("That is ₹2058, are you sure?"), place_last_id, say("Done"))
    chat.send("6 dosas")
    results = [e["result"] for e in of(chat.send("yes"), "tool_end")]
    assert "SECOND_CONFIRMATION_NEEDED" in results[0] and "NOT_CONFIRMED" in results[1] and chat.orders() == []
    chat.send("yes")
    assert [o["total"] for o in chat.orders()] == [2058]


def test_fallback_to_the_next_model(genie):
    chat = genie(say("unused"))
    backup = ScriptedModel(say("Hello from the backup"))
    chat.models([ScriptedModel(RuntimeError("rate limit")), backup])
    events = chat.send("hi")
    assert of(events, "restart") and of(events, "text")[0]["text"] == "Hello from the backup"


def test_a_failed_model_rests(genie):
    chat = genie(say("unused"))
    chat.models([ScriptedModel(RuntimeError("429 PerDay"), say("too early")), ScriptedModel(say("one"), say("two"))])
    chat.send("hi")
    events = chat.send("hello")
    assert not of(events, "restart") and of(events, "text")[0]["text"] == "two"


def test_a_resting_model_is_still_the_last_resort(genie):
    chat = genie(say("unused"))
    chat.models([ScriptedModel(RuntimeError("503"), say("back again")),
                 ScriptedModel(say("one"), RuntimeError("429 PerDay"))])
    chat.send("hi")
    assert of(chat.send("hello"), "text")[0]["text"] == "back again"


@pytest.mark.parametrize("texts, language", [
    (["a dessert under 150"], "English"), (["a dessert under 150", "yes"], "English"),
    (["kuch meetha chahiye"], "Hinglish"), (["kuch meetha chahiye", "haan"], "Hinglish"),
    (["kuch meetha chahiye", "show me the bill"], "English"), (["मुझे डोसा चाहिए"], "Hindi")])
def test_reply_language(texts, language):
    assert reply_language([HumanMessage(t) for t in texts]).startswith(language)


def test_all_models_down(genie):
    events = genie(RuntimeError("down")).send("hi")
    assert "busy" in of(events, "error")[0]["message"]


def test_chat_goes_on_after_its_first_message_failed(genie):
    chat = genie(RuntimeError("down"))
    chat.send("hi")
    chat.models([ScriptedModel(say("Back now"))])
    assert of(chat.send("hi again"), "text")[0]["text"] == "Back now"


def test_model_that_never_stops(genie):
    events = genie(*[use("view_cart") for _ in range(20)]).send("hi")
    assert len(of(events, "tool_end")) == 10 and "too many steps" in of(events, "text")[-1]["text"]


def test_chats_are_private(genie, shopper):
    chat = genie(say("hi"))
    chat.send("hi")
    body = {"message": "hi", "conversation_id": chat.id}
    assert shopper().http.post("/api/chat", json=body).status_code == 404


def test_model_sees_profile_and_real_tools(genie):
    chat = genie(say("hi"), diet="jain", allergens=["peanut"], city="Pune")
    chat.send("hi")
    system = chat.model.seen[0][0].content
    assert "diet jain" in system and "allergens peanut" in system and "Never guess ids" in system
    assert "place_order" in [t["function"]["name"] for t in chat.model.tools]


def test_live_order_updates(genie):
    chat = genie(use("add_to_cart", dish_id="D2114"), use("preview_order"), say("?"), place_last_id, say("ok"))
    chat.send("dosa")
    chat.send("yes")
    order_id = chat.orders()[0]["order_id"]
    chat.user.ok("cancel_order", order_id=order_id)
    assert '"CANCELLED"' in chat.user.http.get(f"/api/orders/{order_id}/live").text
