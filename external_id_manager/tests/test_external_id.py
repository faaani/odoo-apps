# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestExternalId(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Entry = self.env['external.id.entry']
        self.Data = self.env['ir.model.data']
        self.partner = self.env['res.partner'].create({'name': 'Zyxq Target'})
        self.live = self._xmlid('live', 'res.partner', self.partner.id)
        self.broken = self._xmlid('broken', 'res.partner', 999999999)
        self.gone = self._xmlid('gone', 'x.not.installed', 1)

    def _xmlid(self, name, model, res_id):
        data = self.Data.create({
            'module': '__import__', 'name': 'zyxq_%s' % name,
            'model': model, 'res_id': res_id})
        return self.Entry.browse(data.id)

    def _search(self, *leaf):
        return self.Entry.search([('name', '=like', 'zyxq%'), leaf])

    def _exists(self, entry):
        return bool(self.Data.search_count([('id', '=', entry.id)]))

    def test_status_record_and_search(self):
        self.assertEqual(
            [self.live.record_status, self.broken.record_status, self.gone.record_status],
            ['ok', 'broken', 'unknown_model'])
        self.assertEqual(self.live.record_name, 'Zyxq Target')
        self.assertEqual(self.live.complete_name, '__import__.zyxq_live')
        self.assertEqual(self._search('record_status', '=', 'broken'), self.broken)
        self.assertEqual(self._search('is_broken', '=', False), self.live + self.gone)
        self.assertEqual(self.live.action_open_record()['res_id'], self.partner.id)
        for entry in (self.broken, self.gone):
            with self.assertRaises(UserError):
                entry.action_open_record()

    def test_search_by_record_name(self):
        self.assertEqual(self._search('record_name', 'ilike', 'zyxq targ'), self.live)
        self.assertEqual(self._search('record_name', '=', 'Zyxq Target'), self.live)
        self.assertEqual(self._search('record_name', '!=', 'Zyxq Target'),
                         self.broken + self.gone)
        self.assertEqual(self._search('record_name', 'not ilike', 'zyxq targ'),
                         self.broken + self.gone)

    def test_does_not_contain_is_not_capped(self):
        partners = self.env['res.partner'].create([{'name': 'Qqvw Same'}] * 205)
        for number, partner in enumerate(partners):
            self._xmlid('many_%s' % number, 'res.partner', partner.id)
        found = self._search('record_name', 'not ilike', 'Qqvw Same')
        self.assertEqual(found, self.live + self.broken + self.gone)

    def test_only_broken_can_be_deleted(self):
        module_entry = self.Entry.search([('complete_name', '=', 'base.group_user')])
        for kept in (self.live, self.gone, module_entry, self.broken + self.live):
            with self.assertRaises(UserError):
                kept.action_delete_broken()
        self.assertTrue(self.env.ref('base.group_user'))
        for entry in (self.live, self.broken, self.gone):
            self.assertTrue(self._exists(entry))
        self.broken.action_delete_broken()
        self.assertFalse(self._exists(self.broken))

    def test_only_administrators(self):
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        # an employee, and an Access Rights officer who is not a Settings administrator
        for login, group in (('zyxq_emp', 'base.group_user'), ('zyxq_erp', 'base.group_erp_manager')):
            user = self.env['res.users'].with_context(no_reset_password=True).create({
                'name': login, 'login': login,
                groups: [(6, 0, [self.env.ref(group).id])]})
            entry = self.broken.with_user(user)
            with self.assertRaises(AccessError):
                entry.action_delete_broken()
            with self.assertRaises(AccessError):
                self.Entry.with_user(user).search([])
        self.assertTrue(self._exists(self.broken))
        admin_entry = self.broken.with_user(self.env.ref('base.user_admin'))
        for change in (lambda: admin_entry.write({'name': 'other'}), admin_entry.unlink):
            with self.assertRaises(AccessError):
                change()
