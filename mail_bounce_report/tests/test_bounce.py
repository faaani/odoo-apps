# -*- coding: utf-8 -*-
# Part of mail_bounce_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from datetime import datetime

from odoo import release
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

VERSION = release.version_info[0]


@tagged('post_install', '-at_install')
class TestBounceReport(TransactionCase):

    def setUp(self):
        super(TestBounceReport, self).setUp()
        self.env = self.env(context=dict(self.env.context, tracking_disable=True))
        self.Report = self.env['mail.bounce.report']
        self.admin = self._user('bounce_admin', 'base.group_system')
        self.employee = self._user('bounce_employee', 'base.group_user')

    def _user(self, login, group):
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        ids = [self.env.ref('base.group_user').id, self.env.ref(group).id]
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'email': login + '@test.example',
            groups: [(6, 0, ids)],
        })

    def _partner(self, name, bounce, **vals):
        vals.update(name=name, email='%s@bounce.example' % name.lower())
        partner = self.env['res.partner'].create(vals)
        partner.message_bounce = bounce
        return partner

    def _message(self, partner, day, status):
        message = self.env['mail.message'].create({
            'message_type': 'email', 'body': 'secret', 'date': datetime(2026, 3, day, 12, 0),
        })
        self.env['mail.notification'].create({
            'mail_message_id': message.id, 'res_partner_id': partner.id,
            'notification_type': 'email', 'notification_status': status,
        })

    def _sync(self):
        if VERSION >= 16:
            self.env.flush_all()
            self.env.invalidate_all()
        else:
            self.env['base'].flush()
            self.env.cache.invalidate()

    def _lines(self, partners, user=None):
        self._sync()
        report = self.Report.with_user(user or self.admin)
        return {line.partner_id.id: line for line in report.search([('partner_id', 'in', partners.ids)])}

    def _threshold(self, value):
        self.env['res.config.settings'].create({'mail_bounce_report_threshold': value}).execute()

    def test_numbers_match_the_records(self):
        heavy = self._partner('Heavy', 12)
        light = self._partner('Light', 2)
        clean = self._partner('Clean', 0)
        listed = self._partner('Listed', 0)
        gone = self._partner('Gone', 1, active=False)
        self._message(heavy, 3, 'bounce')
        self._message(heavy, 9, 'bounce')
        self._message(heavy, 20, 'sent')
        self._message(clean, 5, 'bounce')
        self.env['mail.blacklist']._add(listed.email)
        lines = self._lines(heavy | light | clean | listed | gone)
        self.assertEqual(set(lines), {heavy.id, light.id, listed.id, gone.id})
        self.assertEqual(lines[heavy.id].bounce_count, 12)
        self.assertEqual(lines[heavy.id].bounced_message_count, 2)
        self.assertEqual(lines[heavy.id].last_bounce_message_date, datetime(2026, 3, 9, 12, 0))
        self.assertTrue(lines[heavy.id].above_threshold)
        self.assertFalse(lines[heavy.id].blacklisted)
        self.assertEqual(lines[light.id].bounced_message_count, 0)
        self.assertFalse(lines[light.id].last_bounce_message_date)
        self.assertTrue(lines[listed.id].blacklisted)
        self.assertEqual(lines[listed.id].bounce_count, 0)
        self.assertFalse(lines[gone.id].partner_active)

    def test_bounce_counted_by_odoo_is_shown(self):
        partner = self._partner('Real', 0)
        for dummy in range(3):
            partner._message_receive_bounce(partner.email, partner)
        self.assertEqual(self._lines(partner)[partner.id].bounce_count, 3)
        partner._message_reset_bounce(partner.email)
        self.assertFalse(self._lines(partner))

    def test_threshold_is_inclusive_and_configurable(self):
        partner = self._partner('Edge', 4)
        for value, flagged in ((5, False), (4, True), (0, True)):
            self._threshold(value)
            line = self._lines(partner)[partner.id]
            self.assertEqual((line.bounce_threshold, line.above_threshold), (value, flagged))
        set_param = 'set_str' if VERSION >= 20 else 'set_param'
        getattr(self.env['ir.config_parameter'], set_param)(
            'mail_bounce_report.bounce_threshold', '99999999999')
        self.assertEqual(self._lines(partner)[partner.id].bounce_threshold, 10)

    def test_only_administrators_read_and_nobody_writes(self):
        partner = self._partner('Private', 3)
        line = self._lines(partner)[partner.id]
        with self.assertRaises(AccessError):
            self.Report.with_user(self.employee).search([])
        with self.assertRaises(AccessError):
            line.with_user(self.employee).read(['email'])
        with self.assertRaises(AccessError):
            line.write({'bounce_count': 0})

    def test_other_company_portal_contact_is_hidden(self):
        other = self.env['res.company'].create({'name': 'Other Bounce Co'})
        foreign = self._partner('Foreign', 3, company_id=other.id)
        own = self._partner('Own', 3, company_id=self.env.company.id)
        self.assertEqual(set(self._lines(foreign | own)), {own.id})

    def test_contact_rules_apply_to_the_report(self):
        """A record rule added on contacts must hide the line here too."""
        hidden = self._partner('Hidden', 3)
        shown = self._partner('Shown', 3)
        archived = self._partner('Oldone', 3, active=False)
        line_id = self._lines(hidden)[hidden.id].id
        vals = {'name': 'test: hide one contact', 'model_id': self.env.ref('base.model_res_partner').id}
        domain = "[('name', '!=', 'Hidden')]"
        if 'ir.rule' in self.env:
            self.env['ir.rule'].create(dict(vals, domain_force=domain))
        else:
            self.env['ir.access'].create(dict(vals, domain=domain, operation='r'))
        self.assertEqual(set(self._lines(hidden | shown | archived)), {shown.id, archived.id})
        report = self.Report.with_user(self.admin)
        both = [('partner_id', 'in', (hidden | shown).ids)]
        self.assertEqual(report.search_count(both), 1)
        if VERSION >= 17:
            self.assertEqual(report._read_group(both, [], ['__count']), [(1,)])
        else:
            self.assertEqual(report.read_group(both, ['partner_id'], [])[0]['__count'], 1)
        with self.assertRaises(AccessError):
            report.browse(line_id).read(['email', 'partner_name'])
