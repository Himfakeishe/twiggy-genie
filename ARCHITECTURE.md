# Architecture

One idea shapes everything: **the AI understands and suggests, code decides what is allowed.**

```
 Browser (React)                 Claude Desktop, Cursor, MCP Inspector, tests
      |  chat                                   |
      v                                         |
 Genie agent (LangGraph) -- user's token --+    |  user's token
      |                                    v    v
      v                              MCP server  /mcp        app/mcp_server.py
 Gemini, then fallback                     |
                                           v
 REST API  /api  ------------>  Shop + rules (no AI)         app/shop.py, search.py, rules.py
                                           |
                                           v
                                  Postgres or SQLite         app/models.py
```

It is one Python service. Genie calls the MCP server over HTTP with the user's own token, so it has no private shortcut into the shop.

## One order

1. **Search.** Unsafe dishes are removed before the model sees anything. `notes` say why something is missing.
2. **Add to cart.** Diet, allergens, open restaurant, city and price limit are checked again.
3. **Preview.** The server saves a random confirmation id with a fingerprint of the cart, address and safety settings.
4. **Yes.** The human confirms.
5. **Place.** The id must exist, belong to this user, be unused, be under 10 minutes old and match the cart as it is now. All safety checks run again. An atomic update marks the id as used, so a double click makes one order.
6. **Track.** A simulator moves the order forward. The stage depends on the time since ordering, so a restart loses nothing.

## Where each guardrail lives

| Risk | Protection | Holds for every MCP client? |
|---|---|---|
| Allergen or diet | Checked at search, cart, preview and order | Yes |
| No confirmation | Confirmation id, single use, 10 minutes | Yes |
| Above Rs 2,000 | First `place_order` is refused and returns a second id | Yes |
| Per-order limit ("under 300") | Stored on the cart; `max_total` refuses more | Yes, when the client passes it |
| Injected restaurant text | Descriptions are stored as `raw_description` and never returned | Yes |
| Wrong delivery address | Only from the profile; no tool accepts one | Yes |
| Model orders without a real yes | `user_words.py` needs a yes in a message sent after the preview | Genie only |
| Model forgets the user's price limit | `user_words.py` reads it from the message | Genie only |
| Model answers in the wrong language | `user_words.py` picks the language, the prompt states it | Genie only |

An MCP server sees tool calls, not the conversation. In another assistant, it cannot prove that a human said yes. There the confirmation id forces a preview first, and `place_order` is marked as a destructive tool so clients can ask for approval.

## How Genie decides: ask or act

The rule is in the system prompt in `app/genie.py`. Anything searchable (a dish, cuisine, price, taste or diet) means act. Nothing to search for, or "make it two" with an empty cart, means one question. Ordering always waits for a yes, and that part is code.

## Choices and their cost

- **Fallback between models.** If one fails or hits its limit, the next in `GENIE_MODELS` continues the same chat. Hidden reasoning data is dropped for the new model. A model that failed is tried last for 1 minute, or 15 after a daily limit.
- **Stateless MCP over Streamable HTTP.** Restarts and several workers are fine. The server cannot push messages to MCP clients, so they call `track_order`.
- **Bearer tokens, stored as hashes.** Simple, and what the tests need. Clients that only support OAuth need a bridge such as `mcp-remote`.
- **`/api/eval/token` is open** because the brief requires it. It creates only new, empty users.
- **A ninth tool, `update_cart_item`**, because "make it two" and "remove that" must set a quantity.
- **City centre as default location.** There is no geocoding, so delivery times are estimates.
