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

from KalturaClient.exceptions import KalturaException
import pytest
import requests_mock
from ripley.externals.kaltura import Kaltura
from tests.util import register_canvas_uris

teacher_uid = '30000'
canvas_site_id = '8876542'


def _entry(**kwargs):
    return {
        'createdAt': int(datetime(2020, 1, 15, tzinfo=UTC).timestamp()),
        'entitledUsersEdit': '',
        'id': '0_abc',
        'isInRecycleBin': False,
        'isToBeRecycled': True,
        'lastPlayedAt': int(datetime(2022, 1, 10, 12, tzinfo=UTC).timestamp()),
        'name': 'Chem 66 Lecture 5',
        'updatedAt': int(datetime(2026, 12, 1, tzinfo=UTC).timestamp()),
        'userId': teacher_uid,
        **kwargs,
    }


class TestKalturaRetentionStatus:

    @staticmethod
    def _api_get_retention_status(client, query='', expected_status_code=200):
        response = client.get(f'/api/kaltura/retention_status{query}')
        assert response.status_code == expected_status_code
        return response.json

    @staticmethod
    def _login(app, fake_auth, m):
        register_canvas_uris(app, {
            'account': ['get_admins'],
            'course': [f'get_by_id_{canvas_site_id}', f'get_enrollments_{canvas_site_id}_4567890'],
            'user': [f'profile_{teacher_uid}'],
        }, m)
        fake_auth.login(canvas_site_id=canvas_site_id, uid=teacher_uid)

    @staticmethod
    def _stub_kaltura(monkeypatch, entries, publications=None, uids_requested=None):
        def get_entries(self, uid, group_ids=None):
            if uids_requested is not None:
                uids_requested.append(uid)
            return entries

        def get_publications(self, entry_ids):
            return {entry_id: (publications or {}).get(entry_id, []) for entry_id in entry_ids}

        monkeypatch.setattr(Kaltura, 'get_group_ids_for_user', lambda *_: [])
        monkeypatch.setattr(Kaltura, 'get_entries_for_user', get_entries)
        monkeypatch.setattr(Kaltura, 'get_publications_for_entries', get_publications)
        monkeypatch.setattr(Kaltura, 'get_recycle_bin_retention_period', lambda *_: 30)

    def test_anonymous(self, client):
        """Denies anonymous user."""
        self._api_get_retention_status(client, expected_status_code=401)

    def test_feed(self, client, app, fake_auth, monkeypatch):
        """Returns the user's recordings, with Canvas site names merged in."""
        publications = {'0_abc': [{'canvasSiteId': canvas_site_id, 'type': 'canvasSite'}]}
        self._stub_kaltura(monkeypatch, [_entry(), _entry(id='0_plain', isToBeRecycled=False)], publications)
        with requests_mock.Mocker() as m:
            self._login(app, fake_auth, m)
            response = self._api_get_retention_status(client)
        assert (response['total'], response['offset'], response['limit']) == (1, 0, 50)
        assert len(response['items']) == 1
        item = response['items'][0]
        assert item['entryId'] == '0_abc'
        assert item['entryName'] == 'Chem 66 Lecture 5'
        assert item['status'] == 'toBeRecycled'
        assert item['roles'] == ['Owner']
        assert item['takeActionBy'] == '2026-01-10'
        assert item['publications'][0]['canvasSiteId'] == canvas_site_id
        assert item['publications'][0]['name'].startswith('Voix Ambigu')
        assert item['publications'][0]['url'].endswith(f'/courses/{canvas_site_id}')

    def test_feed_is_always_for_the_logged_in_user(self, client, app, fake_auth, monkeypatch):
        """Ignores any user named in the request."""
        uids_requested = []
        self._stub_kaltura(monkeypatch, [], uids_requested=uids_requested)
        with requests_mock.Mocker() as m:
            self._login(app, fake_auth, m)
            response = client.get('/api/kaltura/retention_status?uid=10000')
        assert response.status_code == 200
        assert uids_requested == [teacher_uid]

    def test_empty_feed(self, client, app, fake_auth, monkeypatch):
        """Returns an empty page if the user has nothing to show."""
        self._stub_kaltura(monkeypatch, [])
        with requests_mock.Mocker() as m:
            self._login(app, fake_auth, m)
            assert self._api_get_retention_status(client) == {'items': [], 'limit': 50, 'offset': 0, 'total': 0}

    def test_kaltura_failure(self, client, app, fake_auth, monkeypatch):
        """Reports a Kaltura failure without exposing its details."""
        def fail(self, uid, group_ids=None):
            raise KalturaException('Internal details of the failure', 'INTERNAL_SERVER_ERROR')

        self._stub_kaltura(monkeypatch, [])
        monkeypatch.setattr(Kaltura, 'get_entries_for_user', fail)
        with requests_mock.Mocker() as m:
            self._login(app, fake_auth, m)
            response = self._api_get_retention_status(client, expected_status_code=500)
        assert 'Unable to retrieve your recordings' in response['message']
        assert 'Internal details' not in response['message']


class TestKalturaRetentionStatusPaging:

    @staticmethod
    def _entries():
        # Five entries which take action by successive days, earliest first.
        return [
            _entry(id=f'0_{n}', name=f'Entry {n}', lastPlayedAt=int(datetime(2022, 1, 10 + n, 12, tzinfo=UTC).timestamp()))
            for n in range(5)
        ]

    def _get(self, client, app, fake_auth, monkeypatch, query):
        TestKalturaRetentionStatus._stub_kaltura(monkeypatch, self._entries())
        with requests_mock.Mocker() as m:
            TestKalturaRetentionStatus._login(app, fake_auth, m)
            return client.get(f'/api/kaltura/retention_status{query}')

    def test_page_and_total(self, client, app, fake_auth, monkeypatch):
        """Returns the requested page, and the total number of recordings."""
        response = self._get(client, app, fake_auth, monkeypatch, '?offset=2&limit=2')
        assert response.status_code == 200
        assert [item['entryId'] for item in response.json['items']] == ['0_2', '0_3']
        assert (response.json['total'], response.json['offset'], response.json['limit']) == (5, 2, 2)

    def test_last_page_may_be_short(self, client, app, fake_auth, monkeypatch):
        """Returns what remains of the list."""
        response = self._get(client, app, fake_auth, monkeypatch, '?offset=4&limit=2')
        assert [item['entryId'] for item in response.json['items']] == ['0_4']

    def test_default_sort_is_by_date_earliest_first(self, client, app, fake_auth, monkeypatch):
        """Sorts by the date to take action by, ascending, unless told otherwise."""
        response = self._get(client, app, fake_auth, monkeypatch, '')
        assert [item['entryId'] for item in response.json['items']] == ['0_0', '0_1', '0_2', '0_3', '0_4']

    def test_sort_descending(self, client, app, fake_auth, monkeypatch):
        """Sorts the whole list before taking the page."""
        response = self._get(client, app, fake_auth, monkeypatch, '?sort=takeActionBy&direction=desc&limit=2')
        assert [item['entryId'] for item in response.json['items']] == ['0_4', '0_3']

    def test_sort_by_status(self, client, app, fake_auth, monkeypatch):
        """Accepts sorting by status."""
        response = self._get(client, app, fake_auth, monkeypatch, '?sort=status&direction=desc')
        assert response.status_code == 200
        assert len(response.json['items']) == 5

    def test_largest_page_allowed(self, client, app, fake_auth, monkeypatch):
        """Allows pages up to 100."""
        assert self._get(client, app, fake_auth, monkeypatch, '?limit=100').status_code == 200

    @pytest.mark.parametrize('query', [
        '?offset=-1',
        '?offset=abc',
        '?offset=1.5',
        '?limit=0',
        '?limit=101',
        '?limit=abc',
        '?sort=name',
        '?sort=',
        '?direction=up',
    ])
    def test_invalid_parameters(self, client, app, fake_auth, monkeypatch, query):
        """Rejects invalid parameters with a clear message."""
        response = self._get(client, app, fake_auth, monkeypatch, query)
        assert response.status_code == 400
        assert response.json['message']

    def test_invalid_parameter_message_names_the_parameter(self, client, app, fake_auth, monkeypatch):
        """Says which parameter is wrong."""
        assert "'limit'" in self._get(client, app, fake_auth, monkeypatch, '?limit=500').json['message']
        assert "'sort'" in self._get(client, app, fake_auth, monkeypatch, '?sort=bogus').json['message']
