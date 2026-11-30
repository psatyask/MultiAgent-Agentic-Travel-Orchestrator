from tools.tavily_tool import tavily_search
from tools.flight_tool import search_flights


# res = tavily_search("Best hotels in Birmingham, ALABAMA,USA")
flight_res = search_flights("Plan a 2 day trip to Japan from Hyderabad,India")
print(flight_res)