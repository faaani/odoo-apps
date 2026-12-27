# -*- coding: utf-8 -*-
# Part of global_default_saved_filter. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import ast
import json
import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import mute_logger
from odoo.tools.safe_eval import dateutil, datetime, safe_eval, time

_logger = logging.getLogger(__name__)


class IrFilters(models.Model):
    _inherit = 'ir.filters'

    global_default = fields.Boolean(
        string='Default for All Users',
        default=False,
        copy=False,  # a duplicate must not silently take the default over
        help='Apply this shared filter by default for every user who has not '
             'chosen a personal default filter. A personal default always '
             'wins over this one. Only a shared filter can carry the flag, '
             'and only administrators (Access Rights) may set it, or change '
             'or delete a filter that has it.',
    )

    def _check_global_default_manager(self):
        """Changing a company-wide default is an administrative act. Core lets
        every internal user edit and delete any shared filter, so without this
        gate anybody could hijack, rewrite or drop everyone's default."""
        if self.env.su or self.env.user.has_group('base.group_erp_manager'):
            return
        raise AccessError(_(
            'Only administrators with access-rights management privileges '
            'may change the default filter for all users.'))

    def _global_default_shared_domain(self):
        """A filter is shared when it targets no specific user. 19.0 replaced
        user_id (m2o) with user_ids (m2m)."""
        if 'user_ids' in self._fields:
            return [('user_ids', '=', False)]
        return [('user_id', '=', False)]

    def _check_global_default_shared(self):
        """global_default only means something on a SHARED filter: get_filters
        never surfaces a personal filter to anybody else, so allowing the flag
        on an owned filter would demote the real company-wide default in
        exchange for nothing."""
        for record in self:
            owner = record.user_ids if 'user_ids' in self._fields else record.user_id
            if owner:
                raise ValidationError(_(
                    'Only a shared filter (one that belongs to no specific '
                    'user) can be made the default for all users.'))

    def _unset_sibling_global_defaults(self):
        """Only one global default per (model, action): mirror core's handling
        of personal defaults so flagging a new filter silently demotes the old
        one instead of being ignored because of the id tie-break.

        INVARIANT: this method writes other users' filters under sudo(), which
        is safe ONLY because every caller has already passed
        _check_global_default_manager() on the *stored* value (not on the
        caller-supplied vals, which a context default can bypass) — the actor
        is a vetted ERP manager, so demoting siblings is a privileged,
        deliberate act. The search is scoped to shared filters for the same
        action so a personal filter can never demote the company default."""
        for record in self.filtered('global_default'):
            if not record.global_default:
                continue  # demoted by an earlier record of this same batch
            domain = [
                ('id', '!=', record.id),
                ('model_id', '=', record.model_id),
                ('action_id', '=', record.action_id.id),
                ('global_default', '=', True),
            ] + self._global_default_shared_domain()
            # 18.0/19.0 made the embedded action part of a filter's identity
            if 'embedded_action_id' in self._fields:
                domain.append(
                    ('embedded_action_id', '=', record.embedded_action_id.id))
            if 'embedded_parent_res_id' in self._fields:
                domain.append(
                    ('embedded_parent_res_id', '=', record.embedded_parent_res_id))
            siblings = self.sudo().search(domain)
            if siblings:
                siblings.write({'global_default': False})

    @api.model_create_multi
    def create(self, vals_list):
        records = super(IrFilters, self).create(vals_list)
        # Check the STORED value, never the incoming vals: default_global_default
        # in the context (or an ir.default) sets the field without ever
        # appearing in vals_list, which would bypass a vals-based guard.
        flagged = records.filtered('global_default')
        if flagged:
            self._check_global_default_manager()
            flagged._check_global_default_shared()
        records._unset_sibling_global_defaults()
        return records

    def write(self, vals):
        # any change to a flagged filter (domain, name, sharing, archiving...)
        # changes what everybody sees, not only ticking or unticking the box
        if vals.get('global_default') or any(self.sudo().mapped('global_default')):
            self._check_global_default_manager()
        res = super(IrFilters, self).write(vals)
        if {'global_default', 'user_id', 'user_ids'} & set(vals):
            self.filtered('global_default')._check_global_default_shared()
        if vals.get('global_default'):
            self._unset_sibling_global_defaults()
        return res

    def unlink(self):
        if any(self.sudo().mapped('global_default')):
            self._check_global_default_manager()
        return super(IrFilters, self).unlink()

    def _global_default_fields_exist(self, model, paths):
        """True if every field path exists and the current user may use it."""
        for path in paths:
            current = self.env[model]
            for name in path.split('.'):
                if name not in current.fields_get([name], attributes=['type']):
                    return False
                field = current._fields[name]
                if not field.relational:
                    break  # date part, property: nothing more to follow
                current = self.env[field.comodel_name]
        return True

    def _global_default_is_usable(self):
        """A default is applied without anybody clicking it, so a filter that
        fails (field removed with a module, typo, no access) would block the
        screen for everyone. Such a filter is not applied."""
        self.ensure_one()
        model = self.model_id
        if model not in self.env:
            return False
        tree = ast.parse((self.domain or '[]').strip(), mode='eval')
        paths = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.Tuple, ast.List)) and len(node.elts) == 3:
                left, operator = (getattr(e, 'value', getattr(e, 's', None))
                                  for e in node.elts[:2])
                if isinstance(left, str) and isinstance(operator, str) and (
                        operator.endswith(('like', '=', '<', '>', 'in', '_of', 'any'))):
                    paths.append(left)
        companies = self.env.companies.ids
        names = {
            'uid': self.env.uid,
            'context_today': lambda: fields.Date.context_today(self),
            'datetime': datetime,
            'relativedelta': dateutil.relativedelta.relativedelta,
            'time': time,
            'allowed_company_ids': companies,
            'current_company_id': self.env.company.id,
        }
        context = safe_eval((self.context or '{}').strip(), dict(names))
        groups = []
        for key in ('group_by', 'pivot_row_groupby', 'pivot_column_groupby', 'graph_groupbys'):
            value = context.get(key) or []
            groups += [value] if isinstance(value, str) else value
        paths += [group.split(':')[0] for group in groups]
        paths += [term.split()[0].lstrip('-') for term in json.loads(self.sort or '[]')]
        if not self._global_default_fields_exist(model, paths):
            return False
        try:
            domain = safe_eval((self.domain or '[]').strip(), dict(names))
        except Exception:  # noqa: BLE001
            # expressions only the web client knows, e.g. to_utc(): the field
            # names are already checked above
            return True
        # try it as the current user, to catch wrong operators and values
        with mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            self.env[model].search(domain, limit=1, order='id')
        return True

    @api.model
    def get_filters(self, model, *args, **kwargs):
        """Mark the shared global-default filter as default for users who have
        no personal default. Core forbids is_default on shared filters at the
        constraint level, so this is resolved at read time instead of stored.

        Signature uses *args/**kwargs: 19.0 added embedded-action parameters.
        """
        res = super(IrFilters, self).get_filters(model, *args, **kwargs)
        try:
            if any(f.get('is_default') for f in res):
                return res  # personal default wins, never override it
            # 19.0 replaced user_id (m2o) with user_ids (m2m); a filter is
            # shared when it targets no specific user in either shape
            shared_ids = [f['id'] for f in res
                          if not f.get('user_id') and not f.get('user_ids')]
            if not shared_ids:
                return res
            # a default made for this menu beats one for all menus
            candidates = self.sudo().browse(shared_ids).filtered(
                'global_default').sorted(lambda r: (not r.action_id, r.id))
            for candidate in candidates:
                try:
                    # as the current user, not sudo
                    usable = self.browse(candidate.id)._global_default_is_usable()
                except Exception:  # noqa: BLE001
                    usable = False
                if not usable:
                    _logger.warning(
                        'Default filter %s is broken or not allowed for user %s: not applied.',
                        candidate.id, self.env.uid)
                    continue
                for f in res:
                    if f['id'] == candidate.id:
                        f['is_default'] = True
                break
        except Exception:  # noqa: BLE001 — a broken favorite must not break views
            _logger.exception('global_default_saved_filter: get_filters post-processing failed.')
        return res
