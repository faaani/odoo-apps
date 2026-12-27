# -*- coding: utf-8 -*-
# Part of auto_deactivate_dormant_users. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged

PARAM = 'auto_deactivate_dormant_users.'


@tagged('post_install', '-at_install')
class TestDormantUsers(TransactionCase):

    def setUp(self):
        super(TestDormantUsers, self).setUp()
        self.now = fields.Datetime.now()
        self.params = self.env['ir.config_parameter'].sudo()
        self.params.set_param(PARAM + 'enabled', 'True')
        self.params.set_param(PARAM + 'tracking_since', fields.Datetime.to_string(self.now - timedelta(days=8)))
        self.user = self._old_user('dormant_test')

    def _old_user(self, login, group='base.group_user', logged_in=True):
        """ A user created 200 days ago, with the last login 95 days ago. """
        user = new_test_user(self.env, login, group)
        self.env.cr.execute('UPDATE res_users SET create_date = %s WHERE id = %s',
                            (self.now - timedelta(days=200), user.id))
        if logged_in:
            self._old_login(user)
        self._forget()
        return user

    def _old_login(self, user):
        self.env.cr.execute(
            'INSERT INTO res_users_log (create_uid, create_date, write_uid, write_date) VALUES (%s, %s, %s, %s)',
            (user.id, self.now - timedelta(days=95), user.id, self.now))

    def _forget(self):
        if hasattr(self.env, 'invalidate_all'):
            self.env.invalidate_all()
        else:
            self.env['res.users'].invalidate_cache()

    def _run(self):
        self.env['res.users']._cron_deactivate_dormant_users()
        self._forget()
        return self.user.active

    def test_really_dormant(self):
        self.assertFalse(self._run())
        self.assertTrue(self.user.deactivated_by_dormancy)

    def test_active_without_a_new_login(self):
        """ The login is 95 days old, but the user opens Odoo or is online. """
        online = self._old_user('online_test')
        model = 'mail.presence' if 'mail.presence' in self.env else 'bus.presence'
        presence = self.env[model].sudo().create({'user_id': online.id})
        self.env.cr.execute(
            'UPDATE "%s" SET last_presence = %%s WHERE id = %%s' % presence._table, (self.now, presence.id))
        self.user._dormancy_stamp_seen()
        self.assertTrue(self._run())
        self.assertTrue(online.active)

    def test_seen_long_ago(self):
        self.user._dormancy_stamp_seen()
        self.env.cr.execute(
            'UPDATE res_users SET dormancy_last_seen = %s WHERE id = %s', (self.now - timedelta(days=91), self.user.id))
        self._forget()
        self.assertFalse(self._run())

    def test_first_week_after_the_update(self):
        """ Nobody is archived before the module could notice who is active. """
        self.params.set_param(PARAM + 'tracking_since', False)
        self.assertTrue(self._run())
        self.assertTrue(self.params.get_param(PARAM + 'tracking_since'))
        self.assertTrue(self._run())
        self.params.set_param(PARAM + 'tracking_since', fields.Datetime.to_string(self.now - timedelta(days=8)))
        self.params.set_param('sessions.max_inactivity_seconds', str(30 * 24 * 3600))
        self.assertTrue(self._run(), "Sessions live 30 days here")

    def test_administrators_and_exempt_users_stay(self):
        self.params.set_param(PARAM + 'include_never_logged', 'True')
        sole = self._old_user('admin_test', 'base.group_system')
        exempt = self._old_user('exempt_test')
        exempt.dormancy_exempt = True
        admins = self.env['res.users'].search([('share', '=', False)]).filtered(
            lambda u: u.has_group('base.group_system'))
        for admin in admins - sole:
            self.env.cr.execute('UPDATE res_users SET create_date = %s WHERE id = %s',
                                (self.now - timedelta(days=200), admin.id))
            self._old_login(admin)
        self._forget()
        self.assertFalse(self._run())
        self.assertIn(sole, admins)
        self.assertTrue(all(admins.mapped('active')))
        self.assertTrue(exempt.active)

    def test_never_logged_in(self):
        old = self._old_user('old_never', logged_in=False)
        new = new_test_user(self.env, 'new_never', 'base.group_user')
        self._run()
        self.assertTrue(old.active, "Only archived when the option is on")
        self.params.set_param(PARAM + 'include_never_logged', 'True')
        self._run()
        self.assertFalse(old.active)
        self.assertTrue(new.active, "Created less than 90 days ago")

    def test_reactivated_user_gets_a_new_period(self):
        never = self._old_user('old_never', logged_in=False)
        self.params.set_param(PARAM + 'include_never_logged', 'True')
        self.assertFalse(self._run())
        self.assertFalse(never.active)
        (self.user + never).write({'active': True})
        self.assertFalse(self.user.deactivated_by_dormancy)
        self.assertTrue(self._run(), "Archived again before the user could log in")
        self.assertTrue(never.active)
        self.env.cr.execute('UPDATE res_users SET dormancy_reactivated_date = %s WHERE id = %s',
                            (self.now - timedelta(days=91), self.user.id))
        self._forget()
        self.assertFalse(self._run())

    def test_portal_user_becomes_internal(self):
        user = self._old_user('portal_test', 'base.group_portal')
        field = 'group_ids' if 'group_ids' in user._fields else 'groups_id'
        user.write({field: [(6, 0, [self.env.ref('base.group_user').id])]})
        self._run()
        self.assertTrue(user.active)
