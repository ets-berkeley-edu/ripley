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
from flask import current_app as app
from flask_login import current_user, login_required
from KalturaClient.exceptions import KalturaClientException, KalturaException
from ripley.api.errors import InternalServerError
from ripley.lib.http import tolerant_jsonify
from ripley.merged.kaltura_retention import get_kaltura_retention_feed


@app.route('/api/kaltura/retention_status')
@login_required
def get_kaltura_retention_status():
    # The feed is always for the logged-in user. No user is accepted as a parameter.
    try:
        return tolerant_jsonify(get_kaltura_retention_feed(current_user.uid))
    except (KalturaClientException, KalturaException) as e:
        app.logger.error(f'Failed to retrieve Kaltura retention status for UID {current_user.uid}.')
        app.logger.exception(e)
        raise InternalServerError('Unable to retrieve your recordings from Kaltura. Please try again later.')
