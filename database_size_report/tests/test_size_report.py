# -*- coding: utf-8 -*-
# Part of database_size_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestSizeReport(TransactionCase):

    def _report(self, limit=2000):
        report = self.env['database.size.report'].create({'line_limit': limit})
        report._compute_report()
        return report

    def test_totals_cover_every_table(self):
        short, full = self._report(3), self._report()
        self.assertEqual(len(short.line_ids), 3)
        self.assertTrue(short.is_truncated)
        self.assertEqual(short.table_count, full.table_count)
        self.assertAlmostEqual(sum(full.line_ids.mapped('total_bytes')), short.total_bytes,
                               delta=short.total_bytes * 0.02)
        sizes = short.line_ids.mapped('total_bytes')
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        partner = full.line_ids.filtered(lambda l: l.table_name == 'res_partner' and l.model_name)
        self.assertEqual(partner.model_name, 'res.partner')

    def test_shared_table_shows_the_base_model(self):
        # ir.actions.act_window_close shares ir_actions with ir.actions.actions
        model_name = self.env['database.size.report']._model_by_table()['ir_actions'][0]
        self.assertEqual(model_name, 'ir.actions.actions')

    def test_table_of_another_schema_is_not_an_odoo_model(self):
        self.env.cr.execute('CREATE SCHEMA size_report_test')
        self.env.cr.execute('CREATE TABLE size_report_test.res_partner (id int)')
        lines = self._report().line_ids
        copy = lines.filtered(lambda l: l.schema_name == 'size_report_test')
        self.assertEqual(copy.table_name, 'res_partner')
        self.assertFalse(copy.model_name)

    def test_size_columns_sort_by_size(self):
        # a column of texts such as "9.00 KB" and "1.50 MB" sorts alphabetically
        view = self.env.ref('database_size_report.database_size_report_view_form')
        line_view = self.env.ref('database_size_report.database_size_report_line_view_tree')
        Line = self.env['database.size.report.line']
        for arch, path in ((view.arch, "//field[@name='line_ids']/*/field"), (line_view.arch, "/*/field")):
            columns = [node.get('name') for node in etree.fromstring(arch).xpath(path)]
            self.assertTrue({'table_mb', 'index_mb', 'total_mb'} <= set(columns))
            for name in columns:
                if 'size' in name or name.endswith('_mb'):
                    self.assertEqual(Line._fields[name].type, 'float', name)
        line = self._report(1).line_ids
        self.assertAlmostEqual(line.table_mb + line.index_mb, line.total_mb, delta=0.05)

    def test_administrators_only(self):
        user = new_test_user(self.env, 'size_report_employee', 'base.group_user')
        Report = self.env['database.size.report']
        with self.assertRaises(AccessError):
            Report.with_user(user).action_open_report()
        with self.assertRaises(AccessError):
            Report.with_user(user).create({})
