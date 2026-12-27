# -*- coding: utf-8 -*-
# Part of failed_mail_alert. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

LAST_ALERT = 'failed_mail_alert.last_alert'


def _delivered(mails, *args, **kwargs):
    mails.write({'state': 'sent'})
    return True


@tagged('post_install', '-at_install')
class TestFailedMailAlert(TransactionCase):

    def setUp(self):
        super(TestFailedMailAlert, self).setUp()
        self.Mail = self.env['mail.mail'].sudo()
        self.Mail.search([('state', 'in', ['outgoing', 'exception'])]).write({'state': 'cancel'})
        icp = self.env['ir.config_parameter'].sudo()
        icp.search([('key', '=like', 'failed_mail_alert.%')]).unlink()
        icp.create({'key': 'failed_mail_alert.threshold', 'value': '1'})
        self.env.ref('base.user_admin').email = 'admin@example.com'

    def _stuck_mail(self, age_hours=3, **vals):
        values = {'subject': 'Secret salary letter', 'email_to': 'client@example.com',
                  'state': 'exception', 'failure_reason': 'Relay refused'}
        values.update(vals)
        mail = self.Mail.create(values)
        self.env.cr.execute('UPDATE mail_mail SET create_date = %s WHERE id = %s',
                            [fields.Datetime.now() - timedelta(hours=age_hours), mail.id])
        return mail

    def _notices(self):
        return self.Mail.search([('failed_alert_notice', '=', True)])

    def _check(self):
        return self.Mail._failed_mail_alert_check()

    def _delivery_works(self):
        return patch.object(type(self.Mail), 'send', _delivered)

    def _server_down(self):
        server = type(self.env['ir.mail_server'])
        name = '_connect__' if hasattr(server, '_connect__') else 'connect'

        def refuse(*args, **kwargs):
            raise OSError('Connection refused')
        return patch.object(server, name, refuse)

    def test_one_failed_mail_one_alert(self):
        self._stuck_mail()
        with self._delivery_works():
            self.assertEqual(self._check(), 1)
            self.assertEqual(self._check(), 0)
        self.assertEqual(len(self._notices()), 1)
        self.assertIn('Secret salary letter', self._notices().body_html)

    def test_failing_alert_does_not_loop(self):
        mail = self._stuck_mail()
        with self._server_down():
            for _run in range(3):
                self.assertEqual(self._check(), 0)
        notice = self._notices()
        self.assertEqual((len(notice), notice.state), (1, 'exception'))
        # the undelivered alert alone, however old, is no reason to alert
        mail.state = 'cancel'
        self.env.cr.execute("UPDATE mail_mail SET create_date = create_date - interval '2 days' "
                            "WHERE id = %s", [notice.id])
        with self._delivery_works():
            self.assertEqual(self._check(), 0)
        self.assertEqual(self._notices(), notice)

    def test_unsent_alert_is_tried_again(self):
        self._stuck_mail()
        with self._server_down():
            self.assertEqual(self._check(), 0)
        self.assertFalse(self.env['ir.config_parameter'].sudo().search([('key', '=', LAST_ALERT)]))
        notice = self._notices()
        with self._delivery_works():
            self.assertEqual(self._check(), 1)
            self.assertEqual(self._check(), 0)
        self.assertEqual((self._notices(), notice.state), (notice, 'sent'))

    def test_alert_is_private(self):
        employee = new_test_user(self.env, 'mail_alert_employee', 'base.group_user',
                                 email='employee@example.com')
        self._stuck_mail()
        with self._delivery_works():
            self._check()
        notice = self._notices()
        self.assertNotIn('employee@example.com', notice.email_to)
        with self.assertRaises(AccessError):
            notice.with_user(employee).sudo(False).read(['body_html'])
        self.assertFalse(self.env['mail.message'].with_user(employee).search(
            [('id', '=', notice.mail_message_id.id)]))

    def test_scheduled_mail_ages_from_its_send_date(self):
        now = fields.Datetime.now()
        mail = self._stuck_mail(age_hours=72, state='outgoing',
                                scheduled_date=now - timedelta(minutes=1))
        with self._delivery_works():
            self.assertEqual(self._check(), 0)
            mail.scheduled_date = now - timedelta(hours=2)
            self.assertEqual(self._check(), 1)

    def test_copy_recipients_are_listed(self):
        self._stuck_mail(email_to=False, email_cc='copy@example.com')
        with self._delivery_works():
            self._check()
        self.assertIn('copy@example.com', self._notices().body_html)
