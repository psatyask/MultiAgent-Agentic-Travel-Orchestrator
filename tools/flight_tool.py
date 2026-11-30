import os 
import re 
import certifi
import airportsdata
import pycountry
import requests
from dotenv import load_dotenv

load_dotenv()

os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

API_KEY = os.getenv("AVIATIONSTACK_API_KEY")

# Default origin when user says only destination, e.g. "Japan trip"
# Change this if your default location is not Bangladesh/Dhaka.
DEFAULT_ORIGIN_IATA = os.getenv("DEFAULT_ORIGIN_IATA", "DAC")


BASE_URL = "https://api.aviationstack.com/v1/flights"

# Max API calls for one country-to-country search (each airport pair is one call).
# The AviationStack free plan has a small monthly request limit, so keep this low.
MAX_API_CALLS_PER_SEARCH = int(os.getenv("MAX_API_CALLS_PER_SEARCH", "10"))


AIRPORTS = airportsdata.load("IATA")



COUNTRY_ALIASES = {
    "usa": "US",
    "u.s.a": "US",
    "u.s.": "US",
    "america": "US",
    "united states": "US",
    "uk": "GB",
    "u.k.": "GB",
    "britain": "GB",
    "england": "GB",
    "uae": "AE",
    "dubai": "AE",
    "south korea": "KR",
    "korea": "KR",
    "russia": "RU",
    "vietnam": "VN",
    "bangladesh": "BD",
    "india": "IN",
    "japan": "JP",
    "china": "CN",
    "singapore": "SG",
    "malaysia": "MY",
    "thailand": "TH",
    "indonesia": "ID",
    "nepal": "NP",
    "qatar": "QA",
    "saudi arabia": "SA",
    "turkey": "TR",
    "canada": "CA",
    "australia": "AU",
    "germany": "DE",
    "france": "FR",
    "italy": "IT",
    "spain": "ES",
}


# International airports per country (IATA codes).
# The FIRST airport in each list is the main hub used for country-level search.
COUNTRY_AIRPORTS = {
    "BD": ("DAC", "CGP", "ZYL"),
    "IN": ("DEL", "BOM", "BLR", "MAA", "HYD", "CCU", "COK", "AMD",
           "GOI", "GOX", "TRV", "ATQ", "LKO", "JAI"),
    "NP": ("KTM", "BWA", "PKR"),
    "JP": ("NRT", "HND", "KIX", "NGO", "FUK", "CTS", "OKA"),
    "CN": ("PEK", "PKX", "PVG", "CAN", "SZX", "TFU", "CTU", "CKG", "XIY", "KMG"),
    "KR": ("ICN", "GMP", "PUS", "CJU"),
    "SG": ("SIN",),
    "MY": ("KUL", "PEN", "BKI", "KCH", "JHB"),
    "TH": ("BKK", "DMK", "HKT", "CNX", "USM"),
    "ID": ("CGK", "DPS", "SUB", "KNO", "UPG"),
    "AE": ("DXB", "AUH", "SHJ", "DWC"),
    "QA": ("DOH",),
    "SA": ("JED", "RUH", "DMM", "MED"),
    "TR": ("IST", "SAW", "AYT", "ESB", "ADB"),
    "GB": ("LHR", "LGW", "MAN", "STN", "LTN", "EDI", "BHX", "GLA"),
    "DE": ("FRA", "MUC", "BER", "DUS", "HAM", "STR", "CGN"),
    "FR": ("CDG", "ORY", "NCE", "LYS", "MRS"),
    "IT": ("FCO", "MXP", "VCE", "BGY", "NAP", "BLQ"),
    "ES": ("MAD", "BCN", "AGP", "PMI", "ALC"),
    "US": ("JFK", "LAX", "ORD", "ATL", "SFO", "DFW", "MIA", "IAD",
           "EWR", "IAH", "SEA", "BOS"),
    "CA": ("YYZ", "YVR", "YUL", "YYC", "YEG", "YOW", "YHZ"),
    "AU": ("SYD", "MEL", "BNE", "PER", "ADL", "OOL", "CNS"),
}

# Preferred main airport for country-level search (same values as before)
COUNTRY_MAIN_AIRPORT = {
    country: airports[0] for country, airports in COUNTRY_AIRPORTS.items()
}


def get_country_airports(country_code: str):
    """All known international airports for a country, main hub first."""
    if not country_code:
        return []
    airports = COUNTRY_AIRPORTS.get(country_code.upper(), ())
    return [code for code in airports if code in AIRPORTS]

CITY_MAIN_AIRPORT = {
    "dhaka": "DAC",
    "delhi": "DEL",
    "new delhi": "DEL",
    "mumbai": "BOM",
    "kolkata": "CCU",
    "chennai": "MAA",
    "bangalore": "BLR",
    "bengaluru": "BLR",
    "tokyo": "NRT",
    "osaka": "KIX",
    "kyoto": "KIX",
    "new york": "JFK",
    "london": "LHR",
    "dubai": "DXB",
    "singapore": "SIN",
    "kuala lumpur": "KUL",
    "bangkok": "BKK",
    "doha": "DOH",
    "istanbul": "IST",
    "toronto": "YYZ",
    "sydney": "SYD",
    "paris": "CDG",
    "rome": "FCO",
    "madrid": "MAD",
    "frankfurt": "FRA",
}


def clean_text(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    stop_words = [
        "flight", "flights", "ticket", "tickets", "trip", "travel",
        "plan", "complete", "days", "day", "including", "hotel",
        "hotels", "sightseeing", "under", "budget", "info", "information"
    ]
    words = [w for w in text.split() if w not in stop_words]
    return " ".join(words).strip()



def country_name_to_code(text: str):
    text = clean_text(text)

    if text in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[text]

    try:
        country = pycountry.countries.lookup(text)
        return country.alpha_2
    except LookupError:
        pass

    # Detect country name inside longer text
    for country in pycountry.countries:
        country_name = country.name.lower()
        if country_name in text:
            return country.alpha_2

    for alias, code in COUNTRY_ALIASES.items():
        if alias in text:
            return code

    return None



def airport_country_matches(airport: dict, country_code: str) -> bool:
    airport_country = str(airport.get("country", "")).upper().strip()

    if airport_country == country_code:
        return True

    try:
        country = pycountry.countries.get(alpha_2=country_code)
        if country and airport_country.lower() == country.name.lower():
            return True
    except Exception:
        pass

    return False




def get_best_airport_for_country(country_code: str):
    # Use the main hub, or the next listed airport if the hub is missing
    # from the airportsdata database
    preferred_airports = get_country_airports(country_code)

    if preferred_airports:
        return preferred_airports[0]

    candidates = []

    for iata, airport in AIRPORTS.items():
        if not iata:
            continue

        if airport_country_matches(airport, country_code):
            name = str(airport.get("name", "")).lower()
            city = str(airport.get("city", "")).lower()

            score = 0

            if "international" in name:
                score += 50
            if "intl" in name:
                score += 40
            if "capital" in name:
                score += 20
            if city:
                score += 5

            candidates.append((score, iata))

    if not candidates:
        return None

    candidates.sort(reverse=True)
    return candidates[0][1]




def resolve_location_to_iata(location: str):
    """
    Converts country/city/airport/IATA into IATA code.

    Examples:
    Bangladesh -> DAC
    Japan -> NRT
    Dhaka -> DAC
    Tokyo -> NRT
    DAC -> DAC
    """

    if not location:
        return None

    raw_location = location.strip()

    # Direct IATA code
    if re.fullmatch(r"[A-Za-z]{3}", raw_location):
        code = raw_location.upper()
        if code in AIRPORTS:
            return code

    location_clean = clean_text(raw_location)

    if not location_clean:
        return None

    # City preferred airport
    if location_clean in CITY_MAIN_AIRPORT:
        return CITY_MAIN_AIRPORT[location_clean]

    # Country preferred airport
    country_code = country_name_to_code(location_clean)
    if country_code:
        airport = get_best_airport_for_country(country_code)
        if airport:
            return airport

    # Exact city match from airport database
    city_matches = []

    for iata, airport in AIRPORTS.items():
        city = str(airport.get("city", "")).lower().strip()
        name = str(airport.get("name", "")).lower().strip()

        score = 0

        if city == location_clean:
            score += 100
        elif location_clean in city:
            score += 70

        if location_clean in name:
            score += 50

        if "international" in name:
            score += 10

        if score > 0:
            city_matches.append((score, iata))

    if city_matches:
        city_matches.sort(reverse=True)
        return city_matches[0][1]

    return None




def resolve_location_to_iatas(location: str):
    """
    Like resolve_location_to_iata, but returns a list of airports.

    A country gives all of its international airports, main hub first.
    A city or IATA code gives one airport.

    Examples:
    India -> ["DEL", "BOM", "BLR", ...]
    Japan -> ["NRT", "HND", "KIX", ...]
    Tokyo -> ["NRT"]
    DAC   -> ["DAC"]
    """

    if not location:
        return []

    raw_location = location.strip()

    # Direct IATA code or a known city: one airport
    if re.fullmatch(r"[A-Za-z]{3}", raw_location) and raw_location.upper() in AIRPORTS:
        return [raw_location.upper()]

    location_clean = clean_text(raw_location)

    if location_clean in CITY_MAIN_AIRPORT:
        return [CITY_MAIN_AIRPORT[location_clean]]

    # Country: all of its listed international airports
    country_code = country_name_to_code(location_clean)
    if country_code:
        airports = get_country_airports(country_code)
        if airports:
            return airports

    single = resolve_location_to_iata(raw_location)
    return [single] if single else []


def find_location_mentions(query: str):
    """
    Finds country or city names inside a natural language query.
    """

    q = query.lower()
    mentions = []

    # Country aliases
    for alias in COUNTRY_ALIASES:
        if re.search(rf"\b{re.escape(alias)}\b", q):
            mentions.append(alias)

    # Country names from pycountry
    for country in pycountry.countries:
        name = country.name.lower()
        if len(name) >= 4 and re.search(rf"\b{re.escape(name)}\b", q):
            mentions.append(name)

    # City names from our preferred city map
    for city in CITY_MAIN_AIRPORT:
        if re.search(rf"\b{re.escape(city)}\b", q):
            mentions.append(city)

    # Remove duplicate while keeping order
    unique_mentions = []
    for item in mentions:
        if item not in unique_mentions:
            unique_mentions.append(item)

    return unique_mentions


def parse_route(query: str):
    """
    Returns:
    dep_iata, arr_iata

    Can return:
    None, None  -> global live flights
    DAC, NRT    -> filtered route
    DAC, None   -> all flights from DAC
    None, NRT   -> all flights to NRT
    """
    return _parse_route(query, as_list=False)


def parse_route_airports(query: str):
    """
    Like parse_route, but returns lists of airports, so country searches
    cover every airport in that country.

    "trip to Japan from India" -> (["DEL", "BOM", ...], ["NRT", "HND", ...])
    "from Dhaka to Tokyo"      -> (["DAC"], ["NRT"])
    "all flights"              -> ([], [])
    """
    return _parse_route(query, as_list=True)


def _parse_route(query: str, as_list: bool):
    """Shared route parser. as_list=True returns lists of airports."""

    resolve = resolve_location_to_iatas if as_list else resolve_location_to_iata
    empty = [] if as_list else None

    def single(code):
        return [code] if as_list else code

    q = query.strip()
    q_lower = q.lower()

    # Global / all-country query
    global_keywords = [
        "all country",
        "all countries",
        "global flight",
        "global flights",
        "all flight",
        "all flights",
        "worldwide flight",
        "worldwide flights",
    ]

    if any(keyword in q_lower for keyword in global_keywords):
        return empty, empty

    # Direct IATA code route: DAC to NRT
    codes = re.findall(r"\b[A-Z]{3}\b", q)

    if len(codes) >= 2:
        dep = codes[0].upper()
        arr = codes[1].upper()
        return single(dep), single(arr)

    # Pattern: from X to Y
    match = re.search(
        r"\bfrom\s+(.+?)\s+\bto\s+(.+?)(?:\s+(?:on|for|under|including|with|in|at)\b|[.!?]|$)",
        q_lower,
    )

    if match:
        origin_text = match.group(1)
        dest_text = match.group(2)

        dep_iata = resolve(origin_text)
        arr_iata = resolve(dest_text)

        return dep_iata, arr_iata

    # Pattern: to Y from X
    match = re.search(
        r"\bto\s+(.+?)\s+\bfrom\s+(.+?)(?:\s+(?:on|for|under|including|with|in|at)\b|[.!?]|$)",
        q_lower,
    )

    if match:
        dest_text = match.group(1)
        origin_text = match.group(2)

        dep_iata = resolve(origin_text)
        arr_iata = resolve(dest_text)

        return dep_iata, arr_iata

    # Pattern: flights from X
    match = re.search(r"\bfrom\s+(.+?)(?:[.!?]|$)", q_lower)

    if match:
        origin_text = match.group(1)
        dep_iata = resolve(origin_text)
        return dep_iata, empty

    # Pattern: flights to X
    match = re.search(r"\bto\s+(.+?)(?:[.!?]|$)", q_lower)

    if match:
        dest_text = match.group(1)
        arr_iata = resolve(dest_text)
        return empty, arr_iata

    # Fallback: find country/city mentions
    mentions = find_location_mentions(q)

    if len(mentions) >= 2:
        dep_iata = resolve(mentions[0])
        arr_iata = resolve(mentions[1])
        return dep_iata, arr_iata

    if len(mentions) == 1:
        arr_iata = resolve(mentions[0])
        return single(DEFAULT_ORIGIN_IATA), arr_iata

    return empty, empty


def format_flight(flight: dict):
    airline = flight.get("airline", {}).get("name") or "Unknown airline"
    flight_number = flight.get("flight", {}).get("iata") or "Unknown flight number"
    status = flight.get("flight_status") or "Unknown"

    dep = flight.get("departure", {}) or {}
    arr = flight.get("arrival", {}) or {}

    dep_airport = dep.get("airport") or "Unknown departure airport"
    dep_iata = dep.get("iata") or "Unknown"
    dep_terminal = dep.get("terminal") or "N/A"
    dep_gate = dep.get("gate") or "N/A"
    dep_scheduled = dep.get("scheduled") or "Unknown"
    dep_delay = dep.get("delay")
    dep_delay_text = f"{dep_delay} minutes" if dep_delay is not None else "N/A"

    arr_airport = arr.get("airport") or "Unknown arrival airport"
    arr_iata = arr.get("iata") or "Unknown"
    arr_terminal = arr.get("terminal") or "N/A"
    arr_gate = arr.get("gate") or "N/A"
    arr_scheduled = arr.get("scheduled") or "Unknown"
    arr_delay = arr.get("delay")
    arr_delay_text = f"{arr_delay} minutes" if arr_delay is not None else "N/A"

    return f"""
Airline: {airline}
Flight: {flight_number}
Status: {status}

Departure:
- Airport: {dep_airport}
- IATA: {dep_iata}
- Terminal: {dep_terminal}
- Gate: {dep_gate}
- Scheduled: {dep_scheduled}
- Delay: {dep_delay_text}

Arrival:
- Airport: {arr_airport}
- IATA: {arr_iata}
- Terminal: {arr_terminal}
- Gate: {arr_gate}
- Scheduled: {arr_scheduled}
- Delay: {arr_delay_text}
""".strip()


def _fetch_flights(dep_iata=None, arr_iata=None, limit: int = 10):
    """One AviationStack request. Returns (flights, error_message)."""
    params = {
        "access_key": API_KEY,
        "limit": min(limit, 100),
    }

    if dep_iata:
        params["dep_iata"] = dep_iata

    if arr_iata:
        params["arr_iata"] = arr_iata

    try:
        response = requests.get(BASE_URL, params=params, timeout=30)
        data = response.json()
    except requests.exceptions.RequestException as e:
        return [], f"Flight API request failed: {e}"
    except ValueError:
        return [], "Flight API returned invalid JSON."

    if "error" in data:
        error = data["error"]
        return [], (
            "Flight API error:\n"
            f"Code: {error.get('code', 'Unknown')}\n"
            f"Message: {error.get('message', 'Unknown error')}"
        )

    return data.get("data", []) or [], None


def _airport_pairs(dep_list, arr_list):
    """
    Airport pairs to query, main hubs first.
    e.g. DEL-NRT, DEL-HND, BOM-NRT, DEL-KIX, BOM-HND, BLR-NRT, ...
    """
    deps = dep_list or [None]
    arrs = arr_list or [None]

    pairs = [
        (i + j, i, dep, arr)
        for i, dep in enumerate(deps)
        for j, arr in enumerate(arrs)
    ]
    pairs.sort(key=lambda p: (p[0], p[1]))
    return [(dep, arr) for _, _, dep, arr in pairs]


def _route_label(airports):
    if not airports:
        return ""
    if len(airports) <= 6:
        return "/".join(airports)
    return "/".join(airports[:6]) + f" (+{len(airports) - 6} more)"


def search_flights(query: str, limit: int = 10):
    if not API_KEY:
        return (
            "Flight API error: AVIATIONSTACK_API_KEY is missing.\n"
            "Please add this in your .env file:\n"
            "AVIATIONSTACK_API_KEY=your_api_key_here"
        )

    dep_list, arr_list = parse_route_airports(query)

    pairs = _airport_pairs(dep_list, arr_list)
    pairs_to_check = pairs[:max(1, MAX_API_CALLS_PER_SEARCH)]

    flight_data = []
    seen = set()
    last_error = None
    successful_calls = 0

    for dep_iata, arr_iata in pairs_to_check:
        flights, error = _fetch_flights(dep_iata, arr_iata, limit)

        if error:
            last_error = error
            # Bad key or quota used up: stop instead of wasting more calls
            if "Code:" in error and any(
                word in error.lower()
                for word in ("access", "key", "limit", "usage", "quota")
            ):
                break
            continue

        successful_calls += 1

        for flight in flights:
            key = (
                (flight.get("flight") or {}).get("iata"),
                (flight.get("departure") or {}).get("scheduled"),
            )
            if key in seen:
                continue
            seen.add(key)
            flight_data.append(flight)

        if len(flight_data) >= limit:
            break

    if successful_calls == 0 and last_error:
        return last_error

    dep_text = _route_label(dep_list)
    arr_text = _route_label(arr_list)

    skipped_note = ""
    if len(pairs) > len(pairs_to_check):
        skipped_note = (
            f"\n(Checked the first {len(pairs_to_check)} of {len(pairs)} airport pairs. "
            "Raise MAX_API_CALLS_PER_SEARCH in .env to check more.)"
        )

    if not flight_data:
        route_text = ""

        if dep_text and arr_text:
            route_text = f" for route {dep_text} to {arr_text}"
        elif dep_text:
            route_text = f" from {dep_text}"
        elif arr_text:
            route_text = f" to {arr_text}"

        return (
            f"No live flight data found{route_text}.{skipped_note}\n\n"
            "Note: AviationStack provides live/status flight data, not ticket prices. "
            "For actual fare prices, use a flight-pricing API such as Amadeus."
        )

    route_info = "Global live flights"

    if dep_text and arr_text:
        route_info = f"Live flights from {dep_text} to {arr_text}"
    elif dep_text:
        route_info = f"Live flights from {dep_text}"
    elif arr_text:
        route_info = f"Live flights to {arr_text}"

    formatted_flights = [format_flight(flight) for flight in flight_data[:limit]]

    return f"{route_info}{skipped_note}\n\n" + "\n\n---\n\n".join(formatted_flights)


if __name__ == "__main__":
    print(search_flights("Plan a 7 days Japan trip from USA"))
    print("\n" + "=" * 80 + "\n")
    print(search_flights("all country flight info"))