# -*- coding: utf-8 -*-
# Part of user_access_expiry. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestAccessExpiry(TransactionCase):

    def test_last_day_is_a_working_day(self):
        today = fields.Date.context_today(self.env['res.users'])
        user = new_test_user(self.env, 'expiry_test', 'base.group_user')
        user.access_expiry_date = today
        self.env['res.users']._cron_deactivate_expired_users()
        self.assertTrue(user.active)
        user.access_expiry_date = today - timedelta(days=1)
        self.env['res.users']._cron_deactivate_expired_users()
        self.assertFalse(user.active)
        self.assertTrue(user.deactivated_by_expiry)

    def test_reactivate(self):
        today = fields.Date.context_today(self.env['res.users'])
        for days, kept in ((0, True), (1, False)):
            user = new_test_user(self.env, 'expiry_test_%s' % days, 'base.group_user')
            user.write({'access_expiry_date': today - timedelta(days=days), 'deactivated_by_expiry': True, 'active': False})
            user.active = True
            self.assertEqual(bool(user.access_expiry_date), kept)
            self.assertFalse(user.deactivated_by_expiry)
