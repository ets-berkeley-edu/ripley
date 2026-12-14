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
import hashlib
import re
from xml.etree.ElementTree import ParseError

from dateutil.relativedelta import relativedelta
from defusedxml import DefusedXmlException, ElementTree
from flask import current_app as app
from KalturaClient import KalturaClient, KalturaConfiguration
from KalturaClient.exceptions import KalturaClientException, KalturaException
from KalturaClient.Plugins.Audit import KalturaAuditTrailFilter, KalturaAuditTrailObjectType, KalturaAuditTrailOrderBy
from KalturaClient.Plugins.Core import (
    KalturaBaseEntryFilter,
    KalturaBaseEntryOrderBy,
    KalturaCategoryEntryFilter,
    KalturaCategoryEntryStatus,
    KalturaCategoryFilter,
    KalturaEntryDisplayInSearchType,
    KalturaFilterPager,
    KalturaGroupUserFilter,
    KalturaMediaEntryFilter,
    KalturaSessionType,
)
from KalturaClient.Plugins.Metadata import KalturaMetadataFilter, KalturaMetadataObjectType
from ripley import skip_when_pytest
from ripley.lib.util import utc_now

# Kaltura's maximum page size. Also the number of entries per metadata request.
DEFAULT_KALTURA_PAGE_SIZE = 500

# Categories under these paths are where recordings are published: a Canvas course site's Media Gallery, or a MediaSpace channel.
# The site or channel is the fourth path element; deeper subcategories (eg, 'Canvas>site>channels>1234>InContext') belong to the
# same site or channel.
CANVAS_CHANNELS_PATH = ['Canvas', 'site', 'channels']
MEDIASPACE_CHANNELS_PATH = ['MediaSpace', 'site', 'channels']

# Entries not played (or, if never played, not created) within this period are candidates for recycling, unless exempt.
RETENTION_PERIOD = relativedelta(years=3, months=6)
RETENTION_METADATA_FIELD = 'RetentionStatus'
RETENTION_EXEMPT_VALUE = "Exempt from Standard Retention Policy (Saved regardless of how long it's been unplayed)"

# Kaltura leaves recycled entries out of list results unless displayInSearch is filtered explicitly. SYSTEM entries are not user
# recordings.
DISPLAY_IN_SEARCH_VALUES = ','.join(str(value) for value in [
    KalturaEntryDisplayInSearchType.RECYCLED,
    KalturaEntryDisplayInSearchType.NONE,
    KalturaEntryDisplayInSearchType.PARTNER_ONLY,
    KalturaEntryDisplayInSearchType.KALTURA_NETWORK,
])


class Kaltura:

    # Entitlements are disabled by default because our read-only session must see entries regardless of their privacy
    # settings; the user's relationship to each entry (owner, co-editor) is established by the filters below.
    @skip_when_pytest()
    def __init__(self, disable_entitlements=True, timeout=None):
        expiry = app.config['KALTURA_EXPIRY']
        partner_id = app.config['KALTURA_PARTNER_ID']

        configuration = KalturaConfiguration()
        if timeout:
            configuration.requestTimeout = timeout

        self.client = KalturaClient(configuration)
        result = self.client.session.startWidgetSession(
            expiry=expiry,
            widgetId=f'_{partner_id}',
        )
        self.client.setKs(result.ks)

        token_hash = hashlib.sha256((result.ks + app.config['KALTURA_APP_TOKEN']).encode('ascii')).hexdigest()
        session_privileges = 'all:*,disableentitlement' if disable_entitlements else ''
        result = self.client.appToken.startSession(
            expiry=expiry,
            id=app.config['KALTURA_APP_TOKEN_ID'],
            sessionPrivileges=session_privileges,
            tokenHash=token_hash,
            type=KalturaSessionType.ADMIN,
        )
        self.client.setKs(result.ks)

    @skip_when_pytest(mock_object=[])
    def get_entries_for_user(self, user_id, group_ids=None):
        """Return entries which the user owns or can edit, directly or via membership in a Kaltura group.

        Pass group_ids if already looked up, to save a round trip to Kaltura.
        """
        return self._get_entries_for_user(user_id, group_ids)

    @skip_when_pytest(mock_object=[])
    def get_group_ids_for_user(self, user_id):
        return self._get_group_ids_for_user(user_id)

    @skip_when_pytest(mock_object={})
    def get_publications_for_entries(self, entry_ids):
        """Return {entry_id: [publication]}: the Canvas course sites and MediaSpace channels each entry is published to.

        Only ACTIVE category memberships count, and categories outside the Canvas and MediaSpace channel trees are ignored. Canvas site
        names and other data from outside Kaltura are left to the caller. A publication is one of:
            {'type': 'canvasSite', 'canvasSiteId': '1234'}
            {'type': 'mediaSpaceChannel', 'channelId': 261581682, 'name': 'Channel name',
             'url': 'https://.../channel/Channel-name/261581682'}
        """
        categories_by_entry = self._get_categories_for_entries(entry_ids)
        return {entry_id: _get_publications(categories) for entry_id, categories in categories_by_entry.items()}

    @skip_when_pytest()
    def get_recycle_bin_retention_period(self):
        """Return the partner's recycle bin retention period in days, or None if not reported. Only this one setting is read."""
        period = self.client.partner.getInfo().recycleBinRetentionPeriod
        return None if period is NotImplemented else period

    @skip_when_pytest(mock_object={'accessible': False, 'error': 'mocked'})
    def probe_audit_trail(self):
        """Report whether the Kaltura audit trail service can be read for entries, without returning any audit data."""
        try:
            result = self.client.audit.auditTrail.list(
                filter=KalturaAuditTrailFilter(auditObjectTypeEqual=KalturaAuditTrailObjectType.ENTRY),
                pager=KalturaFilterPager(pageIndex=1, pageSize=1),
            )
        except KalturaException as e:
            return {'accessible': False, 'error': f'{e.code}: {e.message}'}
        return {'accessible': True, 'totalCount': result.totalCount}

    @skip_when_pytest(mock_object=[])
    def get_display_in_search_changes(self, entry_id):
        """Return the audit trail's changes to the entry's displayInSearch, oldest first. Nothing else from the records is returned."""
        def _fetch(page_index):
            return self.client.audit.auditTrail.list(
                filter=KalturaAuditTrailFilter(
                    auditObjectTypeEqual=KalturaAuditTrailObjectType.ENTRY,
                    objectIdEqual=entry_id,
                    orderBy=KalturaAuditTrailOrderBy.CREATED_AT_ASC,
                ),
                pager=KalturaFilterPager(pageIndex=page_index, pageSize=DEFAULT_KALTURA_PAGE_SIZE),
            )
        changes = []
        for record in _get_kaltura_objects(_fetch):
            for item in getattr(record.data, 'changedItems', None) or []:
                if item.descriptor == 'displayInSearch':
                    changes.append({'createdAt': record.createdAt, 'newValue': item.newValue, 'oldValue': item.oldValue})
        return changes

    def ping(self):
        filter_ = KalturaMediaEntryFilter()
        filter_.nameLike = "Love is the drug I'm thinking of"
        try:
            result = self.client.baseEntry.list(
                filter=filter_,
                pager=KalturaFilterPager(pageSize=1),
            )
        except KalturaClientException:
            return False
        return result.totalCount is not None

    def _get_entries_for_user(self, user_id, group_ids=None):
        if group_ids is None:
            group_ids = self._get_group_ids_for_user(user_id)
        # Groups can own entries and be listed as co-editors, just as individual users can.
        principal_ids = ','.join([str(user_id), *group_ids])
        # Kaltura cannot OR across filter fields, so owned and co-edited entries are fetched separately.
        # An explicit sort gives paging a defined order on the server side.
        order_by = KalturaBaseEntryOrderBy.CREATED_AT_DESC
        owned = self._get_base_entries(KalturaBaseEntryFilter(
            displayInSearchIn=DISPLAY_IN_SEARCH_VALUES,
            orderBy=order_by,
            userIdIn=principal_ids,
        ))
        co_edited = self._get_base_entries(KalturaBaseEntryFilter(
            displayInSearchIn=DISPLAY_IN_SEARCH_VALUES,
            entitledUsersEditMatchOr=principal_ids,
            orderBy=order_by,
        ))
        entries_by_id = {}
        for entry in owned + co_edited:
            entries_by_id.setdefault(entry['id'], entry)
        # Newest first. Creation times are whole seconds and can tie, so id breaks ties.
        entries = sorted(entries_by_id.values(), key=lambda entry: (-entry['createdAt'], entry['id']))
        self._set_retention_flags(entries)
        return entries

    def _set_retention_flags(self, entries):
        cutoff = _get_retention_cutoff().timestamp()
        for entry in entries:
            entry['isPastRetentionCutoff'] = _is_past_retention_cutoff(entry, cutoff)
        # Exemption data is needed only for entries which would otherwise be recycled.
        candidate_ids = [entry['id'] for entry in entries if entry['isPastRetentionCutoff']]
        metadata_exempt_ids = self._get_retention_exempt_entry_ids(candidate_ids)
        category_exempt_ids = self._get_category_exempt_entry_ids([id_ for id_ in candidate_ids if id_ not in metadata_exempt_ids])
        for entry in entries:
            if entry['id'] in metadata_exempt_ids:
                entry['retentionExemption'] = 'metadata'
            elif entry['id'] in category_exempt_ids:
                entry['retentionExemption'] = 'category'
            else:
                entry['retentionExemption'] = None
            entry['isToBeRecycled'] = entry['isPastRetentionCutoff'] and entry['retentionExemption'] is None

    def _get_retention_exempt_entry_ids(self, entry_ids):
        # Profile IDs differ between Kaltura partners, so by default we match records on the retention field rather than the profile.
        filter_args = {'metadataObjectTypeEqual': KalturaMetadataObjectType.ENTRY}
        if app.config['KALTURA_RETENTION_METADATA_PROFILE_ID']:
            filter_args['metadataProfileIdEqual'] = app.config['KALTURA_RETENTION_METADATA_PROFILE_ID']
        exempt_ids = set()
        for i in range(0, len(entry_ids), DEFAULT_KALTURA_PAGE_SIZE):
            batch = entry_ids[i:i + DEFAULT_KALTURA_PAGE_SIZE]

            def _fetch(page_index, batch=batch):
                return self.client.metadata.metadata.list(
                    filter=KalturaMetadataFilter(objectIdIn=','.join(batch), **filter_args),
                    pager=KalturaFilterPager(pageIndex=page_index, pageSize=DEFAULT_KALTURA_PAGE_SIZE),
                )
            for metadata in _get_kaltura_objects(_fetch):
                if _get_retention_status(metadata) == RETENTION_EXEMPT_VALUE:
                    exempt_ids.add(metadata.objectId)
        return exempt_ids

    def _get_categories_for_entries(self, entry_ids):
        category_ids_by_entry = {entry_id: set() for entry_id in entry_ids}
        for i in range(0, len(entry_ids), DEFAULT_KALTURA_PAGE_SIZE):
            entry_batch = entry_ids[i:i + DEFAULT_KALTURA_PAGE_SIZE]

            def _fetch_category_entries(page_index, entry_batch=entry_batch):
                return self.client.categoryEntry.list(
                    filter=KalturaCategoryEntryFilter(entryIdIn=','.join(entry_batch), statusEqual=KalturaCategoryEntryStatus.ACTIVE),
                    pager=KalturaFilterPager(pageIndex=page_index, pageSize=DEFAULT_KALTURA_PAGE_SIZE),
                )
            for category_entry in _get_kaltura_objects(_fetch_category_entries):
                category_ids_by_entry[category_entry.entryId].add(category_entry.categoryId)

        category_ids = sorted(set().union(*category_ids_by_entry.values()))
        categories_by_id = {}
        for i in range(0, len(category_ids), DEFAULT_KALTURA_PAGE_SIZE):
            category_batch = category_ids[i:i + DEFAULT_KALTURA_PAGE_SIZE]

            def _fetch_categories(page_index, category_batch=category_batch):
                return self.client.category.list(
                    filter=KalturaCategoryFilter(idIn=','.join(str(category_id) for category_id in category_batch)),
                    pager=KalturaFilterPager(pageIndex=page_index, pageSize=DEFAULT_KALTURA_PAGE_SIZE),
                )
            for category in _get_kaltura_objects(_fetch_categories):
                categories_by_id[category.id] = {'fullIds': category.fullIds, 'fullName': category.fullName, 'id': category.id}
        return {
            entry_id: sorted((categories_by_id[id_] for id_ in ids if id_ in categories_by_id), key=lambda category: category['id'])
            for entry_id, ids in category_ids_by_entry.items()
        }

    def _get_category_exempt_entry_ids(self, entry_ids):
        exempt_ids = set()
        category_ids = _get_retention_exempt_category_ids() if entry_ids else []
        if not category_ids:
            return exempt_ids
        for i in range(0, len(entry_ids), DEFAULT_KALTURA_PAGE_SIZE):
            batch = entry_ids[i:i + DEFAULT_KALTURA_PAGE_SIZE]

            def _fetch(page_index, batch=batch):
                return self.client.categoryEntry.list(
                    filter=KalturaCategoryEntryFilter(
                        categoryIdIn=','.join(str(id_) for id_ in category_ids),
                        entryIdIn=','.join(batch),
                        statusEqual=KalturaCategoryEntryStatus.ACTIVE,
                    ),
                    pager=KalturaFilterPager(pageIndex=page_index, pageSize=DEFAULT_KALTURA_PAGE_SIZE),
                )
            exempt_ids.update(category_entry.entryId for category_entry in _get_kaltura_objects(_fetch))
        return exempt_ids

    def _get_group_ids_for_user(self, user_id):
        def _fetch(page_index):
            return self.client.groupUser.list(
                filter=KalturaGroupUserFilter(userIdEqual=str(user_id)),
                pager=KalturaFilterPager(pageIndex=page_index, pageSize=DEFAULT_KALTURA_PAGE_SIZE),
            )
        return [group_user.groupId for group_user in _get_kaltura_objects(_fetch)]

    def _get_base_entries(self, kaltura_base_entry_filter):
        def _fetch(page_index):
            return self.client.baseEntry.list(
                filter=kaltura_base_entry_filter,
                pager=KalturaFilterPager(pageIndex=page_index, pageSize=DEFAULT_KALTURA_PAGE_SIZE),
            )
        return [_entry_to_json(entry) for entry in _get_kaltura_objects(_fetch)]


def _get_publications(categories):
    canvas_site_ids = set()
    channels = {}
    for category in categories:
        path = (category['fullName'] or '').split('>')
        if len(path) < 4:
            continue
        if path[:3] == CANVAS_CHANNELS_PATH:
            if re.fullmatch(r'[0-9]+', path[3]):
                canvas_site_ids.add(path[3])
        elif path[:3] == MEDIASPACE_CHANNELS_PATH:
            # The channel is the category four levels down, which may not be the category the entry belongs to.
            full_ids = (category['fullIds'] or '').split('>')
            if len(full_ids) == len(path):
                channels[int(full_ids[3])] = path[3]
            else:
                app.logger.warning(f'Kaltura category {category["id"]} has inconsistent fullName and fullIds; skipping.')
    publications = [{'canvasSiteId': site_id, 'type': 'canvasSite'} for site_id in sorted(canvas_site_ids, key=int)]
    for channel_id, name in sorted(channels.items(), key=lambda item: (item[1].lower(), item[0])):
        publications.append({
            'channelId': channel_id,
            'name': name,
            'type': 'mediaSpaceChannel',
            'url': _get_channel_url(channel_id, name),
        })
    return publications


# MediaSpace finds a channel by its category ID alone; the name in the path is decorative. So that no character in a channel name
# can alter the path, the name is reduced to letters, digits and hyphens.
def _get_channel_url(channel_id, name):
    slug = re.sub(r'[^A-Za-z0-9]+', '-', name).strip('-') or 'channel'
    return f"{app.config['KALTURA_MEDIA_SPACE_URL'].rstrip('/')}/channel/{slug}/{channel_id}"


def _get_retention_exempt_category_ids():
    # The setting once held category names. Names are no longer matched, so fail loudly rather than silently exempt nothing.
    if app.config.get('KALTURA_RETENTION_EXEMPT_CATEGORIES'):
        raise RuntimeError(
            'KALTURA_RETENTION_EXEMPT_CATEGORIES is obsolete; configure KALTURA_RETENTION_EXEMPT_CATEGORY_IDS with category IDs.',
        )
    try:
        return [int(category_id) for category_id in app.config['KALTURA_RETENTION_EXEMPT_CATEGORY_IDS']]
    except (TypeError, ValueError) as e:
        raise RuntimeError('KALTURA_RETENTION_EXEMPT_CATEGORY_IDS must be a list of Kaltura category IDs (integers).') from e


def _get_retention_cutoff():
    return utc_now() - RETENTION_PERIOD


def _is_past_retention_cutoff(entry, cutoff_timestamp):
    # An entry never played has no last-played time; fall back to its creation time.
    return (entry['lastPlayedAt'] or entry['createdAt']) < cutoff_timestamp


def _get_retention_status(metadata):
    try:
        return ElementTree.fromstring(metadata.xml).findtext(RETENTION_METADATA_FIELD)
    except (DefusedXmlException, ParseError):
        app.logger.warning(f'Unparseable or unsafe Kaltura metadata XML for entry {metadata.objectId}; treating as not exempt.')
        return None


def _entry_to_json(entry):
    display_in_search = getattr(entry.displayInSearch, 'value', entry.displayInSearch)
    return {
        'createdAt': entry.createdAt,
        'creatorId': entry.creatorId,
        'description': entry.description,
        'displayInSearch': display_in_search,
        'entitledUsersEdit': entry.entitledUsersEdit,
        'id': entry.id,
        'isInRecycleBin': display_in_search == KalturaEntryDisplayInSearchType.RECYCLED,
        'lastPlayedAt': _get_last_played_at(entry),
        'name': entry.name,
        'status': getattr(entry.status, 'value', entry.status),
        'tags': entry.tags,
        'updatedAt': entry.updatedAt,
        'userId': entry.userId,
    }


# Only playable entries (eg, media) have a last-played time, and Kaltura leaves it unset if the entry was never played.
def _get_last_played_at(entry):
    last_played_at = getattr(entry, 'lastPlayedAt', None)
    return None if last_played_at is NotImplemented else last_played_at


def _get_kaltura_objects(_fetch):
    response = _fetch(1)
    total_count = response.totalCount
    objects = list(response.objects or [])
    for page in range(2, -(-total_count // DEFAULT_KALTURA_PAGE_SIZE) + 1):
        objects += _fetch(page).objects or []
    return objects
