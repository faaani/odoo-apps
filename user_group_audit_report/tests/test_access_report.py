# -*- coding: utf-8 -*-
from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestUserAccessAuditReport(TransactionCase):

    def setUp(self):
        super().setUp()
        Users = self.env['res.users']
        # res.users.groups_id is called group_ids since Odoo 19
        self.gfield = 'group_ids' if 'group_ids' in Users._fields else 'groups_id'
        self.system = self.env.ref('base.group_system')
        Groups = self.env['res.groups']
        # Audit Top -> Audit Middle -> Administration / Settings
        self.middle = Groups.create({'name': 'Audit Middle', 'implied_ids': [(6, 0, self.system.ids)]})
        self.top = Groups.create({'name': 'Audit Top', 'implied_ids': [(6, 0, self.middle.ids)]})

    def _user(self, login, *xmlids, **vals):
        groups = self.env['res.groups']
        for xmlid in xmlids:
            groups |= self.env.ref(xmlid)
        groups |= vals.pop('groups', self.env['res.groups'])
        vals.update({'name': login, 'login': login, self.gfield: [(6, 0, groups.ids)]})
        return self.env['res.users'].with_context(no_reset_password=True).create(vals)

    def _line(self, user):
        self.env['res.users'].flush_model() if hasattr(self.env['res.users'], 'flush_model') else self.env['base'].flush()
        report = self.env['user.group.audit.report']
        report.invalidate_model() if hasattr(report, 'invalidate_model') else report.invalidate_cache()
        return report.search([('user_id', '=', user.id)])

    def _group_search_field(self):
        """The field behind the "Group" box of the search view."""
        view = self.env.ref('user_group_audit_report.view_user_group_audit_report_search')
        return etree.fromstring(view.arch_db).xpath("//field[@string='Group']")[0].get('name')

    def test_direct_and_inherited_groups(self):
        user = self._user('audit.inherited', 'base.group_user', groups=self.top)
        line = self._line(user)
        self.assertTrue(line.has_system_access)
        self.assertTrue(line.is_settings_admin)
        self.assertEqual(line.access_level, 'settings')
        self.assertEqual(line.user_type, 'internal')
        # "Assigned Groups" is what is stored on the account, nothing more
        self.assertEqual(line.group_ids, user[self.gfield])
        if self.gfield == 'group_ids':
            self.assertNotIn(self.system, line.group_ids)
        # "All Groups" adds the inherited ones, two levels deep
        self.assertIn(self.top, line.all_group_ids)
        self.assertIn(self.middle, line.all_group_ids)
        self.assertIn(self.system, line.all_group_ids)
        self.assertEqual(line.effective_group_count, len(line.all_group_ids))
        self.assertEqual(line.implied_group_count, len(line.all_group_ids) - len(line.group_ids))

        plain = self._line(self._user('audit.plain', 'base.group_user'))
        self.assertFalse(plain.has_system_access)
        self.assertEqual(plain.access_level, 'standard')
        self.assertNotIn(self.system, plain.all_group_ids)

    def test_group_search_finds_inherited_members(self):
        user = self._user('audit.inherited', 'base.group_user', groups=self.top)
        plain = self._user('audit.plain', 'base.group_user')
        self._line(user)
        name = self._group_search_field()
        for group in (self.top, self.middle, self.system):
            users = self.env['user.group.audit.report'].search([(name, 'in', group.ids)]).mapped('user_id')
            self.assertIn(user, users, 'not listed under %s' % group.name)
            self.assertNotIn(plain, users)
        # typing a group name in the box
        users = self.env['user.group.audit.report'].search([(name, 'ilike', 'Audit Middle')]).mapped('user_id')
        self.assertEqual(users, user)

    def test_archived_account_is_listed_and_flagged(self):
        user = self._user('audit.gone', 'base.group_user', groups=self.top)
        user.active = False
        line = self._line(user)
        self.assertEqual(len(line), 1)
        self.assertTrue(line.is_archived)
        self.assertFalse(line.user_active)
        self.assertTrue(line.has_system_access)
        self.assertIn(self.top, line.all_group_ids)

    def test_portal_account_and_last_login(self):
        user = self._user('audit.portal', 'base.group_portal')
        line = self._line(user)
        self.assertEqual(line.user_type, 'portal')
        self.assertTrue(line.share)
        self.assertFalse(line.has_system_access)
        self.assertEqual(line.access_level, 'standard')
        self.assertTrue(line.never_logged_in)
        self.assertFalse(line.last_login)
        self.env['res.users.log'].with_user(user).sudo().create({})
        line = self._line(user)
        self.assertFalse(line.never_logged_in)
        self.assertTrue(line.last_login)

    def test_only_settings_administrators_can_read(self):
        admin = self._user('audit.admin', 'base.group_user', 'base.group_system')
        others = [
            self._user('audit.employee', 'base.group_user'),
            self._user('audit.rights', 'base.group_user', 'base.group_erp_manager'),
            self._user('audit.portal', 'base.group_portal'),
            self._user('audit.public', 'base.group_public'),
        ]
        line = self._line(admin)
        Report = self.env['user.group.audit.report']
        self.assertTrue(Report.with_user(admin).search([]))
        for user in others:
            with self.assertRaises(AccessError):
                Report.with_user(user).search([])
            with self.assertRaises(AccessError):
                line.with_user(user).read(['login'])
        with self.assertRaises(AccessError):
            line.with_user(admin).write({'login': 'x'})
        with self.assertRaises(AccessError):
            line.with_user(admin).unlink()

    def test_portal_user_of_another_company_is_hidden(self):
        other = self.env['res.company'].create({'name': 'Audit Other Company'})
        admin = self._user('audit.admin', 'base.group_user', 'base.group_system')
        portal = self._user('audit.far.portal', 'base.group_portal',
                            company_id=other.id, company_ids=[(6, 0, other.ids)])
        self._line(portal)
        report = self.env['user.group.audit.report'].with_user(admin)
        self.assertFalse(report.search([('user_id', '=', portal.id)]))
