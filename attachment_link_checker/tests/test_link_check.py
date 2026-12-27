# -*- coding: utf-8 -*-
import os
import shutil
import uuid
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged
from odoo.tools.binary import BinaryBytes


REMOTE = BinaryBytes(b'still here')


@tagged('post_install', '-at_install')
class TestAttachmentLinkCheck(TransactionCase):

    def setUp(self):
        super().setUp()
        self.admin = self.env.ref('base.user_admin')
        self.Check = self.env['attachment.link.check'].with_user(self.admin)

    def _file(self, **vals):
        """An attachment with its own file in the filestore."""
        vals.setdefault('name', 'file.txt')
        vals['raw'] = uuid.uuid4().hex.encode()
        attachment = self.env['ir.attachment'].create(vals)
        return attachment, attachment._full_path(attachment.store_fname)

    def _scan(self, **vals):
        check = self.Check.create(vals)
        check._run_check()
        return check

    def _line(self, check, attachment):
        return check.line_ids.filtered(lambda line: line.attachment_id.id == attachment.id)

    def test_finds_broken_files_and_deletes_nothing(self):
        good, _path = self._file()
        gone, gone_path = self._file()
        short, short_path = self._file()
        swapped, swapped_path = self._file()
        os.remove(gone_path)
        os.remove(short_path)
        with open(short_path, 'wb') as handle:
            handle.write(b'x')
        os.remove(swapped_path)
        with open(swapped_path, 'wb') as handle:
            handle.write(b'y' * 32)
        check = self._scan(check_checksum=True, batch_size=2)
        self.assertFalse(self._line(check, good))
        self.assertEqual(self._line(check, gone).problem, 'missing')
        self.assertEqual(self._line(check, short).problem, 'size')
        self.assertEqual(self._line(check, swapped).problem, 'checksum')
        self.assertEqual((good + gone + short + swapped).exists(), good + gone + short + swapped)

    def test_cleanup_never_deletes_a_file_that_exists(self):
        gone, gone_path = self._file()
        back, back_path = self._file()
        short, short_path = self._file()
        os.remove(gone_path)
        os.remove(back_path)
        os.remove(short_path)
        with open(short_path, 'wb') as handle:
            handle.write(b'x')
        check = self._scan()

        self._line(check, short).to_delete = True
        with self.assertRaises(UserError):
            check.action_delete_ticked()

        # restored after the report was made: nothing may go, not even the rest
        with open(back_path, 'wb') as handle:
            handle.write(b'restored')
        self._line(check, short).to_delete = False
        (self._line(check, gone) | self._line(check, back)).write({'to_delete': True})
        with self.assertRaises(UserError):
            check.action_delete_ticked()
        self.assertEqual((gone + back + short).exists(), gone + back + short)

        self._line(check, back).to_delete = False
        check.action_delete_ticked()
        self.assertFalse(gone.exists())
        self.assertEqual((back + short).exists(), back + short)
        self.assertTrue(os.path.isfile(back_path) and os.path.isfile(short_path))

    def test_cleanup_keeps_a_file_held_by_another_storage(self):
        attachment, path = self._file()
        os.remove(path)
        check = self._scan()
        self._line(check, attachment).to_delete = True
        model = type(self.env['ir.attachment'])
        # what a storage add-on (S3 and similar) does: read the content elsewhere
        with patch.object(model, '_file_read', lambda *args, **kwargs: REMOTE):
            with self.assertRaises(UserError):
                check.action_delete_ticked()
        self.assertTrue(attachment.exists())

    def test_lists_files_of_deleted_records_and_removed_models(self):
        partner = self.env['res.partner'].create({'name': 'Gone'})
        of_record, record_path = self._file(res_model='res.partner', res_id=partner.id)
        of_model, model_path = self._file()
        # the rows a removed module or a half-finished migration leaves behind
        self.env.flush_all() if hasattr(self.env, 'flush_all') else of_model.flush()
        self.env.cr.execute(
            "UPDATE ir_attachment SET res_model = 'x.removed.model', res_id = 1 WHERE id = %s",
            (of_model.id,))
        self.env.cr.execute('DELETE FROM res_partner WHERE id = %s', (partner.id,))
        self.env.invalidate_all() if hasattr(self.env, 'invalidate_all') else self.env.cache.invalidate()
        os.remove(record_path)
        os.remove(model_path)
        check = self._scan()
        self.assertEqual(self._line(check, of_record).problem, 'missing')
        self.assertEqual(self._line(check, of_model).problem, 'missing')

    def test_files_the_user_may_not_read_are_counted_not_listed(self):
        before = self._scan().hidden_count
        category = self.env['res.partner.category'].create({'name': 'Secret'})
        secret, path = self._file(res_model='res.partner.category', res_id=category.id)
        os.remove(path)
        Access = self.env['ir.access' if 'ir.access' in self.env else 'ir.model.access']
        Access.search([('model_id.model', '=', 'res.partner.category')]).unlink()
        check = self._scan()
        self.assertFalse(self._line(check, secret))
        self.assertEqual(check.hidden_count, before + 1)

    def _offline(self, content):
        """Take the file folder away; ``content`` is what is found in its place."""
        folder = self.env['ir.attachment']._filestore()
        away = folder + '.away-' + uuid.uuid4().hex
        os.rename(folder, away)

        def back():
            shutil.rmtree(folder, ignore_errors=True)  # only the stand-in made here
            os.rename(away, folder)
        self.addCleanup(back)
        if content is not None:
            os.makedirs(folder)
            for name in content:
                with open(os.path.join(folder, name), 'wb') as handle:
                    handle.write(b'new')

    def _refused_offline(self, content):
        attachment, path = self._file()
        os.remove(path)
        check = self._scan()
        self.assertFalse(check.filestore_warning)
        self._line(check, attachment).to_delete = True
        # the folder goes away after the report was made
        self._offline(content)
        with self.assertRaisesRegex(UserError, 'Nothing was deleted'):
            check.action_delete_ticked()
        self.assertTrue(attachment.exists())
        self.assertTrue(self._scan().filestore_warning)

    def test_no_delete_when_folder_is_gone(self):
        self._refused_offline(None)

    def test_no_delete_when_folder_is_empty(self):
        self._refused_offline([])

    def test_no_delete_when_no_other_file_is_there(self):
        # e.g. an unmounted volume in which Odoo has since written something
        self._refused_offline(['new-file'])

    def test_one_refused_row_does_not_stop_the_others(self):
        gone, gone_path = self._file(name='normal.txt')
        orphan, orphan_path = self._file(name='orphan.txt')
        self.env.flush_all() if hasattr(self.env, 'flush_all') else orphan.flush()
        self.env.cr.execute(
            "UPDATE ir_attachment SET res_model = 'x.removed.model', res_id = 1 WHERE id = %s",
            (orphan.id,))
        self.env.invalidate_all() if hasattr(self.env, 'invalidate_all') else self.env.cache.invalidate()
        os.remove(gone_path)
        os.remove(orphan_path)
        check = self._scan()
        (self._line(check, gone) | self._line(check, orphan)).write({'to_delete': True})
        message = check.action_delete_ticked()['params']['message']
        self.assertFalse(gone.exists())
        if orphan.exists():
            self.assertIn('orphan.txt', message)
            self.assertIn('no longer exists', message)

    def test_only_settings_administrators(self):
        user = self.env['res.users'].create({'name': 'Employee', 'login': 'link_check_employee'})
        with self.assertRaises(AccessError):
            self.env['attachment.link.check'].with_user(user).action_open_check()
