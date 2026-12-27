from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDuplicateScan(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Partner = self.env['res.partner']

    def _partner(self, name, **vals):
        return self.Partner.create(dict(vals, name=name))

    def _admin(self, login, company):
        users = self.env['res.users'].with_context(no_reset_password=True)
        groups = 'group_ids' if 'group_ids' in users._fields else 'groups_id'
        return users.create({
            'name': login, 'login': login, 'email': login + '@zz.example',
            'company_id': company.id, 'company_ids': [(6, 0, [company.id])],
            groups: [(6, 0, [self.env.ref('base.group_user').id,
                             self.env.ref('base.group_system').id,
                             self.env.ref('base.group_partner_manager').id])],
        })

    def _scan(self, partners, user=None, **vals):
        """Scan, and return {(match type, ids)} of the groups with a test contact."""
        Finder = self.env['duplicate.contact.finder']
        if user:
            Finder = Finder.with_user(user)
        finder = Finder.create(dict(vals, max_groups=2000))
        finder.action_scan()
        found = {}
        for group in finder.group_ids:
            ids = set(group.member_ids.mapped('partner_id').ids)
            if ids & set(partners.ids):
                self.assertEqual(group.partner_count, len(ids))
                found[(group.match_type, frozenset(ids))] = group
        return found

    def test_company_and_its_own_contacts(self):
        phone = '+44 20 7946 0001'
        company = self._partner('Zorblat Holdings', is_company=True,
                                email='hello@zorblat.example', phone=phone)
        anna = self._partner('Anna Quill', parent_id=company.id,
                             email='hello@zorblat.example', phone=phone)
        ben = self._partner('Ben Marsh', parent_id=company.id, phone=phone)
        # a contact person of a contact person, and one with the company's name
        carl = self._partner('Carl Reed', parent_id=anna.id, phone=phone)
        namesake = self._partner('Zorblat Holdings', parent_id=company.id)
        everyone = company + anna + ben + carl + namesake
        self.assertEqual(self._scan(everyone), {})
        self.assertEqual(self._scan(everyone, contact_kind='person'), {})

        # the same person entered twice under the company is a real duplicate
        anna2 = self._partner('Quill, Anna', parent_id=company.id)
        self.assertEqual(set(self._scan(everyone + anna2)),
                         {('name', frozenset((anna + anna2).ids))})
        # and so is the company entered twice: its contacts stay out
        company2 = self._partner('Other name', is_company=True, phone=phone)
        self.assertIn(('phone', frozenset((company + company2).ids)),
                      self._scan(everyone + company2))

    def test_other_company_contacts_are_never_shown(self):
        company_a = self.env['res.company'].create({'name': 'ZZ Company A'})
        company_b = self.env['res.company'].create({'name': 'ZZ Company B'})
        mail = 'quentin@zz.example'
        one = self._partner('Quentin One', email=mail, company_id=company_a.id)
        two = self._partner('Quentin Two', email=mail, company_id=company_a.id)
        hidden = self._partner('Quentin Secret', email=mail, company_id=company_b.id)
        user = self._admin('zz_admin_a', company_a)
        found = self._scan(one + two + hidden, user=user)
        self.assertEqual(set(found), {('email', frozenset((one + two).ids))})

    def test_record_rules_on_contacts_apply(self):
        mail = 'rita@zz.example'
        one = self._partner('Rita One', email=mail)
        two = self._partner('Rita Two', email=mail)
        hidden = self._partner('Rita Secret', email=mail, ref='zz-100%-secret')
        model = self.env['ir.model']._get('res.partner')
        domain = "[('ref', '!=', 'zz-100%-secret')]"
        if 'ir.access' in self.env:
            self.env['ir.access'].create({
                'name': 'zz hide', 'model_id': model.id, 'domain': domain,
                'operation': 'r'})
        else:
            self.env['ir.rule'].create({
                'name': 'zz hide', 'model_id': model.id, 'domain_force': domain})
        user = self._admin('zz_admin_rule', self.env.company)
        self.assertFalse(self.Partner.with_user(user).search([('id', '=', hidden.id)]))
        found = self._scan(one + two + hidden, user=user)
        self.assertEqual(set(found), {('email', frozenset((one + two).ids))})

    def test_results_belong_to_the_user_who_scanned(self):
        self._partner('Sven One', email='sven@zz.example')
        self._partner('Sven Two', email='sven@zz.example')
        first = self._admin('zz_first', self.env.company)
        second = self._admin('zz_second', self.env.company)
        finder = self.env['duplicate.contact.finder'].with_user(first).create({})
        finder.action_scan()
        self.assertTrue(finder.group_ids)
        for records in (finder, finder.group_ids, finder.group_ids.member_ids):
            with self.assertRaises(Exception):
                records.with_user(second).read()

    def test_nothing_changes_until_the_user_merges(self):
        partners = self.Partner
        for index in range(5):
            partners += self._partner('Tilda Copy %s' % index, email='tilda@zz.example')
        user = self._admin('zz_merger', self.env.company)
        found = self._scan(partners, user=user)
        group = found[('email', frozenset(partners.ids))]
        group.action_open_contacts()
        action = group.action_open_merge_wizard()
        self.assertEqual(len(partners.exists()), 5)
        self.assertEqual(partners.mapped('active'), [True] * 5)

        # Odoo refuses more than 3 at once: the hand-over must be accepted
        ids = action['context']['active_ids']
        self.assertEqual(len(ids), 3)
        wizard = self.env['base.partner.merge.automatic.wizard'].with_user(user) \
            .with_context(action['context']).create({})
        self.assertEqual(sorted(wizard.partner_ids.ids), sorted(ids))
        wizard.action_merge()
        self.assertEqual(len(partners.exists()), 3)

    def test_phone_formats_archived_and_addresses(self):
        one = self._partner('Uma Alpha', phone='+1 (555) 342-1980')
        two = self._partner('Vic Beta', phone='5553421980')
        archived = self._partner('Wes Gamma', phone='555.342.1980', active=False)
        address = self._partner('Uma Depot', parent_id=self._partner(
            'Xylo Works', is_company=True).id, type='delivery', phone='5553421980')
        everyone = one + two + archived + address
        self.assertEqual(set(self._scan(everyone)),
                         {('phone', frozenset((one + two).ids))})
        self.assertEqual(
            set(self._scan(everyone, include_archived=True, include_addresses=True)),
            {('phone', frozenset(everyone.ids))})
