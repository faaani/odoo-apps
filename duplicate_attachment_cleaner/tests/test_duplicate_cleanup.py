# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDuplicateCleanup(TransactionCase):

    def setUp(self):
        super().setUp()
        self.record = self.env['res.partner'].create({'name': 'Dup Test A'})
        self.other = self.env['res.partner'].create({'name': 'Dup Test B'})

    def _file(self, content=b'identical bytes for the test', record=None, **vals):
        record = self.record if record is None else record
        values = {'name': 'quote.pdf', 'raw': content}
        if record:
            values.update(res_model=record._name, res_id=record.id)
        values.update(vals)
        return self.env['ir.attachment'].create(values)

    def _scan(self, scope='record'):
        scan = self.env['duplicate.attachment.scan'].create(
            {'scope': scope, 'group_limit': 1000})
        scan.action_scan()
        return scan

    def _clean(self, scan):
        scan.line_ids.write({'selected': False})
        mine = scan.line_ids.filtered(lambda line: line.file_name == 'quote.pdf')
        mine.write({'selected': True})
        return scan._perform_cleanup()

    def test_only_extra_copies_go(self):
        first, second, third = self._file(), self._file(), self._file()
        different = self._file(b'other bytes')
        scan = self._scan()
        self.assertTrue((first + second + third).exists() == first + second + third)
        line = scan.line_ids.filtered(lambda l: l.res_id == self.record.id)
        self.assertEqual((line.copy_count, line.removable_count), (3, 2))
        scan.line_ids.write({'selected': False})
        line.write({'selected': True})
        wizard = self.env['duplicate.attachment.clean'].create(
            {'scan_id': scan.id, 'confirm': True})
        self.assertEqual(wizard.delete_count, 2)
        wizard.action_confirm()
        self.assertEqual((first + second + third + different).exists(), first + different)

    def test_every_record_and_company_keeps_its_copy(self):
        company = self.env['res.company'].create({'name': 'Dup Test Company'})
        kept = self._file() + self._file(record=self.other)
        kept += self._file(company_id=company.id)
        kept += self._file(name='another name.pdf')
        extra = self._file(record=self.other)
        self._clean(self._scan('global'))
        self.assertEqual((kept + extra).exists(), kept)

    def test_unlinked_and_shared_copies_stay(self):
        loose = self._file(record=False) + self._file(record=False)
        plain = self._file()
        shared = self._file(public=True) + self._file(access_token='abc')
        self._clean(self._scan())
        # the shared copies stay and are the record's copy; the plain one goes
        self.assertEqual((loose + plain + shared).exists(), loose + shared)

    def test_copies_used_by_fields_and_text_stay(self):
        first = self._file()
        linked = self._file()      # a real relation
        image = self._file()       # /web/image/<id> in a page
        download = self._file()    # /web/content?...id=<id>
        extra = self._file()
        self.env.cr.execute(
            'CREATE TABLE dup_test_link (file_id int REFERENCES ir_attachment(id))')
        self.env.cr.execute('INSERT INTO dup_test_link VALUES (%s)', [linked.id])
        self.env['ir.ui.view'].create({
            'name': 'dup test page', 'type': 'qweb',
            'arch': '<div><img src="/web/image/%s-abc/quote.png"/>'
                    '<a href="/web/content?download=true&amp;id=%s">get</a></div>'
                    % (image.id, download.id)})
        self._clean(self._scan())
        everything = first + linked + image + download + extra
        # the linked and written copies stay, and serve as the record's copy
        self.assertEqual(everything.exists(), linked + image + download)

    def test_content_is_compared_not_only_checksum(self):
        first = self._file()
        liar = self._file(b'something else entirely')
        self.env['ir.attachment'].flush_model() if hasattr(
            self.env['ir.attachment'], 'flush_model') else self.env['ir.attachment'].flush()
        self.env.cr.execute('UPDATE ir_attachment SET checksum = %s WHERE id = %s',
                            [first.checksum, liar.id])
        if hasattr(self.env, 'invalidate_all'):
            self.env.invalidate_all()
        else:
            self.env.cache.invalidate()
        message = self._clean(self._scan())
        self.assertEqual((first + liar).exists(), first + liar)
        self.assertIn('could not be confirmed', message)

    def test_employee_cannot_use_it(self):
        employee = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'Dup Employee', 'login': 'dup.employee'})
        first, second = self._file(), self._file()
        scan = self._scan()
        with self.assertRaises(AccessError):
            self.env['duplicate.attachment.scan'].with_user(employee).create({})
        with self.assertRaises(AccessError):
            scan.with_user(employee)._perform_cleanup()
        self.assertEqual((first + second).exists(), first + second)

    def test_refused_deletion_keeps_the_files(self):
        first, second = self._file(), self._file()
        admin = self.env.ref('base.user_admin')
        model = type(self.env['ir.attachment'])
        original = model.unlink

        def unlink(records):
            # stands for a record rule: only superuser code would get past it
            if not records.env.su:
                raise AccessError('not allowed')
            return original(records)

        scan = self._scan().with_user(admin)
        with patch.object(model, 'unlink', unlink):
            message = self._clean(scan)
        self.assertEqual((first + second).exists(), first + second)
        self.assertIn('did not allow', message)
