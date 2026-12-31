#
#
#

from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

from helpers import UNMANAGED, with_managed_by, without_managed_by

from octodns.provider import SupportsException
from octodns.record import Record
from octodns.zone import Zone

from octodns_dnsmadeeasy import DnsMadeEasyProvider

MANAGED = ({}, {'included': ['test']})
QUOTES = 'Quotes not supported in TXT values'
SRV = 'SRV records not supported'
NULL_SRV = {'priority': 0, 'weight': 0, 'port': 0, 'target': '.'}


class TestDnsMadeEasyProviderUnmanaged(TestCase):
    def _provider(self, strict_supports):
        provider = DnsMadeEasyProvider(
            'test', 'api', 'secret', strict_supports=strict_supports
        )
        client = Mock()
        # live, differing copies of the records
        client.records.return_value = [
            {
                'id': 1,
                'name': 'txt',
                'type': 'TXT',
                'ttl': 300,
                'value': '"live"',
            },
            {
                'id': 2,
                'name': '_srv._tcp',
                'type': 'SRV',
                'ttl': 300,
                'priority': 1,
                'weight': 1,
                'port': 1,
                'value': 'foo.unit.tests.',
            },
            {
                'id': 3,
                'name': 'sub',
                'type': 'TXT',
                'ttl': 300,
                'value': '"live"',
            },
        ]
        provider._client = client
        return provider

    def _txt(self, octodns, name='txt', sub_zones=[]):
        data = {
            'ttl': 300,
            'type': 'TXT',
            'value': 'say "hi"',
            'octodns': octodns,
        }
        return self._zone(name, data, sub_zones)

    def _srv(self, octodns):
        data = {
            'ttl': 300,
            'type': 'SRV',
            'value': NULL_SRV,
            'octodns': octodns,
        }
        return self._zone('_srv._tcp', data)

    def _plan(self, provider, zone):
        with patch.object(provider.log, 'warning') as warning:
            plan = provider.plan(zone)
        # the zone has no root NS, which isn't what's being tested
        return plan, [
            c.args for c in warning.call_args_list if 'root NS' not in c.args[0]
        ]

    def _zone(self, name, data, sub_zones=[]):
        zone = Zone('unit.tests.', sub_zones)
        record = Record.new(zone, name, data, lenient=True)
        zone.add_record(record, lenient=True)
        # something for the target to do regardless
        zone.add_record(
            Record.new(
                zone, 'other', {'ttl': 3600, 'type': 'A', 'value': '2.3.4.5'}
            )
        )
        return zone, record

    def _changes(self, plan):
        return sorted(
            (c.__class__.__name__, c.record.name) for c in plan.changes
        )

    def _desired_record(self, plan, name):
        return next((r for r in plan.desired.records if r.name == name), None)

    @with_managed_by()
    def test_unmanaged(self):
        for octodns in UNMANAGED:
            for factory, deleted in ((self._txt, [2, 3]), (self._srv, [1, 3])):
                with self.subTest(octodns=octodns, factory=factory.__name__):
                    provider = self._provider(strict_supports=True)
                    zone, record = factory(octodns)
                    before = deepcopy(record.data)

                    plan, warnings = self._plan(provider, zone)

                    self.assertEqual([], warnings)
                    # the live records that aren't in this desired zone are
                    # deleted, the unmanaged one is left
                    self.assertNotIn(
                        record.name, [c.record.name for c in plan.changes]
                    )
                    provider.apply(plan)
                    client = provider._client
                    client.record_multi_delete.assert_called_once()
                    self.assertEqual(
                        deleted,
                        sorted(client.record_multi_delete.call_args.args[1]),
                    )
                    client.record_multi_create.assert_called_once()
                    self.assertEqual(
                        ['other'],
                        [
                            r['name']
                            for r in client.record_multi_create.call_args.args[
                                1
                            ]
                        ],
                    )
                    self.assertEqual(before, record.data)

    @with_managed_by()
    def test_managed_txt(self):
        for octodns in MANAGED:
            with self.subTest(octodns=octodns):
                provider = self._provider(strict_supports=False)
                zone, record = self._txt(octodns)
                before = deepcopy(record.data)

                plan, warnings = self._plan(provider, zone)

                self.assertEqual(1, len(warnings))
                self.assertEqual(QUOTES, warnings[0][1])
                self.assertEqual(
                    ['say hi'], self._desired_record(plan, 'txt').values
                )
                self.assertIn(('Update', 'txt'), self._changes(plan))
                self.assertEqual(before, record.data)

                provider = self._provider(strict_supports=True)
                with self.assertRaises(SupportsException) as ctx:
                    provider.plan(zone)
                self.assertIn(QUOTES, str(ctx.exception))

    @with_managed_by()
    def test_managed_srv(self):
        for octodns in MANAGED:
            with self.subTest(octodns=octodns):
                provider = self._provider(strict_supports=False)
                zone, record = self._srv(octodns)
                self.assertFalse(provider.supports(record))

                plan, _ = self._plan(provider, zone)

                # unsupported, so core drops it and the live one is deleted
                self.assertIsNone(self._desired_record(plan, '_srv._tcp'))
                self.assertIn(('Delete', '_srv._tcp'), self._changes(plan))

                provider = self._provider(strict_supports=True)
                with self.assertRaises(SupportsException) as ctx:
                    provider.plan(zone)
                self.assertIn(SRV, str(ctx.exception))

    @with_managed_by()
    def test_sub_zone_name(self):
        for strict_supports, octodns in [(True, c) for c in UNMANAGED] + [
            (False, c) for c in MANAGED
        ]:
            with self.subTest(octodns=octodns):
                provider = self._provider(strict_supports)
                zone, _ = self._txt(octodns, name='sub', sub_zones=['sub'])

                plan, _ = self._plan(provider, zone)

                self.assertEqual(
                    ['say hi'], self._desired_record(plan, 'sub').values
                )

    def test_old_core_txt(self):
        with without_managed_by():
            for octodns in UNMANAGED:
                with self.subTest(octodns=octodns):
                    zone, _ = self._txt(octodns)

                    provider = self._provider(strict_supports=True)
                    with self.assertRaises(SupportsException) as ctx:
                        provider.plan(zone)
                    self.assertIn(QUOTES, str(ctx.exception))

                    provider = self._provider(strict_supports=False)
                    _, warnings = self._plan(provider, zone)
                    self.assertEqual(QUOTES, warnings[0][1])

    def test_old_core_srv(self):
        with without_managed_by():
            for octodns in UNMANAGED:
                with self.subTest(octodns=octodns):
                    zone, record = self._srv(octodns)
                    provider = self._provider(strict_supports=False)

                    self.assertFalse(provider.supports(record))
                    plan, _ = self._plan(provider, zone)

                    self.assertIn(('Delete', '_srv._tcp'), self._changes(plan))
