# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSequenceGap(TransactionCase):

    def setUp(self):
        super().setUp()
        self.main = self.env.ref('base.main_company')
        self.other = self.env['res.company'].create({'name': 'Gap Test Branch'})
        self.third = self.env['res.company'].create({'name': 'Gap Test Third'})
        self.env.user.write({'company_ids': [(4, self.other.id), (4, self.third.id)]})

    def _partners(self, refs, company=None, **vals):
        return self.env['res.partner'].create([
            dict(vals, name='gap %s' % ref, ref=ref,
                 company_id=company.id if company else False)
            for ref in refs])

    def _scan(self, user=None, **vals):
        """Return the report and {first missing: (last, before, after, owner)}."""
        model = self.env['sequence.gap.report']
        if user:
            model = model.with_user(user)
        report = model.create(dict(vals, model_name='res.partner', field_name='ref'))
        report.action_scan()
        return report, {
            line.first_missing: (line.last_missing, line.previous_value,
                                 line.next_value, line.series_owner)
            for line in report.line_ids if 'GT' in line.first_missing}

    def test_series_and_restarts(self):
        # yearly and monthly restarts, two journals, first number not 1,
        # cancelled (archived) and draft ('/', empty) documents
        self._partners([
            'GTINV/2025/0007', 'GTINV/2025/0009', 'GTINV/2026/0001', 'GTINV/2026/0002',
            'GTBILL/2026/01/0004', 'GTBILL/2026/01/0006', 'GTBILL/2026/02/0001',
            'GTBILL/2026/02/0003', 'GTSO100', 'GTSO101', '/', ''])
        self._partners(['GTSO102'], active=False)
        self._partners(['GTSO104'])
        gaps = self._scan()[1]
        self.assertEqual(sorted(gaps), [
            'GTBILL/2026/01/0005', 'GTBILL/2026/02/0002', 'GTINV/2025/0008', 'GTSO103'])
        self.assertEqual(gaps['GTSO103'][1:3], ('GTSO102', 'GTSO104'))
        self.assertIn('GTSO102', self._scan(include_archived=False)[1])

    def test_suffix_of_a_sequence(self):
        self.env['ir.sequence'].create({
            'name': 'Gap suffix', 'prefix': 'GTX/', 'suffix': '/%(year)s', 'padding': 4})
        self.env['ir.sequence'].create({
            'name': 'Gap letters', 'prefix': 'GTY', 'suffix': '-R', 'padding': 3})
        self._partners(['GTX/0001/2025', 'GTX/0003/2025', 'GTX/0001/2026',
                        'GTX/0002/2026', 'GTY001-R', 'GTY004-R'])
        gaps = self._scan()[1]
        self.assertEqual(sorted(gaps), ['GTX/0002/2025', 'GTY002-R'])
        self.assertEqual(gaps['GTY002-R'][0], 'GTY003-R')

    def test_companies(self):
        # own numbering in each company: one does not fill the other's hole
        self._partners(['GTA1', 'GTA2', 'GTA4'], self.main)
        self._partners(['GTA1', 'GTA2', 'GTA3'], self.other)
        # one sequence shared by both companies: no gap at all
        self._partners(['GTS1', 'GTS3', 'GTS5'], self.main)
        self._partners(['GTS2', 'GTS4', 'GTS6'], self.other)
        gaps = self._scan()[1]
        self.assertEqual(sorted(gaps), ['GTA3'])
        self.assertEqual(gaps['GTA3'][3], self.main.name)

    def test_hidden_documents(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Gap auditor', 'login': 'gap_auditor',
            'company_id': self.main.id, 'company_ids': [(6, 0, [self.main.id])]})
        groups = 'group_ids' if 'group_ids' in user._fields else 'groups_id'
        user.write({groups: [(4, self.env.ref('base.group_erp_manager').id)]})
        self._partners(['GTH1', 'GTH5'], self.main)
        self._partners(['GTH2', 'GTH4', 'GTH7'], self.third)
        self._partners(['GTH8'], self.main)
        self._partners(['GTSECRET1', 'GTSECRET9'], self.third)
        report, gaps = self._scan(user)
        hidden = '(a document you may not read)'
        # 2, 4 and 7 exist: not gaps, not named; the unseen series is left out
        self.assertEqual(gaps, {
            'GTH3': ('GTH3', hidden, hidden, False),
            'GTH6': ('GTH6', 'GTH5', hidden, False)})
        texts = ' '.join(
            '%s %s %s' % (line.previous_value, line.next_value, line.prefix)
            for line in report.line_ids)
        for name in ('GTH2', 'GTH4', 'GTH7', 'GTSECRET'):
            self.assertNotIn(name, texts)
        with self.assertRaises(AccessError):
            self.env['sequence.gap.report'].with_user(user).create({
                'model_name': 'ir.mail_server', 'field_name': 'smtp_pass'}).action_scan()

    def test_journals_number_on_their_own(self):
        # journal entries need Accounting, so the split is checked directly
        entries = [(number, {'id': number, 'journal_id': journal}, str(number), 1)
                   for number, journal in ((1, (7, 'Sales')), (3, (7, 'Sales')),
                                           (2, (8, 'Branch sales')))]
        split = self.env['sequence.gap.report']._split_owners(entries, 'journal_id', True)
        self.assertEqual(
            [(name, [entry[0] for entry in owned]) for name, owned in split],
            [('Sales', [1, 3]), ('Branch sales', [2])])
