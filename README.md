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
| `harvestapi.linkedin.post.reactions` | reactors on a post, 50 a page | $0.004 per page |
| `treg.linkedin.user.posts` | a profile's recent posts (`--profile`) | $0.00099 to $0.004 |
| `treg.linkedin.user.profile` | current employment per commenter (public URL) | about $0.0014 |
| `harvestapi.linkedin.user.profile.main` | public URL and current employment per reactor (opaque id) | $0.004 per person |
| `treg.linkedin.company.profile` | company facts, once per company | about $0.001 |

Reactions use the harvestapi endpoint directly, not the routed `treg.linkedin.post.reactions` id: on 22 December 2026 the routed id's only unpaused provider refused every call (`route_failed`, capability deprecated upstream) and its cheaper provider was paused. harvestapi returns reactors under opaque `/in/ACoAA...` ids, which the routed profile endpoint cannot resolve, so the profile stage resolves those through `harvestapi.linkedin.user.profile.main` by `profileId` and stores the public URL and current roles the same way as a routed profile answer. A person who both reacted and commented becomes one contact once the opaque id and the public URL are linked.

Routed endpoints have a daily free allowance (200 calls for posts, comments and companies; 30 for profiles). `TREG_FREE=1` uses it. The two harvestapi endpoints have no free allowance and are always paid. Defaults per run: harvest $1 (sample $0.10), 10 profile lookups under $0.25, 10 company lookups under $0.25.

Try it for nothing: `TREG_FREE=1 TREG_MAX_COST=0.001` with `--max-reactions 0` runs the comments path inside the daily free allowance. Checked on 22 December 2026: one public post, 5 comments collected, 5 profiles resolved, 2 of 5 current employers carried a company URL and were enriched, 8 treg calls, $0.0000 charged.

Paid sample run on 22 December 2026 (`--sample`: one post, 10 reactions, no comments, default lookup caps), charges summed from `charged_usd` in the ledger:

| Endpoint | Calls | Rows | Charged |
|---|---|---|---|
| `harvestapi.linkedin.post.reactions` | 1 page | 50 reactors returned, 10 kept (3,222 on the post, 65 pages) | $0.004 |
| `harvestapi.linkedin.user.profile.main` | 10 | 10 of 10 opaque ids resolved to public URLs, 8 with current roles, 5 with a company URL | $0.040 |
| `treg.linkedin.company.profile` | 5 | 5 companies enriched | $0.00495 |

Total charged: $0.04895. A comments-only paid run the same day measured `treg.linkedin.post.comments` at $0.00135 for one call of 5 comments. Full detail in [docs/VALIDATION.md](docs/VALIDATION.md).

[Commands and data model](docs/OPERATIONS.md) · [Example ICP](examples/client-profile.example.yaml) · [Example export](examples/all_leads.core.sample.csv) · [Live sample validation](docs/VALIDATION.md)
