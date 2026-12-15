"""Job-level sponsorship and eligibility restriction classifier (local, no external lookups).

Every active employer has already passed the company-level sponsorship policy (registry).
For one job description:
  explicit sponsorship available          -> allow   (signal "positive")
  nothing about sponsorship               -> allow   (signal "silent")
  explicit sponsorship denial             -> reject
  unrestricted-authorization requirement  -> reject  ("without sponsorship now or in the future")
  H-1B-transfer-only                      -> reject  (new sponsorship is needed)
  citizenship / clearance / export-control restriction that excludes a sponsored applicant -> reject

Sentence-level, ported from the Phase 3B research classifier. Guards against false positives:
application questions, EEO / anti-discrimination text, E-Verify and right-to-work notices,
"sponsor" in a business sense, clearance sponsorship, non-US sponsorship statements.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

TAG = re.compile(r"<[^>]+>")
KEY = re.compile(r"sponsor|visa\b|visas\b|immigra|h-?1-?b|work authori[sz]|authori[sz]ed to work|green card|"
                 r"citizen|clearance|itar|ear\b|export|u\.?s\.? person|permanent resident|opt\b|cpt\b|"
                 r"polygraph|right to work", re.I)

TOPIC = re.compile(r"(visa|immigration|h-?1-?b|h1-b|work permit|green card|employment[- ]based|"
                   r"(employer|employment|future|any|company|visa)\s+sponsorship|sponsorship\s+(now|for employment|in the future|of\s+(an?\s+)?(employment|work))|"
                   r"sponsor(ship|ing|s)?\b[^.]{0,40}\b(work|employment)\s+authori[sz]ation|"
                   r"work\s+authori[sz]ation\b[^.]{0,60}\bsponsor|authori[sz]ed to work[^.]{0,80}sponsor)", re.I)
NEG = re.compile(r"(\bnot\b|\bno\b|\bunable\b|\bcannot\b|can't|can’t|n't|n’t|\bwithout\b|\bineligible\b|\bnever\b|"
                 r"\bnor\b)", re.I)
POS_STRONG = re.compile(
    r"(sponsorship\s+(is\s+)?(available|offered|provided|possible|supported)|"
    r"(we|company|firm|employer)\s+(do|does|will|can|are able to|is able to)\s+(also\s+)?sponsor|"
    r"\bwill\s+sponsor\b|\bwe sponsor\b|\bsponsors?\s+(work\s+)?visas?\b|"
    r"(offer|offers|offering|provide|provides|providing|support|supports|supporting)\s+(\w+\s+){0,3}"
    r"(visa|immigration|h-?1b)(\s+\w+){0,2}\s*(sponsorship|support|assistance|processing)|"
    r"(visa|immigration|h-?1b)\s+(sponsorship|support|assistance)\s+(is\s+|are\s+)?(available|offered|provided|included)|"
    r"(eligible|open)\s+(for|to)\s+(visa|immigration|h-?1b)\s+sponsorship|"
    r"able to sponsor|supportive of\s+(\w+\s+){0,2}(immigration|visa)\s+sponsorship|sponsors? for (many|other|most)|"
    r"\bsponsor(ing)?\s+(h-?1b|visas?|work visas?|employment visas?)|"
    r"benefits?[^.]{0,60}(visa|immigration)\s+(sponsorship|support))", re.I)
POS_COND = re.compile(r"(case[- ]by[- ]case|may\s+(be\s+)?(available|consider|offer|provide|sponsor)|"
                      r"(will|may|can|would)\s+(be\s+)?consider(ed)?\s+(\w+\s+){0,4}sponsor|consider(ing)?\s+(\w+\s+){0,3}sponsor|"
                      r"for (select|certain|some) (roles|positions)|depending on|subject to|where (possible|applicable)|"
                      r"sponsor\w*\s+(visas?\s+)?for every|every (role|candidate)|all (roles|positions|candidates)|"
                      r"every reasonable effort|in some cases|limited (visa )?sponsorship|guarantee)", re.I)
QUESTION = re.compile(r"(\?|will you (now or in the future |now or in future )?require|do you (now or in the future )?require|"
                      r"please (indicate|let us know|note whether|answer)|are you (legally )?authori[sz]ed|"
                      r"(applicants?|candidates?) will be asked|application (form )?(will )?ask)", re.I)
BOILERPLATE = re.compile(r"(discriminat|equal (employment )?opportunit|without regard to|regardless of|"
                         r"protected (veteran|class|characteristic)|citizenship status|national origin|"
                         r"e-?verify|immigration[- ]related unfair|right to work poster|pay transparency|"
                         r"affirmative action|reasonable accommodation|criminal histor|fair chance|"
                         r"know your rights|privacy (notice|policy))", re.I)
NON_US = re.compile(r"\b(uk|united kingdom|canada|canadian|india|ireland|germany|european|eu|australia|singapore|"
                    r"japan|netherlands|poland|london|toronto|dublin|israel|skilled worker|tier 2|blue card|lmia|"
                    r"france|spain|portugal|brazil|mexico)\b", re.I)
H1B = re.compile(r"h-?1-?b", re.I)
BARE = re.compile(r"\bsponsorship\b", re.I)
BUSINESS = re.compile(r"(executive|exec\b|corporate|event|clearance|export|retirement|401|insurance|deal|account|"
                      r"stakeholder|initiative|research agreement|bin sponsorship|sponsored by|sponsor banks?)", re.I)
TRANSFER_POS = re.compile(r"((support|accept|consider|assist|can|sponsor)\w*\s+(\w+\s+){0,3}(h-?1-?b\s+)?(visa\s+)?transfers?|"
                          r"transfers?\s+only|only\s+(\w+\s+){0,4}transfer)", re.I)

# Restrictions that exclude an applicant who needs sponsorship, independent of "visa" wording.
RESTRICTIONS: list[tuple[str, re.Pattern[str]]] = [
    ("citizenship requirement", re.compile(
        r"(must|required to|need to|requires?|requirement)\s+(be\s+|that\s+(you|candidates?|applicants?)\s+(are|be)\s+)?"
        r"(an?\s+)?u\.?s\.?\s+citizen|u\.?s\.?\s+citizenship\s+(is\s+)?(required|mandatory|a\s+requirement)|"
        r"(only|open\s+(only\s+)?to)\s+u\.?s\.?\s+citizens|us\s+citizens\s+only|u\.s\.\s+citizens\s+only|"
        r"citizens?\s+(and|or)\s+(lawful\s+)?permanent\s+residents?\s+only|"
        r"(green\s+card\s+holders?|permanent\s+residents?)\s+only|"
        r"must\s+be\s+(a\s+)?(u\.?s\.?\s+citizen|lawful\s+permanent\s+resident|green\s+card\s+holder)", re.I)),
    ("security clearance requirement", re.compile(
        r"(active|current|existing|ability\s+to\s+obtain|able\s+to\s+obtain|eligib\w+\s+(to\s+obtain|for))\s+"
        r"(and\s+maintain\s+)?(an?\s+)?(u\.?s\.?\s+)?(government\s+)?(security\s+|secret\s+|top\s+secret\s+|ts/?sci\s+|dod\s+)"
        r"clearance|\b(ts/sci|top\s+secret)\b[^.]{0,40}(required|clearance)|polygraph", re.I)),
    ("export-control person requirement", re.compile(
        r"(must|required|requires?)\s+(\w+\s+){0,4}u\.?s\.?\s+person|u\.?s\.?\s+person\s+(status\s+)?(is\s+)?required|"
        r"(itar|ear)\b[^.]{0,80}(u\.?s\.?\s+person|citizen|permanent\s+resident)\s+(status\s+)?(is\s+)?(required|only)|"
        r"access\s+to\s+(export[- ]controlled|itar)[^.]{0,60}(requires|must)", re.I)),
    ("unrestricted work authorization requirement", re.compile(
        r"unrestricted\s+(work\s+|employment\s+)?authori[sz]ation|"
        r"authori[sz]ed\s+to\s+work[^.]{0,80}without\s+(the\s+need\s+for\s+)?(current\s+or\s+future\s+|future\s+|any\s+)?"
        r"(employer\s+|visa\s+|company\s+)?sponsorship|"
        r"(not|never)\s+(now\s+or\s+in\s+the\s+future\s+)?require\s+(visa\s+|employer\s+|employment\s+)?sponsorship|"
        r"must\s+not\s+(now\s+or\s+in\s+the\s+future\s+)?require\s+(\w+\s+){0,2}sponsorship", re.I)),
    ("OPT/CPT not supported", re.compile(
        r"(cannot|can't|not\s+able\s+to|unable\s+to|will\s+not|do\s+not|does\s+not)\s+(support|accept|sponsor|consider)"
        r"[^.]{0,30}\b(opt|cpt|f-?1)\b", re.I)),
]


# Notes about missing information are not statements of policy.
NOT_STATED = re.compile(r"(details?|information|info|policy|status)\s+(?:was|were|is|are)\s+not\s+"
                        r"(?:provided|specified|stated|listed|mentioned|available\s+in)", re.I)
# "citizen OR anyone authorized to work" is a generic authorization requirement, not citizenship-only.
CITIZEN_OR_AUTHORIZED = re.compile(r"citizen[^.]{0,40}\bor\s+(?:have|has|hold|possess|be|are)?\s*(?:\w+\s+){0,3}"
                                   r"(?:work\s+authori[sz]ation|authori[sz]ed\s+to\s+work|eligible\s+to\s+work)", re.I)

# A restriction phrased as a preference is not a requirement ("clearance is beneficial but not necessary").
OPTIONAL = re.compile(r"(beneficial|preferred|a\s+plus|nice\s+to\s+have|bonus|desired|desirable|helpful|"
                      r"not\s+(necessary|required|a\s+requirement)|is\s+an?\s+advantage|ideally|optional)", re.I)


def clean(text: str) -> str:
    if not text:
        return ""
    t = html.unescape(html.unescape(text))
    t = re.sub(r"<(br|/p|/li|/div|/h\d|li)[^>]*>", ". ", t, flags=re.I)
    t = TAG.sub(" ", t)
    t = re.sub(r"[ \t]*\n[\s]*", " ¶ ", t)
    # Abbreviations must not end sentences ("U.S. persons", "e.g. H-1B").
    t = re.sub(r"\bU\.S\.A\.", "USA", t)
    t = re.sub(r"\b([Uu])\.\s?([Ss])\.", r"\1\2", t)
    t = re.sub(r"\b(e\.g|i\.e|etc|incl|approx|vs)\.", r"\1", t, flags=re.I)
    return " ".join(t.split())


def sentences(text: str) -> list[str]:
    out = []
    for s in re.split(r"(?<=[.!?;])\s+|\s[•·▪]\s|\s\|\s|\s?¶\s?", text):
        s = s.strip(" .¶")
        if len(s) <= 12:
            continue
        if len(s) > 600:
            for m in KEY.finditer(s):
                out.append(s[max(0, m.start() - 250): m.end() + 250])
        else:
            out.append(s)
    return out


def classify_sentence(s: str) -> tuple[str, str] | None:
    """Return (label, kind) or None. label: POSITIVE, CONDITIONAL, TRANSFER_ONLY, NEGATIVE, NON_US."""
    topical = TOPIC.search(s) or (BARE.search(s) and len(s) < 160 and not BUSINESS.search(s))
    if not topical:
        return None
    if BOILERPLATE.search(s) and not POS_STRONG.search(s):
        return None
    if s.rstrip(" .").endswith("?") or (QUESTION.search(s) and not POS_STRONG.search(s)):
        return None
    kind = "H1B_EXPLICIT" if H1B.search(s) and not re.search(r"h-?1-?b\s+transfers?", s, re.I) else "GENERAL_VISA"
    if NON_US.search(s) and not re.search(r"\b(u\.?s\.?|united states|usa|america)\b", s, re.I):
        return ("NON_US", kind)
    cond = POS_COND.search(s)
    pos = POS_STRONG.search(s)
    neg = bool(NEG.search(s))
    if not neg and s[:1].islower() and re.search(r"\bat this time\b", s, re.I):
        neg = True  # truncated window ("...or support future H-1B sponsorship at this time")
    if TRANSFER_POS.search(s) and (H1B.search(s) or re.search(r"visa", s, re.I)):
        if not re.search(r"including\s+(\w+\s+){0,2}transfers?|(not|cannot|can't|unable|n't|no)\b[^.]{0,40}transfer", s, re.I):
            return ("TRANSFER_ONLY", kind)
    yesno = re.search(r"sponsorship\s*(available)?\s*[:\-]\s*(yes|no)\b", s, re.I)
    if yesno:
        return ("POSITIVE" if yesno.group(2).lower() == "yes" else "NEGATIVE", kind)
    if neg:
        if cond and (pos or re.search(r"sponsor|visa", s, re.I)) and not re.search(
                r"(not|unable to|cannot|can't|n't)\s+(\w+\s+){0,3}(sponsor|offer|provide)\w*\s+(\w+\s+){0,3}"
                r"(for this|this role|this position)", s, re.I):
            return ("CONDITIONAL", kind)  # caveat ("can't guarantee success for every candidate")
        return ("NEGATIVE", kind)
    if pos and cond:
        return ("CONDITIONAL", kind)
    if pos:
        return ("POSITIVE", kind)
    if cond and re.search(r"sponsor", s, re.I):
        return ("CONDITIONAL", kind)
    return None


@dataclass(frozen=True)
class RestrictionResult:
    allowed: bool
    signal: str  # positive | conditional | silent | denial | transfer_only | restriction
    reason: str
    evidence: str = ""


def classify_restrictions(description: str, title: str = "") -> RestrictionResult:
    text = clean(f"{title}. {description}")
    positive = conditional = ""
    for s in sentences(text):
        if not KEY.search(s):
            continue
        if BOILERPLATE.search(s) and not POS_STRONG.search(s):
            continue
        if NOT_STATED.search(s):
            continue
        if not QUESTION.search(s) and not OPTIONAL.search(s):
            for reason, rx in RESTRICTIONS:
                if reason == "citizenship requirement" and CITIZEN_OR_AUTHORIZED.search(s):
                    continue
                if rx.search(s):
                    return RestrictionResult(False, "restriction", reason, s[:240])
        label = classify_sentence(s)
        if not label:
            continue
        if label[0] == "NEGATIVE":
            return RestrictionResult(False, "denial", "explicit sponsorship denial", s[:240])
        if label[0] == "TRANSFER_ONLY":
            return RestrictionResult(False, "transfer_only", "H-1B transfer only (no new sponsorship)", s[:240])
        if label[0] == "POSITIVE" and not positive:
            positive = s[:240]
        if label[0] == "CONDITIONAL" and not conditional:
            conditional = s[:240]
    if positive:
        return RestrictionResult(True, "positive", "sponsorship available", positive)
    if conditional:
        return RestrictionResult(True, "conditional", "conditional sponsorship", conditional)
    return RestrictionResult(True, "silent", "no sponsorship information")
