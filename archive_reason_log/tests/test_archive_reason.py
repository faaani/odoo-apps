# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tests.common import TransactionCase, new_test_user

from ..wizard import archive_reason_wizard


@tagged('post_install', '-at_install')
class TestArchiveReason(TransactionCase):

    def setUp(self):
        super().setUp()
        self.user = new_test_user(
            self.env, login='arl_employee', email='arl_employee@example.com',
            groups='base.group_user,base.group_partner_manager')
        self.partner = self.env['res.partner'].create({'name': 'Old Supplier'})
        self.duplicate = self.env.ref('archive_reason_log.reason_duplicate')
        self.other = self.env.ref('archive_reason_log.reason_other')

    def _wizard(self, records, user=None):
        env = self.env(user=user) if user else self.env
        return env['archive.reason.wizard'].with_context(
            active_model=records._name, active_ids=records.ids)

    def _archive(self, records, user=None, reason=None, note=False):
        return self._wizard(records, user).create({
            'reason_id': (reason or self.duplicate).id, 'note': note,
        }).action_archive_records()

    def _logs(self, records):
        return self.env['archive.reason.log'].search([
            ('res_model', '=', records._name), ('res_id', 'in', records.ids)])

    def test_employee_is_offered_the_reasons(self):
        self.other.model_ids = self.env['ir.model']._get('res.partner')
        self.duplicate.model_ids = self.env['ir.model']._get('res.users')
        # what the dialog itself does for an employee
        form = Form(self._wizard(self.partner, self.user))
        form.reason_id = self.other
        form.note = 'Gone'
        wizard = form.save()
        self.assertIn(self.other, wizard.allowed_reason_ids)
        self.assertNotIn(self.duplicate, wizard.allowed_reason_ids)
        with self.assertRaises(UserError):
            self._archive(self.partner, self.user)
        wizard.action_archive_records()
        self.assertFalse(self.partner.active)

    def test_archive_and_restore(self):
        notes = len(self.partner.message_ids)
        self._archive(self.partner, self.user, note='Kept the other one')
        self.assertFalse(self.partner.active)
        self.assertEqual(self.partner.archive_reason, self.duplicate.name)
        self.assertEqual(len(self.partner.message_ids), notes + 1)
        log = self._logs(self.partner)
        self.assertEqual((log.state, log.user_id, log.note),
                         ('archived', self.user, 'Kept the other one'))
        self.partner.write({'active': True})
        self.assertEqual((log.state, log.restore_user_id), ('restored', self.env.user))
        self.assertFalse(self.partner.archive_reason)

    def test_models_own_archive_rules_run(self):
        Partner = type(self.env['res.partner'])
        original = Partner.action_archive
        seen = []

        def action_archive(records):
            seen.extend(records.ids)
            return original(records)

        with patch.object(Partner, 'action_archive', action_archive):
            self._archive(self.partner)
        self.assertEqual(seen, self.partner.ids)

        def refuse(records):
            raise UserError('Still in use')

        second = self.env['res.partner'].create({'name': 'Busy Supplier'})
        with patch.object(Partner, 'action_archive', refuse):
            self._archive(second)
        self.assertTrue(second.active)
        self.assertFalse(self._logs(second))

    def test_explanation_policy(self):
        with self.assertRaises(UserError):
            self._archive(self.partner, reason=self.other)
        self.duplicate.note_mode = 'forbidden'
        with self.assertRaises(UserError):
            self._archive(self.partner, note='text')
        self.assertTrue(self.partner.active)
        # text typed before switching to a reason that hides the box
        form = Form(self._wizard(self.partner))
        form.reason_id = self.other
        form.note = 'typed first'
        form.reason_id = self.duplicate
        form.save().action_archive_records()
        self.assertFalse(self.partner.active)

    def test_user_contact_protected_and_cap(self):
        self._archive(self.partner + self.user.partner_id)
        self.assertFalse(self.partner.active)
        self.assertTrue(self.user.partner_id.active)
        two = self.env['res.partner'].create([{'name': 'A'}, {'name': 'B'}])
        with patch.object(archive_reason_wizard, 'MAX_RECORDS', 1):
            with self.assertRaises(UserError):
                self._archive(two)
        self.assertEqual(two.mapped('active'), [True, True])

    def test_employee_log_access(self):
        self._archive(self.partner)
        log = self._logs(self.partner)
        Log = self.env(user=self.user)['archive.reason.log']
        self.assertFalse(Log.search([('id', '=', log.id)]))
        with self.assertRaises(AccessError):
            Log.browse(log.id).write({'note': 'changed'})

    def test_menu_entry_comes_back_after_reinstall(self):
        data = self.env['ir.model.data'].search([
            ('module', '=', 'archive_reason_log'), ('name', '=like', 'binding_%')], limit=1)
        self.assertTrue(data)
        name, old_id = data.name, data.res_id
        # what uninstalling the model's app does: the action goes by cascade
        self.env.cr.execute('DELETE FROM ir_act_window WHERE id = %s', [old_id])
        getattr(self.env, 'invalidate_all', lambda: self.env.cache.invalidate())()
        self.env['archive.reason.wizard']._sync_action_bindings()
        action = self.env.ref('archive_reason_log.' + name, raise_if_not_found=False)
        self.assertTrue(action)
        self.assertNotEqual(action.id, old_id)

    def test_update_keeps_the_stored_reasons(self):
        """Fields on tables of other apps must survive an update of this app."""
        fields_data = self.env['ir.model.data'].search([
            ('module', '=', 'archive_reason_log'), ('model', '=', 'ir.model.fields'),
            ('name', '=like', 'field_%__archive_reason')])
        self.assertTrue(fields_data)
        fields_data.write({'noupdate': False})
        fields_data.flush_model() if hasattr(fields_data, 'flush_model') else fields_data.flush()
        self.env['archive.reason.log'].init()
        fields_data.invalidate_recordset() if hasattr(fields_data, 'invalidate_recordset') else fields_data.invalidate_cache()
        self.assertTrue(all(fields_data.mapped('noupdate')))
