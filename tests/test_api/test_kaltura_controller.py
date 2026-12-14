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
    def _api_get_retention_status(client, expected_status_code=200):
        response = client.get('/api/kaltura/retention_status')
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
        assert len(response) == 1
        item = response[0]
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
        """Returns an empty list if the user has nothing to show."""
        self._stub_kaltura(monkeypatch, [])
        with requests_mock.Mocker() as m:
            self._login(app, fake_auth, m)
            assert self._api_get_retention_status(client) == []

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
