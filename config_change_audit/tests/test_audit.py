# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged

MASK = '********'
# never to be found anywhere in the log
LEAK = 'Zz9LEAK'


@tagged('post_install', '-at_install')
class TestConfigChangeAudit(TransactionCase):

    def setUp(self):
        super(TestConfigChangeAudit, self).setUp()
        self.icp = self.env['ir.config_parameter'].sudo()
        self.audit = self.env['config.change.audit']

    def _set(self, key, value):
        # Odoo 20 replaced set_param() with typed setters
        if hasattr(self.icp, 'set_str'):
            self.icp.set_str(key, value)
        else:
            self.icp.set_param(key, value)

    def _param(self, key):
        return self.icp.search([('key', '=', key)])

    def _rows(self, key):
        return self.audit.search([('key', '=', key)], order='id')

    def _assert_no_leak(self):
        self.env.cr.execute(
            "SELECT key, old_value, new_value FROM config_change_audit "
            "WHERE old_value LIKE %s OR new_value LIKE %s",
            ['%' + LEAK + '%'] * 2)
        self.assertEqual(self.env.cr.fetchall(), [])

    def test_create_update_rename_delete(self):
        self._set('x_audit.url', 'one')
        self._set('x_audit.url', 'two')
        self._set('x_audit.url', 'two')  # no change, no row
        self._param('x_audit.url').write({'key': 'x_audit.url2'})
        self._param('x_audit.url2').unlink()
        rows = self.audit.search(
            [('key', 'in', ['x_audit.url', 'x_audit.url2'])], order='id')
        self.assertEqual(
            [(r.operation, r.old_value, r.new_value, r.previous_key) for r in rows],
            [('create', False, 'one', False),
             ('write', 'one', 'two', False),
             ('write', 'two', 'two', 'x_audit.url'),
             ('unlink', 'two', False, False)])
        self.assertEqual(rows.mapped('user_id'), self.env.user)

    def test_typed_setters_are_logged(self):
        if hasattr(self.icp, 'set_str'):
            setters = [('str', self.icp.set_str, 'a', 'b'),
                       ('bool', self.icp.set_bool, True, False),
                       ('int', self.icp.set_int, 1, 2),
                       ('float', self.icp.set_float, 1.5, 2.5)]
        else:
            setters = [(name, self.icp.set_param, first, second)
                       for name, first, second in [('str', 'a', 'b'), ('int', 1, 2)]]
        for name, setter, first, second in setters:
            key = 'x_audit.typed_%s' % name
            setter(key, first)
            setter(key, second)
            self.assertEqual(
                [(r.operation, r.new_value) for r in self._rows(key)],
                [('create', str(first)), ('write', str(second))], name)
            setter('x_audit.%s_password' % name, first)
            self.assertEqual(self._rows('x_audit.%s_password' % name).new_value, MASK)

    def test_secret_keys_are_never_readable(self):
        keys = ['x.api_key', 'x.client_secret', 'x.access_token', 'x.smtp_password',
                'x.db_passwd', 'x.ftp_pwd', 'x.credentials', 'x.passphrase',
                'cloud_storage_google_account_info']
        for key in keys:
            self._set(key, LEAK + '1')
            self._set(key, LEAK + '2')
            self._param(key).unlink()
            self.assertEqual(self._rows(key).mapped('is_masked'), [True] * 3, key)
        # renaming away from a secret name, even to one of the module's own keys
        self._set('x.api_key', LEAK)
        self._param('x.api_key').write({'key': 'x.harmless'})
        self._param('config_change_audit.retention_days').unlink()
        self._set('x.api_key', LEAK)
        self._param('x.api_key').write({'key': 'config_change_audit.retention_days'})
        self._assert_no_leak()

    def test_secrets_inside_values_are_masked(self):
        values = [
            '{"type": "service_account", "private_key": "%s"}' % LEAK,
            '-----BEGIN RSA PRIVATE KEY-----\n%s' % LEAK,
            'smtp://bob:%s@mail.example.com:587' % LEAK,
            'https://example.com/hook?token=%s' % LEAK,
            'Bearer %s-abcdefgh' % LEAK,
        ]
        for number, value in enumerate(values):
            key = 'x_audit.endpoint%s' % number
            self._set(key, value)
            self.assertEqual(self._rows(key).new_value, MASK, value)
            self._set(key, 'plain')
        self._assert_no_leak()
        self._set('x_audit.site', 'https://example.com:8069/web?db=demo')
        self.assertEqual(self._rows('x_audit.site').new_value,
                         'https://example.com:8069/web?db=demo')

    def test_empty_pattern_list(self):
        # a stored empty value means the default list, never "mask nothing"
        self._set('config_change_audit.secret_patterns', 'token')
        self._param('config_change_audit.secret_patterns').write({'value': ''})
        self._set('x.password', LEAK)
        self._assert_no_leak()
        # the settings screen left empty is the explicit way to mask nothing
        settings = self.env['res.config.settings'].create(
            {'config_audit_secret_patterns': False, 'config_audit_enabled': True})
        settings.set_values()
        self._set('x.other_password', 'visible')
        self.assertEqual(self._rows('x.other_password').new_value, 'visible')

    def test_rows_stored_readable_are_masked_on_update(self):
        row = self.audit.sudo().create({
            'key': 'cloud_storage_google_account_info', 'operation': 'write',
            'old_value': LEAK, 'new_value': LEAK})
        plain = self.audit.sudo().create({
            'key': 'x.plain', 'operation': 'create', 'new_value': 'hello'})
        self.audit._config_audit_mask_stored()
        self.assertEqual((row.old_value, row.new_value, row.is_masked), (MASK, MASK, True))
        self.assertEqual(plain.new_value, 'hello')

    def test_switch_off_and_retention(self):
        self._set('config_change_audit.enabled', 'False')
        self._set('x_audit.quiet', '1')
        self.assertFalse(self._rows('x_audit.quiet'))
        self.assertTrue(self._rows('config_change_audit.enabled'))
        old = self.audit.sudo().create({
            'key': 'x.old', 'operation': 'create',
            'change_date': fields.Datetime.now() - timedelta(days=40)})
        self._set('config_change_audit.retention_days', '0')
        self.audit._gc_audit_log()
        self.assertTrue(old.exists())
        self._set('config_change_audit.retention_days', '30')
        self.audit._gc_audit_log()
        self.assertFalse(old.exists())
        self.assertTrue(self._rows('config_change_audit.enabled'))

    def test_only_administrators_read_and_nobody_edits(self):
        self._set('x_audit.url', 'one')
        row = self._rows('x_audit.url')
        employee = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Audit Employee', 'login': 'audit_employee'})
        with self.assertRaises(AccessError):
            row.with_user(employee).read(['new_value'])
        admin = self.env.ref('base.user_admin')
        with self.assertRaises(AccessError):
            row.with_user(admin).write({'new_value': 'forged'})
        with self.assertRaises(AccessError):
            row.with_user(admin).unlink()
