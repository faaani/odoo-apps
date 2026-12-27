# -*- coding: utf-8 -*-
# Part of mail_autofollow_optout. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestAutofollow(TransactionCase):

    def setUp(self):
        super(TestAutofollow, self).setUp()
        groups = 'base.group_user,base.group_partner_manager'
        self.quiet = new_test_user(self.env, 'optout_quiet', groups)
        self.usual = new_test_user(self.env, 'optout_usual', groups)
        self.quiet.no_auto_follow = True

    def _record(self, **vals):
        """A record nobody follows yet."""
        return self.env['res.partner'].with_context(
            mail_create_nosubscribe=True).create(dict(name='Thing', **vals)
            ).with_context(mail_create_nosubscribe=False)

    def _creator(self, user):
        # Odoo 20 does not follow new contacts by itself: ask it to, as for
        # any other kind of record.
        return self.env['res.partner'].with_user(user).with_context(
            mail_create_nosubscribe=False)

    def _follows(self, record, user):
        record.invalidate_recordset() if hasattr(record, 'invalidate_recordset') else record.invalidate_cache()
        return user.partner_id in record.sudo().message_follower_ids.mapped('partner_id')

    def _comment(self, record, user, message_type='comment'):
        record.with_user(user).message_post(
            body='Hello', message_type=message_type, subtype_xmlid='mail.mt_comment')

    def test_employee_sets_own_preference(self):
        me = self.usual.with_user(self.usual)
        me.write({'no_auto_follow': True})
        self.assertTrue(me.no_auto_follow)

    def test_create_and_comment(self):
        for user, followed in ((self.quiet, False), (self.usual, True)):
            created = self._creator(user).create({'name': 'Mine'})
            self.assertNotIn('mail_autofollow_creating', created.env.context)
            self.assertEqual(self._follows(created, user), followed)
            # Some apps (project tasks) then subscribe the creator by code.
            later = self.env['res.partner'].with_user(user).create({'name': 'Task'})
            later.message_subscribe(partner_ids=user.partner_id.ids)
            self.assertEqual(self._follows(later, user), followed)
            record = self._record()
            self._comment(record, user)
            self.assertEqual(self._follows(record, user), followed)

    def test_assignment(self):
        # What Odoo does for a tracked "user_id" field (salesperson, ...).
        def assignee(records, values, subtype_ids):
            user = self.env['res.users'].browse(values.get('user_id'))
            return [(user.partner_id.id, subtype_ids, 'mail.message_user_assigned')] if user else []

        with patch.object(type(self.env['res.partner']), '_message_auto_subscribe_followers', assignee):
            for user, followed in ((self.quiet, False), (self.usual, True)):
                written = self._record()
                written.write({'user_id': user.id})
                created = self._record(user_id=user.id)
                self.assertEqual(self._follows(written, user), followed)
                self.assertEqual(self._follows(created, user), followed)
                # The "you have been assigned" message is still sent.
                self.assertIn(user.partner_id, written.sudo().message_ids.mapped('partner_ids')
                              | self.env['mail.message'].sudo().search(
                                  [('model', '=', 'res.partner'), ('res_id', '=', written.id)]
                              ).mapped('partner_ids'))

    def test_activity_assignment(self):
        for user, followed in ((self.quiet, False), (self.usual, True)):
            for author in (user, self.env.user):
                record = self._record()
                activity = record.with_user(author).activity_schedule(
                    'mail.mail_activity_data_todo', user_id=user.id)
                self.assertNotIn('mail_autofollow_assigning', activity.env.context)
                self.assertEqual(self._follows(record, user), followed)

    def test_follow_by_hand_and_added_by_colleague(self):
        record = self._record()
        record.with_user(self.quiet).message_subscribe(partner_ids=self.quiet.partner_id.ids)
        self.assertTrue(self._follows(record, self.quiet))

        record = self._record()
        record.message_subscribe(partner_ids=self.quiet.partner_id.ids)  # by code
        self.assertFalse(self._follows(record, self.quiet))
        self.env.user.email = 'admin@example.com'
        vals = {'res_model': 'res.partner', 'partner_ids': [(4, self.quiet.partner_id.id)]}
        if 'mail.followers.edit' in self.env:
            self.env['mail.followers.edit'].create(dict(vals, res_ids=str(record.ids))).edit_followers()
        else:
            self.env['mail.wizard.invite'].create(dict(vals, res_id=record.id)).add_followers()
        self.assertTrue(self._follows(record, self.quiet))

        # The pencil next to a follower: a colleague changes what is received.
        note = self.env.ref('mail.mt_note')
        record.message_subscribe(partner_ids=self.quiet.partner_id.ids, subtype_ids=note.ids)
        follower = record.sudo().message_follower_ids.filtered(
            lambda f: f.partner_id == self.quiet.partner_id)
        self.assertEqual(follower.subtype_ids, note)

    def test_follower_of_parent_record(self):
        # Following a project also follows its new tasks: that was asked for.
        comment = self.env.ref('mail.mt_comment')

        def subscription_subtypes(model, name):
            return [], comment.ids, [], {}, {'res.partner': ['parent_id']}

        parent = self._record()
        parent.with_user(self.quiet).message_subscribe(partner_ids=self.quiet.partner_id.ids)
        with patch.object(type(self.env['mail.message.subtype']),
                          '_get_auto_subscription_subtypes', subscription_subtypes):
            child = self.env['res.partner'].create({'name': 'Child', 'parent_id': parent.id})
            own = self._creator(self.quiet).create(
                {'name': 'Own child', 'parent_id': parent.id})
            other = self._creator(self.quiet).create(
                {'name': 'Other', 'parent_id': self._record().id})
        self.assertTrue(self._follows(child, self.quiet))
        self.assertTrue(self._follows(own, self.quiet))
        self.assertFalse(self._follows(other, self.quiet))

    def test_messages_stay_fast(self):
        record = self._record()
        thread = type(self.env['mail.thread'])
        original = thread._autofollow_optout_partners
        calls = []

        def counted(records, partner_ids):
            start = records.env.cr.sql_log_count
            result = original(records, partner_ids)
            calls.append(records.env.cr.sql_log_count - start)
            return result

        with patch.object(thread, '_autofollow_optout_partners', counted):
            self._comment(record, self.quiet, 'notification')
            self.assertEqual(calls, [])
            self._comment(record, self.quiet)
        self.assertEqual(len(calls), 1)
        self.assertLessEqual(calls[0], 3)
