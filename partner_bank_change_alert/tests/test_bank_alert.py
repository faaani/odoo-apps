# -*- coding: utf-8 -*-
# Part of partner_bank_change_alert. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged

LOGGER = 'odoo.addons.partner_bank_change_alert.models.res_partner_bank'
OLD = 'BE71096123456769'
NEW = 'BE68539007547034'


@tagged('post_install', '-at_install')
class TestBankAlert(TransactionCase):

    def setUp(self):
        super(TestBankAlert, self).setUp()
        Bank = self.env['res.partner.bank']
        self.num = 'account_number' if 'account_number' in Bank._fields else 'acc_number'
        self.partner = self.env['res.partner'].create({'name': 'Vendor Alpha'})
        self.other = self.env['res.partner'].create({'name': 'Vendor Beta'})
        self.watcher = new_test_user(
            self.env, 'bank_watcher', 'base.group_user',
            email='watcher@example.com', notification_type='email')
        self.group = self.env['res.groups'].create({'name': 'Bank watchers'})
        self.watcher.write({self._groups_field(): [(4, self.group.id)]})
        self.env['res.config.settings'].create(
            {'bank_alert_group_id': self.group.id}).execute()

    def _groups_field(self):
        return 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'

    def _account(self, partner=None, number=OLD):
        return self.env['res.partner.bank'].create(
            {self.num: number, 'partner_id': (partner or self.partner).id})

    def _alerts(self, partner=None):
        """The alerts of this module posted on a contact, oldest first."""
        messages = self.env['mail.message'].search(
            [('model', '=', 'res.partner'),
             ('res_id', '=', (partner or self.partner).id)], order='id')
        return [m for m in messages if 'UTC' in (m.body or '')
                and 'Bank account' in m.body]

    def _last(self, partner=None):
        body = self._alerts(partner)[-1].body
        # Odoo 20 writes numbers in groups of four
        self.assertNotIn(OLD[-8:], body.replace(' ', ''))
        self.assertNotIn(NEW[-8:], body.replace(' ', ''))
        self.assertNotIn(OLD, body)
        self.assertNotIn(NEW, body)
        return body

    def test_add_and_edit_by_every_route(self):
        account = self._account()
        self.assertIn('added: ****6769', self._last())
        self.assertIn(self.watcher.partner_id, self._alerts()[-1].partner_ids)
        account.sudo().write({self.num: NEW})
        self.assertIn('****6769 -&gt; ****7034', self._last().replace('->', '-&gt;'))
        # the sanitized field is another door to the same number (also by RPC)
        account.write({'sanitized_' + self.num: OLD})
        self.assertEqual(account[self.num].replace(' ', ''), OLD)
        self.assertIn('****7034', self._last())
        self.assertEqual(len(self._alerts()), 3)
        # import
        result = self.env['res.partner.bank'].load(
            [self.num, 'partner_id/.id'], [[NEW, str(self.partner.id)]])
        self.assertTrue(result['ids'], result['messages'])
        self.assertIn('added: ****7034', self._last())
        # from the contact form
        self.partner.write({'bank_ids': [(1, account.id, {self.num: 'BE1234567890'})]})
        self.assertIn('****7890', self._last())
        # the same value again is not a change
        count = len(self._alerts())
        account.write({self.num: 'BE1234567890'})
        self.assertEqual(len(self._alerts()), count)

    def test_move_archive_delete(self):
        account = self._account()
        account.write({'partner_id': self.other.id})
        for partner in (self.partner, self.other):
            self.assertIn('moved from partner Vendor Alpha to Vendor Beta',
                          self._last(partner))
        # one change, one notification
        self.assertEqual(
            [bool(self._alerts(p)[-1].partner_ids) for p in (self.other, self.partner)],
            [True, False])
        if 'allow_out_payment' in account._fields:  # 16.0+
            # with accounting, OdooBot may not trust: use a person who may
            groups = ['base.group_user', 'base.group_partner_manager'] + [
                xmlid for xmlid in ('account.group_validate_bank_account',
                                    'account.group_account_manager')
                if self.env.ref(xmlid, raise_if_not_found=False)]
            truster = new_test_user(self.env, 'bank_truster', ','.join(groups),
                                    email='truster@example.com')
            account.with_user(truster).write({'allow_out_payment': True})
            self.assertIn('marked trusted', self._last(self.other))
            account.with_user(truster).write({'allow_out_payment': False})
            self.assertIn('marked untrusted', self._last(self.other))
        if 'active' in account._fields:
            account.write({'active': False})
            self.assertIn('archived', self._last(self.other))
            account.write({'active': True})
            self.assertIn('unarchived', self._last(self.other))
        count = len(self._alerts(self.other))
        account.unlink()  # deletes up to 18, archives since 19
        self.assertEqual(len(self._alerts(self.other)), count + 1)
        body = self._last(self.other)
        self.assertIn('archived' if account.exists() else 'removed', body)

    def test_contact_merge(self):
        account = self._account(self.other)
        self.env['base.partner.merge.automatic.wizard']._merge(
            [self.partner.id, self.other.id], self.partner)
        self.assertEqual(account.partner_id, self.partner)
        self.assertTrue([m for m in self._alerts()
                         if 'moved from partner Vendor Beta' in m.body])

    def test_author_without_email(self):
        clerk = new_test_user(
            self.env, 'bank_clerk',
            'base.group_user,base.group_partner_manager')
        clerk.partner_id.email = False
        account = self._account()
        account.with_user(clerk).write({self.num: NEW})
        self.assertIn('****7034', self._last())
        self.assertEqual(self._alerts()[-1].author_id, clerk.partner_id)

    def test_recipients_and_mail(self):
        portal = new_test_user(self.env, 'bank_portal', 'base.group_portal',
                               email='portal@example.com')
        portal.write({self._groups_field(): [(4, self.group.id)]})
        mails = self.env['mail.mail'].sudo()
        before = mails.search([])
        with patch.object(type(mails), 'unlink', lambda self: True):
            self._account()
        alert = self._alerts()[-1]
        self.assertIn(self.watcher.partner_id, alert.partner_ids)
        self.assertNotIn(portal.partner_id, alert.partner_ids)
        sent = mails.search([]) - before
        self.assertTrue(sent)
        for mail in sent:
            self.assertNotIn(OLD[-8:], (mail.body_html or '').replace(' ', ''))

    def test_failure_is_logged_and_does_not_block(self):
        account = self._account()

        def boom(*args, **kwargs):
            raise ValueError('mail is down')

        with patch.object(type(self.partner), 'message_post', boom), \
                self.assertLogs(LOGGER, 'ERROR') as logs:
            account.write({self.num: NEW})
        self.assertIn('NOT blocked', logs.output[0])
        self.assertEqual(account[self.num].replace(' ', ''), NEW)
