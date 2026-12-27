# -*- coding: utf-8 -*-
# Part of field_rules_by_group. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from lxml import etree

from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestFieldRules(TransactionCase):

    def setUp(self):
        super(TestFieldRules, self).setUp()
        users = self.env['res.users'].with_context(no_reset_password=True)
        groups = 'group_ids' if 'group_ids' in users._fields else 'groups_id'
        self.group = self.env['res.groups'].create({'name': 'Rule testers'})
        ids = [self.group.id] + [
            self.env.ref(x).id for x in (
                'base.group_user', 'base.group_partner_manager',
                'base.group_allow_export')]
        self.user = users.create({
            'name': 'Emp', 'login': 'rule_emp', groups: [(6, 0, ids)]})
        self.partner = self.env['res.partner'].create({
            'name': 'Acme', 'phone': '111', 'website': 'http://a.example',
            'ref': 'R1'})
        self.mine = self.partner.with_user(self.user)
        self.Mine = self.env['res.partner'].with_user(self.user)

    def _rule(self, field, model='res.partner', **flags):
        model = self.env['ir.model']._get(model)
        field = self.env['ir.model.fields']._get(model.model, field)
        vals = {'model_id': model.id, 'field_id': field.id,
                'group_ids': [(6, 0, self.group.ids)]}
        vals.update(flags or {'readonly': True})
        return self.env['field.group.rule'].create(vals)

    def _view(self, vtype, arch):
        return self.env['ir.ui.view'].create({
            'name': 'rule test', 'model': 'res.partner', 'type': vtype,
            'priority': 999, 'arch': arch})

    def _nodes(self, view, user, name):
        """All <field name=...> nodes of a view, embedded views included."""
        model = self.env['res.partner'].with_user(user)
        if hasattr(model, 'get_view'):
            archs = [model.get_view(view.id, view.type)['arch']]
        else:                                               # 14.0, 15.0
            archs = []
            todo = [model.fields_view_get(view.id, view.type)]
            while todo:
                res = todo.pop()
                archs.append(res['arch'])
                for info in res['fields'].values():
                    todo += list((info.get('views') or {}).values())
        return [node for arch in archs
                for node in etree.fromstring(arch).iter('field')
                if node.get('name') == name]

    def test_rules_reach_every_view(self):
        tree = 'list' if 'list' in dict(
            self.env['ir.ui.view']._fields['type'].selection) else 'tree'
        lines = '<%s><field name="phone" force_save="1"/></%s>' % (tree, tree)
        views = [
            self._view('form', '<form><field name="color"/><field name="phone"/>'
                       '<field name="child_ids">%s</field><field name="category_id">'
                       '<%s><field name="color"/></%s></field></form>'
                       % (lines, tree, tree)),
            self._view(tree, lines),
            self._view('kanban', '<kanban><templates><t t-name="%s">'
                       '<div><field name="phone"/></div></t></templates></kanban>'
                       % ('card' if tree == 'list' else 'kanban-box')),
        ]
        self._rule('phone')
        self._rule('color', model='res.partner.category')
        for view in views:
            nodes = self._nodes(view, self.user, 'phone')
            self.assertTrue(nodes, view.type)
            for node in nodes:
                self.assertEqual(node.get('readonly'), '1', view.type)
                self.assertFalse(node.get('force_save'))
            for node in self._nodes(view, self.env.ref('base.user_admin'), 'phone'):
                self.assertNotEqual(node.get('readonly'), '1')
        # the rule of the tag model reaches its list inside the contact form,
        # not the contact's own field of the same name
        own, tag = sorted(self._nodes(views[0], self.user, 'color'),
                          key=lambda n: n.getparent().tag != 'form')
        self.assertFalse(own.get('readonly'))
        self.assertEqual(tag.get('readonly'), '1')

        self._rule('phone', invisible=True)
        self.assertEqual(
            self._nodes(views[1], self.user, 'phone')[0].get('column_invisible'), '1')
        self.assertEqual(
            self._nodes(views[2], self.user, 'phone')[0].get('invisible'), '1')

    def test_readonly_cannot_be_written_another_way(self):
        for name in ('phone', 'website', 'ref'):
            self._rule(name)
        with self.assertRaises(AccessError):
            self.mine.write({'phone': '999'})
        with self.assertRaises(AccessError):
            self.Mine.create({'name': 'New', 'phone': '999'})
        # import over an existing record
        result = self.Mine.load(['.id', 'phone'], [[str(self.partner.id), '999']])
        self.assertFalse(result['ids'])
        self.assertIn('read-only', result['messages'][0]['message'])
        # a default smuggled in through the context is ignored
        new = self.Mine.with_context(default_phone='999').create({'name': 'New'})
        self.assertFalse(new.phone)
        # ... and so is an empty value, or a personal default is refused
        self.Mine.create({'name': 'Empty', 'phone': False})
        with self.assertRaises(AccessError):
            self.env['ir.default'].with_user(self.user).set(
                'res.partner', 'phone', '999', user_id=True)
        # duplicating works and cannot be used to set a value
        self.assertEqual(self.mine.copy().phone, '111')
        with self.assertRaises(AccessError):
            self.mine.copy({'phone': '999'})
        self.assertEqual(self.partner.phone, '111')

    def test_file_field_cannot_be_written_as_attachment(self):
        self._rule('image_1920')
        with self.assertRaises(AccessError):
            self.env['ir.attachment'].with_user(self.user).create({
                'name': 'x', 'res_model': 'res.partner',
                'res_id': self.partner.id, 'res_field': 'image_1920',
                'datas': 'aGVsbG8='})

    def test_translations_are_refused(self):
        tag = self.env['res.partner.category'].create({'name': 'Gold'})
        if not hasattr(tag, 'update_field_translations'):    # 14.0, 15.0
            return
        self._rule('name', model='res.partner.category')
        with self.assertRaises(AccessError):
            tag.with_user(self.user).update_field_translations(
                'name', {'en_US': 'Changed'})
        self.assertEqual(tag.name, 'Gold')

    def test_hiding_is_not_access_control(self):
        # what the store page says: these rules do not stop reading
        self._rule('phone', invisible=True)
        self._rule('ref')
        self.assertEqual(self.mine.read(['phone', 'ref'])[0]['phone'], '111')
        self.assertEqual(self.mine.export_data(['phone', 'ref'])['datas'],
                         [['111', 'R1']])
        self.assertEqual(self.Mine.search([('phone', '=', '111'),
                                           ('id', '=', self.partner.id)]), self.mine)
        self.mine.write({'phone': '222'})       # invisible alone: still writable

    def test_administrator_is_never_locked_out(self):
        admin = self.env.ref('base.user_admin')
        rule = self._rule('phone', readonly=True, invisible=True,
                          apply_to_admin=True)
        rule.group_ids = [(5, 0, 0)]
        with self.assertRaises(AccessError):
            self.partner.with_user(admin).write({'phone': '999'})
        # rules cannot restrict the rules themselves, nor wizards
        with self.assertRaises(ValidationError):
            self._rule('active', model='field.group.rule', apply_to_admin=True)
        with self.assertRaises(ValidationError):
            self._rule('overwrite', model='base.language.install')
        rule.with_user(admin).write({'active': False})
        self.partner.with_user(admin).write({'phone': '999'})

    def test_deleting_the_group_does_not_widen_the_rule(self):
        rule = self._rule('phone')
        self.group.unlink()
        self.assertFalse(rule.active)
        self.mine.write({'phone': '999'})

    def test_group_change_counts_at_once(self):
        self._rule('phone')
        with self.assertRaises(AccessError):
            self.mine.write({'phone': '999'})
        field = 'group_ids' if 'group_ids' in self.user._fields else 'groups_id'
        self.user.write({field: [(3, self.group.id)]})
        self.mine.write({'phone': '999'})

    def test_reads_cost_no_extra_query(self):
        view = self._view('form', '<form><field name="phone"/></form>')

        def queries():
            def run():
                getattr(self.env, 'invalidate_all', None) and self.env.invalidate_all()
                self.Mine.search_read([('id', '=', self.partner.id)], ['phone', 'ref'])
                self._nodes(view, self.user, 'phone')
            run()
            run()
            start = self.env.cr.sql_log_count
            run()
            return self.env.cr.sql_log_count - start

        before = queries()
        self._rule('phone')
        self._rule('ref', invisible=True)
        self.assertLessEqual(queries(), before)
