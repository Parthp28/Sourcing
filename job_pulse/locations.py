"""Strict US-only location classification.

Decision is binary: a job is accepted only when at least one of its locations is confidently
a United States employment location. Everything else fails closed: foreign, missing,
ambiguous, generic remote, worldwide remote and unresolved placeholders ("3 Locations").
There is no "Review" outcome.

Evidence used, strongest first
1. Structured ATS country metadata attached to a location (Ashby postalAddress country,
   Lever country, Workday/Eightfold/Oracle country fields, SmartRecruiters country code).
2. Free text, split into segments. A segment is US when it contains
   - a country token: "United States", "USA", "U.S.", case-sensitive "US";
   - a full US state name (Georgia/Washington handled specially);
   - a case-sensitive two-letter state code in "City, ST" position, unless the city is a
     known foreign city whose country code collides (Berlin, DE; Toronto, CA; Pune, IN);
   - a globally unambiguous US tech-hub city name (San Francisco, Seattle, NYC ...).
   Ambiguous city names (London, Dublin, Paris, Cambridge, Vancouver ...) need state/country
   context. The employer's headquarters is never used.
3. Remote segments are US only when they themselves name the US or a state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "florida": "FL", "hawaii": "HI",
    "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA",
    "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND",
    "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC", "washington dc": "DC", "washington d.c.": "DC",
    # Georgia and Washington are handled separately (country / city ambiguity).
}
STATE_CODES = set(STATE_NAMES.values()) | {"GA", "WA", "PR"}

US_COUNTRY_RE = re.compile(
    r"(?:\bUnited States(?: of America)?\b|\bU\.S\.A\.?|\bU\.S\.(?=\W|$)|\bUSA\b|(?<![A-Za-z])US(?![A-Za-z]))"
)
US_COUNTRY_CODES = {"US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA", "U.S.", "U.S.A."}

# Cities that are unambiguous enough to stand alone (no state needed).
US_HUB_CITIES = (
    "san francisco", "new york city", "nyc", "seattle", "chicago", "boston", "austin",
    "mountain view", "palo alto", "sunnyvale", "menlo park", "redwood city", "san mateo",
    "san jose", "santa clara", "cupertino", "los angeles", "san diego", "denver", "atlanta",
    "pittsburgh", "philadelphia", "houston", "dallas", "miami", "salt lake city", "raleigh",
    "durham, nc", "charlotte", "minneapolis", "detroit", "phoenix", "nashville",
    "jersey city", "hoboken", "brooklyn", "manhattan", "redmond", "kirkland", "bellevue, wa",
    "foster city", "south san francisco", "oakland", "berkeley", "irvine", "santa monica",
    "culver city", "princeton", "stamford", "greenwich", "chevy chase", "arlington, va",
    "mclean", "reston", "bala cynwyd", "plano", "frisco", "columbus, oh", "boulder",
    "st. louis", "saint louis", "kansas city", "indianapolis", "albuquerque", "baltimore",
    "sacramento", "las vegas", "orlando", "tampa", "silicon valley", "sf bay area",
    "bay area", "washington, d.c.",
)
# Bare names that are ambiguous (foreign city or multiple US/foreign meanings): need context.
AMBIGUOUS_CITIES = {
    "london", "dublin", "paris", "cambridge", "vancouver", "georgia", "birmingham",
    "manchester", "portland", "richmond", "columbia", "hamilton", "kingston", "victoria",
    "athens", "melbourne", "sydney", "waterloo", "windsor", "perth", "newcastle", "bristol",
    "ontario",
}

COUNTRIES = (
    "canada", "india", "united kingdom", "england", "scotland", "wales", "northern ireland",
    "ireland", "germany", "france", "poland", "japan", "australia", "netherlands", "the netherlands",
    "singapore", "israel", "spain", "sweden", "norway", "denmark", "finland", "lithuania",
    "latvia", "estonia", "south korea", "korea", "united arab emirates", "uae", "brazil",
    "mexico", "argentina", "switzerland", "austria", "italy", "portugal", "belgium", "china",
    "taiwan", "hong kong", "philippines", "indonesia", "vietnam", "viet nam", "thailand",
    "new zealand", "colombia", "chile", "peru", "uruguay", "costa rica", "nigeria", "kenya",
    "egypt", "south africa", "turkey", "türkiye", "hungary", "czechia", "czech republic",
    "romania", "bulgaria", "serbia", "croatia", "greece", "ukraine", "russia", "pakistan",
    "bangladesh", "sri lanka", "malaysia", "luxembourg", "cyprus", "malta", "saudi arabia",
    "qatar", "slovakia", "slovenia", "armenia", "kazakhstan", "morocco", "puerto rico_",
)
REGIONS = ("emea", "apac", "latam", "europe", "asia", "worldwide", "global", "anywhere",
           "international", "americas", "north america", "eu ", "uk")
FOREIGN_CITIES = {
    # city -> ISO code of its country (used to reject "Berlin, DE", "Toronto, CA", "Pune, IN")
    "toronto": "CA", "vancouver, bc": "CA", "montreal": "CA", "montréal": "CA", "ottawa": "CA",
    "calgary": "CA", "edmonton": "CA", "waterloo, on": "CA", "mississauga": "CA", "quebec": "CA",
    "bengaluru": "IN", "bangalore": "IN", "hyderabad": "IN", "pune": "IN", "mumbai": "IN",
    "delhi": "IN", "new delhi": "IN", "chennai": "IN", "gurgaon": "IN", "gurugram": "IN",
    "noida": "IN", "kolkata": "IN", "ahmedabad": "IN", "berlin": "DE", "munich": "DE",
    "münchen": "DE", "hamburg": "DE", "frankfurt": "DE", "cologne": "DE", "stuttgart": "DE",
    "tel aviv": "IL", "haifa": "IL", "herzliya": "IL", "jerusalem": "IL", "buenos aires": "AR",
    "bogota": "CO", "bogotá": "CO", "medellin": "CO", "medellín": "CO", "casablanca": "MA",
    "panama city, pa": "PA", "london": "GB", "dublin": "IE", "paris": "FR", "amsterdam": "NL",
    "tokyo": "JP", "sydney": "AU", "melbourne": "AU", "warsaw": "PL", "krakow": "PL",
    "kraków": "PL", "zurich": "CH", "zürich": "CH", "geneva": "CH", "seoul": "KR",
    "sao paulo": "BR", "são paulo": "BR", "mexico city": "MX", "guadalajara": "MX",
    "dubai": "AE", "abu dhabi": "AE", "oslo": "NO", "stockholm": "SE", "copenhagen": "DK",
    "madrid": "ES", "barcelona": "ES", "vilnius": "LT", "lisbon": "PT", "budapest": "HU",
    "prague": "CZ", "bucharest": "RO", "shanghai": "CN", "beijing": "CN", "shenzhen": "CN",
    "taipei": "TW", "manila": "PH", "hanoi": "VN", "ho chi minh city": "VN", "jakarta": "ID",
    "kuala lumpur": "MY", "bangkok": "TH", "edinburgh": "GB", "belfast": "GB", "glasgow": "GB",
    "tbilisi": "GE", "yerevan": "AM", "kyiv": "UA", "athens, greece": "GR", "milan": "IT",
    "rome": "IT", "brussels": "BE", "vienna": "AT", "helsinki": "FI", "tallinn": "EE",
    "riga": "LV", "sofia": "BG", "belgrade": "RS", "zagreb": "HR", "istanbul": "TR",
    "cairo": "EG", "lagos": "NG", "nairobi": "KE", "cape town": "ZA", "johannesburg": "ZA",
    "santiago": "CL", "lima": "PE", "montevideo": "UY", "auckland": "NZ", "chester": "GB",
    "bromley": "GB", "limerick": "IE", "cork": "IE", "luxembourg": "LU", "hong kong": "HK",
    "singapore": "SG", "karachi": "PK", "lahore": "PK", "dhaka": "BD", "colombo": "LK",
}
FOREIGN_SUBDIVISIONS = (
    "ontario", "british columbia", "quebec", "québec", "alberta", "manitoba", "nova scotia",
    "karnataka", "maharashtra", "telangana", "tamil nadu", "haryana", "uttar pradesh",
    "new south wales", "victoria, australia", "bavaria", "île-de-france", "england, ",
)
PLACEHOLDER_RE = re.compile(
    r"^\s*(\d+\s+locations?|multiple locations?|various( locations)?|several locations|"
    r"locations?|tbd|to be determined|n/?a|none|flexible|other|see description)\s*$",
    re.I,
)
REMOTE_RE = re.compile(r"\b(remote|anywhere|distributed|virtual|work from home|wfh|telecommute)\b", re.I)
CITY_STATE_RE = re.compile(r"(?:^|[,(\-–]\s*|\s)([A-Z]{2})(?=\s*(?:$|[,)\-–;/]|\s+\d{5}|\s+(?:US|USA|United States)))")
SEGMENT_SPLIT_RE = re.compile(r"\s*(?:;|\||•|·|\n| / | or | and |\(|\)|\[|\])\s*", re.I)


@dataclass(frozen=True)
class Place:
    """One location entry, optionally with a structured country from the ATS."""

    text: str
    country: str = ""  # ISO-2/ISO-3 code or country name when the ATS provides it


@dataclass(frozen=True)
class LocationResult:
    accepted: bool
    reason: str
    us_location: str = ""


def _norm(text: str) -> str:
    return " ".join((text or "").replace(" ", " ").split())


def _is_us_country(value: str) -> bool:
    return _norm(value).upper().rstrip(".") in {c.rstrip(".") for c in US_COUNTRY_CODES}


def _contains_word(text_lower: str, word: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", text_lower) is not None


_US_STATE_WORDS_RE = re.compile(r"\b(" + "|".join(sorted((n for n in STATE_NAMES), key=len, reverse=True)) + r")\b")


def _foreign_marker(segment: str) -> str:
    # Remove US state names first so "New Mexico" / "New Jersey" never read as foreign.
    low = _US_STATE_WORDS_RE.sub(" ", segment.lower())
    for name in COUNTRIES:
        if _contains_word(low, name.rstrip("_")) and not name.endswith("_"):
            return name
    for name in FOREIGN_SUBDIVISIONS:
        if name.strip(", ") and _contains_word(low, name.strip(", ")):
            return name
    if re.search(r"(?<![A-Za-z])(UK|EU|EMEA|APAC|LATAM|CAN)(?![A-Za-z])", segment):
        return "region code"
    return ""


def _state_code_us(segment: str) -> str:
    """Return the state code if the segment has 'City, ST' (case-sensitive) and the city is not a
    known foreign city whose country code collides with that state code."""
    for match in CITY_STATE_RE.finditer(segment):
        code = match.group(1)
        if code not in STATE_CODES:
            continue
        before = segment[: match.start(1)].rstrip(" ,(-–").lower()
        city = before.split(",")[-1].strip()
        if FOREIGN_CITIES.get(city) == code or FOREIGN_CITIES.get(f"{city}, {code.lower()}") == code:
            return ""
        if city in FOREIGN_CITIES and code in {"CA", "DE", "IN", "IL", "AR", "CO", "MA", "PA", "GA"}:
            # e.g. "London, CA" is not London, England, but a colliding code with a famous
            # foreign city is too ambiguous to accept on its own.
            if city not in ("london", "paris", "dublin", "athens", "vancouver"):
                return ""
        return code
    return ""


def _segment_is_us(segment: str) -> str:
    """Return a reason string when the segment is confidently US, else ''."""
    seg = _norm(segment)
    if not seg:
        return ""
    low = seg.lower()
    if US_COUNTRY_RE.search(seg):
        return "explicit United States"
    foreign = _foreign_marker(seg)
    if foreign:
        return ""
    code = _state_code_us(seg)
    if code:
        return f"US state code {code}"
    for name in STATE_NAMES:
        if _contains_word(low, name):
            return f"US state {name.title()}"
    if _contains_word(low, "georgia") and (re.search(r"\b(atlanta|alpharetta|savannah|augusta|GA)\b", seg)):
        return "US state Georgia"
    if re.search(r"\bwashington\b", low):
        return "US Washington (state or DC)"  # every reading of a bare "Washington" is in the US
    for city in US_HUB_CITIES:
        if _contains_word(low, city):
            return f"US city {city.title()}"
    return ""


def _segments(text: str) -> list[str]:
    parts = [p for p in SEGMENT_SPLIT_RE.split(text or "") if p and p.strip()]
    return parts or ([text] if text else [])


def classify_location(location: str | Sequence[Place] | None) -> LocationResult:
    """Classify a free-text location or a list of Place entries. Fails closed."""
    if location is None:
        return LocationResult(False, "missing location")
    places = [Place(location)] if isinstance(location, str) else list(location)
    places = [p for p in places if _norm(p.text) or _norm(p.country)]
    if not places:
        return LocationResult(False, "missing location")

    saw_remote_only = saw_placeholder = saw_foreign = saw_ambiguous = False
    for place in places:
        text = _norm(place.text)
        if place.country:
            if _is_us_country(place.country):
                return LocationResult(True, "structured country US", text or "United States")
            saw_foreign = True
            continue  # structured non-US country overrides text
        if PLACEHOLDER_RE.match(text):
            saw_placeholder = True
            continue
        whole_reason = _segment_is_us(text) if not _foreign_marker(text) else ""
        for segment in _segments(text) + ([text] if whole_reason else []):
            reason = _segment_is_us(segment)
            if reason:
                return LocationResult(True, reason, text)
        low = text.lower()
        if _foreign_marker(text) or any(_contains_word(low, c) for c in FOREIGN_CITIES):
            saw_foreign = True
        elif REMOTE_RE.search(text) or any(_contains_word(low, r.strip()) for r in REGIONS):
            saw_remote_only = True
        else:
            saw_ambiguous = True

    if saw_placeholder and not (saw_foreign or saw_remote_only or saw_ambiguous):
        return LocationResult(False, "unresolved location placeholder")
    if saw_foreign:
        return LocationResult(False, "non-US location")
    if saw_remote_only and not saw_ambiguous:
        return LocationResult(False, "remote without explicit US eligibility")
    return LocationResult(False, "ambiguous location")


def is_us(location: str | Sequence[Place] | None) -> bool:
    return classify_location(location).accepted


def places_from_strings(values: Iterable[str], country: str = "") -> list[Place]:
    return [Place(v, country) for v in values if v]
