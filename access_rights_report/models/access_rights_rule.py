# -*- coding: utf-8 -*-
# Part of access_rights_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from odoo import fields, models, tools
from odoo.tools import SQL

# The record rules side of the audit. In Odoo 20 a record rule is the domain of
# an ir.access record: on a permission (with a group) it says which records the
# group reaches; without a group it is a global restriction, AND-ed on top of all
# permissions. Permissions without a domain filter nothing and are not listed.
RULE_VIEW_SQL = """
    SELECT a.id                        AS id,
           a.id                        AS rule_id,
           a.name                      AS rule_name,
           a.model_id                  AS model_id,
           m.model                     AS model_name,
           m.transient                 AS is_wizard,
           a.domain                    AS domain_force,
           (a.group_id IS NULL)        AS is_global,
           a.active                    AS rule_active,
           a.group_id                  AS group_id,
           (a.operation LIKE '%r%')     AS perm_read,
           (a.operation LIKE '%u%')     AS perm_write,
           (a.operation LIKE '%c%')     AS perm_create,
           (a.operation LIKE '%d%')     AS perm_unlink,
           CAST(CASE WHEN a.group_id IS NULL THEN 0 ELSE 1 END AS integer) AS group_count,
           CAST(LENGTH(a.operation) AS integer)  AS perm_count,
           (CASE WHEN a.operation LIKE '%r%' THEN 'R' ELSE '-' END ||
            CASE WHEN a.operation LIKE '%u%' THEN 'W' ELSE '-' END ||
            CASE WHEN a.operation LIKE '%c%' THEN 'C' ELSE '-' END ||
            CASE WHEN a.operation LIKE '%d%' THEN 'D' ELSE '-' END)  AS rights_code
      FROM ir_access a
      JOIN ir_model m ON m.id = a.model_id
     WHERE TRIM(COALESCE(a.domain, '')) <> ''
"""


class AccessRightsRule(models.Model):
    _name = 'access.rights.rule'
    _description = 'Record Rules Report'
    _auto = False
    _rec_name = 'rule_name'
    _order = 'model_name, rule_name'

    rule_id = fields.Many2one(
        'ir.access', string='Record Rule', readonly=True,
        help='The ir.access record this line reports on.',
    )
    rule_name = fields.Char(
        string='Rule', readonly=True,
        help='Name of the record rule.',
    )
    model_id = fields.Many2one(
        'ir.model', string='Model', readonly=True,
        help='The model whose records the rule filters.',
    )
    model_name = fields.Char(
        string='Technical Model', readonly=True,
        help='Technical name of the model, for example res.partner.',
    )
    is_wizard = fields.Boolean(
        string='Wizard', readonly=True,
        help='Ticked for transient models (wizards).',
    )
    domain_force = fields.Text(
        string='Domain', readonly=True,
        help='The domain the rule forces on every query. Records outside it are '
             'invisible to the users the rule applies to.',
    )
    is_global = fields.Boolean(
        string='Global', readonly=True,
        help='Ticked when the rule carries no group. A global rule applies to '
             'every user and is combined with AND, so no group rule can widen it.',
    )
    rule_active = fields.Boolean(
        string='Active', readonly=True,
        help='Unticked rules are disabled and enforce nothing.',
    )
    group_id = fields.Many2one(
        'res.groups', string='Group', readonly=True,
        help='The group whose permission carries this domain. Permissions are '
             'combined with OR: a user holding several sees the union of their '
             'domains. Empty on a global rule.',
    )
    group_count = fields.Integer(
        string='# Groups', readonly=True, aggregator=False,
        help='1 when the rule belongs to a group, 0 when it is global.',
    )
    perm_read = fields.Boolean(
        string='Read', readonly=True, help='The rule filters read access.')
    perm_write = fields.Boolean(
        string='Write', readonly=True, help='The rule filters write access.')
    perm_create = fields.Boolean(
        string='Create', readonly=True, help='The rule filters record creation.')
    perm_unlink = fields.Boolean(
        string='Delete', readonly=True, help='The rule filters deletion.')
    perm_count = fields.Integer(
        string='Operations', readonly=True, aggregator=False,
        help='How many of the four operations the rule applies to, from 0 to 4.',
    )
    rights_code = fields.Char(
        string='Applies To', readonly=True,
        help='Compact form of the four operations, for example R--- or RWCD.',
    )

    def _view_sql(self):
        """SQL of the read-only view. Split out so the statement built in
        init() only ever interpolates ``self._`` members."""
        return RULE_VIEW_SQL

    def init(self):
        # Read-only database view. The module never writes to ir.access: the only
        # value interpolated into the statement is self._table, which comes from
        # _name, and no user input reaches this SQL.
        tools.drop_view_if_exists(self.env.cr, self._table)
        # the LIKE patterns hold % signs, so no parameters are passed
        self.env.cr.execute(SQL('CREATE VIEW %s AS (%s)' % (
            self._table, self._view_sql().replace('%', '%%'))))
