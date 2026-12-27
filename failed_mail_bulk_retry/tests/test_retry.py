# -*- coding: utf-8 -*-
# Part of failed_mail_bulk_retry. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestRetry(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Mail = self.env['mail.mail']
        self.Wizard = self.env['failed.mail.retry.wizard']
        # only the messages of the test may be in the failed queue
        self.Mail.search([('state', '=', 'exception')]).write({'state': 'cancel'})
        self.delivered = []
        self.refuse = set()
        self.on_send = None

        def send_email(server, message, *args, **kwargs):
            address = message['To']
            if any(bad in address for bad in self.refuse):
                raise ValueError('550 mailbox unavailable')
            self.delivered.append(address)
            if self.on_send:
                self.on_send(address)
            return message['Message-Id']

        patcher = patch.object(type(self.env['ir.mail_server']), 'send_email', send_email)
        patcher.start()
        self.addCleanup(patcher.stop)
        # from 19.0 nothing is sent during tests unless this is switched off
        if hasattr(type(self.env['ir.mail_server']), '_disable_send'):
            self.startPatcher(patch.object(
                type(self.env['ir.mail_server']), '_disable_send', lambda server: False))
            self.startPatcher(patch.object(
                type(self.env['ir.mail_server']), '_connect__', lambda server, *a, **k: None))

    def _mail(self, name, state='exception'):
        return self.Mail.create({
            'subject': name, 'email_to': '%s@example.com' % name,
            'email_from': 'admin@example.com', 'body_html': '<p>x</p>',
            'state': state, 'auto_delete': False,
        })

    def _times(self, name):
        return len([a for a in self.delivered if '%s@example.com' % name in a])

    def test_only_failed_are_retried(self):
        failed = self._mail('failed')
        others = {state: self._mail(state, state)
                  for state in ('sent', 'outgoing', 'cancel', 'received')}
        every = failed
        for mail in others.values():
            every |= mail
        counters = every._fmbr_retry()
        self.assertEqual((counters['sent'], counters['skipped']), (1, 4))
        self.assertEqual(len(self.delivered), 1)
        self.assertEqual(failed.state, 'sent')
        for state, mail in others.items():
            self.assertEqual(mail.state, state)

    def test_delivered_mail_is_never_sent_again(self):
        mail = self._mail('once')
        first = self.Wizard.create({})
        stale = self.Wizard.create({})  # a second tab, opened before the run
        (first.line_ids | stale.line_ids).write({'selected': True})
        first.action_retry_selected()
        stale.action_retry_selected()
        self.assertEqual((stale.skipped_count, stale.requeued_count), (1, 0))
        since = self.Wizard.create({'retry_since_date': fields.Date.today() - timedelta(days=2)})
        since.action_retry_since()
        mail._fmbr_retry()
        self.assertEqual(self._times('once'), 1)

    def test_handled_elsewhere_during_the_run(self):
        first, second = self._mail('first'), self._mail('second')

        def somebody_else(address):
            self.env.cr.execute("UPDATE mail_mail SET state = 'sent' WHERE id = %s", [second.id])

        self.on_send = somebody_else
        counters = (first + second)._fmbr_retry()
        self.assertEqual((counters['sent'], counters['skipped']), (1, 1))
        self.assertEqual(self._times('second'), 0)

    def test_bad_mails_do_not_stop_the_others(self):
        good, refused, crash, last = [self._mail(n) for n in ('good', 'refused', 'crash', 'last')]
        self.refuse = {'refused'}
        send = type(self.Mail).send

        def broken_send(mails, *args, **kwargs):
            if mails == crash:
                raise RuntimeError('broken message')
            return send(mails, *args, **kwargs)

        with patch.object(type(self.Mail), 'send', broken_send):
            counters = (good + refused + crash + last)._fmbr_retry()
        self.assertEqual((counters['sent'], counters['failed_again'], counters['errors']), (2, 1, 1))
        self.assertEqual([good.state, refused.state, crash.state, last.state],
                         ['sent', 'exception', 'exception', 'sent'])

    def test_each_delivery_is_saved_before_the_next(self):
        mails = self._mail('a') + self._mail('b') + self._mail('c')
        saved = []

        def commit(model):
            saved.append(mails.mapped('state'))

        with patch.object(type(self.Mail), '_fmbr_commit', commit):
            mails._fmbr_retry()
        # what is not reached yet stays failed, so an interrupted run loses nothing
        self.assertEqual(saved, [['sent', 'exception', 'exception'],
                                 ['sent', 'sent', 'exception'],
                                 ['sent', 'sent', 'sent']])

    def test_without_immediate_sending(self):
        mail = self._mail('later')
        counters = mail._fmbr_retry(send_now=False)
        self.assertEqual((mail.state, counters['still_queued'], self.delivered),
                         ('outgoing', 1, []))

    def test_administrators_only_and_distinct_labels(self):
        user = new_test_user(self.env, 'fmbr_employee', 'base.group_user')
        with self.assertRaises(AccessError):
            self.Wizard.with_user(user).action_open()
        labels = [f['string'] for f in self.Wizard.fields_get().values()]
        self.assertEqual(labels.count('Failed Messages'), 1)
