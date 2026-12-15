"""Application priority (HIGH / MEDIUM / REVIEW) and description completeness.

Priority is assigned only after every mandatory gate (role, US location, sponsorship restrictions,
education, experience, graduation window) has passed; it orders eligible jobs and never admits an
ineligible one. Rules, first match wins:

  REVIEW  description missing or partial (the job could not be fully evaluated)
  REVIEW  educational requirement ambiguous
  HIGH    internship, new-grad / university / entry-level title, Engineer I and equivalents
  MEDIUM  Engineer II and equivalents (with compatible requirements)
  HIGH    explicitly requires 0-2 years of experience
  MEDIUM  explicitly requires more than 2 and at most 3 years
  REVIEW  only preferred years stated, above 3
  REVIEW  no level in the title and no experience requirement stated (uncertain seniority)
"""

from __future__ import annotations

import html
import re

from job_pulse.education import EducationResult
from job_pulse.roles import Experience

HIGH, MEDIUM, REVIEW = "HIGH", "MEDIUM", "REVIEW"
PRIORITIES = (HIGH, MEDIUM, REVIEW)

COMPLETE_MIN_CHARS = 300   # plain-text length below which a description counts as partial
MISSING_MAX_CHARS = 40


def plain_length(description: str) -> int:
    text = re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(description or "")))
    return len(" ".join(text.split()))


def description_status(source: str, description: str) -> str:
    """complete | partial | missing.

    source: 'listing' (full description in the list response), 'detail' (fetched separately),
    'summary' (the source only offers a teaser) or 'none' (detail not fetched or failed).
    A complete description that says nothing about sponsorship is still complete.
    """
    length = plain_length(description)
    if source == "none" or length <= MISSING_MAX_CHARS:
        return "missing"
    if source == "summary" or length < COMPLETE_MIN_CHARS:
        return "partial"
    return "complete"


def assign_priority(level: str, experience: Experience, completeness: str,
                    education: EducationResult | None = None) -> tuple[str, str]:
    if completeness != "complete":
        return REVIEW, f"description {completeness}"
    if education is not None and education.ambiguous:
        return REVIEW, "education requirement ambiguous"
    if level == "Internship":
        return HIGH, "internship"
    if level == "New Grad / Entry":
        return HIGH, "new grad / entry-level title"
    if level == "Early Career (II)":
        return MEDIUM, "level II title"
    req = experience.min_required
    if req is not None and req <= 2:
        return HIGH, (f"requires {req:g} year{'s' if req != 1 else ''}" if req else "no prior experience required")
    if req is not None and req <= 3:
        return MEDIUM, f"requires {req:g} years"
    if experience.min_preferred is not None and experience.min_preferred > 3:
        return REVIEW, f"prefers {experience.min_preferred:g}+ years"
    return REVIEW, "seniority not stated"
