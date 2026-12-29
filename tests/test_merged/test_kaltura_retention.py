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
from contextlib import contextmanager
from datetime import datetime, UTC
from types import SimpleNamespace

from KalturaClient.exceptions import KalturaException
from ripley.externals import canvas
from ripley.externals.kaltura import Kaltura
from ripley.merged.kaltura_retention import get_kaltura_retention_feed
from ripley.merged import kaltura_retention
import pytest
from tests.util import override_config

UID = '1234'


def _feed(uid, **kwargs):
    return get_kaltura_retention_feed(uid, **kwargs)['items']


@contextmanager
def _cutoffs(app, cutoffs):
    """Set the dates on which Kaltura begins to act, each with the margin before it at which users are told to act."""
    with override_config(app, 'KALTURA_CUTOFF_DATES', cutoffs):
        yield


def _ts(year, month, day, hour=12):
    return int(datetime(year, month, day, hour, tzinfo=UTC).timestamp())


def _entry(id_, **kwargs):
    return {
        'createdAt': _ts(2020, 1, 15),
        'entitledUsersEdit': '',
        'id': id_,
        'isInRecycleBin': False,
        'isToBeRecycled': False,
        'lastPlayedAt': None,
        'name': f'Entry {id_}',
        'updatedAt': _ts(2026, 12, 1),
        'userId': UID,
        **kwargs,
    }


def _canvas_site(id_):
    return {'canvasSiteId': str(id_), 'type': 'canvasSite'}


def _channel(id_, name):
    return {'channelId': id_, 'name': name, 'type': 'mediaSpaceChannel', 'url': f'https://ms.example.com/channel/x/{id_}'}


@pytest.fixture
def kaltura(monkeypatch):
    stub = SimpleNamespace(
        entries=[],
        entries_requests=0,
        group_ids=[],
        publications={},
        publication_requests=[],
        retention_period=30,
        retention_period_requests=0,
    )

    def get_publications(self, entry_ids):
        stub.publication_requests.append(list(entry_ids))
        return {entry_id: stub.publications.get(entry_id, []) for entry_id in entry_ids}

    def get_retention_period(self):
        stub.retention_period_requests += 1
        if isinstance(stub.retention_period, Exception):
            raise stub.retention_period
        return stub.retention_period

    monkeypatch.setattr(Kaltura, 'get_group_ids_for_user', lambda *_: stub.group_ids)
    def get_entries(self, uid, group_ids=None):
        stub.entries_requests += 1
        return stub.entries

    monkeypatch.setattr(Kaltura, 'get_entries_for_user', get_entries)
    monkeypatch.setattr(Kaltura, 'get_publications_for_entries', get_publications)
    monkeypatch.setattr(Kaltura, 'get_recycle_bin_retention_period', get_retention_period)
    return stub


@pytest.fixture
def canvas_sites(monkeypatch):
    sites = {}
    requests = []

    def get_course(course_id, **kwargs):
        requests.append(course_id)
        name = sites.get(str(course_id))
        return SimpleNamespace(name=name) if name is not None else None

    monkeypatch.setattr(canvas, 'get_course', get_course)
    return SimpleNamespace(names=sites, requests=requests)


class TestKalturaRetentionFeed:

    def test_only_recycled_or_to_be_recycled_entries(self, app, kaltura, canvas_sites):
        kaltura.entries = [
            _entry('0_plain'),
            _entry('0_binned', isInRecycleBin=True),
            _entry('0_due', isToBeRecycled=True),
        ]
        feed = _feed(UID)
        assert {item['entryId'] for item in feed} == {'0_binned', '0_due'}
        assert len(kaltura.publication_requests) == 1
        assert sorted(kaltura.publication_requests[0]) == ['0_binned', '0_due']

    def test_feed_item(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_due', isToBeRecycled=True, name='Chem 66 Lecture 5', entitledUsersEdit='5678,1234')]
        item = _feed(UID)[0]
        assert set(item) == {'entryId', 'entryName', 'publications', 'roles', 'status', 'takeActionBy'}
        assert item['entryId'] == '0_due'
        assert item['entryName'] == 'Chem 66 Lecture 5'
        assert item['status'] == 'toBeRecycled'
        assert item['roles'] == ['Owner', 'Co-editor']
        assert item['publications'] == []

    def test_in_recycle_bin_takes_precedence_over_to_be_recycled(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_both', isInRecycleBin=True, isToBeRecycled=True)]
        assert _feed(UID)[0]['status'] == 'inRecycleBin'

    def test_no_entries(self, app, kaltura, canvas_sites):
        assert _feed(UID) == []

    def test_default_order_is_take_action_by_then_status_then_name(self, app, kaltura, canvas_sites):
        kaltura.retention_period = 30
        kaltura.entries = [
            _entry('0_due_late', isToBeRecycled=True, lastPlayedAt=_ts(2022, 6, 10), name='B'),
            _entry('0_due_early', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10), name='C'),
            _entry('0_due_same_a', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10), name='a'),
            _entry('0_binned_later', isInRecycleBin=True, updatedAt=_ts(2026, 12, 5), name='Y'),
            _entry('0_binned_earlier', isInRecycleBin=True, updatedAt=_ts(2026, 12, 1), userId='9999', entitledUsersEdit=UID, name='Z'),
            # Takes action by the same day as the two entries above it, as 30 days after 2025-12-11 is 2026-01-10.
            _entry('0_binned_same_day', isInRecycleBin=True, updatedAt=_ts(2025, 12, 11), name='Zz'),
        ]
        items = _feed(UID)
        assert [item['entryId'] for item in items] == [
            '0_binned_same_day',  # Same date as the next two, so status decides, and in the recycle bin comes first.
            '0_due_same_a',  # Same date and status as the next, so name decides.
            '0_due_early',
            '0_due_late',
            '0_binned_earlier',
            '0_binned_later',
        ]
        assert [item['takeActionBy'] for item in items] == ['2026-01-10'] * 3 + ['2026-06-10', '2026-12-31', '2027-01-04']

    def test_undated_items_come_last(self, app, kaltura, canvas_sites):
        # Without a retention period there is no date for entries in the recycle bin.
        kaltura.retention_period = None
        kaltura.entries = [
            _entry('0_binned_a', isInRecycleBin=True, name='A'),
            _entry('0_due', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10), name='B'),
            _entry('0_binned_c', isInRecycleBin=True, name='C'),
        ]
        items = _feed(UID)
        assert [item['entryId'] for item in items] == ['0_due', '0_binned_a', '0_binned_c']
        assert [item['takeActionBy'] for item in items] == ['2026-01-10', None, None]


class TestRoles:

    @staticmethod
    def _roles(kaltura, **entry_kwargs):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True, **entry_kwargs)]
        return _feed(UID)[0]['roles']

    def test_owner(self, app, kaltura, canvas_sites):
        assert self._roles(kaltura, userId=UID) == ['Owner']

    def test_co_editor(self, app, kaltura, canvas_sites):
        assert self._roles(kaltura, userId='9999', entitledUsersEdit='5678,1234') == ['Co-editor']

    def test_owner_and_co_editor(self, app, kaltura, canvas_sites):
        assert self._roles(kaltura, userId=UID, entitledUsersEdit=UID) == ['Owner', 'Co-editor']

    def test_owner_through_group(self, app, kaltura, canvas_sites):
        kaltura.group_ids = ['2262_12345']
        assert self._roles(kaltura, userId='2262_12345') == ['Owner']

    def test_co_editor_through_group(self, app, kaltura, canvas_sites):
        kaltura.group_ids = ['2262_12345']
        assert self._roles(kaltura, userId='9999', entitledUsersEdit='5678,2262_12345') == ['Co-editor']

    def test_matching_ignores_case_and_whitespace(self, app, kaltura, canvas_sites):
        kaltura.group_ids = ['Group-A']
        assert self._roles(kaltura, userId='RecordScheduleGroup', entitledUsersEdit=' 5678 , group-a ') == ['Co-editor']

    def test_neither(self, app, kaltura, canvas_sites):
        assert self._roles(kaltura, userId='RecordScheduleGroup', entitledUsersEdit='5678') == []

    def test_other_users_ids_do_not_match_by_substring(self, app, kaltura, canvas_sites):
        assert self._roles(kaltura, userId='91234', entitledUsersEdit='12345,51234') == []


class TestTakeActionBy:

    @staticmethod
    def _feed_item(kaltura, **entry_kwargs):
        kaltura.entries = [_entry('0_a', **entry_kwargs)]
        return _feed(UID)[0]

    def test_to_be_recycled_is_four_years_after_last_played(self, app, kaltura, canvas_sites):
        # Three and a half years unplayed puts an entry on the list, and the user then has six months.
        item = self._feed_item(kaltura, isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10))
        assert item['takeActionBy'] == '2026-01-10'

    def test_never_played_counts_from_creation(self, app, kaltura, canvas_sites):
        item = self._feed_item(kaltura, isToBeRecycled=True, lastPlayedAt=None, createdAt=_ts(2021, 3, 15))
        assert item['takeActionBy'] == '2025-03-15'

    def test_date_is_local(self, app, kaltura, canvas_sites):
        # 07:30 UTC is still the previous evening in California.
        item = self._feed_item(kaltura, isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10, hour=7) + 1800)
        assert item['takeActionBy'] == '2026-01-09'

    def test_to_be_recycled_co_editor_has_a_date(self, app, kaltura, canvas_sites):
        item = self._feed_item(kaltura, isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10), userId='9999', entitledUsersEdit=UID)
        assert item['takeActionBy'] == '2026-01-10'

    def test_in_recycle_bin_owner_has_a_date(self, app, kaltura, canvas_sites):
        kaltura.retention_period = 30
        item = self._feed_item(kaltura, isInRecycleBin=True, updatedAt=_ts(2026, 12, 1))
        assert item['takeActionBy'] == '2026-12-31'

    def test_in_recycle_bin_co_editor_has_the_same_date_as_the_owner(self, app, kaltura, canvas_sites):
        # Only an owner can restore, so a co-editor's action is to notify the owner, by the same date.
        kaltura.retention_period = 30
        owner = self._feed_item(kaltura, isInRecycleBin=True, updatedAt=_ts(2026, 12, 1))
        co_editor = self._feed_item(kaltura, isInRecycleBin=True, updatedAt=_ts(2026, 12, 1), userId='9999', entitledUsersEdit=UID)
        assert co_editor['roles'] == ['Co-editor']
        assert co_editor['takeActionBy'] == owner['takeActionBy'] == '2026-12-31'

    def test_in_recycle_bin_without_retention_period_has_no_date(self, app, kaltura, canvas_sites):
        kaltura.retention_period = None
        assert self._feed_item(kaltura, isInRecycleBin=True)['takeActionBy'] is None

    def test_retention_period_failure_is_tolerated(self, app, kaltura, canvas_sites):
        kaltura.retention_period = KalturaException('Service forbidden', 'SERVICE_FORBIDDEN')
        item = self._feed_item(kaltura, isInRecycleBin=True)
        assert item['takeActionBy'] is None
        assert item['status'] == 'inRecycleBin'

    def test_retention_period_not_requested_when_nothing_is_in_the_bin(self, app, kaltura, canvas_sites):
        self._feed_item(kaltura, isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10))
        assert kaltura.retention_period_requests == 0


CUSTOMER_CUTOFFS = [{'date': '2027-01-19', 'margin_days': 5}, {'date': '2027-02-18', 'margin_days': 0}]


def _cutoff_dates(app, kaltura, cutoffs):
    """Dates to take action by, with entries calculated to do so on the dates in their ids, and an entry already recycled."""
    kaltura.retention_period = 30
    kaltura.entries = [
        _entry('0_2022_01_10', isToBeRecycled=True, lastPlayedAt=_ts(2018, 1, 10), name='Long overdue'),
        _entry('0_2027_01_10', isToBeRecycled=True, lastPlayedAt=_ts(2023, 1, 10), name='A'),
        _entry('0_2027_01_19', isToBeRecycled=True, lastPlayedAt=_ts(2023, 1, 19), name='B'),
        _entry('0_2027_01_20', isToBeRecycled=True, lastPlayedAt=_ts(2023, 1, 20), name='C'),
        _entry('0_2027_02_18', isToBeRecycled=True, lastPlayedAt=_ts(2023, 2, 18), name='D'),
        _entry('0_2027_02_19', isToBeRecycled=True, lastPlayedAt=_ts(2023, 2, 19), name='E'),
        _entry('0_2027_06_10', isToBeRecycled=True, lastPlayedAt=_ts(2023, 6, 10), name='F'),
        _entry('0_never_played_2027_02_01', isToBeRecycled=True, lastPlayedAt=None, createdAt=_ts(2023, 2, 1), name='G'),
        _entry('0_binned_2027_01_19', isInRecycleBin=True, updatedAt=_ts(2026, 12, 20), name='Binned'),
    ]
    with _cutoffs(app, cutoffs):
        return {item['entryId']: item['takeActionBy'] for item in _feed(UID)}


class TestCutoffDates:

    def test_no_effect_by_default(self, app, kaltura, canvas_sites):
        assert app.config['KALTURA_CUTOFF_DATES'] == []
        dates = _cutoff_dates(app, kaltura, app.config['KALTURA_CUTOFF_DATES'])
        assert dates['0_2022_01_10'] == '2022-01-10'
        assert dates['0_2027_02_18'] == '2027-02-18'

    @pytest.mark.parametrize('cutoffs', [None, [], (), ''])
    def test_none_or_empty_means_no_effect(self, app, kaltura, canvas_sites, cutoffs):
        assert _cutoff_dates(app, kaltura, cutoffs)['0_2022_01_10'] == '2022-01-10'

    def test_dates_before_a_cutoff_are_shown_its_margin_earlier(self, app, kaltura, canvas_sites):
        dates = _cutoff_dates(app, kaltura, [{'date': '2027-01-19', 'margin_days': 5}])
        assert dates['0_2022_01_10'] == '2027-01-14'
        assert dates['0_2027_01_10'] == '2027-01-14'

    def test_a_date_on_the_cutoff_day_is_shown_the_margin_earlier_too(self, app, kaltura, canvas_sites):
        assert _cutoff_dates(app, kaltura, [{'date': '2027-01-19', 'margin_days': 5}])['0_2027_01_19'] == '2027-01-14'

    def test_dates_after_the_last_cutoff_are_unchanged(self, app, kaltura, canvas_sites):
        dates = _cutoff_dates(app, kaltura, [{'date': '2027-01-19', 'margin_days': 5}])
        assert dates['0_2027_01_20'] == '2027-01-20'
        assert dates['0_2027_06_10'] == '2027-06-10'

    def test_margin_defaults_to_zero(self, app, kaltura, canvas_sites):
        assert _cutoff_dates(app, kaltura, [{'date': '2027-01-19'}])['0_2027_01_10'] == '2027-01-19'

    def test_recycled_entries_are_never_changed(self, app, kaltura, canvas_sites):
        # Their date is when Kaltura deletes them, which moving would misstate.
        assert _cutoff_dates(app, kaltura, CUSTOMER_CUTOFFS)['0_binned_2027_01_19'] == '2027-01-19'

    @pytest.mark.parametrize(('cutoff', 'margin_days', 'expected'), [
        ('2027-01-03', 5, '2026-12-29'),  # Across the new year.
        ('2027-03-02', 5, '2027-02-25'),  # Across a month end.
        ('2028-03-02', 5, '2028-02-26'),  # Across a leap day.
        ('2027-01-19', 30, '2026-12-20'),
    ])
    def test_margin_crosses_month_and_year_boundaries(self, app, kaltura, canvas_sites, cutoff, margin_days, expected):
        dates = _cutoff_dates(app, kaltura, [{'date': cutoff, 'margin_days': margin_days}])
        assert dates['0_2022_01_10'] == expected


class TestTwoCutoffDates:
    """Entries unplayed since 2023-01-20 to 2023-02-18 are to take action by 2027-02-18, and older ones by 2027-01-14."""

    def test_the_customers_cutoffs(self, app, kaltura, canvas_sites):
        dates = _cutoff_dates(app, kaltura, CUSTOMER_CUTOFFS)
        assert dates == {
            '0_2022_01_10': '2027-01-14',  # Long overdue, so shown the first cutoff, less its margin.
            '0_2027_01_10': '2027-01-14',
            '0_2027_01_19': '2027-01-14',  # Last played 2023-01-19, the day before the window.
            '0_2027_01_20': '2027-02-18',  # Last played 2023-01-20, the first day of the window.
            '0_2027_02_18': '2027-02-18',  # Last played 2023-02-18, the last day of the window.
            '0_2027_02_19': '2027-02-19',  # Last played 2023-02-19, the day after the window, so unchanged.
            '0_2027_06_10': '2027-06-10',
            '0_never_played_2027_02_01': '2027-02-18',  # Never played, so counted from when it was created.
            '0_binned_2027_01_19': '2027-01-19',
        }

    def test_the_order_in_which_cutoffs_are_configured_is_not_significant(self, app, kaltura, canvas_sites):
        assert _cutoff_dates(app, kaltura, list(reversed(CUSTOMER_CUTOFFS))) == _cutoff_dates(app, kaltura, CUSTOMER_CUTOFFS)

    def test_each_cutoff_has_its_own_margin(self, app, kaltura, canvas_sites):
        dates = _cutoff_dates(app, kaltura, [{'date': '2027-01-19', 'margin_days': 5}, {'date': '2027-02-18', 'margin_days': 3}])
        assert dates['0_2027_01_10'] == '2027-01-14'
        assert dates['0_2027_02_18'] == '2027-02-15'

    def test_tuples_may_be_used_for_the_list(self, app, kaltura, canvas_sites):
        assert _cutoff_dates(app, kaltura, tuple(CUSTOMER_CUTOFFS))['0_2027_01_20'] == '2027-02-18'

    def test_only_the_later_cutoff_catches_everything_before_it(self, app, kaltura, canvas_sites):
        # The start of the window is the day after the earlier cutoff, so without one the later cutoff also takes the older entries.
        dates = _cutoff_dates(app, kaltura, [{'date': '2027-02-18'}])
        assert dates['0_2022_01_10'] == '2027-02-18'
        assert dates['0_2027_01_19'] == '2027-02-18'
        assert dates['0_2027_02_19'] == '2027-02-19'

    def test_entries_shown_the_same_date_sort_by_status_then_name(self, app, kaltura, canvas_sites):
        kaltura.retention_period = 30
        kaltura.entries = [
            _entry('0_b', isToBeRecycled=True, lastPlayedAt=_ts(2023, 2, 1), name='B'),
            _entry('0_a', isToBeRecycled=True, lastPlayedAt=_ts(2023, 1, 25), name='A'),
            _entry('0_binned', isInRecycleBin=True, updatedAt=_ts(2027, 1, 19), name='Z'),  # Deleted 2027-02-18.
        ]
        with _cutoffs(app, CUSTOMER_CUTOFFS):
            items = _feed(UID)
        assert [item['entryId'] for item in items] == ['0_binned', '0_a', '0_b']
        assert {item['takeActionBy'] for item in items} == {'2027-02-18'}


class TestCutoffDatesConfig:

    @staticmethod
    def _feed_with(app, kaltura, cutoffs):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        with _cutoffs(app, cutoffs):
            return _feed(UID)

    @pytest.mark.parametrize('cutoffs', [
        '2027-01-19',
        {'date': '2027-01-19'},
        20270119,
    ])
    def test_must_be_a_list(self, app, kaltura, canvas_sites, cutoffs):
        with pytest.raises(RuntimeError, match='KALTURA_CUTOFF_DATES must be a list'):
            self._feed_with(app, kaltura, cutoffs)

    @pytest.mark.parametrize('item', [
        '2027-01-19',
        ['2027-01-19'],
        {},
        {'margin_days': 5},
        {'date': '2027-01-19', 'margin': 5},  # A misspelt key.
        {'date': '2027-01-19', 'margin_days': 5, 'note': 'extra'},
        None,
    ])
    def test_each_cutoff_must_be_a_dict_of_known_keys_with_a_date(self, app, kaltura, canvas_sites, item):
        with pytest.raises(RuntimeError, match='must be a dict'):
            self._feed_with(app, kaltura, [item])

    @pytest.mark.parametrize('cutoff', [
        'tomorrow',
        '2027-1-19',
        '2027-01-9',
        '20270119',
        '2027-13-01',  # No such month.
        '2027-02-30',  # No such day.
        ' 2027-01-19',
        '',
        20270119,
        None,
    ])
    def test_invalid_dates_are_rejected(self, app, kaltura, canvas_sites, cutoff):
        with pytest.raises(RuntimeError, match="'YYYY-MM-DD'"):
            self._feed_with(app, kaltura, [{'date': cutoff}])

    @pytest.mark.parametrize('margin_days', [-1, 1.5, 'five', '5', True, False, None, [5]])
    def test_invalid_margins_are_rejected(self, app, kaltura, canvas_sites, margin_days):
        with pytest.raises(RuntimeError, match='margin_days'):
            self._feed_with(app, kaltura, [{'date': '2027-01-19', 'margin_days': margin_days}])

    def test_a_date_may_not_appear_twice(self, app, kaltura, canvas_sites):
        with pytest.raises(RuntimeError, match='more than once'):
            self._feed_with(app, kaltura, [{'date': '2027-01-19', 'margin_days': 5}, {'date': '2027-01-19', 'margin_days': 0}])

    def test_a_later_cutoff_may_not_be_shown_before_an_earlier_one(self, app, kaltura, canvas_sites):
        # 2027-02-18 less 40 days is 2027-01-09, which is before the 2027-01-19 of the first cutoff.
        with pytest.raises(RuntimeError, match='must not show a later cutoff date before an earlier one'):
            self._feed_with(app, kaltura, [{'date': '2027-01-19'}, {'date': '2027-02-18', 'margin_days': 40}])

    def test_cutoffs_shown_the_same_date_are_allowed(self, app, kaltura, canvas_sites):
        assert self._feed_with(app, kaltura, [{'date': '2027-01-19'}, {'date': '2027-02-18', 'margin_days': 30}])

    def test_the_obsolete_cutoff_date_setting_is_rejected(self, app, kaltura, canvas_sites, monkeypatch):
        monkeypatch.setitem(app.config, 'KALTURA_CUTOFF_DATE', '2027-01-19')
        with pytest.raises(RuntimeError, match='obsolete'):
            self._feed_with(app, kaltura, [])

    def test_the_obsolete_margin_setting_is_rejected(self, app, kaltura, canvas_sites, monkeypatch):
        monkeypatch.setitem(app.config, 'KALTURA_TAKE_ACTION_BY_MARGIN_DAYS', 5)
        with pytest.raises(RuntimeError, match='obsolete'):
            self._feed_with(app, kaltura, [])

    def test_the_obsolete_settings_are_fine_when_unset(self, app, kaltura, canvas_sites, monkeypatch):
        monkeypatch.setitem(app.config, 'KALTURA_CUTOFF_DATE', None)
        monkeypatch.setitem(app.config, 'KALTURA_TAKE_ACTION_BY_MARGIN_DAYS', None)
        assert self._feed_with(app, kaltura, CUSTOMER_CUTOFFS)


class TestPublications:

    def test_canvas_site_gets_name_and_url(self, app, kaltura, canvas_sites):
        canvas_sites.names['1234'] = '  Chem 66 Fall 2025 '
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        kaltura.publications = {'0_a': [_canvas_site(1234)]}
        publication = _feed(UID)[0]['publications'][0]
        assert publication == {
            'canvasSiteId': '1234',
            'name': 'Chem 66 Fall 2025',
            'type': 'canvasSite',
            'url': f"{app.config['CANVAS_API_URL']}/courses/1234",
        }

    def test_mediaspace_channel_is_unchanged(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        kaltura.publications = {'0_a': [_channel(5, 'Physics')]}
        assert _feed(UID)[0]['publications'] == [_channel(5, 'Physics')]
        assert canvas_sites.requests == []

    def test_canvas_site_name_is_looked_up_once_per_site(self, app, kaltura, canvas_sites):
        canvas_sites.names.update({'1234': 'Chem 66', '5678': 'Chem 22'})
        kaltura.entries = [_entry('0_a', isToBeRecycled=True), _entry('0_b', isInRecycleBin=True)]
        kaltura.publications = {'0_a': [_canvas_site(1234), _canvas_site(5678)], '0_b': [_canvas_site(1234)]}
        _feed(UID)
        assert sorted(canvas_sites.requests) == ['1234', '5678']

    def test_unavailable_canvas_site_gets_a_fallback_name(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        kaltura.publications = {'0_a': [_canvas_site(999)]}
        publication = _feed(UID)[0]['publications'][0]
        assert publication['name'] == 'Canvas site 999'
        assert publication['url'].endswith('/courses/999')

    def test_canvas_names_are_looked_up_only_for_listed_entries(self, app, kaltura, canvas_sites):
        canvas_sites.names['1234'] = 'Chem 66'
        kaltura.entries = [_entry('0_not_listed')]
        kaltura.publications = {'0_not_listed': [_canvas_site(1234)]}
        _feed(UID)
        assert canvas_sites.requests == []

    def test_publications_keep_their_order(self, app, kaltura, canvas_sites):
        canvas_sites.names.update({'3': 'Three', '20': 'Twenty'})
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        kaltura.publications = {'0_a': [_canvas_site(3), _canvas_site(20), _channel(5, 'Alpha')]}
        publications = _feed(UID)[0]['publications']
        assert [p.get('name') for p in publications] == ['Three', 'Twenty', 'Alpha']


class TestPagination:

    @staticmethod
    def _page(**kwargs):
        return get_kaltura_retention_feed(UID, **kwargs)

    @staticmethod
    def _ids(page):
        return [item['entryId'] for item in page['items']]

    def test_first_page(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry(f'0_{n:03}', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 1 + n), name=f'E{n:03}') for n in range(10)]
        page = self._page(limit=4)
        assert self._ids(page) == ['0_000', '0_001', '0_002', '0_003']
        assert (page['total'], page['offset'], page['limit']) == (10, 0, 4)

    def test_following_pages_continue_without_overlap_or_gaps(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry(f'0_{n:03}', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 1 + n), name=f'E{n:03}') for n in range(10)]
        pages = [self._page(offset=offset, limit=4) for offset in (0, 4, 8)]
        assert [len(page['items']) for page in pages] == [4, 4, 2]
        assert [i for page in pages for i in self._ids(page)] == [f'0_{n:03}' for n in range(10)]
        assert {page['total'] for page in pages} == {10}

    def test_offset_beyond_the_end_is_an_empty_page(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        page = self._page(offset=50, limit=50)
        assert page['items'] == []
        assert page['total'] == 1

    def test_no_entries(self, app, kaltura, canvas_sites):
        page = self._page()
        assert (page['items'], page['total']) == ([], 0)

    def test_default_page_size_is_fifty(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry(f'0_{n:03}', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 1) + n, name=f'E{n:03}') for n in range(60)]
        page = self._page()
        assert (len(page['items']), page['total'], page['limit']) == (50, 60, 50)

    def test_publications_are_looked_up_for_the_page_only(self, app, kaltura, canvas_sites):
        canvas_sites.names.update({'1': 'On the page', '2': 'Not on the page'})
        kaltura.entries = [
            _entry('0_a', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10), name='A'),
            _entry('0_b', isToBeRecycled=True, lastPlayedAt=_ts(2022, 2, 10), name='B'),
        ]
        kaltura.publications = {'0_a': [_canvas_site(1)], '0_b': [_canvas_site(2)]}
        page = self._page(limit=1)
        assert kaltura.publication_requests == [['0_a']]
        assert canvas_sites.requests == ['1']
        assert page['items'][0]['publications'][0]['name'] == 'On the page'

    def test_items_in_a_page_have_publications(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        kaltura.publications = {'0_a': [_channel(5, 'Physics')]}
        assert self._page()['items'][0]['publications'] == [_channel(5, 'Physics')]


class TestSorting:

    @staticmethod
    def _ids(**kwargs):
        return [item['entryId'] for item in _feed(UID, **kwargs)]

    @staticmethod
    def _dated_entries(kaltura):
        kaltura.retention_period = 30
        kaltura.entries = [
            _entry('0_a', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10), name='Aa'),  # 2026-01-10
            _entry('0_b', isToBeRecycled=True, lastPlayedAt=_ts(2022, 6, 10), name='Bb'),  # 2026-06-10
            _entry('0_c', isInRecycleBin=True, updatedAt=_ts(2026, 12, 1), name='Cc'),  # 2026-12-31
            _entry('0_e', isInRecycleBin=True, updatedAt=_ts(2025, 12, 11), name='Ee'),  # 2026-01-10
        ]

    def test_by_date_ascending_is_the_default(self, app, kaltura, canvas_sites):
        self._dated_entries(kaltura)
        assert self._ids() == ['0_e', '0_a', '0_b', '0_c']
        assert self._ids(sort_key='takeActionBy') == ['0_e', '0_a', '0_b', '0_c']

    def test_by_date_descending(self, app, kaltura, canvas_sites):
        self._dated_entries(kaltura)
        # Entries with the same date stay in status order, recycle bin first, whichever way the dates are sorted.
        assert self._ids(descending=True) == ['0_c', '0_b', '0_e', '0_a']

    def test_by_status_ascending(self, app, kaltura, canvas_sites):
        self._dated_entries(kaltura)
        assert self._ids(sort_key='status') == ['0_e', '0_c', '0_a', '0_b']

    def test_by_status_descending(self, app, kaltura, canvas_sites):
        self._dated_entries(kaltura)
        assert self._ids(sort_key='status', descending=True) == ['0_a', '0_b', '0_e', '0_c']

    @pytest.mark.parametrize('descending', [False, True])
    def test_undated_entries_come_last_whichever_way_dates_are_sorted(self, app, kaltura, canvas_sites, descending):
        kaltura.retention_period = None
        kaltura.entries = [
            _entry('0_binned_a', isInRecycleBin=True, name='A'),
            _entry('0_due_early', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10), name='B'),
            _entry('0_due_late', isToBeRecycled=True, lastPlayedAt=_ts(2022, 6, 10), name='C'),
            _entry('0_binned_d', isInRecycleBin=True, name='D'),
        ]
        expected_dated = ['0_due_late', '0_due_early'] if descending else ['0_due_early', '0_due_late']
        assert self._ids(descending=descending) == expected_dated + ['0_binned_a', '0_binned_d']

    def test_sorting_applies_before_the_page_is_taken(self, app, kaltura, canvas_sites):
        self._dated_entries(kaltura)
        page = get_kaltura_retention_feed(UID, limit=2, descending=True)
        assert [item['entryId'] for item in page['items']] == ['0_c', '0_b']
        page = get_kaltura_retention_feed(UID, offset=2, limit=2, descending=True)
        assert [item['entryId'] for item in page['items']] == ['0_e', '0_a']


class TestCaching:

    @pytest.fixture
    def cache(self, monkeypatch):
        store = {}

        def cache_dict_object(key, value, expire_seconds=None):
            store[key] = value

        monkeypatch.setattr(kaltura_retention, 'fetch_cached_dict_object', store.get)
        monkeypatch.setattr(kaltura_retention, 'cache_dict_object', cache_dict_object)
        return store

    def test_listed_entries_are_worked_out_once_while_paging(self, app, kaltura, canvas_sites, cache):
        kaltura.entries = [_entry(f'0_{n}', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 1 + n), name=f'E{n}') for n in range(5)]
        first = get_kaltura_retention_feed(UID, limit=2)
        second = get_kaltura_retention_feed(UID, offset=2, limit=2)
        assert kaltura.entries_requests == 1
        assert [i['entryId'] for i in first['items'] + second['items']] == ['0_0', '0_1', '0_2', '0_3']

    def test_cached_feed_is_sorted_afresh_for_each_request(self, app, kaltura, canvas_sites, cache):
        kaltura.entries = [_entry(f'0_{n}', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 1 + n), name=f'E{n}') for n in range(3)]
        ascending = [i['entryId'] for i in _feed(UID)]
        descending = [i['entryId'] for i in _feed(UID, descending=True)]
        assert kaltura.entries_requests == 1
        assert descending == list(reversed(ascending))

    def test_publications_are_not_cached_with_the_feed(self, app, kaltura, canvas_sites, cache):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        _feed(UID)
        cached = next(iter(cache.values()))['items']
        assert 'publications' not in cached[0]
        _feed(UID, offset=0)
        assert kaltura.publication_requests == [['0_a'], ['0_a']]

    def test_each_user_has_their_own_cached_feed(self, app, kaltura, canvas_sites, cache):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True, userId='1234')]
        _feed('1234')
        kaltura.entries = []
        assert _feed('5678') == []
        assert kaltura.entries_requests == 2
        assert [item['entryId'] for item in _feed('1234')] == ['0_a']

    def test_an_empty_feed_is_cached_too(self, app, kaltura, canvas_sites, cache):
        _feed(UID)
        _feed(UID)
        assert kaltura.entries_requests == 1

    def test_feed_is_worked_out_afresh_when_the_cache_is_empty(self, app, kaltura, canvas_sites, cache):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        _feed(UID)
        cache.clear()
        _feed(UID)
        assert kaltura.entries_requests == 2

    def test_cache_lifetime_defaults_to_ten_minutes(self, app):
        assert app.config['KALTURA_RETENTION_FEED_CACHE_SECONDS'] == 600


class TestCacheLifetimeConfig:

    @pytest.fixture
    def cache_calls(self, monkeypatch):
        calls = SimpleNamespace(reads=[], writes=[])

        def fetch_cached_dict_object(key):
            calls.reads.append(key)

        def cache_dict_object(key, value, expire_seconds=None):
            calls.writes.append((key, expire_seconds))

        monkeypatch.setattr(kaltura_retention, 'fetch_cached_dict_object', fetch_cached_dict_object)
        monkeypatch.setattr(kaltura_retention, 'cache_dict_object', cache_dict_object)
        return calls

    def test_configured_lifetime_is_used(self, app, kaltura, canvas_sites, cache_calls):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        with override_config(app, 'KALTURA_RETENTION_FEED_CACHE_SECONDS', 7200):
            _feed(UID)
        assert cache_calls.writes == [(f'kaltura_retention_feed_{UID}', 7200)]

    def test_default_lifetime_is_used_when_not_overridden(self, app, kaltura, canvas_sites, cache_calls):
        _feed(UID)
        assert cache_calls.writes == [(f'kaltura_retention_feed_{UID}', 600)]

    @pytest.mark.parametrize('seconds', [0, None])
    def test_zero_or_none_means_no_caching_rather_than_caching_forever(self, app, kaltura, canvas_sites, cache_calls, seconds):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        with override_config(app, 'KALTURA_RETENTION_FEED_CACHE_SECONDS', seconds):
            _feed(UID)
            _feed(UID)
        assert (cache_calls.reads, cache_calls.writes) == ([], [])
        assert kaltura.entries_requests == 2
