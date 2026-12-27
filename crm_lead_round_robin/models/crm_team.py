# -*- coding: utf-8 -*-
# Part of crm_lead_round_robin. License: LGPL-3.
from odoo import fields, models


class CrmTeam(models.Model):
    _inherit = 'crm.team'

    assignment_round_robin = fields.Boolean(
        string='Round Robin Assignment',
        default=False,
        help='When enabled, every new lead or opportunity created on this '
             'team without a salesperson is assigned to the team members in '
             'strict rotation. Leads that already have a salesperson are '
             'never touched.')
    rr_last_member_id = fields.Many2one(
        'res.users', string='Last Round-Robin Assignee',
        readonly=True, copy=False,
        help='The member who received the last round-robin assignment. '
             'The next lead goes to the following member in the rotation.')

    def _rr_candidates(self, company=None):
        """Team members who can take a lead of the given company, by id.

        Archived users are out, and so are members paused for assignment in
        Odoo itself ("skip/pause auto assignment" or a capacity of 0, 15.0+).

        crm.lead.user_id is check_company=True from 15.0 on: picking a member
        who is not allowed in the lead's company would make the whole lead
        creation fail with a ValidationError, so such members are skipped.
        """
        self.ensure_one()
        members = self.member_ids
        if 'crm.team.member' in self.env:
            memberships = self.env['crm.team.member'].sudo().search([
                ('crm_team_id', '=', self.id), ('active', '=', True)])
            # these fields come from crm and differ between versions
            if 'assignment_optout' in memberships._fields:
                memberships = memberships.filtered(
                    lambda m: not m.assignment_optout)
            if 'assignment_max' in memberships._fields:
                memberships = memberships.filtered(
                    lambda m: m.assignment_max > 0)
            members = memberships.mapped('user_id')
        members = members.filtered('active')
        if company:
            members = members.filtered(lambda user: company in user.company_ids)
        return members.sorted('id')

    def _rr_plan_assignees(self, count, company=None):
        """Return a list of ``count`` user ids in strict rotation and advance
        the stored pointer exactly once.

        Rotation order is the eligible members sorted by id; the first pick is
        the first member with a higher id than ``rr_last_member_id``, wrapping
        around, so the turn order holds when that member is archived, paused
        or removed. Returns an empty list when the team has no eligible
        member.

        The pointer is written with sudo(): salespeople may create leads
        without having write access on crm.team, and only this internal
        technical field is touched (never an access decision).
        """
        self.ensure_one()
        members = self._rr_candidates(company=company)
        if not members or count <= 0:
            return []
        member_ids = members.ids
        last_id = self.rr_last_member_id.id
        start = next((index for index, user_id in enumerate(member_ids)
                      if user_id > (last_id or 0)), 0)
        plan = [member_ids[(start + n) % len(member_ids)] for n in range(count)]
        self.sudo().write({'rr_last_member_id': plan[-1]})
        return plan
