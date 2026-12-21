# TargetForge Frontend — Design Specification (from reference screenshots)

Source: 12 restored reference screenshots (`~/Desktop/untitled folder/`, all
2880×1800 Retina PNGs, OCR + pixel analysis performed 2026-12-21).

**Important context:** the reference is the video demo of a *Facebook* OSINT
tool ("DoSec TargetForge Demo", YouTube `EHdTOJtm5UQ`, runtime 3:34). This
specification maps its *visual language* onto TargetForge-X (X OSINT). All
data stays our real stored data — the reference's Facebook-specific modules
(scrape pipeline, cookie session, face clustering, world-map country
distribution) are **not** replicated as fake features; only their visual
patterns (layout, cards, charts, graph, chips) are translated.

Every item below is marked **OBSERVED** (measured in the pixels/OCR) or
**ASSUMED** (inferred; flagged for your confirmation).

---

## 1. Overall layout & visual hierarchy — OBSERVED

- Full-bleed **dark theme**. Canvas base: `#191514` (warm near-black charcoal);
  deepest surfaces `#060404`/`#030202`; panel surfaces `#1b1918`/`#1a1715`.
- Three-zone skeleton on results screens:
  1. **Left rail (~13% width, x≈100–460 @2880):** brand lockup top, then a
     vertical section list ("PIPELINE PHASES": Cookie Check → Data Gathering →
     Database Import → AI Analysis → Intelligence Building → Report
     Generation) with active step highlighted as a filled brick chip
     (`#311916`) and idle steps flat on the canvas.
  2. **Main content column (~x≈600–2000):** section cards with headers
     prefixed by a bullet "•" (e.g. "• NETWORK GRAPH • THREAT ACTOR
     INTELLIGENCE", "• COUNTRY DISTRIBUTION • WORLD MAP"), metric cards row,
     charts, lists, graph.
  3. **Right rail (~24% width, x≈2190–2880):** "LIVE INTELLIGENCE /
     COLLECTED DATA" panel: big count tiles (POSTS 15, INTERACTORS 15, FACES
     31), then stacked mini-lists (TOP COUNTRIES, TOP INTERACTORS, STANCE
     DISTRIBUTION legend), filter chips (ALL / PHOTO / TEXT / REEL).
- Top bar (right side): action buttons "← Back", "Generate report",
  "Download PDF" (OBSERVED on results screens); brand text top-left
  "DoSec TargetForge Demo" in white (OBSERVED).

## 2. Sidebar & top navigation — OBSERVED

- Sidebar is a full-height dark rail, same canvas color as the app
  (no separate sidebar tint), separated only by content position.
- Brand lockup: stacked wordmark ("DO", "SEC", "TargetForge" on three lines),
  uppercase, bold.
- Sidebar section label style: muted warm gray (`#c0bfbd`-family) small text;
  vertical list items with generous spacing (~90–160px apart).
- Active pipeline step: brick-red filled rounded chip, text in matching
  brick tone; there is a small "✓ Check" status row under the active step
  (OBSERVED, shot03).
- Progress screens show a large circular/radial percentage ("5% COMPLETE",
  "20% COMPLETE", "PHASE 1 OF 5") and a status line ("GATHERING: DISCOVERED 0
  POSTS…"), plus a "Terminate Investigation" danger button (`#441d19`) with a
  reassurance line ("All data collected so far will be preserved").
- Investigation top bar (shot02): right-aligned items "FB Session",
  "Dashboard" — a minimal top nav.

## 3. Color palette — OBSERVED (measured values)

| Role | Hex | Source |
| --- | --- | --- |
| Canvas / base background | `#191514` | dominant pixel |
| Deep black surface | `#060404` / `#030202` | top strip, deep panels |
| Card / panel surface | `#1b1918` | metric cards, inputs |
| Primary button (Start / Generate) | `#311916` → `#3c201e` | button fill |
| Danger button (Terminate) | `#441d19` | button fill |
| Running badge | `#3b1f1d` | badge fill |
| Secondary button (Back/Download/Add) | `#292726` → `#302828` | button fill |
| Selected option (RECOMMENDED) | `#253459` navy + text `#a9c2ec` | scan depth |
| Active tab chip (ALL) | `#e67771` coral + text `#f6d4d1` | filter chips |
| Graph primary node | `#dc544d` coral-red | saturated scan shot08 |
| Graph secondary node | `#e77773` light coral | saturated scan shot08 |
| Graph tertiary node | `#8b5b3e` tan-brown | saturated scan shot08 |
| Headings / big numbers | `#f2f1ef` / `#f3f4f2` | glyph scan |
| Section labels / body | `#c0bfbd`–`#c8c4c3` | glyph scan |
| Muted caption (photo cards) | `#301515` warm red-brown | glyph scan |
| Button label text | `#e8dbd8` warm off-white | glyph scan |

- Accent language: **brick-red primary + coral highlight + navy for selected
  states**. No blue-as-brand, no pure black UI. (OBSERVED)

## 4. Typography — OBSERVED + ASSUMED

- OBSERVED: near-white bold headings; light-gray secondary labels; uppercase
  small labels (e.g. "SCAN DEPTH", "PIPELINE PHASES", "INVESTIGATION IN
  PROGRESS"); big count numerals (~54px in frame) in near-white; monospace-ish
  small IDs not present in reference.
- ASSUMED (not measurable from pixels): the exact font family. The video UI
  uses a clean geometric grotesque. **Assumption: Inter** (system fallback:
  SF Pro). Weights: 600–700 headings, 400 body, 500 labels.

## 5. Cards, tables, spacing, borders — OBSERVED + ASSUMED

- OBSERVED: cards are flat dark panels (`#1b1918`) with **no visible border**;
  separation comes from surface tone against the `#191514` canvas; section
  headers sit directly above cards with a leading "•" bullet; metric tiles
  show a small muted label above a large near-white number with a muted
  sub-caption ("Across all post types", "8 photo • 3 text • 4 reel").
- OBSERVED: lists use index chips ("#1", "#2" … or "01", "02" …), score chips
  ("+0.820 · 6 cmts"), right-aligned small numbers; filter chip rows sit at
  the top-right of list panels; stance legend items "• Supporter 53%",
  "• Neutral 33%", "• Critical 13%" with muted text.
- OBSERVED: charts are minimal dark charts: y-axis ticks 0.1–1.0 with grid
  lines; bar/line colors muted; no chart chrome.
- ASSUMED: corner radius ≈ 8–10px (video compression prevents exact measure);
  spacing scale ≈ 4px base (padding 12–16px in cards); dividers, when present,
  are subtle `#201c1b` tones rather than bright lines.

## 6. Investigation/search interface — OBSERVED (mapped to X)

- Reference form (shot02): section "Profile Investigation", a URL input with
  placeholder `https://www.facebook.com/username`, "+ Add to Queue" secondary
  button, "SCAN DEPTH" segmented options (Light 4 / Medium / RECOMMENDED 10 /
  Deep 20 with per-tier counts), "Modules:" list, "Configure", and a primary
  "Start Investigation" button plus an investigation queue list ("ation queue
  0 1 8", "Clear").
- **Mapping to TargetForge-X (honest):** the URL input becomes our X handle
  input (`@handle` or `https://x.com/…`); "SCAN DEPTH" maps to **Maximum
  posts** (1–100) shown as selectable chips; "Modules:" maps to our real
  provider capability list; "+ Add to Queue" is NOT replicated (no background
  queues — violates explicit-approval guarantees); "Start Investigation" maps
  to the existing explicit-confirmation live start; the pipeline phases map
  to our real workflow (Scope stored → Collection → Evidence integrity →
  Analysis → Graph → Findings → Reports).

## 7. Dashboard / profile / results screens — OBSERVED (mapped)

- Results header: "• TARGET SUBJECT • CASE #0015" — maps to our
  "TARGET SUBJECT · <investigation_id>" chip.
- Metric tile row: TOTAL INTERACTIONS 21 · TOTAL POSTS 15 (with composition
  sub-caption) · FACE CLUSTERS 31 · UNIQUE INTERACTORS 15 — maps to our real
  counts (accounts / posts / interactions / evidence) with real sub-captions
  (classification mix, evidence status).
- Charts (OBSERVED patterns): activity line chart with y 0.1–1.0 scale,
  "COMMENT GROWTH / POST ACTIVITY" — maps to our UTC publication-activity
  chart; stance distribution legend (Supporter/Neutral/Critical percentages)
  is **not** replicated as sentiment — our equivalent is the classification
  mix (original/repost/quote/reply) as a percentage legend.
- Lists: COMMENTORS (ranked, "15/15 mapped", "AUTO-DETECT ALL" chip),
  "TOP 10 MOST FREQUENT", "INTERACTOR REGISTRY" — map to our Posts Explorer
  list, mentions table, and findings; the ranking chips (#1/#2) and score
  chips become classification chips and evidence status.
- World map ("COUNTRY DISTRIBUTION", "7 REGIONS MAPPED") is **not**
  replicated — we have no country data and will not fabricate any. (Explicit
  exclusion.)

## 8. Graph visualization — OBSERVED

- Full-width "• NETWORK GRAPH • THREAT ACTOR INTELLIGENCE" section with
  controls top-right: "DRAG NODES • CLICK FOR DETAIL" hint and "⛶ FULLSCREEN".
- Node colors (measured): coral `#dc544d` (primary), light coral `#e77773`,
  tan `#8b5b3e`; a node-size/color legend on the right: "7+ INTRAX - APEX",
  "5-6 · HIGH", "2-4 · MED", "1 · LOW", plus "CRITICAL VOICE" marker.
- Second view: "CO-COMMENTOR FORCE GRAPH" and "CO-COMMENTOR MATRIX • CLICK
  CELL FOR SHARED POSTS" (matrix heatmap below the graph).
- Interactions: drag nodes, click for detail, fullscreen toggle (OBSERVED as
  UI text).
- **Mapping (honest):** our Cytoscape graph keeps its evidence semantics —
  collected nodes solid, placeholder nodes dashed; node color encodes
  **type** (account/post/organization/…) using the reference's warm palette
  (#dc544d, #e77773, #8b5b3e + one more), edge colors keep relationship
  types; the legend adapts to our real node/edge kinds; "CLICK FOR DETAIL"
  opens our evidence/details panel; FULLSCREEN already exists in spirit
  (Export JSON/PNG stays). No fake "apex/high/low" threat scoring is added —
  the legend reflects only real graph properties (collected vs placeholder,
  degree is already displayed in stats).

## 9. Media galleries / extra modules — OBSERVED

- Photo gallery grid with per-item caption chip (title + date, warm red-brown
  caption text `#301515`) and "8 PHOTOS • AI ANALYZED" badge; reel index list
  (#01–#04 with URL + interaction count); face-cluster grid (person_N cards,
  "1 appearance" captions).
- **Mapping:** our media metadata (post media objects) can use the gallery
  grid pattern with real media URLs/types; the "person/face" modules are
  Facebook-specific and are **not** replicated (we collect no facial data).

## 10. Motion & interactions — OBSERVED + ASSUMED

- OBSERVED: progress screens with percentage + phase stepper; "RUNNING" badge;
  chips toggling (active coral); status text updates ("GATHERING: DISCOVERED 0
  POSTS…").
- ASSUMED: subtle transitions on hover/selection (the video shows animated
  UI, but per-frame analysis can't measure easing); keep transitions short
  (120–180ms) and non-blocking.

## 11. Explicitly NOT replicated (honesty constraints)

1. Facebook-specific collection modules (cookie check, scraping pipeline,
   face clustering, country distribution map) — no fake features/data.
2. "Add to Queue" background jobs — conflicts with explicit-approval guards.
3. Threat-actor "apex/high/low" scoring and sentiment stance percentages —
   our classifications stay honest (post kinds, finding classifications).
4. Any data not present in our stored investigations.

## 12. Implementation plan (after your approval)

1. Replace the neutral token set in `frontend/src/styles.css` with the
   measured palette above (CSS variables + Tailwind v4 `@theme` mapping).
2. Restyle Layout: full-height dark rail, stacked brand lockup, three-zone
   grid, top-right action buttons per screen.
3. Restyle shared components (Card → flat dark panel with "•" section
   headers, MetricCard → label-over-number tiles, StatusPill → brick/navy/
   coral chip set, tables → dark lists with index chips).
4. Rework each page shell to the observed zone structure (Dashboard, New
   Investigation with depth chips + capability modules, Details with pipeline
   stepper, Profile, Posts with filter chips, Conversations, Network
   Intelligence with legend + fullscreen graph, Evidence, Reports with
   Back/Generate/Download bar).
5. Graph styling: warm node palette by type, dashed placeholders, edge colors
   by relationship, legend panel, fullscreen toggle, selection details panel.
6. Typography pass: Inter, 600–700 headings, muted `#c0bfbd` labels.
7. Verify: `npm run build`, browser QA on all screens with real data,
   backend untouched (no FastAPI/data/logic changes), 475 tests stay green.

All backend functionality, FastAPI connections, evidence verification and
authorization safeguards remain unchanged — this is frontend-only.
