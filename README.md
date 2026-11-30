# MultiAgent-AgenticTravelPlanner

A multi-agent travel planner built with **LangGraph**. A single natural-language request
(e.g. *"Plan a trip from Atlanta, USA to Hyderabad, India for Dec 3 to Dec 31"*) runs through a
pipeline of agents that fetch live flight data, search hotels and generate a day-by-day itinerary.
Conversation state is persisted per thread in **PostgreSQL**.

**Stack:** FastAPI · LangGraph · OpenAI (`gpt-6.1-terra`) · PostgreSQL (`PostgresSaver`) · Tavily · AviationStack · vanilla JS frontend

---

## Architecture

```mermaid
flowchart LR
    START --> F[flight_agent]
    F --> H[hotel_agent]
    H --> I[itinerary_agent]
    I --> FA[final_agent]
    FA --> END
    F -. search_flights .-> AV[(AviationStack)]
    H -. tavily_search .-> TV[(Tavily)]
    I -. LLM .-> OA[(OpenAI)]
    FA -. LLM .-> OA
```

| Node | Type | Tool | Writes to state |
|---|---|---|---|
| `flight_agent` | Tool node | `search_flights` (AviationStack) | `flight_results` |
| `hotel_agent` | Tool node | `tavily_search` | `hotel_results` |
| `itinerary_agent` | LLM | OpenAI | `itinerary` |
| `final_agent` | LLM | OpenAI | `messages` (final answer) |

**State (`TravelState`)**

```python
messages: Annotated[list[AnyMessage], operator.add]   # appended by each node
user_query: str
flight_results: str
hotel_results: str
itinerary: str
llm_calls: int
```

**Persistence:** `PostgresSaver` checkpoints every step under `thread_id`. The same `thread_id`
continues a conversation; a new one starts a fresh trip.

---

## Flight tool (`tools/flight_tool.py`)

`search_flights(query: str, limit: int = 10) -> str`

1. **Route parsing.** Supports `from X to Y`, `to Y from X`, `Y trip from X`, raw IATA codes
   (`ATL to HYD`) and global queries (`all flights`). City is resolved before country, so
   `"usa, atlanta"` → `ATL` and `"hyderabad, india"` → `HYD` (country-scoped city lookup via `airportsdata`).
   A country alone expands to its international airports (`COUNTRY_AIRPORTS`, hub first).
2. **Date parsing.** `dec 3 to dec 31`, `Dec 3–31`, `3 Dec`, `2026-12-03`, `for 7 days`, `one way`.
   Missing year → next occurrence. No date → today + 14 days (flagged as assumed).
3. **Nonstop search.** Queries airport pairs, main hubs first (capped by `MAX_DIRECT_PAIRS`).
4. **One-stop connections.** If no nonstop exists, selects hubs from `CONNECTING_HUBS` whose
   great-circle detour is ≤ 1.3× (fallback 1.6×), then joins `origin→hub` and `hub→dest` legs.
   Codeshares are dropped; connections must satisfy `MIN_CONNECTION ≤ layover ≤ MAX_LAYOVER`;
   same-airline itineraries are ranked first, then by total travel time.
5. **Schedule projection.** AviationStack's real-time endpoint only returns recent flights, so each
   leg is reduced to *(flight number, local departure time, duration)* and projected onto the
   requested outbound/return dates using airport time zones.
6. **Output.** Markdown block for the LLM: route, dates, outbound and return options (flight numbers,
   local times, layovers, total duration), a Google Flights deep link for fares, and guardrails
   (no invented prices or flight numbers).

**Cost control:** per-search API budget (`MAX_API_CALLS_PER_SEARCH`), the second leg is skipped when the first returns nothing, and a JSON disk cache (`FLIGHT_CACHE_HOURS`) means repeat searches use no API calls.
A fresh round-trip search with connections uses ~13 calls.

> AviationStack provides schedule/status data only, **not fares**. Prices come from the booking link
> or are clearly labelled estimates.

---

## API

### `POST /api/travel`

```json
// request
{ "message": "Plan a trip from Atlanta, USA to Hyderabad, India for Dec 3 to Dec 31", "thread_id": null }

// response
{ "success": true, "thread_id": "user_9f3c...", "answer": "# Trip Summary ..." }
```

### `POST /api/travel/stream` (optional)

Server-Sent Events for live agent progress in the UI. One JSON object per `data:` line:

```json
{"type": "agent", "name": "flight_agent", "status": "start"}
{"type": "tool",  "name": "search_flights", "status": "end"}
{"type": "done",  "answer": "...", "thread_id": "..."}
{"type": "error", "error": "..."}
```

If this endpoint isn't there, the frontend falls back to `/api/travel` and shows estimated progress.

---

## Frontend

`templates/index.html`, `static/style.css` and `static/script.js`, with no build step.

- Mission-control view while generating: animated route, per-agent status board
  (`QUEUED → IN FLIGHT → LANDED`), active-tool indicators, timestamped log
- Markdown rendering (`marked`) with HTML sanitization (`DOMPurify`)
- PDF export (`html2pdf.js`), copy to clipboard, thread reset (**+ New trip**)
- Agent and tool mapping is configured in the `AGENTS` / `TOOLS` constants in `script.js`

---

## Setup

```bash
git clone <repo-url> && cd MultiAgent-AgenticTravelPlanner
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate

pip install fastapi uvicorn langgraph langgraph-checkpoint-postgres \
            langchain-core langchain-openai "psycopg[binary]" \
            tavily-python requests airportsdata pycountry python-dotenv certifi tzdata

uvicorn main:app --reload
```

`tzdata` is required on Windows for time-zone conversion.

### Environment variables (`.env`)

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `OPENAI_API_KEY` | ✔ | — | LLM for itinerary and final agents |
| `DATABASE_URL` | ✔ | — | PostgreSQL for the checkpointer (`sslmode=require` is added if missing) |
| `AVIATIONSTACK_API_KEY` | ✔ | — | Flight data |
| `TAVILY_API_KEY` | ✔ | — | Hotel search |
| `DEFAULT_ORIGIN_IATA` | | `ATL` | Origin when the query names only a destination |
| `MAX_API_CALLS_PER_SEARCH` | | `20` | AviationStack call budget per search |
| `MAX_HUBS_TO_CHECK` | | `4` | Connecting hubs tried when there's no nonstop |
| `MAX_DIRECT_PAIRS` | | `6` | Airport pairs tried for country-to-country routes |
| `FLIGHT_OPTIONS_PER_DIRECTION` | | `3` | Options returned per direction |
| `MIN_CONNECTION_MINUTES` | | `90` | Minimum layover |
| `MAX_LAYOVER_HOURS` | | `16` | Maximum layover |
| `FLIGHT_CACHE_HOURS` | | `12` | Response cache lifetime |
| `FLIGHT_CACHE_FILE` | | `.aviationstack_cache.json` | Cache location |

Add `.env` and `.aviationstack_cache.json` to `.gitignore`.

---

## Limitations

- Flight options are projected from recently observed schedules; carriers can change times or skip days.
  Confirm them with the booking link.
- No fare data. The AviationStack free tier is quota-limited (cache and budget help).
- One-stop connections only; two-stop routings aren't searched.
- The graph is a fixed linear pipeline (no supervisor routing or parallel branches yet).