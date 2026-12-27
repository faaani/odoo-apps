# -*- coding: utf-8 -*-
# Part of menu_access_visibility. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged
from odoo.tools import file_open


@tagged('post_install', '-at_install')
class TestGroupUpdate(TransactionCase):

    def setUp(self):
        super().setUp()
        menus = self.env['ir.ui.menu']
        self.field = 'group_ids' if 'group_ids' in menus._fields else 'groups_id'
        self.group, self.other = self.env['res.groups'].create(
            [{'name': 'MAV one'}, {'name': 'MAV two'}])
        self.member = self._user('mav_member', self.group)
        self.outsider = self._user('mav_outsider', self.other)
        self.admin = self._user('mav_admin', self.env.ref('base.group_system'))

    def _user(self, login, group, **values):
        field = 'group_ids' if 'group_ids' in self.env['res.users']._fields \
            else 'groups_id'
        values.update({'name': login, 'login': login, field: [
            (6, 0, [self.env.ref('base.group_user').id, group.id])]})
        return self.env['res.users'].with_context(no_reset_password=True).create(values)

    def _menu(self, name, model='res.partner', **values):
        action = self.env['ir.actions.act_window'].create(
            {'name': name, 'res_model': model})
        values.update({'name': name,
                       'action': 'ir.actions.act_window,%d' % action.id})
        return self.env['ir.ui.menu'].create(values)

    def _wizard(self, menus, groups, mode='add', **values):
        values.update({'mode': mode, 'menu_ids': [(6, 0, menus.ids)],
                       'group_ids': [(6, 0, groups.ids)]})
        return self.env['menu.visibility.group.update'].with_user(self.admin).create(values)

    def _visible(self, user):
        return set(self.env['ir.ui.menu'].with_user(user)._visible_menu_ids(False))

    def test_warning_before_a_public_menu_is_closed(self):
        menu = self._menu('Open for all')
        wizard = self._wizard(menu, self.group)
        self.assertIn('ONLY the members', wizard.preview_message)
        self.assertIn('not security', wizard.preview_message)
        wizard.action_apply()
        # The menu has a group now: one more group opens it for more people
        wizard = self._wizard(menu, self.other)
        self.assertNotIn('ONLY the members', wizard.preview_message)

    def test_administrators_never_lose_settings(self):
        settings = self.env.ref('base.menu_administration')
        screen = self.env.ref('menu_access_visibility.menu_menu_access_visibility')
        system = self.env.ref('base.group_system')
        # the bulk screen: adding a group is fine, taking the administrators'
        # own groups off afterwards is refused and reported
        for menu in settings | screen:
            original = menu[self.field]
            self._wizard(menu, self.group).action_apply()
            wizard = self._wizard(menu, original, mode='remove')
            wizard.action_apply()
            self.assertIn('could not be updated', wizard.result_message)
            self.assertEqual(menu[self.field], original | self.group)
        # inline editing and the group side
        for write in (
                lambda: screen.write({self.field: [(6, 0, self.group.ids)]}),
                lambda: settings.write({self.field: [(6, 0, self.group.ids)]}),
                lambda: self.group.write({'menu_access': [(6, 0, settings.ids)]})
                and settings.write({self.field: [(3, system.id)]}),
                lambda: settings.write({self.field: [
                    (6, 0, self.env.ref('base.group_no_one').ids)]})):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                settings.write({self.field: [(6, 0, system.ids)]})
                write()
        self.assertTrue({settings.id, screen.id} <= self._visible(self.admin))
        # the group side on a menu that had no group
        users_menu = self.env.ref('base.menu_users')
        users_menu.write({self.field: [(5, 0, 0)]})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.group.write({'menu_access': [(4, users_menu.id)]})
        # fine as long as administrators stay on it
        users_menu.write({self.field: [
            (6, 0, (self.group | self.env.ref('base.group_system')).ids)]})
        self.assertIn(users_menu.id, self._visible(self.admin))

    def test_a_change_for_one_group_touches_nothing_else(self):
        target, sibling = self._menu('Target'), self._menu('Sibling')
        others = self.env['ir.ui.menu'].with_context(
            **{'ir.ui.menu.full_list': True}).search([('id', '!=', target.id)])
        groups_before = {menu.id: menu[self.field].ids for menu in others}
        field = 'group_ids' if 'group_ids' in self.member._fields else 'groups_id'
        memberships = [sorted(u[field].ids) for u in (self.member, self.outsider)]
        seen = {u: self._visible(u) for u in (self.member, self.outsider, self.admin)}

        self._wizard(target, self.group).action_apply()

        self.assertEqual({m.id: m[self.field].ids for m in others}, groups_before)
        self.assertEqual(
            [sorted(u[field].ids) for u in (self.member, self.outsider)], memberships)
        self.assertEqual(self._visible(self.member), seen[self.member])
        self.assertEqual(self._visible(self.outsider),
                         seen[self.outsider] - {target.id})
        self.assertIn(sibling.id, self._visible(self.outsider))
        # taking one group off leaves the other one in place
        self._wizard(target, self.other).action_apply()
        self._wizard(target, self.group, mode='remove').action_apply()
        self.assertEqual(target[self.field], self.other)
        self.assertIn(target.id, self._visible(self.outsider))

    def test_hiding_is_not_security_and_is_not_sold_as_such(self):
        menu = self._menu('Partners')
        self._wizard(menu, self.group).action_apply()
        self.assertNotIn(menu.id, self._visible(self.outsider))
        self.env['res.partner'].with_user(self.outsider).search([], limit=1).read(['name'])
        with file_open('menu_access_visibility/static/description/index.html') as page:
            self.assertIn('Hiding a menu is not security', page.read())

    def test_group_side_change_takes_effect_at_once(self):
        menu = self._menu('From the group')
        self.assertIn(menu.id, self._visible(self.outsider))
        self.group.write({'menu_access': [(4, menu.id)]})
        self.assertNotIn(menu.id, self._visible(self.outsider))

    def test_preview_and_list_answer_from_the_real_access_lines(self):
        open_menu = self._menu('Partners')
        closed = self._menu('Jobs', model='ir.cron')
        record = open_menu.with_user(self.admin)
        self.assertNotIn(record.mav_action_groups, ('', 'Every user'))
        self.assertNotIn('Nobody', record.mav_action_groups)
        self.assertIn(self.env.ref('base.group_system').display_name,
                      closed.with_user(self.admin).mav_action_groups)
        # a user of another company than the one the administrator works in
        company = self.env['res.company'].create({'name': 'MAV elsewhere'})
        stranger = self._user('mav_stranger', self.other, company_id=company.id,
                              company_ids=[(6, 0, company.ids)])
        preview = self.env['menu.visibility.preview'].with_user(self.admin).with_context(
            allowed_company_ids=self.admin.company_id.ids).create(
                {'user_id': stranger.id, 'show': 'all'})
        preview.action_preview()
        lines = {line.menu_id.id: line for line in preview.line_ids}
        self.assertTrue(lines[open_menu.id].in_menu_tree)
        self.assertFalse(lines[closed.id].in_menu_tree)
        self.assertIn('no read access on ir.cron', lines[closed.id].reason)

    def test_preview_names_an_archived_parent(self):
        parent = self.env['ir.ui.menu'].create({'name': 'Retired folder'})
        child = self._menu('Left behind', parent_id=parent.id)
        parent.active = False
        preview = self.env['menu.visibility.preview'].with_user(self.admin).create(
            {'user_id': self.member.id, 'show': 'hidden'})
        preview.action_preview()
        line = preview.line_ids.filtered(lambda l: l.menu_id == child)
        self.assertIn('"Retired folder"', line.reason)

    def test_bulk_screen_counts_each_item_once(self):
        root = self.env['ir.ui.menu'].create({'name': 'Root'})
        self._menu('Child', parent_id=root.id)
        form = Form(self.env['menu.visibility.group.update'].with_context(
            active_model='ir.ui.menu', active_ids=root.ids))
        form.group_ids.add(self.group)
        form.include_children = True
        self.assertEqual(form.target_count, 2)
        self.assertIn('Warning: 2 item(s)', form.preview_message)
        self.assertIn('not security', form.preview_message)
