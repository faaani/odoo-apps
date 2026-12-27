# -*- coding: utf-8 -*-
# Part of bulk_tag_manager. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestBulkTags(TransactionCase):

    def setUp(self):
        super(TestBulkTags, self).setUp()
        Tag = self.env['res.partner.category']
        self.keep = Tag.create({'name': 'Btm Keep'})
        self.old = Tag.create({'name': 'Btm Old'})
        self.new = Tag.create({'name': 'Btm New'})
        self.partners = self.env['res.partner'].create([
            {'name': 'Btm One', 'category_id': [(6, 0, (self.keep | self.old).ids)]},
            {'name': 'Btm Two'},
        ])

    def _wizard(self, records=None, env=None, **values):
        records = records or self.partners
        Wizard = (env or self.env)['bulk.tag.wizard'].with_context(
            active_model=records._name, active_ids=records.ids)
        defaults = Wizard.default_get(['tag_option_id', 'option_ids', 'res_model'])
        return Wizard.create(dict(defaults, **values))

    def _tags(self, record):
        return record.with_context(active_test=False).category_id

    def test_add_and_remove_keep_other_tags(self):
        result = self._wizard(add_tag_names='btm new', remove_tag_names='BTM OLD')._apply_tags()
        self.assertEqual(result['changed'], 2)
        self.assertEqual(self.partners[0].category_id, self.keep | self.new)
        self.assertEqual(self.partners[1].category_id, self.new)
        result = self._wizard(add_tag_names='Btm New')._apply_tags()
        self.assertEqual(result['unchanged'], 2)

    def test_unknown_name_and_wildcard_change_nothing(self):
        for name in ('Btm Nwe', 'Btm%'):
            with self.assertRaises(UserError):
                self._wizard(add_tag_names='Btm New, %s' % name)._apply_tags()
        self.assertFalse(self.partners[1].category_id)

    def test_records_without_write_access_are_skipped(self):
        user = new_test_user(self.env, 'btm_employee', 'base.group_user')
        wizard = self._wizard(env=self.env(user=user), add_tag_names='Btm New')
        result = wizard._apply_tags()
        self.assertEqual((result['skipped'], result['changed']), (2, 0))
        self.assertFalse(self.partners[1].category_id)

    def test_archived_tag_is_not_created_twice_but_can_be_removed(self):
        self.old.active = False
        with self.assertRaises(UserError):
            self._wizard(add_tag_names='Btm Old', create_missing=True)._apply_tags()
        self.assertEqual(self.env['res.partner.category'].with_context(
            active_test=False).search_count([('name', '=', 'Btm Old')]), 1)
        result = self._wizard(remove_tag_names='Btm Old')._apply_tags()
        self.assertEqual(result['changed'], 1)
        self.assertEqual(self._tags(self.partners[0]), self.keep)

    def test_tax_grids_are_not_tags(self):
        Wizard = self.env['bulk.tag.wizard']
        self.assertFalse(Wizard._is_tag_field(
            'tax_tag_ids', 'account.account.tag', 'account.move.line'))
        self.assertFalse(Wizard._is_tag_field(
            'tag_ids', 'account.account.tag', 'account.tax.repartition.line'))
        self.assertTrue(Wizard._is_tag_field(
            'tag_ids', 'account.account.tag', 'account.account'))

    def test_product_tags_are_preselected_not_account_tags(self):
        fields = [('account_tag_ids', 'Account Tags', 'account.account.tag'),
                  ('public_categ_ids', 'Website Category', 'product.public.category'),
                  ('product_tag_ids', 'Tags', 'product.tag')]
        fields.sort(key=self.env['bulk.tag.wizard']._candidate_rank)
        self.assertEqual([f[0] for f in fields],
                         ['product_tag_ids', 'public_categ_ids', 'account_tag_ids'])

    def test_menu_comes_back_after_the_action_was_deleted(self):
        # what uninstalling an app does to the action of its models
        action = self.env.ref('bulk_tag_manager.action_bulk_tag_res_partner')
        self.env.cr.execute('DELETE FROM ir_act_window WHERE id = %s', [action.id])
        self.env.cr.execute('DELETE FROM ir_actions WHERE id = %s', [action.id])
        # the ids of the actions are cached, a real uninstall clears that
        transaction = getattr(self.env, 'transaction', None)
        if hasattr(transaction, 'invalidate_ormcache'):
            transaction.invalidate_ormcache()
        elif hasattr(self.env.registry, 'clear_cache'):
            self.env.registry.clear_cache()
        else:
            self.env.registry.clear_caches()
        if hasattr(self.env, 'invalidate_all'):
            self.env.invalidate_all()
        else:
            action.invalidate_cache()
        self.env['bulk.tag.wizard']._register_hook()
        self.assertTrue(self.env['ir.actions.act_window'].search(
            [('res_model', '=', 'bulk.tag.wizard'),
             ('binding_model_id.model', '=', 'res.partner')]))
