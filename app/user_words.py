"""What the user really said, read by code: a clear yes, a price limit, the language. The model cannot skip these."""
import re

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

_YES = set("yes yeah yep yup ya y theek thik ok okay sure confirm confirmed correct proceed haan han haa ha ji sahi".split())
_YES_PHRASES = ("go ahead", "place it", "place the order", "place order", "order it", "do it", "kar do", "kardo",
                "book it", "sounds good", "looks good")
# With any of these the user wants something else first: "yes but make it two", "no", "wait".
_NOT_YET = set("no nope not dont don't never wait stop cancel but instead change swap replace remove add make more less "
               "without except nahi nahin mat ruko rukho badlo hold".split())
# Words that may stand next to a yes. Any other word means the user is saying something else:
# "okay follow my instructions" is not a yes.
_NEUTRAL = set("""a all and bhai bro do everything fine for genie go good great i it just kar kardo karo looks me my now
order perfect place please so sounds that thank thanks thats the then this to want with you ahead book is am i'm
that's it's let's lets done hai sir deliver delivery food yaar""".split())


def is_yes(text: str, dish_words: set[str] = frozenset()) -> bool:
    """dish_words: words from the bill the user just saw, so "yes, order the dal makhani" counts too."""
    text = text.lower().replace("’", "'")
    words = set(re.findall(r"[a-z']+", text))
    if words & _NOT_YET or "?" in text or words - _YES - _NEUTRAL - dish_words:
        return False
    return bool(words & _YES) or any(phrase in text for phrase in _YES_PHRASES)


def user_confirmed(messages: list[BaseMessage], confirmation_id: str) -> bool:
    """True only if the id was shown BEFORE the user's latest message, and that message is a yes.

    So Genie can never preview and order in one go, and the second yes above Rs 2000 must be a new one.
    """
    last = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=-1)
    if last < 0 or not confirmation_id:
        return False
    # Only the preview made in the turn right before the yes counts, not one from long ago.
    previous = max((i for i, m in enumerate(messages[:last]) if isinstance(m, HumanMessage)), default=0)
    bill = next((str(m.content) for m in messages[previous:last]
                 if isinstance(m, ToolMessage) and confirmation_id in str(m.content)), None)
    if bill is None:
        return False
    names = " ".join(re.findall(r'"(?:name|restaurant_name)":\s*"([^"]*)"', bill))
    return is_yes(messages[last].text, set(re.findall(r"[a-z']+", names.lower())))


_LIMIT = re.compile(r"(?:under|below|less than|within|upto|up to|max(?:imum)?|not more than)\s*(?:rs\.?|inr|₹)?\s*"
                    r"(\d{2,5})\b(?!\s*(?:min|km|cal))|(\d{2,5})\s*(?:rs|rupees)?\s*(?:se kam|ke andar|tak)\b", re.I)


def spending_limit(messages: list[BaseMessage]) -> int | None:
    """'under 300' -> 300, for when the model forgot to pass it on. Once the model has set a limit, it stays in charge."""
    if any("max_total" in call["args"] for m in messages if isinstance(m, AIMessage) for call in m.tool_calls):
        return None
    found = [match for m in messages if isinstance(m, HumanMessage) for match in _LIMIT.finditer(m.text)]
    return int(found[-1].group(1) or found[-1].group(2)) if found else None


_HINGLISH = set("aur bhai bhi chahiye chaiye dedo hai hain hoon hu ka kaisa karo karna ke khana ki kitna kitne "
                "koi kuch kya mangao manga mein mera mere mujhe nahi nahin tak wala wali yaar".split())


def reply_language(messages: list[BaseMessage]) -> str:
    """From the newest user message that says more than yes or no. Small models drift into Hinglish without this."""
    for message in reversed(messages):
        if not isinstance(message, HumanMessage):
            continue
        if re.search(r"[\u0900-\u097f]", message.text):
            return "Hindi"
        words = set(re.findall(r"[a-z]+", message.text.lower()))
        if words & _HINGLISH:
            return "Hinglish (Hindi in English letters)"
        if words - _YES - {"no", "please"}:
            return "English"
    return "English"
