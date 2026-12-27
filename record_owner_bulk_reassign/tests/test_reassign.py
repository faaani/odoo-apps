# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from ..wizard import record_owner_reassign_wizard as wizard_module


@tagged('post_install', '-at_install')
class TestReassign(TransactionCase):

    def setUp(self):
        super(TestReassign, self).setUp()
        self.company_a = self.env.ref('base.main_company')
        self.company_b = self.env['res.company'].create({'name': 'Second Test Company'})
        self.env.user.write({'company_ids': [(4, self.company_b.id)]})
        self.leaver = self._user('leaver', ['base.group_user'])
        self.heir = self._user('heir', ['base.group_user'])
        self.clerk = self._user('clerk', ['base.group_user', 'base.group_partner_manager'])

    def _user(self, login, groups):
        field = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Test %s' % login, 'login': 'rob_%s' % login, 'email': '%s@example.com' % login,
            'company_id': self.company_a.id, 'company_ids': [(6, 0, [self.company_a.id])],
            field: [(6, 0, [self.env.ref(g).id for g in groups])],
        })

    def _partner(self, name, **vals):
        vals.setdefault('user_id', self.leaver.id)
        return self.env['res.partner'].create(dict(vals, name=name))

    def _run(self, records=None, user=None, **vals):
        context = {'active_model': 'res.partner', 'active_ids': records.ids if records else [],
                   'allowed_company_ids': (user or self.env.user).company_ids.ids}
        env_user = user or self.env.user
        wizard = self.env['record.owner.reassign.wizard'].with_user(env_user).with_context(**context)
        vals.setdefault('new_user_id', self.heir.id)
        wizard = wizard.create(vals)
        # as in a real request: nothing the current user may not read is cached
        if hasattr(self.env, 'invalidate_all'):
            self.env.invalidate_all()
        else:
            self.env['base'].flush()
            self.env.cache.invalidate()
        result = wizard.action_reassign()
        return wizard, result['params']

    def test_all_records_of_an_archived_leaver(self):
        records = self._partner('Rob One') + self._partner('Rob Two', active=False)
        self.leaver.active = False
        Wizard = self.env['record.owner.reassign.wizard']
        context = Wizard.fields_get(['old_user_id'])['old_user_id'].get('context')
        self.assertIn('active_test', str(context), 'an archived leaver cannot be picked')
        wizard, params = self._run(records[:1], scope='user', old_user_id=self.leaver.id)
        self.assertEqual(wizard.reassigned_count, 2)
        self.assertEqual(records.mapped('user_id'), self.heir)
        self.assertEqual(params['type'], 'success')

    def test_one_refused_record_does_not_stop_the_others(self):
        records = self._partner('Rob One') + self._partner('Rob Locked') + self._partner('Rob Three')
        model = self.env['ir.model']._get('res.partner')
        domain = "[('name', '!=', 'Rob Locked')]"
        if 'ir.access' in self.env:
            self.env['ir.access'].create({
                'name': 'rob lock', 'model_id': model.id, 'operation': 'u', 'domain': domain})
        else:
            self.env['ir.rule'].create({
                'name': 'rob lock', 'model_id': model.id, 'domain_force': domain,
                'perm_read': False, 'perm_create': False, 'perm_unlink': False})
        # the clerk works in the first company only and may not even read this one
        hidden = self._partner('Rob Hidden', company_id=self.company_b.id)
        wizard, params = self._run(records[:1] + hidden + records[1:], user=self.clerk)
        self.assertEqual((records + hidden).mapped('user_id'), self.heir + self.leaver)
        self.assertEqual((records[1] + hidden).mapped('user_id'), self.leaver)
        self.assertEqual((wizard.reassigned_count, wizard.skipped_count), (2, 2))
        self.assertEqual(params['type'], 'warning')

    def test_nothing_changes_without_write_access(self):
        records = self._partner('Rob One') + self._partner('Rob Two')
        wizard, params = self._run(records, user=self.heir)
        self.assertEqual((wizard.reassigned_count, wizard.skipped_count), (0, 2))
        self.assertEqual(records.mapped('user_id'), self.leaver)

    def test_new_owner_of_another_company_is_refused_and_named(self):
        ours = self._partner('Rob Ours', company_id=self.company_a.id)
        theirs = self._partner('Rob Theirs', company_id=self.company_b.id)
        shared = self._partner('Rob Shared')
        wizard, params = self._run(ours + theirs + shared)
        self.assertEqual(theirs.user_id, self.leaver)
        self.assertEqual((wizard.reassigned_count, wizard.denied_count), (2, 1))
        self.assertEqual((ours + shared).mapped('user_id'), self.heir)
        self.assertIn('Rob Theirs', params['message'])
        self.assertNotIn('Rob Ours', params['message'])
        self.assertEqual(params['type'], 'warning')

    def test_new_owner_without_read_access_is_refused(self):
        portal = self._user('portal', ['base.group_portal'])
        record = self._partner('Rob Private')
        wizard, params = self._run(record, new_user_id=portal.id)
        self.assertEqual(record.user_id, self.leaver)
        self.assertEqual((wizard.reassigned_count, wizard.denied_count), (0, 1))
        self.assertIn('Rob Private', params['message'])

    def test_hidden_previous_owner_is_not_removed_from_a_selection(self):
        wizard = self.env['record.owner.reassign.wizard'].new({
            'scope': 'selection', 'old_user_id': self.leaver.id, 'new_user_id': self.heir.id})
        field = SimpleNamespace(type='many2many', name='user_ids')
        values = wizard._reassign_values({'user_ids': self.leaver}, field)
        self.assertEqual([c[0] for c in values['user_ids']], [4])

    def test_repeat_run_of_a_big_selection_continues(self):
        records = self._partner('Rob One') + self._partner('Rob Two') + self._partner('Rob Three')
        with patch.object(wizard_module, 'MAX_RECORDS', 2):
            first, _params = self._run(records)
            self.assertEqual((first.reassigned_count, first.remaining_count), (2, 1))
            second, _params = self._run(records)
        self.assertEqual((second.reassigned_count, second.remaining_count), (1, 0))
        self.assertEqual(records.mapped('user_id'), self.heir)
