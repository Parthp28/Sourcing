"""Candidate eligibility profile, read from the environment (never stored in this public repo).

    SOURCING_DEGREE      bachelors | masters | phd   degree the candidate holds or is completing
    SOURCING_GRADUATION  YYYY-MM                     expected graduation month

In GitHub Actions both come from repository *secrets* (masked in logs). When a value is unset the
filters that depend on it are disabled and the run report says so; nothing personal is assumed.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

DEGREES = ("bachelors", "masters", "phd")


@dataclass(frozen=True)
class Profile:
    degree: str | None = None                 # one of DEGREES
    graduation: tuple[int, int] | None = None  # (year, month)

    @property
    def configured(self) -> dict[str, bool]:
        return {"degree": self.degree is not None, "graduation": self.graduation is not None}


def parse_graduation(value: str | None) -> tuple[int, int] | None:
    match = re.fullmatch(r"(20\d\d)-(0[1-9]|1[0-2])", (value or "").strip())
    return (int(match.group(1)), int(match.group(2))) if match else None


def parse_degree(value: str | None) -> str | None:
    value = (value or "").strip().lower().replace("'", "")
    aliases = {"bs": "bachelors", "ba": "bachelors", "bachelor": "bachelors", "undergraduate": "bachelors",
               "ms": "masters", "master": "masters", "msc": "masters", "meng": "masters", "mba": "masters",
               "doctorate": "phd", "doctoral": "phd", "ph.d": "phd", "ph.d.": "phd"}
    value = aliases.get(value, value)
    return value if value in DEGREES else None


def from_env() -> Profile:
    return Profile(parse_degree(os.environ.get("SOURCING_DEGREE")),
                   parse_graduation(os.environ.get("SOURCING_GRADUATION")))


def problems(env=None) -> list[str]:
    """Why the profile is not fully usable. Messages name the variable, never its value."""
    env = os.environ if env is None else env
    found = []
    for name, parse in (("SOURCING_DEGREE", parse_degree), ("SOURCING_GRADUATION", parse_graduation)):
        raw = (env.get(name) or "").strip()
        if not raw:
            found.append(f"{name} is not set")
        elif parse(raw) is None:
            found.append(f"{name} is set but invalid")
    return found
