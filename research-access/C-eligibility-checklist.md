# C. Eligibility Checklist — Evidence and Official Citations

Date of assessment: **17 December 2026**. All official sources were re-checked
on this date. This is an **evidence-based assessment, not a guarantee**.

## 1. The two official routes (current)

| Route | Legal basis | What it covers | Where to apply | Verified on |
|---|---|---|---|---|
| X DSA Researcher Application Form | DSA Article 40(12) | **Publicly accessible** data, real-time where technically possible | Google Form listed on X's own DSA page: https://docs.google.com/forms/d/e/1FAIpQLSdo0O-D6Kxa3cV4g1JLz2T_0Sk3hdEnTdv8dJmibagCnzJ7kg/viewform | 17 Dec 2026 (link present on https://help.x.com/en/rules-and-policies/dsa-vetted-researchers) |
| DSA Data Access Portal | DSA Article 40(4) + Delegated Regulation (EU) 2025/2050 | **Non-public** data for vetted researchers | https://data-access.dsa.ec.europa.eu/home | 17 Dec 2026 (portal is the stated route on X's page) |

**TargetForge needs only public data → the relevant route is Article 40(12).**

## 2. Article 40(12) conditions (from the DSA legal text)

Article 40(12) requires compliance with Article 40(8) points **(b), (c), (d)
and (e)** and use of the data **solely** for research that contributes to the
detection, identification and understanding of systemic risks in the Union
pursuant to Article 34(1):

- **(b) independence from commercial interests**
- **(c) disclosure of research funding**
- **(d) capability to fulfil data security and confidentiality requirements,
  with a description of technical and organisational measures**
- **(e) necessity and proportionality of the access, and expected results that
  contribute to the Article 34(1) purposes**

Note: Article 40(12) explicitly extends to researchers "affiliated to not for
profit bodies, organisations and associations" — affiliation to an EU research
organisation is **not** required for this route (that condition, Article
40(8)(a), applies to the Article 40(4) vetted-researcher route).

## 3. Condition-by-condition assessment for TargetForge

| Condition | Status | Evidence |
|---|---|---|
| (b) Independence from commercial interests | **Not yet demonstrated** | Graduation project with no known commercial sponsor, but no formal statement exists. Requires a signed supervisor/university declaration of independence and disclosure of any funding. |
| (c) Funding disclosure | **Satisfied / can be demonstrated** | University graduation project; no external funding known. A one-line disclosure in the application covers this. |
| (d) Data security and confidentiality capability | **Satisfied (technical)** — organisational part needs the university statement | The project already implements: per-response SHA-256 evidence hashing, local-only storage, data minimization (missing fields stay null), separation of event/retrieval/analyst timestamps, no third-party transfer, no credentials stored. The application must describe these measures (see `D-privacy-data-plan.md`). |
| (e) Necessity and proportionality | **Partially satisfied** | `B-access-justification.md` documents a minimal, bounded data request. |
| **Sole purpose: Article 34(1) systemic-risk research** | **NOT satisfied as currently framed — the decisive gap** | TargetForge's stated objective is defensive enterprise OSINT and organizational exposure analysis. That objective, as stated, is not "research that contributes to the detection, identification and understanding of systemic risks in the Union" (Article 34(1): illegal content; fundamental rights; civic discourse and electoral processes; gender-based violence; minors; public health; public security…). |

## 4. The decisive gap, stated honestly

**A graduation-project objective of "enterprise OSINT / organizational exposure
analysis" does not meet the Article 34(1) systemic-risk purpose test.**

This package does **not** invent a research connection to EU systemic risks.
Whether the project can be genuinely reframed — for example, toward studying
coordinated inauthentic behaviour, organizational disinformation or influence
operations that relate to Article 34(1) risks such as civic discourse and
electoral processes — is an **academic decision for the supervisor**, and the
reframing would have to be real, documented in the project thesis, and applied
consistently, not added to an access form merely to pass screening.

Without such a genuine reframing:

- **Article 40(12) eligibility: low.**
- With a genuine, supervisor-approved reframing toward a real Article 34(1)
  research question: **moderate** (all other conditions are met or easily
  demonstrable).

## 5. Additional verified facts that affect the assessment

- **European Commission decision of 15 July 2026** ("Commission accepts X's
  corrective measures to terminate breaches of the DSA"): the Commission
  accepted X's action plan. X committed, among other things, to **provide
  eligible researchers with access to public data free of charge**, to revise
  its screening so eligible researchers are not wrongly excluded, and to update
  its terms to state that eligible researchers are not contractually prohibited
  from scraping publicly available data. The Board for Digital Services found
  X's action plan **overall inadequate**, and the Commission issued clarifying
  implementation requirements; implementation is under enhanced supervision
  with a six-month implementation window. **Interpretation:** the free access
  commitment is real and current, but it is conditional on *eligibility*
  (the Article 34(1) purpose test above), and the screening process itself is
  still being corrected.
- **X API v2 pricing** (checked 16–17 Dec 2026): pay-per-usage, no free tier.
  The advertised "$20 free credits" require saving a payment card and
  completing a **first credit purchase** — therefore not genuinely zero-cost.
- **Community Notes dataset** is downloadable free of charge but contains only
  notes, not profiles/posts — it cannot satisfy the TargetForge workflow.
- No other current, official, free X academic access program was found.

## 6. Verdict

- **Current state of the project objective: not eligible** for Article 40(12)
  because the systemic-risk purpose test is unmet.
- **Eligibility is achievable** only through a genuine, supervisor-approved
  academic reframing of the research question toward an Article 34(1) systemic
  risk, with the supporting declarations listed in
  `F-supervisor-checklist.md`.
- **Nothing in this package should be submitted until the supervisor confirms
  the reframing** and supplies the facts listed in `I-missing-information.md`.
