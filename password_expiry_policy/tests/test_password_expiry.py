# -*- coding: utf-8 -*-
# Part of password_expiry_policy. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import base64
import hashlib
import hmac
import inspect
import json
import re
import struct
import time
import xmlrpc.client
from datetime import datetime, timedelta

from odoo import SUPERUSER_ID, fields
from odoo.service import server
from odoo.tests import HttpCase, new_test_user, tagged
from odoo.tools import config

PASSWORD = 'Old-password-1'
NEW_PASSWORD = 'New-password-2'
CHANGE_URL = '/password_expiry/change'


@tagged('post_install', '-at_install')
class TestPasswordExpiry(HttpCase):

    @classmethod
    def setUpClass(cls):
        super(TestPasswordExpiry, cls).setUpClass()
        # before 18.0, --http-port=0 leaves url_open without the real port
        if not config['http_port']:
            config['http_port'] = server.server.httpd.server_port
            cls.addClassCleanup(config.__setitem__, 'http_port', 0)

    def setUp(self):
        super(TestPasswordExpiry, self).setUp()
        self._param('password_expiry_policy.enabled', 'True')
        self._param('password_expiry_policy.days', '90')
        self.user = new_test_user(self.env, 'expiry_user', 'base.group_user', password=PASSWORD)

    # helpers ------------------------------------------------------------
    def _param(self, key, value):
        icp = self.env['ir.config_parameter'].sudo()
        getattr(icp, 'set_str' if hasattr(icp, 'set_str') else 'set_param')(key, value)

    def _flush(self):
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
        else:
            self.env['base'].flush()

    def _expire(self, user):
        user.sudo().write({'password_write_date': fields.Datetime.now() - timedelta(days=200)})
        self._flush()

    def _get_page(self, url):
        return self.url_open(url, headers={'Accept': 'text/html'}, allow_redirects=False)

    def _rpc(self, headers=None):
        """A backend call with the session cookie, as the web client sends it."""
        payload = {'jsonrpc': '2.0', 'method': 'call', 'params': {
            'model': 'res.users', 'method': 'read',
            'args': [[self.user.id], ['login']], 'kwargs': {}}}
        headers = dict(headers or {}, **{'Content-Type': 'application/json'})
        return self.url_open('/web/dataset/call_kw/res.users/read',
                             data=json.dumps(payload), headers=headers).json()

    def _from_browser(self):
        return {'Origin': self.base_url(), 'Referer': self.base_url() + '/web'}

    def _csrf(self, html):
        return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)

    def _change(self, old, new):
        page = self.url_open(CHANGE_URL)
        self.assertEqual(page.status_code, 200)
        return self.url_open(CHANGE_URL, data={
            'csrf_token': self._csrf(page.text), 'old_password': old,
            'new_password': new, 'confirm_password': new}, allow_redirects=False)

    # tests --------------------------------------------------------------
    def test_who_can_expire(self):
        # installing stamped everybody: nobody starts with an old password
        self.assertFalse(self.env['res.users'].with_context(active_test=False).search(
            [('password_write_date', '=', False)]))
        self.assertFalse(self.user._password_is_expired())
        self._expire(self.user)
        self.assertTrue(self.user._password_is_expired())
        # a password set by an administrator starts the clock again
        self.user.write({'password': NEW_PASSWORD})
        self.assertFalse(self.user._password_is_expired())
        # a typo in the period cannot go below 7 days
        self._param('password_expiry_policy.days', '1')
        self.user.write({'password_write_date': fields.Datetime.now() - timedelta(days=6)})
        self.assertFalse(self.user._password_is_expired())
        # logs in with Google, Microsoft or LDAP only
        self._expire(self.user)
        self.env.cr.execute('UPDATE res_users SET password = NULL WHERE id = %s', (self.user.id,))
        self.assertFalse(self.user._password_is_expired())
        for admin in (self.env['res.users'].browse(SUPERUSER_ID), self.env.ref('base.user_admin')):
            self._expire(admin)
            self.assertFalse(admin._password_is_expired())

    def test_only_administrator_is_never_expired(self):
        admin = new_test_user(self.env, 'expiry_admin', 'base.group_user,base.group_system',
                              password=PASSWORD)
        self._expire(admin)
        self.assertTrue(admin._password_is_expired())
        group = self.env.ref('base.group_system')
        admins = group.all_user_ids if 'all_user_ids' in group._fields else group.users
        admins.filtered(lambda u: u.id not in (SUPERUSER_ID, admin.id)).write({'active': False})
        self.assertFalse(admin._password_is_expired())
        self.assertFalse(admin.password_expiry_date)

    def test_expired_session_loses_access_until_new_password(self):
        self.authenticate('expiry_user', PASSWORD)
        self.assertIn('result', self._rpc(self._from_browser()))
        self._expire(self.user)

        response = self._get_page('/web')
        self.assertEqual(response.status_code, 303)
        self.assertIn(CHANGE_URL, response.headers['Location'])
        # the tab that was already open
        answer = self._rpc(self._from_browser())
        self.assertNotIn('result', answer)
        self.assertEqual(answer['error']['code'], 100)
        # a file download is refused too, without logging the user out
        download = '/web/content?model=res.users&field=login&id=%s' % self.user.id
        self.assertEqual(self.url_open(download, headers=self._from_browser()).status_code, 403)
        # a script using JSON-RPC names no calling page and keeps working
        self.assertIn('result', self._rpc())

        response = self._change(PASSWORD, PASSWORD + ' ')  # same after strip
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.user._password_is_expired())
        response = self._change('wrong', NEW_PASSWORD)
        self.assertEqual(response.status_code, 200)

        response = self._change(PASSWORD, NEW_PASSWORD)
        self.assertEqual(response.status_code, 303)
        self.assertNotIn('/web/login', response.headers['Location'])
        self.assertFalse(self.user._password_is_expired())
        self.assertIn('result', self._rpc(self._from_browser()))
        response = self._get_page('/web')
        self.assertNotIn(CHANGE_URL, response.headers.get('Location', ''))
        self.assertNotIn('/web/login', response.headers.get('Location', ''))

    def test_expired_user_can_log_out(self):
        self.authenticate('expiry_user', PASSWORD)
        self._expire(self.user)
        response = self._get_page('/web/session/logout')
        self.assertNotIn(CHANGE_URL, response.headers.get('Location', ''))
        response = self._get_page('/web/login')
        self.assertEqual(response.status_code, 200)

    def test_api_key_and_rpc_password_still_work(self):
        Keys = self.env['res.users.apikeys'].with_user(self.user)
        args = ['rpc', 'expiry test']
        if 'expiration_date' in inspect.signature(Keys._generate).parameters:
            args.append(datetime.now() + timedelta(days=1))
        key = Keys._generate(*args)
        self._expire(self.user)
        for secret in (key, PASSWORD):
            body = xmlrpc.client.dumps(
                (self.env.cr.dbname, self.user.id, secret, 'res.users', 'read',
                 [[self.user.id], ['login']]), 'execute_kw')
            response = self.url_open('/xmlrpc/2/object', data=body,
                                     headers={'Content-Type': 'text/xml'})
            (result,), _name = xmlrpc.client.loads(response.content)
            self.assertEqual(result[0]['login'], 'expiry_user')

    def test_two_factor_login_still_works(self):
        if 'totp_secret' not in self.user._fields:
            return  # two-factor authentication is not installed
        secret = 'JBSWY3DPEHPK3PXP'
        self.env.cr.execute('UPDATE res_users SET totp_secret = %s WHERE id = %s',
                            (secret, self.user.id))
        self._expire(self.user)
        page = self.url_open('/web/login')
        page = self.url_open('/web/login', data={
            'csrf_token': self._csrf(page.text), 'login': 'expiry_user', 'password': PASSWORD})
        self.assertIn('totp_token', page.text)
        digest = hmac.new(base64.b32decode(secret), struct.pack('>Q', int(time.time() // 30)),
                          hashlib.sha1).digest()
        start = digest[-1] & 15
        code = (struct.unpack('>I', digest[start:start + 4])[0] & 0x7fffffff) % 1000000
        self.url_open('/web/login/totp', data={
            'csrf_token': self._csrf(page.text), 'totp_token': '%06d' % code},
            allow_redirects=False)
        self.assertIn(CHANGE_URL, self._get_page('/web').headers.get('Location', ''))
        self.assertEqual(self._change(PASSWORD, NEW_PASSWORD).status_code, 303)
        response = self._get_page('/web')
        self.assertNotIn('/web/login', response.headers.get('Location', ''))
        self.assertNotIn(CHANGE_URL, response.headers.get('Location', ''))

    def test_oauth_token_login_still_works(self):
        if 'oauth_access_token' not in self.user._fields:
            return  # OAuth sign-in is not installed
        provider = self.env['auth.oauth.provider'].search([], limit=1)
        self.user.write({'oauth_provider_id': provider.id, 'oauth_uid': 'abc',
                         'oauth_access_token': 'token-from-the-provider'})
        self._expire(self.user)
        # no Odoo password at all: never asked for one
        self.env.cr.execute('UPDATE res_users SET password = NULL WHERE id = %s', (self.user.id,))
        self.authenticate('expiry_user', 'token-from-the-provider')
        self.assertNotIn(CHANGE_URL, self._get_page('/web').headers.get('Location', ''))
        self.assertIn('result', self._rpc(self._from_browser()))
