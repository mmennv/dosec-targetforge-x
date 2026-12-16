# Phase 6 — Scweet and Twikit gap matrix

The baseline is TargetForge `4549f1b`. All comparisons concern source representations and local processing. They imply no access rights. The references are [Scweet's engine](https://github.com/Altimis/Scweet/blob/d9165e94cf85f895503aefbb0a3a437e9faba7fa/Scweet/api_engine.py), [Scweet models](https://github.com/Altimis/Scweet/blob/d9165e94cf85f895503aefbb0a3a437e9faba7fa/Scweet/models.py), and Twikit's [User](https://github.com/d60/twikit/blob/c3b7220866f8582009fe2d1155b6fe92192a2711/twikit/user.py), [Tweet](https://github.com/d60/twikit/blob/c3b7220866f8582009fe2d1155b6fe92192a2711/twikit/tweet.py), [media](https://github.com/d60/twikit/blob/c3b7220866f8582009fe2d1155b6fe92192a2711/twikit/media.py), [Result](https://github.com/d60/twikit/blob/c3b7220866f8582009fe2d1155b6fe92192a2711/twikit/utils.py) and [errors](https://github.com/d60/twikit/blob/c3b7220866f8582009fe2d1155b6fe92192a2711/twikit/errors.py).

| Area | Baseline | Scweet | Twikit advantage | Value and targeted change |
|---|---|---|---|---|
| Account identity | Partial, opaque id can win | REST and legacy fields | None for modern core | High. Prioritize public REST and legacy numeric IDs, keep names separate |
| Profile metadata | Bio URL strings only | Description links | User keeps URL rows | High. Preserve structured bio and website links, explicit mentions and hashtags |
| Public statistics | Six counters | Six counters | More follower counters | Medium. Retain optional normal and fast counts separately without summing |
| Text | Full and short text, whitespace loss | Legacy full text | No extended fallback | High. Select extended_tweet.full_text before preview, retain source field and whitespace |
| Nested content | Wrapper support, child identities dropped | Child records, one level | Separate Tweet objects | High. Carry typed direct references and dates through storage |
| Note Tweets | Note text, mixed preview entities | Note text | Tweet.full_text, hashtags, urls select Note entity set | High. Use a present entity set as one authoritative source |
| Mentions and hashtags | Post entities only | Post names | Note-aware hashtags | High. Reuse explicit entity parser for bios and posts. No text matching |
| URLs | Prefers short website, includes preview links | Entity URLs | Separate description and URL rows | High. Keep original and expanded URLs, exclude attachment links from outbound links |
| Replies | Parent ID | Parent ID and screen name | No | Medium. Keep explicit parent author ID and handle alongside parent ID |
| Quotes | ID only in normalized post | Nested quote | Tweet.quote retains separate object | High. Retain quote author and time without a second collected post |
| Reposts | ID only in normalized post | Nested repost | Tweet.retweeted_tweet retains separate object | High. Separate outer author and original author |
| Conversations | Thread ID and focal filtering | Thread instructions | No for this scope | Keep explicit IDs. No membership or reply inference |
| Public media | Type, alt, size, variants | Image and video links | Media.source_status_id and source_user_id | High. Preserve attribution fields separately from uploader |
| Video | Highest MP4, poster fallback | MP4 selection | Video.duration_millis, aspect_ratio and streams | High. Keep duration, ratio and variants. A poster is not playable |
| Pagination | Bounded pages, stable dedup | Incremental pages, dedup | Result does not retain bytes | Keep current response model and limits |
| Cursors | Tracks hashes, generic fallback | Bottom and fallback | Distinguishes next and previous | High. Ignore backwards cursors and flag invalid forward continuations |
| Partial results | Page errors, dropped valid data for mixed errors | Engine failures and empty-page limits | No | High. Retain usable timeline rows with terminal source errors. Do not continue |
| Errors | 401/403/404/429/5xx | Typed engine errors | RequestTimeout for 408 | Medium. Distinguish source timeouts without retries |
| Missing fields | Nullable counts, some coercion | Some zero/false defaults | Some mandatory keys | High. Reject invalid metric values. Preserve unknown flags and explicit zero |
| Raw provenance | Per-response hashes, parsed labels and trace | Parsed rows, raw nodes | No wire guarantee | Keep captured bytes and parser provenance. Bind new fields and graph references to parent evidence |

The implementation uses the existing Scweet adapter and provider gates. Only the field selection logic from Twikit is adapted. See [third-party attribution](../THIRD_PARTY_NOTICES.md).
