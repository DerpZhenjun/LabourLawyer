from hashlib import sha256
import json
from unittest import TestCase

from fastapi.testclient import TestClient

from compact_catalogue_experiment import verify_catalogue
from compact_locality_experiment import create_locality_app


class PublicCohortTests(TestCase):
    def setUp(self):
        self.guides = []
        self.areas = []
        self.bindings = []
        self.contracts = {}
        groups = {
            'jiangsu': ['320281', '320282', '320411', '320507', '320581', '320583'],
            'fujian': ['350104', '350111', '350181', '350302', '350322', '350503'],
            'zhejiang': ['330109', '330111', '330127', '330182', '330203', '330212'],
        }
        cities = set()
        for province, codes in groups.items():
            province_code = codes[0][:2] + '0000'
            self.areas.append(dict(code=province_code, province=province, level=2))
            for code in codes:
                city = code[:4] + '00'
                if city not in cities:
                    self.areas.append(dict(code=city, province=province, city=city,
                                           parent_code=province_code, level=3))
                    cities.add(city)
                region = dict(city=city, province=province, district=code)
                self.areas.append(dict(region, code=code, parent_code=city, level=4))
                url = 'https://example.gov.cn/' + code
                source = sha256(json.dumps(url).encode()).hexdigest()[:24]
                ready = province != 'zhejiang'
                guide = dict(region, source_url=url, source_id=source, region_code=code, version=2,
                             templates=[], materials=['fixture'] if ready else [],
                             verification_status='verified' if ready else 'partial')
                self.guides.append(guide)
                for kind in ('application', 'evidence'):
                    template_id = code + kind
                    receipt = dict(status='verified' if ready else 'recheck_pending',
                                   checked_at='2026-12-01T00:00:00+08:00', receipt_sha256='a' * 64)
                    t = dict(id=template_id, document_types=[kind], can_generate=ready, region_code=code,
                             source_url=url, source_review=receipt,
                             download_status='downloaded' if ready else 'official_link_only')
                    guide['templates'].append(t)
                    if ready:
                        digest = sha256((province + kind).encode()).hexdigest()
                        t.update(official_kind='blank', sha256=digest, adapter=kind)
                        b = dict(region_code=code, kind=kind, template_id=template_id, source_id=source,
                                 version=2, original_sha256=digest, contract_id='c' * 64)
                        self.bindings.append(b)
                        self.contracts[template_id] = dict(context=dict(region, adapter=kind))

    def read(self, binding):
        return self.contracts[binding['template_id']], b''

    def validate(self):
        verify_catalogue(self, self.bindings, self.guides, self.areas, public_jf=True)

    def test_public_cohort_has_only_the_verified_bindings_and_local_pending_guide(self):
        self.validate()
        app = create_locality_app(self, self.bindings, self.guides, self.areas)
        with TestClient(app) as client:
            inventory = client.get('/api/regional-guides/inventory').json()['items']
            self.assertEqual(len(inventory), 18)
            self.assertEqual(sum(row['can_generate'] for row in inventory), 12)
            for guide in self.guides[-6:]:
                scope = {k: guide[k] for k in ('province', 'city', 'district', 'source_id', 'version')}
                lookup = client.get('/api/regional-guides/lookup', params=scope).json()
                self.assertEqual(lookup['verification_status'], 'partial')
                for t in guide['templates']:
                    query = dict(scope, template_id=t['id'], kind=t['document_types'][0])
                    self.assertEqual(client.get('/api/regional-guides/templates/' + t['id'],
                                                params=scope).status_code, 409)
                    self.assertEqual(client.get('/api/regional-guides/form-contract', params=query).status_code, 409)
                    body = dict(query, mode='blank', data={}, contract_id='0' * 64)
                    self.assertEqual(client.post('/api/regional-guides/generate', json=body).status_code, 409)

    def test_rejects_extra_binding_incomplete_directory_and_premature_availability(self):
        self.bindings.append(self.bindings[0].copy())
        with self.assertRaises(ValueError):
            self.validate()
        self.bindings.pop()
        self.guides[-1]['templates'][0]['can_generate'] = True
        with self.assertRaises(ValueError):
            self.validate()
        self.guides[-1]['templates'][0]['can_generate'] = False
        self.guides.pop()
        with self.assertRaises(ValueError):
            self.validate()
