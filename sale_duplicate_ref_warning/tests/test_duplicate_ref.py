# -*- coding: utf-8 -*-
from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDuplicateRef(TransactionCase):

    def setUp(self):
        super().setUp()
        Partner = self.env['res.partner']
        self.customer = Partner.create({'name': 'Dup Customer', 'is_company': True})
        self.buyer = Partner.create({'name': 'Buyer', 'parent_id': self.customer.id})
        self.shipping = Partner.create({'name': 'Warehouse', 'type': 'delivery', 'parent_id': self.customer.id})
        self.other = Partner.create({'name': 'Other Customer', 'is_company': True})
        self.clerk = self._user('dup_clerk', 'sales_team.group_sale_salesman')
        self.colleague = self._user('dup_colleague', 'sales_team.group_sale_salesman')

    def _user(self, login, group):
        Users = self.env['res.users'].with_context(no_reset_password=True)
        groups = 'group_ids' if 'group_ids' in Users._fields else 'groups_id'
        return Users.create({'name': login, 'login': login, 'email': login + '@example.com',
                             groups: [(6, 0, [self.env.ref(group).id])]})

    def _order(self, ref, partner=None, user=None, **vals):
        vals.update(client_order_ref=ref, partner_id=(partner or self.customer).id,
                    user_id=(user or self.clerk).id)
        return self.env['sale.order'].create(vals)

    def _warning(self, order, user=None):
        result = order.with_user(user or self.clerk)._onchange_duplicate_client_ref()
        return result['warning']['message'] if result else ''

    def _confirm(self, order, user=None):
        order.with_user(user or self.clerk).action_confirm()

    def test_contacts_spelling_and_the_order_itself(self):
        first = self._order(' PO_7%\\A ', self.buyer)
        self.assertFalse(self._warning(first))
        self._order('PO-7X%\\A', self.shipping)  # "_" is not a wildcard
        self.assertFalse(self._warning(first))
        second = self._order('po_7%\\a', self.shipping)
        self.assertIn(first.name, self._warning(second))
        with self.assertRaises(ValidationError):
            self._confirm(second)
        self.assertEqual(second.state, 'draft')
        first.write({'state': 'cancel'})
        self.assertFalse(self._warning(second))
        self._confirm(second)
        self.assertEqual(second.state, 'sale')
        self.assertFalse(self._warning(second), 'an order is not its own duplicate')

    def test_other_customer_and_other_company(self):
        self._order('PO-1', self.other)
        company = self.env['res.company'].create({'name': 'Dup Second Company'})
        self.env.user.write({'company_ids': [(4, company.id)]})
        abroad = self.env['sale.order'].with_company(company).create({
            'client_order_ref': 'PO-1', 'partner_id': self.customer.id, 'company_id': company.id})
        mine = self._order('PO-1')
        self.assertFalse(self._warning(mine))
        self._confirm(mine)
        self.assertFalse(self._warning(abroad, self.env.user))

    def test_hidden_orders_are_counted_not_named(self):
        hidden = self._order('PO-2', user=self.colleague)
        mine = self._order('PO-2')
        self.assertFalse(self.env['sale.order'].with_user(self.clerk).search([('id', '=', hidden.id)]))
        message = self._warning(mine)
        self.assertIn('1 order(s) you are not allowed to access', message)
        self.assertNotIn(hidden.name, message)
        with self.assertRaises(ValidationError) as error:
            self._confirm(mine)
        self.assertNotIn(hidden.name, str(error.exception))

    def test_exceptions(self):
        self._order('PO-3')
        second, third, fourth = self._order('PO-3'), self._order('PO-3'), self._order('PO-3')
        portal = self._user('dup_portal', 'base.group_portal')
        second.with_user(portal).sudo().action_confirm()
        third.with_context(check_duplicate_client_ref=False).with_user(self.clerk).action_confirm()
        self.clerk.write({('group_ids' if 'group_ids' in self.clerk._fields else 'groups_id'): [
            (4, self.env.ref('sale_duplicate_ref_warning.group_allow_duplicate_ref').id)]})
        message = self._warning(fourth)
        self.assertTrue(message)
        self.assertNotIn('blocked', message)
        self._confirm(fourth)
        self.assertEqual((second | third | fourth).mapped('state'), ['sale'] * 3)

    def test_many_similar_references(self):
        # 200 older references containing "PO-9" must not hide the real duplicate.
        self.env['sale.order'].create([
            {'client_order_ref': 'PO-9%03d' % i, 'partner_id': self.customer.id} for i in range(200)])
        first = self._order('PO-9')
        second = self._order('PO-9')
        self.assertIn(first.name, self._warning(second))
        with self.assertRaises(ValidationError):
            self._confirm(second)
