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
from datetime import datetime, UTC
from types import SimpleNamespace

from KalturaClient.exceptions import KalturaException
from ripley.externals import canvas
from ripley.externals.kaltura import Kaltura
from ripley.merged.kaltura_retention import get_kaltura_retention_feed
import pytest

UID = '1234'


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
    monkeypatch.setattr(Kaltura, 'get_entries_for_user', lambda *_: stub.entries)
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
        feed = get_kaltura_retention_feed(UID)
        assert {item['entryId'] for item in feed} == {'0_binned', '0_due'}
        assert kaltura.publication_requests == [['0_binned', '0_due']]

    def test_feed_item(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_due', isToBeRecycled=True, name='Chem 66 Lecture 5', entitledUsersEdit='5678,1234')]
        item = get_kaltura_retention_feed(UID)[0]
        assert set(item) == {'entryId', 'entryName', 'publications', 'roles', 'status', 'takeActionBy'}
        assert item['entryId'] == '0_due'
        assert item['entryName'] == 'Chem 66 Lecture 5'
        assert item['status'] == 'toBeRecycled'
        assert item['roles'] == ['Owner', 'Co-editor']
        assert item['publications'] == []

    def test_in_recycle_bin_takes_precedence_over_to_be_recycled(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_both', isInRecycleBin=True, isToBeRecycled=True)]
        assert get_kaltura_retention_feed(UID)[0]['status'] == 'inRecycleBin'

    def test_no_entries(self, app, kaltura, canvas_sites):
        assert get_kaltura_retention_feed(UID) == []

    def test_default_order_is_status_then_take_action_by_then_name(self, app, kaltura, canvas_sites):
        kaltura.entries = [
            _entry('0_due_late', isToBeRecycled=True, lastPlayedAt=_ts(2022, 6, 10), name='B'),
            _entry('0_due_early', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10), name='C'),
            _entry('0_due_same_a', isToBeRecycled=True, lastPlayedAt=_ts(2022, 1, 10), name='a'),
            _entry('0_binned_later', isInRecycleBin=True, updatedAt=_ts(2026, 12, 5), name='Y'),
            _entry('0_binned_earlier', isInRecycleBin=True, updatedAt=_ts(2026, 12, 1), userId='9999', entitledUsersEdit=UID, name='Z'),
        ]
        ids = [item['entryId'] for item in get_kaltura_retention_feed(UID)]
        assert ids == ['0_binned_earlier', '0_binned_later', '0_due_same_a', '0_due_early', '0_due_late']


class TestRoles:

    @staticmethod
    def _roles(kaltura, **entry_kwargs):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True, **entry_kwargs)]
        return get_kaltura_retention_feed(UID)[0]['roles']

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
        return get_kaltura_retention_feed(UID)[0]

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


class TestPublications:

    def test_canvas_site_gets_name_and_url(self, app, kaltura, canvas_sites):
        canvas_sites.names['1234'] = '  Chem 66 Fall 2025 '
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        kaltura.publications = {'0_a': [_canvas_site(1234)]}
        publication = get_kaltura_retention_feed(UID)[0]['publications'][0]
        assert publication == {
            'canvasSiteId': '1234',
            'name': 'Chem 66 Fall 2025',
            'type': 'canvasSite',
            'url': f"{app.config['CANVAS_API_URL']}/courses/1234",
        }

    def test_mediaspace_channel_is_unchanged(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        kaltura.publications = {'0_a': [_channel(5, 'Physics')]}
        assert get_kaltura_retention_feed(UID)[0]['publications'] == [_channel(5, 'Physics')]
        assert canvas_sites.requests == []

    def test_canvas_site_name_is_looked_up_once_per_site(self, app, kaltura, canvas_sites):
        canvas_sites.names.update({'1234': 'Chem 66', '5678': 'Chem 22'})
        kaltura.entries = [_entry('0_a', isToBeRecycled=True), _entry('0_b', isInRecycleBin=True)]
        kaltura.publications = {'0_a': [_canvas_site(1234), _canvas_site(5678)], '0_b': [_canvas_site(1234)]}
        get_kaltura_retention_feed(UID)
        assert sorted(canvas_sites.requests) == ['1234', '5678']

    def test_unavailable_canvas_site_gets_a_fallback_name(self, app, kaltura, canvas_sites):
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        kaltura.publications = {'0_a': [_canvas_site(999)]}
        publication = get_kaltura_retention_feed(UID)[0]['publications'][0]
        assert publication['name'] == 'Canvas site 999'
        assert publication['url'].endswith('/courses/999')

    def test_canvas_names_are_looked_up_only_for_listed_entries(self, app, kaltura, canvas_sites):
        canvas_sites.names['1234'] = 'Chem 66'
        kaltura.entries = [_entry('0_not_listed')]
        kaltura.publications = {'0_not_listed': [_canvas_site(1234)]}
        get_kaltura_retention_feed(UID)
        assert canvas_sites.requests == []

    def test_publications_keep_their_order(self, app, kaltura, canvas_sites):
        canvas_sites.names.update({'3': 'Three', '20': 'Twenty'})
        kaltura.entries = [_entry('0_a', isToBeRecycled=True)]
        kaltura.publications = {'0_a': [_canvas_site(3), _canvas_site(20), _channel(5, 'Alpha')]}
        publications = get_kaltura_retention_feed(UID)[0]['publications']
        assert [p.get('name') for p in publications] == ['Three', 'Twenty', 'Alpha']
