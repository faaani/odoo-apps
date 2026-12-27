# -*- coding: utf-8 -*-
# Part of user_permission_diff. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import psycopg2

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestPermissionDiff(TransactionCase):

    def setUp(self):
        super().setUp()
        self.field = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        Group = self.env['res.groups']
        self.inner = Group.create({'name': 'Diff test inner'})
        self.outer = Group.create({'name': 'Diff test outer', 'implied_ids': [(4, self.inner.id)]})
        self.a = new_test_user(self.env, 'diff_test_a', 'base.group_user')
        self.b = new_test_user(self.env, 'diff_test_b', 'base.group_user')
        self.a.write({self.field: [(4, self.outer.id)]})

    def _access(self, group, active=True):
        """A line granting read on ir.logging, in the model of this series."""
        vals = {'name': 'diff test', 'active': active,
                'model_id': self.env['ir.model']._get('ir.logging').id,
                'group_id': group.id if group else False}
        if 'ir.access' in self.env:
            vals['operation'] = 'r'
            if not group:  # 20.0: a line without a group restricts everybody
                vals['domain'] = "[('id', '=', False)]"
            return self.env['ir.access'].create(vals)
        vals['perm_read'] = True
        return self.env['ir.model.access'].create(vals)

    def _compare(self, **vals):
        wizard = self.env['user.permission.diff'].create(
            dict(vals, user_a_id=self.a.id, user_b_id=self.b.id))
        wizard.action_compare()
        return wizard

    def _can_read(self, user, model):
        """What really happens when this user searches the model."""
        try:
            with self.cr.savepoint(), mute_logger('odoo.sql_db'):
                self.env[model].with_user(user).with_context({}).search([], limit=1)
        except AccessError:
            return False
        except (UserError, psycopg2.Error):
            # a few virtual models cannot be searched by anybody
            return None
        return True

    def _read_rows(self, wizard, side='only_a'):
        return set(wizard.model_line_ids.filtered(
            lambda l: l.side == side and l.perm_read).mapped('model_name'))

    def test_model_table_is_what_odoo_allows(self):
        self.assertNotIn('ir.logging', self._read_rows(self._compare()))
        archived = self._access(self.inner, active=False)
        self.assertNotIn('ir.logging', self._read_rows(self._compare()))
        archived.active = True
        wizard = self._compare()
        self.assertIn('ir.logging', self._read_rows(wizard))
        # every model the two users can really search differently, and no other
        real = {
            name for name in self.env.registry
            if not self.env[name]._abstract
            and self._can_read(self.a, name) is True and self._can_read(self.b, name) is False}
        self.assertEqual(self._read_rows(wizard), real)
        self.assertFalse(self._read_rows(wizard, 'only_b'))
        # a line without group: everybody gets it (20.0: everybody loses it)
        self._access(False)
        self.assertNotIn('ir.logging', self._read_rows(self._compare()))

    def test_inherited_groups(self):
        lines = {line.group_id: line for line in self._compare().line_ids}
        self.assertEqual((lines[self.outer].side, lines[self.outer].source_a), ('only_a', 'assigned'))
        self.assertEqual((lines[self.inner].side, lines[self.inner].source_a), ('only_a', 'implied'))
        self.assertTrue(lines[self.outer].to_copy)
        self.assertFalse(lines[self.inner].to_copy)
        assigned = self._compare(compare_mode='assigned').line_ids.mapped('group_id')
        self.assertIn(self.outer, assigned)
        self.assertNotIn(self.inner, assigned)

    def test_not_marked_copied_when_target_has_it_by_implication(self):
        top = self.env['res.groups'].create(
            {'name': 'Diff test top', 'implied_ids': [(4, self.outer.id)]})
        self.b.write({self.field: [(4, top.id)]})
        wizard = self._compare(compare_mode='assigned')
        line = wizard.line_ids.filtered(lambda l: l.group_id == self.outer)
        self.assertEqual((line.side, line.source_b), ('only_a', 'implied'))
        self.assertFalse(line.to_copy)

    def _dialog(self, wizard):
        action = wizard.action_open_copy()
        dialog = self.env[action['res_model']].browse(action['res_id'])
        dialog.confirmed = True
        return dialog

    def test_copy_names_everything_it_grants(self):
        dialog = self._dialog(self._compare())
        self.assertEqual(dialog.group_ids, self.outer)
        # 20.0 also implies "regular user" from every new group
        self.assertIn(self.inner, dialog.implied_group_ids)
        everything = 'all_group_ids' if self.field == 'group_ids' else self.field
        before = self.b[everything]
        dialog.action_apply()
        # exactly what was listed, nothing more and nothing removed
        self.assertEqual(self.b[everything], before | dialog.group_ids | dialog.implied_group_ids)
        self.assertEqual(self.b[everything], self.a[everything])
        note = ''.join(self.b.partner_id.message_ids.mapped('body'))
        self.assertIn('Diff test outer', note)
        self.assertIn('Diff test inner', note)

    def test_copy_refused_when_the_list_is_outdated(self):
        dialog = self._dialog(self._compare())
        late = self.env['res.groups'].create({'name': 'Diff test late'})
        self.a.write({self.field: [(4, late.id)]})
        before = self.b[self.field]
        with self.assertRaises(UserError):
            dialog.action_apply()
        self.assertEqual(self.b[self.field], before)

    def test_administrators_only_and_compare_changes_nothing(self):
        before = (self.a[self.field], self.b[self.field])
        dialog = self._dialog(self._compare())
        self.assertEqual((self.a[self.field], self.b[self.field]), before)
        for model, record in (('user.permission.diff', dialog.diff_id), (dialog._name, dialog)):
            Model = self.env[model].with_user(self.b)
            with self.assertRaises(AccessError):
                Model.create({}) if record is None else Model.search([('id', '=', record.id)])
        for method, record in (('action_compare', dialog.diff_id),
                               ('action_open_copy', dialog.diff_id),
                               ('action_apply', dialog)):
            with self.assertRaises(AccessError):
                getattr(record.with_user(self.b), method)()
        self.assertEqual(self.b[self.field], before[1])
