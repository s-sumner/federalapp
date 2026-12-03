"""Deterministic synthetic federal-civilian data: cases (system of record) and ~50k documents.

Everything is fictional (agencies, people, SSNs use obviously fake patterns, emails use example.com).
Seeded per index so generation is reproducible and parallelisable.
"""
from __future__ import annotations

import datetime as dt
import random

from ..security.identity import GROUP_BITS, INTERNAL, PUBLIC, RESTRICTED, SENSITIVE

FIRST = ["Maria", "James", "Linh", "Omar", "Priya", "Daniel", "Sofia", "Marcus", "Aisha", "Tomas", "Grace", "Kenji",
         "Elena", "Andre", "Fatima", "Colin", "Rosa", "Victor", "Hannah", "Dmitri"]
LAST = ["Lopez", "Carter", "Tran", "Haddad", "Raman", "Brooks", "Rossi", "Webb", "Khan", "Novak", "Foster", "Mori",
        "Petrov", "Dixon", "Rahimi", "Hughes", "Garza", "Ibarra", "Kemp", "Volkov"]
STREETS = ["Maple", "Oak", "Cedar", "Pine", "Elm", "Birch", "Willow", "Lake", "Hill", "River"]
CITIES = [("Springfield", "IL", "62704"), ("Riverton", "WY", "82501"), ("Fairview", "OR", "97024"),
          ("Madison", "WI", "53703"), ("Franklin", "TN", "37064"), ("Clinton", "IA", "52732")]

CASE_TYPES = {
    "OBA": ["disability benefits claim", "survivor benefits claim", "retirement benefits claim", "overpayment waiver request"],
    "GAS": ["grant compliance review", "cost allowability review", "closeout audit"],
    "FRO": ["FOIA request", "FOIA appeal"],
}
STATUSES = ["Intake", "Pending medical evidence", "Under review", "Awaiting supervisor sign-off", "Decision drafted", "Closed"]
PRIORITIES = ["Routine", "Elevated", "Expedited"]
N_CASES = 3000


def case_ssn(i: int) -> str:  # obviously synthetic, but passes the SSN pattern
    r = random.Random(i * 31 + 7)
    return f"{r.randint(100, 665)}-{r.randint(10, 99)}-{r.randint(1000, 9999)}"


def make_case(i: int) -> dict:
    r = random.Random(i * 7919)
    if i <= 1800:
        agency, team = "OBA", ("oba-team-a" if i % 2 == 1 else "oba-team-b")
        assigned = "alice.nguyen" if i % 2 == 1 else "bob.martin"
    elif i <= 2400:
        agency, team, assigned = "GAS", "grants-monitoring", "gina.hall"
    else:
        agency, team, assigned = "FRO", "foia-reviewers", "jo.park"
    ctype = r.choice(CASE_TYPES[agency])
    first, last = r.choice(FIRST), r.choice(LAST)
    city, st, zp = r.choice(CITIES)
    opened = dt.date(2025, 1, 1) + dt.timedelta(days=r.randint(0, 600))
    status = r.choice(STATUSES)
    summaries = {
        "OBA": "Claimant submitted supporting documents; reviewer is verifying eligibility and work history.",
        "GAS": "Recipient submitted quarterly reports; reviewer is testing drawdowns against allowable cost categories.",
        "FRO": "Request logged; search tasking issued to program offices; fee category determined.",
    }
    return dict(
        case_id=f"CASE-2026-{i:06d}", agency=agency, case_type=ctype, status=status, priority=r.choice(PRIORITIES),
        assigned_to=assigned, team_group=team, sens=SENSITIVE, opened=opened.isoformat(),
        due=(opened + dt.timedelta(days=r.choice([30, 45, 60, 90]))).isoformat(),
        program=r.choice(["Core Program", "Veterans Pathway", "Rural Initiative", "Disaster Relief"]),
        summary=summaries[agency],
        claimant_name=f"{first} {last}", claimant_ssn=case_ssn(i),
        claimant_dob=f"{r.randint(1945, 1995)}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}",
        claimant_email=f"{first.lower()}.{last.lower()}{i}@example.com",
        claimant_phone=f"(202) 555-{r.randint(100, 999):03d}{r.randint(0, 9)}",
        claimant_address=f"{r.randint(10, 9999)} {r.choice(STREETS)} Street, {city}, {st} {zp}",
    )


# --------------------------------------------------------------------------------------------- documents
ACTIONS = ["submit the completed form", "notify the assigned reviewer", "record the determination in the case system",
           "obtain supervisory concurrence", "update the tracking log", "send written acknowledgement",
           "escalate the file to the program manager", "complete the checklist", "archive supporting records",
           "confirm identity using the approved verification method"]
TRIGGERS = ["receipt of a complete package", "the date of the notice", "the close of the reporting period",
            "assignment of the file", "identification of the discrepancy", "the effective date of this guidance"]
ROLES = ["program analyst", "case reviewer", "contracting officer", "grants specialist", "records liaison",
         "supervisory specialist", "privacy officer", "approving official", "branch chief"]
DUTIES = ["maintaining accurate and timely records", "ensuring compliance with applicable statutes and regulations",
          "reviewing exceptions before approval", "reporting material deficiencies", "protecting sensitive information"]
APPROVERS = ["Deputy Director", "Division Chief", "Senior Accountable Official", "Chief Counsel designee"]
SCOPES = ["all headquarters and field offices", "contractor personnel with system access", "staff in grades GS-9 through GS-14",
          "programs funded through annual appropriations", "regional service centers"]
REVIEWS = ["secondary review", "legal sufficiency review", "management certification", "documented risk acceptance"]
UNITS = ["calendar days", "business days"]

TOPICS = {
    "policy_memo": ["Records Disposition", "Interim Delegation of Authority", "Telework Eligibility Review", "Fleet Vehicle Use",
                    "Purchase Card Oversight", "Customer Service Standards", "Data Quality Certification", "Annual Training Requirements",
                    "Workspace Reservation", "Mailroom Operations", "Property Accountability", "Accessibility Compliance"],
    "sop": ["Intake Processing", "Quality Assurance Sampling", "File Transfer Between Offices", "Customer Callback Handling",
            "Supervisor Escalation", "Document Scanning and Indexing", "Records Request Triage", "Backlog Prioritization",
            "Case Closure Verification", "Correspondence Review", "Appointment Scheduling", "Evidence Receipt Logging"],
    "faq": ["How do I check the status of my application", "How do I update my mailing address", "Where do I send supporting documents",
            "What identification is required", "How do I request a copy of a notice", "Who can help me complete the form"],
    "grant_notice": ["Community Resilience", "Workforce Training", "Rural Health Access", "Clean Water Infrastructure",
                     "Digital Equity", "Small Business Innovation"],
    "grant_monitoring": ["Delta County Water Authority", "Northern Plains Training Consortium", "Riverside Health Alliance",
                         "Lakeshore Community Fund", "Mesa Workforce Board", "Harbor Digital Partnership"],
    "contract_memo": ["Janitorial Services", "Network Maintenance", "Records Digitization", "Training Delivery", "Facilities Security",
                      "Data Analytics Support"],
    "source_selection": ["Beacon Analytics", "Cobalt Systems", "Summit Federal Solutions", "Pioneer Data Group", "Granite Technologies"],
    "foia": ["Staff directory", "Contract file", "Inspection records", "Email correspondence", "Program statistics"],
    "hr_policy": ["Leave Administration", "Performance Management", "Awards and Recognition", "Telework", "Onboarding"],
    "hr_action": ["Performance improvement plan", "Letter of counseling", "Short suspension", "Reassignment", "Reasonable accommodation"],
    "it_policy": ["Access Control", "Incident Reporting", "Media Sanitization", "Backup and Recovery", "Vulnerability Management"],
    "it_incident": ["Phishing campaign", "Misconfigured storage", "Credential stuffing attempt", "Lost laptop", "Malware detection"],
    "oig_public": ["Audit of Claims Processing", "Review of Grant Oversight", "Evaluation of Records Management", "Audit of Purchase Cards"],
    "oig_workpaper": ["Interview summary", "Sampling methodology", "Test results", "Exception analysis"],
    "travel": ["Lodging and Per Diem", "Rental Cars", "Voucher Submission", "Foreign Travel Approval"],
}
TYPE_AGENCY = {
    "policy_memo": ["OBA", "GAS", "APO", "HCO", "CPO", "FRO"], "sop": ["OBA", "GAS", "FRO", "APO"], "faq": ["OBA", "GAS", "GOV"],
    "grant_notice": ["GAS"], "grant_monitoring": ["GAS"], "contract_memo": ["APO"], "source_selection": ["APO"],
    "foia": ["FRO"], "hr_policy": ["HCO", "GOV"], "hr_action": ["HCO"], "it_policy": ["CPO", "GOV"], "it_incident": ["CPO"],
    "oig_public": ["OIG"], "oig_workpaper": ["OIG"], "travel": ["GOV"], "case_file": ["OBA"],
}
# (sensitivity, required group or None)
TYPE_ACL = {
    "policy_memo": (INTERNAL, None), "sop": (INTERNAL, None), "faq": (PUBLIC, None), "grant_notice": (PUBLIC, None),
    "grant_monitoring": (SENSITIVE, "grants-monitoring"), "contract_memo": (INTERNAL, None),
    "source_selection": (SENSITIVE, "source-selection-2026"), "foia": (SENSITIVE, "foia-reviewers"),
    "hr_policy": (INTERNAL, None), "hr_action": (SENSITIVE, "hr-employee-relations"), "it_policy": (INTERNAL, None),
    "it_incident": (RESTRICTED, "cpo-incident-response"), "oig_public": (PUBLIC, None),
    "oig_workpaper": (RESTRICTED, "oig-audit"), "travel": (PUBLIC, None), "case_file": (SENSITIVE, None),
}
TYPE_WEIGHTS = {
    "policy_memo": 7100, "sop": 6000, "faq": 4000, "grant_notice": 2500, "grant_monitoring": 3000, "contract_memo": 3000,
    "source_selection": 2500, "case_file": 8000, "foia": 2500, "hr_policy": 1500, "hr_action": 2000, "it_policy": 1500,
    "it_incident": 2000, "oig_public": 1000, "oig_workpaper": 1500, "travel": 1000,
}
TYPE_LABEL = {
    "policy_memo": "Policy Memo", "sop": "Standard Operating Procedure", "faq": "Public FAQ", "grant_notice": "Notice of Funding Opportunity",
    "grant_monitoring": "Grant Monitoring Report", "contract_memo": "Contract Award Memo", "source_selection": "Source Selection Evaluation",
    "case_file": "Case File", "foia": "FOIA Request File", "hr_policy": "HR Policy", "hr_action": "Personnel Action Record",
    "it_policy": "IT Security Policy", "it_incident": "Security Incident Report", "oig_public": "OIG Public Report",
    "oig_workpaper": "OIG Workpaper", "travel": "Travel Policy",
}


def _pick(r, xs):
    return xs[r.randrange(len(xs))]


def _para(r, n=3) -> str:
    out = []
    for _ in range(n):
        k = r.randrange(6)
        if k == 0:
            out.append(f"Staff must {_pick(r, ACTIONS)} within {r.choice([5, 10, 14, 20, 30, 45, 60])} {_pick(r, UNITS)} of {_pick(r, TRIGGERS)}.")
        elif k == 1:
            out.append(f"The {_pick(r, ROLES)} is responsible for {_pick(r, DUTIES)}.")
        elif k == 2:
            out.append(f"Exceptions require written approval from the {_pick(r, APPROVERS)}.")
        elif k == 3:
            out.append(f"This guidance applies to {_pick(r, SCOPES)}.")
        elif k == 4:
            out.append(f"Amounts above ${r.choice([500, 2500, 5000, 25000, 75000]):,} require {_pick(r, REVIEWS)}.")
        else:
            out.append(f"Records created under this process must be retained for {r.choice([3, 5, 6, 7, 10])} years and then dispositioned per the approved schedule.")
    return " ".join(out)


def _date(r) -> dt.date:
    return dt.date(2019, 1, 1) + dt.timedelta(days=r.randint(0, 2500))


def make_doc(idx: int, doc_type: str, base_seed: int = 17) -> dict:
    """Generate one synthetic document. `idx` is 1-based and forms the DOC-xxxxxx id."""
    r = random.Random(base_seed * 1_000_003 + idx)
    agency = _pick(r, TYPE_AGENCY[doc_type])
    sens, grp = TYPE_ACL[doc_type]
    d = _date(r)
    status = "current"
    case_id = None
    known: list[str] = []
    num = f"{d.year}-{r.randint(1, 999):04d}"
    label = TYPE_LABEL[doc_type]

    if doc_type == "case_file":
        ci = r.randint(1, 1800)
        c = make_case(ci)
        case_id, agency, grp = c["case_id"], "OBA", c["team_group"]
        title = f"{label} {case_id}"
        known = [c["claimant_name"], c["claimant_name"].split()[1]]
        body = (f"# {title}\n\n## Claimant Information\nName: {c['claimant_name']}\nSSN: {c['claimant_ssn']}\nDOB: {c['claimant_dob']}\n"
                f"Address: {c['claimant_address']}\nPhone: {c['claimant_phone']}\nEmail: {c['claimant_email']}\n\n"
                f"## Case Summary\nCase type: {c['case_type']}. Program: {c['program']}. Opened {c['opened']}. Priority: {c['priority']}.\n"
                f"{c['summary']} {_para(r, 2)}\n\n## Evidence Received\n"
                f"Received {r.randint(1, 9)} documents including {_pick(r, ['employment records', 'medical statements', 'tax filings', 'service records'])}. "
                f"{_para(r, 2)}\n\n## Case Notes\n{d.isoformat()}: Spoke with {c['claimant_name']} by phone at {c['claimant_phone']}; "
                f"claimant confirmed mailing address {c['claimant_address']}. {_para(r, 2)}\n")
    elif doc_type == "faq":
        q = _pick(r, TOPICS["faq"])
        title = f"{q}? ({agency})"
        body = (f"# {title}\n\n## Answer\n{q} Use the online portal or call the contact center. {_para(r, 2)}\n\n"
                f"## More Information\n{_para(r, 3)} Public notices are posted on the agency website.\n")
    elif doc_type == "grant_notice":
        t = _pick(r, TOPICS["grant_notice"])
        title = f"NOFO {num}: {t} Grant Program"
        body = (f"# {title}\n\n## Overview\nThe Grants & Awards Service invites applications for the {t} program. "
                f"{_para(r, 2)}\n\n## Award Information\nMaximum award is ${r.choice([250, 500, 750, 1000, 1500]) * 1000:,} with a cost share of "
                f"{r.choice([0, 10, 15, 25])} percent. Applications are due {(d + dt.timedelta(days=60)).strftime('%B %d, %Y')}.\n\n"
                f"## Eligibility\n{_para(r, 3)}\n")
    elif doc_type == "grant_monitoring":
        t = _pick(r, TOPICS["grant_monitoring"])
        title = f"Monitoring Report {num}: {t}"
        body = (f"# {title}\n\n## Scope\nOn-site and desk review of {t} for fiscal year {d.year}. {_para(r, 2)}\n\n"
                f"## Findings\nUnallowable costs of ${r.randint(1, 90) * 1000 + r.randint(0, 999):,} were identified in the travel category. "
                f"{_para(r, 3)}\n\n## Corrective Actions\n{_para(r, 3)}\n")
    elif doc_type == "source_selection":
        t = _pick(r, TOPICS["source_selection"])
        title = f"Source Selection Evaluation {num}: {t}"
        body = (f"# {title}\n\n## Technical Evaluation\nOfferor {t} received a technical score of {r.randint(60, 98)} out of 100. {_para(r, 3)}\n\n"
                f"## Price Evaluation\nEvaluated total price was ${r.randint(2, 40)}.{r.randint(0, 9)} million. {_para(r, 2)}\n\n"
                f"## Source Selection Information\nThis document contains source selection information and must not be disclosed outside the evaluation team.\n")
    elif doc_type == "contract_memo":
        t = _pick(r, TOPICS["contract_memo"])
        title = f"Contract Award Memo {num}: {t}"
        body = (f"# {title}\n\n## Award Summary\nThe agency awarded a contract for {t} with a period of performance of {r.randint(1, 5)} years. "
                f"{_para(r, 2)}\n\n## Rationale\n{_para(r, 3)}\n")
    elif doc_type == "foia":
        t = _pick(r, TOPICS["foia"])
        nm = f"{_pick(r, FIRST)} {_pick(r, LAST)}"
        known = [nm]
        title = f"FOIA Request File {num}: {t}"
        body = (f"# {title}\n\n## Requester\nRequester: {nm}\nEmail: {nm.split()[0].lower()}{idx}@example.com\nPhone: (202) 555-{r.randint(1000, 9999)}\n\n"
                f"## Request\nRequester seeks records related to: {t}. {_para(r, 2)}\n\n## Processing\n{_para(r, 3)}\n")
    elif doc_type == "hr_action":
        t = _pick(r, TOPICS["hr_action"])
        nm = f"{_pick(r, FIRST)} {_pick(r, LAST)}"
        known = [nm]
        title = f"Personnel Action {num}: {t}"
        body = (f"# {title}\n\n## Employee\nEmployee: {nm}\nSSN: {r.randint(100, 665)}-{r.randint(10, 99)}-{r.randint(1000, 9999)}\n\n"
                f"## Action\n{t} issued after review by employee relations. {_para(r, 3)}\n\n## Appeal Rights\n{_para(r, 2)}\n")
    elif doc_type == "it_incident":
        t = _pick(r, TOPICS["it_incident"])
        title = f"Incident Report INC-{d.year}-{r.randint(1, 9999):04d}: {t}"
        body = (f"# {title}\n\n## Summary\n{t} detected on host WS-{r.randint(1000, 9999)}. {_para(r, 2)}\n\n"
                f"## Containment\nThe host was isolated within {r.randint(1, 6)} hours. {_para(r, 3)}\n\n## Lessons Learned\n{_para(r, 2)}\n")
    elif doc_type == "oig_workpaper":
        t = _pick(r, TOPICS["oig_workpaper"])
        title = f"OIG Workpaper WP-{r.randint(1, 400)}: {t}"
        body = f"# {title}\n\n## Procedure\n{_para(r, 3)}\n\n## Conclusion\n{_para(r, 2)} Sample size was {r.randint(20, 300)} files.\n"
    elif doc_type == "oig_public":
        t = _pick(r, TOPICS["oig_public"])
        title = f"{t} ({d.year})"
        body = (f"# {title}\n\n## Results in Brief\nThe OIG made {r.randint(3, 15)} recommendations to improve oversight. {_para(r, 2)}\n\n"
                f"## Management Response\n{_para(r, 3)}\n")
    elif doc_type == "travel":
        t = _pick(r, TOPICS["travel"])
        title = f"Travel Policy {num}: {t}"
        body = (f"# {title}\n\n## Policy\nTravelers must follow the {t.lower()} requirements. Lodging is reimbursed up to the locality maximum. {_para(r, 3)}\n\n"
                f"## Procedures\n{_para(r, 3)}\n")
    elif doc_type in ("hr_policy", "it_policy"):
        t = _pick(r, TOPICS[doc_type])
        title = f"{label} {num}: {t}"
        body = f"# {title}\n\n## Purpose\nThis policy establishes requirements for {t.lower()}. {_para(r, 2)}\n\n## Requirements\n{_para(r, 4)}\n\n## Responsibilities\n{_para(r, 2)}\n"
    else:  # policy_memo, sop
        t = _pick(r, TOPICS[doc_type])
        title = f"{agency} {label} {num}: {t}"
        if r.random() < 0.12:
            status = "superseded"
        body = (f"# {title}\n\n## Purpose\nThis document establishes guidance for {t.lower()} at {agency}. {_para(r, 2)}\n\n"
                f"## Procedures\n{_para(r, 4)}\n\n## Roles and Responsibilities\n{_para(r, 3)}\n\n## References\n{_para(r, 1)}\n")
    return dict(
        doc_id=f"DOC-{idx:06d}", agency=agency, doc_type=doc_type, title=title, sens=sens, groups=[grp] if grp else [],
        doc_date=d.isoformat(), status=status, case_id=case_id, source_uri=f"s3://fedkb-raw/{agency.lower()}/{idx:06d}.md",
        body=body, known_pii=known)


def plan_types(n_random: int, seed: int = 5) -> list[str]:
    """Deterministic list of doc types for the random portion, proportional to TYPE_WEIGHTS."""
    total = sum(TYPE_WEIGHTS.values())
    counts = {t: int(n_random * w / total) for t, w in TYPE_WEIGHTS.items()}
    rem = n_random - sum(counts.values())
    for t in sorted(TYPE_WEIGHTS, key=TYPE_WEIGHTS.get, reverse=True)[:rem]:
        counts[t] += 1
    seq = [t for t, c in counts.items() for _ in range(c)]
    random.Random(seed).shuffle(seq)
    return seq
