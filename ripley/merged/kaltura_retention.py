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
from datetime import datetime, timedelta, UTC

from dateutil.relativedelta import relativedelta
from flask import current_app as app
from KalturaClient.exceptions import KalturaClientException, KalturaException
from ripley.externals import canvas
from ripley.externals.kaltura import Kaltura, RETENTION_PERIOD
from ripley.externals.redis import cache_dict_object, fetch_cached_dict_object
from ripley.lib.util import default_timezone

# Media that has gone unplayed for RETENTION_PERIOD is listed, and its owners and co-editors then have this long to act before it
# is recycled.
TAKE_ACTION_PERIOD = relativedelta(months=6)

CACHE_EXPIRES_IN_SECONDS = 3600
STATUS_IN_RECYCLE_BIN = 'inRecycleBin'
STATUS_TO_BE_RECYCLED = 'toBeRecycled'
STATUS_ORDER = [STATUS_IN_RECYCLE_BIN, STATUS_TO_BE_RECYCLED]


def get_kaltura_retention_feed(uid):
    """Return the user's Kaltura recordings which are in the recycle bin or are due to be recycled, with where each is published."""
    kaltura = Kaltura()
    group_ids = kaltura.get_group_ids_for_user(uid)
    entries = [e for e in kaltura.get_entries_for_user(uid, group_ids) if e['isInRecycleBin'] or e['isToBeRecycled']]
    publications_by_entry_id = _add_canvas_site_names(kaltura.get_publications_for_entries([e['id'] for e in entries]))
    recycle_bin_retention_days = _get_recycle_bin_retention_days(kaltura) if any(e['isInRecycleBin'] for e in entries) else None

    feed = []
    for entry in entries:
        status = STATUS_IN_RECYCLE_BIN if entry['isInRecycleBin'] else STATUS_TO_BE_RECYCLED
        roles = _get_roles(entry, uid, group_ids)
        take_action_by = _get_take_action_by(entry, status, recycle_bin_retention_days)
        feed.append({
            'entryId': entry['id'],
            'entryName': entry['name'],
            'publications': publications_by_entry_id.get(entry['id'], []),
            'roles': roles,
            'status': status,
            'takeActionBy': take_action_by,
        })
    feed.sort(key=lambda item: (
        STATUS_ORDER.index(item['status']),
        item['takeActionBy'] or '9999-99-99',
        item['entryName'].lower(),
        item['entryId'],
    ))
    return feed


def _get_roles(entry, uid, group_ids):
    # Being owner or co-editor via a group counts, as it does when Kaltura matches the user's entries.
    principals = {str(uid).lower(), *(group_id.lower() for group_id in group_ids)}
    editors = {editor.strip().lower() for editor in (entry['entitledUsersEdit'] or '').split(',')}
    roles = []
    if (entry['userId'] or '').lower() in principals:
        roles.append('Owner')
    if editors & principals:
        roles.append('Co-editor')
    return roles


def _get_take_action_by(entry, status, recycle_bin_retention_days):
    """Return an ISO date in local time, or None if it cannot be determined."""
    if status == STATUS_TO_BE_RECYCLED:
        last_activity = datetime.fromtimestamp(entry['lastPlayedAt'] or entry['createdAt'], UTC)
        return _to_local_date(last_activity + RETENTION_PERIOD + TAKE_ACTION_PERIOD)
    # Owners and co-editors see the same date. Only an owner can restore an entry, so for a co-editor the action is to notify the
    # owner. Kaltura does not report when an entry was recycled, but the last update of a recycled entry is that date.
    if recycle_bin_retention_days:
        recycled_on = datetime.fromtimestamp(entry['updatedAt'], UTC)
        return _to_local_date(recycled_on + timedelta(days=recycle_bin_retention_days))
    return None


def _to_local_date(dt):
    return dt.astimezone(default_timezone()).date().isoformat()


def _get_recycle_bin_retention_days(kaltura):
    cache_key = 'kaltura_recycle_bin_retention_period'
    cached = fetch_cached_dict_object(cache_key)
    if cached:
        return cached['period']
    try:
        period = kaltura.get_recycle_bin_retention_period()
    except (KalturaClientException, KalturaException) as e:
        # Not essential to the feed, which simply omits dates that depend on it.
        app.logger.warning(f'Unable to retrieve the Kaltura recycle bin retention period: {e}')
        return None
    if period:
        cache_dict_object(cache_key, {'period': period}, CACHE_EXPIRES_IN_SECONDS)
    return period


def _add_canvas_site_names(publications_by_entry_id):
    site_ids = {p['canvasSiteId'] for publications in publications_by_entry_id.values() for p in publications if p['type'] == 'canvasSite'}
    names = {site_id: _get_canvas_site_name(site_id) for site_id in sorted(site_ids, key=int)}
    return {
        entry_id: [_with_canvas_site_details(p, names) if p['type'] == 'canvasSite' else p for p in publications]
        for entry_id, publications in publications_by_entry_id.items()
    }


def _with_canvas_site_details(publication, names):
    site_id = publication['canvasSiteId']
    return {
        **publication,
        'name': names[site_id] or f'Canvas site {site_id}',
        'url': f"{app.config['CANVAS_API_URL']}/courses/{site_id}",
    }


def _get_canvas_site_name(canvas_site_id):
    cache_key = f'kaltura_retention_canvas_site_name_{canvas_site_id}'
    cached = fetch_cached_dict_object(cache_key)
    if cached:
        return cached['name']
    canvas_site = canvas.get_course(canvas_site_id, log_not_found=False)
    name = canvas_site.name.strip() if canvas_site and getattr(canvas_site, 'name', None) else None
    if name:
        cache_dict_object(cache_key, {'name': name}, CACHE_EXPIRES_IN_SECONDS)
    return name
