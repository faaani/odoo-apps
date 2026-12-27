# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

ACTION = 'mass_schedule_activity.action_mass_activity_wizard'


@tagged('post_install', '-at_install')
class TestMassSchedule(TransactionCase):

    def setUp(self):
        super(TestMassSchedule, self).setUp()
        self.env = self.env(context=dict(self.env.context, tracking_disable=True, no_reset_password=True))
        self.todo = self.env.ref('mail.mail_activity_data_todo')
        self.partners = self.env['res.partner'].create(
            [{'name': 'Mass Contact %s' % i} for i in range(5)])
        self.bob = self._user('mass_bob', 'base.group_user')

    def _user(self, login, *groups):
        user = self.env['res.users'].create({'name': login, 'login': login, 'email': login + '@example.com'})
        field = 'group_ids' if 'group_ids' in user._fields else 'groups_id'
        user.write({field: [(6, 0, [self.env.ref(g).id for g in groups])]})
        return user

    def _schedule(self, records, assignee, user=None, ids=None):
        Wizard = self.env['mass.activity.wizard']
        if user:
            Wizard = Wizard.with_user(user)
        Wizard = Wizard.with_context(active_model=records._name, active_ids=ids or records.ids)
        return Wizard.create({
            'activity_type_id': self.todo.id, 'user_id': assignee.id, 'summary': 'Call',
        }).action_schedule()['params']

    def _activities(self, records):
        return self.env['mail.activity'].search(
            [('res_model', '=', records._name), ('res_id', 'in', records.ids), ('summary', '=', 'Call')])

    def _rule(self, record, group, perms):
        """Hide/protect ``record`` from the members of ``group``."""
        Model = self.env['ir.model']._get('res.partner')
        domain = "[('id', '!=', %s)]" % record.id
        if 'ir.access' in self.env:  # 20.0: a restriction is an ir.access without group
            user_domain = "[('id', '!=', %s)] if user.has_group('%s') else [(1, '=', 1)]" % (record.id, group)
            self.env['ir.access'].create({
                'name': 'mass test', 'model_id': Model.id, 'domain': user_domain, 'operation': perms})
        else:
            self.env['ir.rule'].create({
                'name': 'mass test', 'model_id': Model.id, 'domain_force': domain,
                'groups': [(4, self.env.ref(group).id)],
                'perm_read': 'r' in perms, 'perm_write': 'w' in perms,
                'perm_create': False, 'perm_unlink': False})

    def test_one_activity_per_record(self):
        params = self._schedule(self.partners, self.bob)
        self.assertEqual(params['type'], 'success')
        activities = self._activities(self.partners)
        self.assertEqual(sorted(activities.mapped('res_id')), sorted(self.partners.ids))
        self.assertEqual(activities.mapped('user_id'), self.bob)

    def test_refused_record_does_not_stop_the_others(self):
        clerk = self._user('mass_clerk', 'base.group_user', 'base.group_partner_manager')
        locked = self.partners[2]
        # 20.0 lets whoever reads a contact post on it, so hide it there
        perms = 'r' if 'ir.access' in self.env else 'w'
        self._rule(locked, 'base.group_partner_manager', perms)
        params = self._schedule(self.partners, self.bob, user=clerk)
        self.assertEqual(params['type'], 'warning')
        self.assertIn('4 activity(ies)', params['message'])
        self.assertIn('not allowed', params['message'])
        self.assertEqual(sorted(self._activities(self.partners).mapped('res_id')),
                         sorted((self.partners - locked).ids))

    def test_assignee_without_access(self):
        limited = self._user('mass_limited', 'base.group_user', 'base.group_partner_manager')
        hidden = self.partners[1]
        self._rule(hidden, 'base.group_partner_manager', 'r')
        params = self._schedule(self.partners, limited)
        self.assertIn('mass_limited has no access to Mass Contact 1.', params['message'])
        self.assertEqual(sorted(self._activities(self.partners).mapped('res_id')),
                         sorted((self.partners - hidden).ids))
        with self.assertRaisesRegex(UserError, 'No activity was scheduled'):
            self._schedule(hidden, limited)

    def test_deleted_records_are_reported(self):
        ids = self.partners.ids
        self.partners[0].unlink()
        rest = self.partners[1:]
        params = self._schedule(rest, self.bob, ids=ids)
        self.assertIn('1 selected record(s) no longer exist.', params['message'])
        self.assertEqual(len(self._activities(rest)), 4)

    def test_portal_user_cannot_be_assigned(self):
        portal = self._user('mass_portal', 'base.group_portal')
        with self.assertRaisesRegex(UserError, 'internal users'):
            self._schedule(self.partners, portal)
        self.assertFalse(self._activities(self.partners))

    def test_documented_binding_to_another_action(self):
        server = self.env['ir.actions.server'].create({
            'name': 'Schedule Activity', 'model_id': self.env['ir.model']._get('res.partner').id,
            'state': 'code',
            'code': "action = env['ir.actions.actions']._for_xml_id('%s')" % ACTION})
        action = server.with_context(
            active_model='res.partner', active_ids=self.partners.ids,
            active_id=self.partners[0].id).run()
        self.assertEqual(action['res_model'], 'mass.activity.wizard')
