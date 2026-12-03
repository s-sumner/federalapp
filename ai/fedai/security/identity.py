"""Simulated identity provider / directory.

In production this is PIV/CAC + an IdP (Login.gov, Entra ID, Okta) issuing signed claims, and entitlements come
from IAM / an attribute service. Here it is a static table. The web app authenticates *who* the user is; this
module decides *what they are entitled to*. The model never supplies or alters a Principal.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Sensitivity ladder. A user may read a document only if clearance >= document sensitivity.
PUBLIC, INTERNAL, SENSITIVE, RESTRICTED = 0, 1, 2, 3
SENSITIVITY_NAMES = {0: "PUBLIC", 1: "INTERNAL", 2: "SENSITIVE (CUI)", 3: "RESTRICTED (CUI-specified)"}

# Need-to-know groups -> bit positions (stored as an integer bitmask on every chunk, so ACL checks are one AND).
GROUP_BITS = {
    "oba-team-a": 1, "oba-team-b": 2, "grants-monitoring": 4, "source-selection-2026": 8,
    "hr-employee-relations": 16, "cpo-incident-response": 32, "oig-audit": 64, "foia-reviewers": 128,
}

ROLE_PERMS = {
    "case_worker": {"kb:read", "case:read", "case:write"},
    "analyst": {"kb:read"},
    "public_info": {"kb:read"},
    "ops_admin": {"audit:read"},   # least privilege: admins see audit logs, not content
}


def group_mask(groups) -> int:
    m = 0
    for g in groups:
        m |= GROUP_BITS[g]
    return m


@dataclass(frozen=True)
class Principal:
    user_id: str
    display_name: str
    agency: str
    clearance: int
    groups: frozenset = frozenset()
    roles: frozenset = frozenset()
    cross_agency_cap: int = -1   # >=0: may read other agencies' docs up to this sensitivity (e.g. IG auditors)
    active: bool = True

    @property
    def perms(self) -> frozenset:
        p = set()
        for r in self.roles:
            p |= ROLE_PERMS.get(r, set())
        return frozenset(p)

    @property
    def gmask(self) -> int:
        return group_mask(self.groups)

    def has(self, perm: str) -> bool:
        return self.active and perm in self.perms


def _p(uid, name, agency, clr, groups=(), roles=(), cap=-1):
    return Principal(uid, name, agency, clr, frozenset(groups), frozenset(roles), cap)


DIRECTORY = {p.user_id: p for p in [
    _p("alice.nguyen", "Alice Nguyen (OBA case worker, Team A)", "OBA", SENSITIVE, ["oba-team-a"], ["case_worker"]),
    _p("bob.martin", "Bob Martin (OBA case worker, Team B)", "OBA", SENSITIVE, ["oba-team-b"], ["case_worker"]),
    _p("carla.reyes", "Carla Reyes (APO contracting officer)", "APO", SENSITIVE, ["source-selection-2026"], ["analyst"]),
    _p("dev.patel", "Dev Patel (CPO incident responder)", "CPO", RESTRICTED, ["cpo-incident-response"], ["analyst"]),
    _p("erin.walsh", "Erin Walsh (HCO employee relations)", "HCO", SENSITIVE, ["hr-employee-relations"], ["analyst"]),
    _p("gina.hall", "Gina Hall (GAS grants officer)", "GAS", SENSITIVE, ["grants-monitoring"], ["case_worker"]),
    _p("hank.zhou", "Hank Zhou (OIG auditor)", "OIG", RESTRICTED, ["oig-audit"], ["analyst"], cap=SENSITIVE),
    _p("jo.park", "Jo Park (FRO FOIA officer)", "FRO", SENSITIVE, ["foia-reviewers"], ["case_worker"]),
    _p("ivy.public", "Ivy Lee (OBA contact-center contractor)", "OBA", PUBLIC, [], ["public_info"]),
    _p("sam.admin", "Sam Okafor (platform admin)", "OBA", PUBLIC, [], ["ops_admin"]),
]}


def get_principal(user_id: str) -> Principal | None:
    return DIRECTORY.get(user_id)
