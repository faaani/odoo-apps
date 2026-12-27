# -*- coding: utf-8 -*-
# Part of record_rule_tester. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
"""The tester's answer is compared with what Odoo really does for that user."""
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged

OPERATIONS = ('read', 'write', 'unlink')


class Rollback(Exception):
    pass


@tagged('post_install', '-at_install')
class TestRecordRuleTester(TransactionCase):

    def setUp(self):
        super().setUp()
        self.employee = self.env.ref('base.group_user')
        self.manager = self.env.ref('base.group_partner_manager')
        self.company_a = self.env.company
        self.company_b = self.env['res.company'].create({'name': 'RRT B'})
        self.company_c = self.env['res.company'].create({'name': 'RRT C'})
        self.user = self._user('rrt_user', [self.employee])
        Category = self.env['res.partner.category']
        self.visible = Category.create({'name': 'Alpha'})
        self.other = Category.create({'name': 'Beta'})

    # ------------------------------------------------------------- helpers ---
    def _user(self, login, groups, companies=None):
        field = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        companies = companies or self.company_a
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login,
            'company_id': self.company_a.id,
            'company_ids': [(6, 0, companies.ids)],
            field: [(6, 0, [group.id for group in groups])],
        })

    def _rule(self, name, model, domain, group=None, operations='crud'):
        """A restriction (no group), or a permission limited by ``domain``."""
        model_id = self.env['ir.model']._get(model).id
        if 'ir.access' in self.env:  # 20.0
            letters = {'r': 'r', 'w': 'u', 'c': 'c', 'd': 'd'}
            return self.env['ir.access'].create({
                'name': name, 'model_id': model_id, 'domain': domain,
                'group_id': group.id if group else False,
                'operation': ''.join(
                    letter for key, letter in (('c', 'c'), ('r', 'r'), ('w', 'u'), ('d', 'd'))
                    if letter in operations),
            })
        perms = {
            'perm_read': 'r' in operations, 'perm_write': 'u' in operations,
            'perm_create': 'c' in operations, 'perm_unlink': 'd' in operations,
        }
        if group:
            self.env['ir.model.access'].create(
                dict(perms, name=name, model_id=model_id, group_id=group.id))
        return self.env['ir.rule'].create(dict(
            perms, name=name, model_id=model_id, domain_force=domain,
            groups=[(6, 0, group.ids if group else [])]))

    def _run(self, user, model, record=None):
        tester = self.env['record.rule.tester'].create({
            'user_id': user.id,
            'model_id': self.env['ir.model']._get(model).id,
            'record_id': record.id if record else 0,
        })
        tester.action_run()
        return tester

    def _op(self, tester, operation):
        return tester.op_ids.filtered(lambda op: op.operation == operation)

    def _flush(self):
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
            self.env.invalidate_all()
        else:
            self.env['base'].flush()
            self.env.cache.invalidate()

    def _really(self, user, operation, record, companies=None):
        """Perform the operation as ``user``, roll it back, say if it passed."""
        context = {}
        if companies:
            context['allowed_company_ids'] = companies.ids
        self._flush()
        target = self.env(user=user.id, context=context)[record._name].browse(record.id)
        field = 'login' if record._name == 'res.users' else 'name'
        try:
            with self.env.cr.savepoint():
                if operation == 'read':
                    target.read([field])
                elif operation == 'write':
                    target.write({field: record[field]})
                else:
                    target.unlink()
                raise Rollback()
        except Rollback:
            allowed = True
        except AccessError:
            allowed = False
        self._flush()
        return allowed

    def _assert_same_as_odoo(self, user, record, operations=OPERATIONS):
        tester = self._run(user, record._name, record)
        for operation in operations:
            real = self._really(user, operation, record)
            self.assertEqual(
                self._op(tester, operation).record_result, 'yes' if real else 'no',
                '%s on %s' % (operation, record._name))
        return tester

    # --------------------------------------------------------------- tests ---
    def test_each_operation_and_deciding_rule(self):
        self._rule('RRT only A', 'res.partner.category',
                   "[('name', '=like', 'A%')]", operations='u')
        cleaner = self.env['res.groups'].create({'name': 'RRT cleaner'})
        self._rule('RRT delete B', 'res.partner.category',
                   "[('name', '=like', 'B%')]", group=cleaner, operations='rd')
        user = self._user('rrt_cleaner', [self.employee, self.manager, cleaner])
        for record in (self.visible, self.other):
            tester = self._assert_same_as_odoo(user, record)
        self.assertEqual(self._op(tester, 'write').blocked_by, 'RRT only A')
        line = tester.rule_ids.filtered(lambda r: r.rule_name == 'RRT only A')
        self.assertTrue(line.blocks_record)
        # an employee has no line granting write at all
        tester = self._assert_same_as_odoo(self.user, self.visible)
        self.assertFalse(self._op(tester, 'write').acl_allowed)
        self.assertFalse(self._op(tester, 'create').acl_allowed)

    def test_count_follows_rules_through_hidden_records(self):
        # Odoo evaluates a rule domain without the user's own restrictions
        friend = self.env['res.partner'].create({
            'name': 'RRT hidden friend',
            'category_id': [(6, 0, self.visible.ids)]})
        self._rule('RRT hide friend', 'res.partner',
                   "[('name', '!=', 'RRT hidden friend')]", operations='r')
        self._rule('RRT tagged only', 'res.partner.category',
                   "[('partner_ids.name', '=', '%s')]" % friend.name,
                   operations='u')
        user = self._user('rrt_manager', [self.employee, self.manager])
        tester = self._assert_same_as_odoo(user, self.visible)
        self.assertEqual(self._op(tester, 'write').record_result, 'yes')
        self.assertEqual(self._op(tester, 'write').record_count, 1)

    def test_models_with_their_own_checks(self):
        self._rule('RRT hide B', 'res.partner.category',
                   "[('name', '!=', 'Beta')]", operations='r')
        hidden, shown = [self.env['ir.attachment'].create({
            'name': 'note', 'res_model': record._name, 'res_id': record.id,
        }) for record in (self.other, self.visible)]
        tester = self._assert_same_as_odoo(self.user, hidden, ('read', 'write'))
        self.assertEqual(tester.record_verdict, 'denied')
        # readable, but an employee may not change the tag it belongs to
        tester = self._assert_same_as_odoo(self.user, shown, ('read', 'write'))
        self.assertEqual(tester.record_verdict, 'allowed')

    def test_parent_model_rules_are_listed_and_blamed(self):
        target = self._user('rrt_target', [self.employee])
        self._rule('RRT hide partner', 'res.partner',
                   "[('name', '!=', 'rrt_target')]", operations='r')
        tester = self._assert_same_as_odoo(self.user, target, ('read',))
        self.assertEqual(tester.record_verdict, 'denied')
        self.assertIn('RRT hide partner', tester.record_message)
        line = tester.rule_ids.filtered(lambda r: r.rule_name == 'RRT hide partner')
        self.assertEqual(line.rule_model, 'res.partner')
        self.assertTrue(line.blocks_record)

    def test_several_companies(self):
        user = self._user('rrt_multi', [self.employee, self.manager],
                          self.company_a | self.company_b)
        in_b, in_c = [self.env['res.partner'].create({
            'name': 'RRT %s' % company.name, 'company_id': company.id,
        }) for company in (self.company_b, self.company_c)]
        tester = self._assert_same_as_odoo(user, in_c, ('read', 'write'))
        self.assertEqual(tester.record_verdict, 'denied')
        self.assertTrue(tester.rule_ids.filtered('blocks_record'))
        tester = self._assert_same_as_odoo(user, in_b, ('read', 'write'))
        self.assertEqual(tester.record_verdict, 'allowed')
        # ... but not with only the default company switched on
        self.assertFalse(self._really(user, 'read', in_b, self.company_a))
        self.assertIn(self.company_a.name, self._op(tester, 'read').blocked_by)
        self.assertIn(self.company_a.name, tester.record_message)

    def test_changes_nothing_and_is_for_administrators_only(self):
        def snapshot():
            self._flush()
            self.env.cr.execute(
                'SELECT id, name::text, write_date, xmin::text '
                'FROM res_partner_category ORDER BY id')
            return self.env.cr.fetchall()

        user = self._user('rrt_manager', [self.employee, self.manager])
        before = snapshot()
        tester = self._run(user, 'res.partner.category', self.other)
        self.assertEqual(snapshot(), before)
        self.assertEqual(self._op(tester, 'unlink').record_result, 'yes')
        for model in ('record.rule.tester', 'record.rule.tester.op',
                      'record.rule.tester.rule'):
            with self.assertRaises(AccessError):
                self.env[model].with_user(user).search([]).read()
        with self.assertRaises(AccessError):
            tester.with_user(user).action_run()
