# LinkedIn Competitor ICP Scorer

Full walkthrough: [martechs.io/playbooks/linkedin-competitor-icp-scorer](https://martechs.io/playbooks/linkedin-competitor-icp-scorer?utm_source=github&utm_medium=referral&utm_campaign=readme&utm_content=linkedin-competitor-icp-scorer)

**Turn a competitor's LinkedIn post engagers into a list qualified against your buyers.**

Define your ICP through a guided conversation. The workflow saves the source data, checks each company first, then checks whether the person is the right buyer at that company. Every decision includes a reason.

```text
Guided ICP interview: one question at a time
                     |
Review 10 companies, refine, review the next 10
          Two approved rounds lock the rules
                     |
Competitor post or personal profile → collect engagers
                     |
        Save complete evidence in SQLite
                     |
 Resolve current employers → enrich each company once
                     |
       Company fit → person fit at that company
                     |
       Qualified / not qualified / needs review
                     |
        All leads CSV + qualified-only CSV
```

## Get started

You need Python 3.11+, [uv](https://docs.astral.sh/uv/), Claude Code and a [treg](https://treg.to) account: either `treg login` once with the CLI, or a `TREG_API_KEY` in `.env`. treg serves the LinkedIn data (post comments and reactions, profiles, company pages) through routed endpoints, so you hold no scraper keys. GetLeads is optional for missing company evidence. Scoring happens in your agent session; no separate model API key is needed.

```bash
git clone https://github.com/automatewithuday/linkedin-competitor-icp-scorer.git
cd linkedin-competitor-icp-scorer
uv sync
cp .env.example .env     # then add TREG_API_KEY, or skip it after `treg login`
claude
```

Inside Claude Code:

1. `/setup`: check keys locally and answer the ICP questions. Confirm which criteria are mandatory, preferred or excluded. Resume whenever needed.
2. `/icp-prompt-builder`: test your rules on batches of 10 companies. Two consecutive human-approved rounds lock an ICP. A correction resets the streak.
3. `/first-run`: provide a competitor post or personal profile. Review the summary and CSVs.

Company pages are enrichment inputs, not engagement-harvest targets. A post link collects only that post.

## What you get

- **Company and person decisions separately**, with the evidence and missing facts that explain each one.
- **`all_leads.csv`** with every engager, including rejected and review-held people.
- **`qualified_leads.csv`** with current, fully qualified and unsuppressed people only.
- **Reusable SQLite evidence.** Repeat engagers and colleagues share saved company enrichment. Changing an ICP requires reassessment, not a fresh scrape.

One installation supports one business with multiple named ICPs. Direct buyers and agency partners can have different criteria. Missing preferred data does not block qualification; missing mandatory evidence does.

Signal definitions are tailored during onboarding. Any existing dated evidence is saved; signals influence priority by default. Active hiring/funding research is a later module.

The tool ends at the CSVs. Email discovery, activity checks, drafting and campaign imports are not part of it; take `qualified_leads.csv` into whatever outreach tool you use, and record what you sent with `src/ledger.py mark` so nobody is contacted twice.

## Costs

Every provider call goes through treg with an `X-Treg-Route-Max-Cost` cap, is logged in SQLite with its real charge, and replays at $0 when the same call is made again. Catalog prices on 22 December 2026, per call:

| Endpoint | Used for | List price |
|---|---|---|
| `treg.linkedin.post.comments` | commenters on a post | $0.00135 to $0.0295 |
| `treg.linkedin.post.reactions` | reactors on a post | $0.0295 listed, but no working route on 22 December 2026 (see below) |
| `treg.linkedin.user.posts` | a profile's recent posts (`--profile`) | $0.00099 to $0.004 |
| `treg.linkedin.user.profile` | current employment per engager | about $0.0014 |
| `treg.linkedin.company.profile` | company facts, once per company | about $0.001 |

Each endpoint has a daily free allowance (200 calls for posts, comments, reactions and companies; 30 for profiles). `TREG_FREE=1` uses it. Defaults per run: harvest $1 (sample $0.10), 10 profile lookups under $0.25, 10 company lookups under $0.25.

Try it for nothing: `TREG_FREE=1 TREG_MAX_COST=0.001` runs everything inside the daily free allowance. Checked on 22 December 2026: one public post, 5 comments collected, 5 profiles resolved, 2 of 5 current employers carried a company URL and were enriched, 8 treg calls, $0.0000 charged.

Paid run on 22 December 2026 (same post, default caps, no `TREG_FREE`), charges summed from `charged_usd` in the ledger:

| Endpoint | Calls | Rows | Charged |
|---|---|---|---|
| `treg.linkedin.post.comments` | 1 | 5 comments, 5 engagers with public URLs | $0.00135 |
| `treg.linkedin.post.reactions` | 3 attempts | 0 | $0 (every attempt refused with `route_failed`, nothing charged) |
| `treg.linkedin.user.profile` | 0 new | 5 resolved, all replayed from the morning's rows at $0 | $0 |
| `treg.linkedin.company.profile` | 0 new | 2 enriched, both replayed at $0 | $0 |

Total charged through the tool: $0.00135. Two probes outside the tool added $0.00437: a direct `harvestapi.linkedin.post.reactions` call ($0.004, 50 reactions returned) and one profile lookup on a reactor's opaque `ACoAA` id ($0.00037, no match). Full detail in [docs/VALIDATION.md](docs/VALIDATION.md).

Reactions cannot be collected through treg today: the routed endpoint's only unpaused route (justoneapi) answers `code=300` and its own docs mark the capability deprecated, and the $0.0015 fetchinio route is paused. The harvestapi sibling works but identifies reactors by opaque id only, which the profile endpoint cannot resolve, so wiring it in would add names and headlines, not resolvable people. Comments remain the working path.

[Commands and data model](docs/OPERATIONS.md) · [Example ICP](examples/client-profile.example.yaml) · [Example export](examples/all_leads.core.sample.csv) · [Live sample validation](docs/VALIDATION.md)
