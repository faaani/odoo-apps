# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged
try:
    from odoo.tests import Form
except ImportError:
    from odoo.tests.common import Form

PREFIX = 'Stale Test '


@tagged('post_install', '-at_install')
class TestStaleRecords(TransactionCase):

    def setUp(self):
        super(TestStaleRecords, self).setUp()
        self.company = self.env['res.company'].create({'name': 'Other Company'})
        # Ordinary employees cannot read the list of models. These two get that
        # one right, so that they can run a report under ordinary record rules.
        self.plain = self._user('stale_plain')
        readers = self.env['res.groups'].create({'name': 'Stale Test Readers'})
        access = {'name': 'stale test', 'group_id': readers.id,
                  'model_id': self.env['ir.model']._get('ir.model').id}
        if 'ir.access' in self.env:
            self.env['ir.access'].create(dict(access, operation='r'))
        else:
            self.env['ir.model.access'].create(dict(access, perm_read=True))
        self.employee = self._user('stale_employee', readers)
        self.other = self._user('stale_other', readers)
        self.old = self._partner('old', 400)
        self.middle = self._partner('middle', 100)
        self.fresh = self._partner('fresh', 0)
        self.archived = self._partner('archived', 500, active=False)
        # Belongs to a company the employee has no access to.
        self.hidden = self._partner('hidden', 600, company_id=self.company.id)

    def _user(self, login, extra_group=None):
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        group_ids = [self.env.ref('base.group_user').id]
        if extra_group:
            group_ids.append(extra_group.id)
        main = self.env.ref('base.main_company')
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, groups: [(6, 0, group_ids)],
            'company_id': main.id, 'company_ids': [(6, 0, [main.id])],
        })

    def _flush(self):
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
        else:
            self.env['base'].flush()

    def _partner(self, name, days, **values):
        partner = self.env['res.partner'].create(dict(values, name=PREFIX + name))
        self._flush()
        self.env.cr.execute(
            'UPDATE res_partner SET write_date = %s WHERE id = %s',
            (fields.Datetime.now() - timedelta(days=days, hours=1), partner.id))
        if hasattr(self.env, 'invalidate_all'):
            self.env.invalidate_all()
        else:
            self.env.cache.invalidate()
        return partner

    def _report(self, user=None, model='res.partner', **values):
        values.setdefault('extra_domain', '[("name", "=like", "%s%%")]' % PREFIX)
        values['model_id'] = self.env['ir.model']._get(model).id
        wizards = self.env['stale.records.wizard']
        if user:
            wizards = wizards.with_user(user)
        return wizards.create(values)

    def test_counts_and_oldest_first(self):
        report = self._report(self.employee, age_days=90)
        report.action_analyze()
        self.assertEqual(
            (report.scope_count, report.stale_count, report.count_30,
             report.count_90, report.count_180, report.count_365),
            (3, 2, 2, 2, 1, 1))
        self.assertEqual(report.line_ids.mapped('res_id'),
                         [self.old.id, self.middle.id])
        self.assertEqual(report.line_ids.mapped('days_since_update'), [400, 100])
        self.assertFalse(report.truncated)

    def test_archived_and_capped_list(self):
        report = self._report(include_archived=True, sample_limit=1)
        report.action_analyze()
        self.assertEqual((report.stale_count, report.listed_count), (4, 1))
        self.assertTrue(report.truncated)
        self.assertEqual(report.line_ids.res_id, self.hidden.id)
        action = report.action_open_records()
        found = self.env['res.partner'].with_context(
            **action['context']).search_count(action['domain'])
        self.assertEqual(found, 4)

    def test_hidden_records_are_never_shown(self):
        partners = self.env['res.partner'].with_user(self.employee)
        self.assertFalse(partners.search([('id', '=', self.hidden.id)]))
        report = self._report(self.employee, include_archived=True)
        report.action_analyze()
        self.assertEqual(report.scope_count, 4)
        self.assertNotIn(self.hidden.id, report.line_ids.mapped('res_id'))
        self.assertNotIn('hidden', str(report.line_ids.mapped('record_name')))
        action = report.action_open_records()
        opened = partners.with_context(**action['context']).search(action['domain'])
        self.assertNotIn(self.hidden.id, opened.ids)
        # A line pointed at a hidden record answers like one for a deleted one.
        line = report.line_ids[0]
        line.res_id = self.hidden.id
        with self.assertRaises(UserError):
            line.action_open_record()

    def test_ordinary_employee_gets_nothing(self):
        report = self._report(self.plain)
        with self.assertRaises(AccessError):
            report.action_analyze()
        self.assertFalse(report.sudo().line_ids)

    def test_model_without_read_access_is_refused(self):
        report = self._report(self.employee, model='ir.config_parameter',
                              extra_domain=False)
        with self.assertRaises(AccessError):
            report.action_analyze()
        self.assertFalse(report.line_ids)
        with self.assertRaises(AccessError):
            report.action_open_records()

    def test_reports_are_private(self):
        report = self._report(self.employee)
        report.action_analyze()
        for user in (self.other, self.env.ref('base.user_admin')):
            lines = self.env['stale.records.line'].with_user(user)
            self.assertFalse(lines.search([('wizard_id', '=', report.id)]))
            with self.assertRaises(AccessError):
                lines.browse(report.line_ids[0].id).read(['record_name'])
            with self.assertRaises(AccessError):
                report.with_user(user).read(['stale_count'])

    def test_open_one_record_has_a_title(self):
        report = self._report(self.employee)
        report.action_analyze()
        action = report.line_ids[0].action_open_record()
        self.assertEqual(action['res_id'], self.old.id)
        self.assertEqual(action['name'], self.old.display_name)
        self.old.unlink()
        with self.assertRaises(UserError):
            report.line_ids[0].action_open_record()

    def test_criteria_are_locked_on_a_result(self):
        report = self._report()
        report.action_analyze()
        form = Form(report, view='record_last_update_report.view_stale_records_wizard_form')
        with self.assertRaises(AssertionError):
            form.age_days = 400

    def test_bad_filter_and_wizard_model_are_refused(self):
        with self.assertRaises(UserError):
            self._report(extra_domain='[("no_such_field", "=", 1)]').action_analyze()
        with self.assertRaises(UserError):
            self._report(model='base.language.install', extra_domain=False).action_analyze()
