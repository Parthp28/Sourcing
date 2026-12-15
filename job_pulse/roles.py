"""Role family, seniority, experience and graduation-window classification.

Target: software / AI-ML / data / quant roles at intern, new-grad and early-career level. The
candidate's expected graduation (for explicit graduation-window requirements) comes from the
SOURCING_GRADUATION environment variable, not from code. Matching is whole-word, title-first; the
description is used only for experience and graduation-window requirements.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Iterator

from job_pulse.profile import from_env

# --- role families ---------------------------------------------------------------------------
FAMILIES: list[tuple[str, re.Pattern[str]]] = [
    ("Quant", re.compile(
        r"\bquant(?:itative)?\s+(?:software\s+)?(?:developer|researcher|research|engineer|engineering|"
        r"analyst|dev|strategist|technologist)\b|\bquant\s+(?:swe|sde)\b|\btrading\s+systems?\s+"
        r"(?:engineer|developer)\b|\b(?:algorithmic|algo)\s+trading\s+(?:engineer|developer)\b|"
        r"\bquantitative\s+(?:trading\s+)?(?:intern|internship)\b")),
    ("AI/ML", re.compile(
        r"\b(?:machine\s+learning|ml|ai|a\.i\.|artificial\s+intelligence|applied\s+ai|deep\s+learning|"
        r"nlp|llm|genai|generative\s+ai|computer\s+vision|ml\s*ops|mlops)\s+(?:software\s+)?"
        r"(?:engineer|engineering|scientist|researcher|developer|infrastructure\s+engineer|platform\s+engineer|"
        r"intern|internship)\b|\bresearch\s+(?:engineer|scientist)\b|\bapplied\s+(?:research\s+)?scientist\b|"
        r"\bmember\s+of\s+(?:the\s+)?technical\s+staff\b|\bml\s+infrastructure\b|\bmlops\b|"
        r"\bforward\s+deployed\s+(?:software\s+)?engineer\b|\bai\s+researcher\b|"
        r"\b(?:engineer|scientist|researcher)\s*[,\-–(]\s*(?:machine\s+learning|ml|ai|llm|nlp)\b")),
    ("Data", re.compile(
        r"\bdata\s+(?:platform\s+|infrastructure\s+|software\s+)?(?:engineer|engineering|scientist|science)\b|"
        r"\banalytics\s+engineer(?:ing)?\b|\bdata\s+science\s+intern\b")),
    ("Software", re.compile(
        r"\bsoftware\s+(?:development\s+)?(?:engineer|engineering|developer|development)\b|"
        r"\b(?:sde|swe|sdet)\b|\b(?:back[\s\-]?end|full[\s\-]?stack|platform|infrastructure|"
        r"distributed\s+systems|systems\s+software|cloud|site\s+reliability|reliability|devops|"
        r"production|developer\s+productivity|compiler|kernel|database|storage|security\s+software)\s+"
        r"(?:software\s+)?(?:engineer|engineering|developer)\b|\b(?:python|java|c\+\+|go|golang|rust|scala|"
        r"kdb|typescript|backend|core)\s+(?:software\s+)?(?:engineer|developer)\b|\bsre\b|"
        r"\bengineer(?:ing)?\s*[,\-–(]\s*(?:back[\s\-]?end|full[\s\-]?stack|platform|infrastructure|"
        r"distributed\s+systems|software)\b|\b(?:new\s+grad|university|graduate|early\s+career|entry[\s\-]level)\s+"
        r"(?:software\s+)?engineer\b|\bengineering\s+intern(?:ship)?\b|\bfounding\s+engineer\b|"
        r"\bproduct\s+engineer\b")),
]
# Titles that match a family pattern but are not target roles.
EXCLUDE_TITLE = re.compile(
    r"\b(?:sales|solutions?|support|customer|success|field|pre[\s\-]?sales|implementation|"
    r"professional\s+services|technical\s+account|partner|integration\s+consultant|recruit\w*|sourcer|sourcing\s+(?:partner|specialist|lead)|"
    r"talent|marketing|designer|design\s+research|ux|uxr|user\s+experience|legal|counsel|"
    r"accountant|finance\s+manager|program\s+manager|product\s+manager|project\s+manager|"
    r"it\s+systems|corporate\s+it|helpdesk|help\s+desk|desktop|endpoint|mdm|jamf|intune|"
    r"salesforce|cpq|billing\s+systems|gtm|go[\s\-]to[\s\-]market|technician|mechanical|"
    r"electrical|civil|manufacturing|process\s+engineer|quality\s+assurance\s+analyst|"
    r"hardware\s+engineer|asic|fpga|rf\s+engineer|analog|physical\s+design|verification\s+engineer|"
    r"mobile\s+client\s+platform|clinical|nurse|teacher|tutor|writer|editor|"
    r"data\s+(?:center|centre)|datacenter|"
    r"network\s+(?:engineer|technician|administrator)|it\s+support|data\s+entry)\b", re.I)

# --- seniority ---------------------------------------------------------------------------------
SENIOR_RE = re.compile(
    r"\b(?:senior|sr\.?|staff(?!ing)|principal|lead(?!s\b)|leader|manager|management|director|head|"
    r"vp|vice\s+president|chief|executive|architect|distinguished|fellow(?!ship)|partner|"
    r"president|founding\s+(?:head|lead)|[psl]mts|(?:principal|senior|lead)\s+member\s+of\s+(?:the\s+)?technical\s+staff)\b", re.I)
SENIOR_ALLOW_RE = re.compile(r"\bmember\s+of\s+(?:the\s+)?technical\s+staff\b|\bstaffing\b", re.I)
LEVEL_HIGH_RE = re.compile(
    r"\b(?:iii|iv|v|vi)\b|\b(?:engineer|developer|scientist|researcher)\s*(?:level\s*)?[3-9]\b|"
    r"\b(?:l|e|ic|p)[5-9]\b|\blevel\s*[3-9]\b|\bt[4-9]\b", re.I)
LEVEL_TWO_RE = re.compile(r"\b(?:ii|2)\b|\b(?:l|e|ic)[34]\b", re.I)
INTERN_RE = re.compile(r"\b(?:intern|internship|co[\s\-]?op|summer\s+analyst|summer\s+associate|"
                       r"apprentice(?:ship)?)\b", re.I)
NEW_GRAD_RE = re.compile(
    r"\b(?:new\s+grad(?:uate)?s?|university\s+(?:grad(?:uate)?|hire|program|recruiting)|recent\s+grad(?:uate)?|"
    r"graduate\s+(?:program|engineer|developer|scientist|researcher|trainee|analyst|software)|"
    r"early[\s\-]career|entry[\s\-]level|campus|college\s+grad|class\s+of\s+20\d\d|"
    r"20(?:26|27|28)\s+(?:start|graduate|grad)|residency|resident|fellowship|"
    r"associate\s+(?:software|data|machine|ml|quant)|(?:junior|jr\.?)\s|engineer\s+i\b|"
    r"(?:developer|scientist|analyst)\s+i\b|\bi\s*$|level\s*1\b|\bl[1-3]\b|\be[1-3]\b)", re.I)


@dataclass(frozen=True)
class RoleResult:
    accepted: bool
    family: str
    level: str
    reason: str


def normalize_title(title: str) -> str:
    text = html.unescape(title or "")
    text = re.sub(r"[_/]+", " ", text)
    return " ".join(text.split())


def classify_role(title: str) -> RoleResult:
    t = normalize_title(title)
    low = t.lower()
    family = next((name for name, rx in FAMILIES if rx.search(low)), "")
    if not family:
        return RoleResult(False, "", "", "title outside target role families")
    if EXCLUDE_TITLE.search(low) and not re.search(r"\bsoftware\s+engineer", low):
        return RoleResult(False, family, "", "non-target function in title")
    intern = bool(INTERN_RE.search(t))
    newgrad = bool(NEW_GRAD_RE.search(t))
    if SENIOR_RE.search(SENIOR_ALLOW_RE.sub(" ", t)) and not intern:
        return RoleResult(False, family, "Senior", "senior or leadership title")
    if LEVEL_HIGH_RE.search(t) and not intern:
        return RoleResult(False, family, "Senior", "level III+ title")
    if intern:
        level = "Internship"
    elif newgrad:
        level = "New Grad / Entry"
    elif LEVEL_TWO_RE.search(t):
        level = "Early Career (II)"
    else:
        level = "Unspecified level"
    return RoleResult(True, family, level, "target role")


# --- experience parsing ------------------------------------------------------------------------
WORD_NUM = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
            "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15}
NUM = r"(?:\d{1,2}(?:\.\d)?|" + "|".join(WORD_NUM) + r")"
EXP_RE = re.compile(
    r"(?:at\s+least|minimum(?:\s+of)?|min\.?|over|more\s+than|\b)\s*"
    rf"\(?\s*(?P<a>{NUM})\s*\)?\s*(?:\(\s*\d{{1,2}}\s*\))?\s*\+?\s*"
    rf"(?:(?:-|–|—|to)\s*(?P<b>{NUM})\s*(?:\(\s*\d{{1,2}}\s*\))?\s*\+?\s*)?"
    r"(?P<unit>years?|yrs?|months?)\b"
    r"(?P<tail>[^.;\n]{0,80})", re.I)
EXP_CONTEXT = re.compile(r"experien|required|relevant|related|industry|professional|work(?:ing)?\b|hands[\s\-]on|building|developing|"
                         r"programming|coding|engineering|software|in\s+(?:a|an|the)\s", re.I)
NOT_EXP = re.compile(r"\b(?:old|age|warranty|anniversary|history|founded|since|ago|tenure\s+of\s+the\s+company|"
                     r"vesting|cliff|parental|leave|equity|degree\s+program|program\s+length)\b", re.I)
PREFERRED_HEAD = re.compile(
    r"(?:preferred|nice[\s\-]to[\s\-]have|bonus|pluses|plus\s+points|desired|ideal(?:ly)?|"
    r"would\s+be\s+(?:great|a\s+plus)|good\s+to\s+have|extra\s+credit|stand\s+out)", re.I)
REQUIRED_HEAD = re.compile(
    r"(?:minimum|basic|required|requirements|must[\s\-]have|what\s+you(?:'|’)?ll\s+need|"
    r"what\s+we(?:'|’)?re\s+looking\s+for|who\s+you\s+are|qualifications|you\s+have|about\s+you)", re.I)
TAG_RE = re.compile(r"<[^>]+>")


def _to_num(token: str) -> float:
    token = token.lower()
    return float(WORD_NUM[token]) if token in WORD_NUM else float(token)


def description_lines(description: str) -> list[str]:
    text = html.unescape(html.unescape(description or ""))
    text = re.sub(r"<(?:br|/p|/li|/div|/h\d|li|p|h\d|ul|/ul)[^>]*>", "\n", text, flags=re.I)
    text = TAG_RE.sub(" ", text)
    lines = []
    for raw in text.split("\n"):
        for part in re.split(r"(?<=[.!?])\s+(?=[A-Z])", raw):
            part = " ".join(part.split())
            if part:
                lines.append(part)
    return lines


@dataclass(frozen=True)
class Experience:
    min_required: float | None  # years; None when not stated
    min_preferred: float | None
    evidence: str


def iter_sections(description: str, content_re: re.Pattern[str] | None = None) -> Iterator[tuple[str, str]]:
    """Yield (section, line): section is 'required', 'preferred' or 'neutral', decided by the most
    recent short heading line. Lines matching content_re are never treated as headings."""
    section = "neutral"
    for line in description_lines(description):
        short_heading = len(line) < 80 and not (content_re and content_re.search(line))
        if short_heading and PREFERRED_HEAD.search(line):
            section = "preferred"
            continue
        if short_heading and REQUIRED_HEAD.search(line):
            section = "required"
            continue
        yield section, line


def parse_experience(description: str) -> Experience:
    """Minimum years required vs preferred. Section headings and inline cues decide which."""
    required: list[tuple[float, str]] = []
    preferred: list[tuple[float, str]] = []
    for section, line in iter_sections(description, EXP_RE):
        for clause in re.split(r";|\s+but\s+|\s+while\s+", line):
          for m in EXP_RE.finditer(clause):
            tail = m.group("tail") or ""
            window = clause[max(0, m.start() - 60): m.end()]
            if not EXP_CONTEXT.search(tail) and not re.search(r"experience", window, re.I):
                continue
            if NOT_EXP.search(window):
                continue
            value = _to_num(m.group("a"))
            if m.group("unit").lower().startswith("month"):
                value = value / 12.0
            if value > 20:
                continue
            inline_pref = PREFERRED_HEAD.search(clause) is not None
            bucket = preferred if (section == "preferred" or inline_pref) else required
            bucket.append((value, line[:200]))
    req = min(required, default=None, key=lambda x: x[0])
    pref = min(preferred, default=None, key=lambda x: x[0])
    return Experience(req[0] if req else None, pref[0] if pref else None,
                      (req or pref or (None, ""))[1])


def experience_category(exp: Experience) -> str:
    if exp.min_required is None:
        return "Not stated"
    if exp.min_required < 1:
        return "0-1 years"
    if exp.min_required <= 3:
        return f"{exp.min_required:g} years"
    return f"{exp.min_required:g}+ years"


# --- graduation window --------------------------------------------------------------------------
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
MONTH_YEAR = r"(?:(?P<m{n}>jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*,?\s*|(?P<s{n}>spring|summer|fall|autumn|winter)\s+)?(?P<y{n}>20\d\d)"
GRAD_RANGE_RE = re.compile(
    r"graduat\w*[^.;\n]{0,60}?(?:between|from)?\s*" + MONTH_YEAR.format(n=1) +
    r"\s*(?:and|to|-|–|—|through)\s*" + MONTH_YEAR.format(n=2), re.I)
GRAD_SINGLE_RE = re.compile(
    r"(?:graduat\w*|degree)\s+(?:date\s+)?(?:in|by|of|on|before|no\s+later\s+than)?\s*(?:between\s+)?" +
    MONTH_YEAR.format(n=1) + r"|class\s+of\s+(?P<y2>20\d\d)", re.I)
SEASON_MONTH = {"spring": 5, "summer": 8, "fall": 12, "autumn": 12, "winter": 12}


def _ym(match: re.Match[str], n: int, default_month: int) -> tuple[int, int]:
    year = int(match.group(f"y{n}"))
    mon = match.groupdict().get(f"m{n}")
    season = match.groupdict().get(f"s{n}")
    if mon:
        return year, MONTHS[mon[:3].lower()]
    if season:
        return year, SEASON_MONTH[season.lower()]
    return year, default_month


def graduation_check(text: str, grad: tuple[int, int] | None = None) -> tuple[bool, str]:
    """Return (ok, reason). Rejects only when an explicit graduation requirement excludes `grad`."""
    grad = grad or from_env().graduation
    if grad is None:
        return True, "graduation filter disabled (SOURCING_GRADUATION unset)"
    plain = " ".join(description_lines(text))
    for m in GRAD_RANGE_RE.finditer(plain):
        start, end = _ym(m, 1, 1), _ym(m, 2, 12)
        if start <= grad <= end:
            return True, f"graduation window {start[0]}-{start[1]:02d}..{end[0]}-{end[1]:02d} includes expected date"
        if grad[0] - 3 <= start[0] and end[0] <= grad[0] + 4 and start <= end:
            return False, f"graduation window {start[0]}-{start[1]:02d}..{end[0]}-{end[1]:02d} excludes expected date"
    singles: list[tuple[list[int], str]] = []
    for m in re.finditer(r"(?:graduat\w*|degree\s+(?:completion|conferral)|class\s+of)[^.;\n]{0,70}", plain, re.I):
        phrase = m.group(0)
        years = [int(y) for y in re.findall(r"\b(20\d\d)\b", phrase) if grad[0] - 3 <= int(y) <= grad[0] + 4]
        if years:
            singles.append((years, phrase))
    if singles:
        if any(grad[0] in ys for ys, _ in singles):
            return True, "graduation year includes expected date"
        if any(re.search(r"\b(?:by|before|no\s+later\s+than|or\s+(?:earlier|later)|through)\b", ph, re.I)
               and max(ys) >= grad[0] for ys, ph in singles):
            return True, "graduation deadline after expected date"
        return False, f"graduation year requirement excludes expected date ({singles[0][1][:50].strip()})"
    return True, ""
