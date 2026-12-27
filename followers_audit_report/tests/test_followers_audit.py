# -*- coding: utf-8 -*-
# Part of followers_audit_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from unittest.mock import patch

from odoo import release
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged

from ..models import followers_audit


@tagged('post_install', '-at_install')
class TestFollowersAudit(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super(TestFollowersAudit, cls).setUpClass()
        cls.env = cls.env(context=dict(
            cls.env.context, mail_create_nosubscribe=True, tracking_disable=True))
        cls._set_limit(cls.env, '0')
        other = cls.env['res.company'].create({'name': 'Audit Other Company'})
        groups = 'group_ids' if release.version_info[0] >= 19 else 'groups_id'
        users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.admin = users.create({
            'name': 'Audit Admin', 'login': 'audit_admin',
            groups: [(6, 0, [cls.env.ref('base.group_user').id,
                             cls.env.ref('base.group_system').id])]})
        cls.employee = users.create({
            'name': 'Audit Employee', 'login': 'audit_employee',
            groups: [(6, 0, [cls.env.ref('base.group_user').id])]})
        partners = cls.env['res.partner']
        cls.visible = partners.create({'name': 'Visible Record'})
        cls.archived = partners.create({'name': 'Archived Record', 'active': False})
        cls.secret = partners.create({'name': 'Secret Record', 'company_id': other.id})
        cls.anna = partners.create({'name': 'Anna Follower'})
        cls.bilal = partners.create({'name': 'Bilal Follower'})
        cls.hidden_person = partners.create(
            {'name': 'Secret Follower', 'company_id': other.id})
        for record, follower in (
                (cls.visible, cls.anna), (cls.archived, cls.anna),
                (cls.secret, cls.anna), (cls.secret, cls.bilal),
                (cls.visible, cls.hidden_person)):
            cls._follow(record.id, follower)

    @staticmethod
    def _set_limit(env, value):
        params = env['ir.config_parameter']
        setter = params.set_str if release.version_info[0] >= 20 else params.set_param
        setter('followers_audit_report.line_limit', value)

    @classmethod
    def _follow(cls, res_id, follower, res_model='res.partner'):
        cls.env['mail.followers'].sudo().create(
            {'res_model': res_model, 'res_id': res_id, 'partner_id': follower.id})

    def _lines(self, kind):
        model = self.env['followers.audit.%s' % kind].with_user(self.admin)
        lines, _kept, _truncated = model._fa_build()
        return lines

    def _person(self, partner):
        return self._lines('partner').filtered(
            lambda line: line.res_model == 'res.partner' and line.partner_id == partner)

    def _record(self, record):
        return self._lines('record').filtered(
            lambda line: line.res_model == 'res.partner' and line.res_id == record.id)

    def _grouped(self, lines, field):
        domain = [('id', 'in', lines.ids)]
        if release.version_info[0] >= 17:
            return [row[0] for row in lines._read_group(domain, [field], ['__count'])]
        return [group[field] for group in lines.read_group(
            domain, [field], [field], lazy=False)]

    def test_both_reports_open_and_count(self):
        for model, method in (('partner', 'action_open_followers_by_person'),
                              ('record', 'action_open_records_by_followers')):
            action = getattr(
                self.env['followers.audit.%s' % model].with_user(self.admin), method)()
            self.assertTrue(action['domain'][0][2])
        line = self._person(self.anna)
        self.assertEqual((line.follow_count, line.partner_total), (2, 2))
        self.assertEqual(line.follower_type, 'contact')
        self.assertEqual(self._record(self.visible).follower_count, 2)
        self.assertEqual(self._record(self.visible).record_label, 'Visible Record')

    def test_unreadable_record_is_nowhere(self):
        """Not listed, searched, grouped, counted or exported."""
        with self.assertRaises(AccessError):
            self.secret.with_user(self.admin).read(['name'])
        records = self._lines('record')
        self.assertFalse(self._record(self.secret))
        self.assertFalse(records.search([
            ('id', 'in', records.ids), '|', ('record_label', 'ilike', 'Secret Record'),
            '&', ('res_model', '=', 'res.partner'), ('res_id', '=', self.secret.id)]))
        self.assertNotIn('Secret Record', self._grouped(records, 'record_label'))
        exported = records.export_data(['record_label', 'res_id'])['datas']
        self.assertNotIn('Secret Record', [row[0] for row in exported])
        # Bilal follows nothing but the hidden record
        people = self._lines('partner')
        self.assertNotIn(self.bilal, people.mapped('partner_id'))
        self.assertNotIn('Bilal Follower', self._grouped(people, 'partner_name'))
        exported = people.export_data(['partner_name', 'follow_count'])['datas']
        self.assertNotIn('Bilal Follower', [row[0] for row in exported])

    def test_unreadable_contact_is_not_named(self):
        people = self._lines('partner')
        self.assertNotIn('Secret Follower', people.mapped('partner_name'))
        self.assertNotIn(self.hidden_person.id, people.mapped('partner_id').ids)
        self.assertFalse(people.search(
            [('id', 'in', people.ids), ('partner_name', 'ilike', 'Secret Follower')]))
        exported = people.export_data(['partner_name'])['datas']
        self.assertNotIn(['Secret Follower'], exported)

    def test_model_without_read_access_is_left_out(self):
        with patch.object(followers_audit, '_may_read_model',
                          lambda model: model._name != 'res.partner'):
            self.assertFalse(self._record(self.visible))
            self.assertFalse(self._person(self.anna))

    def test_every_batch_is_checked(self):
        with patch.object(followers_audit, 'BATCH_SIZE', 1):
            self.assertFalse(self._record(self.secret))
            self.assertEqual(self._person(self.anna).follow_count, 2)

    def test_drill_down_lists_archived_but_not_hidden_records(self):
        action = self._person(self.anna).action_open_followed_records()
        ids = action['domain'][0][2]
        self.assertEqual(sorted(ids), sorted([self.visible.id, self.archived.id]))
        listed = self.env['res.partner'].with_user(self.admin).with_context(
            **action['context']).search(action['domain'])
        self.assertEqual(len(listed), 2)

    def test_deleted_record_is_reported(self):
        gone = self.env['res.partner'].create({'name': 'Gone'})
        gone_id = gone.id
        gone.unlink()
        self._follow(gone_id, self.anna)
        line = self._lines('record').filtered(
            lambda l: l.res_model == 'res.partner' and l.res_id == gone_id)
        self.assertEqual(line.follower_count, 1)
        self.assertFalse(line.record_available)

    def test_employee_gets_nothing(self):
        for name, method in (('partner', 'action_open_followers_by_person'),
                             ('record', 'action_open_records_by_followers')):
            model = self.env['followers.audit.%s' % name].with_user(self.employee)
            with self.assertRaises(AccessError):
                getattr(model, method)()
            lines = self._lines(name)
            with self.assertRaises(AccessError):
                model.browse(lines.ids[:1]).read(['res_model'])
            with self.assertRaises(AccessError):
                model.search([])
