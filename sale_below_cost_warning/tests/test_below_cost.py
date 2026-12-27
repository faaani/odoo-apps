# -*- coding: utf-8 -*-
# Part of sale_below_cost_warning. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import fields, tests
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

# Form moved in Odoo 17
Form = getattr(tests, 'Form', None) or tests.common.Form


@tagged('post_install', '-at_install')
class TestBelowCost(TransactionCase):

    def setUp(self):
        super(TestBelowCost, self).setUp()
        self.product = self._product(100)
        self.partner = self.env['res.partner'].create({'name': 'C'})
        self._param('mode', 'block')
        self._param('flag_zero_price', 'False')
        self.seller = new_test_user(
            self.env, 'below_cost_user', 'sales_team.group_sale_salesman_all_leads')

    def _param(self, key, value):
        icp = self.env['ir.config_parameter'].sudo()
        setter = icp.set_str if hasattr(icp, 'set_str') else icp.set_param
        setter('sale_below_cost_warning.' + key, value)

    def _product(self, cost, **vals):
        return self.env['product.product'].create(dict(
            {'name': 'P', 'type': 'consu', 'standard_price': cost}, **vals))

    def _field(self, new, old):
        return new if new in self.env['sale.order.line']._fields else old

    def _tax(self, included):
        Tax = self.env['account.tax']
        if 'price_include_override' in Tax._fields:
            vals = {'price_include_override': 'tax_included' if included else 'tax_excluded'}
        else:
            vals = {'price_include': included}
        return Tax.create(dict(vals, name='15 %s' % included, amount=15, type_tax_use='sale'))

    def _line(self, price, tax=None, discount=0, product=None, env=None, order_vals=None, **vals):
        env = env or self.env
        product = product or self.product
        order = env['sale.order'].create(dict(order_vals or {}, partner_id=self.partner.id, order_line=[(0, 0, {
            'product_id': product.id, 'product_uom_qty': 3, 'price_unit': price})]))
        line = order.order_line
        line.write(dict(vals, **{
            self._field('tax_ids', 'tax_id'): [(6, 0, tax.ids if tax else [])],
            'price_unit': price, 'discount': discount}))
        return line

    def _below(self, *args, **kwargs):
        return self._line(*args, **kwargs)._is_below_cost()[0]

    def test_tax_in_the_price_and_discount(self):
        included = self._tax(True)
        self.assertTrue(self._below(110, included), "95.65 without tax")
        self.assertFalse(self._below(116, included), "100.87 without tax")
        self.assertTrue(self._below(125, included, discount=10), "97.83 without tax")
        added = self._tax(False)
        self.assertFalse(self._below(100, added))
        self.assertTrue(self._below(99, added))
        self.assertTrue(self._below(110, discount=10))
        self.assertFalse(self._below(112, discount=10))

    def test_other_unit_of_measure(self):
        dozen = {self._field('product_uom_id', 'product_uom'): self.env.ref('uom.product_uom_dozen').id}
        line = self._line(1190, **dozen)
        below, cost = line._is_below_cost()
        self.assertTrue(below)
        self.assertAlmostEqual(cost, 1200)
        self.assertFalse(self._below(1210, **dozen))

    def test_other_currency(self):
        company = self.env.company
        currency = self.env.ref('base.GBP' if company.currency_id != self.env.ref('base.GBP') else 'base.EUR')
        currency.active = True
        self.env['res.currency.rate'].search([('currency_id', 'in', (currency + company.currency_id).ids)]).unlink()
        self.env['res.currency.rate'].create({
            'currency_id': currency.id, 'company_id': company.id,
            'name': fields.Date.today(), 'rate': 0.5})
        pricelist = self.env['product.pricelist'].create({'name': 'F', 'currency_id': currency.id})
        order_vals = {'pricelist_id': pricelist.id}
        line = self._line(49, order_vals=order_vals)
        below, cost = line._is_below_cost()
        self.assertEqual(line.order_id.currency_id, currency)
        self.assertTrue(below)
        self.assertAlmostEqual(cost, 50)
        self.assertFalse(self._below(51, order_vals=order_vals))
        # a cost that rounds to 0.00 in the order currency is still a cost
        self.env['decimal.precision'].search([('name', '=', 'Product Price')]).digits = 4
        cheap = self._product(0.008)
        self.assertTrue(self._below(0.001, product=cheap, order_vals=order_vals))

    def test_unit_price_finer_than_the_currency(self):
        self.env['decimal.precision'].search([('name', '=', 'Product Price')]).digits = 4
        screw = self._product(0.0149)
        line = self._line(0.0051, product=screw)
        self.assertTrue(line._is_below_cost()[0])
        self.assertIn('0.0051', line._below_cost_line_message(0.0149))
        self.assertFalse(self._below(0.0149, product=screw))
        included = self._tax(True)
        self.assertTrue(self._below(0.0160, included, product=screw), "0.0139 without tax")
        self.assertFalse(self._below(0.0172, included, product=screw), "0.0150 without tax")

    def test_each_company_has_its_own_cost(self):
        other = self.env['res.company'].create({'name': 'Other'})
        self.env.user.company_ids |= other
        self.seller.company_ids |= other
        self.product.with_company(other).standard_price = 10
        env = self.env(context=dict(self.env.context, allowed_company_ids=[other.id, self.env.company.id]))
        cheap = self._line(50, env=env, order_vals={'company_id': other.id})
        self.assertFalse(cheap._is_below_cost()[0])
        self.assertTrue(self._below(50))
        cheap.order_id.with_user(self.seller).with_context(
            allowed_company_ids=[self.env.company.id, other.id]).action_confirm()
        self.assertEqual(cheap.order_id.state, 'sale')

    def test_combo_title_line_is_not_flagged(self):
        if 'combo_ids' not in self.env['product.template']._fields:
            # no combo products before Odoo 18
            return
        self._param('flag_zero_price', 'True')
        item = self._product(1)
        combo = self.env['product.combo'].create({
            'name': 'Drinks', 'combo_item_ids': [(0, 0, {'product_id': item.id})]})
        product = self._product(0, type='combo', combo_ids=[(6, 0, combo.ids)])
        self.assertFalse(self._below(0, product=product))
        self.assertTrue(self._below(0, product=self._product(0)))

    def test_warned_when_the_quantity_lowers_the_price(self):
        self.env.ref('base.group_user').write({'implied_ids': [(4, self.env.ref('product.group_product_pricelist').id)]})
        pricelist = self.env['product.pricelist'].create({'name': 'Bulk', 'item_ids': [(0, 0, {
            'applied_on': '0_product_variant', 'product_id': self.product.id,
            'min_quantity': 10, 'compute_price': 'fixed', 'fixed_price': 50})]})
        self.product.list_price = 150
        self.partner.property_product_pricelist = pricelist
        form = Form(self.env['sale.order'])
        form.partner_id = self.partner
        with form.order_line.new() as line:
            line.product_id = self.product
        with self.assertLogs('odoo.tests', 'WARNING') as logs:
            with form.order_line.edit(0) as line:
                line.product_uom_qty = 10
        self.assertIn('50.00', ' '.join(logs.output))

    def test_confirm_is_blocked_and_cost_stays_internal(self):
        line = self._line(110, self._tax(True))
        order = line.order_id
        with self.assertRaisesRegex(UserError, '95.65'):
            order.with_user(self.seller).action_confirm()
        portal = new_test_user(self.env, 'below_cost_portal', 'base.group_portal')
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
            self.env.invalidate_all()
        else:
            self.env['sale.order'].flush()
            self.env.cache.invalidate()
        with self.assertRaises(AccessError):
            line.with_user(portal)._onchange_warn_below_cost()
        # online acceptance: the portal controller confirms with sudo
        order.with_user(portal).sudo().action_confirm()
        self.assertEqual(order.state, 'sale')
