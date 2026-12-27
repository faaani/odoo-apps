# -*- coding: utf-8 -*-
# Part of password_expiry_policy. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from urllib.parse import urlparse

import werkzeug.exceptions
import werkzeug.utils

from odoo import SUPERUSER_ID, models
from odoo.http import request

try:
    from odoo.http import SessionExpiredException
except ImportError:  # 20.0
    from odoo.http.session import SessionExpiredException

PASSWORD_CHANGE_URL = '/password_expiry/change'

# Everything an expired user must still be able to reach, or the redirect turns
# into a loop: the change form itself, login/logout, the database manager and
# whatever the browser needs to render those pages.
EXEMPT_PREFIXES = (
    '/password_expiry/',
    '/web/login',
    '/web/logout',
    '/web/session/',
    '/web/signup',
    '/web/reset_password',
    '/web/assets',
    '/web/static/',
    '/web/binary/',
    '/web/image',
    '/web/webclient/',
    '/web/database/',
    '/web/health',
    '/websocket',
    '/longpolling/',
)

# Background requests sent by these pages are left alone, so the change-password
# and login pages keep working for an expired user.
EXEMPT_PAGES = (
    '/password_expiry/',
    '/web/login',
    '/web/reset_password',
    '/web/signup',
)


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _authenticate(cls, endpoint):
        # 14.0/15.0 return the resolved auth method from here.
        res = super()._authenticate(endpoint)
        cls._password_expiry_guard(endpoint)
        return res

    @classmethod
    def _password_expiry_guard(cls, endpoint):
        """Keep a browser session with an expired password out of the backend.

        A page load is redirected to the change-password page. The requests an
        already open tab sends in the background are refused; the web client
        then reloads, which lands on that page too. The session itself is kept,
        because the user needs it to set the new password.

        Only requests made with a session cookie by a browser are concerned:
        browsers name the calling page (Origin or Referer), scripts that use
        XML-RPC, JSON-RPC or API keys do not, and are never touched. Cron jobs
        and the mail gateway never go through ir.http at all.

        The check is hung on the authentication hook rather than on
        ``_auth_method_user`` because the backend entry points (``/`` and
        ``/web``) are declared ``auth='none'`` and validate the session
        themselves, so ``_auth_method_user`` never runs for them.
        """
        httprequest = request.httprequest
        path = httprequest.path or '/'
        if path.startswith(EXEMPT_PREFIXES):
            return
        uid = request.session.uid
        if not uid:
            return
        page_load = (httprequest.method == 'GET'
                     and 'text/html' in (httprequest.headers.get('Accept') or ''))
        if not page_load:
            referer = httprequest.headers.get('Referer') or ''
            if not (referer or httprequest.headers.get('Origin')):
                return  # not sent by a web page
            if endpoint.routing.get('auth') == 'none':
                return
            if urlparse(referer).path.startswith(EXEMPT_PAGES):
                return
        # The endpoint may be auth='none', in which case request.env has no
        # user: read the policy from the session uid instead. Same shape as
        # core's own env.user, which is likewise evaluated as superuser.
        env = request.env(user=SUPERUSER_ID)
        if not env['res.users']._password_expiry_config()[0]:
            return  # policy off: one cheap parameter read and out
        user = env['res.users'].browse(uid).exists()
        if not user or not user._password_is_expired():
            return
        if page_load:
            werkzeug.exceptions.abort(
                werkzeug.utils.redirect(PASSWORD_CHANGE_URL, 303))
        if endpoint.routing.get('type') != 'http':
            raise SessionExpiredException('Password expired')
        # not SessionExpiredException: Odoo would log the user out here
        werkzeug.exceptions.abort(403)
