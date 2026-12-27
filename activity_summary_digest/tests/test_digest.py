# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDigest(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Users = self.env['res.users']
        self.user = self.Users.with_context(no_reset_password=True).create({
            'name': 'Digest User', 'login': 'digest_user',
            'email': 'digest_user@example.com', 'tz': 'UTC'})
        self.today = self.Users._activity_digest_today(self.user)
        self.partner = self.env['res.partner'].create({'name': 'Due Partner'})

    def _activity(self, days, record=None, summary='Call', user=None):
        vals = {
            'activity_type_id': self.env.ref('mail.mail_activity_data_todo').id,
            'summary': summary,
            'date_deadline': self.today + timedelta(days=days),
            'user_id': (user or self.user).id,
        }
        if record is not False:
            record = record or self.partner
            vals.update(res_model_id=self.env['ir.model']._get(record._name).id,
                        res_id=record.id)
        return self.env['mail.activity'].create(vals)

    def _rows(self):
        data = self.Users._activity_digest_collect(self.user)
        return [row for group in data['groups'] for row in group['rows']]

    def test_only_own_due_and_overdue(self):
        self.assertFalse(self.Users._activity_digest_send_one(self.user))
        self._activity(-2, summary='late')
        self._activity(0, summary='today')
        self._activity(1, summary='tomorrow')
        self._activity(0, summary='not mine', user=self.env.ref('base.user_admin'))
        self.assertEqual([(r['summary'], r['overdue']) for r in self._rows()],
                         [('late', True), ('today', False)])
        mail = self.Users._activity_digest_send_one(self.user)
        self.assertTrue(mail)

    def test_activity_without_document(self):
        # 17.0 and 18.0 require a document, later versions do not
        if self.env['mail.activity']._fields['res_model_id'].required:
            return
        act = self._activity(0, record=False, summary='Buy stamps')
        row, = self._rows()
        self.assertEqual(row['name'], 'Buy stamps')
        self.assertTrue(row['url'].endswith('/mail.activity/%s' % act.id))

    def test_cap_keeps_the_oldest_of_all_types(self):
        for _i in range(100):
            self._activity(-1)
        self._activity(-50, summary='partner oldest')
        # a second document type the user can read but not write
        self._activity(-10, record=self.env.company, summary='company old')
        data = self.Users._activity_digest_collect(self.user)
        summaries = [row['summary'] for row in self._rows()]
        self.assertEqual((data['count'], len(summaries)), (100, 100))
        self.assertTrue(data['truncated'])
        self.assertIn('partner oldest', summaries)
        self.assertIn('company old', summaries)

    def test_link_of_model_without_dot(self):
        url = self.Users._activity_digest_record_url('http://x', 'x_vehicle', 3)
        if '/odoo/' in url:
            self.assertEqual(url, 'http://x/odoo/m-x_vehicle/3')
        else:
            self.assertIn('model=x_vehicle', url)

    def test_user_switches_own_digest(self):
        me = self.user.with_user(self.user)
        me.write({'activity_digest_optin': True})
        self.assertTrue(me.activity_digest_optin)
        me.write({'activity_digest_optin': False})
        self.assertFalse(self.user.activity_digest_optin)

    def test_cron_and_master_switch(self):
        self.user.activity_digest_optin = True
        self._activity(0)
        self.assertIn(self.user.id, self.Users._activity_digest_cron())
        settings = self.env['res.config.settings']
        settings.create({'activity_digest_enabled': False}).set_values()
        self.assertFalse(settings.get_values()['activity_digest_enabled'])
        self.assertEqual(self.Users._activity_digest_cron(), [])

    def test_employee_cannot_run_or_enable_all(self):
        with self.assertRaises(AccessError):
            self.Users.with_user(self.user)._activity_digest_cron()
        with self.assertRaises(AccessError):
            self.env['res.config.settings'].create({}).with_user(
                self.user).action_activity_digest_enable_all()

    def test_today_is_the_users_today(self):
        self.user.tz = 'Pacific/Kiritimati'
        ahead = self.Users._activity_digest_today(self.user)
        self.user.tz = 'Pacific/Pago_Pago'
        behind = self.Users._activity_digest_today(self.user)
        self.assertGreaterEqual((ahead - behind).days, 1)
