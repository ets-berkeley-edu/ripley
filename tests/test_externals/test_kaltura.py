"""
Copyright ©2025. The Regents of the University of California (Regents). All Rights Reserved.

Permission to use, copy, modify, and distribute this software and its documentation
for educational, research, and not-for-profit purposes, without fee and without a
signed licensing agreement, is hereby granted, provided that the above copyright
notice, this paragraph and the following two paragraphs appear in all copies,
modifications, and distributions.

Contact The Office of Technology Licensing, UC Berkeley, 2150 Shattuck Avenue,
Suite 510, Berkeley, CA 94720-1620, (510) 643-7201, otl@berkeley.edu,
http://ipira.berkeley.edu/industry-info for commercial licensing opportunities.

IN NO EVENT SHALL REGENTS BE LIABLE TO ANY PARTY FOR DIRECT, INDIRECT, SPECIAL,
INCIDENTAL, OR CONSEQUENTIAL DAMAGES, INCLUDING LOST PROFITS, ARISING OUT OF
THE USE OF THIS SOFTWARE AND ITS DOCUMENTATION, EVEN IF REGENTS HAS BEEN ADVISED
OF THE POSSIBILITY OF SUCH DAMAGE.

REGENTS SPECIFICALLY DISCLAIMS ANY WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE. THE
SOFTWARE AND ACCOMPANYING DOCUMENTATION, IF ANY, PROVIDED HEREUNDER IS PROVIDED
"AS IS". REGENTS HAS NO OBLIGATION TO PROVIDE MAINTENANCE, SUPPORT, UPDATES,
ENHANCEMENTS, OR MODIFICATIONS.
"""
from datetime import UTC, datetime
from unittest.mock import MagicMock

from KalturaClient.exceptions import KalturaException
from KalturaClient.Plugins.Audit import KalturaAuditTrail, KalturaAuditTrailChangeInfo, KalturaAuditTrailChangeItem
from KalturaClient.Plugins.Core import (
    KalturaBaseEntry,
    KalturaCategory,
    KalturaCategoryEntry,
    KalturaEntryDisplayInSearchType,
    KalturaEntryStatus,
    KalturaGroupUser,
    KalturaMediaEntry,
)
from KalturaClient.Plugins.Metadata import KalturaMetadata
import pytest
from ripley.externals import kaltura
from ripley.externals.kaltura import Kaltura


def _entry(id_, user_id='1234', status=KalturaEntryStatus.READY, created_at=1700000000,
           display_in_search=KalturaEntryDisplayInSearchType.PARTNER_ONLY):
    return KalturaBaseEntry(
        createdAt=created_at,
        creatorId=user_id,
        description='Lecture capture',
        displayInSearch=display_in_search,
        entitledUsersEdit='5678',
        id=id_,
        name=f'Entry {id_}',
        status=status,
        tags='rtl_course_capture',
        updatedAt=1700000100,
        userId=user_id,
    )


def _page(objects, total_count=None):
    return MagicMock(objects=objects, totalCount=len(objects) if total_count is None else total_count)


class TestGetKalturaObjects:

    def test_single_page(self):
        fetch = MagicMock(return_value=_page(['a', 'b']))
        assert kaltura._get_kaltura_objects(fetch) == ['a', 'b']
        fetch.assert_called_once_with(1)

    def test_multiple_pages(self, monkeypatch):
        monkeypatch.setattr(kaltura, 'DEFAULT_KALTURA_PAGE_SIZE', 2)
        pages = {1: _page(['a', 'b'], 5), 2: _page(['c', 'd'], 5), 3: _page(['e'], 5)}
        assert kaltura._get_kaltura_objects(lambda i: pages[i]) == ['a', 'b', 'c', 'd', 'e']

    def test_exact_multiple_of_page_size_requests_no_extra_page(self, monkeypatch):
        monkeypatch.setattr(kaltura, 'DEFAULT_KALTURA_PAGE_SIZE', 2)
        fetch = MagicMock(side_effect=[_page(['a', 'b'], 4), _page(['c', 'd'], 4)])
        assert kaltura._get_kaltura_objects(fetch) == ['a', 'b', 'c', 'd']
        assert fetch.call_count == 2

    def test_no_results(self):
        assert kaltura._get_kaltura_objects(lambda _: _page(None, 0)) == []


class TestGetEntriesForUser:

    @staticmethod
    def _kaltura(group_ids, owned, co_edited):
        instance = MagicMock()
        instance._get_group_ids_for_user.return_value = group_ids
        instance._get_base_entries.side_effect = [owned, co_edited]
        return instance

    def test_owned_and_co_edited_are_merged_without_duplicates(self):
        owned = [kaltura._entry_to_json(_entry('0_a')), kaltura._entry_to_json(_entry('0_b'))]
        co_edited = [kaltura._entry_to_json(_entry('0_b')), kaltura._entry_to_json(_entry('0_c'))]
        instance = self._kaltura([], owned, co_edited)
        entries = Kaltura._get_entries_for_user(instance, '1234')
        assert [e['id'] for e in entries] == ['0_a', '0_b', '0_c']

    def test_sorted_newest_first_with_id_as_tiebreaker(self):
        def _json(id_, created_at):
            return kaltura._entry_to_json(_entry(id_, created_at=created_at))
        owned = [_json('0_b', 100), _json('0_a', 300), _json('0_c', 300)]
        co_edited = [_json('0_d', 200), _json('0_a', 300)]
        instance = self._kaltura([], owned, co_edited)
        entries = Kaltura._get_entries_for_user(instance, '1234')
        assert [e['id'] for e in entries] == ['0_a', '0_c', '0_d', '0_b']

    def test_filters_request_explicit_sort(self):
        instance = self._kaltura([], [], [])
        Kaltura._get_entries_for_user(instance, '1234')
        for call in instance._get_base_entries.call_args_list:
            assert call.args[0].orderBy == '-createdAt'

    def test_filters_include_recycled_entries(self):
        instance = self._kaltura([], [], [])
        Kaltura._get_entries_for_user(instance, '1234')
        for call in instance._get_base_entries.call_args_list:
            assert call.args[0].displayInSearchIn == '-2,0,1,2'

    def test_filters_include_user_and_groups(self):
        instance = self._kaltura(['group-1', 'group-2'], [], [])
        Kaltura._get_entries_for_user(instance, 1234)
        owner_filter, editor_filter = [call.args[0] for call in instance._get_base_entries.call_args_list]
        assert owner_filter.userIdIn == '1234,group-1,group-2'
        assert editor_filter.entitledUsersEditMatchOr == '1234,group-1,group-2'

    def test_group_ids_provided_are_not_looked_up_again(self):
        instance = self._kaltura([], [], [])
        Kaltura._get_entries_for_user(instance, '1234', ['group-1'])
        instance._get_group_ids_for_user.assert_not_called()
        assert instance._get_base_entries.call_args_list[0].args[0].userIdIn == '1234,group-1'

    def test_user_without_groups(self):
        instance = self._kaltura([], [], [])
        assert Kaltura._get_entries_for_user(instance, '1234') == []
        owner_filter = instance._get_base_entries.call_args_list[0].args[0]
        assert owner_filter.userIdIn == '1234'

    def test_mocked_when_pytest(self, app):
        # The constructor is skipped under pytest, so no Kaltura session is started.
        assert Kaltura().get_entries_for_user('1234') == []
        assert Kaltura().get_group_ids_for_user('1234') == []


class TestGetGroupIdsForUser:

    def test_group_ids(self):
        instance = MagicMock()
        instance.client.groupUser.list.return_value = _page([
            KalturaGroupUser(groupId='group-1', userId='1234'),
            KalturaGroupUser(groupId='group-2', userId='1234'),
        ])
        assert Kaltura._get_group_ids_for_user(instance, '1234') == ['group-1', 'group-2']
        assert instance.client.groupUser.list.call_args.kwargs['filter'].userIdEqual == '1234'


class TestEntryToJson:

    def test_entry_to_json(self):
        entry = kaltura._entry_to_json(_entry('0_abc'))
        assert entry['id'] == '0_abc'
        assert entry['name'] == 'Entry 0_abc'
        assert entry['userId'] == '1234'
        assert entry['entitledUsersEdit'] == '5678'
        assert entry['status'] == KalturaEntryStatus.READY
        assert entry['createdAt'] == 1700000000

    def test_normal_entry_is_not_in_recycle_bin(self):
        entry = kaltura._entry_to_json(_entry('0_abc'))
        assert entry['displayInSearch'] == 1
        assert entry['isInRecycleBin'] is False

    def test_recycled_entry_is_in_recycle_bin(self):
        entry = kaltura._entry_to_json(_entry('0_abc', display_in_search=KalturaEntryDisplayInSearchType.RECYCLED))
        assert entry['displayInSearch'] == -2
        assert entry['isInRecycleBin'] is True

    def test_display_in_search_enum_object(self):
        entry = kaltura._entry_to_json(_entry('0_abc', display_in_search=KalturaEntryDisplayInSearchType(-2)))
        assert entry['displayInSearch'] == -2
        assert entry['isInRecycleBin'] is True


class TestRetentionCutoff:

    def test_cutoff_is_three_years_six_months_before_now(self, monkeypatch):
        monkeypatch.setattr(kaltura, 'utc_now', lambda: datetime(2026, 12, 9, 12, 0, tzinfo=UTC))
        assert kaltura._get_retention_cutoff() == datetime(2023, 6, 9, 12, 0, tzinfo=UTC)

    @pytest.mark.parametrize(('last_played_at', 'created_at', 'expected'), [
        (900, 100, True),  # Played, but not since the cutoff.
        (2000, 100, False),  # Created long ago, but played recently.
        (None, 900, True),  # Never played, created before the cutoff.
        (None, 2000, False),  # Never played, but created recently.
        (0, 2000, False),  # A zero last-played time is treated as never played.
        (1000, 100, False),  # Played exactly at the cutoff is not past it.
    ])
    def test_is_past_retention_cutoff(self, last_played_at, created_at, expected):
        entry = {'createdAt': created_at, 'lastPlayedAt': last_played_at}
        assert kaltura._is_past_retention_cutoff(entry, 1000) is expected

    def test_last_played_at_in_entry_json(self):
        entry = KalturaMediaEntry(id='0_abc', lastPlayedAt=1700000000, status=KalturaEntryStatus.READY)
        assert kaltura._entry_to_json(entry)['lastPlayedAt'] == 1700000000

    def test_last_played_at_unset_or_unavailable(self):
        # Unset on media entries which have never been played; not an attribute at all on non-playable entries.
        assert kaltura._entry_to_json(KalturaMediaEntry(id='0_abc'))['lastPlayedAt'] is None
        assert kaltura._entry_to_json(_entry('0_abc'))['lastPlayedAt'] is None


class TestRetentionFlags:

    @staticmethod
    def _metadata(entry_id, status):
        xml = f'<metadata><RetentionStatus>{status}</RetentionStatus></metadata>' if status else '<metadata/>'
        return KalturaMetadata(objectId=entry_id, xml=xml)

    @staticmethod
    def _kaltura(metadata_records):
        instance = MagicMock()
        instance.client.metadata.metadata.list.return_value = _page(metadata_records)
        instance._get_retention_exempt_entry_ids = lambda ids: Kaltura._get_retention_exempt_entry_ids(instance, ids)
        instance._get_category_exempt_entry_ids = lambda ids: Kaltura._get_category_exempt_entry_ids(instance, ids)
        instance._get_retention_exempt_category_ids = lambda: Kaltura._get_retention_exempt_category_ids(instance)
        return instance

    @staticmethod
    def _entries():
        now = datetime.now(UTC).timestamp()
        old = now - 4 * 365 * 86400
        return [
            {'id': '0_recent', 'createdAt': now, 'lastPlayedAt': None},
            {'id': '0_old_exempt', 'createdAt': old, 'lastPlayedAt': old},
            {'id': '0_old_not_exempt', 'createdAt': old, 'lastPlayedAt': None},
            {'id': '0_old_no_metadata', 'createdAt': old, 'lastPlayedAt': old},
        ]

    def test_flags(self, app):
        app.config['KALTURA_RETENTION_METADATA_PROFILE_ID'] = None
        instance = self._kaltura([
            self._metadata('0_old_exempt', kaltura.RETENTION_EXEMPT_VALUE),
            self._metadata('0_old_not_exempt', 'Standard retention'),
        ])
        entries = self._entries()
        Kaltura._set_retention_flags(instance, entries)
        flags = {e['id']: (e['isPastRetentionCutoff'], e['isToBeRecycled']) for e in entries}
        assert flags == {
            '0_recent': (False, False),
            '0_old_exempt': (True, False),
            '0_old_not_exempt': (True, True),
            '0_old_no_metadata': (True, True),  # No metadata record means not exempt.
        }

    def test_metadata_queried_only_for_entries_past_cutoff(self, app):
        app.config['KALTURA_RETENTION_METADATA_PROFILE_ID'] = 123
        instance = self._kaltura([])
        Kaltura._set_retention_flags(instance, self._entries())
        metadata_filter = instance.client.metadata.metadata.list.call_args.kwargs['filter']
        assert metadata_filter.objectIdIn == '0_old_exempt,0_old_not_exempt,0_old_no_metadata'
        assert metadata_filter.metadataProfileIdEqual == 123
        assert metadata_filter.metadataObjectTypeEqual == '1'

    def test_no_metadata_query_when_nothing_past_cutoff(self, app):
        instance = self._kaltura([])
        entries = [self._entries()[0]]
        Kaltura._set_retention_flags(instance, entries)
        instance.client.metadata.metadata.list.assert_not_called()
        assert entries[0]['isToBeRecycled'] is False

    def test_metadata_requests_are_batched(self, app, monkeypatch):
        app.config['KALTURA_RETENTION_METADATA_PROFILE_ID'] = 123
        monkeypatch.setattr(kaltura, 'DEFAULT_KALTURA_PAGE_SIZE', 2)
        instance = self._kaltura([])
        Kaltura._get_retention_exempt_entry_ids(instance, ['0_a', '0_b', '0_c'])
        batches = [c.kwargs['filter'].objectIdIn for c in instance.client.metadata.metadata.list.call_args_list]
        assert batches == ['0_a,0_b', '0_c']

    def test_profile_is_optional(self, app):
        app.config['KALTURA_RETENTION_METADATA_PROFILE_ID'] = None
        instance = self._kaltura([self._metadata('0_a', kaltura.RETENTION_EXEMPT_VALUE)])
        assert Kaltura._get_retention_exempt_entry_ids(instance, ['0_a']) == {'0_a'}
        metadata_filter = instance.client.metadata.metadata.list.call_args.kwargs['filter']
        assert metadata_filter.metadataProfileIdEqual is NotImplemented
        assert metadata_filter.objectIdIn == '0_a'
        assert metadata_filter.metadataObjectTypeEqual == '1'

    def test_other_profiles_without_the_retention_field_are_ignored(self, app):
        app.config['KALTURA_RETENTION_METADATA_PROFILE_ID'] = None
        other = KalturaMetadata(objectId='0_a', xml='<metadata><Topic>Physics</Topic></metadata>')
        assert Kaltura._get_retention_exempt_entry_ids(self._kaltura([other]), ['0_a']) == set()

    def test_exempt_value_must_match_exactly(self, app):
        app.config['KALTURA_RETENTION_METADATA_PROFILE_ID'] = 123
        instance = self._kaltura([self._metadata('0_a', 'exempt from standard retention policy')])
        assert Kaltura._get_retention_exempt_entry_ids(instance, ['0_a']) == set()

    def test_sample_metadata_response_xml(self):
        xml = f'<metadata><RetentionStatus>{kaltura.RETENTION_EXEMPT_VALUE}</RetentionStatus></metadata>'
        assert kaltura._get_retention_status(KalturaMetadata(objectId='1_8bo58dcr', xml=xml)) == kaltura.RETENTION_EXEMPT_VALUE

    def test_unparseable_xml_is_not_exempt(self, app):
        assert kaltura._get_retention_status(KalturaMetadata(objectId='0_a', xml='<metadata>')) is None

    def test_xml_with_entity_declarations_is_not_exempt(self, app):
        xml = '<!DOCTYPE metadata [<!ENTITY x "y">]><metadata><RetentionStatus>&x;</RetentionStatus></metadata>'
        assert kaltura._get_retention_status(KalturaMetadata(objectId='0_a', xml=xml)) is None


class TestAuditTrail:

    @staticmethod
    def _record(created_at, changes):
        items = [KalturaAuditTrailChangeItem(descriptor=d, oldValue=o, newValue=n) for d, o, n in changes]
        return KalturaAuditTrail(createdAt=created_at, data=KalturaAuditTrailChangeInfo(changedItems=items))

    def test_probe_when_accessible(self):
        instance = MagicMock()
        instance.client.audit.auditTrail.list.return_value = _page([], total_count=42)
        assert Kaltura.probe_audit_trail.__wrapped__(instance) == {'accessible': True, 'totalCount': 42}
        call = instance.client.audit.auditTrail.list.call_args.kwargs
        assert call['filter'].auditObjectTypeEqual == 'entry'
        assert call['pager'].pageSize == 1

    def test_probe_when_refused(self):
        instance = MagicMock()
        instance.client.audit.auditTrail.list.side_effect = KalturaException('Service forbidden', 'SERVICE_FORBIDDEN')
        result = Kaltura.probe_audit_trail.__wrapped__(instance)
        assert result == {'accessible': False, 'error': 'SERVICE_FORBIDDEN: Service forbidden'}

    def test_probe_returns_no_audit_data(self):
        instance = MagicMock()
        instance.client.audit.auditTrail.list.return_value = _page([self._record(1, [('displayInSearch', '1', '-2')])])
        assert set(Kaltura.probe_audit_trail.__wrapped__(instance)) == {'accessible', 'totalCount'}

    def test_only_display_in_search_changes_are_returned(self):
        instance = MagicMock()
        instance.client.audit.auditTrail.list.return_value = _page([
            self._record(100, [('name', 'Old name', 'New name'), ('displayInSearch', '1', '-2')]),
            self._record(200, [('tags', 'a', 'b')]),
            self._record(300, [('displayInSearch', '-2', '1')]),
        ])
        changes = Kaltura.get_display_in_search_changes.__wrapped__(instance, '0_abc')
        assert changes == [
            {'createdAt': 100, 'newValue': '-2', 'oldValue': '1'},
            {'createdAt': 300, 'newValue': '1', 'oldValue': '-2'},
        ]
        audit_filter = instance.client.audit.auditTrail.list.call_args.kwargs['filter']
        assert audit_filter.objectIdEqual == '0_abc'
        assert audit_filter.orderBy == '+createdAt'

    def test_records_without_change_info_are_skipped(self):
        instance = MagicMock()
        instance.client.audit.auditTrail.list.return_value = _page([KalturaAuditTrail(createdAt=100)])
        assert Kaltura.get_display_in_search_changes.__wrapped__(instance, '0_abc') == []

    def test_mocked_when_pytest(self, app):
        assert Kaltura().probe_audit_trail()['accessible'] is False
        assert Kaltura().get_display_in_search_changes('0_abc') == []


class TestCategoryExemption:

    @staticmethod
    def _kaltura(category_entries):
        instance = TestRetentionFlags._kaltura([])
        instance.client.categoryEntry.list.return_value = _page(category_entries)
        return instance

    @staticmethod
    def _category_entry(entry_id, category_id=11):
        return KalturaCategoryEntry(categoryId=category_id, entryId=entry_id)

    @pytest.fixture(autouse=True)
    def _reset_config(self, app):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = []
        app.config.pop('KALTURA_RETENTION_EXEMPT_CATEGORIES', None)
        app.config['KALTURA_RETENTION_METADATA_PROFILE_ID'] = None

    def test_entries_in_exempt_categories(self, app):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = [11, 12]
        instance = self._kaltura([self._category_entry('0_a')])
        assert Kaltura._get_category_exempt_entry_ids(instance, ['0_a', '0_b']) == {'0_a'}
        entry_filter = instance.client.categoryEntry.list.call_args.kwargs['filter']
        assert entry_filter.categoryIdIn == '11,12'
        assert entry_filter.entryIdIn == '0_a,0_b'
        assert entry_filter.statusEqual == 2  # Only active category entries count; not pending or rejected.

    def test_categories_are_not_looked_up_by_name(self, app):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = [11]
        instance = self._kaltura([])
        Kaltura._get_category_exempt_entry_ids(instance, ['0_a'])
        instance.client.category.list.assert_not_called()

    def test_ids_may_be_configured_as_strings(self, app):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = ['11']
        instance = self._kaltura([])
        Kaltura._get_category_exempt_entry_ids(instance, ['0_a'])
        assert instance.client.categoryEntry.list.call_args.kwargs['filter'].categoryIdIn == '11'

    def test_nothing_queried_when_no_categories_configured(self):
        instance = self._kaltura([])
        assert Kaltura._get_category_exempt_entry_ids(instance, ['0_a']) == set()
        instance.client.categoryEntry.list.assert_not_called()

    def test_nothing_queried_when_no_entries(self, app):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = [11]
        instance = self._kaltura([])
        assert Kaltura._get_category_exempt_entry_ids(instance, []) == set()
        instance.client.categoryEntry.list.assert_not_called()

    @pytest.mark.parametrize('value', [['Archive>Keep'], 11, [None]])
    def test_invalid_ids_are_rejected(self, app, value):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = value
        with pytest.raises(RuntimeError, match='KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'):
            Kaltura._get_category_exempt_entry_ids(self._kaltura([]), ['0_a'])

    def test_obsolete_name_setting_is_rejected(self, app):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORIES'] = ['Archive>Keep']
        with pytest.raises(RuntimeError, match='obsolete'):
            Kaltura._get_category_exempt_entry_ids(self._kaltura([]), ['0_a'])

    def test_entry_in_several_exempt_categories_is_returned_once(self, app):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = [11, 12]
        instance = self._kaltura([self._category_entry('0_a', 11), self._category_entry('0_a', 12)])
        assert Kaltura._get_category_exempt_entry_ids(instance, ['0_a']) == {'0_a'}

    def test_entries_are_batched(self, app, monkeypatch):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = [11]
        monkeypatch.setattr(kaltura, 'DEFAULT_KALTURA_PAGE_SIZE', 2)
        instance = self._kaltura([])
        Kaltura._get_category_exempt_entry_ids(instance, ['0_a', '0_b', '0_c'])
        batches = [c.kwargs['filter'].entryIdIn for c in instance.client.categoryEntry.list.call_args_list]
        assert batches == ['0_a,0_b', '0_c']

    def test_flags_record_exemption_source(self, app):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = [11]
        instance = self._kaltura([self._category_entry('0_old_not_exempt')])
        instance.client.metadata.metadata.list.return_value = _page([
            TestRetentionFlags._metadata('0_old_exempt', kaltura.RETENTION_EXEMPT_VALUE),
        ])
        entries = TestRetentionFlags._entries()
        Kaltura._set_retention_flags(instance, entries)
        by_id = {e['id']: (e['retentionExemption'], e['isToBeRecycled']) for e in entries}
        assert by_id == {
            '0_recent': (None, False),
            '0_old_exempt': ('metadata', False),
            '0_old_not_exempt': ('category', False),
            '0_old_no_metadata': (None, True),
        }

    def test_category_queried_only_for_entries_not_already_exempt_by_metadata(self, app):
        app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS'] = [11]
        instance = self._kaltura([])
        instance.client.metadata.metadata.list.return_value = _page([
            TestRetentionFlags._metadata('0_old_exempt', kaltura.RETENTION_EXEMPT_VALUE),
        ])
        Kaltura._set_retention_flags(instance, TestRetentionFlags._entries())
        assert instance.client.categoryEntry.list.call_args.kwargs['filter'].entryIdIn == '0_old_not_exempt,0_old_no_metadata'


class TestGetCategoriesForEntries:

    @staticmethod
    def _kaltura(category_entries, categories):
        instance = MagicMock()
        instance.client.categoryEntry.list.return_value = _page(category_entries)
        instance.client.category.list.return_value = _page(categories)
        return instance

    @staticmethod
    def _category(id_, full_name, full_ids=None):
        return KalturaCategory(id=id_, fullName=full_name, fullIds=full_ids or str(id_))

    def test_categories_by_entry(self):
        instance = self._kaltura(
            [
                KalturaCategoryEntry(entryId='0_a', categoryId=11),
                KalturaCategoryEntry(entryId='0_a', categoryId=12),
                KalturaCategoryEntry(entryId='0_b', categoryId=11),
            ],
            [self._category(11, 'Canvas>site>channels>1234', '1>2>3>11'), self._category(12, 'Course Capture')],
        )
        result = Kaltura._get_categories_for_entries(instance, ['0_a', '0_b', '0_c'])
        canvas = {'fullIds': '1>2>3>11', 'fullName': 'Canvas>site>channels>1234', 'id': 11}
        common = {'fullIds': '12', 'fullName': 'Course Capture', 'id': 12}
        assert result == {'0_a': [canvas, common], '0_b': [canvas], '0_c': []}

    def test_only_active_memberships_are_requested(self):
        instance = self._kaltura([], [])
        Kaltura._get_categories_for_entries(instance, ['0_a'])
        entry_filter = instance.client.categoryEntry.list.call_args.kwargs['filter']
        assert entry_filter.entryIdIn == '0_a'
        assert entry_filter.statusEqual == 2

    def test_category_details_are_looked_up_once_per_category(self):
        instance = self._kaltura(
            [KalturaCategoryEntry(entryId='0_a', categoryId=11), KalturaCategoryEntry(entryId='0_b', categoryId=11)],
            [self._category(11, 'Canvas>site>channels>1234')],
        )
        Kaltura._get_categories_for_entries(instance, ['0_a', '0_b'])
        assert instance.client.category.list.call_args.kwargs['filter'].idIn == '11'
        assert instance.client.category.list.call_count == 1

    def test_unresolved_category_is_omitted(self):
        instance = self._kaltura([KalturaCategoryEntry(entryId='0_a', categoryId=99)], [])
        assert Kaltura._get_categories_for_entries(instance, ['0_a']) == {'0_a': []}

    def test_no_entries_means_no_requests(self):
        instance = self._kaltura([], [])
        assert Kaltura._get_categories_for_entries(instance, []) == {}
        instance.client.categoryEntry.list.assert_not_called()
        instance.client.category.list.assert_not_called()

    def test_entries_are_batched(self, monkeypatch):
        monkeypatch.setattr(kaltura, 'DEFAULT_KALTURA_PAGE_SIZE', 2)
        instance = self._kaltura([], [])
        Kaltura._get_categories_for_entries(instance, ['0_a', '0_b', '0_c'])
        batches = [c.kwargs['filter'].entryIdIn for c in instance.client.categoryEntry.list.call_args_list]
        assert batches == ['0_a,0_b', '0_c']


class TestPublications:

    @staticmethod
    def _category(full_name, full_ids=None, id_=1):
        return {'fullIds': full_ids, 'fullName': full_name, 'id': id_}

    @pytest.fixture(autouse=True)
    def _media_space_url(self, app):
        app.config['KALTURA_MEDIA_SPACE_URL'] = 'https://mediaspace.example.com'

    def test_canvas_site(self):
        publications = kaltura._get_publications([self._category('Canvas>site>channels>1234')])
        assert publications == [{'canvasSiteId': '1234', 'type': 'canvasSite'}]

    def test_canvas_site_subcategory(self):
        publications = kaltura._get_publications([self._category('Canvas>site>channels>1234>InContext')])
        assert publications == [{'canvasSiteId': '1234', 'type': 'canvasSite'}]

    def test_canvas_site_and_its_subcategory_count_once(self):
        publications = kaltura._get_publications([
            self._category('Canvas>site>channels>1234'),
            self._category('Canvas>site>channels>1234>InContext'),
        ])
        assert publications == [{'canvasSiteId': '1234', 'type': 'canvasSite'}]

    def test_several_canvas_sites_in_numeric_order(self):
        publications = kaltura._get_publications([self._category('Canvas>site>channels>20'), self._category('Canvas>site>channels>3')])
        assert [p['canvasSiteId'] for p in publications] == ['3', '20']

    def test_mediaspace_channel(self):
        category = self._category('MediaSpace>site>channels>LET-DevOps-Classrooms', '148587441>148587521>148587581>261581682')
        assert kaltura._get_publications([category]) == [{
            'channelId': 261581682,
            'name': 'LET-DevOps-Classrooms',
            'type': 'mediaSpaceChannel',
            'url': 'https://mediaspace.example.com/channel/LET-DevOps-Classrooms/261581682',
        }]

    def test_mediaspace_channel_subcategory_resolves_to_the_channel(self):
        category = self._category('MediaSpace>site>channels>Physics>Lectures', '1>2>3>40>41', id_=41)
        publications = kaltura._get_publications([category])
        assert [(p['channelId'], p['name']) for p in publications] == [(40, 'Physics')]

    def test_mediaspace_channel_and_its_subcategory_count_once(self):
        publications = kaltura._get_publications([
            self._category('MediaSpace>site>channels>Physics', '1>2>3>40', id_=40),
            self._category('MediaSpace>site>channels>Physics>Lectures', '1>2>3>40>41', id_=41),
        ])
        assert len(publications) == 1

    def test_mediaspace_channel_with_inconsistent_ids_is_skipped(self, caplog):
        with caplog.at_level('WARNING'):
            assert kaltura._get_publications([self._category('MediaSpace>site>channels>Physics', '1>2')]) == []
        assert 'inconsistent' in caplog.text

    @pytest.mark.parametrize('full_name', [
        'Course Capture',
        'Canvas',
        'Canvas>site',
        'Canvas>site>channels',  # The parent of all Canvas sites, not a site.
        'MediaSpace>site>channels',
        'Canvas>site>other>1234',
        'MediaSpace>site>galleries>Physics',
        'canvas>site>channels>1234',  # Full names are case-sensitive.
        'Canvas>site>channels>not-a-site-id',
        'Canvas>site>channels>12ab',
        'Canvas>site>channels>\u0663\u0664',  # Non-ASCII digits are not site IDs.
        'Other>Canvas>site>channels>1234',
        None,
        '',
    ])
    def test_other_categories_are_ignored(self, full_name):
        assert kaltura._get_publications([self._category(full_name, '1>2>3>4>5>6')]) == []

    def test_canvas_sites_precede_channels_which_are_sorted_by_name(self):
        publications = kaltura._get_publications([
            self._category('MediaSpace>site>channels>beta', '1>2>3>50', id_=50),
            self._category('MediaSpace>site>channels>Alpha', '1>2>3>60', id_=60),
            self._category('Canvas>site>channels>7'),
        ])
        assert [p['type'] for p in publications] == ['canvasSite', 'mediaSpaceChannel', 'mediaSpaceChannel']
        assert [p.get('name') for p in publications[1:]] == ['Alpha', 'beta']

    @pytest.mark.parametrize(('name', 'slug'), [
        ('Physics 101', 'Physics-101'),
        ('Q&A / Review #1', 'Q-A-Review-1'),
        ('100% Fun', '100-Fun'),
        ('Café', 'Caf'),
        ('a/b?c=d', 'a-b-c-d'),
        ('???', 'channel'),
    ])
    def test_channel_url_slug_contains_only_safe_characters(self, name, slug):
        assert kaltura._get_channel_url(5, name) == f'https://mediaspace.example.com/channel/{slug}/5'

    def test_channel_url_tolerates_trailing_slash_in_base_url(self, app):
        app.config['KALTURA_MEDIA_SPACE_URL'] = 'https://mediaspace.example.com/'
        assert kaltura._get_channel_url(5, 'x') == 'https://mediaspace.example.com/channel/x/5'

    def test_get_publications_for_entries(self):
        instance = MagicMock()
        instance._get_categories_for_entries.return_value = {
            '0_a': [self._category('Canvas>site>channels>1234'), self._category('Course Capture')],
            '0_b': [],
        }
        result = Kaltura.get_publications_for_entries.__wrapped__(instance, ['0_a', '0_b'])
        assert result == {'0_a': [{'canvasSiteId': '1234', 'type': 'canvasSite'}], '0_b': []}

    def test_mocked_when_pytest(self, app):
        assert Kaltura().get_publications_for_entries(['0_a']) == {}
