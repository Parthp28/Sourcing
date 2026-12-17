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


# --- Display: verified US locations only ------------------------------------------------------
# Eligibility (classify_location) always sees every original place. The *displayed* location keeps
# only segments that are confidently US, canonicalised to "City, ST" and de-duplicated.

HUB_STATES = {
    "san francisco": "CA", "new york": "NY", "new york city": "NY", "nyc": "NY", "manhattan": "NY",
    "brooklyn": "NY", "seattle": "WA", "chicago": "IL", "boston": "MA", "austin": "TX",
    "mountain view": "CA", "palo alto": "CA", "sunnyvale": "CA", "menlo park": "CA", "redwood city": "CA",
    "san mateo": "CA", "san jose": "CA", "santa clara": "CA", "cupertino": "CA", "los angeles": "CA",
    "san diego": "CA", "denver": "CO", "atlanta": "GA", "pittsburgh": "PA", "philadelphia": "PA",
    "houston": "TX", "dallas": "TX", "miami": "FL", "salt lake city": "UT", "raleigh": "NC", "charlotte": "NC",
    "minneapolis": "MN", "detroit": "MI", "phoenix": "AZ", "nashville": "TN", "jersey city": "NJ",
    "hoboken": "NJ", "redmond": "WA", "kirkland": "WA", "foster city": "CA", "south san francisco": "CA",
    "oakland": "CA", "berkeley": "CA", "irvine": "CA", "santa monica": "CA", "culver city": "CA",
    "princeton": "NJ", "stamford": "CT", "greenwich": "CT", "chevy chase": "MD", "mclean": "VA",
    "reston": "VA", "bala cynwyd": "PA", "plano": "TX", "frisco": "TX", "boulder": "CO",
    "st. louis": "MO", "saint louis": "MO", "indianapolis": "IN", "albuquerque": "NM", "baltimore": "MD",
    "sacramento": "CA", "las vegas": "NV", "orlando": "FL", "tampa": "FL",
}
HUB_STATES.update({"sf bay area": "CA", "bay area": "CA", "san francisco bay area": "CA", "silicon valley": "CA"})
HUB_DISPLAY = {"sf bay area": "San Francisco Bay Area", "bay area": "San Francisco Bay Area",
               "san francisco bay area": "San Francisco Bay Area", "silicon valley": "Silicon Valley"}
_STATE_NAMES_DISPLAY = dict(STATE_NAMES, washington="WA")   # "Bellevue, Washington" (state context only)
_US_STATE_CITY_RE = re.compile(r"^US-([A-Z]{2})-(.+)$")     # "US-WA-Bellevue"
_SITE_SUFFIX_RE = re.compile(r"\s+(?:Office|HQ|Headquarters|Campus)$", re.I)
_CITY_ALIASES = {"new york city": "New York", "nyc": "New York", "manhattan": "New York"}
_COUNTRY_TAIL_RE = re.compile(r"(?:\s*,\s*|\s+)(?:United States(?: of America)?|U\.S\.A\.?|USA|U\.S\.?|US)\s*\.?$", re.I)
_PAREN_RE = re.compile(r"\s*\([^)]*\)")
_PREFIX_RE = re.compile(r"^.*?\s[-–]\s(?=[A-Z])")          # "Nuro HQ - Mountain View, CA" -> "Mountain View, CA"
_ONLY_US_RE = re.compile(r"^(?:United States(?: of America)?|U\.S\.A\.?|USA|U\.S\.?|US)$", re.I)
_REMOTE_US_RE = re.compile(r"^(?:(?:US|USA|United States)\s*[-–,]?\s*Remote|Remote\s*[-–,(]?\s*(?:US|USA|U\.S\.|United States)\)?)"
                           r"(?:\s+Zone\s+\d+)?$", re.I)


def _title(city: str) -> str:
    return " ".join(w if w.isupper() else w[:1].upper() + w[1:] for w in city.split())


def _canonical_us(segment: str, allow_bare_hub: bool = True) -> tuple[str, str] | None:
    """(display, dedupe key) for one confidently-US segment, else None."""
    seg = _norm(segment).strip(" ,;")
    if not seg or _foreign_marker(seg):
        return None
    if _ONLY_US_RE.match(seg):
        return "United States", "us"
    if REMOTE_RE.search(seg):
        rest = REMOTE_RE.sub(" ", _PAREN_RE.sub("", seg))
        rest = re.sub(r"\bZone\s+\d+\b", " ", rest, flags=re.I)
        rest = _norm(re.sub(r"^[\s,\-–:/]+|[\s,\-–:/]+$", "", _norm(rest)))
        if (not rest and US_COUNTRY_RE.search(seg)) or (rest and _ONLY_US_RE.match(rest)):
            return "Remote (US)", "remote|us"
        if not rest:
            return None                              # bare "Remote" says nothing about the US
        inner = _canonical_us(rest, allow_bare_hub)
        if inner and inner[1] not in ("us", "remote|us"):
            return f"Remote ({inner[0]})", f"remote|{inner[1]}"
        return None
    m = _US_STATE_CITY_RE.match(seg)
    if m and m.group(1) in STATE_CODES:
        city = _title(m.group(2).replace("-", " "))
        return f"{city}, {m.group(1)}", f"{city.lower()}|{m.group(1)}"
    seg = _PAREN_RE.sub("", seg).strip(" ,")
    had_country = bool(_COUNTRY_TAIL_RE.search(seg))
    seg = _COUNTRY_TAIL_RE.sub("", seg).strip(" ,")
    seg = _SITE_SUFFIX_RE.sub("", seg).strip(" ,")
    if not seg and had_country:
        return "United States", "us"
    if " - " in seg or " – " in seg:
        head, _, tail = re.split(r"\s[-–]\s", seg, maxsplit=1)[0], None, re.split(r"\s[-–]\s", seg, maxsplit=1)[1]
        code = _STATE_NAMES_DISPLAY.get(head.strip().lower()) or (head.strip() if head.strip() in STATE_CODES else "")
        if code and tail.strip() and "," not in tail:                 # "California - Pleasanton"
            city = _title(tail.strip())
            return f"{city}, {code}", f"{city.lower()}|{code}"
        stripped = _PREFIX_RE.sub("", seg)
        if stripped != seg:
            return _canonical_us(stripped, allow_bare_hub)
    parts = [p.strip() for p in seg.split(",") if p.strip()]
    if len(parts) >= 2:
        last = parts[-1]
        code = last if last in STATE_CODES else _STATE_NAMES_DISPLAY.get(last.lower(), "")
        if last.upper().replace(".", "") == "DC":
            code = "DC"
        if code:
            city = parts[-2]
            if (city.lower() in STATE_NAMES or city in STATE_CODES) and city.lower() not in HUB_STATES \
                    and city.lower() != "washington":
                return None
            city = _CITY_ALIASES.get(city.lower(), _title(city) if city.islower() else city)
            return f"{city}, {code}", f"{city.lower()}|{code}"
        return None
    only = parts[0] if parts else ""
    low = only.lower()
    if allow_bare_hub and low in HUB_STATES:
        city = _CITY_ALIASES.get(low, HUB_DISPLAY.get(low, _title(low)))
        return f"{city}, {HUB_STATES[low]}", f"{city.lower()}|{HUB_STATES[low]}"
    if low in STATE_NAMES:
        return _title(low), f"|{STATE_NAMES[low]}"
    if had_country and only and low not in ("no city", "multiple cities", "various", "tbd") \
            and re.fullmatch(r"[a-z][a-z .'-]*", low) and not re.search(r"\b(?:or|and)\b", low) \
            and not any(_contains_word(low, r.strip()) for r in REGIONS):
        city = _title(low)                                          # "POUGHKEEPSIE, US"
        return f"{city}, US", f"{city.lower()}|us"
    if had_country:
        return "United States", "us"
    return None


def display_us_locations(location: str | Sequence[Place] | None) -> str:
    """Verified US locations for display, "City, ST" form, de-duplicated, in first-seen order.

    Foreign alternatives are dropped. A comma list that mixes foreign and US cities ("London,
    New York, Singapore") contributes only its known US hub cities. Returns "" when nothing can be
    confidently shown (callers then keep the eligibility basis, e.g. a structured US country).
    """
    if location is None:
        return ""
    places = [Place(location)] if isinstance(location, str) else list(location)
    out: dict[str, str] = {}

    def add(found):
        if found and found[1] not in out:
            out[found[1]] = found[0]

    for place in places:
        text = _norm(place.text)
        structured_us = bool(place.country) and _is_us_country(place.country)
        if place.country and not structured_us:
            continue
        for segment in [s for s in re.split(r"\s*(?:;|\||•|·|\n)\s*", text) if s.strip()]:
            found = _canonical_us(segment)
            if found:
                add(found)
            elif "," in segment:
                for token in segment.split(","):       # "London, New York, Singapore, Boston"
                    tok = token.strip()
                    if tok.lower() in HUB_STATES and not _foreign_marker(tok):
                        add(_canonical_us(tok))
        if structured_us and not out:
            add(_canonical_us(text) or ("United States", "us"))
    if not out:                                   # "United States and Canada", "Europe or US"
        for place in places:
            if place.country and not _is_us_country(place.country):
                continue
            for part in SEGMENT_SPLIT_RE.split(_norm(place.text)):
                if part and _ONLY_US_RE.match(part.strip()):
                    add(("United States", "us"))
    # A bare state ("California") or "United States" adds nothing when a city covers it.
    keys = list(out)
    for k in keys:
        if k == "us" and len(out) > 1:
            out.pop(k, None)
        elif k.startswith("|") and any(o.endswith(k) and o != k for o in out):
            out.pop(k, None)
    return "; ".join(out.values())
