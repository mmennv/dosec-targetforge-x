# Limitations, Ethics and Blocked Capabilities

## Offline scope and trust boundaries

The [Phase 15 demo](phase15-offline-demo.md) opens an existing historical
investigation. Missing credentials select the blocked provider. The optional
xfetch relay consumes credits and was not contacted during this validation.
No official X integration or independent source authorization is claimed.

| Question | What the demo establishes |
|---|---|
| Local byte integrity | Current sizes and SHA-256 digests match retained expectations. Local digests alone cannot detect coordinated replacement of files and trusted records. |
| Provenance completeness | Page, entity, graph and report references can be traced to retained responses within one investigation. A request limit can exclude rows or later pages. |
| Provider accuracy | The retained bytes are third-party responses. Their completeness, accuracy and freshness remain external uncertainties. |
| Independent verification | Source claims and account relationships require independent review. An observation alone establishes no vulnerability. |

Use loopback on a trusted workstation. The local API exposes data and write
operations. Do not publish it or share evidence bundles, temporary copies or
exports without permission. Keep credentials out of files and screenshots.
Provider errors can contain untrusted text. The xfetch boundary rejects
responses that echo its credential. Absence of a leak in the tested paths
does not establish global data-loss prevention. Live retries and fallback
requests can add transport attempts beyond logical page counts. Never use a
page limit as a billing guarantee.

## Phase 2 Scweet-derived adapter limitations

- Only MIT-permitted Scweet parsing/model/identity code was adapted (see
  `THIRD_PARTY_NOTICES.md`); Scweet's cookie/session/GraphQL transport was not
  copied or enabled. No Scweet transport is bundled.
- `ScweetCompatibleProvider` advertises zero capabilities and raises
  `ProviderAccessBlocked` unless an explicitly injected transport attests
  `permitted=True`, `verified=True`, `zero_cost=True`; it is not registered by
  `build_default_router`.
- The Scweet-compatible parsers were validated only with inline
  software-validation payloads in `tests/test_scweet_compat.py` and
  `tests/test_phase2_integration.py`. They are **live-unverified against real
  X responses** and must not be described as live collection.
- Absent counts/booleans remain `None` (never coerced to `0`/`False`) and are
  listed in `missing_fields`. `observed_at` is `null` when the payload/source
  returned no usable timestamp; no timestamp is fabricated.

## Rejected techniques

No login bypass, CAPTCHA solving, anti-bot circumvention, rate-limit evasion,
private/undocumented endpoints, paid proxies, or
cookie-authenticated scraping. Unofficial mirrors and browser automation were
rejected (see `docs/provider-assessment.md`).

## Analytical limitations (when data is collected via an authorised provider)

- Findings are deterministic and rule-based, derived only from explicit fields
  in returned public data. Classifications are conservative: `OBSERVATION`,
  `POTENTIAL_EXPOSURE`, `CONFIRMED_FINDING`.
- No phishing susceptibility scores, individual vulnerability scores, target
  rankings, or inferred private relationships are produced.
- **All findings require analyst review.** A `POTENTIAL_EXPOSURE` is not proof
  of compromise or targeting.
- Missing fields are recorded, never filled speculatively.
- Affiliations count only when explicitly present. Unverified affiliations do
  not become graph edges.
- Requested `limit` bounds posts; a full live run requires both live profile and
  posts and verified evidence before `is_complete=true`.
- Evidence integrity detects post-storage tampering/missing files but does not
  prove the truthfulness of the source content itself.
- Reports and storage are local-only; the module does not attempt to identify
  real persons beyond the queried public handle and explicit references.

## Safety

Use only for defensive, academic or authorised OSINT. Respect platform terms,
`robots.txt`, privacy and applicable law. Do not use this software to harass,
dox, or target individuals.
