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
import sys

from scriptpath import scriptify

# Usage: python scripts/kaltura_generate_ks.py [--enforce-entitlements]
#
# Prints a Kaltura session ID (ks) to stdout, built from the credentials in {RIPLEY_LOCAL_CONFIGS}/{RIPLEY_ENV}-local.py. Useful for
# trying Kaltura API calls by hand, eg: ks=$(python scripts/kaltura_generate_ks.py)
#
# The ks is an ADMIN session, valid for KALTURA_EXPIRY seconds, and is as sensitive as the app token itself. Do not commit it, paste it into
# tickets or chat, or leave it in shell history. Messages go to stderr and logs go to ripley.log, so stdout contains only the ks.
# By default the session disables entitlements, as the Ripley client does; pass --enforce-entitlements to keep them.


@scriptify.in_app(logging_location='ripley.log')
def main(disable_entitlements, app):
    if app.config['RIPLEY_ENV'] == 'test':
        sys.exit('Kaltura is mocked when RIPLEY_ENV=test. Run with RIPLEY_ENV=development and local configs.')
    if not app.config['KALTURA_APP_TOKEN'] or not app.config['KALTURA_APP_TOKEN_ID']:
        sys.exit('KALTURA_APP_TOKEN and KALTURA_APP_TOKEN_ID must be set in local configs.')

    from ripley.externals.kaltura import Kaltura

    ks = Kaltura(disable_entitlements=disable_entitlements).client.getKs()
    partner_id = app.config['KALTURA_PARTNER_ID']
    expiry = app.config['KALTURA_EXPIRY']
    print(f'Generated ks for partner {partner_id}, valid for {expiry} seconds. Treat it as a secret.', file=sys.stderr)
    print(ks)


unknown_args = [a for a in sys.argv[1:] if a != '--enforce-entitlements']
if unknown_args:
    sys.exit('Usage: python scripts/kaltura_generate_ks.py [--enforce-entitlements]')
main(disable_entitlements='--enforce-entitlements' not in sys.argv)
