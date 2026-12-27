# -*- coding: utf-8 -*-
# Part of record_rule_tester. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
"""What differs between Odoo series: here ``ir.access`` (20.0).

20.0 has no ``ir.rule`` and no ``ir.model.access`` any more. An ``ir.access``
line with a group grants operations (optionally limited by a domain); a line
without a group restricts everybody.
"""
from odoo.addons.base.models.ir_access import IN_SELECTION

RULE_MODEL = 'ir.access'
# whether ir.attachment checks the linked document only in its own check()
ATTACHMENT_CHECK = False


def parents(model):
    """The ``_inherits`` parents whose access Odoo applies to ``model`` too."""
    if not model._check_inherits_access:
        return []
    return list(model._inherits.items())


def applicable_rules(env, model_name, operation):
    """Access lines of ``model_name`` itself that Odoo applies to the user."""
    if env.su:
        return []
    group_ids = set(env.user._get_group_ids())
    lines = env[RULE_MODEL].sudo().search(
        [('model_id.model', '=', model_name), ('active', '=', True)])
    return [line.id for line in lines
            if line.operation in IN_SELECTION[operation]
            and (not line.group_id or line.group_id.id in group_ids)]


def failing_rules(env, records, operation):
    """Odoo's own blame routine, the one behind its AccessError messages."""
    return env[RULE_MODEL]._get_failed_accesses(records, operation).ids


def rule_info(rule):
    return {
        'name': rule.name,
        'groups': rule.group_id,
        'domain': rule.domain or '[]',
        'perm_read': rule.operation in IN_SELECTION['read'],
        'perm_write': rule.operation in IN_SELECTION['write'],
        'perm_create': rule.operation in IN_SELECTION['create'],
        'perm_unlink': rule.operation in IN_SELECTION['unlink'],
    }
