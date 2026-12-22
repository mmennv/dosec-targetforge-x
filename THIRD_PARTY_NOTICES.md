# Third-Party Notices

This project was created for DoSec TargetForge. It evaluated open-source
repositories and a graph library. Only the components listed under "Code
adapted or bundled" are included in this repository. The historical Phase 19
x-cli companion integration is described separately below (removed from
execution; receipt validation retained). Other repositories were reviewed for
specific design/field/error-handling gaps only; their collection transports
were not copied or used.

## Code adapted or bundled

### Scweet v5.9.0 — MIT (pure parsing/normalization only)

- Source: https://github.com/Altimis/Scweet
- Evaluated commit: `d9165e94cf85f895503aefbb0a3a437e9faba7fa` (2026-12-08)
- License: MIT, Copyright (c) 2020 Altimis Teams
- Files inspected in the reference checkout: `Scweet/models.py`,
  `Scweet/api_engine.py`, `Scweet/user_identity.py`, `Scweet/exceptions.py`,
  `Scweet/query.py`, `Scweet/outputs.py`, `Scweet/client.py`, `LICENSE.txt`.
- Adapted into this repository (Phase 2):
  - `targetforge_x/collection/identity.py` — adapted from
    `Scweet/user_identity.py`: `_HANDLE_PATTERN`, `_USER_ID_PATTERN`,
    `_PROFILE_HOSTS`, `_RESERVED_PATHS`, `_as_str`, `_parse_profile_url`
    (exposed as `parse_profile_url`) and the handle/URL validation behavior of
    `_parse_user_value` / `normalize_user_targets`. Modified: explicit
    `http`/`https` scheme check, structured rejection reasons, handle-only
    username extraction (`normalize_target_username`) and cross-checked
    canonical profile URL helper (`normalize_target_url`).
  - `tests/scweet_compat.py` — adapted intermediate record
    shapes from `Scweet/models.py` (`TweetUser`, `TweetMedia`, `TweetRecord`,
    `ProfileResult` shapes) and pure parsing helpers from
    `Scweet/api_engine.py`: `_extract_user_result`,
    `_extract_user_result_profile_fields`, `_map_user_result_to_profile_record`,
    `_opt_int`, `_first_present`-style helpers, `_tweet_result_to_record`,
    `_extract_tweets_and_cursor`, `_extract_profile_tweets_and_cursor`,
    `_iter_module_tweet_results`, `_extract_follow_user_results_from_entry`,
    `_extract_users_and_cursor_from_instructions`,
    `_extract_profile_timeline_instructions`,
    `_extract_reposters_instructions`, `_extract_search_timeline_instructions`,
    `_extract_tweet_lookup_results`, `_extract_user_batch_results` and
    `_extract_conversation_tweets_and_cursor`. Modified: Pydantic v2
    intermediate models (`ScweetUserRecord`, `ScweetTweetRecord`,
    `ScweetMediaItem`, page models), absent counts/booleans stay `None` instead
    of being coerced to `0`/`False`, a `missing_fields` list is produced,
    timestamps are parsed into UTC `datetime`, per-media `alt_text`/variants
    are preserved, dedupe is explicit and no transport/client class exists.
    These files were moved from `targetforge_x/providers/` into `tests/` as
    offline test support; production code never imports them.
  - `tests/scweet_adapter.py` — new TargetForge code that
    maps the adapted intermediate records to TargetForge Pydantic models and
    computes offline SHA-256 provenance. It is not copied from Scweet.
    Moved to `tests/` together with the parsers.
  - `tests/scweet_provider.py` — former TargetForge provider
    boundary that gated the adapter behind an injected transport attested
    `permitted=True`, `verified=True`, `zero_cost=True`. It was removed from
    the production provider package and kept in `tests/` for regression
    coverage; production code never registers it.
  - `targetforge_x/models/entities.py`, `targetforge_x/collection/normalizer.py`,
    `targetforge_x/storage/database.py`, `targetforge_x/graph/builder.py`,
    `targetforge_x/reporting/` and `dashboard/` — TargetForge additions for
    the new fields (`blue_verified`, `protected`, `identity_verified`,
    `pinned_post_ids`, `bio_urls`, media `alt_text`, interaction `observed_at`)
    and their evidence/graph/report presentation. Not copied from Scweet.
- Deliberately NOT adapted or invoked from Scweet: its HTTP/GraphQL client,
  cookie or account-session handling, account leasing/pools, proxies,
  transaction-id generation, manifest/queue/scheduler, retry/cooldown logic,
  database tables, CLI, or any network transport. Scweet's authenticated
  cookie/session scraping route is rejected and remains disabled. No Scweet
  network dependency was added to `requirements.txt` or `pyproject.toml`.

```text
MIT License

Copyright (c) 2020 Altimis Teams

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### x-tweet-fetcher — MIT

- Source: https://github.com/ythx-101/x-tweet-fetcher
- Evaluated commit: `e1a668d2ae2d19f8c628ad437b7a4223b3c24b94` (2026-11-12)
- License: MIT, Copyright (c) 2026 ythx-101
- Adopted in:
  - `targetforge_x/providers/base.py`: typed provider error hierarchy
    (`ProviderError`, `ProviderNotSupported`, `ProviderNotFound`,
    `ProviderRateLimited`, `ProviderUpstreamDown`, `ProviderUnavailable`,
    `AllProvidersFailed`) and the provider/router structure were adapted from
    `src/xtf/exceptions.py` and `src/xtf/router.py`.
  - `targetforge_x/providers/routing.py`: ordered provider routing with an
    explicit fall-through tuple and per-provider failure causes. TargetForge
    adds a mandatory `permitted` capability check so routing can never fall
    through to an unpermitted or paid transport.
- Why modified: the original project routes timeline/profile operations across
  third-party or browser backends (FxTwitter, Nitter, browser). Those
  transports are not permitted zero-cost X sources for this module, so they
  were removed and replaced by a capability-gated router and a blocked live
  provider. The error hierarchy was extended with `ProviderAccessBlocked` and
  `ProviderMalformedResponse`.

```text
MIT License

Copyright (c) 2026 ythx-101

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### vis-network 9.1.9 — MIT

- Source: https://unpkg.com/vis-network@9.1.9/standalone/umd/vis-network.min.js
- Project: https://github.com/visjs/vis-network
- License: MIT, Copyright (c) 2014-2017 Almende B.V.
- Bundled as `dashboard/static/vis-network.min.js` for the interactive graph
  (zoom, pan, search, filters, node/edge details and graph download).
- Full license text is in `dashboard/static/vis-network.LICENSE.txt`.

### Selective adaptations from Twikit (MIT)

[Twikit](https://github.com/d60/twikit/tree/c3b7220866f8582009fe2d1155b6fe92192a2711)
at c3b7220866f8582009fe2d1155b6fe92192a2711, Copyright (c) 2024 d60.

- In targetforge_x/providers/scweet_compat.py, the media fields follow
  twikit/media.py Media.source_status_id, Media.source_user_id,
  Video.duration_millis, Video.aspect_ratio and AnimatedGif.aspect_ratio.
  The adapted reads accept missing or invalid values and retain raw variants.
- The choice of full text and explicit Note entities follows twikit/tweet.py
  Tweet.full_text, Tweet.hashtags and Tweet.urls. TargetForge also handles
  legacy extended text and explicit mentions.
- User.__init__ (twikit/user.py), Tweet.quote and Tweet.retweeted_tweet,
  Result.next and Result.previous (twikit/utils.py) and twikit/errors.py
  were reviewed for field coverage and semantics. No client, traversal,
  authentication, transport, download or playlist code was imported.
  These pure mappings require neither Twikit nor its m3u8 and webvtt-py dependencies.

MIT License

Copyright (c) 2024 d60

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Reviewed for design and field coverage (no code copied)

### FxEmbed — MIT

- Source: https://github.com/FxEmbed/FxEmbed
- Evaluated commit: `739a6cec4461ae47c93c20aab8ce90a67b3fb034` (2026-12-16)
- License: MIT, Copyright (c) 2022-2026 dangered wolf and FxEmbed contributors
- Reviewed files: `src/types/types.d.ts` (`StatusResponse`,
  `ResponseInstructions`, `RenderProperties`, `TweetAPIResponse`,
  `StatusAPIResponse`, `APIUser`, `APITwitterStatus`, `ActivityStatus` field
  shapes) and the media schema imports from
  `@fxembed/atmosphere/types/api-schemas`. Also inspected the repository
  structure and rendering modules for post/media schema layout.
- Used only to compare post/media/profile shape coverage. Not adopted:
  FxTwitter/FixupX third-party API, relay or embed service.

### x-use — MIT

- Source: https://github.com/ihuzaifashoukat/x-use
- Evaluated commit: `d289244f4ff1f08dcdf71a1aecee72528140e35a` (2026-12-08)
- License: MIT, Copyright (c) 2025-2026 Huzaifa Shoukat
- Reviewed files: `src/xuse/models.py` (`AccountCookie`, `ActionConfig`,
  `AccountConfig`, `TweetContent`, `MediaItem`, `ScrapedTweet`,
  `GlobalSettings`, including `source_url`/`alt_text`/`user_is_verified`),
  `src/xuse/mcp/workflow_tools.py` (`register_workflow_tools`, pagination and
  `source: "browser_dom"` structure) and account/thread/composite MCP tool
  modules for research-workflow organization.
- Used only for structured-output/evidence-field review. Not adopted:
  cookie-authenticated browser automation, MCP server or posting/DM
  capabilities.

### twitter-scraper-selenium — MIT

- Source: https://github.com/shaikhsajid1111/twitter-scraper-selenium
- Evaluated commit: `62580cfb0359db4f6000e35afc796140a9445950` (2026-08-17)
- License: MIT, Copyright (c) 2022 Sajid Shaikh
- Reviewed files: `twitter_scraper_selenium/scraping_utilities.py`
  (`Scraping_utilities`), `profile.py` (`Profile`, `json_to_csv`,
  `scrape_profile`), `profile_details.py` (`Profile_detail`,
  `get_profile_details`) and `keyword.py` (`Keyword`, `json_to_csv`,
  `scrape_keyword`) for profile/tweet field and CSV export layout.
- Used only as a field-checklist reference. Not adopted: Selenium browser
  scraping transport.

## Python dependencies

Installed via `requirements.txt` and used as libraries rather than copied into
the repository: Pydantic, FastAPI, Uvicorn, Streamlit, pandas, NetworkX,
ReportLab, HTTPX and pytest. Refer to their distributions for license texts.

## Phase 3 changes

Further local changes to the previously attributed Scweet adaptations cover
URL validation, nullable source flags, author IDs, timeline discrimination,
cursor handling and typed errors. The x-tweet-fetcher-inspired router now
requires documented permission (zero-cost, except explicit xfetch selection)
and stops on rate limits.
No new upstream implementation or transport was copied.

## Historical external program · x-cli (AGPL-3.0-only) — execution removed

- [x-cli v0.5.0](https://github.com/tamnd/x-cli/tree/ff9aa9e77c415b724c115a0ee8f7a978784c9b68)
  © 2026 Duc-Tam Nguyen. Derived from Nitter © 2019–2024 zedeus and Nitter contributors.
  See the upstream [NOTICE](https://github.com/tamnd/x-cli/blob/v0.5.0/NOTICE)
  and [license](https://github.com/tamnd/x-cli/blob/v0.5.0/LICENSE).
- TargetForge never bundled the upstream implementation or binary. The
  previously shipped transport-restriction guard (`scripts/xcli/guard.go`,
  AGPL-3.0-only) and its build/transport scripts were **removed**; the
  application no longer executes any companion subprocess.
- Retained (pure local code, no upstream copy): historical receipt
  validation for previously imported x-cli v0.5.0 rows
  (`targetforge_x/imports/companion.py`, `schema.py`, `store.py`), which only
  validates the recorded scope, checksums and completeness of already-saved
  files. No x-cli binary can be invoked through TargetForge.

Phase 19.1 (December 18, 2026) applied the reviewed external profile parser and
its tests only in the separate x-cli build; that build path was subsequently
removed along with the companion. See docs/phase19.1.md.

## Optional dependency · twscrape (MIT)

- [twscrape 0.21.1](https://github.com/vladkens/twscrape) © Vladislav Pronskiy,
  MIT licensed. Used only as an installable dependency in the isolated
  `.venv-twscrape` environment. No twscrape source is copied into TargetForge.
  Live capabilities are permission-gated and disabled until an independently
  authorized access method is approved. See docs/phase20-twscrape.md.
