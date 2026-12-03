"""Attribute-based access control (ABAC) used by every layer.

One policy, enforced in four places (defence in depth):
  1. Retrieval pre-filter  - ACL is part of the keyword SQL and the vector mask, so unauthorised chunks are never
                             scored, never returned, never seen by the reranker or the LLM.
  2. Tool layer            - each tool re-checks (documents, cases); principal is injected server-side.
  3. Citation validator    - cited sources are re-authorised at render time.
  4. Cache keys            - cached answers are scoped to an ACL fingerprint.
"""
from __future__ import annotations

import hashlib

from .identity import Principal


def agency_limits(p: Principal) -> dict[str, int]:
    """agency -> max sensitivity this principal may read in that agency (absent = no access)."""
    if not p.active:
        return {}
    limits = {p.agency: p.clearance, "GOV": p.clearance}
    if p.cross_agency_cap >= 0:
        from ..config import AGENCIES
        for a in AGENCIES:
            limits.setdefault(a, min(p.clearance, p.cross_agency_cap))
    return limits


def can_read_doc(p: Principal, agency: str, sensitivity: int, gmask: int) -> bool:
    if not p.has("kb:read"):
        return False
    lim = agency_limits(p).get(agency)
    if lim is None or sensitivity > lim:
        return False
    return gmask == 0 or (gmask & p.gmask) != 0


def sql_filter(p: Principal, alias: str = "c") -> tuple[str, list]:
    """WHERE fragment over columns agency, sens, gmask. Always returns a restrictive clause (deny by default)."""
    if not p.has("kb:read"):
        return "0", []
    parts, params = [], []
    for agency, lim in agency_limits(p).items():
        parts.append(f"({alias}.agency = ? AND {alias}.sens <= ?)")
        params += [agency, lim]
    clause = f"(({' OR '.join(parts)}) AND ({alias}.gmask = 0 OR ({alias}.gmask & ?) != 0))"
    params.append(p.gmask)
    return clause, params


def can_read_case(p: Principal, case: dict) -> bool:
    return (p.has("case:read") and case["agency"] == p.agency and p.clearance >= case["sens"]
            and case["team_group"] in p.groups)


def can_write_case(p: Principal, case: dict) -> bool:
    return p.has("case:write") and can_read_case(p, case)


def acl_fingerprint(p: Principal) -> str:
    """Users with identical entitlements share this value -> safe cache scope. Excludes user_id on purpose."""
    key = "|".join([p.agency, str(p.clearance), ",".join(sorted(p.groups)), ",".join(sorted(p.perms)),
                    str(p.cross_agency_cap), str(p.active)])
    return hashlib.sha256(key.encode()).hexdigest()[:16]
