# Twiggy Genie

Order food from any AI assistant. A small food-delivery backend, an MCP server on top of it, and Genie, a web agent that uses the same MCP tools.

The AI understands and suggests. Code decides what is allowed: diet, allergens, closed restaurants, price limits and confirmation are all enforced in `app/rules.py` and `app/shop.py`, behind every tool. See [ARCHITECTURE.md](ARCHITECTURE.md).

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

## Get a test token

```bash
curl -X POST http://localhost:8000/api/eval/token -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

This creates a fresh user with that profile and returns `{"token": "..."}`. Send it as `Authorization: Bearer <token>` to `/mcp`.

## Try the MCP server

```bash
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http \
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

First run, 27 December 2026, 13 requests (each different one once), Gemini 3.5 Flash-Lite:

| Measure | Result |
|---|---|
| Task success | 12 of 13 |
| Constraint violations | 0 |
| Average tool calls per request | 4.4 |
| Time per reply, median | 5.9 s |
| Cost per request at paid prices | $0.0072 |

**One failure and its fix.** "Chinese food, I am allergic to soy" in Hyderabad failed. Genie answered an English message in Hinglish, and blamed opening hours although no restaurant there sells Chinese food. The prompt already said to answer in the user's language, but the small model did not keep to it. Now code picks the language and the prompt states it, and the search result says whether something is closed or not sold at all. The eval also checks the language now. By that stricter check, the first run would score 7 of 13.

## Assumptions

- Delivery time = cooking time + straight-line distance at 20 km/h.
- A user without coordinates is placed at the city centre.
- `is_open` decides whether a restaurant takes orders. `open_hours` is shown for information.
- One order comes from one restaurant, in the user's own city.
- Above Rs 2,000 the user confirms twice. The profile budget gives a warning. A limit set for one order ("under 300") blocks the cart until the user agrees to raise it.
