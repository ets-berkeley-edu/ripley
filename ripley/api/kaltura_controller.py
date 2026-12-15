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
from flask import current_app as app, request
from flask_login import current_user, login_required
from KalturaClient.exceptions import KalturaClientException, KalturaException
from ripley.api.errors import BadRequestError, InternalServerError
from ripley.lib.http import tolerant_jsonify
from ripley.merged.kaltura_retention import DEFAULT_PAGE_SIZE, get_kaltura_retention_feed, MAX_PAGE_SIZE, SORT_KEYS


@app.route('/api/kaltura/retention_status')
@login_required
def get_kaltura_retention_status():
    offset = _get_int_param('offset', default=0, minimum=0)
    limit = _get_int_param('limit', default=DEFAULT_PAGE_SIZE, minimum=1, maximum=MAX_PAGE_SIZE)
    sort_key = request.args.get('sort', 'takeActionBy')
    direction = request.args.get('direction', 'asc')
    if sort_key not in SORT_KEYS:
        raise BadRequestError(f"Parameter 'sort' must be one of: {', '.join(SORT_KEYS)}.")
    if direction not in ['asc', 'desc']:
        raise BadRequestError("Parameter 'direction' must be 'asc' or 'desc'.")
    # The feed is always for the logged-in user. No user is accepted as a parameter.
    try:
        return tolerant_jsonify(get_kaltura_retention_feed(current_user.uid, offset, limit, sort_key, direction == 'desc'))
    except (KalturaClientException, KalturaException) as e:
        app.logger.error(f'Failed to retrieve Kaltura retention status for UID {current_user.uid}.')
        app.logger.exception(e)
        raise InternalServerError('Unable to retrieve your recordings from Kaltura. Please try again later.')


def _get_int_param(name, default, minimum, maximum=None):
    value = request.args.get(name)
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        number = None
    if number is None or number < minimum or (maximum is not None and number > maximum):
        valid_range = f'from {minimum} to {maximum}' if maximum is not None else f'{minimum} or more'
        raise BadRequestError(f"Parameter '{name}' must be a whole number {valid_range}.")
    return number
