"""Educational eligibility: reject only mandatory academic requirements that exclude the candidate.

Rejected (for a candidate whose degree is below a PhD):
  - a completed PhD / doctorate is required and no alternative qualification is accepted
  - current enrollment in a PhD / doctoral program is required
  - the title targets PhD candidates ("PhD Intern", "Research Scientist, PhD") and nothing in the
    description accepts a Master's or Bachelor's
Rejected (for a candidate who is not an undergraduate):
  - current enrollment in an undergraduate / Bachelor's program is required, with no graduate option

Accepted:
  - Bachelor's or Master's qualify; "Master's or PhD"; "PhD or equivalent experience"
  - a PhD is preferred / a plus / nice to have (preferred-qualifications sections count)
  - no educational requirement stated
  - a bare mention of PhDs ("our team includes PhDs") is not a requirement

Ambiguous cases (e.g. a PhD-targeted title whose description also mentions Master's degrees outside
the requirement sentence) are accepted with `ambiguous=True`, which sends the job to REVIEW priority.
The candidate's degree comes from the profile (SOURCING_DEGREE); when unset, the filter is disabled.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from job_pulse.profile import Profile, from_env
from job_pulse.roles import iter_sections

PHD = r"\b(?:ph\.?\s?d\.?|doctorate|doctoral)"
MASTERS = (r"(?:master(?:'|’)?s?\b|\bm\.?s\.?(?=[\s,/)]|$)|\bm\.?\s?sc\.?(?=[\s,/)]|$)|\bm\.?eng\b|\bmba\b|graduate\s+degree|"
           r"advanced\s+degree|graduate\s+(?:student|program|studies))")
BACHELORS = r"(?:bachelor(?:'|’)?s?\b|\bb\.?s\.?(?=[\s,/)]|$)|\bb\.?a\.?(?=[\s,/)]|$)|\bbsc\b|\bb\.?tech\b|undergraduate)"
PHD_RE = re.compile(PHD, re.I)
MASTERS_RE = re.compile(MASTERS, re.I)
LOWER_DEGREE_RE = re.compile(f"{MASTERS}|{BACHELORS}", re.I)
EQUIVALENT_RE = re.compile(r"\bor\s+(?:equivalent|comparable)\b|\bequivalent\s+(?:practical\s+|industry\s+|research\s+|"
                           r"work\s+|professional\s+)?experience\b", re.I)
PREFERRED_RE = re.compile(r"\b(?:prefer(?:red|ably|able)?|a\s+plus|plus\b|nice[\s\-]to[\s\-]have|bonus|ideal(?:ly)?|desired|"
                          r"desirable|advantage(?:ous)?|beneficial|not\s+required|is\s+helpful|welcome)\b", re.I)
ENROLLED_PHD_RE = re.compile(
    rf"(?:currently\s+)?(?:enrolled|pursuing|working\s+towards?|candidates?|students?)\b[^.;]{{0,40}}?\b{PHD}|"
    rf"\b{PHD}\s+(?:students?|candidates?|program(?:me)?|candidacy)\b", re.I)
COMPLETED_PHD_RE = re.compile(
    rf"\b(?:have|hold|holds|possess|completed|complete|earned|obtained|require[sd]?|requirement|must\s+(?:have|hold))\b"
    rf"[^.;]{{0,40}}?{PHD}|{PHD}[^.;]{{0,40}}?\b(?:required|is\s+required|degree\s+required|mandatory)\b|"
    rf"^\W*{PHD}\b", re.I)
UNDERGRAD_ONLY_RE = re.compile(
    r"(?:currently\s+)?(?:enrolled\s+in|pursuing|working\s+towards?)\s+(?:an?\s+|your\s+)?(?:undergraduate|bachelor(?:'|’)?s?)\b|"
    r"\bundergraduate\s+students?\s+only\b|\b(?:rising|current)\s+(?:sophomores?|juniors?|seniors?)\b", re.I)
GRADUATE_OPTION_RE = re.compile(rf"{MASTERS}|{PHD}|\bgraduate\s+students?\b", re.I)
TITLE_PHD_RE = re.compile(rf"\b{PHD}\b", re.I)
TITLE_LOWER_RE = re.compile(rf"\b(?:ms|m\.s\.|masters?|bs|b\.s\.|bachelors?|undergrad(?:uate)?)\b", re.I)


@dataclass(frozen=True)
class EducationResult:
    allowed: bool
    requirement: str   # none | phd_required | phd_enrollment | phd_title | undergrad_only | phd_preferred | lower_degree_ok | disabled
    reason: str
    ambiguous: bool = False
    evidence: str = ""


def _sentences(description: str):
    for section, line in iter_sections(description, re.compile(PHD, re.I)):
        for clause in re.split(r";", line):
            if clause.strip():
                yield section, clause.strip()


def classify_education(title: str, description: str, profile: Profile | None = None) -> EducationResult:
    profile = profile or from_env()
    if profile.degree is None:
        return EducationResult(True, "disabled", "education filter disabled (SOURCING_DEGREE unset)")
    below_phd = profile.degree != "phd"
    lower_degree_accepted = False
    phd_preferred = ""
    phd_required = ""
    phd_enrollment = ""
    undergrad_only = ""
    for section, sentence in _sentences(description):
        has_phd = bool(PHD_RE.search(sentence))
        alternative = bool(LOWER_DEGREE_RE.search(sentence) or EQUIVALENT_RE.search(sentence))
        if alternative and (MASTERS_RE.search(sentence) or not has_phd or EQUIVALENT_RE.search(sentence)):
            if re.search(r"\b(?:degree|enrolled|pursuing|student|program|graduat)", sentence, re.I):
                lower_degree_accepted = True
        if UNDERGRAD_ONLY_RE.search(sentence) and not GRADUATE_OPTION_RE.search(sentence) and section != "preferred":
            undergrad_only = undergrad_only or sentence
        if not has_phd or alternative:
            continue
        if section == "preferred" or PREFERRED_RE.search(sentence):
            phd_preferred = phd_preferred or sentence
            continue
        if COMPLETED_PHD_RE.search(sentence) and (section == "required" or re.search(
                r"\b(?:must|required?|requirement|mandatory|minimum)\b", sentence, re.I)):
            phd_required = phd_required or sentence
        elif ENROLLED_PHD_RE.search(sentence) and (section == "required" or re.search(
                r"\b(?:must|required?|currently|eligib|open\s+to|only|you\s+are|you're|are\s+a)\b", sentence, re.I)):
            phd_enrollment = phd_enrollment or sentence

    if below_phd and phd_enrollment:
        return EducationResult(False, "phd_enrollment", "requires current PhD enrollment", evidence=phd_enrollment[:240])
    if below_phd and phd_required:
        return EducationResult(False, "phd_required", "requires a completed PhD", evidence=phd_required[:240])
    if profile.degree in ("masters", "phd") and undergrad_only and not lower_degree_accepted_for_graduates(description):
        return EducationResult(False, "undergrad_only", "requires current undergraduate enrollment",
                               evidence=undergrad_only[:240])
    if below_phd and TITLE_PHD_RE.search(title or "") and not TITLE_LOWER_RE.search(title or ""):
        if lower_degree_accepted:
            return EducationResult(True, "phd_title", "PhD-targeted title; description also accepts other degrees",
                                   ambiguous=True)
        return EducationResult(False, "phd_title", "title targets PhD candidates", evidence=(title or "")[:240])
    if phd_preferred:
        return EducationResult(True, "phd_preferred", "PhD preferred, not required", evidence=phd_preferred[:240])
    if lower_degree_accepted:
        return EducationResult(True, "lower_degree_ok", "Bachelor's or Master's qualifies")
    return EducationResult(True, "none", "")


def lower_degree_accepted_for_graduates(description: str) -> bool:
    """True when any sentence offers a graduate-level option (so an undergrad clause is not exclusive)."""
    return any(re.search(rf"(?:enrolled|pursuing|students?|candidates?)[^.;]{{0,60}}(?:{MASTERS}|{PHD})", s, re.I)
               for _, s in _sentences(description))
