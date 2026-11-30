from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from compact_locality_experiment import create_locality_app


class PilotAvailabilityTests(TestCase):
    def setUp(self):
        self.bindings = []
        self.guides = []
        self.areas = []
        contexts = {}
        for index in range(18):
            region = {
                'province': ('jiangsu', 'fujian', 'zhejiang')[index // 6],
                'city': '测试市',
                'district': f'测试区{index}',
            }
            code = str(320101 + index)
            source = f'source-{index}'
            guide = {**region, 'region_code': code, 'source_id': source, 'version': 2,
                     'verification_status': 'verified', 'verified_at': '2026-11-30', 'templates': []}
            self.guides.append(guide)
            self.areas.append({**region, 'code': code, 'level': 4})
            for kind in ('application', 'evidence'):
                fixture = f'{code}-{kind}'
                binding = {
                    'region_code': code, 'source_id': source, 'template_id': fixture, 'version': 2,
                    'kind': kind, 'contract_id': sha256(fixture.encode()).hexdigest(),
                    'original_sha256': sha256(b'fixture').hexdigest(),
                }
                self.bindings.append(binding)
                contexts[fixture] = {'context': region}
                guide['templates'].append({'id': fixture, 'can_generate': True, 'document_types': [kind]})
        self.proof = Mock()
        self.proof.read.side_effect = lambda binding: (contexts[binding['template_id']], b'fixture')

    def query(self, binding, guide=None):
        guide = guide or self.guides[0]
        return {
            **{field: guide[field] for field in ('province', 'city', 'district', 'source_id', 'version')},
            'template_id': binding['template_id'], 'kind': binding['kind'],
        }

    def check_form_routes(self, client, query, contract_id, expected):
        prefix = '/api/regional-guides'
        original = {name: value for name, value in query.items() if name not in ('template_id', 'kind')}
        download = client.get(f"{prefix}/templates/{query['template_id']}", params=original)
        form = client.get(f'{prefix}/form-contract', params=query)
        generated = client.post(f'{prefix}/generate', json=dict(query, mode='blank', data={}, contract_id=contract_id))
        self.assertEqual([download.status_code, form.status_code, generated.status_code], [expected] * 3)

    @patch('compact_http_experiment.render', return_value=b'PK\x03\x04fixture')
    def test_blocked_binding_retains_guide_and_all_document_routes_reject(self, _render):
        self.guides[0]['templates'][0]['can_generate'] = False
        self.guides[0]['templates'][1]['can_generate'] = False
        app = create_locality_app(self.proof, self.bindings, self.guides, self.areas)
        with TestClient(app) as client:
            binding = self.bindings[0]
            query = self.query(binding)
            self.check_form_routes(client, query, binding['contract_id'], 409)
            locality = {field: query[field] for field in ('province', 'city', 'district')}
            guide = client.get('/api/regional-guides/lookup', params=locality).json()
            self.assertEqual(guide['source_id'], binding['source_id'])
            self.assertFalse(guide['templates'][0]['can_generate'])
            areas = client.get('/api/regional-guides/areas',
                               params={key: locality[key] for key in ('province', 'city')}).json()['items']
            self.assertFalse(areas[0]['can_generate'])
            inventory = client.get('/api/regional-guides/inventory').json()['items']
            self.assertFalse(inventory[0]['can_generate'])

    @patch('compact_http_experiment.render', return_value=b'PK\x03\x04fixture')
    def test_available_sibling_stays_enabled_and_prior_version_is_rejected(self, _render):
        self.guides[0]['templates'][0]['can_generate'] = False
        app = create_locality_app(self.proof, self.bindings, self.guides, self.areas)
        with TestClient(app) as client:
            current = self.bindings[1]
            self.check_form_routes(client, self.query(current), current['contract_id'], 200)
            self.check_form_routes(client, dict(self.query(current), version=1), current['contract_id'], 409)
            blocked = self.bindings[0]
            self.check_form_routes(client, self.query(blocked), blocked['contract_id'], 409)



class SourceReviewTests(TestCase):
    def test_pending_and_conflicting_receipts_do_not_open_generation(self):
        from compact_catalogue_experiment import generation_available
        receipt = {'checked_at': '2026-11-30T08:30:00+08:00', 'receipt_sha256': 'a' * 64}

        self.assertTrue(generation_available({}))
        self.assertTrue(generation_available({'source_review': dict(receipt, status='verified')}))
        for status in ('recheck_pending', 'source_conflict'):
            with self.subTest(status=status):
                self.assertFalse(generation_available({'source_review': dict(receipt, status=status)}))

    def test_malformed_receipts_do_not_open_generation(self):
        from compact_catalogue_experiment import generation_available

        for receipt in (
            None, {},
            {'status': 'unknown', 'checked_at': '2026-11-30T08:30:00+08:00', 'receipt_sha256': 'a' * 64},
            {'status': 'verified', 'checked_at': '2026-11-30T08:30:00', 'receipt_sha256': 'a' * 64},
            {'status': 'verified', 'checked_at': '2026-11-30T08:30:00+08:00', 'receipt_sha256': 'invalid'},
        ):
            with self.subTest(receipt=receipt), self.assertRaises(ValueError):
                generation_available({'source_review': receipt})
