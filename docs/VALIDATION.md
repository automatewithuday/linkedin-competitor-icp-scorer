# Qualification core: live sample validation

## 22 December 2026: treg data layer, paid run

The same public post as the free-tier check below, run again without `TREG_FREE` and with the tool's default caps (reactions $0.03 a call, comments $0.0015, profiles $0.0015, companies $0.002; 10 profile and 10 company lookups under $0.25 each). Owner-approved budget for the whole run: $1.

- `src.harvest --post ... --max-reactions 10 --max-comments 5`: the `treg.linkedin.post.reactions` call was refused three times (HTTP 502 `route_failed`, `charged_micro: 0` each time). The router tried justoneapi, which answered `code=300`; justoneapi's documentation marks the post-reactions capability deprecated. The $0.0015 fetchinio route is paused on treg. `X-Treg-Route-Prefer: harvestapi` was ignored because harvestapi is not in the routing plan. Each refusal is a `provider_requests` row with status `error` and `charged_usd` 0.
- `src.harvest --post ... --max-reactions 0 --max-comments 5`: one `treg.linkedin.post.comments` call, served by crawl4ai, 5 comment rows, 5 unique engagers, all with public `/in/` URLs. Charged $0.00135 (list price $0.00135, cap $0.0015).
- `run.py --skip-harvest` with default caps: all 5 profile lookups and both company lookups replayed from the morning's free-tier rows at $0, because the lookup identity is the URL and the saved answer was under 30 days old. No new paid profile or company call was made, so their paid price is still the catalog price, not a measured one.
- Export: 5 `all_leads.csv` rows, all `needs_review` (the example ICP is not calibrated), `qualified_leads.csv` header only.
- Ledger total for the paid slug: 1 completed treg call, $0.00135 charged; 3 refused calls, $0.

Two probes outside the tool, through the treg CLI, to learn whether reactions can be had at all:

- `harvestapi.linkedin.post.reactions` by post URL: HTTP 200, 50 reactions on page 1 of 65 (3,220 in total), $0.004. Rows are provider-native: `elements[].reactionType` plus `elements[].actor` with `id`, `name`, `linkedinUrl`, `position` and `pictureUrl`. Every `linkedinUrl` is the opaque `/in/ACoAA...` form, not a public handle.
- `treg.linkedin.user.profile` on one of those opaque URLs: HTTP 200, empty `output` (a miss), $0.00037. The opaque id cannot be resolved, as the profile stage already assumes.

Spent in total: $0.00572 of the $1 budget.

What this verifies and what it does not:

- Verified live, paid: the comment row mapping (`author`, `author_url`, `author_headline`, `text`) and the comments price.
- Still unverified: the reaction row mapping in `treg.engagement_items`. No routed reactions row has ever been returned, so the assumed keys (`author_url`, `reaction_type`) stay an assumption; the code comment says so. The harvestapi shape above is what a direct fallback would have to map (nested `actor`, `reactionType`), and it would yield opaque ids only.
- Decision left to the owner: whether to add harvestapi as a direct reactions fallback ($0.004 a page, names and headlines without resolvable profiles), or to keep comments as the only engagement source until treg has a working routed reactions provider.

## 22 December 2026: treg data layer, free tier

Collection moved from Apify to treg. Checked end to end on one public LinkedIn post with `TREG_FREE=1` and `TREG_MAX_COST=0.001` on every call, so nothing beyond the daily free allowance could be charged.

- `src.harvest --post ... --max-reactions 0 --max-comments 5`: one `treg.linkedin.post.comments:free` call, 5 comment rows, 5 unique engagers with public URLs and names.
- `run.py --skip-harvest --profile-max-lookups 5 --company-max-lookups 5`: five `treg.linkedin.user.profile:free` calls resolved all five people's current roles; two of the five current employers carried a company page URL and two `treg.linkedin.company.profile:free` calls enriched them (industry, headcount band, description). Three employers stayed unresolved: no URL, no name search.
- Ledger: 8 `provider_requests` rows with provider `treg`, each with its call id and `charged_usd`; total charged $0.0000, total reserved $0.008.
- Reactions were not collected: the only live reactions route (justoneapi, $0.0295 a call) costs more than the $0.01 free-call ceiling, so `treg.linkedin.post.reactions:free` returned `sponsored_over_cap` and a paid call was outside this check's budget.
- The example ICP was not calibrated, so all five rows exported as `needs_review` and the qualified-only CSV held only its header.

## 20 October 2026: Apify sample

Validated on 20 October 2026 with a fresh, bounded collection from one LinkedIn post. Customer targeting rules, lead identities, raw responses and credentials remain local and are excluded from this repository.

## Sample and results

- Collected 10 reactions with main-profile evidence; no comments.
- Linked nine employers through company LinkedIn identities and enriched each once. One employer remained unresolved.
- Reused four existing person records rather than creating new records for those repeat engagers.
- Used subagents in the agent session to assess companies first, then current buyer roles. No separate model API calls were made.
- Found five provisional company-and-person matches, three non-matches and two evidence holds under the proposed test rules.

The ICP was not human-calibrated. The official export therefore contained **seven `needs_review` rows and three `not_qualified` rows**, with **zero eligible leads**. The qualified-only CSV contained its header and no data rows. A separate local review file distinguished provisional matches from missing-evidence holds without approving outreach.

The first ten-company calibration batch was scored and saved for human review. No human approval was recorded; the approval streak remained zero. A second distinct batch and two consecutive human-approved rounds with zero corrections are still required before bulk qualification.

## Evidence and spending

Apify supplied records for all nine identified company pages. One record lacked an offering description. A single GetLeads lookup matched the person and company domain but also lacked that description, so the company assessment retained the evidence hold.

Observed charges were **$0.07645 on Apify** and **one GetLeads credit**. These are this sample's recorded charges, not a promised per-lead price. No email discovery, active signal research, activity checks, drafting or campaign delivery ran.

Complete provider responses and normalized observations were retained in the shared SQLite database. Export checks confirmed ten distinct person LinkedIn URLs, populated company/person/overall reasons, zero eligible rows and no foreign-key violations. Private CSVs preserve evidence references and assessment contexts.

This live sample exercises the workflow and calibration gate. It does not establish that the customer's ICP is calibrated or that a provisional match has buying intent.
