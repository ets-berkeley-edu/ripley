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
import sys

from KalturaClient.exceptions import KalturaException

from scriptpath import scriptify

# Usage: python scripts/kaltura_smoke_test.py <uid> [--list] [--all] [--probe-audit[=<entry_id>]]
#
# Exercises the Kaltura client against the real service, using credentials from {RIPLEY_LOCAL_CONFIGS}/{RIPLEY_ENV}-local.py.
# Read-only. Output is limited to recordings which are recycled or to be recycled, unless --all is given, which also shows the
# rest and counts of retention exemptions. Entry names can be sensitive, so they are printed only if --list is given, along with
# where each entry is published (Canvas sites and MediaSpace channels). With --probe-audit, reports whether the Kaltura audit
# trail can be read; given an entry ID, also prints that entry's displayInSearch changes (dates and values only).


@scriptify.in_app(logging_location='STDOUT')
def main(uid, list_entries, show_all, probe_audit, audit_entry_id, app):
    if app.config['RIPLEY_ENV'] == 'test':
        sys.exit('Kaltura is mocked when RIPLEY_ENV=test. Run with RIPLEY_ENV=development and local configs.')
    if not app.config['KALTURA_APP_TOKEN'] or not app.config['KALTURA_APP_TOKEN_ID']:
        sys.exit('KALTURA_APP_TOKEN and KALTURA_APP_TOKEN_ID must be set in local configs.')

    from ripley.externals.kaltura import Kaltura

    print(f"Partner {app.config['KALTURA_PARTNER_ID']}: starting session...")
    kaltura = Kaltura()
    print(f'  Session OK. Ping: {"OK" if kaltura.ping() else "FAILED"}')
    retention_period = _get_retention_period(kaltura)

    group_ids = kaltura.get_group_ids_for_user(uid)
    print(f'UID {uid} belongs to {len(group_ids)} Kaltura group(s).')
    if list_entries:
        print(f'  Group IDs: {", ".join(group_ids) or "(none)"}')

    all_entries = kaltura.get_entries_for_user(uid, group_ids)
    # The UI will show only recordings which are in the recycle bin or to be recycled, so the output is confined to those unless
    # --all is given.
    entries = all_entries if show_all else [e for e in all_entries if e['isInRecycleBin'] or e['isToBeRecycled']]
    matches = {entry['id']: _match_reasons(entry, uid, group_ids) for entry in entries}
    print(f'{len(all_entries)} entries owned or co-editable by UID {uid} or their groups; {_describe_shown(entries, show_all)}.')
    if not all_entries:
        print('  Nothing found. Try a UID known to own recordings, and check the disable_entitlements session privilege.')
    recycled = [e for e in entries if e['isInRecycleBin']]
    to_be_recycled = [e for e in entries if e['isToBeRecycled']]
    print(f"  in recycle bin: {len(recycled)}")
    print(f"  to be recycled: {len(to_be_recycled)}")
    print(f"  both: {sum(1 for e in entries if e['isInRecycleBin'] and e['isToBeRecycled'])}")
    if show_all:
        print(f"  past retention cutoff: {sum(1 for e in entries if e['isPastRetentionCutoff'])}")
        print(f"  exempt by metadata: {sum(1 for e in entries if e['retentionExemption'] == 'metadata')}")
        print(f"  exempt by category: {sum(1 for e in entries if e['retentionExemption'] == 'category')}")
    for reason in ['owner:user', 'owner:group', 'edit:user', 'edit:group']:
        print(f'  {reason}: {sum(1 for r in matches.values() if reason in r)}')
    if recycled:
        days = [_days_ago(e['updatedAt']) for e in recycled]
        print(f'  recycled entries, days since last update: min {min(days)}, max {max(days)}')
        if isinstance(retention_period, int):
            overdue = sum(1 for d in days if d > retention_period)
            print(f'    last updated more than {retention_period} days ago: {overdue}')
    if list_entries:
        publications = kaltura.get_publications_for_entries([e['id'] for e in entries])
        for entry in entries:
            in_bin = 'yes' if entry['isInRecycleBin'] else 'no'
            match = ','.join(matches[entry['id']])
            last_played = _format_date(entry['lastPlayedAt']) if entry['lastPlayedAt'] else 'never'
            marked = 'yes' if entry['isToBeRecycled'] else 'no'
            exemption = entry['retentionExemption'] or 'none'
            print(
                f"  {entry['id']}  status={entry['status']}  recycled={in_bin}  updated={_days_ago(entry['updatedAt'])}d_ago  "
                f"to_be_recycled={marked}  exemption={exemption}  created={_format_date(entry['createdAt'])}  "
                f"last_played={last_played}  match={match}  owner={entry['userId']}  {entry['name']}",
            )
            print(f"      published to: {_describe_publications(publications[entry['id']])}")
        _print_publication_counts(publications)

    if probe_audit:
        _probe_audit_trail(kaltura, audit_entry_id)


def _describe_publications(publications):
    descriptions = []
    for publication in publications:
        if publication['type'] == 'canvasSite':
            descriptions.append(f"Canvas site {publication['canvasSiteId']}")
        else:
            descriptions.append(f'channel "{publication["name"]}" <{publication["url"]}>')
    return '; '.join(descriptions) or '(none)'


def _print_publication_counts(publications):
    def _count(type_):
        return sum(1 for entry_publications in publications.values() if any(p['type'] == type_ for p in entry_publications))
    print(f'  Entries published to a Canvas site: {_count("canvasSite")}; to a MediaSpace channel: {_count("mediaSpaceChannel")}.')


def _describe_shown(entries, show_all):
    return 'showing all' if show_all else f'{len(entries)} recycled or to be recycled'


def _probe_audit_trail(kaltura, entry_id):
    result = kaltura.probe_audit_trail()
    if not result['accessible']:
        print(f"Audit trail: NOT accessible ({result['error']}).")
        return
    print(f"Audit trail: accessible; {result['totalCount']} entry audit record(s) in total.")
    if entry_id:
        changes = kaltura.get_display_in_search_changes(entry_id)
        print(f'  {entry_id}: {len(changes)} displayInSearch change(s).')
        for change in changes:
            print(f"    {_format_datetime(change['createdAt'])}  {change['oldValue']} -> {change['newValue']}")


def _get_retention_period(kaltura):
    try:
        period = kaltura.get_recycle_bin_retention_period()
    except KalturaException as e:
        print(f'Recycle bin retention period: unavailable ({e.code}: {e.message}).')
        return None
    print(f'Recycle bin retention period (partner setting): {f"{period} days" if period is not None else "not reported"}')
    return period


def _days_ago(timestamp):
    return (datetime.now(UTC) - datetime.fromtimestamp(timestamp, UTC)).days


def _format_datetime(timestamp):
    return datetime.fromtimestamp(timestamp, UTC).strftime('%Y-%m-%d %H:%M:%S UTC')


def _format_date(timestamp):
    return datetime.fromtimestamp(timestamp, UTC).strftime('%Y-%m-%d')


# How did this entry come to be associated with the user? Entries matching only via a group are what the group lookup buys us.
def _match_reasons(entry, uid, group_ids):
    reasons = []
    owner = (entry['userId'] or '').lower()
    editors = {e.strip().lower() for e in (entry['entitledUsersEdit'] or '').split(',')}
    groups = {g.lower() for g in group_ids}
    if owner == uid.lower():
        reasons.append('owner:user')
    if owner in groups:
        reasons.append('owner:group')
    if uid.lower() in editors:
        reasons.append('edit:user')
    if editors & groups:
        reasons.append('edit:group')
    return reasons


args = [a for a in sys.argv[1:] if not a.startswith('--')]
if len(args) != 1:
    sys.exit('Usage: python scripts/kaltura_smoke_test.py <uid> [--list] [--all] [--probe-audit[=<entry_id>]]')
audit_flags = [a for a in sys.argv[1:] if a.startswith('--probe-audit')]
audit_entry_id = audit_flags[0].partition('=')[2] if audit_flags else None
main(args[0], '--list' in sys.argv, '--all' in sys.argv, bool(audit_flags), audit_entry_id)
