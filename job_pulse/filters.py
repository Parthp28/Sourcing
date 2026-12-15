"""Job evaluation pipeline.

Mandatory gates, in order: role -> US location -> sponsorship/eligibility restrictions -> education ->
experience -> graduation window. A job failing any gate is rejected with the stage and reason.
A job passing every gate gets a priority (HIGH / MEDIUM / REVIEW, see priority.py). A job whose
description is missing or partial is still checked against every gate with the text available,
but it is never treated as fully evaluated: its priority is REVIEW and its record says why.
"""

from __future__ import annotations

from dataclasses import dataclass

from job_pulse.education import EducationResult, classify_education
from job_pulse.locations import LocationResult, classify_location
from job_pulse.priority import assign_priority
from job_pulse.profile import Profile, from_env
from job_pulse.restrictions import RestrictionResult, classify_restrictions
from job_pulse.roles import (Experience, RoleResult, classify_role, experience_category, graduation_check,
                             parse_experience)

MAX_REQUIRED_YEARS = 3.0  # target 0-3 years of required experience; more is rejected


@dataclass(frozen=True)
class Evaluation:
    accepted: bool
    stage: str       # accepted | role | location | restriction | education | experience | graduation
    reason: str
    role: RoleResult | None = None
    location: LocationResult | None = None
    restriction: RestrictionResult | None = None
    experience: str = ""
    evidence: str = ""
    education: EducationResult | None = None
    priority: str = ""
    priority_reason: str = ""
    completeness: str = "complete"


def title_gate(title: str) -> RoleResult:
    return classify_role(title)


def evaluate(title: str, places, description: str, role: RoleResult | None = None,
             completeness: str = "complete", profile: Profile | None = None) -> Evaluation:
    profile = profile or from_env()
    role = role or classify_role(title)
    if not role.accepted:
        return Evaluation(False, "role", role.reason, role, completeness=completeness)
    loc = classify_location(places)
    if not loc.accepted:
        return Evaluation(False, "location", loc.reason, role, loc, completeness=completeness)
    restriction = classify_restrictions(description, title)
    if not restriction.allowed:
        return Evaluation(False, "restriction", restriction.reason, role, loc, restriction,
                          evidence=restriction.evidence, completeness=completeness)
    education = classify_education(title, description, profile)
    if not education.allowed:
        return Evaluation(False, "education", education.reason, role, loc, restriction, evidence=education.evidence,
                          education=education, completeness=completeness)
    exp: Experience = parse_experience(description)
    category = experience_category(exp)
    if role.level != "Internship" and exp.min_required is not None and exp.min_required > MAX_REQUIRED_YEARS:
        return Evaluation(False, "experience", f"requires {exp.min_required:g}+ years", role, loc, restriction, category,
                          evidence=exp.evidence, education=education, completeness=completeness)
    ok, why = graduation_check(description, profile.graduation) if profile.graduation else (True, "")
    if not ok:
        return Evaluation(False, "graduation", why, role, loc, restriction, category, education=education,
                          completeness=completeness)
    priority, priority_reason = assign_priority(role.level, exp, completeness, education)
    return Evaluation(True, "accepted", "eligible", role, loc, restriction, category, education=education,
                      priority=priority, priority_reason=priority_reason, completeness=completeness)
