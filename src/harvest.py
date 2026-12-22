"""Harvest LinkedIn post engagers through treg.

--post URL:    harvestapi.linkedin.post.reactions (paged, 50 a page) + treg.linkedin.post.comments on that ONE post (lnkd.in links resolved).
--profile URL: treg.linkedin.user.posts for the profile's recent posts, then reactions + comments per post.
Commenters carry the public URL, name and headline; reactors carry the opaque /in/ACoAA id, name and position.
The profile stage resolves current employment (and the public URL for reactors) later.
Both emit:
  - <output-dir>/<slug>/posts.json     : the posts collected
  - <output-dir>/<slug>/engagers.json  : unique engagers keyed by public URL
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import requests
from dotenv import load_dotenv
try:
    from . import treg
    from .common import location_text
    from .evidence import profile_evidence
except ImportError:
    import treg
    from common import location_text
    from evidence import profile_evidence

load_dotenv()

ENDPOINTS = treg.ENDPOINTS
POSTED_DAYS = {'24h': 1, 'week': 7, 'month': 30}


class BudgetExceeded(RuntimeError):
    pass


def resolve_post(url: str) -> str:
    """Canonical LinkedIn post URL (query/tracking stripped), following lnkd.in short links. '' if not a post."""
    url = (url or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    if urlsplit(url).hostname == "lnkd.in":
        try:
            url = requests.head(url, allow_redirects=True, timeout=30, headers={"User-Agent": "Mozilla/5.0"}).url
        except requests.RequestException:
            return ""
    p = urlsplit(url)
    host = p.hostname or ""
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        return ""
    if not (p.path.startswith("/posts/") or p.path.startswith("/feed/update/")):
        return ""
    return urlunsplit(("https", "www.linkedin.com", p.path, "", ""))


def is_vanity_url(url: str) -> bool:
    """True if url is a real /in/ vanity URL (not an opaque ACoAA fsd_profile fallback)."""
    if not url or "/in/" not in url:
        return False
    return "/in/ACoAA" not in url


def profile_fields(actor: dict) -> tuple:
    """(url, location, company) from an actor; a publicIdentifier beats an opaque URL, the first current role gives the company."""
    url = actor.get("linkedinUrl")
    if not is_vanity_url(url) and actor.get("publicIdentifier"):
        url = "https://www.linkedin.com/in/" + actor["publicIdentifier"]
    jobs = profile_evidence(actor).get("current_roles") or []
    company = jobs[0].get("company", "") if jobs else ""
    return url, location_text(actor.get("location")), company


def build_engagers(items: list) -> list:
    """Dedupe reaction+comment items by actor.id into engager objects."""
    engagers: dict[str, dict] = {}
    for it in items:
        t = it.get("type")
        if t not in ("reaction", "comment"):
            continue
        actor = it.get("actor") or {}
        aid = actor.get("id")
        if not aid:
            continue

        cand, location, company = profile_fields(actor)
        position = actor.get("position") or actor.get("headline")
        evidence = profile_evidence(actor)
        e = engagers.get(aid)
        if e is None:
            e = {
                "id": aid,
                "name": actor.get("name"),
                "linkedinUrl": cand,
                "position": position,
                "location": location,
                "company": company,
                "profile_evidence": evidence,
                "pictureUrl": actor.get("pictureUrl"),
                "engagement_count": 0,
                "posts_touched": set(),
                "reaction_types": [],
                "comments": [],
                "comment_post_ids": [],  # parallel to comments
            }
            engagers[aid] = e

        # Prefer a real vanity URL over the ACoAA reaction fallback.
        if cand and (not is_vanity_url(e["linkedinUrl"])) and is_vanity_url(cand):
            e["linkedinUrl"] = cand
        for k, v in (("position", position), ("location", location), ("company", company)):
            if not e.get(k) and v:
                e[k] = v
        if evidence and (not e.get("profile_evidence") or
                         (evidence.get("current_roles") and not e["profile_evidence"].get("current_roles"))):
            e["profile_evidence"] = evidence
            if company:
                e["company"] = company
        if not e.get("pictureUrl") and actor.get("pictureUrl"):
            e["pictureUrl"] = actor.get("pictureUrl")

        post_id = it.get("postId")
        if post_id:
            e["posts_touched"].add(post_id)

        if t == "reaction":
            rt = it.get("reactionType")
            if rt:
                e["reaction_types"].append(rt)
        elif t == "comment":
            text = it.get("commentary")
            if text:
                e["comments"].append(text)
                e["comment_post_ids"].append(post_id or "")

    out = []
    for e in engagers.values():
        e["engagement_count"] = len(e["posts_touched"])
        e["posts_touched"] = sorted(e["posts_touched"])
        out.append(e)
    out.sort(key=lambda x: x["engagement_count"], reverse=True)
    return out


def claim_harvest(con, coredb, endpoint, params, slug, charge_cap):
    """-> (request row, start). A completed identical call replays; pending/unknown holds unless CORE_RETRY_UNKNOWN=1."""
    identity=coredb.fingerprint([slug,endpoint.split(':')[0],params])
    with con:
        con.execute('BEGIN IMMEDIATE')
        old=con.execute("SELECT * FROM provider_requests WHERE provider='treg' AND purpose='harvest' AND identity=? ORDER BY id DESC LIMIT 1",(identity,)).fetchone()
        retry=os.getenv('CORE_RETRY_UNKNOWN')=='1'
        if old and (old['status']=='complete' or (old['status'] in ('pending','unknown') and not retry)):
            return dict(old),False
        cap=charge_cap or 0
        budget=float(os.getenv('CORE_HARVEST_BUDGET') or cap or 1)
        used=con.execute("SELECT COALESCE(SUM(charge_cap),0) FROM provider_requests WHERE purpose='harvest' AND run_slug=?",(slug,)).fetchone()[0]
        if used+cap>budget+1e-9:
            raise BudgetExceeded('Harvest budget already reserved; review previous requests before increasing the cap')
        con.execute('INSERT OR IGNORE INTO core_runs(slug,created_at) VALUES (?,?)',(slug,coredb.ledger.now()))
        rid=con.execute('INSERT INTO provider_requests(provider,purpose,identity,run_slug,request_json,status,submitted_at,charge_cap) '
                        "VALUES ('treg','harvest',?,?,?,'pending',?,?)",(identity,slug,coredb.encode({'endpoint':endpoint,'input':params}),coredb.ledger.now(),cap)).lastrowid
    return dict(con.execute('SELECT * FROM provider_requests WHERE id=?',(rid,)).fetchone()),True


def run_call(endpoint: str, params: dict, cost_cap: float) -> tuple[dict, float]:
    """One treg call under the harvest budget: claim, call, save the answer, record the charge. -> (result, charged_usd).
    An identical completed call replays from SQLite at $0; a pending/unknown one is held until --retry-unknown."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src import coredb
    con = coredb.connect()
    slug = os.getenv('CORE_RUN_SLUG') or 'standalone'
    try:
        request, start = claim_harvest(con, coredb, endpoint, params, slug, cost_cap)
        if not start:
            if request['status'] == 'complete':
                record = con.execute("SELECT data FROM raw_records WHERE request_id=? AND record_key='response' ORDER BY id DESC LIMIT 1", (request['id'],)).fetchone()
                if record:
                    return json.loads(record[0]), 0.0
            raise RuntimeError('Harvest outcome is unknown. Check `treg audit` before starting another paid call (--retry-unknown).')
        try:
            result, status, charged = treg.fetch(con, request['id'], endpoint, params, cost_cap)
        except treg.TregError as exc:
            raise RuntimeError(f'Harvest failed or outcome is unknown ({exc}); the saved request must be checked before retrying.') from None
        if status != 200:
            raise RuntimeError(f'treg refused {endpoint} (HTTP {status}): {treg.error_text(result)}')
        return result, charged
    finally:
        con.close()


def tag_post_items(items: list, kind: str) -> list:
    """Legacy raw files omit `type`; build_engagers keys on it."""
    return [{**it, "type": kind} for it in items]


def collect_reactions(pid: str, n: int) -> tuple[list, float]:
    """One harvestapi page per call until n reactors are in hand or the pages run out -> (items[:n], charged_usd)."""
    endpoint = treg.endpoint_id("reaction")
    cap = treg.max_cost(endpoint)
    items, cost, page = [], 0.0, 1
    while len(items) < n:
        print(f"Call: {endpoint} post=urn:li:activity:{pid} page={page} max cost ${cap:.4f}")
        result, charged = run_call(endpoint, {"post": f"urn:li:activity:{pid}", "page": page}, cap)
        got = treg.engagement_items(result, "reaction", pid)
        items += got
        cost += charged
        if not got or page >= treg.total_pages(result):
            break
        page += 1
    return items[:n], cost


def collect_post(pid: str, max_reactions: int, max_comments: int) -> tuple[list, float]:
    """Reactions and comments for one activity id -> (items, charged_usd)."""
    items, cost = [], 0.0
    if max_reactions > 0:
        items, cost = collect_reactions(pid, max_reactions)
    if max_comments > 0:
        endpoint = treg.endpoint_id("comment")
        cap = treg.max_cost(endpoint)
        print(f"Call: {endpoint} post_id={pid} limit={max_comments} max cost ${cap:.4f}")
        result, charged = run_call(endpoint, {"post_id": pid, "limit": max_comments}, cap)
        items += treg.engagement_items(result, "comment", pid)
        cost += charged
    return items, cost


def recent_posts(posts: list, posted_limit: str) -> list:
    days = POSTED_DAYS.get(posted_limit)
    if not days:
        return posts
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for p in posts:
        try:
            when = datetime.fromisoformat((p.get("posted_at") or "").replace("Z", "+00:00"))
        except ValueError:
            out.append(p); continue
        if when >= cutoff:
            out.append(p)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Harvest LinkedIn post engagers (one profile's recent posts, or one post)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--profile", help="LinkedIn profile URL: harvest its recent posts")
    src.add_argument("--post", help="LinkedIn post URL (lnkd.in links accepted): harvest only this post")
    ap.add_argument("--slug", required=True, help="Slug for output directory")
    ap.add_argument("--retry-unknown", action="store_true", help="Only after checking `treg audit`; may incur another charge")
    ap.add_argument("--max-usd", type=float, default=1.0, help="Total hard cap for collection calls")
    ap.add_argument("--max-posts", type=int, default=0, help="Max posts to fetch (0 = provider default of 10; profile mode only)")
    ap.add_argument("--max-reactions", type=int, default=100)
    ap.add_argument("--max-comments", type=int, default=50)
    ap.add_argument("--posted-limit", default="month", help="24h | week | month")
    ap.add_argument("--output-dir", default="./output", help="Base output directory")
    args = ap.parse_args()

    if args.max_usd <= 0:
        ap.error("--max-usd must be positive")
    treg.ensure_configured()
    os.environ["CORE_RUN_SLUG"] = args.slug
    os.environ["CORE_HARVEST_BUDGET"] = str(args.max_usd)
    os.environ["CORE_RETRY_UNKNOWN"] = "1" if args.retry_unknown else "0"
    out_dir = Path(args.output_dir) / args.slug
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.post:
        post = resolve_post(args.post)
        pid = treg.post_id(post)
        if not pid:
            sys.exit("--post must be a LinkedIn post URL with an activity id (linkedin.com/posts/...-activity-<digits>-..., "
                     "/feed/update/urn:li:activity:<digits>) or an lnkd.in link to one")
        items, cost = collect_post(pid, args.max_reactions, args.max_comments)
        posts = [{"postId": pid, "url": post, "content": None, "engagement": None}]
        source = post
    else:
        endpoint = treg.endpoint_id("posts")
        cap = treg.max_cost(endpoint)
        print(f"Call: {endpoint} on {args.profile} limit={args.max_posts or 10} max cost ${cap:.4f}")
        result, cost = run_call(endpoint, {"linkedin_url": args.profile, "limit": args.max_posts or 10}, cap)
        posts = recent_posts(treg.posts(result), args.posted_limit)
        if args.max_posts:
            posts = posts[:args.max_posts]
        items = []
        for p in posts:
            try:
                got, charged = collect_post(p["postId"], args.max_reactions, args.max_comments)
            except BudgetExceeded as exc:
                print(f"  stopped: {exc}"); break
            items += got; cost += charged
        source = args.profile

    engagers = build_engagers(items)
    urls = {p['postId']: p['url'] for p in posts if p.get('url')}
    for e in engagers:
        e['source_profile'] = source
        e['post_urls'] = [urls[pid] for pid in e['posts_touched'] if pid in urls]
        e['comment_post_urls'] = [urls.get(pid, '') for pid in e.get('comment_post_ids', [])]
    with_comments = sum(1 for e in engagers if e["comments"])

    (out_dir / "posts.json").write_text(
        json.dumps(posts, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "engagers.json").write_text(
        json.dumps(engagers, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n=== SUCCEEDED | charged=${cost:.4f} ===")
    print(f"  engagement rows   : {len(items)}")
    print(f"  posts             : {len(posts)}")
    print(f"  unique engagers   : {len(engagers)}")
    print(f"  engagers w/comment: {with_comments}")
    print(f"  -> {out_dir / 'posts.json'}")
    print(f"  -> {out_dir / 'engagers.json'}")


if __name__ == "__main__":
    main()
