# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDefaultValues(TransactionCase):

    def setUp(self):
        super().setUp()
        self.company_a = self.env.company
        self.company_b = self.env['res.company'].create({'name': 'DVM Company B'})
        self.alice = self._user('dvm_alice', 'base.group_user')
        self.bob = self._user('dvm_bob', 'base.group_user')
        # a Settings administrator who is allowed in company A only
        self.admin_a = self._user('dvm_admin_a', 'base.group_system')

    def _user(self, login, group):
        users = self.env['res.users'].with_context(no_reset_password=True)
        groups = 'group_ids' if 'group_ids' in users._fields else 'groups_id'
        return users.create({
            'name': login, 'login': login, 'email': login + '@example.com',
            'company_id': self.company_a.id,
            'company_ids': [(6, 0, [self.company_a.id])],
            groups: [(6, 0, [self.env.ref(group).id])],
        })

    def _wizard(self, field_name, value, env=None, model='res.partner', **vals):
        env = env or self.env
        field = self.env['ir.model.fields']._get(model, field_name)
        vals.update(model_id=field.model_id.id, field_id=field.id, value_text=value)
        return env['default.value.add.wizard'].create(vals)

    def _prefill(self, field_name, user, company):
        partners = self.env['res.partner'].with_user(user).with_context(
            allowed_company_ids=[company.id])
        return partners.default_get([field_name]).get(field_name)

    def _entry(self, field_name, user=False, company=False):
        return self.env['default.value.entry'].search([
            ('field_name', '=', field_name), ('model_name', '=', 'res.partner'),
            ('user_id', '=', user and user.id), ('company_id', '=', company and company.id)])

    def test_scope_never_reaches_others(self):
        both = [(4, self.company_b.id)]
        self.alice.write({'company_ids': both})
        self.bob.write({'company_ids': both})
        self._wizard('function', 'Only Alice', scope_user='user',
                     user_id=self.alice.id).action_set_default()
        self._wizard('ref', 'Only B', scope_company='company',
                     company_id=self.company_b.id).action_set_default()
        self.assertEqual(self._prefill('function', self.alice, self.company_a), 'Only Alice')
        self.assertFalse(self._prefill('function', self.bob, self.company_a))
        self.assertEqual(self._prefill('ref', self.bob, self.company_b), 'Only B')
        self.assertFalse(self._prefill('ref', self.bob, self.company_a))
        # deleting one scope leaves the other alone
        self._wizard('function', 'Everybody').action_set_default()
        wizard = self.env['default.value.delete.wizard'].with_context(
            active_model='default.value.entry',
            active_ids=self._entry('function', user=self.alice).ids).create({})
        self.assertIn('Only Alice', wizard.preview)
        wizard.action_delete()
        self.assertEqual(self._prefill('function', self.alice, self.company_a), 'Everybody')

    def test_invalid_values_are_refused(self):
        before = self.env['ir.default'].search_count([])
        partner, rate = 'res.partner', 'res.currency.rate'
        bad = [
            # "rate" is a float without digits, so nothing rounds (and trips on) NaN
            (rate, 'rate', 'nan'), (rate, 'rate', 'inf'), (rate, 'rate', '1e999'),
            (rate, 'rate', '12,5'),
            # "name" is the date of a rate
            (rate, 'name', '2024-12-311'), (rate, 'name', '2024-12-31 and more'),
            (rate, 'name', '2024-02-30'),
            (partner, 'color', 'three'), (partner, 'color', '99999999999'),
            (partner, 'type', 'no such type'), (partner, 'parent_id', '999999999'),
            (partner, 'parent_id', 'no such partner xyz'),
        ]
        for model, field_name, value in bad:
            with self.assertRaises(UserError, msg=(field_name, value)):
                self._wizard(field_name, value, model=model).action_set_default()
        self.assertEqual(self.env['ir.default'].search_count([]), before)
        # and a good date is stored as typed
        self._wizard('name', '2024-12-31', model=rate).action_set_default()
        self.assertEqual(self.env['ir.default'].search(
            [('field_id', '=', self.env['ir.model.fields']._get(rate, 'name').id)],
            limit=1).json_value, '"2024-12-31"')

    def test_record_of_one_company_is_not_given_to_others(self):
        partner = self.env['res.partner'].create(
            {'name': 'DVM Partner of B', 'company_id': self.company_b.id})
        with self.assertRaises(UserError):
            self._wizard('parent_id', str(partner.id)).action_set_default()
        with self.assertRaises(UserError):
            self._wizard('parent_id', str(partner.id), scope_company='company',
                         company_id=self.company_a.id).action_set_default()
        self._wizard('parent_id', str(partner.id), scope_company='company',
                     company_id=self.company_b.id).action_set_default()
        self.assertEqual(self._entry('parent_id', company=self.company_b).value_display,
                         'DVM Partner of B')

    def test_admin_stays_inside_own_companies(self):
        env = self.env(user=self.admin_a.id)
        with self.assertRaises(UserError):
            self._wizard('function', 'x', env=env, scope_company='company',
                         company_id=self.company_b.id).action_set_default()
        self.assertFalse(self._entry('function', company=self.company_b))
        self.env['ir.default'].set('res.partner', 'function', 'B only',
                                   company_id=self.company_b.id)
        wizard = self._wizard('function', 'x', env=env, scope_company='company',
                              company_id=self.company_b.id)
        self.assertFalse(wizard.existing_warning)
        entry = self._entry('function', company=self.company_b)
        with self.assertRaises(AccessError):
            env['default.value.entry'].browse(entry.id).action_delete_defaults()
        self.assertTrue(entry.exists())
        with self.assertRaises(AccessError):
            self.env['default.value.entry'].with_user(self.alice).search([])

    def test_one_unreadable_name_does_not_hide_the_others(self):
        partners = self.env['res.partner']
        hidden = partners.create({'name': 'DVM Hidden', 'company_id': self.company_b.id})
        shared = partners.create({'name': 'DVM Shared'})
        self.env['ir.default'].set('res.partner', 'parent_id', hidden.id)
        self.env['ir.default'].set('res.partner', 'parent_id', shared.id,
                                   user_id=self.alice.id)
        entries = self._entry('parent_id') + self._entry('parent_id', user=self.alice)
        self.env.invalidate_all()
        values = self.env['default.value.entry'].with_user(self.admin_a).browse(
            entries.ids).mapped('value_display')
        self.assertIn('DVM Shared', values)
        self.assertNotIn('DVM Hidden', ' '.join(values))

    def test_status_and_value_search(self):
        partner = self.env['res.partner'].create({'name': 'DVM Gone'})
        self.env['ir.default'].set('res.partner', 'parent_id', partner.id)
        entry = self._entry('parent_id')
        self.assertEqual(entry.entry_status, 'ok')
        self.assertIn(entry, self.env['default.value.entry'].search(
            [('value_display', 'ilike', 'dvm gone')]))
        self.env.cr.execute('DELETE FROM res_partner WHERE id = %s', [partner.id])
        self.env.invalidate_all()
        self.assertEqual(entry.entry_status, 'missing_target')
        self.assertIn(entry, self.env['default.value.entry'].search(
            [('entry_status', '!=', 'ok')]))
