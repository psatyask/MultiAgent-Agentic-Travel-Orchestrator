import asyncio
import os 
import certifi
from dotenv import load_dotenv

load_dotenv()

os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

from typing import TypedDict, Annotated
import operator
import uuid

import psycopg
from psycopg.rows import dict_row

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.postgres import PostgresSaver
from langchain_core.messages import (
    AnyMessage,
    HumanMessage,
    AIMessage,
    SystemMessage,
)
from langchain_openai import ChatOpenAI
# from tools.tavily_tool import tavily_search
from tools.flight_tool import search_flights
from mcp_client_test import tavily_mcp_search


def get_database_url():
    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise ValueError(
            "DATABASE_URL is missing. Please add your Render PostgreSQL External Database URL to .env"
        )

    if "sslmode=" not in database_url:
        separator = "&" if "?" in database_url else "?"
        database_url = f"{database_url}{separator}sslmode=require"

    return database_url


OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
if not OPENAI_API_KEY:
    raise ValueError("OPENAI_API_KEY is missing. Please add it to your .env file.")


# =========================
# LLM
# =========================

llm = ChatOpenAI(
    model="gpt-5.6-terra",
    api_key=OPENAI_API_KEY
    )


# =========================
# State
# =========================

class TravelState(TypedDict):
    messages: Annotated[list[AnyMessage], operator.add]
    user_query: str
    flight_results: str
    hotel_results: str
    itinerary: str
    llm_calls: int


# =========================
# Flight Agent
# =========================

def flight_agent(state: TravelState):
    query = state["user_query"]
    flight_data = search_flights(query)

    return {
        "flight_results": flight_data,
        "messages": [
            AIMessage(content="Flight results fetched.")
        ],
        "llm_calls": state.get("llm_calls", 0) + 1
    }



# =========================
# Hotel Agent
# =========================

def hotel_agent(state: TravelState):
    query = f"Best hotels for {state['user_query']}"
    hotel_results = asyncio.run(tavily_mcp_search(query))

    return {
        "hotel_results": hotel_results,
        "messages": [
            AIMessage(content="Hotel information fetched.")
        ],
        "llm_calls": state.get("llm_calls", 0) + 1
    }




# =========================
# Itinerary Agent
# =========================

def itinerary_agent(state: TravelState):
    prompt = f"""
Create a complete travel itinerary.

User Query:
{state['user_query']}

Flight Results:
{state['flight_results']}

Hotel Results:
{state['hotel_results']}

Make the itinerary practical, budget-aware, and easy to follow.
"""

    response = llm.invoke([
        SystemMessage(content="You are an expert travel planner."),
        HumanMessage(content=prompt)
    ])

    return {
        "itinerary": response.content,
        "messages": [response],
        "llm_calls": state.get("llm_calls", 0) + 1
    }



# =========================
# Final Response Agent
# =========================

def final_agent(state: TravelState):
    final_prompt = f"""
Generate the final travel response for the user.

User Request:
{state['user_query']}

Flights:
{state['flight_results']}

Hotels:
{state['hotel_results']}

Itinerary:
{state['itinerary']}

Format the final answer beautifully using these sections:

1. Trip Summary
2. Flight Information
3. Hotel Suggestions
4. Day-by-Day Itinerary
5. Estimated Budget
6. Final Recommendations

Important:
- Be clear and practical.
- Mention that live flight API may not provide ticket prices if pricing is unavailable.
- Keep the response useful for real travel planning.
"""

    response = llm.invoke([
        SystemMessage(content="You are a professional AI travel booking assistant."),
        HumanMessage(content=final_prompt)
    ])

    return {
        "messages": [response],
        "llm_calls": state.get("llm_calls", 0) + 1
    }


# =========================
# Build Graph
# =========================

graph = StateGraph(TravelState)

graph.add_node("flight_agent", flight_agent)
graph.add_node("hotel_agent", hotel_agent)
graph.add_node("itinerary_agent", itinerary_agent)
graph.add_node("final_agent", final_agent)

graph.add_edge(START, "flight_agent")
graph.add_edge("flight_agent", "hotel_agent")
graph.add_edge("hotel_agent", "itinerary_agent")
graph.add_edge("itinerary_agent", "final_agent")
graph.add_edge("final_agent", END)


# =========================
# PostgreSQL Checkpointer
# =========================
DATABASE_URL = get_database_url()

_conn = psycopg.connect(
    DATABASE_URL,
    autocommit=True,
    row_factory=dict_row
)

checkpointer = PostgresSaver(_conn)
checkpointer.setup()

travel_graph = graph.compile(checkpointer=checkpointer)



# =========================
# Function for FastAPI
# =========================

def run_travel_agent(user_input: str, thread_id: str | None = None):
    if not thread_id:
        thread_id = f"user_{uuid.uuid4().hex}"

    config = {
        "configurable": {
            "thread_id": thread_id
        }
    }

    result = travel_graph.invoke(
        {
            "messages": [
                HumanMessage(content=user_input)
            ],
            "user_query": user_input,
            "flight_results": "",
            "hotel_results": "",
            "itinerary": "",
            "llm_calls": 0
        },
        config=config
    )

    final_answer = result["messages"][-1].content

    return {
        "thread_id": thread_id,
        "answer": final_answer,
        "flight_results": result.get("flight_results", ""),
        "hotel_results": result.get("hotel_results", ""),
        "itinerary": result.get("itinerary", ""),
        "llm_calls": result.get("llm_calls", 0),
    }

# =========================
# Streaming version for the live UI (POST /api/travel/stream)
# =========================

# Which tool each agent uses, so the UI can light up the right tool
AGENT_TOOLS = {
    "flight_agent": ("aviationstack", "searching live flights"),
    "hotel_agent": ("tavily", "searching hotels"),
    "itinerary_agent": ("openai", "writing the itinerary"),
    "final_agent": ("openai", "formatting the final answer"),
}


def run_travel_agent_stream(user_input: str, thread_id: str | None = None):
    """
    Same as run_travel_agent, but yields progress events while the graph runs:
      {"type": "agent", "name": "flight_agent", "status": "start" | "end"}
      {"type": "tool",  "name": "aviationstack", "status": "start" | "end", "agent": ..., "detail": ...}
      {"type": "done",  "answer": "...", "thread_id": "..."}
      {"type": "error", "error": "..."}
    """
    if not thread_id:
        thread_id = f"user_{uuid.uuid4().hex}"

    config = {
        "configurable": {
            "thread_id": thread_id
        }
    }

    graph_input = {
        "messages": [
            HumanMessage(content=user_input)
        ],
        "user_query": user_input,
        "flight_results": "",
        "hotel_results": "",
        "itinerary": "",
        "llm_calls": 0
    }

    try:
        yield {"type": "tool", "name": "postgres", "status": "start", "detail": "loading conversation memory"}
        yield {"type": "tool", "name": "postgres", "status": "end"}

        # "debug" mode reports when each node (agent) starts and finishes
        for event in travel_graph.stream(graph_input, config=config, stream_mode="debug"):
            event_type = event.get("type")
            payload = event.get("payload") or {}
            name = payload.get("name")

            if name not in AGENT_TOOLS:
                continue

            tool, detail = AGENT_TOOLS[name]

            if event_type == "task":
                yield {"type": "agent", "name": name, "status": "start"}
                yield {"type": "tool", "name": tool, "status": "start", "agent": name, "detail": detail}

            elif event_type == "task_result":
                yield {"type": "tool", "name": tool, "status": "end", "agent": name}

                if payload.get("error"):
                    yield {"type": "error", "error": f"{name} failed: {payload['error']}"}
                    return

                yield {"type": "agent", "name": name, "status": "end"}

        state = travel_graph.get_state(config).values
        final_answer = state["messages"][-1].content

        yield {"type": "tool", "name": "postgres", "status": "start", "detail": "saving conversation"}
        yield {"type": "tool", "name": "postgres", "status": "end"}

        yield {"type": "done", "answer": final_answer, "thread_id": thread_id}

    except Exception as e:
        yield {"type": "error", "error": str(e)}