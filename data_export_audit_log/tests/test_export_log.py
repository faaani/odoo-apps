# -*- coding: utf-8 -*-
# Part of data_export_audit_log. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import json
from unittest.mock import patch

from odoo import http
from odoo.exceptions import AccessError
from odoo.service import server
from odoo.tests import HttpCase, new_test_user, tagged
from odoo.tools import config

SECRET = 'Zebulon Quartz'
FIELDS = [{'name': n, 'label': n.title(), 'type': 'char'}
          for n in ('name', 'email')]


@tagged('post_install', '-at_install')
class TestExportLog(HttpCase):

    @classmethod
    def setUpClass(cls):
        super(TestExportLog, cls).setUpClass()
        # started with --http-port=0: tell the client the port really used
        if not config['http_port']:
            port = server.server.httpd.server_port
            cls.addClassCleanup(config.options.__setitem__, 'http_port', 0)
            config.options['http_port'] = port

    def setUp(self):
        super(TestExportLog, self).setUp()
        self.user = new_test_user(
            self.env, 'export_test',
            'base.group_user,base.group_allow_export,base.group_partner_manager')
        # more than one export batch (1000 records)
        self.partners = self.env['res.partner'].create([
            {'name': '%s %04d' % (SECRET, i), 'email': 'z%d@secret.example' % i,
             'is_company': bool(i % 2)}
            for i in range(1005)])
        self.domain = [('id', 'in', self.partners.ids)]
        self.Log = self.env['export.audit.log']

    def _post(self, url, **kwargs):
        self.authenticate('export_test', 'export_test')
        last = self.Log.search([], limit=1).id or 0
        kwargs.setdefault('data', {})['csrf_token'] = (
            self.csrf_token() if hasattr(self, 'csrf_token')  # 20.0
            else (getattr(http, 'WebRequest', None)  # 14.0, 15.0
                  or http.Request).csrf_token(self))
        response = self.url_open(url, **kwargs)
        self.assertEqual(response.status_code, 200, response.text[:2000])
        self.assertTrue(response.content)
        self.env.cr.precommit.run()
        self.env['export.audit.log'].invalidate_model() if hasattr(
            self.Log, 'invalidate_model') else self.Log.invalidate_cache()
        return self.Log.search([('id', '>', last)])

    def _export(self, fmt, ids=False, groupby=(), import_compat=False):
        data = {'model': 'res.partner', 'fields': FIELDS, 'ids': ids,
                'domain': self.domain, 'import_compat': import_compat,
                'context': {}, 'groupby': list(groupby)}
        return self._post('/web/export/%s' % fmt, data={
            'data': json.dumps(data)})

    def assertLogged(self, logs, count, fields='name, email'):
        self.assertEqual(
            [(log.user_id, log.model_name, log.record_count, log.field_list)
             for log in logs],
            [(self.user, 'res.partner', count, fields)])
        # the values that left are not copied into the log
        stored = str(logs.read())
        self.assertNotIn(SECRET, stored)
        self.assertNotIn('secret.example', stored)

    def test_list_exports(self):
        for fmt in ('csv', 'xlsx'):
            self.assertLogged(self._export(fmt), 1005)
            self.assertLogged(self._export(fmt, ids=self.partners.ids[:3]), 3)
            self.assertLogged(self._export(fmt, import_compat=True), 1005)

    def test_grouped_export(self):
        self.assertLogged(self._export('xlsx', groupby=['is_company']), 1005)
        self.assertLogged(self._export(
            'xlsx', ids=self.partners.ids[:4], groupby=['is_company']), 4)

    def test_pivot_download(self):
        head = {'title': SECRET, 'width': 1, 'height': 1, 'is_bold': False}
        table = {
            'model': 'res.partner', 'title': 'Contacts',
            'col_group_headers': [[head]],
            'measure_headers': [dict(head, title='Count')],
            'origin_headers': [], 'origin_count': 1, 'measure_count': 1,
            'rows': [{'title': SECRET, 'indent': 0,
                      'values': [{'is_bold': False, 'value': 7}]}],
        }
        logs = self._post(
            '/web/pivot/export_xlsx',
            files={'data': ('data.json', json.dumps(table), 'application/json')})
        self.assertLogged(logs, 0, 'Pivot table: Count')

    def test_wizard_lines_and_the_log_itself(self):
        """Any list a user can export, also temporary ones and the log."""
        wizard = self.env['res.config.settings'].create({})
        entry = self.Log.sudo().create(
            {'user_login': 'x', 'model_name': 'res.partner'})
        for records in (wizard, entry):
            records.export_data(['id'])
            self.env.cr.precommit.run()
            self.assertEqual(self.Log.search_count(
                [('model_name', '=', records._name)]), 1, records._name)

    def test_export_after_a_rollback_is_logged(self):
        """A request retried after a concurrent update rolls back and runs
        again on the same cursor."""
        partner = self.partners[:1]
        partner.export_data(['name'])
        self.env.cr.precommit.clear()  # what cr.rollback() does
        before = self.Log.search_count([])
        partner.export_data(['name'])
        self.env.cr.precommit.run()
        self.assertEqual(self.Log.search_count([]), before + 1)

    def test_failing_log_does_not_block_the_export(self):
        def broken(model, vals_list):
            model.env.cr.execute('SELECT no_such_column FROM res_users')

        with patch.object(type(self.Log), 'create', broken), \
                self.assertLogs('odoo', 'WARNING'):
            logs = self._export('csv')
        self.assertFalse(logs)
        self.assertTrue(self.env['res.users'].search_count([]))
        with patch.object(type(self.env['res.partner']), '_audit_format_field_list',
                          side_effect=ValueError), \
                self.assertLogs('odoo', 'WARNING'):
            data = self.partners[:1].export_data(['name'])
        self.assertEqual(data['datas'], [[SECRET + ' 0000']])

    def test_users_cannot_change_the_trail(self):
        log = self.Log.sudo().create({
            'user_id': self.user.id, 'user_login': self.user.login,
            'model_name': 'res.partner', 'record_count': 5})
        admin = new_test_user(self.env, 'export_admin', 'base.group_system')
        for user in (self.user, admin):
            mine = log.with_user(user)
            with self.assertRaises(AccessError):
                mine.write({'record_count': 0})
            with self.assertRaises(AccessError):
                self.Log.with_user(user).create(
                    {'user_login': 'x', 'model_name': 'x'})
        with self.assertRaises(AccessError):
            log.with_user(self.user).unlink()
        self.assertEqual(log.record_count, 5)
