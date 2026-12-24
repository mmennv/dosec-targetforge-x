# Stored membership field inventory

Offline inspection of one original pilot aggregate and its verified private index. This inventory contains schema and counts only. It grants no access. For review and verification see [Offline data explorer](offline-data-explorer.md).

The three lists have 10 parsed rows each. Direct timeline entries give 50 followers, 50 following and 13 verified followers. The 113 observations correspond to 108 distinct decimal account IDs. They are partial lists. Of these observations, 7, 2 and 0 respectively are protected. Passing the privacy check cannot establish inspection rights.

## Read projection

- Use the first eligible observation of each ID within its direction, ordered by page, instruction and entry. Recheck source, section evidence and private index before releasing an indexed view. Conflicting protection and missing privacy in raw observations exclude the account across directions. A conflicting parsed identity, protected or unknown parsed privacy, or a placeholder also excludes that ID from profile details.
- Return decimal `rest_id` as strings in both `id` and `id_str`. The opaque raw `id` has different semantics and stays private. Join parsed fields within a direction by exact account ID and matching handle. Only a retained matching profile link can supply `url`. Missing links remain null. No profile link is constructed from a handle or a website.
- Use `core` for username, display name and creation time, `profile_bio` for biography, and `location` for location. Preserve the independent privacy, verification and blue flags, account metrics, image and banner URL, language, image shape, verification type, translator type, professional type, category metadata and pinned post IDs when available. Long IDs stay strings. Unknown flags stay null. Text with detected contacts, handles, secrets or links is suppressed. This conservative filter may omit valid text and cannot establish data-use rights.
- Expanded rows carry dataset, raw JSON pointer, aggregate and section evidence IDs, collection timestamp and a matched parsed pointer when present. These refer to the retained file. Filtered JSON is a projection. The original bytes stay unchanged.
- Withhold viewer-specific state, payments, opaque and unrelated IDs, linked third-party profiles, affiliation badges, embedded links, untrusted media, internal flags and unrecognized fields. A raw membership section gives page coverage only. Account images require an explicit preview choice and an eligible retained CDN URL. Offline checks never load images.
- Counts below are records containing the indicated non-null terminal path, counted once per record. Empty containers have their own path. Array items use `[]`. A row containing only null values therefore has a count of zero. Types describe the original JSON.

## Parsed records

| Path | Observed types | Followers | Following | Verified followers |
| --- | --- | ---: | ---: | ---: |
| `_type` | string | 10 | 10 | 10 |
| `blue` | boolean | 10 | 10 | 10 |
| `blueType` | null/string | 0 | 2 | 0 |
| `created` | string | 10 | 10 | 10 |
| `descriptionLinks` | array | 8 | 4 | 5 |
| `descriptionLinks[].tcourl` | string | 2 | 6 | 5 |
| `descriptionLinks[].text` | string | 2 | 6 | 5 |
| `descriptionLinks[].url` | string | 2 | 6 | 5 |
| `displayname` | string | 10 | 10 | 10 |
| `favouritesCount` | integer | 10 | 10 | 10 |
| `followersCount` | integer | 10 | 10 | 10 |
| `friendsCount` | integer | 10 | 10 | 10 |
| `id` | integer | 10 | 10 | 10 |
| `id_str` | string | 10 | 10 | 10 |
| `listedCount` | null | 0 | 0 | 0 |
| `location` | string | 10 | 10 | 10 |
| `mediaCount` | integer | 10 | 10 | 10 |
| `pinnedIds` | array | 9 | 4 | 4 |
| `pinnedIds[]` | integer | 1 | 6 | 6 |
| `placeholder_author` | boolean | 10 | 10 | 10 |
| `profileBannerUrl` | string | 10 | 10 | 10 |
| `profileImageUrl` | string | 10 | 10 | 10 |
| `protected` | boolean | 10 | 10 | 10 |
| `rawDescription` | string | 10 | 10 | 10 |
| `raw_extra.professional.category` | array | 0 | 1 | 0 |
| `raw_extra.professional.category[].icon_name` | string | 1 | 3 | 4 |
| `raw_extra.professional.category[].id` | integer | 1 | 3 | 4 |
| `raw_extra.professional.category[].name` | string | 1 | 3 | 4 |
| `raw_extra.professional.professional_type` | string | 1 | 4 | 4 |
| `raw_extra.professional.rest_id` | string | 1 | 4 | 4 |
| `raw_extra.profile_description_language` | string | 6 | 9 | 6 |
| `raw_extra.profile_image_shape` | string | 10 | 10 | 10 |
| `raw_extra.tipjar_settings.bitcoin_handle` | string | 0 | 0 | 1 |
| `raw_extra.tipjar_settings.is_enabled` | boolean | 0 | 1 | 2 |
| `raw_extra.website.url` | string | 10 | 10 | 10 |
| `statusesCount` | integer | 10 | 10 | 10 |
| `url` | string | 10 | 10 | 10 |
| `username` | string | 10 | 10 | 10 |
| `verified` | boolean | 10 | 10 | 10 |

## Raw timeline users

| Path | Observed types | Followers | Following | Verified followers |
| --- | --- | ---: | ---: | ---: |
| `__typename` | string | 50 | 50 | 13 |
| `action_counts.favorites_count` | integer | 50 | 50 | 13 |
| `affiliates_highlighted_label` | object | 50 | 49 | 13 |
| `affiliates_highlighted_label.label.badge.url` | string | 0 | 1 | 0 |
| `affiliates_highlighted_label.label.description` | string | 0 | 1 | 0 |
| `affiliates_highlighted_label.label.url.url` | string | 0 | 1 | 0 |
| `affiliates_highlighted_label.label.url.urlType` | string | 0 | 1 | 0 |
| `affiliates_highlighted_label.label.userLabelDisplayType` | string | 0 | 1 | 0 |
| `affiliates_highlighted_label.label.userLabelType` | string | 0 | 1 | 0 |
| `avatar.image_url` | string | 50 | 50 | 13 |
| `banner.image_url` | string | 50 | 50 | 13 |
| `core.created_at` | string | 50 | 50 | 13 |
| `core.name` | string | 50 | 50 | 13 |
| `core.screen_name` | string | 50 | 50 | 13 |
| `follow_request_sent` | boolean | 50 | 50 | 13 |
| `has_graduated_access` | boolean | 50 | 50 | 13 |
| `id` | string | 50 | 50 | 13 |
| `is_blue_verified` | boolean | 50 | 50 | 13 |
| `location.location` | string | 50 | 50 | 13 |
| `media_permissions.can_media_tag` | boolean | 50 | 50 | 13 |
| `notifications_settings.notifications_enabled` | boolean | 50 | 50 | 13 |
| `pinned_items` | object | 39 | 29 | 4 |
| `pinned_items.tweet_ids_str[]` | string | 11 | 21 | 9 |
| `possibly_sensitive` | boolean | 50 | 50 | 13 |
| `privacy.protected` | boolean | 50 | 50 | 13 |
| `professional.category` | array | 1 | 5 | 0 |
| `professional.category[].icon_name` | string | 5 | 7 | 5 |
| `professional.category[].id` | integer | 5 | 7 | 5 |
| `professional.category[].name` | string | 5 | 7 | 5 |
| `professional.professional_type` | string | 6 | 12 | 5 |
| `professional.rest_id` | string | 6 | 12 | 5 |
| `profile_bio.description` | string | 50 | 50 | 13 |
| `profile_bio.entities.description` | object | 49 | 45 | 10 |
| `profile_bio.entities.description.urls[].display_url` | string | 1 | 5 | 3 |
| `profile_bio.entities.description.urls[].expanded_url` | string | 1 | 5 | 3 |
| `profile_bio.entities.description.urls[].indices[]` | integer | 1 | 5 | 3 |
| `profile_bio.entities.description.urls[].url` | string | 1 | 5 | 3 |
| `profile_bio.entities.url.urls[].display_url` | string | 8 | 17 | 6 |
| `profile_bio.entities.url.urls[].expanded_url` | string | 8 | 17 | 6 |
| `profile_bio.entities.url.urls[].indices[]` | integer | 8 | 17 | 6 |
| `profile_bio.entities.url.urls[].url` | string | 8 | 17 | 6 |
| `profile_description_language` | string | 21 | 35 | 7 |
| `profile_image_shape` | string | 50 | 50 | 13 |
| `profile_metadata.profile_interstitial_type` | string | 50 | 50 | 13 |
| `profile_translation.translator_type` | string | 50 | 50 | 13 |
| `relationship_counts.followers` | integer | 50 | 50 | 13 |
| `relationship_counts.following` | integer | 50 | 50 | 13 |
| `relationship_perspectives.blocked_by` | boolean | 50 | 50 | 13 |
| `relationship_perspectives.blocking` | boolean | 50 | 50 | 13 |
| `relationship_perspectives.followed_by` | boolean | 50 | 50 | 13 |
| `relationship_perspectives.following` | boolean | 50 | 50 | 13 |
| `relationship_perspectives.live_following` | boolean | 50 | 50 | 13 |
| `relationship_perspectives.muting` | boolean | 50 | 50 | 13 |
| `rest_id` | string | 50 | 50 | 13 |
| `super_follow_eligible` | boolean | 50 | 50 | 13 |
| `super_followed_by` | boolean | 50 | 50 | 13 |
| `super_following` | boolean | 50 | 50 | 13 |
| `tipjar_settings` | object | 47 | 46 | 11 |
| `tipjar_settings.bitcoin_handle` | string | 0 | 0 | 1 |
| `tipjar_settings.ethereum_handle` | string | 0 | 1 | 0 |
| `tipjar_settings.is_enabled` | boolean | 3 | 4 | 2 |
| `tweet_counts.media_tweets` | integer | 50 | 50 | 13 |
| `tweet_counts.tweets` | integer | 50 | 50 | 13 |
| `verification.verified` | boolean | 50 | 50 | 13 |
| `verification.verified_type` | string | 0 | 4 | 0 |
| `website.url` | string | 50 | 50 | 13 |
