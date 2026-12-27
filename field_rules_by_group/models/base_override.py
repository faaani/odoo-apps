# -*- coding: utf-8 -*-
# Part of field_rules_by_group. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import json

from lxml import etree

from odoo import _, api, models, SUPERUSER_ID
from odoo.exceptions import AccessError

FLAGS = ('readonly', 'invisible', 'required')
LISTS = ('tree', 'list')
VIEWS = LISTS + ('form', 'kanban')
# marks the create() calls made by copy(); an object, so no RPC can forge it
COPYING = object()


class Base(models.AbstractModel):
    _inherit = 'base'

    def _field_group_rules(self):
        """Active field rules that apply to the current user on this model.

        Returns a (possibly empty) tuple of plain dicts. Must stay cheap for
        the common case of a model without rules: one ormcached lookup, no
        query. Superuser, sudo() flows and (by default) system administrators
        are exempt so that system automation and data repair always work. The
        rules themselves are never restricted, so a wrong rule can always be
        removed.
        """
        env = self.env
        if self._abstract or self._transient or self._name == 'field.group.rule':
            return ()
        if env.su or env.uid == SUPERUSER_ID:
            return ()
        if 'field.group.rule' not in env:
            return ()  # registry still loading this module
        rules = env['field.group.rule']._get_rules(self._name)
        if not rules:
            return ()
        is_admin = env.user.has_group('base.group_system')
        user_groups = set(env['field.group.rule']._get_user_group_ids(env.uid))
        matching = []
        for rule in rules:
            if is_admin and not rule['apply_to_admin']:
                continue
            if rule['groups'] and not user_groups.intersection(rule['groups']):
                continue
            matching.append(rule)
        return tuple(matching)

    def _field_group_rules_readonly(self):
        """{field name: rule name} of the fields this user may not write."""
        return {r['field']: r['name']
                for r in self._field_group_rules() if r['readonly']}

    # -- views ---------------------------------------------------------------

    def _field_group_rules_flags(self):
        flags_by_field = {}
        for rule in self._field_group_rules():
            merged = flags_by_field.setdefault(
                rule['field'], dict.fromkeys(FLAGS, False))
            for flag in FLAGS:
                merged[flag] = merged[flag] or rule[flag]
        for flags in flags_by_field.values():
            if flags['invisible']:
                # two separate rules merged into an unfillable field:
                # invisible wins, otherwise the form could never be saved
                flags['required'] = False
        return flags_by_field

    def _field_group_rules_set(self, node, flags, view_type):
        attributes = []
        if flags['invisible']:
            # in a list the whole column goes, not only the cell contents
            attributes.append(
                ('column_invisible' if view_type in LISTS else 'invisible', '1'))
        if flags['readonly'] and node.tag == 'field':
            attributes.append(('readonly', '1'))
            # force_save would send the value anyway and the save would fail
            node.attrib.pop('force_save', None)
        if flags['required'] and node.tag == 'field' and view_type != 'kanban':
            attributes.append(('required', '1'))
        # up to 16.0 the web client obeys the baked "modifiers" JSON, not
        # the bare attribute
        modifiers = json.loads(node.get('modifiers') or '{}')
        for name, value in attributes:
            node.set(name, value)
            modifiers[name] = True
        node.set('modifiers', json.dumps(modifiers))
        return bool(attributes)

    def _field_group_rules_stamp(self, node, view_type):
        """Apply this model's rules below ``node``, and the rules of the
        related models to the views embedded in their fields.
        Returns True when something changed.
        """
        flags_by_field = self._field_group_rules_flags()
        changed = False
        todo = [(child, view_type) for child in node]
        while todo:
            child, kind = todo.pop()
            if not isinstance(child.tag, str):
                continue  # comment
            if child.tag in VIEWS:
                kind = child.tag
            name = child.get('name')
            if child.tag == 'label':
                name = child.get('for')
            if child.tag in ('field', 'label') and name in flags_by_field:
                changed |= self._field_group_rules_set(
                    child, flags_by_field[name], kind)
            if child.tag in ('field', 'groupby') and len(child):
                field = self._fields.get(child.get('name'))
                if field is not None and field.relational:
                    changed |= self.env[field.comodel_name] \
                        ._field_group_rules_stamp(child, kind)
                    continue
            todo.extend((sub, kind) for sub in child)
        return changed

    def _field_group_rules_patch_arch(self, arch):
        """The patched arch string, or None when no rule touches it."""
        doc = etree.fromstring(arch)
        if doc.tag not in VIEWS or not self._field_group_rules_stamp(doc, doc.tag):
            return None
        return etree.tostring(doc, encoding='unicode')

    def _field_group_rules_patch_view(self, res):
        """fields_view_get() result: the arch plus the views embedded in the
        x2many fields, each with its own model.
        """
        res = dict(res)  # never mutate a dict super might share
        arch = self._field_group_rules_patch_arch(res['arch'])
        if arch is not None:
            res['arch'] = arch
        fields = dict(res.get('fields') or {})
        for name, info in fields.items():
            field = self._fields.get(name)
            if info.get('views') and field is not None and field.relational:
                comodel = self.env[field.comodel_name]
                fields[name] = dict(info, views={
                    kind: comodel._field_group_rules_patch_view(view)
                    for kind, view in info['views'].items()})
        if fields:
            res['fields'] = fields
        return res

    @api.model
    def fields_view_get(self, view_id=None, view_type='form', toolbar=False,
                        submenu=False):
        res = super(Base, self).fields_view_get(
            view_id=view_id, view_type=view_type, toolbar=toolbar,
            submenu=submenu)
        if (self.env.su or 'field.group.rule' not in self.env
                or not self.env['field.group.rule']._get_ruled_models()):
            return res
        return self._field_group_rules_patch_view(res)

    def _field_group_rules_is_default(self, field_name, value):
        """True if a new record would get this value anyway (or is empty)."""
        field = self._fields.get(field_name)
        if field is None:
            return False
        if field.type in ('one2many', 'many2many'):
            return not value or all(
                command[0] == 5 or (command[0] == 6 and not command[2])
                for command in value)
        default = self.default_get([field_name]).get(field_name)
        if not default:
            return not value
        return value == default

    def _field_group_rules_check_vals(self, vals_list, creating=False):
        """Server-side enforcement of read-only rules (RPC-proof).

        Invisible and required are view-level concerns and are deliberately
        not enforced here (documented limitation).
        """
        readonly = self._field_group_rules_readonly()
        if not readonly:
            return
        for vals in vals_list:
            if not isinstance(vals, dict):
                continue
            for field_name, value in vals.items():
                if field_name not in readonly:
                    continue
                if creating and self._field_group_rules_is_default(field_name, value):
                    continue
                raise AccessError(_(
                    'The field "%(field)s" on %(model)s is read-only for '
                    'you (field rule: %(rule)s). Ask an administrator to '
                    'change it or to adjust the rule.'
                ) % {'field': field_name,
                     'model': self._description or self._name,
                     'rule': readonly[field_name]})

    def _field_group_rules_without_defaults(self):
        """Drop ``default_<field>`` context keys of read-only fields: they
        would set the value without it ever being passed to create().
        """
        keys = {'default_%s' % name
                for name in self._field_group_rules_readonly()}
        if not keys.intersection(self.env.context):
            return self
        return self.with_context({
            key: value for key, value in self.env.context.items()
            if key not in keys})

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('field_rules_copy') is not COPYING:
            self = self._field_group_rules_without_defaults()
            self._field_group_rules_check_vals(vals_list, creating=True)
        return super(Base, self).create(vals_list)

    def write(self, vals):
        self._field_group_rules_check_vals([vals])
        return super(Base, self).write(vals)

    def copy(self, default=None):
        """Duplicating takes the values over from the original, which is
        allowed; choosing another value for a read-only field is not.
        """
        if not self._field_group_rules_readonly():
            return super(Base, self).copy(default)
        self._field_group_rules_check_vals([default or {}])
        records = self._field_group_rules_without_defaults().with_context(
            field_rules_copy=COPYING)
        return super(Base, records).copy(default).with_context(self.env.context)
