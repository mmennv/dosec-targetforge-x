# H. Conditional Draft — Official Researcher Application (Article 40(12))

> **Do not submit.** This draft is a template for the X DSA Researcher
> Application Form (Article 40(12) route):
> https://docs.google.com/forms/d/e/1FAIpQLSdo0O-D6Kxa3cV4g1JLz2T_0Sk3hdEnTdv8dJmibagCnzJ7kg/viewform
>
> It contains placeholders `[IN SQUARE BRACKETS]` for facts only the
> university/supervisor can supply (see `I-missing-information.md`). It must
> not be used until the supervisor approves the research framing described in
> `C-eligibility-checklist.md` and `F-supervisor-checklist.md`.

---

## 1. Applicant identity

- **Researcher(s):** [FULL NAME(S) OF STUDENT(S)]
- **Affiliation:** El Sewedy University of Technology, [DEPARTMENT],
  graduation project 2026/2027
- **Supervisor:** Dr. [SUPERVISOR NAME], [TITLE]
- **Contact email(s):** [UNIVERSITY EMAIL ADDRESS(ES)]
- **Status:** student researchers affiliated with a university (a
  not-for-profit research/educational organisation)

## 2. Research purpose (Article 34(1) DSA)

[PLACEHOLDER — TO BE WRITTEN BY THE SUPERVISOR, AND ONLY IF A GENUINE
ARTICLE 34(1) FRAMING IS AGREED. The final text must state the specific
systemic risk studied — e.g., risks to civic discourse or electoral processes
from coordinated inauthentic behaviour or organizational disinformation on X —
and how TargetForge's public-data analysis contributes to detecting,
identifying and understanding that risk in the Union. This paragraph must
match the thesis, not be invented for the form.]

## 3. Independence and funding (Article 40(8)(b)–(c))

We declare that this research is independent from commercial interests and
receives no funding from commercial sponsors. Funding: [NONE / STATE ANY
FUNDING SOURCE].

[SUPPORTED BY: university letter — see F-supervisor-checklist.md.]

## 4. Data requested and proportionality (Article 40(8)(e))

Minimum necessary **public** data, as detailed in the attached
research-access justification:

- Public username-based profile lookup (public profile fields only).
- Multiple recent public posts of the requested account (page size ≤ 100).
- Cursor pagination.
- Explicit public interaction references (mentions, replies, quotes,
  reposts).
- Original post/profile URLs and publication timestamps.

The access is necessary because the analysis pipeline requires genuine public
posts of the investigated account; it is proportionate because it is limited
to a bounded set of public accounts, one investigation at a time, with
data-minimizing storage (see security plan).

## 5. Security and confidentiality measures (Article 40(8)(d))

We will store retrieved data locally only, restrict access to the project
team and supervisor, hash every raw response (SHA-256) for integrity,
maintain separate source/retrieval/analyst timestamps, store no non-public
data, transfer nothing to third parties, and delete collected data per the
attached retention plan. The full technical and organisational measures are
described in the attached privacy, security, data minimization and retention
plan.

## 6. Use of results

The data will be used solely for the research purpose stated in section 2.
Results will be made publicly available free of charge within a reasonable
period after completion, subject to Regulation (EU) 2016/679 and platform
terms.

## 7. Acceptance of terms

We will create an X developer account, accept the X Developer Agreement and
Developer Policy as applicable to DSA research access, and comply with any
additional conditions X states for this access (including non-disclosure
requirements where applicable).
