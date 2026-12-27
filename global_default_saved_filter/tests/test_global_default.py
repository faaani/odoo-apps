# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase, tagged

MODEL = 'res.partner'


@tagged('post_install', '-at_install')
class TestGlobalDefault(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Filters = self.env['ir.filters']
        self.Filters.search([('model_id', '=', MODEL)]).unlink()
        self.employee = self._user('gdsf_employee', 'base.group_user')
        self.manager = self._user('gdsf_manager', 'base.group_erp_manager')

    def _user(self, login, group):
        groups = 'group_ids' if 'group_ids' in self.env['res.users']._fields else 'groups_id'
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login,
            groups: [(6, 0, [self.env.ref('base.group_user').id, self.env.ref(group).id])],
        })

    def _owner(self, user=None):
        if 'user_ids' in self.Filters._fields:
            return {'user_ids': [(6, 0, user.ids if user else [])]}
        return {'user_id': user.id if user else False}

    def _vals(self, name, user=None, **extra):
        vals = dict(self._owner(user), name=name, model_id=MODEL, domain='[]', context='{}')
        vals.update(extra)
        return vals

    def _filter(self, name, user=None, **extra):
        return self.Filters.create(self._vals(name, user, **extra))

    def _defaults(self, action_id=None, user=None):
        filters = self.Filters.with_user(user or self.employee).get_filters(MODEL, action_id)
        return [f['name'] for f in filters if f['is_default']]

    def test_only_managers_decide_for_everybody(self):
        default = self._filter('all', global_default=True)
        plain = self._filter('plain')
        mine = self.Filters.with_user(self.employee)
        with self.assertRaises(AccessError):
            mine.create(self._vals('grab', global_default=True))
        with self.assertRaises(AccessError):
            mine.with_context(default_global_default=True).create(self._vals('sneaky'))
        with self.assertRaises(AccessError):
            mine.browse(plain.id).write({'global_default': True})
        for vals in ({'global_default': False}, {'domain': "[('id', '=', 0)]"},
                     {'name': 'other'}, {'active': False}, self._owner(self.employee)):
            with self.assertRaises(AccessError):
                mine.browse(default.id).write(vals)
        with self.assertRaises(AccessError):
            mine.browse(default.id).unlink()
        self.assertEqual(self._defaults(), ['all'])
        # ordinary shared filters stay as free as in standard Odoo
        mine.browse(plain.id).write({'domain': "[('id', '>', 0)]"})
        boss = self.Filters.with_user(self.manager).browse(default.id)
        boss.write({'domain': "[('id', '>', 0)]"})
        boss.unlink()

    def test_own_default_wins(self):
        action = self.env.ref('base.action_partner_form')
        self._filter('all', global_default=True, action_id=action.id)
        self._filter('own', self.employee, is_default=True)
        self.assertEqual(self._defaults(action.id), ['own'])
        self.assertEqual(self._defaults(action.id, self.manager), ['all'])

    def test_menu_default_beats_general_default(self):
        action = self.env.ref('base.action_partner_form')
        self._filter('general', global_default=True)
        self._filter('menu', global_default=True, action_id=action.id)
        self.assertEqual(self._defaults(action.id), ['menu'])
        self.assertEqual(self._defaults(), ['general'])

    def test_one_default_left_and_private_refused(self):
        first = self._filter('first', global_default=True)
        duplicate = first.copy()
        self.assertFalse(duplicate.global_default)
        self.assertTrue(first.global_default)
        both = first + duplicate
        both.write({'global_default': True})
        self.assertEqual(len(both.filtered('global_default')), 1)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            both.filtered('global_default').write(self._owner(self.employee))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self._filter('private', self.employee, global_default=True)

    def test_broken_default_is_not_applied(self):
        default = self._filter('all', global_default=True)
        for vals in ({'domain': "[('x_removed_field', '=', 1)]"},
                     {'domain': "[('parent_id.x_removed_field', '=', 1)]"},
                     {'domain': "[('name', '=',"},
                     {'domain': "[('id', '=', 'abc')]"},
                     {'context': "{'group_by': ['x_removed_field']}"}):
            default.write(dict({'domain': '[]', 'context': '{}'}, **vals))
            self.assertEqual(self._defaults(), [], vals)
        # the database is still usable after the failed try
        self.assertTrue(self.env['res.partner'].search([], limit=1))

    def test_good_domains_are_applied(self):
        default = self._filter('all', global_default=True)
        for domain in (
                "[('create_date', '<', context_today().strftime('%Y-%m-%d'))]",
                "[('create_uid', '=', uid), ('parent_id.name', 'ilike', 'a')]",
                # only the web client can evaluate to_utc()
                "[('create_date', '>', datetime.datetime.combine(context_today(), "
                "datetime.time(0, 0, 0)).to_utc().strftime('%Y-%m-%d'))]"):
            default.write({'domain': domain, 'context': "{'group_by': ['create_date:month']}"})
            self.assertEqual(self._defaults(), ['all'], domain)
