# -*- coding: utf-8 -*-
# Part of crm_lead_round_robin. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged

from ..models import crm_lead


@tagged('post_install', '-at_install')
class TestRoundRobin(TransactionCase):

    def setUp(self):
        super(TestRoundRobin, self).setUp()
        self.ann, self.bob, self.cat = [
            new_test_user(self.env, 'rr_%s' % name,
                          'sales_team.group_sale_salesman')
            for name in ('ann', 'bob', 'cat')]
        self.users = self.ann | self.bob | self.cat
        self.team = self.env['crm.team'].create({
            'name': 'Round robin test',
            'company_id': False,
            'member_ids': [(6, 0, self.users.ids)],
            'assignment_round_robin': True,
        })

    def _leads(self, count, **vals):
        return self.env['crm.lead'].create([
            dict({'name': 'Lead %s' % n, 'team_id': self.team.id}, **vals)
            for n in range(count)])

    def _owners(self, leads):
        return [lead.user_id for lead in leads]

    def _waiting(self, count, **vals):
        """Unassigned leads that only the catch-up job will see."""
        self.team.assignment_round_robin = False
        leads = self._leads(count, user_id=False, **vals)
        self.team.assignment_round_robin = True
        return leads

    def _pause(self, user):
        member = self.env['crm.team.member'].search([
            ('crm_team_id', '=', self.team.id), ('user_id', '=', user.id)])
        if 'assignment_optout' in member._fields:
            member.assignment_optout = True
        else:
            member.assignment_max = 0

    def test_turns_are_shared_equally(self):
        a, b, c = self.ann, self.bob, self.cat
        # one batch, then one by one, then the catch-up job: one rotation
        self.assertEqual(self._owners(self._leads(4)), [a, b, c, a])
        self.assertEqual(self._owners(self._leads(1) + self._leads(1)), [b, c])
        waiting = self._waiting(3)
        self.env['crm.lead']._cron_rr_assign_leads()
        self.assertEqual(self._owners(waiting), [a, b, c])

    def test_archived_member_gets_nothing_and_order_holds(self):
        self._leads(2)  # ann, bob: cat is next
        self.bob.active = False
        self.assertEqual(self._owners(self._leads(4)),
                         [self.cat, self.ann, self.cat, self.ann])
        waiting = self._waiting(2)
        self.env['crm.lead']._cron_rr_assign_leads()
        self.assertEqual(self._owners(waiting), [self.cat, self.ann])

    def test_paused_member_gets_nothing(self):
        self._leads(2)
        self._pause(self.bob)
        self.assertEqual(self._owners(self._leads(3)),
                         [self.cat, self.ann, self.cat])
        waiting = self._waiting(2)
        self.env['crm.lead']._cron_rr_assign_leads()
        self.assertEqual(self._owners(waiting), [self.ann, self.cat])

    def test_nobody_available(self):
        for user in self.users:
            self._pause(user)
        waiting = self._waiting(1)
        self.env['crm.lead']._cron_rr_assign_leads()
        self.assertFalse(waiting.user_id)

    def test_existing_salesperson_is_kept(self):
        given = self._leads(2, user_id=self.cat.id)
        preset = self.env['crm.lead'].with_context(
            default_user_id=self.cat.id).create(
                {'name': 'From context', 'team_id': self.team.id})
        self.env['crm.lead']._cron_rr_assign_leads()
        self.assertEqual(self._owners(given + preset), [self.cat] * 3)
        self.assertFalse(self.team.rr_last_member_id, 'no turn was used')

    def test_other_company_leads_do_not_block_the_job(self):
        company = self.env['res.company'].create({'name': 'RR other company'})
        partner = self.env['res.partner'].create(
            {'name': 'RR customer', 'company_id': company.id})
        foreign = self._waiting(1, partner_id=partner.id)
        self.assertEqual(foreign.company_id, company)
        waiting = self._waiting(1)
        self.env['crm.team'].search([('id', '!=', self.team.id)]).write(
            {'assignment_round_robin': False})
        with patch.object(crm_lead, 'RR_CRON_BATCH', 1):
            self.env['crm.lead']._cron_rr_assign_leads()
        self.assertEqual(waiting.user_id, self.ann)
        self.assertFalse(foreign.user_id)
