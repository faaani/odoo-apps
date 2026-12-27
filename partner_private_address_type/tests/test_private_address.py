# -*- coding: utf-8 -*-
from odoo import release
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

VERSION = release.version_info[0]
SECRET = ('Zed Secret', '77 Hidden Lane', 'Secretville', 'zed@secret.example')


@tagged('post_install', '-at_install')
class TestPrivateAddress(TransactionCase):

    def setUp(self):
        super().setUp()
        groups = 'base.group_user,base.group_partner_manager,base.group_allow_export'
        self.outsider = new_test_user(
            self.env, 'ppa_outsider', groups)
        self.member = new_test_user(
            self.env, 'ppa_member',
            groups + ',partner_private_address_type.group_private_address')
        Partner = self.env['res.partner']
        self.company = Partner.create({'name': 'ACME', 'is_company': True})
        self.private = Partner.create({
            'name': 'Zed Secret', 'type': 'private', 'parent_id': self.company.id,
            'street': '77 Hidden Lane', 'city': 'Secretville',
            'email': 'zed@secret.example'})

    def _as(self, user, records):
        self.env.flush_all() if VERSION >= 16 else self.env['base'].flush()
        self.env.invalidate_all() if VERSION >= 16 else self.env.cache.invalidate()
        return records.with_user(user)

    def _assert_clean(self, value):
        text = str(value)
        for secret in SECRET:
            self.assertNotIn(secret, text)

    def _group(self, model, field, domain):
        if VERSION >= 19:
            return model.formatted_read_group(domain, [field], ['__count'])
        return model.read_group(domain, [field], [field])

    def test_outsider_never_sees_it(self):
        Partner = self._as(self.outsider, self.env['res.partner'])
        mine = [('id', 'in', (self.company | self.private).ids)]
        self.assertEqual(Partner.search(mine).ids, self.company.ids)
        self.assertEqual(Partner.search_count(mine), 1)
        self.assertFalse(Partner.name_search('Zed Secret'))
        self.assertFalse(Partner.name_search('zed@secret'))
        self.assertFalse(Partner.search([('child_ids.street', '=', '77 Hidden Lane')]))
        self._assert_clean(self._group(Partner, 'city', mine))
        company = Partner.browse(self.company.id)
        self.assertFalse(company.read(['child_ids'])[0]['child_ids'])
        self._assert_clean(company.export_data(
            ['name', 'child_ids/name', 'child_ids/street', 'contact_address']))
        record = Partner.browse(self.private.id)
        for call in (lambda: record.read(['name', 'street']),
                     lambda: record.export_data(['name']),
                     lambda: record.write({'street': 'x'}),
                     lambda: record.unlink(),
                     lambda: record.copy()):
            with self.assertRaises(AccessError):
                call()
        with self.assertRaises(AccessError):
            Partner.create({'name': 'n', 'type': 'private'})
        with self.assertRaises(AccessError):
            company.write({'type': 'private'})
        # a context sent over RPC must not switch the checks off
        with self.assertRaises(AccessError):
            Partner.with_context(private_address_setup=True).browse(
                self.company.id).write({'type': 'private'})

    def test_other_rules_on_contacts_still_count(self):
        """This app may only take access away: a company's own group rule must
        hide what it hid before."""
        if VERSION not in (17, 18, 19):
            return  # up to 16 Odoo has its own rule, 20 has no group rules
        locked = self.env['res.partner'].create({'name': 'Locked'})
        self.env['ir.rule'].create({
            'name': 'own contacts', 'model_id': self.env.ref('base.model_res_partner').id,
            'domain_force': "[('id', '!=', %d)]" % locked.id,
            'groups': [(4, self.env.ref('base.group_partner_manager').id)]})
        for user in (self.outsider, self.member):
            found = self._as(user, self.env['res.partner']).search(
                [('id', 'in', (locked | self.company).ids)])
            self.assertEqual(found.ids, self.company.ids, user.login)

    def test_rpc(self):
        """call_kw is the dispatcher behind the web client and RPC calls."""
        if VERSION >= 19:
            from odoo.service.model import call_kw
        else:
            from odoo.api import call_kw
        Partner = self._as(self.outsider, self.env['res.partner'])
        domain = [('id', 'in', [self.company.id, self.private.id])]
        found = call_kw(Partner, 'search_read', [domain, ['name', 'street']], {})
        self.assertEqual([row['id'] for row in found], [self.company.id])
        with self.assertRaises(AccessError):
            call_kw(Partner, 'read', [[self.private.id], ['street']], {})

    def test_member_and_admin_see_it(self):
        for user in (self.member, self.env.ref('base.user_admin')):
            record = self._as(user, self.private)
            self.assertEqual(record.street, '77 Hidden Lane')
            self.assertIn('Zed Secret', record.display_name)

    def test_linked_document_hides_name_and_address(self):
        Bank = self.env['res.partner.bank']
        number = 'account_number' if 'account_number' in Bank._fields else 'acc_number'
        bank = Bank.create({number: '123456', 'partner_id': self.private.id})
        context = {'show_address': True, 'show_email': True}
        seen = self._as(self.outsider, bank).with_context(**context)
        self._assert_clean(seen.read(['partner_id']))
        self.assertEqual(seen.read(['partner_id'])[0]['partner_id'][1], 'Private Address')
        self._assert_clean(self._group(seen.browse(), 'partner_id', [('id', '=', bank.id)]))
        allowed = self._as(self.member, bank).read(['partner_id'])
        self.assertIn('Zed Secret', allowed[0]['partner_id'][1])

    def test_nothing_visible_below_a_private_address(self):
        """Odoo copies a parent's address and name to its contacts."""
        for user in (self.outsider, self.member):
            Partner = self._as(user, self.env['res.partner'])
            for kind in ('contact', 'delivery'):
                with self.assertRaises(ValidationError):
                    Partner.create({'name': 'probe', 'type': kind,
                                    'parent_id': self.private.id})
        self.env['res.partner'].create({'name': 'Kid', 'parent_id': self.company.id})
        with self.assertRaises(ValidationError):
            self.company.write({'type': 'private'})

    def test_address_not_copied_to_the_company(self):
        """Odoo gives a company without an address that of its first contact,
        on a form (14.0-18.0) or on a file import (all versions)."""
        other = self.env['res.partner'].create({'name': 'Empty', 'is_company': True})
        result = self.env['res.partner'].load(
            ['name', 'type', 'parent_id/.id', 'street'],
            [['Home', 'Private Address', str(other.id), '5 Secret Road']])
        self.assertTrue(result['ids'], result['messages'])
        self.assertFalse(other.street)
        self.assertFalse(self.company.street)
        self.assertFalse(self.company.city)

    def test_own_record_stays_usable(self):
        own = self._as(self.outsider, self.outsider.partner_id)
        self.assertTrue(own.read(['name', 'street']))
        own.write({'phone': '123'})
        self.assertNotEqual(own.display_name, 'Private Address')
        with self.assertRaises(ValidationError):
            self.outsider.partner_id.write({'type': 'private'})

    def test_install_and_uninstall(self):
        if VERSION < 17:
            # Odoo's own rules keep the addresses private after uninstalling
            self.assertTrue(self.env.ref('base.res_partner_rule_private_employee').active)
            return
        from odoo.addons.partner_private_address_type import (
            post_init_hook, uninstall_hook)
        # a database that comes with a contact below a private address
        from odoo.addons.partner_private_address_type.models.res_partner import SETUP
        legacy = self.env['res.partner'].with_context(
            private_address_setup=SETUP).create(
                {'name': 'Old Kid', 'parent_id': self.private.id})
        post_init_hook(self.env)
        self.assertEqual(legacy.type, 'private')
        self.assertFalse(self._as(self.outsider, self.env['res.partner']).search(
            [('id', '=', legacy.id)]))
        # the uninstall screen says how many addresses become visible
        module = self.env.ref('base.module_partner_private_address_type')
        Wizard = self.env['base.module.uninstall']
        vals = ({'module_id': module.id} if 'module_id' in Wizard._fields
                else {'module_ids': [(6, 0, module.ids)]})
        count = self.env['res.partner'].with_context(active_test=False).search_count(
            [('type', '=', 'private')])
        self.assertEqual(Wizard.create(vals).private_address_count, count)
        self.assertIn('private_address_count', str(Wizard.get_views([(False, 'form')])))
        uninstall_hook(self.env)
        self.assertEqual((self.private + legacy).mapped('type'), ['other', 'other'])
