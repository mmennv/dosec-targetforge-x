# DoSec TargetForge — X Research Access Application Package

Prepared: **17 December 2026**
Status: **DRAFT for supervisor review only. No application has been submitted.**

This folder contains the preparation package for a possible application for free,
official research access to public X/Twitter data. It is located outside the
application source code and does not modify the TargetForge implementation in
any way.

> **Read first:** `C-eligibility-checklist.md` (the honest eligibility verdict)
> and `I-missing-information.md` (what must be collected before anything can be
> submitted).

## Documents

| File | Purpose |
|---|---|
| `A-project-summary.md` | One-page project summary |
| `B-access-justification.md` | Why minimum necessary public X data is required |
| `C-eligibility-checklist.md` | Eligibility checklist with official citations and verdict |
| `D-privacy-data-plan.md` | Privacy, security, data minimization and retention plan |
| `E-api-requirements.md` | Proposed API/data access requirements |
| `F-supervisor-checklist.md` | Supervisor approval checklist |
| `G-supervisor-email-draft.md` | Formal email draft requesting supervisor review and support |
| `H-researcher-application-draft.md` | Conditional draft of the official researcher application (placeholders for university-supplied facts) |
| `I-missing-information.md` | Information that must be collected before submission |
| `J-fallback-decision.md` | Fallback decision if the project is not eligible |
| `SUPERVISOR-DECISION-PACKAGE.md` | Concise one-stop decision package for the supervisor (purpose, mismatch, questions, checklists, email draft) |
| `L-transport-integration-spec.md` | Live transport integration specification (credential handling, X API v2 mapping, wiring) — implementation deferred until authorization exists |

## Verified official sources (retrieved 16–17 December 2026)

- Regulation (EU) 2022/2065 (Digital Services Act), in particular
  Articles 34(1), 35, 40(4), 40(8) and 40(12):
  https://eur-lex.europa.eu/eli/reg/2022/2065/oj/eng
- X Help Center — DSA Data Access for Vetted Researchers (current page,
  retrieved 17 Dec 2026):
  https://help.x.com/en/rules-and-policies/dsa-vetted-researchers
- X DSA Researcher Application Form (Article 40(12) route, link confirmed on
  the X page above):
  https://docs.google.com/forms/d/e/1FAIpQLSdo0O-D6Kxa3cV4g1JLz2T_0Sk3hdEnTdv8dJmibagCnzJ7kg/viewform
- European Commission DSA Data Access Portal (Article 40(4) route):
  https://data-access.dsa.ec.europa.eu/home
- Commission Delegated Regulation (EU) 2025/2050 of 1 July 2025 (vetted
  researcher application and data access request procedures).
- European Commission — "Commission accepts X's corrective measures to
  terminate breaches of the DSA" (15 July 2026):
  https://digital-strategy.ec.europa.eu/en/news/commission-accepts-xs-corrective-measures-terminate-breaches-dsa
- X API pricing (pay-per-usage, no free tier; free credits require a first
  credit purchase with a saved payment card):
  https://docs.x.com/x-api/getting-started/pricing
- Directive (EU) 2019/790, Article 2(1) (definition of "research organisation").
- Regulation (EU) 2016/679 (GDPR).

## Key legal distinction

- **Article 40(4) DSA** — access to **non-public** data through a *vetted
  researcher* status awarded by the Digital Services Coordinator (DSC) of the
  Member State of the researcher's research organisation, via the Commission's
  DSA Data Access Portal. Requires all conditions of Article 40(8)(a)–(g),
  including affiliation to a research organisation as defined in Directive
  (EU) 2019/790.
- **Article 40(12) DSA** — access to **publicly accessible** data (real-time
  where technically possible) for researchers, including those affiliated to
  not-for-profit bodies, organisations and associations, who comply with
  Article 40(8) points (b), (c), (d) and (e), and who use the data **solely**
  for research that contributes to the detection, identification and
  understanding of systemic risks in the Union pursuant to Article 34(1).
  This is the route relevant to TargetForge (public profiles and public posts),
  and it does not require EU research-organisation affiliation.

## Headline finding (evidence-based, not a guarantee)

TargetForge's **current** objective — defensive enterprise OSINT and
organizational exposure analysis — does **not**, as stated, constitute research
"contributing to the detection, identification and understanding of systemic
risks in the Union" under Article 34(1) DSA. The technical, security and
data-minimization requirements are already demonstrated by the project; the
**research-purpose requirement is the decisive unmet condition**, and any
reframing of the objective toward a genuine Article 34(1) systemic-risk
research question (for example, coordinated inauthentic behaviour or
disinformation by organizations) is a decision that belongs to the university
supervisor, not to this package. See `C-eligibility-checklist.md` for the
evidence and the recommended decision.
