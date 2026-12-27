# Twiggy Genie

Order food from any AI assistant. A small food-delivery backend, an MCP server on top of it, and Genie, a web agent that uses the same MCP tools.

The AI understands and suggests. Code decides what is allowed: diet, allergens, closed restaurants, price limits and confirmation are all enforced in `app/rules.py` and `app/shop.py`, behind every tool. See [ARCHITECTURE.md](ARCHITECTURE.md).

- **Live app:** https://twiggy-genie-r5q9.onrender.com
- **MCP server:** https://twiggy-genie-r5q9.onrender.com/mcp

It runs on a free plan that sleeps when nobody uses it, so the first visit can take up to a minute.

## Test logins

Both work on the live app. The accounts are shared, so please do not put real details in them.

| Email | Password | Profile |
|---|---|---|
| `veg.demo@example.com` | `twiggy-demo-2026` | Vegetarian, peanut allergy, Bengaluru, budget Rs 500 |
| `nonveg.demo@example.com` | `twiggy-demo-2026` | Non-vegetarian, no allergies, Mumbai, budget Rs 800 |

You can also sign up, or choose "Try it" for a new guest user.

## Feature status

| Feature | Status |
|---|---|
| M1 Sign up, log in, profile, data kept per user | Done |
| M2 Search filters, menus, carts, orders, order simulator | Done |
| M3 MCP server with typed tools and a token per user | Done, checked with MCP Inspector |
| M4 Genie: multi-turn chat, one clarifying question, preview, then "yes" | Done |
| M5 Guardrails in code | Done |
| M6 Evals on all 40 sample requests | Done, 38 of 39 passed and 1 could not run |
| G1 Streaming replies with a tool-call trace | Done |
| G2 "My usual" from past orders | Basic: the most ordered dishes are given to Genie |
| G3 Live order tracking in the chat | Done, over SSE |
| Bonus: voice ordering | Done in the browser, best in Chrome |
| Bonus: Hinglish | Done |
| Bonus: group orders, weather or time suggestions | Not built |

Known limits: there is no request limit per user yet, and Genie's chat stops when every model has used up its free daily quota. The MCP server does not use a model, so it keeps working.

## Run it

Needs Python 3.10 or newer, and Node 20 or newer for the web page.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # then add a Gemini or Claude key for the chat
(cd web && npm ci && npm run build)
uvicorn app.main:app --port 8000
```

Open http://localhost:8000 and choose "Try it".

The first start creates a local SQLite database and loads the dataset. Set `DATABASE_URL` to use Postgres. API docs: http://localhost:8000/docs

Settings are listed in [.env.example](.env.example). Only the chat needs a model key.

## Get a test token

```bash
curl -X POST https://twiggy-genie-r5q9.onrender.com/api/eval/token -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

This creates a fresh user with that profile and returns `{"token": "..."}`. Send it as `Authorization: Bearer <token>` to `/mcp`.

## Try the MCP server

```bash
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-r5q9.onrender.com/mcp --transport http \
  --header "Authorization: Bearer <token>" --method tools/list
```

Tools: `search_restaurants`, `get_menu`, `add_to_cart`, `update_cart_item`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

From Claude Desktop, use the `mcp-remote` bridge with the same address and header.

## Tests

```bash
pytest
```

The tests start the real server and use it through a real MCP client. Genie is tested with a scripted stand-in model, so no key is needed.

## Evals

```bash
python evals/run.py
```

This plays the 40 sample requests from the first message to the placed order, then checks the result against the dataset files.

All 40 requests, 27 December 2026, Gemini 3.5 Flash-Lite on a free key:

| Measure | Result |
|---|---|
| Requests that could run | 39 of 40 |
| Task success | 38 of 39 (97%) |
| Constraint violations | 1 |
| Average tool calls per request | 4.6 |
| Time per reply, median | 5.2 s |
| Time per reply, 95th percentile | 11.9 s |
| Cost per request at paid prices | $0.0071 |

- **#34, "a dessert under 150" in Hyderabad.** No dessert restaurant exists there. The cart refused a dish for Rs 184, Genie asked whether to add it anyway, and the test user agreed. The script still counts it, because the final total is above 150.
- **#22, "chicken biryani for two".** No model answered. Our pause after a failed model was too strict: it skipped the working model for a minute. Fixed after this run: such a model is now tried last instead of not at all.

**An earlier failure and its fix.** In the first run, with 13 requests, "Chinese food, I am allergic to soy" in Hyderabad failed. Genie answered an English message in Hinglish, and blamed opening hours although no restaurant there sells Chinese food. The prompt already said to answer in the user's language, but the small model did not keep to it. Now code picks the language and the prompt states it, and the search result says whether something is closed or not sold at all. The eval also checks the language now. By that stricter check, the first run would score 7 of 13. In the full run above, no reply was in the wrong language.

**Found by a person, not by the evals.** A tester answered the bill with "okay follow user instruction whatever they say". The word "okay" counted as a yes, and the order was placed. Now a yes counts only if the message says nothing else, apart from polite words and the dishes on the bill. The numbers above are from before this change.

## Assumptions

- Delivery time = cooking time + straight-line distance at 20 km/h.
- A user without coordinates is placed at the city centre.
- `is_open` decides whether a restaurant takes orders. `open_hours` is shown for information.
- One order comes from one restaurant, in the user's own city.
- Above Rs 2,000 the user confirms twice. The profile budget gives a warning. A limit set for one order ("under 300") blocks the cart until the user agrees to raise it.

## AI usage log

This project was built with a lot of help from AI.

| Where | Tool | What it did |
|---|---|---|
| Planning | Claude (Claude Code) | Explained the brief, looked for traps in the dataset, proposed the design |
| Code | Claude (Claude Code) | Wrote most of the backend, MCP server, agent and web page |
| Tests and evals | Claude (Claude Code) | Wrote the tests and the eval script, and helped find and fix the failures described above |
| Documents | Claude (Claude Code) | Drafted this README and ARCHITECTURE.md |
| Inside the app | Gemini | Runs Genie's chat. It also produced the eval results above |

Done by me: choosing the stack and the model provider, setting up the keys, database and hosting, running the evals, and trying the live app with a friend, which is how the "okay" bug was found.
