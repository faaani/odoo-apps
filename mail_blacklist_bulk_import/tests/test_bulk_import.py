# -*- coding: utf-8 -*-
# Part of mail_blacklist_bulk_import. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import base64

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBulkImport(TransactionCase):

    def _run(self, text, mode='add', file_name=None):
        vals = {'mode': mode}
        if file_name:
            vals.update(source='file', file_name=file_name,
                        data_file=base64.b64encode(text.encode('utf-8')).decode())
        else:
            vals.update(address_text=text)
        wizard = self.env['mail.blacklist.bulk.import'].create(vals)
        wizard.action_import()
        return wizard

    def _listed(self, domain='@bulk.test'):
        return sorted(self.env['mail.blacklist'].search(
            [('email', 'like', domain)]).mapped('email'))

    def test_bad_lines_are_reported_and_good_ones_imported(self):
        wizard = self._run('a@bulk.test\nnot-an-address\nuser@localhost\n'
                           'b@bulk.test')
        self.assertEqual(self._listed(), ['a@bulk.test', 'b@bulk.test'])
        self.assertEqual((wizard.added_count, wizard.invalid_count), (2, 2))
        self.assertIn('not-an-address', wizard.result_text)
        self.assertEqual(wizard.invalid_text,
                         'not-an-address\nuser@localhost')

    def test_capital_letters_do_not_matter(self):
        self.env['mail.blacklist'].create({'email': 'ann@bulk.test'})
        wizard = self._run('ANN@Bulk.Test\nBob@bulk.test\nbOB@BULK.TEST')
        self.assertEqual((wizard.added_count, wizard.existing_count,
                          wizard.duplicate_count), (1, 1, 1))
        self.assertEqual(self._listed(), ['ann@bulk.test', 'bob@bulk.test'])
        wizard = self._run('Ann@BULK.test', mode='remove')
        self.assertEqual(wizard.removed_count, 1)
        self.assertEqual(self._listed(), ['bob@bulk.test'])

    def test_an_import_takes_nobody_off_the_blacklist(self):
        Blacklist = self.env['mail.blacklist']
        Blacklist.create({'email': 'kept@bulk.test'})
        old = Blacklist.create({'email': 'old@bulk.test'})
        old.action_archive()
        wizard = self.env['mail.blacklist.bulk.import'].create(
            {'address_text': 'new@bulk.test'})
        self.assertEqual(wizard.mode, 'add')
        wizard.action_import()
        self._run('kept@bulk.test\njunk')
        self.assertEqual(self._listed(), ['kept@bulk.test', 'new@bulk.test'])
        # Removing an unknown address creates nothing.
        self.assertEqual(self._run('x@bulk.test', mode='remove').missing_count, 1)
        self.assertFalse(Blacklist.with_context(active_test=False).search(
            [('email', '=', 'x@bulk.test')]))

    def test_only_administrators_can_import(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'Bulk Employee', 'login': 'bulk_employee'})
        for group in ('base.group_user', 'base.group_erp_manager'):
            self.env.ref(group).write(
                {'users' if 'users' in self.env['res.groups']._fields
                 else 'user_ids': [(4, user.id)]})
            Wizard = self.env['mail.blacklist.bulk.import'].with_user(user)
            with self.assertRaises(AccessError):
                Wizard.create({'address_text': 'no@bulk.test'})
            # Even with a wizard made by somebody else, the import refuses.
            wizard = Wizard.sudo().create({'address_text': 'no@bulk.test'})
            with self.assertRaises(AccessError):
                wizard.with_user(user).sudo(False).action_import()
        self.assertFalse(self._listed())

    def test_quoted_name_with_comma_is_one_address(self):
        wizard = self._run('"Doe, John" <John@bulk.test>; jane@bulk.test')
        self.assertEqual((wizard.added_count, wizard.invalid_count), (2, 0))
        self.assertEqual(self._listed(), ['jane@bulk.test', 'john@bulk.test'])

    def test_wrong_first_csv_line_is_reported(self):
        wizard = self._run('john_at_bulk.test\na@bulk.test\n',
                           file_name='list.csv')
        self.assertEqual(wizard.invalid_text, 'john_at_bulk.test')
        wizard = self._run('Name,Email Address\nBee,b@bulk.test\n',
                           file_name='list.csv')
        self.assertEqual((wizard.added_count, wizard.invalid_count), (1, 0))

    def test_stray_quote_in_csv_does_not_swallow_the_file(self):
        wizard = self._run('a@bulk.test\n"b@bulk.test\nc@bulk.test\n'
                           'd@bulk.test\n', file_name='list.csv')
        self.assertEqual(wizard.added_count, 4)
        self.assertEqual(len(self._listed()), 4)
