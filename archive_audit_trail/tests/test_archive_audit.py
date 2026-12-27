# -*- coding: utf-8 -*-
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestArchiveAudit(TransactionCase):

    def setUp(self):
        super(TestArchiveAudit, self).setUp()
        self.partner = self.env['res.partner'].create({'name': 'Audit Target'})

    def _notes(self, record):
        return self.env['mail.message'].search([
            ('model', '=', record._name), ('res_id', '=', record.id),
            ('body', 'ilike', 'archive')], order='id')

    def _user(self, email):
        Users = self.env['res.users'].with_context(no_reset_password=True)
        groups = 'group_ids' if 'group_ids' in Users._fields else 'groups_id'
        ids = [self.env.ref('base.group_user').id, self.env.ref('base.group_partner_manager').id]
        return Users.create({'name': 'Audit Clerk', 'login': 'audit_clerk', 'email': email,
                             groups: [(6, 0, ids)]})

    def test_archive_and_restore_are_logged_with_the_user(self):
        user = self._user('clerk@example.com')
        record = self.partner.with_user(user)
        record.write({'active': False})
        record.write({'active': True})
        notes = self._notes(self.partner)
        self.assertEqual(len(notes), 2)
        self.assertIn('Record archived.', notes[0].body)
        self.assertIn('Record restored from the archive.', notes[1].body)
        self.assertEqual(notes.mapped('author_id'), user.partner_id)

    def test_user_without_email_is_logged(self):
        user = self._user(False)
        self.partner.with_user(user).write({'active': False})
        self.assertEqual(self._notes(self.partner).author_id, user.partner_id)

    def test_only_real_changes_are_logged(self):
        other = self.env['res.partner'].create({'name': 'Already Archived'})
        other.write({'active': False})
        (self.partner + other).write({'active': False})
        self.partner.write({'name': 'Renamed'})
        self.assertEqual(len(self._notes(self.partner)), 1)
        self.assertEqual(len(self._notes(other)), 1)

    def test_pause_by_system_parameter(self):
        params = self.env['ir.config_parameter'].sudo()
        setter = getattr(params, 'set_str', None) or params.set_param
        setter('archive_audit_trail.enabled', 'False')
        self.partner.write({'active': False})
        self.assertFalse(self.partner.active)
        self.assertFalse(self._notes(self.partner))

    def test_custom_model_with_x_active_is_logged(self):
        # Odoo 20 puts the registry back by itself
        if hasattr(self.registry, 'reset_changes'):
            self.addCleanup(self.registry.reset_changes)
        self.env['ir.model'].create({
            'name': 'Audit Custom', 'model': 'x_audit_custom', 'is_mail_thread': True,
            'field_id': [(0, 0, {'name': 'x_active', 'ttype': 'boolean',
                                 'field_description': 'Active'})],
        })
        record = self.env['x_audit_custom'].create({'x_active': True})
        record.write({'x_active': False})
        self.assertEqual(len(self._notes(record)), 1)
