"""treg data layer: one transport, catalog prices, and mappers from treg answers to the shapes the stages already read.

Transport: REST (https://treg.to/call/<endpoint>, X-Treg-Token) when TREG_API_KEY is set, otherwise the logged-in `treg` CLI.
Every call carries X-Treg-Route-Max-Cost. Every call is a provider_requests row (provider 'treg') with its full answer in
raw_records and the real charge (x-treg-cost-micro / _treg.charged_micro) in charged_usd; the stages replay a completed
identical call from SQLite at $0 and reserve the per-call cap against their budget before calling.

TREG_FREE=1 appends ':free' to every endpoint id while the daily free allowance lasts. TREG_MAX_COST overrides the per-call cap.
"""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request

try:
    from .common import linkedin_url
except ImportError:
    from common import linkedin_url

BASE = 'https://treg.to/call/'
ENDPOINTS = {'reaction': 'treg.linkedin.post.reactions', 'comment': 'treg.linkedin.post.comments',
             'posts': 'treg.linkedin.user.posts', 'profile': 'treg.linkedin.user.profile',
             'company': 'treg.linkedin.company.profile'}
# Catalog list prices on 2026-12-22: the default X-Treg-Route-Max-Cost per call. Reactions have one live route at $0.0295.
PRICE_USD = {'treg.linkedin.post.reactions': 0.03, 'treg.linkedin.post.comments': 0.0015,
             'treg.linkedin.user.posts': 0.004, 'treg.linkedin.user.profile': 0.0015,
             'treg.linkedin.company.profile': 0.002}


class TregError(RuntimeError):
    def __init__(self, message, unknown=False):
        super().__init__(message)
        self.unknown = unknown


def post_id(url):
    """Activity id (the digits) from a LinkedIn post URL or URN. '' when there is none; ugcPost/share URNs are not activities."""
    m = re.search(r'activity[-:](\d{6,})', url or '')
    return m.group(1) if m else ''


def endpoint_id(name):
    return ENDPOINTS[name] + (':free' if os.getenv('TREG_FREE') == '1' else '')


def max_cost(endpoint):
    return float(os.getenv('TREG_MAX_COST') or PRICE_USD.get(endpoint.split(':')[0], 0.01))


def ensure_configured():
    if not os.getenv('TREG_API_KEY') and shutil.which('treg') is None:
        raise ValueError('treg is not configured: set TREG_API_KEY in .env or install the treg CLI and run `treg login`')


def request(endpoint, params, cost_cap):
    """One call. -> (result, http_status, charged_usd, call_id). Raises TregError(unknown=True) when the outcome is unknown."""
    if os.getenv('TREG_API_KEY'):
        return _rest(endpoint, params, cost_cap)
    return _cli(endpoint, params, cost_cap)


def _cli(endpoint, params, cost_cap):
    args = ['treg', '--json', 'call', endpoint, '--method', 'POST', '--data', json.dumps(params),
            '-H', f'X-Treg-Route-Max-Cost: {cost_cap}']
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired):
        raise TregError('treg CLI did not answer; the call outcome is unknown', unknown=True) from None
    try:
        out = json.loads(p.stdout)
    except ValueError:
        raise TregError('treg CLI returned no JSON (not signed in?)', unknown=p.returncode != 0 and not p.stdout) from None
    t = out.get('_treg') or {}
    return out.get('result'), int(t.get('http_status') or 0), (t.get('charged_micro') or 0) / 1e6, t.get('call_id')


def _rest(endpoint, params, cost_cap, retries=3):
    headers = {'X-Treg-Token': os.environ['TREG_API_KEY'], 'Content-Type': 'application/json',
               'X-Treg-Route-Max-Cost': str(cost_cap)}
    for attempt in range(retries + 1):
        req = urllib.request.Request(BASE + endpoint, data=json.dumps(params).encode(), headers=headers, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return _answer(r.read(), r.status, r.headers)
        except urllib.error.HTTPError as e:
            if attempt < retries and (e.code == 429 or e.code >= 500):
                time.sleep(min(float((e.headers or {}).get('retry-after') or 0) or 2 ** attempt, 30))
                continue
            if e.code >= 500:
                raise TregError(f'treg HTTP {e.code}; the call outcome is unknown', unknown=True) from None
            return _answer(e.read(), e.code, e.headers)
        except (urllib.error.URLError, TimeoutError, OSError):
            raise TregError('treg network failure; the call outcome is unknown', unknown=True) from None
    raise TregError('treg retries exhausted', unknown=True)


def _answer(body, status, headers):
    try:
        result = json.loads(body.decode() or 'null')
    except ValueError:
        raise TregError('treg returned invalid JSON', unknown=True) from None
    inner = result.get('_treg') if isinstance(result, dict) and isinstance(result.get('_treg'), dict) else {}
    micro = headers.get('x-treg-cost-micro') if headers else None
    charged = int(micro) if micro else (inner.get('charged_micro') or 0)
    return result, status, charged / 1e6, (headers.get('x-treg-call-id') if headers else None) or inner.get('call_id')


def fetch(con, rid, endpoint, params, cost_cap):
    """Run a claimed provider request, save the full answer, record status and real charge. -> (result, status, charged_usd)."""
    from . import coredb
    try:
        result, status, charged, call_id = request(endpoint, params, cost_cap)
    except Exception as exc:
        coredb.finish_request(con, rid, 'unknown' if getattr(exc, 'unknown', True) else 'error')
        raise
    coredb.raw(con, rid, 'response', result)
    con.execute('UPDATE provider_requests SET charged_usd=? WHERE id=?', (charged, rid))
    coredb.finish_request(con, rid, 'complete' if status == 200 else 'error', call_id)
    return result, status, charged


def error_text(result):
    detail = (result or {}).get('detail') if isinstance(result, dict) else None
    if isinstance(detail, dict):
        return detail.get('message') or detail.get('error') or 'refused'
    return str(detail or (result or {}).get('error') or 'refused')[:200] if isinstance(result, dict) else 'refused'


# ---- answer shapes -> what the stages already parse ----

def output(result):
    return result.get('output') or {} if isinstance(result, dict) and isinstance(result.get('output'), dict) else {}


def first_row(result):
    raw = result.get('raw') if isinstance(result, dict) else None
    rows = raw.get('rows') if isinstance(raw, dict) else None
    return next((r for r in rows if isinstance(r, dict)), {}) if isinstance(rows, list) else {}


def engagement_items(result, kind, pid):
    """Comment / reaction rows -> harvest items (type, actor, postId, commentary / reactionType), keyed by the public URL."""
    # ponytail: reaction row keys are assumed to be the comment row's (author, author_url, author_headline) plus
    # reaction_type. Unverified: on 2026-12-22 the routed reactions endpoint had no working route (justoneapi deprecated
    # the capability, fetchinio paused), so no live reaction row has been seen. Unknown keys fall back to the alternatives below.
    items = []
    for row in output(result).get('comments' if kind == 'comment' else 'reactions') or []:
        if not isinstance(row, dict):
            continue
        url = linkedin_url(row.get('author_url') or row.get('profile_url') or row.get('linkedin_url') or row.get('url') or '')
        if not url:
            continue
        actor = {'id': url, 'name': row.get('author') or row.get('name'), 'linkedinUrl': url,
                 'headline': row.get('author_headline') or row.get('headline'), 'pictureUrl': row.get('author_avatar')}
        item = {'type': kind, 'actor': actor, 'postId': pid}
        if kind == 'comment':
            item['commentary'] = row.get('text')
        else:
            item['reactionType'] = row.get('reaction_type') or row.get('type')
        items.append(item)
    return items


def posts(result):
    """Posts rows -> [{postId, url, content, posted_at}] for posts that carry an activity id."""
    out = []
    for row in output(result).get('posts') or []:
        if not isinstance(row, dict):
            continue
        pid = post_id(row.get('url') or row.get('urn') or '')
        if pid:
            out.append({'postId': pid, 'url': row.get('url'), 'content': row.get('text'), 'posted_at': row.get('posted_at'),
                        'engagement': {k: row.get(k) for k in ('likes', 'comments', 'reposts') if row.get(k) is not None} or None})
    return out


def profile_actor(result, url=''):
    """Profile answer -> the actor shape evidence.profile_evidence reads. {} when nothing was found."""
    out, row = output(result), first_row(result)
    if not out.get('full_name') and not row.get('name'):
        return {}
    current_url = row.get('current_company_url') or ''
    jobs = [{'position': j.get('title'), 'companyName': j.get('company'), 'startDate': j.get('start_date'), 'endDate': 'Present',
             'location': j.get('location'),
             'companyLinkedinUrl': current_url if j.get('company') == row.get('current_company') else None}
            for j in row.get('experience') or [] if isinstance(j, dict) and j.get('is_current')]
    if not jobs and (out.get('company') or out.get('title')):
        jobs = [{'position': out.get('title'), 'companyName': out.get('company'), 'companyLinkedinUrl': current_url or None, 'endDate': 'Present'}]
    public = out.get('linkedin_url') or row.get('url') or url
    return {'id': linkedin_url(public), 'name': out.get('full_name') or row.get('name'), 'linkedinUrl': public,
            'headline': out.get('headline') or row.get('headline'), 'location': out.get('location') or row.get('location'),
            'about': out.get('about') or row.get('about'), 'currentPosition': jobs}


def company_item(result, url=''):
    """Company answer -> the item shape enrich.extract_company and company_stage.normalize read. {} when nothing was found."""
    out, row = output(result), first_row(result)
    if not out.get('name') and not row.get('name'):
        return {}
    hq = row.get('headquarters') or out.get('location')
    return {'name': out.get('name') or row.get('name'), 'linkedinUrl': out.get('linkedin_url') or row.get('url') or url,
            'website': out.get('website') or row.get('website'), 'industry': row.get('industry') or out.get('industry'),
            'employeeCount': row.get('employees') if isinstance(row.get('employees'), int) else None,
            'employeeCountRange': row.get('size') or (out.get('employees') if isinstance(out.get('employees'), str) else None),
            'locations': [{'parsed': {'text': hq}}] if hq else None,
            'description': row.get('about') or out.get('description')}


def items_for(endpoint, result, url=''):
    """The 'dataset' items a profile or company request yields; [] is a completed miss."""
    base = endpoint.split(':')[0]
    item = company_item(result, url) if base == ENDPOINTS['company'] else profile_actor(result, url)
    return [item] if item else []
