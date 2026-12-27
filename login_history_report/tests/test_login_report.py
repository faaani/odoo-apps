# -*- coding: utf-8 -*-
# Part of login_history_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from lxml import etree

from odoo import sql_db
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval

MODULE = 'login_history_report'


@tagged('post_install', '-at_install')
class TestLoginReport(TransactionCase):

    def setUp(self):
        super().setUp()
        self.report = self.env['login.history.report']
        self.admin = self._user('lhr_admin', 'base.group_system')
        self.employee = self._user('lhr_employee', 'base.group_user')
        self.portal = self._user('lhr_portal', 'base.group_portal')

    def _user(self, login, group, **vals):
        users = self.env['res.users']
        name = 'group_ids' if 'group_ids' in users._fields else 'groups_id'
        vals.update({'name': login, 'login': login, name: [(6, 0, [self.env.ref(group).id])]})
        return users.with_context(no_reset_password=True).create(vals)

    def _menus(self, user):
        # the menus the web client receives for this user
        return self.env['ir.ui.menu'].with_user(user).load_menus(False)

    def _flush(self):
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
            self.env.invalidate_all()
        else:
            self.env['base'].flush()
            self.env.cache.invalidate()

    def _log(self, user, days, hours=1):
        self._flush()
        self.env.cr.execute(
            "INSERT INTO res_users_log (create_uid, create_date) VALUES "
            "(%s, (now() AT TIME ZONE 'UTC') - make_interval(days => %s, hours => %s))",
            (user.id, days, hours))

    def _line(self, user):
        self._flush()
        return self.report.browse(user.id)

    def test_latest_login_wins_and_never_logged_is_flagged(self):
        self._log(self.employee, 200)
        self._log(self.employee, 45)
        self._log(self.employee, 120)
        line = self._line(self.employee)
        self.assertEqual((line.days_since_login, line.activity_status, line.never_logged), (45, 'idle', False))
        line = self._line(self.portal)
        self.assertEqual((line.activity_status, line.never_logged, line.user_type), ('never', True, 'portal'))
        self.assertFalse(line.last_login)

    def test_active_filter_agrees_with_status(self):
        arch = etree.fromstring(self.env.ref(MODULE + '.view_login_history_report_search').arch)
        domain = safe_eval(arch.xpath("//filter[@name='active_30']")[0].get('domain'))
        self._log(self.employee, 29, 23)
        self._log(self.admin, 30)
        self._flush()
        found = self.report.search(domain + [('id', 'in', (self.employee | self.admin).ids)])
        self.assertEqual(found.ids, self.employee.ids)
        self.assertEqual(found.activity_status, 'recent')
        self.assertEqual(self._line(self.admin).activity_status, 'idle')

    def test_only_administrators_see_other_logins(self):
        self._log(self.admin, 3)
        self._flush()
        lines = self.report.with_user(self.admin).search([('id', 'in', (self.admin | self.employee).ids)])
        self.assertEqual(len(lines), 2)
        menu = self.env.ref(MODULE + '.menu_login_history_report')
        self.assertIn(menu.id, self._menus(self.admin))
        manager = self._user('lhr_access_manager', 'base.group_erp_manager')
        for user in (self.employee, self.portal, manager):
            report = self.report.with_user(user)
            self._flush()
            with self.assertRaises(AccessError):
                report.search([])
            with self.assertRaises(AccessError):
                report.search_count([])
            with self.assertRaises(AccessError):
                report.browse(self.admin.id).read(['last_login'])
            with self.assertRaises(AccessError):
                if hasattr(report, 'formatted_read_group'):
                    report.formatted_read_group([], ['activity_status'], ['__count'])
                else:
                    report.read_group([], ['activity_status'], ['activity_status'])
            if user != self.portal:  # portal users have no back office at all
                self.assertNotIn(menu.id, self._menus(user))

    def test_portal_users_of_other_companies_are_hidden(self):
        other = self.env['res.company'].create({'name': 'LHR Other Company'})
        outsider = self._user('lhr_outsider', 'base.group_portal',
                              company_id=other.id, company_ids=[(6, 0, [other.id])])
        self._flush()
        report = self.report.with_user(self.admin)
        found = report.search([('id', 'in', (self.portal | outsider).ids)])
        self.assertEqual(found.ids, self.portal.ids)
        with self.assertRaises(AccessError):
            report.browse(outsider.id).read(['last_login'])

    def test_login_is_untouched(self):
        # no code of this app runs when somebody signs in
        for model in ('res.users', 'res.users.log'):
            mine = [c for c in type(self.env[model]).__mro__ if MODULE in c.__module__]
            self.assertFalse(mine, model)
        self.env.cr.execute(
            "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid IN ('res_users'::regclass, 'res_users_log'::regclass)")
        self.assertEqual(self.env.cr.fetchone()[0], 0)
        # a login is written while another connection is reading the report
        self._flush()
        with sql_db.db_connect(self.env.cr.dbname).cursor() as reader:
            reader.execute('SELECT count(*) FROM login_history_report')
            self.env.cr.execute("SET LOCAL lock_timeout = '2s'")
            self.env['res.users'].with_user(self.employee)._update_last_login()
            reader.rollback()
        self.assertFalse(self._line(self.employee).never_logged)
