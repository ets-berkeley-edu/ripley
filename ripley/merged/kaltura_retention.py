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
from datetime import date, datetime, timedelta, UTC
from functools import cmp_to_key
import re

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
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
SORT_KEYS = ['takeActionBy', 'status']
STATUS_IN_RECYCLE_BIN = 'inRecycleBin'
STATUS_TO_BE_RECYCLED = 'toBeRecycled'
STATUS_ORDER = [STATUS_IN_RECYCLE_BIN, STATUS_TO_BE_RECYCLED]


def get_kaltura_retention_feed(uid, offset=0, limit=DEFAULT_PAGE_SIZE, sort_key='takeActionBy', descending=False):
    """Return one page of the user's Kaltura recordings which are in the recycle bin or due to be recycled, with the total number of them.

    Items are ordered by the sort key, which is 'takeActionBy' (the date to take action by) or 'status'. Whichever key is
    used, items with no date come after those with one when sorting by date, and ties are broken by the other key and then by
    name. Where each recording in the page is published is looked up for the page only.
    """
    kaltura = Kaltura()
    items = _sort_items(_get_listed_items(kaltura, uid), sort_key, descending)
    page = items[offset:offset + limit]
    publications_by_entry_id = _add_canvas_site_names(kaltura.get_publications_for_entries([item['entryId'] for item in page]))
    return {
        'items': [{**item, 'publications': publications_by_entry_id.get(item['entryId'], [])} for item in page],
        'limit': limit,
        'offset': offset,
        'total': len(items),
    }


def _get_listed_items(kaltura, uid):
    # Working out which of a user's recordings are listed means examining all of them, so the result is kept while the user pages
    # through it. Redis keeps a value with no expiry forever, so a lifetime of zero (or none) must mean no caching, never an
    # everlasting cache.
    cache_seconds = app.config['KALTURA_RETENTION_FEED_CACHE_SECONDS']
    if not cache_seconds:
        return _build_listed_items(kaltura, uid)
    cache_key = f'kaltura_retention_feed_{uid}'
    cached = fetch_cached_dict_object(cache_key)
    if cached is not None:
        return cached['items']
    items = _build_listed_items(kaltura, uid)
    cache_dict_object(cache_key, {'items': items}, cache_seconds)
    return items


def _build_listed_items(kaltura, uid):
    group_ids = kaltura.get_group_ids_for_user(uid)
    entries = [e for e in kaltura.get_entries_for_user(uid, group_ids) if e['isInRecycleBin'] or e['isToBeRecycled']]
    recycle_bin_retention_days = _get_recycle_bin_retention_days(kaltura) if any(e['isInRecycleBin'] for e in entries) else None
    cutoffs = _get_cutoffs()
    items = []
    for entry in entries:
        status = STATUS_IN_RECYCLE_BIN if entry['isInRecycleBin'] else STATUS_TO_BE_RECYCLED
        items.append({
            'entryId': entry['id'],
            'entryName': entry['name'],
            'roles': _get_roles(entry, uid, group_ids),
            'status': status,
            'takeActionBy': _get_take_action_by(entry, status, recycle_bin_retention_days, cutoffs),
        })
    return items


def _sort_items(items, sort_key, descending):
    direction = -1 if descending else 1

    def compare_dates(a, b, date_direction):
        # Items with no date follow those with one, whichever way the dates are sorted.
        if a['takeActionBy'] is None or b['takeActionBy'] is None:
            return (a['takeActionBy'] is None) - (b['takeActionBy'] is None)
        return date_direction * ((a['takeActionBy'] > b['takeActionBy']) - (a['takeActionBy'] < b['takeActionBy']))

    def compare_names(a, b):
        a_name, b_name = (a['entryName'].lower(), a['entryId']), (b['entryName'].lower(), b['entryId'])
        return (a_name > b_name) - (a_name < b_name)

    def compare_statuses(a, b, status_direction):
        return status_direction * (STATUS_ORDER.index(a['status']) - STATUS_ORDER.index(b['status']))

    def compare(a, b):
        if sort_key == 'status':
            return compare_statuses(a, b, direction) or compare_dates(a, b, 1) or compare_names(a, b)
        return compare_dates(a, b, direction) or compare_statuses(a, b, 1) or compare_names(a, b)

    return sorted(items, key=cmp_to_key(compare))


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


def _get_cutoffs():
    """Return the configured cutoffs, earliest first, as pairs of ISO date strings: a cutoff date, and the date to show for it.

    The date to show is the cutoff date less its margin. A cutoff is a date on which Kaltura begins to act, and the margin is how many
    days before it that users are told to act.
    """
    # These settings were replaced, and ignoring them would quietly bring back dates that are already past.
    if app.config.get('KALTURA_CUTOFF_DATE') or app.config.get('KALTURA_TAKE_ACTION_BY_MARGIN_DAYS') is not None:
        raise RuntimeError(
            'KALTURA_CUTOFF_DATE and KALTURA_TAKE_ACTION_BY_MARGIN_DAYS are obsolete; configure KALTURA_CUTOFF_DATES instead.',
        )
    configured = app.config['KALTURA_CUTOFF_DATES']
    if not configured:
        return []
    items = configured if isinstance(configured, (list, tuple)) else None
    if items is None:
        raise RuntimeError(f'KALTURA_CUTOFF_DATES must be a list, not {configured!r}.')
    shown_dates_by_cutoff = {}
    for item in items:
        cutoff, margin_days = _parse_cutoff(item)
        if cutoff in shown_dates_by_cutoff:
            raise RuntimeError(f'KALTURA_CUTOFF_DATES has the date {cutoff} more than once.')
        shown_dates_by_cutoff[cutoff] = (date.fromisoformat(cutoff) - timedelta(days=margin_days)).isoformat()
    cutoffs = sorted(shown_dates_by_cutoff.items())
    shown_dates = [shown for _, shown in cutoffs]
    if shown_dates != sorted(shown_dates):
        raise RuntimeError(
            f'KALTURA_CUTOFF_DATES must not show a later cutoff date before an earlier one: {cutoffs!r} are shown as {shown_dates!r}.',
        )
    return cutoffs


def _parse_cutoff(item):
    if not isinstance(item, dict) or 'date' not in item or set(item) - {'date', 'margin_days'}:
        raise RuntimeError(f"Each of KALTURA_CUTOFF_DATES must be a dict with a 'date' and, optionally, 'margin_days', not {item!r}.")
    cutoff = item['date']
    # Dates are compared as text with others in the same form, so only the exact form 'YYYY-MM-DD' will do, and it must be a real date.
    is_date = isinstance(cutoff, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', cutoff)
    if is_date:
        try:
            date.fromisoformat(cutoff)
        except ValueError:
            is_date = False
    if not is_date:
        raise RuntimeError(f"A date in KALTURA_CUTOFF_DATES must be of the form 'YYYY-MM-DD', not {cutoff!r}.")
    margin_days = item.get('margin_days', 0)
    if not isinstance(margin_days, int) or isinstance(margin_days, bool) or margin_days < 0:
        raise RuntimeError(f'A margin_days in KALTURA_CUTOFF_DATES must be a whole number of days, 0 or more, not {margin_days!r}.')
    return cutoff, margin_days


def _get_take_action_by(entry, status, recycle_bin_retention_days, cutoffs=()):
    """Return an ISO date in local time, or None if it cannot be determined."""
    if status == STATUS_TO_BE_RECYCLED:
        last_activity = datetime.fromtimestamp(entry['lastPlayedAt'] or entry['createdAt'], UTC)
        take_action_by = _to_local_date(last_activity + RETENTION_PERIOD + TAKE_ACTION_PERIOD)
        # A recording unplayed for longer than the retention period has a date already past, or no later than a cutoff date, on which
        # Kaltura will begin to act. Users are shown a date a margin before the first cutoff date that is not before the calculated
        # date. A recycled entry's date is never changed, as it is the date on which Kaltura will delete it.
        for cutoff, shown_date in cutoffs:
            if take_action_by <= cutoff:
                return shown_date
        return take_action_by
    # Owners and co-editors see the same date. Only an owner can restore an entry, so for a co-editor the action is to notify the owner.
    # Kaltura does not report when an entry was recycled, but the last update of a recycled entry is that date.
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
