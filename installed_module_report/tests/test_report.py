# -*- coding: utf-8 -*-
# Part of installed_module_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import logging

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


@tagged('post_install', '-at_install')
class TestInstalledModuleReport(TransactionCase):

    def _module(self, name, depends=(), state='installed', **vals):
        module = self.env['ir.module.module'].create(dict(vals, name=name, state=state))
        for dependency in depends:
            self.env['ir.module.module.dependency'].create(
                {'module_id': module.id, 'name': dependency})
        return module

    def _lines(self, *modules):
        # The report is a database view: write pending values first.
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
        else:
            self.env['base'].flush()
        return [self.env['installed.module.report'].search(
            [('module_id', '=', module.id)]) for module in modules]

    def test_only_installed_modules_are_listed(self):
        listed = self.env['installed.module.report'].search([]).mapped('module_id')
        installed = self.env['ir.module.module'].search(
            [('state', 'in', ['installed', 'to upgrade', 'to remove'])])
        self.assertEqual(set(listed.ids), set(installed.ids))

    def test_origin_and_licence(self):
        cases = [
            ('Odoo S.A.', 'LGPL-3', 'odoo'),
            ('  Odoo   SA ', 'OEEL-1', 'enterprise'),
            ('Tecnativa, Odoo Community Association (OCA)', 'AGPL-3', 'oca'),
            ('Odoo S.A., Vauxoo', 'LGPL-3', 'third'),
            ('Odoo Mates', 'LGPL-3', 'third'),
            ('', 'LGPL-3', 'unknown'),
        ]
        modules = [self._module('x_imr_%s' % i, author=author, license=licence)
                   for i, (author, licence, _origin) in enumerate(cases)]
        for line, (author, licence, origin) in zip(self._lines(*modules), cases):
            self.assertEqual(line.origin, origin, author)
            self.assertEqual(line.is_third_party, origin not in ('odoo', 'enterprise'))
            self.assertEqual(line.nonstandard_license, licence != 'LGPL-3')

    def test_dependencies_both_directions(self):
        base = self._module('x_imr_lib')
        user = self._module('x_imr_user', depends=['x_imr_lib', 'x_imr_missing'])
        self._module('x_imr_absent', depends=['x_imr_lib'], state='uninstalled')
        lib_line, user_line = self._lines(base, user)
        self.assertEqual(user_line.dependency_count, 2)
        self.assertEqual(user_line.dependency_ids, lib_line)
        self.assertEqual(lib_line.reverse_dependency_count, 1)
        self.assertEqual(lib_line.reverse_dependency_ids, user_line)
        self.assertFalse(lib_line.standalone)
        self.assertTrue(user_line.standalone)

    def test_long_summary_outside_a_web_request(self):
        names = ['x_imr_dep%02d' % i for i in range(10)]
        module = self._module('x_imr_big', depends=names)
        line = self._lines(module)[0]
        handler = _Records()
        logger = logging.getLogger('odoo.tools.translate')
        logger.addHandler(handler)
        try:
            summary = line.dependency_names
        finally:
            logger.removeHandler(handler)
        self.assertEqual(summary, '%s, +2 more' % ', '.join(names[:8]))
        self.assertFalse(handler.messages, 'the reader\'s language was not found')

    def test_read_only_and_administrators_only(self):
        Users = self.env['res.users'].with_context(no_reset_password=True)
        groups = 'group_ids' if 'group_ids' in Users._fields else 'groups_id'
        employee = Users.create({
            'name': 'Report Employee', 'login': 'x_imr_employee',
            groups: [(6, 0, [self.env.ref('base.group_user').id])],
        })
        report = self.env['installed.module.report']
        with self.assertRaises(AccessError):
            report.with_user(employee).search([])
        admin = report.with_user(self.env.ref('base.user_admin'))
        line = admin.search([('technical_name', '=', 'base')])
        self.assertEqual(line.origin, 'odoo')
        with self.assertRaises(AccessError):
            line.write({'author': 'Somebody'})
        with self.assertRaises(AccessError):
            line.unlink()
