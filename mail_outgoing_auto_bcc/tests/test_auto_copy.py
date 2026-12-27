# -*- coding: utf-8 -*-
# Part of mail_outgoing_auto_bcc. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import smtplib
import threading
from email.message import EmailMessage
from unittest.mock import patch

from odoo import modules
from odoo.tests import TransactionCase, tagged

COPY = 'copy@example.com'
CC = 'audit@example.com'


class FakeSmtp(object):
    """Stands in for the mail server and keeps what would leave Odoo."""
    from_filter = False
    smtp_from = False

    def __init__(self):
        self.sent = []       # (envelope recipients, message as text, headers and body)
        self.refused = set()

    def send_message(self, message, from_addr, to_addrs):
        # like smtplib on a server without SMTPUTF8
        ''.join([from_addr] + list(to_addrs)).encode('ascii')
        refused = dict((a, (550, b'no')) for a in to_addrs if a in self.refused)
        if len(refused) == len(to_addrs):
            raise smtplib.SMTPRecipientsRefused(refused)
        text = message.as_string()
        for part in message.walk():
            if not part.is_multipart():
                text += (part.get_payload(decode=True) or b'').decode('utf-8', 'replace')
        self.sent.append((list(to_addrs), text))
        return refused

    def quit(self):
        pass


@tagged('post_install', '-at_install')
class TestAutoCopy(TransactionCase):

    def setUp(self):
        super(TestAutoCopy, self).setUp()
        self._configure(self.env.company, bcc=COPY)
        self.smtp = FakeSmtp()
        server = type(self.env['ir.mail_server'])
        connect = '_connect__' if hasattr(server, '_connect__') else 'connect'
        self._patch(patch.object(server, connect, lambda *args, **kwargs: self.smtp))
        # let Odoo hand the message to the (fake) server although tests run
        for name in ('_disable_send', '_is_test_mode'):
            if hasattr(server, name):
                self._patch(patch.object(server, name, lambda *args: False))
        if hasattr(modules.module, 'current_test'):
            self._patch(patch.object(modules.module, 'current_test', False))
        self._patch(patch.object(threading.current_thread(), 'testing', False, create=True))

    def _patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def _configure(self, company, cc='', bcc=''):
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('mail_outgoing_auto_bcc.cc.%d' % company.id, cc)
        icp.set_param('mail_outgoing_auto_bcc.bcc.%d' % company.id, bcc)

    def _partner(self, email, **vals):
        return self.env['res.partner'].create(dict(vals, name=email, email=email))

    def _send(self, **vals):
        mail = self.env['mail.mail'].create(dict({
            'email_from': 'boss@example.com', 'email_to': 'client@example.com',
            'subject': 'S', 'body_html': '<p>Hello</p>'}, **vals))
        del self.smtp.sent[:]
        mail.send()
        return mail

    def _deliveries(self, address):
        return sum(to.count(address) for to, _text in self.smtp.sent)

    def _copied(self, **vals):
        """ Is this mail copied, by the same steps as when it is sent? """
        mail = self.env['mail.mail'].create(dict(
            {'email_to': 'a@example.com', 'subject': 'S', 'body_html': '<p>Hello</p>'}, **vals))
        message = EmailMessage()
        message['To'] = 'a@example.com'
        self.env['ir.mail_server'].with_context(
            mail_auto_copy_company_id=mail._auto_copy_company_key())._auto_copy_apply(message)
        return COPY in str(message['Bcc'] or '')

    def test_normal_mail(self):
        self.assertTrue(self._copied())
        self.assertTrue(self._copied(model='res.partner', res_id=self.env.user.partner_id.id))

    def test_mail_with_a_password_link(self):
        self.assertFalse(self._copied(model='res.users', res_id=self.env.uid))
        self.assertFalse(self._copied(model='portal.wizard.user', res_id=1))
        for path in ('/web/signup?token=abc', '/web/reset_password?token=abc'):
            body = '<a href="https://x.example%s">Go</a>' % path
            self.assertFalse(self._copied(body_html=body), path)
            self._send(body_html=body)
            self.assertEqual(self._deliveries('client@example.com'), 1)
            self.assertEqual(self._deliveries(COPY), 0, path)

    def test_copy_of_a_customer_mail_has_no_login_token(self):
        body = ('<p>Your quotation \u00e9</p><a href="https://x.example/mail/view?model=sale.order'
                '&amp;auth_signup_token=S3cret9&amp;res_id=1">View</a>')
        mail = self._send(body_html=body)
        self.assertEqual(mail.state, 'sent', mail.failure_reason)
        self.assertEqual([to for to, _text in self.smtp.sent], [['client@example.com'], [COPY]])
        original, copied = [text for _to, text in self.smtp.sent]
        self.assertIn('S3cret9', original)
        self.assertNotIn('S3cret9', copied)
        self.assertIn('Your quotation \u00e9', copied)
        self.assertIn('res_id=1', copied)
        # several customers: still one copy
        self._send(body_html=body, recipient_ids=[(4, self._partner('o@example.com').id)])
        self.assertEqual(self._deliveries(COPY), 1)
        # a refused copy does not touch the customer's mail
        self.smtp.refused = {COPY}
        self.assertEqual(self._send(body_html=body).state, 'sent')
        self.smtp.refused = {'client@example.com'}
        self.assertEqual(self._send(body_html=body).state, 'exception')
        self.assertEqual(self._deliveries(COPY), 0)

    def test_unreadable_text_never_stops_the_mail(self):
        content = '%s.ir_mail_server._text_parts' % 'odoo.addons.mail_outgoing_auto_bcc.models'
        with patch(content, side_effect=LookupError('unknown encoding')):
            mail = self._send()
        self.assertEqual(mail.state, 'sent', mail.failure_reason)
        self.assertEqual([to for to, _text in self.smtp.sent], [['client@example.com']])

    def test_customer_never_sees_the_bcc(self):
        mail = self._send(recipient_ids=[(4, self._partner('other@example.com').id)])
        self.assertEqual(mail.state, 'sent')
        self.assertEqual(self._deliveries(COPY), 1)
        for _to, text in self.smtp.sent:
            self.assertNotIn(COPY, text)
            self.assertNotIn('Bcc', text)

    def test_one_mail_one_copy(self):
        self._configure(self.env.company, cc=CC, bcc=COPY)
        partners = [self._partner('p%d@example.com' % i) for i in range(3)]
        self._send(email_to=False, recipient_ids=[(4, p.id) for p in partners])
        self.assertEqual(len(self.smtp.sent), 3)
        self.assertEqual(self._deliveries(CC), 1)
        self.assertEqual(self._deliveries(COPY), 1)
        # the Cc header is on each of the three messages
        self.assertEqual([CC in text for _to, text in self.smtp.sent], [True] * 3)
        # a copy address that is a recipient anyway gets the mail only once
        partners.append(self._partner(COPY))
        self._send(email_to=False, recipient_ids=[(4, p.id) for p in partners])
        self.assertEqual(self._deliveries(COPY), 1)

    def test_bad_copy_address_never_stops_the_mail(self):
        self._configure(self.env.company, bcc='j\u00f6hn@example.com, nonsense, <>, %s' % COPY)
        mail = self._send()
        self.assertEqual(mail.state, 'sent', mail.failure_reason)
        self.assertEqual(self.smtp.sent[0][0], ['client@example.com', COPY])
        self.smtp.refused = {COPY}
        mail = self._send()
        self.assertEqual(mail.state, 'sent', mail.failure_reason)
        self.assertEqual(self._deliveries('client@example.com'), 1)

    def test_copy_does_not_hide_a_failed_mail(self):
        self.smtp.refused = {'client@example.com'}
        self.assertEqual(self._send().state, 'exception')
        # no usable address at all: the copy must not be "the delivery"
        self.smtp.refused = set()
        self.assertEqual(self._send(email_to='nonsense').state, 'exception')
        self.assertEqual(self._deliveries(COPY), 0)

    def test_company_of_the_document(self):
        other = self.env['res.company'].create({'name': 'Other company'})
        self._configure(other, bcc='other-archive@example.com')
        record = self._partner('doc@example.com', company_id=other.id)
        self._send(model='res.partner', res_id=record.id)
        self.assertEqual(self._deliveries('other-archive@example.com'), 1)
        self.assertEqual(self._deliveries(COPY), 0)
