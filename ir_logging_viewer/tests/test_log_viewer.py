# -*- coding: utf-8 -*-
import datetime
from datetime import timedelta
from types import SimpleNamespace

import pytz
from lxml import etree

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestLogViewer(TransactionCase):

    def setUp(self):
        super(TestLogViewer, self).setUp()
        self.Log = self.env['ir.logging']
        self.env.cr.execute('DELETE FROM ir_logging')

    def _log(self, message, age=timedelta(), level='INFO', created=None):
        self.env.cr.execute(
            "INSERT INTO ir_logging (create_date, type, name, level, message, path, func, line)"
            " VALUES (%s, 'server', 'test', %s, %s, 'p', 'f', '1') RETURNING id",
            (created or fields.Datetime.now() - age, level, message))
        return self.env.cr.fetchone()[0]

    def _left(self):
        return sorted(self.Log.search([]).mapped('message'))

    def _user(self, login, group):
        field = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login,
            field: [(6, 0, [self.env.ref(group).id])],
        })

    def _wizard(self, **vals):
        admin = self.env.ref('base.user_admin')
        return self.env['ir.logging.clear.wizard'].with_user(admin).create(vals)

    def test_severity_and_preview(self):
        log = self.Log.browse(self._log('boom\n' + 'x' * 500, level='error'))
        self.assertEqual(log.severity, 'error')
        self.assertEqual(log.message_preview, 'boom ...')

    def test_cleanup_follows_the_settings(self):
        self._log('old', timedelta(days=10, hours=1))
        self._log('young', timedelta(days=9, hours=23))
        self.Log._logging_viewer_set_retention(False, 10)
        self.assertEqual(self.Log._logging_viewer_gc(), 0)
        self.assertEqual(self._left(), ['old', 'young'])
        self.Log._logging_viewer_set_retention(True, 10)
        self.assertEqual(self.Log._logging_viewer_gc(), 1)
        self.assertEqual(self._left(), ['young'])

    def test_wizard_deletes_what_it_announces(self):
        self._log('old', timedelta(days=40))
        self._log('young')
        with self.assertRaises(UserError):
            self._wizard(days=30).action_clear()
        huge = self._wizard(days=2000000, confirm=True)
        self.assertEqual(huge.match_count, 0)
        huge.action_clear()
        self.assertEqual(self._left(), ['old', 'young'])
        wizard = self._wizard(days=30, confirm=True)
        self.assertEqual(wizard.match_count, 1)
        wizard.action_clear()
        self.assertEqual(self._left(), ['young'])
        self._wizard(mode='all', confirm=True).action_clear()
        self.assertEqual(self._left(), [])

    def test_deletion_respects_record_rules(self):
        model = self.env['ir.model']._get('ir.logging')
        domain = "[('level', '!=', 'CRITICAL')]"
        if 'ir.access' in self.env:
            self.env['ir.access'].create({
                'name': 'keep critical', 'model_id': model.id,
                'operation': 'd', 'domain': domain})
        else:
            self.env['ir.rule'].create({
                'name': 'keep critical', 'model_id': model.id,
                'domain_force': domain, 'perm_read': False,
                'perm_write': False, 'perm_create': False})
        self._log('keep', level='CRITICAL')
        self._log('drop')
        admin = self.env.ref('base.user_admin')
        try:
            self._wizard(mode='all', confirm=True).with_user(admin).action_clear()
        except AccessError:
            # Refusing altogether is fine too: nothing protected may go.
            pass
        self.assertIn('keep', self._left())

    def test_only_administrators(self):
        self._log('secret')
        users = [
            self._user('viewer_employee', 'base.group_user'),
            self._user('viewer_portal', 'base.group_portal'),
            self.env.ref('base.public_user'),
        ]
        for user in users:
            with self.assertRaises(AccessError):
                self.Log.with_user(user).search([])
            with self.assertRaises(AccessError):
                self.Log.with_user(user).search([], limit=1).unlink()
            with self.assertRaises(AccessError):
                self.env['ir.logging.clear.wizard'].with_user(user).create({})
        rights = self._user('viewer_rights', 'base.group_erp_manager')
        with self.assertRaises(AccessError):
            self.env['ir.logging.clear.wizard'].with_user(rights).create(
                {'mode': 'all', 'confirm': True}).action_clear()
        self.assertEqual(self._left(), ['secret'])

    def test_date_filters_use_the_users_day(self):
        """Entries written just after local midnight belong to that day."""
        zone = pytz.timezone('Asia/Karachi')  # UTC+5
        today = datetime.date(2026, 3, 15)

        class Local(object):
            def __init__(self, value):
                self.value = value

            def to_utc(self):
                return zone.localize(self.value).astimezone(pytz.utc)

        names = {
            'context_today': lambda: today,
            'datetime': SimpleNamespace(
                datetime=SimpleNamespace(
                    combine=lambda d, t: Local(datetime.datetime.combine(d, t))),
                time=datetime.time, timedelta=timedelta),
        }
        arch = etree.fromstring(
            self.env.ref('ir_logging_viewer.view_ir_logging_viewer_search').arch)
        for name, days in (('date_today', 0), ('date_last_7_days', 7),
                           ('date_last_30_days', 30)):
            self.env.cr.execute('DELETE FROM ir_logging')
            start = datetime.datetime.combine(
                today - timedelta(days=days), datetime.time(0, 0))
            start -= timedelta(hours=5)  # local midnight, as UTC
            self._log('inside', created=start + timedelta(minutes=30))
            self._log('outside', created=start - timedelta(minutes=30))
            expression = arch.find(".//filter[@name='%s']" % name).get('domain')
            domain = eval(expression, names)
            self.assertEqual(
                self.Log.search(domain).mapped('message'), ['inside'], name)
