import os
import re
import json
import math
import time as time_module
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import quote

import certifi
import airportsdata
import pycountry
import requests
from dotenv import load_dotenv

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python < 3.9
    ZoneInfo = None

load_dotenv()

os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

API_KEY = os.getenv("AVIATIONSTACK_API_KEY")

# Default origin when user says only destination, e.g. "Japan trip"
# Change this in .env if your default location is not Atlanta.
DEFAULT_ORIGIN_IATA = os.getenv("DEFAULT_ORIGIN_IATA", "ATL")


BASE_URL = "https://api.aviationstack.com/v1/flights"

# Max AviationStack calls for one search (cached calls don't count).
# A round trip with connections needs about 2 + 4 per hub checked.
# The free plan has a small monthly request limit, so keep this low.
MAX_API_CALLS_PER_SEARCH = int(os.getenv("MAX_API_CALLS_PER_SEARCH", "20"))

# How many connecting hubs to try when there is no direct flight
MAX_HUBS_TO_CHECK = int(os.getenv("MAX_HUBS_TO_CHECK", "4"))

# How many airport pairs to try for direct flights (country-to-country searches)
MAX_DIRECT_PAIRS = int(os.getenv("MAX_DIRECT_PAIRS", "6"))

# How many flight options to show per direction
OPTIONS_PER_DIRECTION = int(os.getenv("FLIGHT_OPTIONS_PER_DIRECTION", "3"))

# Connection rules
MIN_CONNECTION = timedelta(minutes=int(os.getenv("MIN_CONNECTION_MINUTES", "90")))
MAX_LAYOVER = timedelta(hours=int(os.getenv("MAX_LAYOVER_HOURS", "16")))

# Cache API responses on disk so repeated searches don't use up the API quota
CACHE_HOURS = float(os.getenv("FLIGHT_CACHE_HOURS", "12"))
CACHE_FILE = os.getenv(
    "FLIGHT_CACHE_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".aviationstack_cache.json"),
)


AIRPORTS = airportsdata.load("IATA")



COUNTRY_ALIASES = {
    "usa": "US",
    "u.s.a": "US",
    "u.s.": "US",
    "us": "US",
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

# Every airport listed above, used to prefer major airports when a city has several
MAJOR_AIRPORTS = {code for airports in COUNTRY_AIRPORTS.values() for code in airports}


def get_country_airports(country_code: str):
    """All known international airports for a country, main hub first."""
    if not country_code:
        return []
    airports = COUNTRY_AIRPORTS.get(country_code.upper(), ())
    return [code for code in airports if code in AIRPORTS]


# Cities whose main airport should always win.
# Other cities are found automatically from the airportsdata database.
CITY_MAIN_AIRPORT = {
    "dhaka": "DAC",
    "delhi": "DEL",
    "new delhi": "DEL",
    "mumbai": "BOM",
    "kolkata": "CCU",
    "chennai": "MAA",
    "bangalore": "BLR",
    "bengaluru": "BLR",
    "hyderabad": "HYD",
    "tokyo": "NRT",
    "osaka": "KIX",
    "kyoto": "KIX",
    "new york": "JFK",
    "new york city": "JFK",
    "nyc": "JFK",
    "atlanta": "ATL",
    "chicago": "ORD",
    "washington": "IAD",
    "houston": "IAH",
    "dallas": "DFW",
    "london": "LHR",
    "dubai": "DXB",
    "abu dhabi": "AUH",
    "singapore": "SIN",
    "kuala lumpur": "KUL",
    "bangkok": "BKK",
    "doha": "DOH",
    "istanbul": "IST",
    "toronto": "YYZ",
    "sydney": "SYD",
    "paris": "CDG",
    "rome": "FCO",
    "milan": "MXP",
    "madrid": "MAD",
    "frankfurt": "FRA",
    "seoul": "ICN",
    "beijing": "PEK",
    "shanghai": "PVG",
}

# city name (lowercase) -> list of IATA codes, built once from airportsdata
CITY_INDEX = {}
for _iata, _airport in AIRPORTS.items():
    _city = str(_airport.get("city", "")).lower().strip()
    if _iata and _city:
        CITY_INDEX.setdefault(_city, []).append(_iata)


STOP_WORDS = {
    "flight", "flights", "ticket", "tickets", "trip", "travel",
    "plan", "complete", "days", "day", "including", "hotel",
    "hotels", "sightseeing", "under", "budget", "info", "information",
}


def clean_text(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    words = [w for w in text.split() if w not in STOP_WORDS]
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

    # Detect country name inside longer text, as whole words
    for country in pycountry.countries:
        country_name = country.name.lower()
        if re.search(rf"\b{re.escape(country_name)}\b", text):
            return country.alpha_2

    for alias, code in COUNTRY_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", text):
            return code

    return None


def _is_country_word(text: str) -> bool:
    """True if the text is just a country name or alias, e.g. 'usa', 'india'."""
    text = text.lower().strip()
    if text in COUNTRY_ALIASES:
        return True
    try:
        pycountry.countries.lookup(text)
        return True
    except LookupError:
        return False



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


def _find_city_airport(location_clean: str, country_code=None):
    """
    Finds a city inside the text and returns its main airport.
    Works for "atlanta", "usa atlanta", "hyderabad india", "atlanta georgia".
    When a country is also given, only airports in that country are used,
    so "hyderabad india" gives HYD and not Hyderabad, Pakistan.
    """
    words = location_clean.split()

    # Try longer phrases first: "new delhi" before "delhi"
    for size in range(min(3, len(words)), 0, -1):
        for start in range(0, len(words) - size + 1):
            phrase = " ".join(words[start:start + size])

            if len(phrase) < 3 or (_is_country_word(phrase) and phrase not in CITY_MAIN_AIRPORT):
                continue

            # 1) our preferred city list
            code = CITY_MAIN_AIRPORT.get(phrase)
            if code and (not country_code or AIRPORTS.get(code, {}).get("country") == country_code):
                return code

            # 2) any city in the airport database
            codes = CITY_INDEX.get(phrase, [])
            if country_code:
                codes = [c for c in codes if AIRPORTS[c].get("country") == country_code]
            if not codes:
                continue

            def score(c):
                name = str(AIRPORTS[c].get("name", "")).lower()
                s = 0
                if c in MAJOR_AIRPORTS:
                    s += 100
                if "international" in name or "intl" in name:
                    s += 50
                if "heliport" in name or "base" in name or "field" in name:
                    s -= 40
                return s

            return max(codes, key=score)

    return None


def _resolve(location: str):
    """
    Core resolver. Returns (airports, kind):
      kind = "iata" | "city" | "country" | "fuzzy" | None
    A city always wins over a country, so "usa, atlanta" -> ATL, not JFK.
    """
    if not location:
        return [], None

    raw_location = location.strip()

    # Direct IATA code, but not a country word like "usa" (USA is also an airport code)
    if re.fullmatch(r"[A-Za-z]{3}", raw_location):
        code = raw_location.upper()
        if code in AIRPORTS and not _is_country_word(raw_location) and raw_location.lower() not in CITY_MAIN_AIRPORT:
            return [code], "iata"

    location_clean = clean_text(raw_location)

    if not location_clean:
        return [], None

    country_code = country_name_to_code(location_clean)

    # City (limited to the country if one was mentioned)
    city_airport = _find_city_airport(location_clean, country_code)
    if city_airport:
        return [city_airport], "city"

    # Country
    if country_code:
        airports = get_country_airports(country_code)
        if airports:
            return airports, "country"
        best = get_best_airport_for_country(country_code)
        if best:
            return [best], "country"

    # Fuzzy match on airport city / name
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
        return [city_matches[0][1]], "fuzzy"

    return [], None


def resolve_location_to_iata(location: str):
    """
    Converts country/city/airport/IATA into IATA code.

    Examples:
    Bangladesh       -> DAC
    Japan            -> NRT
    Dhaka            -> DAC
    Tokyo            -> NRT
    DAC              -> DAC
    usa, atlanta     -> ATL
    hyderabad, india -> HYD
    """
    airports, _ = _resolve(location)
    return airports[0] if airports else None




def resolve_location_to_iatas(location: str):
    """
    Like resolve_location_to_iata, but returns a list of airports.

    A country gives all of its international airports, main hub first.
    A city or IATA code gives one airport.

    Examples:
    India        -> ["DEL", "BOM", "BLR", ...]
    Japan        -> ["NRT", "HND", "KIX", ...]
    Tokyo        -> ["NRT"]
    usa, atlanta -> ["ATL"]
    DAC          -> ["DAC"]
    """
    airports, _ = _resolve(location)
    return airports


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


# ---------------------------------------------------------
# Dates: "dec 3 to dec 31", "December 3, 2026", "3 Dec", "2026-12-03",
#        "dec 3-31", "for 7 days", "one way"
# ---------------------------------------------------------

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MONTH = "(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_YEAR = r"(?:,?\s*(\d{4}))?"

_DATE_PATTERNS = [
    # dec 3-31 / dec 3 to 31  (same month range)
    ("md_range", re.compile(rf"\b{_MONTH}\s+{_DAY}\s*(?:-|–|to|until|till)\s*{_DAY}\b(?!\s*(?:days?|nights?|[a-z]))" + _YEAR, re.I)),
    ("iso", re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")),
    ("md", re.compile(rf"\b{_MONTH}\s+{_DAY}\b" + _YEAR, re.I)),
    ("dm", re.compile(rf"\b{_DAY}\s+(?:of\s+)?{_MONTH}\b" + _YEAR, re.I)),
]


def _make_date(year, month, day, today):
    try:
        if year:
            return date(int(year), int(month), int(day))
        d = date(today.year, int(month), int(day))
        return d if d >= today else date(today.year + 1, int(month), int(day))
    except ValueError:
        return None


def _find_dates(text: str, today=None):
    """Returns list of (date, start, end) in the order they appear."""
    today = today or date.today()
    found = []
    taken = []

    for kind, pattern in _DATE_PATTERNS:
        for m in pattern.finditer(text):
            if any(m.start() < e and m.end() > s for s, e in taken):
                continue

            if kind == "md_range":
                month = MONTHS[m.group(1).lower()]
                first = _make_date(m.group(4), month, m.group(2), today)
                second = _make_date(m.group(4) or (first.year if first else None), month, m.group(3), today)
                for d in (first, second):
                    if d:
                        found.append((d, m.start(), m.end()))
            elif kind == "iso":
                d = _make_date(m.group(1), m.group(2), m.group(3), today)
                if d:
                    found.append((d, m.start(), m.end()))
            elif kind == "md":
                d = _make_date(m.group(3), MONTHS[m.group(1).lower()], m.group(2), today)
                if d:
                    found.append((d, m.start(), m.end()))
            else:  # dm
                d = _make_date(m.group(3), MONTHS[m.group(2).lower()], m.group(1), today)
                if d:
                    found.append((d, m.start(), m.end()))

            taken.append((m.start(), m.end()))

    found.sort(key=lambda x: x[1])
    return found


def _strip_dates(text: str) -> str:
    """Removes dates so they don't get mixed into place names."""
    for _, pattern in _DATE_PATTERNS:
        text = pattern.sub(" ", text)
    text = re.sub(r"\b(?:between|from)\s+(?=and\b|to\b|$)", " ", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def parse_trip_dates(query: str, today=None):
    """
    Returns dict: depart (date), return (date or None), assumed (bool).

    "dec 3 to dec 31"        -> Dec 3, Dec 31
    "7 days Japan trip"      -> (no date) today + 14 days, return 6 days later, assumed=True
    "one way on March 5"     -> Mar 5, no return
    """
    today = today or date.today()
    found = [d for d, _, _ in _find_dates(query, today)]
    q = query.lower()

    one_way = bool(re.search(r"\bone[\s-]?way\b", q))
    depart = found[0] if found else None
    ret = found[1] if len(found) > 1 and not one_way else None
    assumed = False

    if depart is None:
        depart = today + timedelta(days=14)
        assumed = True

    if ret is None and not one_way:
        length = re.search(r"\b(\d{1,3})\s*-?\s*(days?|nights?)\b", q)
        if length:
            n = int(length.group(1))
            ret = depart + timedelta(days=n if length.group(2).startswith("night") else max(1, n - 1))

    if ret and ret < depart:
        try:
            ret = ret.replace(year=ret.year + 1)
        except ValueError:
            ret = None

    return {"depart": depart, "return": ret, "assumed": assumed, "one_way": one_way}


# ---------------------------------------------------------
# Route parsing
# ---------------------------------------------------------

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

    "trip to Japan from India"          -> (["DEL", "BOM", ...], ["NRT", "HND", ...])
    "from usa, atlanta to hyderabad"    -> (["ATL"], ["HYD"])
    "all flights"                       -> ([], [])
    """
    return _parse_route(query, as_list=True)


def _parse_route(query: str, as_list: bool):
    """Shared route parser. as_list=True returns lists of airports."""

    resolve = resolve_location_to_iatas if as_list else resolve_location_to_iata
    empty = [] if as_list else None

    def single(code):
        return [code] if as_list else code

    q = _strip_dates(query.strip())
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

    # Direct IATA code route: DAC to NRT (but not "USA", "UAE" ...)
    codes = [
        c for c in re.findall(r"\b[A-Z]{3}\b", q)
        if c in AIRPORTS and not _is_country_word(c)
    ]

    if len(codes) >= 2:
        dep = codes[0].upper()
        arr = codes[1].upper()
        return single(dep), single(arr)

    stop = r"(?:\s+(?:on|for|under|including|with|in|at|during|between|starting|returning|leaving|and\s+back)\b|[.!?]|$)"

    # Pattern: from X to Y
    match = re.search(rf"\bfrom\s+(.+?)\s+\bto\s+(.+?){stop}", q_lower)

    if match:
        origin_text = match.group(1)
        dest_text = match.group(2)

        dep_iata = resolve(origin_text)
        arr_iata = resolve(dest_text)

        return dep_iata, arr_iata

    # Pattern: to Y from X
    match = re.search(rf"\bto\s+(.+?)\s+\bfrom\s+(.+?){stop}", q_lower)

    if match:
        dest_text = match.group(1)
        origin_text = match.group(2)

        dep_iata = resolve(origin_text)
        arr_iata = resolve(dest_text)

        return dep_iata, arr_iata

    # Pattern: "Japan trip from Bangladesh" -> destination before "from"
    match = re.search(rf"\bfrom\s+(.+?){stop}", q_lower)

    if match:
        origin_text = match.group(1)
        dep_iata = resolve(origin_text)

        before = q_lower[:match.start()]
        mentions = [m for m in find_location_mentions(before)]
        if mentions:
            return dep_iata, resolve(mentions[-1])

        return dep_iata, empty

    # Pattern: flights to X
    match = re.search(rf"\bto\s+(.+?){stop}", q_lower)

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


# ---------------------------------------------------------
# AviationStack calls (with cache and a per-search call budget)
# ---------------------------------------------------------

_cache = None


def _load_cache():
    global _cache
    if _cache is None:
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                _cache = json.load(f)
        except (OSError, ValueError):
            _cache = {}
    return _cache


def _save_cache():
    try:
        now = time_module.time()
        fresh = {k: v for k, v in _cache.items() if now - v.get("saved", 0) < CACHE_HOURS * 3600}
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(fresh, f)
    except OSError:
        pass


class _Budget:
    def __init__(self, calls):
        self.left = calls
        self.used = 0

    def take(self):
        if self.left <= 0:
            return False
        self.left -= 1
        self.used += 1
        return True


def _fetch_flights(dep_iata=None, arr_iata=None, limit: int = 10, budget=None):
    """One AviationStack request (or cache hit). Returns (flights, error_message)."""
    limit = min(limit, 100)
    key = f"{dep_iata or '*'}|{arr_iata or '*'}|{limit}"

    cache = _load_cache()
    hit = cache.get(key)
    if hit and time_module.time() - hit.get("saved", 0) < CACHE_HOURS * 3600:
        return hit["data"], None

    if budget is not None and not budget.take():
        return [], "BUDGET"

    params = {
        "access_key": API_KEY,
        "limit": limit,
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

    flights = data.get("data", []) or []
    cache[key] = {"saved": time_module.time(), "data": flights}
    _save_cache()
    return flights, None


def _is_fatal_error(error):
    """Bad key or quota used up: stop instead of wasting more calls."""
    return bool(error) and error != "BUDGET" and "Code:" in error and any(
        word in error.lower() for word in ("access", "key", "limit", "usage", "quota", "subscription")
    )


# ---------------------------------------------------------
# Turning live flights into schedules for the travel dates
# ---------------------------------------------------------

def _tz(name):
    if not name or ZoneInfo is None:
        return None
    try:
        return ZoneInfo(name)
    except Exception:
        return None


def _airport_tz(iata, given=None):
    return _tz(given) or _tz(AIRPORTS.get(iata or "", {}).get("tz"))


# Nicer city names for airports in CITY_MAIN_AIRPORT, e.g. IST -> Istanbul
_CITY_NAME = {}
for _name, _code in CITY_MAIN_AIRPORT.items():
    _CITY_NAME.setdefault(_code, _name.title())


def _airport_label(iata):
    airport = AIRPORTS.get(iata or "", {})
    city = _CITY_NAME.get(iata) or airport.get("city") or iata
    return f"{city} ({iata})"


def _make_leg(flight: dict):
    """
    Converts an AviationStack flight into a reusable schedule leg:
    flight number, airline, local departure time and flight duration.
    Returns None for codeshares and flights with missing/odd times.
    """
    info = flight.get("flight") or {}
    if info.get("codeshared"):
        return None  # same plane sold under another airline's number

    dep = flight.get("departure") or {}
    arr = flight.get("arrival") or {}
    dep_iata, arr_iata = dep.get("iata"), arr.get("iata")
    dep_s, arr_s = dep.get("scheduled"), arr.get("scheduled")

    if not (dep_iata and arr_iata and dep_s and arr_s and info.get("iata")):
        return None

    dep_tz = _airport_tz(dep_iata, dep.get("timezone"))
    arr_tz = _airport_tz(arr_iata, arr.get("timezone"))
    if not dep_tz or not arr_tz:
        return None

    try:
        # AviationStack times are local airport times (the "+00:00" suffix is not real)
        dep_local = datetime.fromisoformat(dep_s[:19])
        arr_local = datetime.fromisoformat(arr_s[:19])
        duration = arr_local.replace(tzinfo=arr_tz) - dep_local.replace(tzinfo=dep_tz)

        if not timedelta(minutes=20) <= duration <= timedelta(hours=22):
            # Fall back to the timestamps exactly as written
            duration = datetime.fromisoformat(arr_s) - datetime.fromisoformat(dep_s)
            if not timedelta(minutes=20) <= duration <= timedelta(hours=22):
                return None
    except ValueError:
        return None

    return {
        "flight": info["iata"],
        "airline": (flight.get("airline") or {}).get("name") or "Unknown airline",
        "dep": dep_iata,
        "arr": arr_iata,
        "dep_time": dep_local.time(),
        "duration": duration,
        "dep_tz": dep_tz,
        "arr_tz": arr_tz,
        "dep_terminal": dep.get("terminal"),
        "arr_terminal": arr.get("terminal"),
    }


def _legs_from(flights, deps=None, arrs=None):
    """Unique schedule legs (one per flight number) matching the airports."""
    legs = {}
    for flight in flights:
        leg = _make_leg(flight)
        if not leg:
            continue
        if deps and leg["dep"] not in deps:
            continue
        if arrs and leg["arr"] not in arrs:
            continue
        legs.setdefault(leg["flight"], leg)
    return list(legs.values())


def _on_date(leg, dep_date=None, dep_dt=None):
    """Places a leg on a calendar date. Returns (departure, arrival) aware datetimes."""
    if dep_dt is None:
        dep_dt = datetime.combine(dep_date, leg["dep_time"], tzinfo=leg["dep_tz"])
    arr_dt = (dep_dt.astimezone(timezone.utc) + leg["duration"]).astimezone(leg["arr_tz"])
    return dep_dt, arr_dt


def _connections(legs1, legs2, travel_date):
    """Builds one-stop itineraries: legs1 on travel_date, then the next good legs2."""
    options = []

    for a in legs1:
        a_dep, a_arr = _on_date(a, travel_date)

        for b in legs2:
            if b["dep"] != a["arr"] or b["arr"] == a["dep"]:
                continue

            b_dep = datetime.combine(a_arr.date(), b["dep_time"], tzinfo=b["dep_tz"])
            if b_dep < a_arr + MIN_CONNECTION:
                b_dep += timedelta(days=1)

            layover = b_dep - a_arr
            if layover > MAX_LAYOVER:
                continue

            b_dep, b_arr = _on_date(b, dep_dt=b_dep)
            total = b_arr - a_dep

            options.append({
                "legs": [(a, a_dep, a_arr), (b, b_dep, b_arr)],
                "layover": layover,
                "total": total,
                "same_airline": a["airline"] == b["airline"],
            })

    # Same airline first (usually one ticket, bags checked through), then fastest
    options.sort(key=lambda o: (not o["same_airline"], o["total"]))

    picked, per_hub = [], {}
    for option in options:
        hub = option["legs"][0][0]["arr"]
        if per_hub.get(hub, 0) >= 2:
            continue
        per_hub[hub] = per_hub.get(hub, 0) + 1
        picked.append(option)

    picked.sort(key=lambda o: (not o["same_airline"], o["total"]))
    return picked


# Big connecting hubs. Only the ones that are roughly "on the way" get checked.
CONNECTING_HUBS = [
    "DOH", "DXB", "IST", "LHR", "FRA", "AUH", "CDG", "AMS", "MUC", "ZRH",
    "JFK", "EWR", "ORD", "IAD", "YYZ", "SIN", "HKG", "ICN", "NRT", "HND",
    "BKK", "KUL", "DEL", "BOM", "JED", "ADD", "CAI", "MAD", "LIS", "HEL",
    "SFO", "LAX", "SEA", "DFW", "ATL", "IAH", "MIA", "SYD", "MEX", "PTY",
    "GRU", "BOG", "JNB", "NBO", "PEK", "PVG", "CAN", "TPE", "MNL",
]


def _distance_km(a, b):
    pa, pb = AIRPORTS[a], AIRPORTS[b]
    lat1, lon1, lat2, lon2 = map(math.radians, (pa["lat"], pa["lon"], pb["lat"], pb["lon"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def _pick_hubs(origin, dest, count):
    """Hubs that add little extra distance to the trip, biggest hubs first."""
    if origin not in AIRPORTS or dest not in AIRPORTS:
        return []

    direct = max(_distance_km(origin, dest), 1)
    picked = []

    for max_detour in (1.3, 1.6):
        for hub in CONNECTING_HUBS:
            if hub in picked or hub in (origin, dest) or hub not in AIRPORTS:
                continue
            if _distance_km(origin, hub) < 300 or _distance_km(hub, dest) < 300:
                continue
            detour = (_distance_km(origin, hub) + _distance_km(hub, dest)) / direct
            if detour <= max_detour:
                picked.append(hub)
            if len(picked) >= count:
                return picked

    return picked


def _plan_direction(dep_list, arr_list, travel_date, budget):
    """
    Finds options for one direction.
    1) direct flights between the airports
    2) if none, one-stop connections through nearby hubs
    """
    result = {"kind": None, "options": [], "hubs": [], "error": None}

    # 1) Direct flights
    direct_legs = []
    for dep_iata, arr_iata in _airport_pairs(dep_list, arr_list)[:max(1, MAX_DIRECT_PAIRS)]:
        flights, error = _fetch_flights(dep_iata, arr_iata, 100, budget)
        if error:
            result["error"] = error
            if _is_fatal_error(error) or error == "BUDGET":
                break
            continue
        direct_legs += _legs_from(flights, {dep_iata}, {arr_iata})
        if len(direct_legs) >= OPTIONS_PER_DIRECTION:
            break

    if direct_legs:
        options = []
        for leg in direct_legs:
            dep_dt, arr_dt = _on_date(leg, travel_date)
            options.append({"legs": [(leg, dep_dt, arr_dt)], "total": arr_dt - dep_dt, "layover": None, "same_airline": True})
        options.sort(key=lambda o: o["legs"][0][1])
        result.update(kind="direct", options=options[:OPTIONS_PER_DIRECTION], error=None)
        return result

    if _is_fatal_error(result["error"]):
        return result

    # 2) One-stop connections (between the main airports)
    origin, dest = dep_list[0], arr_list[0]
    hubs = _pick_hubs(origin, dest, MAX_HUBS_TO_CHECK)
    result["hubs"] = hubs
    all_options = []

    for hub in hubs:
        flights1, error = _fetch_flights(origin, hub, 100, budget)
        if error:
            result["error"] = error
            if _is_fatal_error(error) or error == "BUDGET":
                break
            continue

        legs1 = _legs_from(flights1, {origin}, {hub})
        if not legs1:
            continue  # nothing flies origin -> hub, skip the second call

        flights2, error = _fetch_flights(hub, dest, 100, budget)
        if error:
            result["error"] = error
            if _is_fatal_error(error) or error == "BUDGET":
                break
            continue

        legs2 = _legs_from(flights2, {hub}, {dest})
        all_options += _connections(legs1, legs2, travel_date)

    all_options.sort(key=lambda o: (not o["same_airline"], o["total"]))
    if all_options:
        result.update(kind="connection", options=all_options[:OPTIONS_PER_DIRECTION], error=None)

    return result


# ---------------------------------------------------------
# Output
# ---------------------------------------------------------

def _fmt_duration(td):
    minutes = int(td.total_seconds() // 60)
    return f"{minutes // 60}h {minutes % 60:02d}m"


def _fmt_dt(dt):
    return f"{dt.strftime('%H:%M')} ({dt.strftime('%a')} {dt.day} {dt.strftime('%b')})"


def _fmt_day(d):
    return f"{d.strftime('%A')}, {d.day} {d.strftime('%B %Y')}"


def _format_option(n, option):
    legs = option["legs"]
    first_dep = legs[0][1]
    last_arr = legs[-1][2]

    if len(legs) == 1:
        leg, dep_dt, arr_dt = legs[0]
        title = f"{n}. {leg['airline']} {leg['flight']} — nonstop"
    else:
        hub = legs[0][0]["arr"]
        airlines = " + ".join(dict.fromkeys(l[0]["airline"] for l in legs))
        numbers = " + ".join(l[0]["flight"] for l in legs)
        title = f"{n}. {airlines} {numbers} — 1 stop in {_airport_label(hub)}"

    lines = [title]

    for i, (leg, dep_dt, arr_dt) in enumerate(legs):
        terminal = f", Terminal {leg['dep_terminal']}" if leg.get("dep_terminal") else ""
        lines.append(
            f"   - {leg['flight']} ({leg['airline']}): {leg['dep']} {_fmt_dt(dep_dt)}{terminal} → "
            f"{leg['arr']} {_fmt_dt(arr_dt)} · {_fmt_duration(leg['duration'])}"
        )
        if i == 0 and len(legs) > 1:
            lines.append(f"   - Layover: {_fmt_duration(option['layover'])} in {_airport_label(leg['arr'])}")

    total = last_arr.astimezone(timezone.utc) - first_dep.astimezone(timezone.utc)
    extra = ""
    if len(legs) > 1:
        extra = " · same airline, usually one ticket with bags checked through" if option["same_airline"] \
            else " · different airlines, check that it's sold as one ticket"
    lines.append(f"   - Total travel time: {_fmt_duration(total)}, arrives {_fmt_day(last_arr.date())}{extra}")

    return "\n".join(lines)


def _format_direction(title, dep_list, arr_list, travel_date, result):
    origin = _route_label(dep_list) if len(dep_list) > 1 else _airport_label(dep_list[0])
    dest = _route_label(arr_list) if len(arr_list) > 1 else _airport_label(arr_list[0])

    lines = [f"## {title}: {origin} → {dest} on {_fmt_day(travel_date)}"]

    if result["options"]:
        if result["kind"] == "direct":
            lines.append("Nonstop flights operate on this route:")
        else:
            lines.append(
                "No nonstop flights found on this route. Best one-stop connections "
                f"(checked via {', '.join(_airport_label(h) for h in result['hubs'])}):"
            )
        lines.append("")
        lines += [_format_option(i + 1, o) for i, o in enumerate(result["options"])]
    else:
        lines.append("No matching flights found in the live data for this direction.")
        if result["hubs"]:
            lines.append(f"Connections checked via: {', '.join(result['hubs'])}.")
        if result["error"] == "BUDGET":
            lines.append("(Stopped early: MAX_API_CALLS_PER_SEARCH reached.)")
        elif result["error"]:
            lines.append(result["error"])

    return "\n".join(lines)


def _booking_link(origin, dest, depart, ret):
    text = f"Flights from {origin} to {dest} on {depart.isoformat()}"
    if ret:
        text += f" through {ret.isoformat()}"
    return f"https://www.google.com/travel/flights?q={quote(text)}"


def _route_label(airports):
    if not airports:
        return ""
    if len(airports) <= 6:
        return "/".join(airports)
    return "/".join(airports[:6]) + f" (+{len(airports) - 6} more)"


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


def _search_live_list(dep_list, arr_list, limit, budget):
    """Old behaviour for global / one-sided searches: a list of live flights."""
    flight_data, seen, last_error, ok = [], set(), None, 0

    for dep_iata, arr_iata in _airport_pairs(dep_list, arr_list)[:max(1, MAX_DIRECT_PAIRS)]:
        flights, error = _fetch_flights(dep_iata, arr_iata, limit, budget)
        if error:
            last_error = error
            if _is_fatal_error(error) or error == "BUDGET":
                break
            continue
        ok += 1
        for flight in flights:
            key = ((flight.get("flight") or {}).get("iata"), (flight.get("departure") or {}).get("scheduled"))
            if key not in seen:
                seen.add(key)
                flight_data.append(flight)
        if len(flight_data) >= limit:
            break

    if ok == 0 and last_error and last_error != "BUDGET":
        return last_error

    dep_text, arr_text = _route_label(dep_list), _route_label(arr_list)

    if not flight_data:
        where = f" from {dep_text}" if dep_text else f" to {arr_text}" if arr_text else ""
        return (
            f"No live flight data found{where}.\n\n"
            "Note: AviationStack provides live/status flight data, not ticket prices."
        )

    route_info = "Global live flights"
    if dep_text:
        route_info = f"Live flights from {dep_text}"
    elif arr_text:
        route_info = f"Live flights to {arr_text}"

    return f"{route_info}\n\n" + "\n\n---\n\n".join(format_flight(f) for f in flight_data[:limit])


def search_flights(query: str, limit: int = 10):
    """
    Flight tool for the agent.

    For a route (A -> B) it returns a trip-ready summary:
    - the airports and dates it understood
    - nonstop flights, or the best one-stop connections, for the departure date
    - the same for the return date
    - a Google Flights link with the exact route and dates for prices

    For global or one-sided queries it returns a list of live flights (as before).
    """
    if not API_KEY:
        return (
            "Flight API error: AVIATIONSTACK_API_KEY is missing.\n"
            "Please add this in your .env file:\n"
            "AVIATIONSTACK_API_KEY=your_api_key_here"
        )

    if ZoneInfo is None or _tz("UTC") is None:
        return (
            "Flight tool error: time zone data is missing.\n"
            "Run: pip install tzdata"
        )

    budget = _Budget(MAX_API_CALLS_PER_SEARCH)
    dep_list, arr_list = parse_route_airports(query)

    # Global or one-sided search: keep the simple live list
    if not dep_list or not arr_list:
        return _search_live_list(dep_list, arr_list, limit, budget)

    dates = parse_trip_dates(query)
    depart, ret = dates["depart"], dates["return"]

    outbound = _plan_direction(dep_list, arr_list, depart, budget)
    if _is_fatal_error(outbound["error"]):
        return outbound["error"]

    inbound = _plan_direction(arr_list, dep_list, ret, budget) if ret else None

    origin_name = _airport_label(dep_list[0]) if len(dep_list) == 1 else _route_label(dep_list)
    dest_name = _airport_label(arr_list[0]) if len(arr_list) == 1 else _route_label(arr_list)

    lines = [
        "# FLIGHT SEARCH RESULT",
        f"Route: {origin_name} → {dest_name}",
    ]

    if ret:
        lines.append(f"Dates: depart {_fmt_day(depart)}, return {_fmt_day(ret)} ({(ret - depart).days} nights)")
    else:
        lines.append(f"Date: depart {_fmt_day(depart)} (one way)")

    if dates["assumed"]:
        lines.append("(No travel date was given, so a date 2 weeks from today was used. Ask the user for exact dates.)")

    lines += ["", _format_direction("Outbound", dep_list, arr_list, depart, outbound)]

    if inbound is not None:
        lines += ["", _format_direction("Return", arr_list, dep_list, ret, inbound)]

    lines += [
        "",
        "## Prices and booking",
        f"Live fares for these exact dates: {_booking_link(dep_list[0], arr_list[0], depart, ret)}",
        "",
        "## Notes for the planner",
        "- Flight numbers and times come from flights AviationStack saw operating in the last few days, "
        "placed on the travel dates assuming the same daily schedule. Tell the user to confirm on the booking link.",
        "- AviationStack has no ticket prices. Don't invent prices; use the booking link or a clearly labelled estimate.",
        "- Use only the flights listed above. Don't invent other flight numbers.",
    ]

    if not outbound["options"] and (inbound is None or not inbound["options"]):
        lines.append("- No matching flights were found in the live data; suggest the booking link instead.")

    return "\n".join(lines)


if __name__ == "__main__":
    print(search_flights("Plan a trip from usa,atlanta to hyderabad , india for dec 3 to dec 31"))
    print("\n" + "=" * 80 + "\n")
    print(search_flights("Plan a 7 days Japan trip from Atlanta, USA"))
    print("\n" + "=" * 80 + "\n")
    print(search_flights("all country flight info"))