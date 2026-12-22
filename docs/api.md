# FastAPI Reference

Run: `.venv/bin/python -m targetforge_x.cli serve-api --port 18672`
Interactive docs: `http://127.0.0.1:18672/docs`

## Phase 13 (current) — read/write contract

**Read-only endpoints** never contact a provider and never spend credits:

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Service status, schema version, provider health matrix. |
| GET | `/api/v1/capabilities` | Full provider capability matrix and health. |
| GET | `/api/v1/preflight?username=&limit=&provider_id=` | Username normalization, provider options, credit estimate, last-known balance, limits, permitted scope, existing same-username investigations. 422 on invalid input/unknown provider. |
| GET | `/api/v1/credits` | Recorded credit ledger from `VERIFIED`-integrity investigations (`total_verified_charged`, `latest_remaining`, `last_observation`, `balance_refreshed_by_network: false`). |
| GET | `/api/v1/investigations` | Summaries: status, report status, record counts, integrity, credits. |
| GET | `/api/v1/investigations/{id}` or `/report` | Full integration report (`targetforge.x.integration.v1`). |
| GET | `/api/v1/investigations/{id}/profiles` | Accounts, organizations and integrity summary. |
| GET | `/api/v1/investigations/{id}/posts` | Posts, corrected classification summary and activity summary. |
| GET | `/api/v1/investigations/{id}/analysis` | Content analysis, corrections layer and exposure classifications. |
| GET | `/api/v1/investigations/{id}/findings` | Findings and analyst-review requirement. |
| GET | `/api/v1/investigations/{id}/graph?mode=corrected\|original\|comparison` | Default `corrected` returns graph `{nodes, edges, metadata}`. `original` returns stored graph object. `comparison` returns `{corrected, original, corrections_applied, corrections}`. |
| GET | `/api/v1/investigations/{id}/evidence` | Evidence records and integrity summary (`evidence_bundle`). |
| GET | `/api/v1/investigations/{id}/evidence/{evidence_id}` | Raw stored bytes (404 missing, 409 failed integrity). |
| GET | `/api/v1/investigations/{id}/credits` | Verified + per-investigation recorded credit usage. |
| GET | `/api/v1/investigations/{id}/reports` | Lists existing local report artifacts (`regenerated: false`); never regenerates. |
| GET | `/api/v1/investigations/{id}/reports/{artifact_path}` | Streams an existing artifact (JSON/PDF/CSV ZIP/Bundle ZIP); path traversal rejected with 400, missing file 404. |
| POST | `/api/v1/investigations/{id}/evidence/verify` | Local re-hash/reference check; returns `status` = `VERIFIED` / `FAILED` / `NOT_APPLICABLE_NO_EVIDENCE`. No provider call. |

**Local-write endpoint** (no provider call, writes fresh files under `reports/<id>/` and preserves earlier versions):

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/investigations/{id}/export?format=json\|csv\|zip\|pdf` | Regenerate and download export. `csv` is a ZIP of CSV tables; `zip` is the evidence bundle. 409 on failed integrity. |

**Collection-triggering endpoints** (explicit, guarded; only these can contact a live provider):

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/investigations` | Body `{username, limit?, target_url?, scope?, provider_id?, idempotency_key?}`. Returns 201 with `investigation`, `run`, `counts`, `capability_matrix`, `report_url`. Live starts are guarded by idempotency key + per-username cooldown + request cap + credit budget. |
| POST | `/api/v1/investigations/{id}/collect` | Body `{provider_id?, idempotency_key?, approved_credits?}`. Resumes a verified durable twscrape checkpoint (completed operations replay offline) when present, otherwise starts a bounded collection for the existing investigation; same live guards. Supply a fresh client-generated `idempotency_key` and reuse it to cancel. |
| POST | `/api/v1/collection/cancel` | Body `{idempotency_key}`. Requests cancellation of the active twscrape collection after the current bounded operation; returns `{cancel_requested}`. Retained evidence and a resumable checkpoint stay valid for a later `collect` with a new idempotency key. |

Errors: `404` unknown investigation/evidence, `409` live guard rejection
(`detail: {code, message}` with `duplicate_live_request`, `live_cooldown_active`,
`live_limits_rejected`, `credit_approval_required`, `provider_conflict`,
`run_in_progress`, `invalid_checkpoint`, `checkpoint_incompatible`,
`rate_limit_wait` or `checkpoint_budget_exhausted`) or failed-integrity
export/raw evidence, `422` validation/invalid parameters, `500` unexpected
export failure. No endpoint seeds
data; blocked investigations return honest empty reports and exports. The
default router registers the permission-gated `twscrape` adapter and the
blocked sentinel; `xfetch-api-v1` appears only when `XFETCH_API_KEY` is set and
is never auto-selected (an explicit `provider_id` plus `approved_credits` is
required). No endpoint refreshes the credit balance online.

Guard environment variables: `TARGETFORGE_MAX_REQUESTS` (default 20, 1..20),
`TARGETFORGE_CREDIT_BUDGET` (optional, cannot exact-cap item-priced requests),
`TARGETFORGE_LIVE_COOLDOWN_SECONDS` (default 5). See
[phase13.md](phase13.md).

### Earlier-phase notes

Phase-2 report fields include account `blue_verified`, `protected`,
`identity_verified`, `pinned_post_ids`, `bio_urls`; media `alt_text`; and
interaction/graph edge `observed_at` (nullable). CSV exports include the same
fields, and `/api/v1/capabilities` still lists only the default
`x-live-blocked` provider. The Scweet-compatible provider is never registered
by the API's default application factory.

Phase 3 accepts a handle or public profile URL in the username field and
cross-checks a separate target_url if present. Reports include coverage,
validation_context and separate published_at, retrieved_at, observed_at and
verified_at fields where applicable. ZIP export returns 409 on failed integrity.

## عقد جمع بيانات X في Phase 8

**LIVE X COLLECTION: BLOCKED**. الـregistry الافتراضي بيسجل `x-live-blocked` بس.
المسار الحالي موضّح في [ScweetCompatibleProvider](../targetforge_x/providers/scweet_provider.py)
و[XProvider.collect_username](../targetforge_x/providers/base.py).

| العملية | المدخل والنتيجة | المستهلك والـprovenance | Live |
|---|---|---|---|
| `fetch_profile(username)` | Handle بعد تطبيع الاسم أو Profile URL، بيرجع `RawResponse` فيه `data.user.result` أو صف Scweet واحد | `get_profile` بيطابق الـhandle ويرجع `ProfileFetch`. أول صفحة رقم 0. الـcollection بيقف لو الحساب protected أو الهوية مختلفة | مقفول |
| `fetch_posts(username, limit, cursor)` | نفس الـhandle، حد من 1 لـ100، وأول cursor قيمته `None`. بيرجع `(RawResponse, next_cursor)` لكل صفحة من `timeline` أو `timeline_v2` أو صفوف Scweet | `get_posts` ثم `normalize_page` بيرجعوا `PostsFetch`. الـcontinuation ليه أولوية على الـsource cursor. بيتسجل hash لكل cursor والـevidence لكل صفحة. التكرار ما يزودش العدد | مقفول |
| `fetch_post(post_id)` | اختياري، ID نصي بيرجع `RawResponse` فيه `data.tweetResult[]` أو صفوف Scweet | `get_post` بيختار الـID المطابق ويرجع `PostFetch` ومعاه الـraw. غياب الدالة أو الصف المطابق بيرجع `ProviderNotSupported`. مفيش pagination أو حفظ تلقائي في username workflow | مقفول |
| `fetch_interactions(post_id)` | مفيش دالة بالاسم ده. `get_supported_interactions(post_id)` بترجع أنواع بس لو الـcapability متاحة | `derive_interactions` بتشتغل محليًا على الـAccount والـPosts المدعومين بأدلة. مفيش request أو auth أو cursor منفصل. الـGraph بيراجع الـevidence في نفس الـinvestigation | اشتقاق محلي فقط |

### شروط النقل والتحقق

- المطلوب مصدر واحد موثّق ومسموح ومجاني لتشغيل `PROFILE` و`POSTS` وحفظ الأدلة وتحليلها وتصديرها. بعد التحقق المستقل، نقطة الربط هي `Application.build(extra_providers=...)`. الـadapter اسمه `scweet-compatible-adapter`. الـtransport مسؤول عن أي authentication مصرح بيه. مفيش credentials مدمجة. لازم `authorisation()` يحدد `permitted` و`verified` و`zero_cost` بقيمة `True` مع `basis` محدد، و`capability_names()` يعلن العمليات المتاحة فعليًا. الـflags وحدها ما تثبتش الإذن.
- لكل fetch احفظ وقت الجلب الحقيقي UTC، الـsource URL والـendpoint من غير أسرار، وHTTP status وcontent type لو متاحين. استخدم `original_bytes` للـbody الأصلي فقط. لو المتاح صفوف بحدود صفحة معروفة، استخدم `parsed_serialization` و`scweet-5.x-rows/utf-8-json` مع `raw` لكل صف. النتيجة تفضل partial. ممنوع تقسيم ناتج مجمّع لصفحات افتراضية.
- الـadapter بيصنّف 401/403 كمنع وصول، و404 كعنصر غير موجود، و408 كـtimeout، و429 كـrate limit، و5xx كعطل مصدر. البيانات التالفة بترجع `ProviderMalformedResponse`. الـtimeline بيقف عند الخطأ أو تكرار cursor أو 100 صفحة. الخطأ بعد الـprofile بيسيب النتيجة partial مع الردود المسموح بحفظها. فشل الـprofile قبل تكوين الـcollection مش بيتحفظ كصفحة.
- `CollectionService` بيربط كل صفحة بالـprovider والـrun والـevidence ID، وبيحسب SHA-256 للـcontent والـmetadata والـnormalized records. الـreport بيراجعهم تاني. الاكتمال محتاج على الأقل منشورين مختلفين في نفس التشغيل، وتطابق الكاتب الخارجي لكل منشور مع الـprofile بالـID أو الـhandle من غير تعارض. الـnested author ما يثبتش هوية الكاتب الخارجي. راجع `coverage.latest_target_authored_posts` و`coverage.latest_unconfirmed_author_posts` مع حالة سلامة الأدلة.
