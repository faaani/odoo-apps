# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.translation_missing_report.models import translation_missing_report as tmr

LANG = 'fr_FR'
REF = 'res.partner.category,name'


@tagged('post_install', '-at_install')
class TestTranslationMissingReport(TransactionCase):

    def setUp(self):
        super(TestTranslationMissingReport, self).setUp()
        self.env['res.lang']._activate_lang(LANG)
        self.lang = self.env['res.lang'].search([('code', '=', LANG)])
        self.admin = self.env.ref('base.user_admin')

    def _category(self, name, translation=None, module='tmr_test'):
        record = self.env['res.partner.category'].with_context(lang='en_US').create({'name': name})
        if translation:
            record.with_context(lang=LANG).write({'name': translation})
        self._xmlid(record, module)
        return record

    def _xmlid(self, record, module):
        self.env['ir.model.data'].create({
            'module': module, 'name': 'x%s_%s' % (record._table, record.id),
            'model': record._name, 'res_id': record.id})

    def _report(self, scope='data', **values):
        values.update(lang_id=self.lang.id, scope=scope, term_limit=20000)
        report = self.env['translation.missing.report'].with_user(self.admin).create(values)
        with patch.object(tmr._logger, 'warning') as warning:
            report.action_generate()
        self.assertFalse(warning.called, 'a column was skipped: %s' % warning.call_args_list)
        return report

    def _lines(self, report, records):
        return report.line_ids.filtered(
            lambda l: l.source_ref == REF and l.res_id in records.ids)

    def _summary(self, report, module, kind):
        return report.summary_ids.filtered(
            lambda s: s.module == module and s.kind == kind)

    def test_missing_found_and_translated_not_reported(self):
        missing = self._category('TMR Missing')
        done = self._category('TMR Present', u'TMR Présent')
        lines = self._lines(self._report(), missing + done)
        self.assertEqual(lines.mapped('res_id'), missing.ids)
        self.assertEqual((lines.reason, lines.module, lines.source_term),
                         ('missing', 'tmr_test', 'TMR Missing'))

    def test_identical_text(self):
        same = self._category('TMR Taxi', 'TMR Taxi', module='tmr_same')
        report = self._report()
        self.assertFalse(self._lines(report, same))
        # not listed, but still counted in "Same As Source"
        row = self._summary(report, 'tmr_same', 'data')
        self.assertEqual((row.identical_count, row.missing_count, row.reported_count), (1, 0, 0))
        report = self._report(include_identical=True)
        self.assertEqual(self._lines(report, same).reason, 'identical')
        self.assertEqual(self._summary(report, 'tmr_same', 'data').reported_count, 1)

    def test_action_name_counted_once_in_its_module(self):
        action = self.env['ir.actions.act_window'].with_context(lang='en_US').create(
            {'name': 'TMR Action', 'res_model': 'res.partner'})
        self._xmlid(action, 'tmr_test')
        report = self._report(scope='ui')
        row = self._summary(report, 'tmr_test', 'action')
        self.assertEqual((row.scanned_count, row.missing_count), (1, 1))
        lines = report.line_ids.filtered(
            lambda l: l.kind == 'action' and l.source_term == 'TMR Action')
        self.assertEqual(lines.mapped('module'), ['tmr_test'])

    def test_withheld_records_are_not_called_truncated(self):
        secret = self._category('TMR Secret')
        Report = type(self.env['translation.missing.report'])
        readable = Report._tmr_readable

        def hide(model, records):
            result = readable(model, records)
            return result - secret if records._name == secret._name else result

        with patch.object(Report, '_tmr_readable', hide):
            report = self._report()
        self.assertFalse(self._lines(report, secret))
        self.assertFalse(report.truncated)
        self.assertNotIn('raise the limit', report.result_note)
        self.assertNotIn('All of them are listed', report.result_note)
        self.assertIn('counted but not listed', report.result_note)

    def _fingerprint(self):
        tables = {t['table'] for t in self.env['translation.missing.report']._tmr_targets('all')}
        tables.add('ir_model_data')
        if 'ir.translation' in self.env:
            tables.add('ir_translation')
        result = {}
        for table in sorted(tables):
            self.env.cr.execute(
                'SELECT md5(string_agg(t::text, \',\' ORDER BY id)) FROM ONLY "%s" t' % table)
            result[table] = self.env.cr.fetchone()[0]
        return result

    def test_report_changes_nothing(self):
        self._category('TMR Missing')
        self._category('TMR Taxi', 'TMR Taxi')
        self.env['translation.missing.report']._tmr_flush()
        before = self._fingerprint()
        report = self._report(scope='all', include_identical=True)
        report.action_open_terms()
        report._tmr_flush()
        self.assertEqual(self._fingerprint(), before)

    def test_refusals(self):
        Report = self.env['translation.missing.report']
        english = self.env['res.lang'].search([('code', '=', 'en_US')])
        with self.assertRaises(UserError):
            Report.create({'lang_id': english.id}).action_generate()
        off = self.env['res.lang'].with_context(active_test=False).search(
            [('active', '=', False)], limit=1)
        with self.assertRaises(UserError):
            Report.create({'lang_id': off.id}).action_generate()
        employee = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'TMR Employee', 'login': 'tmr_employee'})
        with self.assertRaises(AccessError):
            Report.with_user(employee).create({'lang_id': self.lang.id})
