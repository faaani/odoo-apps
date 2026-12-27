# -*- coding: utf-8 -*-
# Part of record_rule_tester. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
"""What differs between Odoo series: here ``ir.rule`` (14.0 - 19.0)."""

RULE_MODEL = 'ir.rule'
# whether ir.attachment checks the linked document only in its own check()
ATTACHMENT_CHECK = False


def parents(model):
    """The ``_inherits`` parents whose rules Odoo applies to ``model`` too."""
    return [(name, field) for name, field in model._inherits.items()
            if model._fields[field].store]


def applicable_rules(env, model_name, operation):
    """Rules of ``model_name`` itself that Odoo applies to ``env``'s user."""
    return env[RULE_MODEL]._get_rules(model_name, mode=operation).ids


def failing_rules(env, records, operation):
    """Odoo's own blame routine, the one behind its AccessError messages."""
    return env[RULE_MODEL]._get_failing(records, mode=operation).ids


def rule_info(rule):
    return {
        'name': rule.name,
        'groups': rule.groups,
        'domain': rule.domain_force or '[]',
        'perm_read': rule.perm_read,
        'perm_write': rule.perm_write,
        'perm_create': rule.perm_create,
        'perm_unlink': rule.perm_unlink,
    }
