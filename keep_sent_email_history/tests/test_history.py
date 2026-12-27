# -*- coding: utf-8 -*-
import importlib.util
import os
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestKeepHistory(TransactionCase):

    def setUp(self):
        super(TestKeepHistory, self).setUp()
        self.Mail = self.env['mail.mail'].sudo()
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        self.employee = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'History Employee', 'login': 'history_employee',
            'email': 'history_employee@example.com',
            groups: [(6, 0, self.env.ref('base.group_user').ids)],
        })
        self.partner = self.env['res.partner'].create({
            'name': 'History Customer', 'email': 'customer@example.com'})
        self.env['ir.config_parameter'].sudo().search(
            [('key', 'like', 'keep_sent_email_history.')]).unlink()

    def _send(self, mail):
        """Really run Odoo's sending, only the SMTP server is replaced."""
        server = type(self.env['ir.mail_server'])
        fakes = {
            '_disable_send': lambda *args: False,
            'connect': lambda *args, **kwargs: None,
            '_connect__': lambda *args, **kwargs: None,
            'send_email': lambda obj, message, *args, **kwargs: message['Message-Id'],
        }
        patches = [patch.object(server, name, fake)
                   for name, fake in fakes.items() if hasattr(server, name)]
        for fake in patches:
            fake.start()
        try:
            mail.send()
        finally:
            for fake in patches:
                fake.stop()

    def _send_template(self):
        template = self.env['mail.template'].create({
            'name': 'History test', 'subject': 'Your statement',
            'model_id': self.env.ref('base.model_res_partner').id,
            'email_to': 'customer@example.com', 'body_html': '<p>Private figures</p>',
            'auto_delete': True,
        })
        mail = self.Mail.browse(template.send_mail(self.partner.id))
        self._send(mail)
        return mail

    def _mail(self, body, **vals):
        values = {'subject': 'Test', 'email_to': 'customer@example.com',
                  'body_html': body, 'auto_delete': True}
        values.update(vals)
        mail = self.Mail.create(values)
        self._send(mail)
        return mail

    def test_sent_mail_is_kept(self):
        """Mails that Odoo deletes after sending stay, with their content."""
        mail = self._send_template()
        self.assertTrue(mail.exists())
        self.assertEqual(mail.state, 'sent')
        self.assertTrue(mail.kept_by_history)
        self.assertIn('Private figures', mail.body_html)

        # a chatter notification: the mail belongs to an existing message
        message = self.partner.message_post(body='Hello', message_type='comment')
        notification = self._mail('<p>Hello</p>', mail_message_id=message.id)
        self.assertTrue(notification.exists())
        self.assertIn(message, self.partner.message_ids)

        # switched off: Odoo deletes again
        self.env['res.config.settings'].create({'keep_email_history': False}).execute()
        self.assertFalse(self._mail('<p>Gone</p>').exists())

    def test_secret_links_are_not_kept(self):
        base = 'http://localhost'
        for link in (
                '/web/reset_password?token=abc',
                '/web/signup?token=abc'):
            mail = self._mail('<a href="%s%s">Open</a>' % (base, link))
            self.assertFalse(mail.exists(), link)
        self.assertFalse(self._mail('<p>Code 123456</p>', model='res.users',
                                    res_id=self.employee.id).exists())

    def test_customer_mail_is_kept_without_its_login_token(self):
        """Quotations and invoices to customers without account have a "View"
        button with a login token: keep the mail, not the token."""
        link = '/mail/view?model=res.partner&amp;auth_signup_token=S3cret-x_1&amp;res_id=1'
        delivered = []
        body = '<p>Your quotation</p><a href="http://localhost%s">View</a>' % link
        mail = self.Mail.create({'subject': 'Quotation', 'email_to': 'customer@example.com',
                                 'body_html': body, 'auto_delete': True})
        self.assertIn('S3cret-x_1', mail.body_html, 'the token is needed until it is sent')
        original = type(mail)._keep_history_remove_tokens

        def spy(mails):
            delivered.append(mails.body_html)
            return original(mails)
        with patch.object(type(mail), '_keep_history_remove_tokens', spy):
            self._send(mail)
        self.assertIn('S3cret-x_1', delivered[0], 'the customer got a working link')
        self.assertTrue(mail.exists())
        self.assertEqual(mail.state, 'sent')
        self.assertIn('Your quotation', mail.body_html)
        self.assertIn('res_id=1', mail.body_html)
        for text in (mail.body_html, mail.body):
            self.assertNotIn('S3cret', str(text or ''))

    def test_only_administrators_read_history(self):
        mail = self._send_template()
        message = mail.mail_message_id
        with self.assertRaises(AccessError):
            mail.with_user(self.employee).sudo(False).read(['body_html'])
        # the kept copy must not show up on the customer's record
        Message = self.env['mail.message'].with_user(self.employee)
        self.assertFalse(Message.search([('id', '=', message.id)]))
        with self.assertRaises(AccessError):
            Message.browse(message.id).read(['body'])
        self.assertNotIn(message, self.partner.message_ids)

    def test_auto_delete_switched_on_later(self):
        mail = self.Mail.create({'subject': 'Later', 'body_html': '<p>x</p>',
                                 'model': 'res.partner', 'res_id': self.partner.id})
        mail.write({'auto_delete': True})
        self.assertTrue(mail.kept_by_history)
        self.assertFalse(mail.auto_delete)
        self.assertNotIn(mail.mail_message_id, self.partner.message_ids)

    def test_cleanup_follows_retention(self):
        old, recent = self._send_template(), self._mail('<p>new</p>')
        waiting = self.Mail.create({'subject': 'Waiting', 'auto_delete': True})
        manual = self.Mail.create({'subject': 'Manual', 'state': 'sent'})
        message = old.mail_message_id
        mail_model = self.env['mail.mail']
        if hasattr(mail_model, 'flush_model'):
            mail_model.flush_model()
        else:  # 14.0 and 15.0
            mail_model.flush()
        self.env.cr.execute('UPDATE mail_mail SET write_date = %s WHERE id IN %s', [
            fields.Datetime.now() - timedelta(days=40), (old.id, waiting.id, manual.id)])
        if hasattr(mail_model, 'invalidate_model'):
            mail_model.invalidate_model()
        else:
            mail_model.invalidate_cache()
        settings = self.env['res.config.settings']

        settings.create({'keep_email_history': True, 'keep_email_history_days': 0}).execute()
        self.assertEqual(settings.get_values()['keep_email_history_days'], 0)
        self.assertEqual(self.Mail._cron_purge_kept_emails(), 0)
        self.assertTrue(old.exists())

        settings.create({'keep_email_history': True, 'keep_email_history_days': 30}).execute()
        self.Mail._cron_purge_kept_emails()
        self.assertFalse(old.exists())
        self.assertFalse(message.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(waiting.exists())
        self.assertTrue(manual.exists())

    def test_update_from_older_version(self):
        """Mails kept by 1.0.2: shown in chatter and with signup tokens."""
        common = {'model': 'res.partner', 'res_id': self.partner.id,
                  'kept_by_history': True, 'state': 'sent'}
        shown = self.Mail.create(dict(common, body_html='<p>x</p>'))
        secret = self.Mail.create(dict(
            common, body_html='<p>Quote</p><a href="/mail/view?auth_signup_token=abc9">x</a>'))
        failed = self.Mail.create(dict(
            common, state='exception', body_html='<a href="/mail/view?auth_signup_token=abc9">x</a>'))
        self.assertIn(shown.mail_message_id, self.partner.message_ids)
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'migrations', '1.0.3', 'post-migration.py')
        spec = importlib.util.spec_from_file_location('keep_history_migration', path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        script.migrate(self.env.cr, '1.0.2')
        if hasattr(self.partner, 'invalidate_recordset'):
            self.partner.invalidate_recordset()
        else:
            self.partner.invalidate_cache()
        self.assertTrue(secret.exists(), 'an update never deletes history')
        self.assertIn('Quote', secret.body_html)
        self.assertNotIn('abc9', secret.body_html)
        self.assertIn('abc9', failed.body_html, 'it may still be sent')
        self.assertTrue(shown.exists())
        self.assertNotIn(shown.mail_message_id, self.partner.message_ids)
