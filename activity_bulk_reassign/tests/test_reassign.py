# -*- coding: utf-8 -*-
# Part of activity_bulk_reassign. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestReassign(TransactionCase):

    def setUp(self):
        super().setUp()
        self.leaver = new_test_user(self.env, 'reassign_leaver', 'base.group_user')
        self.heir = new_test_user(self.env, 'reassign_heir', 'base.group_user')
        self.partner = self.env['res.partner'].create({'name': 'Handover Customer'})
        self.today = fields.Date.today()

    def _activity(self, record, days=0, xmlid='mail.mail_activity_data_todo'):
        return self.env['mail.activity'].create({
            'res_model_id': self.env['ir.model']._get_id(record._name),
            'res_id': record.id,
            'activity_type_id': self.env.ref(xmlid).id,
            'date_deadline': self.today + timedelta(days=days),
            'user_id': self.leaver.id,
        })

    def _wizard(self, user=None, to_user=None, **values):
        model = self.env['activity.bulk.reassign']
        if user:
            model = model.with_user(user)
        values.update(from_user_id=self.leaver.id, to_user_id=(to_user or self.heir).id)
        return model.create(values)

    def test_archived_user_backlog_moves_with_a_note(self):
        activities = self._activity(self.partner, -5) | self._activity(self.partner, 5)
        self.leaver.active = False
        wizard = self._wizard()
        self.assertEqual(wizard.activity_count, 2)
        wizard.action_reassign()
        self.assertEqual(activities.mapped('user_id'), self.heir)
        self.assertEqual(len(self.partner.message_ids.filtered(lambda m: 'reassigned from' in (m.body or ''))), 1)

    def test_type_and_date_filters(self):
        early = self._activity(self.partner, 1)
        late = self._activity(self.partner, 30)
        call = self._activity(self.partner, 1, 'mail.mail_activity_data_call')
        wizard = self._wizard(
            activity_type_ids=[(6, 0, [self.env.ref('mail.mail_activity_data_todo').id])],
            date_from=self.today, date_to=self.today + timedelta(days=10))
        self.assertEqual(wizard.activity_count, 1)
        wizard.action_reassign()
        self.assertEqual(early.user_id, self.heir)
        self.assertEqual((late | call).mapped('user_id'), self.leaver)

    def test_same_user_changes_nothing(self):
        activity = self._activity(self.partner)
        before = self.partner.message_ids
        self._wizard(to_user=self.leaver).action_reassign()
        self.assertEqual(activity.user_id, self.leaver)
        self.assertEqual(self.partner.message_ids, before)

    def _lock(self, partner):
        """Nobody but the superuser may edit this contact; all may read it."""
        values = {
            'name': 'locked contact',
            'model_id': self.env['ir.model']._get_id('res.partner'),
        }
        domain = "[('id', '!=', %d)]" % partner.id
        if 'ir.rule' in self.env:
            self.env['ir.rule'].create(dict(
                values, domain_force=domain, perm_read=False, perm_create=False, perm_unlink=False))
        else:
            self.env['ir.access'].create(dict(values, domain=domain, operation='u'))

    def _employee_with_two_documents(self):
        self.leaver.write({
            ('group_ids' if 'group_ids' in self.leaver._fields else 'groups_id'):
            [(4, self.env.ref('base.group_partner_manager').id)]})
        editable = self.env['res.partner'].create({'name': 'Handover Editable'})
        locked, free = self._activity(self.partner), self._activity(editable)
        self._lock(self.partner)
        return locked, free

    def test_read_only_document_does_not_block_the_others(self):
        locked, free = self._employee_with_two_documents()
        wizard = self._wizard(user=self.leaver)
        self.assertEqual(wizard.activity_count, 1)
        result = wizard.action_reassign()
        self.assertEqual(free.user_id, self.heir)
        self.assertEqual(locked.user_id, self.leaver)
        self.assertEqual(result['params']['type'], 'warning')
        self.assertIn('1 activity(ies) stayed', result['params']['message'])

    def test_only_locked_documents_says_why(self):
        locked, free = self._employee_with_two_documents()
        free.sudo().unlink()
        wizard = self._wizard(user=self.leaver)
        self.assertEqual(wizard.activity_count, 0)
        with self.assertRaisesRegex(UserError, 'not allowed to reassign'):
            wizard.action_reassign()
        self.assertEqual(locked.user_id, self.leaver)

    def test_employee_takes_over_their_own_colleague(self):
        # taking over yourself only needs to see the document
        activity = self._activity(self.partner)
        self.env.cr.execute('UPDATE mail_activity SET create_uid=%s WHERE id=%s', (self.heir.id, activity.id))
        activity.invalidate_recordset() if hasattr(activity, 'invalidate_recordset') else activity.invalidate_cache()
        self._wizard(user=self.heir, to_user=self.heir).action_reassign()
        self.assertEqual(activity.user_id, self.heir)
