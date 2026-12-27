# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged

OPERATIONS = ('read', 'write', 'create', 'unlink')


@tagged('post_install', '-at_install')
class TestReports(TransactionCase):

    def setUp(self):
        super(TestReports, self).setUp()
        # Odoo 20 merged ir.model.access and ir.rule into ir.access
        self.merged = 'ir.model.access' not in self.env.registry
        self.model = self.env['ir.model']._get('res.country')
        Groups = self.env['res.groups']
        self.base_group = Groups.create({'name': 'Audit A'})
        self.middle_group = Groups.create({'name': 'Audit B', 'implied_ids': [(4, self.base_group.id)]})
        self.top_group = Groups.create({'name': 'Audit C', 'implied_ids': [(4, self.middle_group.id)]})

    def _grant(self, group, ops, model=None):
        model = model or self.model
        if self.merged:
            letters = dict(zip(OPERATIONS, 'rucd'))
            wanted = {letters[op] for op in ops}
            return self.env['ir.access'].create({
                'name': 'audit test', 'model_id': model.id, 'group_id': group.id,
                'operation': ''.join(c for c in 'crud' if c in wanted)})
        vals = {'name': 'audit test', 'model_id': model.id, 'group_id': group.id}
        vals.update({'perm_%s' % op: op in ops for op in OPERATIONS})
        return self.env['ir.model.access'].create(vals)

    def _refresh(self):
        # the reports are database views: write pending values, forget old reads
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
            self.env.invalidate_all()
        else:
            self.env['base'].flush()
            self.env.cache.invalidate()

    def _rows(self, report, domain):
        self._refresh()
        return self.env[report].search(domain)

    def test_lines_of_one_group_are_merged(self):
        self._grant(self.base_group, ['read'])
        self._grant(self.base_group, ['write'])
        row = self._rows('access.rights.matrix', [
            ('model_id', '=', self.model.id), ('group_id', '=', self.base_group.id)])
        self.assertEqual(len(row), 1)
        self.assertEqual((row.rights_code, row.acl_count, row.perm_count), ('RW--', 2, 2))
        self.assertFalse(row.is_global)

    def test_inherited_rights_are_followed_transitively(self):
        self._grant(self.base_group, ['read', 'unlink'])
        row = self._rows('access.rights.group', [
            ('model_id', '=', self.model.id), ('group_id', '=', self.top_group.id)])
        self.assertTrue(row.perm_unlink)
        self.assertTrue(row.via_inherited)
        self.assertFalse(row.via_direct)
        self.assertIn(self.base_group, row.source_group_ids)
        matrix = self._rows('access.rights.matrix', [
            ('model_id', '=', self.model.id), ('group_id', '=', self.top_group.id)])
        self.assertFalse(matrix, 'the matrix is literal')

    def test_model_without_line_is_flagged(self):
        model = 'ir.access' if self.merged else 'ir.model.access'
        lines = self.env[model].search([('model_id', '=', self.model.id)])
        lines.write({'active': False})
        row = self._rows('access.rights.matrix', [('model_id', '=', self.model.id)])
        self.assertEqual(len(row), 1)
        self.assertTrue(row.no_acl)
        self.assertEqual(row.rights_code, '----')

    def test_line_for_everyone_is_global(self):
        if self.merged:
            self._grant(self.env.ref('base.group_everyone'), ['create'])
        else:
            self._grant(self.env['res.groups'], ['create'])
        rows = self._rows('access.rights.matrix', [('model_id', '=', self.model.id),
                                                   ('is_global', '=', True)])
        self.assertTrue(rows.filtered('perm_create'))
        row = self._rows('access.rights.group', [
            ('model_id', '=', self.model.id), ('group_id', '=', self.top_group.id)])
        self.assertTrue(row.perm_create)
        self.assertTrue(row.via_global)

    def test_report_agrees_with_odoo(self):
        """Rights by Group says exactly what Odoo lets such a user do."""
        self._grant(self.base_group, ['read', 'write', 'create', 'unlink'],
                    self.env['ir.model']._get('ir.logging'))
        user = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'Audit User', 'login': 'audit_user'})
        field = 'group_ids' if 'group_ids' in user._fields else 'groups_id'
        groups = self.env.ref('base.group_user') | self.top_group
        user.write({field: [(6, 0, groups.ids)]})
        reported = {op: set() for op in OPERATIONS}
        effective = user.all_group_ids if 'all_group_ids' in user._fields else user[field]
        for row in self._rows('access.rights.group', [('group_id', 'in', effective.ids)]):
            for op in OPERATIONS:
                if row['perm_%s' % op]:
                    reported[op].add(row.model_name)
        names = [name for name, model in self.env.registry.models.items() if not model._abstract]
        for op in OPERATIONS:
            actual = set()
            for name in names:
                records = self.env[name].with_user(user)
                if hasattr(records, 'has_access'):
                    allowed = records.has_access(op)
                else:
                    allowed = records.check_access_rights(op, raise_exception=False)
                if allowed:
                    actual.add(name)
            self.assertEqual(sorted(reported[op] & set(names)), sorted(actual), op)

    def test_abstract_models_can_be_filtered_out(self):
        concrete = self._rows('access.rights.matrix', [('is_abstract', '=', False)])
        names = set(concrete.mapped('model_name'))
        self.assertIn('res.country', names)
        self.assertNotIn('format.address.mixin', names)
        abstract = self._rows('access.rights.matrix', [('is_abstract', '=', True)])
        self.assertIn('format.address.mixin', abstract.mapped('model_name'))

    def test_record_rules_are_listed_with_their_group(self):
        vals = {'name': 'audit rule', 'model_id': self.model.id}
        domain = "[('code', '=', 'SA')]"
        if self.merged:
            vals.update(group_id=self.base_group.id, operation='r', domain=domain)
            self.env['ir.access'].create(vals)
            self.env['ir.access'].create(dict(vals, name='audit global', group_id=False))
        else:
            vals.update(groups=[(4, self.base_group.id)], domain_force=domain,
                        perm_write=False, perm_create=False, perm_unlink=False)
            self.env['ir.rule'].create(vals)
            self.env['ir.rule'].create(dict(vals, name='audit global', groups=[]))
        rules = self._rows('access.rights.rule', [('model_id', '=', self.model.id),
                                                  ('rule_name', 'like', 'audit')])
        by_name = {rule.rule_name: rule for rule in rules}
        rule = by_name['audit rule']
        self.assertEqual((rule.domain_force, rule.rights_code, rule.group_count, rule.is_global),
                         (domain, 'R---', 1, False))
        self.assertEqual(rule.group_id if self.merged else rule.group_ids, self.base_group)
        self.assertEqual((by_name['audit global'].group_count, by_name['audit global'].is_global),
                         (0, True))
        # uninstalling the report must never drop the table Odoo keeps the
        # rule groups in
        self.assertFalse(self.env['ir.model.relation'].search(
            [('name', '=', 'rule_group_rel'), ('module.name', '=', 'access_rights_report')]))

    def test_only_administrators_and_read_only(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'Audit Employee', 'login': 'audit_employee'})
        for report in ('access.rights.matrix', 'access.rights.group', 'access.rights.rule'):
            with self.assertRaises(AccessError):
                self.env[report].with_user(user).search([], limit=1)
            admin = self.env[report].with_user(self.env.ref('base.user_admin'))
            row = admin.search([], limit=1)
            with self.assertRaises(AccessError):
                row.write({'perm_read': False})
