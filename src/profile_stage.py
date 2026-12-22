"""Resolve missing current employment before company qualification.

Public URL or handle: the routed treg.linkedin.user.profile. Opaque /in/ACoAA id only (a reactor): harvestapi.linkedin.user.profile.main
by profileId, which also yields the public URL. Both store the same person shape; the ledger merges a reactor and a commenter
into one contact once the opaque id and the public URL are known to be the same person."""
import json

from . import company_stage, coredb, harvest, ledger, treg
from .common import linkedin_url


def enrich_profiles(con,slug,max_lookups=10,max_usd=0.25,dry_run=False,retry_unknown=False):
    contacts=con.execute('SELECT contact_id FROM core_run_contacts WHERE run_slug=?',(slug,)).fetchall();planned=0
    for row in contacts:
        cid=row['contact_id'];person=coredb.state(con,'person',cid)
        if not person:continue # merged into another contact earlier in this loop
        facts=person['facts']
        if facts.get('linkedin_url') and facts.get('current_roles'):continue
        aliases=[r[0] for r in con.execute('SELECT alias FROM aliases WHERE contact_id=?',(cid,))]
        if ledger.status_for(con,aliases)!='eligible':continue
        opaque=next((a[3:] for a in aliases if a.startswith('id:ACoAA')),'')
        public=facts.get('linkedin_url')
        hit=ledger.cached_lookup(con,opaque) if opaque else None
        if hit and hit['status']=='resolved' and hit.get('profile_evidence'):
            rid=coredb.new_request(con,'ledger','profile_cache',opaque,status='complete')
            raw_id=coredb.raw(con,rid,opaque,hit,'normalized_only')
            e={'id':opaque,'name':facts.get('name'),'linkedinUrl':hit['public_url'],
               'position':facts.get('headline'),'location':hit.get('location') or facts.get('location'),
               'company':hit.get('company'),'profile_evidence':hit['profile_evidence'],'comments':facts.get('comments',[])}
            coredb.ingest_person(con,slug,e,raw_id);continue
        if public:endpoint=treg.endpoint_id('profile');payload={'linkedin_url':public}
        elif opaque:endpoint=treg.endpoint_id('profile_id');payload={'main':'true','profileId':opaque} # the routed endpoint misses on opaque ids
        else:continue
        cap=treg.max_cost(endpoint)
        if dry_run:planned+=1;continue
        request,start=company_stage.claim(con,slug,public or opaque,payload,max_lookups,max_usd,cap,retry_unknown,'profile',endpoint)
        if not request:continue
        if request['status'] in ('complete','not_found'):
            record=con.execute("SELECT id,data FROM raw_records WHERE request_id=? AND record_key='dataset'",(request['id'],)).fetchone()
            result=(json.loads(record['data']),record['id']) if record else None
        elif not start:continue
        else:
            treg.ensure_configured()
            result=company_stage.fetch(con,request,cap,start)
        if not result:continue
        items,raw_id=result
        matched=[(item,*harvest.profile_fields(item)) for item in items if isinstance(item,dict)]
        if public: # a URL lookup must hand back the same person; a profileId lookup answers for exactly that id
            matched=[m for m in matched if linkedin_url(m[1]) and linkedin_url(m[1])==linkedin_url(public)]
        if len(matched)!=1:continue
        item,url,location,company=matched[0]
        e={'id':opaque or linkedin_url(url),'name':item.get('name') or facts.get('name'),'linkedinUrl':url,
           'position':item.get('headline') or facts.get('headline'),'location':location or facts.get('location'),
           'company':company,'profile_evidence':harvest.profile_evidence(item),'comments':facts.get('comments',[]),
           'reaction_types':facts.get('reaction_types',[])}
        coredb.ingest_person(con,slug,e,raw_id)
        if opaque:
            remote=con.execute('SELECT remote_run_id FROM provider_requests WHERE id=?',(request['id'],)).fetchone()[0]
            ledger.record_lookup(con,opaque,'resolved',linkedin_url(url),remote,e)
        con.commit()
    if dry_run:print(f'Profile lookup candidates: {planned}; submission cap {max_lookups}; total hard cap ${max_usd:.2f}. No calls made.')
