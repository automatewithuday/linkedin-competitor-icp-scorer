"""Harvest parsing, treg answer mapping and LinkedIn evidence rules that the core depends on."""
import json
import os
import unittest
from unittest.mock import patch

from src import company_stage, evidence, harvest, treg


class TregTests(unittest.TestCase):
    def test_post_id_is_the_activity_digits(self):
        self.assertEqual(treg.post_id('https://www.linkedin.com/posts/jane_hello-world-activity-7540536168615010305-Ab1C?utm=x'), '7540536168615010305')
        self.assertEqual(treg.post_id('https://www.linkedin.com/feed/update/urn:li:activity:7540536168615010305/'), '7540536168615010305')
        self.assertEqual(treg.post_id('urn:li:activity:7540536168615010305'), '7540536168615010305')
        self.assertEqual(treg.post_id('https://www.linkedin.com/feed/update/urn:li:ugcPost:7540536168615010305/'), '')
        self.assertEqual(treg.post_id('https://www.linkedin.com/in/jane'), '')
        self.assertEqual(treg.post_id(''), '')

    def test_comment_rows_become_engagers_keyed_by_public_url(self):
        result = {'output': {'comments': [
            {'author': 'Jane', 'author_url': 'https://www.linkedin.com/in/Jane-Doe', 'author_headline': 'VP Sales', 'text': 'Great post', 'comment_id': '1'},
            {'author': 'No URL', 'author_url': None, 'text': 'skipped'}], 'count': 2}, 'raw': {}, '_treg': {}}
        items = treg.engagement_items(result, 'comment', '7540536168615010305')
        e = harvest.build_engagers(items)
        self.assertEqual(len(e), 1)
        self.assertEqual((e[0]['linkedinUrl'], e[0]['name'], e[0]['position']), ('https://www.linkedin.com/in/jane-doe', 'Jane', 'VP Sales'))
        self.assertEqual((e[0]['comments'], e[0]['posts_touched']), (['Great post'], ['7540536168615010305']))

    def test_reactions_page_through_harvestapi_until_the_cap_and_keep_the_actor_id(self):
        def page(ids, number, pages):
            return {'pagination': {'totalElements': 5, 'totalPages': pages, 'pageNumber': number, 'pageSize': 2},
                    'elements': [{'id': f'r{i}', 'reactionType': 'LIKE', 'postId': '7540536168615010305',
                                  'actor': {'id': i, 'name': f'Name {i}', 'linkedinUrl': f'https://www.linkedin.com/in/{i}',
                                            'position': 'VP Sales', 'pictureUrl': None}} for i in ids]}
        with patch.object(harvest, 'run_call', side_effect=[(page(['ACoAA1', 'ACoAA2'], 1, 3), 0.004), (page(['ACoAA3', 'ACoAA4'], 2, 3), 0.004)]) as run:
            items, cost = harvest.collect_post('7540536168615010305', 3, 0)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].args[:2], ('harvestapi.linkedin.post.reactions', {'post': 'urn:li:activity:7540536168615010305', 'page': 1}))
        self.assertEqual(run.call_args_list[1].args[1]['page'], 2)
        self.assertEqual(([i['actor']['id'] for i in items], cost), (['ACoAA1', 'ACoAA2', 'ACoAA3'], 0.008))
        e = harvest.build_engagers(items)[0]
        self.assertEqual((e['id'], e['linkedinUrl'], e['position'], e['reaction_types']), ('ACoAA1', 'https://www.linkedin.com/in/ACoAA1', 'VP Sales', ['LIKE']))
        # The last page stops paging even when fewer rows than asked came back.
        with patch.object(harvest, 'run_call', return_value=(page(['ACoAA9'], 1, 1), 0.004)) as run:
            items, _ = harvest.collect_post('1', 10, 0)
        self.assertEqual((run.call_count, len(items)), (1, 1))
        self.assertEqual(treg.engagement_items({'elements': [{'actor': {}}], 'pagination': {}}, 'reaction', '1'), [])

    def test_harvestapi_profile_answer_maps_like_the_routed_one(self):
        result = {'element': {'id': 'ACoAA1', 'publicIdentifier': 'jane-doe', 'linkedinUrl': 'https://www.linkedin.com/in/jane-doe',
                              'firstName': 'Jane', 'lastName': 'Doe', 'headline': 'VP Sales', 'location': {'linkedinText': 'Austin, Texas, United States'},
                              'currentPosition': [{'position': 'VP Sales', 'companyName': 'Acme', 'companyUniversalName': 'acme',
                                                   'companyLinkedinUrl': 'https://www.linkedin.com/company/acme', 'companyId': '42',
                                                   'startDate': {'month': 3, 'year': 2024, 'text': 'Mar 2024'}, 'endDate': {'text': 'Present'}}],
                              'experience': []}}
        [actor] = treg.items_for('harvestapi.linkedin.user.profile.main', result)
        self.assertEqual(harvest.profile_fields(actor), ('https://www.linkedin.com/in/jane-doe', 'Austin, Texas, United States', 'Acme'))
        role = evidence.profile_evidence(actor)['current_roles'][0]
        self.assertEqual((actor['name'], role['company_linkedin_url'], role['company_id'], role['start_date']), ('Jane Doe', 'https://www.linkedin.com/company/acme', '42', 'Mar 2024'))
        self.assertEqual(treg.items_for('harvestapi.linkedin.user.profile.main', {'element': None, 'status': 404}), [])

    def test_provider_direct_endpoints_are_strict_get_query_calls(self):
        envelope = json.dumps({'result': {'elements': [], 'pagination': {}}, '_treg': {'http_status': 200, 'call_id': 'h1', 'charged_micro': 4000}})
        with patch.dict(os.environ, {'TREG_API_KEY': '', 'TREG_FREE': '1'}), patch.object(treg.subprocess, 'run') as run:
            run.return_value.stdout = envelope; run.return_value.returncode = 0
            treg.request(treg.endpoint_id('reaction'), {'post': 'urn:li:activity:1', 'page': 2}, 0.004)
        args = run.call_args.args[0]
        self.assertEqual(args[3], 'harvestapi.linkedin.post.reactions')  # never ':free': harvestapi has no free allowance
        self.assertEqual(args[args.index('--method') + 1], 'GET')
        self.assertEqual(args[args.index('-p') + 1:][::2][:2], ['post=urn:li:activity:1', 'page=2'])
        self.assertNotIn('--data', args)
        self.assertEqual(treg.max_cost('harvestapi.linkedin.user.profile.main'), 0.004)

    def test_profile_answer_maps_to_current_roles_with_company_identity(self):
        result = {'output': {'full_name': 'Bill', 'headline': 'Chair', 'location': 'Seattle, Washington, United States',
                             'linkedin_url': 'https://www.linkedin.com/in/williamhgates', 'company': 'Gates Foundation', 'title': 'Co-chair', 'about': 'Reader.'},
                  'raw': {'rows': [{'current_company': 'Gates Foundation', 'current_company_url': 'https://www.linkedin.com/company/gates-foundation',
                                    'experience': [{'company': 'Gates Foundation', 'title': 'Co-chair', 'is_current': True, 'start_date': '2000', 'location': 'Seattle'},
                                                   {'company': 'Breakthrough Energy', 'title': 'Founder', 'is_current': True, 'start_date': '2015'},
                                                   {'company': 'Old Co', 'title': 'Intern', 'is_current': False, 'end_date': '1990'}]}]}}
        actor = treg.profile_actor(result)
        roles = evidence.profile_evidence(actor)['current_roles']
        self.assertEqual([r['company'] for r in roles], ['Gates Foundation', 'Breakthrough Energy'])
        self.assertEqual(roles[0]['company_linkedin_url'], 'https://www.linkedin.com/company/gates-foundation')
        self.assertNotIn('company_linkedin_url', roles[1])
        self.assertEqual(harvest.profile_fields(actor), ('https://www.linkedin.com/in/williamhgates', 'Seattle, Washington, United States', 'Gates Foundation'))
        self.assertEqual(treg.profile_actor({'output': {'full_name': None}, 'raw': {'rows': []}}), {})

    def test_company_answer_normalizes_to_company_facts(self):
        result = {'output': {'name': 'Microsoft', 'website': 'https://news.microsoft.com/', 'employees': '10,001+ employees',
                             'location': 'Redmond, Washington', 'linkedin_url': 'https://www.linkedin.com/company/microsoft', 'description': 'Mission.'},
                  'raw': {'rows': [{'industry': 'Software Development', 'employees': 229080, 'size': '10,001+ employees', 'headquarters': 'Redmond, Washington', 'about': 'Mission.'}]}}
        facts = company_stage.normalize(treg.company_item(result))
        self.assertEqual((facts['name'], facts['industry'], facts['domain'], facts['location']), ('Microsoft', 'Software Development', 'news.microsoft.com', 'Redmond, Washington'))
        self.assertEqual((facts['headcount'], facts['headcount_source'], facts['source']), ({'min': 10001, 'max': 10 ** 12}, 'declared_band', 'treg_company'))
        self.assertEqual(treg.items_for('treg.linkedin.company.profile:free', {'output': {'name': None}}), [])

    def test_cli_transport_passes_the_route_cap_and_reads_the_real_charge(self):
        envelope = json.dumps({'result': {'output': {'comments': []}, 'raw': {}, '_treg': {'charged_micro': 1350}},
                               '_treg': {'http_status': 200, 'call_id': 'sf1_1', 'charged_micro': 1350}})
        with patch.dict(os.environ, {'TREG_API_KEY': '', 'TREG_FREE': '1'}), patch.object(treg.subprocess, 'run') as run:
            run.return_value.stdout = envelope; run.return_value.returncode = 0
            result, status, charged, call_id = treg.request(treg.endpoint_id('comment'), {'post_id': '1', 'limit': 5}, 0.001)
        args = run.call_args.args[0]
        self.assertEqual(args[:4], ['treg', '--json', 'call', 'treg.linkedin.post.comments:free'])
        self.assertIn('X-Treg-Route-Max-Cost: 0.001', args)
        self.assertEqual((status, charged, call_id, result['output']), (200, 0.00135, 'sf1_1', {'comments': []}))
        self.assertEqual(treg.max_cost('treg.linkedin.post.comments:free'), 0.0015)

    def test_rest_answer_reads_the_cost_header_and_refusals_are_known_outcomes(self):
        result, status, charged, call_id = treg._answer(b'{"output":{"name":"X"},"_treg":{"call_id":"c1"}}', 200, {'x-treg-cost-micro': '990'})
        self.assertEqual((status, charged, call_id), (200, 0.00099, 'c1'))
        refused = {'detail': {'error': 'sponsored_over_cap', 'message': 'No free provider can take this request.'}}
        self.assertEqual(treg.error_text(refused), 'No free provider can take this request.')


def actor():
    return {'id': 'ACoAA1', 'name': 'Jane', 'headline': 'Building AI', 'location': 'United States',
            'publicIdentifier': 'jane', 'about': 'B2B software for revenue teams.',
            'currentPosition': [{'position': 'Global Head of Growth', 'companyName': 'Current Corp',
                'companyLinkedinUrl': 'https://www.linkedin.com/company/current-corp/', 'companyId': 123,
                'startDate': {'text': 'Aug 2026', 'year': 2026}, 'endDate': {'text': 'Present'}, 'employmentType': 'Full-time',
                'description': 'Leads revenue and sales.', 'location': 'Germany'}]}


class HarvestEvidenceTests(unittest.TestCase):
    def test_harvest_preserves_current_role_identity_and_person_location(self):
        items = [{'type': 'reaction', 'actor': actor(), 'postId': 'p', 'reactionType': 'LIKE'},
                 {'type': 'comment', 'actor': actor(), 'postId': 'q', 'commentary': 'Great post'}]
        e = harvest.build_engagers(items)[0]
        role = e['profile_evidence']['current_roles'][0]
        self.assertEqual((role['title'], role['company_id'], role['start_date']), ('Global Head of Growth', '123', 'Aug 2026'))
        self.assertEqual(role['company_linkedin_url'], 'https://www.linkedin.com/company/current-corp')
        self.assertEqual(e['location'], 'United States')  # job location is Germany
        self.assertEqual(e['linkedinUrl'], 'https://www.linkedin.com/in/jane')
        self.assertEqual((e['engagement_count'], e['comments'], e['comment_post_ids']), (2, ['Great post'], ['q']))

    def test_past_experience_is_not_mistaken_for_current_employment(self):
        a = {'experience': [{'companyName': 'Old Corp', 'position': 'CEO', 'endDate': '2023'}]}
        self.assertEqual(harvest.profile_fields(a)[2], '')
        a['experience'].append({'companyName': 'New Corp', 'position': 'Founder', 'endDate': 'Present'})
        self.assertEqual(harvest.profile_fields(a)[2], 'New Corp')
        self.assertEqual(evidence.profile_evidence({})['current_roles'] if evidence.profile_evidence({}) else [], [])

    def test_company_identifiers_are_canonical(self):
        self.assertEqual(evidence.company_url('https://www.linkedin.com/search/results/all/?keywords=corp'), '')
        self.assertEqual(evidence.company_url('https://linkedin.com/company/Acme-Corp/'), 'https://www.linkedin.com/company/acme-corp')
        self.assertEqual(evidence.domain('https://www.Acme.example/about'), 'acme.example')
        self.assertEqual(evidence.domain(None), '')

    def test_post_url_resolution_and_tagging(self):
        self.assertEqual(harvest.resolve_post('https://www.linkedin.com/posts/jane_hello-activity-1_abc?utm=x'),
                         'https://www.linkedin.com/posts/jane_hello-activity-1_abc')
        self.assertEqual(harvest.resolve_post('https://www.linkedin.com/in/jane'), '')
        self.assertEqual(harvest.resolve_post(''), '')
        tagged = harvest.tag_post_items([{'actor': {'id': 'ACoAA2'}}], 'comment')
        self.assertEqual(tagged[0]['type'], 'comment')


if __name__ == '__main__':
    unittest.main()
