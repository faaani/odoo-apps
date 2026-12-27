# -*- coding: utf-8 -*-
import os

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged

MB = 1024 * 1024


@tagged('post_install', '-at_install')
class TestStorageReport(TransactionCase):
    """Every report is filtered to files of 2.9 MB and more, so that only the
    files made by the test are counted."""

    def setUp(self):
        super(TestStorageReport, self).setUp()
        self.admin = self.env.ref('base.user_admin')
        self.main = self.env.ref('base.main_company')
        self.record = self.env.ref('base.EUR')
        # big files that are already there (web assets, for example) do not count
        self.env.cr.execute('UPDATE ir_attachment SET file_size = 0')

    def _file(self, name, content=None, **vals):
        vals = dict({'res_model': 'res.currency', 'res_id': self.record.id,
                     'company_id': self.main.id}, **vals)
        vals.update(name=name, raw=content or os.urandom(3 * MB),
                    mimetype='application/octet-stream')
        return self.env['ir.attachment'].create(vals)

    def _report(self, **vals):
        model = self.env['attachment.storage.report'].with_user(self.admin).with_context(
            allowed_company_ids=[self.main.id])
        report = model.create(dict({'min_size_mb': 2.9}, **vals))
        report.action_run_report()
        return report

    def _drill_down(self, line):
        action = line.action_view_attachments()
        return self.env['ir.attachment'].with_user(self.admin).with_context(
            allowed_company_ids=[self.main.id]).search(action['domain'])

    def test_totals_and_largest(self):
        small = self._file('small.bin')
        big = self._file('big.bin', os.urandom(4 * MB))
        report = self._report()
        self.assertEqual(report.total_count, 2)
        self.assertEqual(report.total_size_display, '7.00 MB')
        self.assertEqual(report.attachment_line_ids.mapped('attachment_id').ids, [big.id, small.id])
        line = report.model_line_ids
        self.assertEqual((line.res_model, line.attachment_count, line.percentage),
                         ('res.currency', 2, 100.0))

    def test_identical_files_use_the_disk_once(self):
        content = os.urandom(3 * MB)
        self._file('one.bin', content)
        self._file('two.bin', content)
        report = self._report()
        self.assertEqual(report.total_size_display, '6.00 MB')
        self.assertEqual(report.filestore_size_display, '3.00 MB')
        # deleting one of the two copies frees nothing
        report.attachment_line_ids[0].to_delete = True
        message = report.action_delete_selected()['params']['message']
        self.assertIn('0 B freed', message)
        report.attachment_line_ids.to_delete = True
        message = report.action_delete_selected()['params']['message']
        self.assertIn('3.00 MB freed', message)

    def test_open_shows_the_rows_that_were_counted(self):
        other = self.env['res.company'].create({'name': 'Other Storage Co'})
        self.admin.write({'company_ids': [(4, other.id)]})
        mine = self._file('upload.bin')
        field = self._file('logo.bin', res_model='res.partner', res_field='image_1920',
                           res_id=self.admin.partner_id.id)
        self._file('elsewhere.bin', company_id=other.id)
        report = self._report()
        self.assertEqual(report.total_count, 2)
        lines = dict((line.res_model, line) for line in report.model_line_ids)
        self.assertEqual(self._drill_down(lines['res.currency']), mine)
        self.assertEqual(self._drill_down(lines['res.partner']), field)
        self.assertEqual(set(self._drill_down(report.user_line_ids).ids), {mine.id, field.id})

    def test_delete_only_the_ticked_uploads(self):
        keep = self._file('keep.bin')
        drop = self._file('drop.bin')
        logo = self._file('logo.bin', res_model='res.partner', res_field='image_1920',
                          res_id=self.admin.partner_id.id)
        report = self._report()
        with self.assertRaises(UserError):
            report.action_delete_selected()
        lines = report.attachment_line_ids
        lines.filtered(lambda line: line.attachment_id == logo).to_delete = True
        with self.assertRaises(UserError):
            report.action_delete_selected()
        lines.filtered(lambda line: line.attachment_id == logo).to_delete = False
        lines.filtered(lambda line: line.attachment_id == drop).to_delete = True
        report.action_delete_selected()
        self.assertEqual((keep + drop + logo).exists(), keep + logo)

    def test_employee_is_refused(self):
        user = new_test_user(self.env, login='storage_employee', groups='base.group_user')
        model = self.env['attachment.storage.report'].with_user(user)
        with self.assertRaises(AccessError):
            model.action_open_report()
        with self.assertRaises(AccessError):
            model.create({})
