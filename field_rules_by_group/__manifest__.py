# -*- coding: utf-8 -*-
# Part of field_rules_by_group. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
{
    'name': 'Field Rules by Group',
    'version': '19.0.1.0.1',
    'summary': 'Make any field read-only, invisible or required per user group - no Studio, no code.',
    'description': """
Every Odoo project hits the same request: "this field must be read-only for
regular users", "tidy this form for that team", "make the reference
mandatory for the accounting team". Out of the box that means editing XML
views or buying Studio.

This module adds a simple rule table instead: pick a model, pick a field,
pick the user groups, tick read-only / invisible / required. The rule is
applied to the forms, lists and kanban cards of that model for the matching
users. Read-only is also enforced by the server: API writes, creates and
imports are refused.

Invisible and required act on screens only. Invisible is not an access control:
the value can still be read through the API and exports. Rules never apply to
system administrators unless a rule explicitly opts in, and the rules
themselves can never be restricted. Writes made through sudo are not blocked.
""",
    'author': 'Adminwell',
    'website': 'https://apps.odoo.com/apps/modules/browse?author=Adminwell',
    'category': 'Technical',
    'license': 'LGPL-3',
    'support': 'f.ashraf.dev1@gmail.com',
    'depends': ['base'],
    'data': [
        'security/ir.model.access.csv',
        'views/field_group_rule_views.xml',
    ],
    'images': ['static/description/banner.png'],
    'installable': True,
    'application': False,
    'auto_install': False,
}
