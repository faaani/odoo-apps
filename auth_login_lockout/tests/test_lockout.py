# -*- coding: utf-8 -*-
# Part of auth_login_lockout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import base64
import hashlib
import hmac
import inspect
import json
import re
import struct
import time
from datetime import datetime, timedelta
from unittest.mock import patch

from psycopg2.pool import PoolError

from odoo.exceptions import AccessDenied
from odoo.service import server
from odoo.tests.common import HttpCase, tagged, get_db_name
from odoo.tools import config

from odoo.addons.auth_login_lockout.models import gate

PASSWORD = 'Right-Passw0rd-42'
STRANGER = '203.0.113.9'


@tagged('post_install', '-at_install')
class TestLoginLockout(HttpCase):

    def setUp(self):
        super(TestLoginLockout, self).setUp()
        # Odoo's own per-address cooldown would hide what is tested here
        icp = self.env['ir.config_parameter'].sudo()
        (getattr(icp, 'set_str', None) or icp.set_param)('base.login_cooldown_after', '0')
        # a test run on a random port leaves 0 in the option that url_open reads
        if not config['http_port']:
            port = server.server.httpd.server_port
            self.patch(config, 'options', dict(config.options, http_port=port))
        self.user = self._user('lockout.user@example.com')

    # helpers ---------------------------------------------------------------
    def _user(self, login, group='base.group_user'):
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'email': login, 'password': PASSWORD,
            groups: [(6, 0, [self.env.ref(group).id])],
        })

    def _form(self, url, values):
        page = self.url_open(url).text
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        return self.url_open(url, data=dict(values, csrf_token=token),
                             allow_redirects=False, timeout=30)

    def _web(self, login, password=PASSWORD):
        self.authenticate(None, None)
        return self._form('/web/login', {'login': login, 'password': password})

    def assertIn_(self, login, password=PASSWORD):
        self.assertEqual(self._web(login, password).status_code, 303, 'login refused')

    def assertOut(self, login, password=PASSWORD):
        response = self._web(login, password)
        self.assertEqual(response.status_code, 200, 'login accepted')
        return re.search(r'alert-danger[^>]*>(.*?)</', response.text, re.S).group(1).strip()

    def _guess(self, login, times=5):
        for _i in range(times):
            self.assertOut(login, 'wrong')

    def _from(self, ip):
        return patch.object(gate, 'remote_ip', lambda: ip)

    def _age(self, minutes, ids=None):
        self.env['auth.login.attempt']._flush_attempts()
        self.env.cr.execute(
            "UPDATE auth_login_attempt SET create_date = create_date - %s * interval '1 minute'"
            " WHERE %s OR id = ANY(%s)", (minutes, ids is None, ids or []))
        self._forget()

    def _forget(self):
        if hasattr(self.env, 'invalidate_all'):
            self.env.invalidate_all()
        else:
            self.env.cache.invalidate()

    def _rows(self, login, result=None):
        self._forget()
        domain = [('login', '=', login)] + ([('result', '=', result)] if result else [])
        return self.env['auth.login.attempt'].search(domain)

    def _rpc(self, service, method, *args):
        payload = {'jsonrpc': '2.0', 'method': 'call', 'id': 1,
                   'params': {'service': service, 'method': method, 'args': list(args)}}
        return self.url_open('/jsonrpc', data=json.dumps(payload),
                             headers={'Content-Type': 'application/json'},
                             timeout=30).json()

    def _call(self, secret):
        """The password check behind every XML-RPC / JSON-RPC call. Called directly:
        over HTTP the test cursor would roll our own cursor back with the request."""
        users = self.registry['res.users']
        try:
            if hasattr(users, '_check_uid_passwd'):
                self.env['res.users']._check_uid_passwd(self.user.id, secret)
            else:
                users.check(get_db_name(), self.user.id, secret)
        except AccessDenied:
            return False
        return True

    # tests -----------------------------------------------------------------
    def test_lock_refuses_right_password_and_ends_on_time(self):
        login = self.user.login
        self._guess(login, 4)
        # slow guessing: the lock still lasts the full time from the fifth failure
        self._age(12)
        self._guess(login, 1)
        self.assertOut(login)
        self._age(14)
        self.assertOut(login)
        self.assertEqual(len(self._rows(login, 'failed')), 5, 'knocking must not extend the lock')
        self._age(2)
        self.assertIn_(login)

    def test_administrator_gets_in_while_a_stranger_guesses(self):
        boss = self._user('lockout.boss@example.com', 'base.group_system')
        self.assertIn_(boss.login)
        with self._from(STRANGER):
            self._guess(boss.login)
            self.assertOut(boss.login)
        self.assertIn_(boss.login)
        # the administrator logging in must not give the stranger new guesses
        with self._from(STRANGER):
            self.assertOut(boss.login)
        # and can release a colleague who never logged in from that address
        self._guess(self.user.login)
        self.assertOut(self.user.login)
        self._rows(self.user.login).with_user(boss).action_release_lockout()
        self.assertIn_(self.user.login)

    def test_own_account_with_the_same_login_in_capitals_resets_nothing(self):
        twin = self._user(self.user.login.upper())
        self._guess(self.user.login, 4)
        self.assertIn_(twin.login)
        self._guess(self.user.login, 1)
        self.assertOut(self.user.login)

    def test_stranger_cannot_tell_which_logins_exist(self):
        answers = []
        for login in (self.user.login, 'nobody.here@example.com'):
            seen = [self.assertOut(login, 'wrong') for _i in range(5)]
            seen.append(self.assertOut(login))
            self.assertEqual(len(self._rows(login, 'failed')), 5)
            self.assertEqual(len(self._rows(login, 'blocked')), 1)
            rpc = self._rpc('common', 'authenticate', get_db_name(), login, PASSWORD, {})
            answers.append((seen, rpc.get('result'), 'error' in rpc))
        self.assertEqual(answers[0], answers[1])

    def test_rpc_guesses_are_counted_and_api_keys_keep_working(self):
        keys = self.env['res.users.apikeys'].with_user(self.user)
        args = ['rpc', 'test']
        if 'expiration_date' in inspect.signature(keys._generate).parameters:
            args.append(datetime.now() + timedelta(days=1))
        key = keys._generate(*args)
        program = '192.0.2.10'
        with self._from(program):
            self.assertTrue(self._call(PASSWORD))
        with self._from(STRANGER):
            for number in range(5):
                self.assertFalse(self._call('wrong%s' % number))
            self.assertFalse(self._call(PASSWORD), 'a cached password must be refused too')
        with self._from(program):
            self.assertTrue(self._call(PASSWORD), 'the address the program uses is not locked')
        with self._from('198.51.100.7'):
            self.assertFalse(self._call(PASSWORD))
            self.assertOut(self.user.login)
            self.assertTrue(self._call(key))
            answer = self._rpc('common', 'authenticate', get_db_name(), self.user.login, key, {})
            self.assertEqual(answer.get('result'), self.user.id)

    def test_success_without_an_address_resets_nothing(self):
        # XML-RPC and JSON-RPC calls reach the check without a source address,
        # so a program logging in must not clear what a stranger tried
        with self._from(''):
            for number in range(4):
                self.assertFalse(self._call('wrong%s' % number))
            self.assertTrue(self._call(PASSWORD))
            self.assertFalse(self._call('wrong4'))
            self.assertFalse(self._call(PASSWORD))

    def test_a_busy_database_does_not_open_the_door(self):
        reached = []
        with patch.object(gate, 'PENDING_WAIT', 0):
            with patch.object(gate, '_enter', side_effect=PoolError('full')):
                try:
                    gate.run(self.env.registry, self.user.login, lambda: reached.append(1))
                except AccessDenied:
                    reached.append('refused')
        # a mistake in this module, on the other hand, must not lock everybody out
        with patch.object(gate, '_enter', side_effect=KeyError('bug')):
            gate.run(self.env.registry, self.user.login, lambda: reached.append('allowed'))
        self.assertEqual(reached, ['refused', 'allowed'])

    def test_parallel_attempts_cannot_pass_the_limit(self):
        reached = []

        def check():
            # a second request arrives while this password is being checked
            reached.append(1)
            if len(reached) < 20:
                gate.run(self.env.registry, self.user.login, check)
            raise AccessDenied()

        with patch.object(gate, 'PENDING_WAIT', 0):
            # not assertRaises: it rolls back what was recorded
            try:
                gate.run(self.env.registry, self.user.login, check)
            except AccessDenied:
                pass
        self.assertEqual(len(reached), 5)
        self.assertEqual(len(self._rows(self.user.login, 'failed')), 5)

    def test_two_factor_login(self):
        secret = base64.b32encode(b'lockout-test-secret!').decode()
        self.user.sudo().write({'totp_secret': secret})

        def code(offset=0):
            digest = hmac.new(base64.b32decode(secret),
                              struct.pack('>Q', int(time.time() / 30) + offset), hashlib.sha1).digest()
            start = digest[-1] & 0xf
            number = struct.unpack('>I', digest[start:start + 4])[0] & 0x7fffffff
            return '%06d' % (number % 10 ** 6)

        def second_step(token):
            self.assertIn_(self.user.login)
            return self._form('/web/login/totp', {'totp_token': token}).status_code == 303

        self.assertTrue(second_step(code()))
        # Odoo 19 and later limit the guessing of codes themselves
        if not hasattr(self.env['res.users'], '_totp_check'):
            return
        for _i in range(5):
            valid = {code(-1), code(0), code(1)}
            self.assertFalse(second_step(next(c for c in ('000000', '111111', '222222', '333333') if c not in valid)))
        self.assertFalse(second_step(code()), 'the code step must be locked')
        self._age(16)
        self.assertTrue(second_step(code()))

    def test_alert_and_settings_limits(self):
        settings = self.env['res.config.settings'].create({
            'lockout_enabled': True, 'lockout_alert': True,
            'lockout_max_attempts': 5, 'lockout_minutes': 2000000000,
            'lockout_retention_days': 30})
        settings.set_values()
        config = self.env['auth.login.attempt']._lockout_config()
        self.assertEqual(config['lock_minutes'], 1440)
        # also when the parameter is written by hand
        icp = self.env['ir.config_parameter'].sudo()
        (getattr(icp, 'set_str', None) or icp.set_param)(
            'auth_login_lockout.lock_minutes', '2000000000')
        self.assertEqual(self.env['auth.login.attempt']._lockout_config()['lock_minutes'], 1440)
        self._user('lockout.boss2@example.com', 'base.group_system')
        mixed = self._user('Mixed.Case@Example.com')
        before = self.env['mail.mail'].search([('subject', 'like', 'mixed.case@')])
        self._guess(mixed.login, 6)
        sent = self.env['mail.mail'].search([('subject', 'like', 'mixed.case@')]) - before
        self.assertEqual(len(sent), 1)
