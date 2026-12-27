# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestFollowersBulk(TransactionCase):

    def setUp(self):
        super(TestFollowersBulk, self).setUp()
        Partner = self.env['res.partner']
        self.other_company = self.env['res.company'].create({'name': 'Bulk Other Co'})
        self.agent = Partner.create({'name': 'Agent', 'email': 'agent@example.com'})
        self.customer = Partner.create({'name': 'Customer', 'email': 'customer@example.com'})
        self.records = Partner.create([{'name': 'Rec %s' % i} for i in range(3)])
        # a contact of another company: the multi-company rule refuses it
        self.refused = Partner.create({'name': 'Refused', 'company_id': self.other_company.id})

    def _user(self, login, *groups):
        Users = self.env['res.users'].with_context(no_reset_password=True)
        field = 'group_ids' if 'group_ids' in Users._fields else 'groups_id'
        company = self.env.company
        return Users.create({
            'name': login, 'login': login, 'email': login + '@example.com',
            'company_id': company.id, 'company_ids': [(6, 0, company.ids)],
            field: [(6, 0, [self.env.ref(g).id for g in groups])],
        })

    def _apply(self, records, user=None, **values):
        env = self.env if user is None else self.env(user=user)
        wizard = env['followers.bulk.wizard'].with_context(
            active_model='res.partner', active_ids=records.ids).create(
                {name: [(6, 0, recs.ids)] for name, recs in values.items()})
        return wizard.action_apply()['params']

    def _followed(self, partner, records):
        records.invalidate_recordset() if hasattr(records, 'invalidate_recordset') \
            else records.invalidate_cache()
        return records.filtered(lambda r: partner in r.message_partner_ids)

    def test_add_and_remove_without_duplicates(self):
        self.records[0].message_subscribe(partner_ids=self.agent.ids)
        params = self._apply(self.records, partner_add_ids=self.agent)
        self.assertIn('2 follower(s) added', params['message'])
        self.assertEqual(self._followed(self.agent, self.records), self.records)
        params = self._apply(self.records, partner_remove_ids=self.agent)
        self.assertIn('3 removed', params['message'])
        self.assertFalse(self._followed(self.agent, self.records))

    def test_refused_record_does_not_stop_the_others(self):
        user = self._user('bulk_manager', 'base.group_user', 'base.group_partner_manager')
        selection = self.records + self.refused
        params = self._apply(selection, user, partner_add_ids=self.agent)
        self.assertEqual(self._followed(self.agent, selection), self.records)
        self.assertEqual(params['type'], 'warning')
        self.assertIn('1 record(s) skipped', params['message'])
        self.refused.message_subscribe(partner_ids=self.agent.ids)
        self._apply(selection, user, partner_remove_ids=self.agent)
        self.assertEqual(self._followed(self.agent, selection), self.refused)

    def test_no_write_access_changes_nothing(self):
        user = self._user('bulk_reader', 'base.group_user')
        self.records.message_subscribe(partner_ids=self.customer.ids)
        with self.assertRaises(UserError):
            self._apply(self.records, user, partner_add_ids=self.agent,
                        partner_remove_ids=self.customer)
        self.assertFalse(self._followed(self.agent, self.records))
        self.assertEqual(self._followed(self.customer, self.records), self.records)

    def test_chosen_subtypes_keep_existing_subscriptions(self):
        comment = self.env.ref('mail.mt_comment')
        note = self.env.ref('mail.mt_note')
        first = self.records[0]
        first.message_subscribe(partner_ids=self.agent.ids, subtype_ids=comment.ids)
        self._apply(self.records, partner_add_ids=self.agent, subtype_ids=note)
        followers = self.env['mail.followers'].search([
            ('res_model', '=', 'res.partner'), ('res_id', 'in', self.records.ids),
            ('partner_id', '=', self.agent.id)])
        kept = {f.res_id: f.subtype_ids for f in followers}
        self.assertEqual(kept[first.id], comment)
        self.assertEqual(kept[self.records[1].id], note)
        self.assertEqual(kept[self.records[2].id], note)

    def test_adding_a_customer_sends_nothing(self):
        Mail = self.env['mail.mail'].sudo()
        Notification = self.env['mail.notification'].sudo()
        Message = self.env['mail.message'].sudo()
        counts = (Mail.search_count([]), Notification.search_count([]), Message.search_count([]))
        self._apply(self.records, partner_add_ids=self.customer)
        self.assertEqual(self._followed(self.customer, self.records), self.records)
        self.assertEqual(
            (Mail.search_count([]), Notification.search_count([]), Message.search_count([])),
            counts)
        # even with the internal subtype picked, internal notes stay internal
        record = self.records[1]
        record.message_unsubscribe(partner_ids=self.customer.ids)
        self._apply(record, partner_add_ids=self.customer,
                    subtype_ids=self.env.ref('mail.mt_note'))
        message = record.message_post(
            body='internal', message_type='comment', subtype_xmlid='mail.mt_note')
        self.assertFalse(Notification.search([
            ('mail_message_id', '=', message.id),
            ('res_partner_id', '=', self.customer.id)]))
