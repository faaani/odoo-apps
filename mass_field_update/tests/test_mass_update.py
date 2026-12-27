# -*- coding: utf-8 -*-
# Part of mass_field_update. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestMassUpdate(TransactionCase):

    def setUp(self):
        super(TestMassUpdate, self).setUp()
        self.user = new_test_user(
            self.env, 'mass_admin', 'base.group_system,base.group_partner_manager',
            tz='Asia/Riyadh')
        self.partners = self.env['res.partner'].create(
            [{'name': 'Mass %s' % i, 'function': 'Old'} for i in range(3)])

    def _wizard(self, field, records=None, **values):
        records = self.partners if records is None else records
        wizard = self.env['mass.field.update.wizard'].with_user(self.user).with_context(
            active_model=records._name, active_ids=records.ids, tz='Asia/Riyadh')
        values['field_id'] = self.env['ir.model.fields']._get(records._name, field).id
        return wizard.create(values)

    def _restrict(self, operation, domain):
        model = self.env['ir.model']._get('res.partner')
        if 'ir.rule' in self.env:
            values = {'perm_read': operation == 'read', 'perm_write': operation == 'write',
                      'perm_create': False, 'perm_unlink': False, 'domain_force': domain}
            name = 'ir.rule'
        else:  # 20.0
            values = {'operation': 'r' if operation == 'read' else 'u', 'domain': domain}
            name = 'ir.access'
        values.update(name='mass test', model_id=model.id)
        self.env[name].create(values)

    def test_count_first_then_update(self):
        self.partners[0].function = 'New'
        wizard = self._wizard('function', value_char='New')
        self.assertEqual((wizard.match_count, wizard.unchanged_count), (2, 1))
        with self.assertRaises(UserError):
            wizard.action_apply()
        wizard.action_preview()
        self.assertEqual(wizard.preview_count, 2)
        self.assertEqual(self.partners.mapped('function'), ['New', 'Old', 'Old'])
        wizard.action_apply()
        self.assertEqual(self.partners.mapped('function'), ['New'] * 3)
        self.assertEqual(wizard.updated_count, 2)

    def test_only_the_confirmed_change_is_applied(self):
        wizard = self._wizard('function', value_char='New')
        wizard.action_preview()
        wizard.write({'value_char': 'Other'})
        with self.assertRaises(UserError):
            wizard.action_apply()
        # nor can the confirmation be faked without the preview
        faked = self._wizard('function', value_char='Other', state='confirm')
        with self.assertRaises(UserError):
            faked.action_apply()
        faked.write({'state': 'confirm'})
        with self.assertRaises(UserError):
            faked.action_apply()
        self.assertEqual(self.partners.mapped('function'), ['Old'] * 3)

    def test_protected_fields(self):
        wizard = self.env['mass.field.update.wizard'].with_user(self.user)
        for model, name in (
                ('res.partner', 'id'), ('res.partner', 'create_date'),
                ('res.partner', 'active'), ('res.partner', 'commercial_partner_id'),
                ('res.partner', 'complete_name'), ('res.users', 'password'),
                ('res.users', 'login'), ('ir.mail_server', 'smtp_pass'),
                ('res.partner.category', 'parent_path'), ('ir.module.module', 'state')):
            self.assertTrue(wizard._field_refusal(model, name), '%s.%s' % (model, name))
        # a forged field is refused by the server, not only left out of the list
        forged = self._wizard('commercial_partner_id', value_reference=None)
        with self.assertRaises(UserError):
            forged.action_preview()

    def test_refused_record(self):
        self.partners[1].ref = 'LOCKED'
        self._restrict('write', "[('ref', '!=', 'LOCKED')]")
        wizard = self._wizard('function', value_char='New')
        self.assertEqual(wizard.match_count, 2)
        wizard.action_preview()
        self.assertEqual(wizard.preview_count, 2)
        wizard.action_apply()
        self.assertEqual(self.partners.mapped('function'), ['New', 'Old', 'New'])
        self.assertEqual((wizard.updated_count, wizard.skipped_count, wizard.failed_count), (2, 1, 0))
        self.assertIn('Mass 1', wizard.result_details)

    def test_failed_record_does_not_undo_the_others(self):
        parent = self.partners[0]
        wizard = self._wizard('parent_id', value_reference='res.partner,%s' % parent.id)
        wizard.action_preview()
        wizard.action_apply()
        self.assertEqual(self.partners[1:].mapped('parent_id'), parent)
        self.assertFalse(parent.parent_id)
        self.assertEqual((wizard.updated_count, wizard.failed_count), (2, 1))

    def test_old_value_the_user_may_not_read(self):
        secret = self.env['res.partner'].create({'name': 'Hidden parent', 'ref': 'SECRET'})
        parent = self.env['res.partner'].create({'name': 'New parent'})
        self.partners[1].parent_id = secret
        self._restrict('read', "[('ref', '!=', 'SECRET')]")
        self.env.flush_all() if hasattr(self.env, 'flush_all') else self.env['base'].flush()
        self.env.cache.invalidate() if hasattr(self.env, 'cache') else self.env.invalidate_all()
        wizard = self._wizard('parent_id', value_reference='res.partner,%s' % parent.id)
        wizard.action_preview()
        wizard.action_apply()
        self.assertEqual(wizard.updated_count, 3)
        self.assertIn('changed from ? to New parent', ''.join(
            str(body) for body in self.partners[1].message_ids.mapped('body')))

    def test_date_and_time_in_the_users_time(self):
        cron = self.env['ir.cron'].search([], limit=1)
        wizard = self._wizard('nextcall', records=cron, value_datetime='2030-01-01 09:00:00')
        self.assertIn('12:00:00', wizard.value_display)

    def test_server_action_offers_it_on_another_model(self):
        action = self.env['ir.actions.server'].create({
            'name': 'Update a Field', 'state': 'code',
            'model_id': self.env['ir.model']._get('res.partner.category').id,
            'code': "action = env['ir.actions.act_window']._for_xml_id("
                    "'mass_field_update.action_mass_field_update_wizard')",
        })
        result = action.with_user(self.user).with_context(
            active_model='res.partner.category', active_ids=[1], active_id=1).run()
        self.assertEqual(result['res_model'], 'mass.field.update.wizard')
