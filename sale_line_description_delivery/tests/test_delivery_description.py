# -*- coding: utf-8 -*-
# Part of sale_line_description_delivery. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import release
from odoo.tests.common import TransactionCase, tagged

VERSION = release.version_info[0]


@tagged('post_install', '-at_install')
class TestDeliveryDescription(TransactionCase):

    def setUp(self):
        super(TestDeliveryDescription, self).setUp()
        self.partner = self.env['res.partner'].create({'name': 'Slip Customer'})
        self.chair = self.env['product.product'].create({'name': 'Oak Chair', 'type': 'consu'})
        self.warehouse = self.env['stock.warehouse'].search(
            [('company_id', '=', self.env.company.id)], limit=1)

    def _order(self, *texts, **kw):
        lines = [(0, 0, {
            'product_id': self.chair.id,
            'product_uom_qty': kw.get('qty', 1),
            'name': text if kw.get('raw') else self.chair.display_name + ('\n' + text if text else ''),
        }) for text in texts]
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'warehouse_id': self.warehouse.id, 'order_line': lines})
        order.action_confirm()
        return order

    def _moves(self, picking):
        return picking.move_ids if VERSION >= 16 else picking.move_lines

    def _texts(self, moves):
        return sorted((m.description_picking or '') for m in moves)

    def _slip(self, picking):
        report = self.env.ref('stock.action_report_delivery')
        if VERSION >= 16:
            html = self.env['ir.actions.report']._render_qweb_html(report.report_name, picking.ids)[0]
        else:
            html = report._render_qweb_html(picking.ids)[0]
        return html.decode() if isinstance(html, bytes) else str(html)

    def _deliver(self, picking, qty):
        for move in self._moves(picking):
            if VERSION >= 17:
                move.quantity = qty
                move.picked = True
            else:
                move.quantity_done = qty
        picking._action_done()

    def test_each_line_keeps_its_own_text(self):
        order = self._order('Engrave ALICE', 'Engrave BOB', '')
        self.assertEqual(len(order.order_line.move_ids), 3)
        for line, expected in zip(order.order_line, ['Engrave ALICE', 'Engrave BOB']):
            self.assertEqual(line.move_ids.description_picking, expected)
        slip = self._slip(order.picking_ids)
        self.assertEqual(slip.count('Engrave ALICE'), 1)
        self.assertEqual(slip.count('Engrave BOB'), 1)

    def test_delivery_instructions_of_the_product_stay(self):
        self.chair.description_pickingout = 'Keep upright'
        order = self._order('Engrave ALICE')
        slip = self._slip(order.picking_ids)
        self.assertIn('Keep upright', slip)
        self.assertIn('Engrave ALICE', slip)

    def test_switched_off(self):
        self.env['ir.config_parameter'].create(
            {'key': 'sale_line_description_delivery.enabled', 'value': 'False'})
        order = self._order('Engrave ALICE')
        self.assertNotIn('Engrave ALICE', self._slip(order.picking_ids))

    def test_typed_text_starting_like_the_product_name(self):
        order = self._order('Oak Chairs for the boardroom', raw=True)
        self.assertEqual(order.order_line.move_ids.description_picking, 'Oak Chairs for the boardroom')

    def test_partial_delivery_and_backorder(self):
        order = self._order('Engrave ALICE', qty=5)
        first = order.picking_ids
        self._deliver(first, 2)
        backorder = order.picking_ids - first
        self.assertEqual(len(backorder), 1)
        self.assertIn('Engrave ALICE', self._slip(first))
        self.assertIn('Engrave ALICE', self._slip(backorder))

    def test_three_step_delivery(self):
        self.warehouse.delivery_steps = 'pick_pack_ship'
        self.chair.description_picking = 'Top shelf, staff only'
        self.chair.description_pickingout = 'Keep upright'
        order = self._order('Engrave ALICE')
        for step in range(3):
            todo = self.env['stock.picking'].search(
                [('origin', '=', order.name), ('state', 'not in', ('done', 'cancel', 'waiting'))])
            self.assertEqual(len(todo), 1)
            out = todo.picking_type_id.code == 'outgoing'
            own = 'Keep upright' if out else 'Top shelf, staff only'
            self.assertEqual(self._texts(self._moves(todo)), [own + '\nEngrave ALICE'])
            if out:
                slip = self._slip(todo)
                self.assertIn('Engrave ALICE', slip)
                self.assertNotIn('staff only', slip)
            self._deliver(todo, 1)

    def test_later_changes_of_the_order_line(self):
        order = self._order('Engrave ALICE', qty=2)
        line = order.order_line
        line.name = self.chair.display_name + '\nEngrave BOB'
        self.assertEqual(self._texts(line.move_ids), ['Engrave ALICE'])
        line.product_uom_qty = 3
        self.assertEqual(self._texts(line.move_ids), ['Engrave ALICE', 'Engrave BOB'])
        line.product_uom_qty = 1
        moves = line.move_ids.filtered(lambda m: m.state != 'cancel')
        self.assertEqual(sum(moves.mapped('product_uom_qty')), 1)
