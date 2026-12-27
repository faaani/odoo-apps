# -*- coding: utf-8 -*-
# Part of record_rule_tester. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import logging

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import compat

_logger = logging.getLogger(__name__)

# A count is always taken with a LIMIT: "how many orders can this user see?"
# must stay a cheap question even on a table with millions of rows. The wizard
# shows the cap and flags a count that reached it, so a capped figure is never
# read as an exact one.
DEFAULT_COUNT_LIMIT = 10000
MAX_COUNT_LIMIT = 200000
# records checked per query when counting writable / deletable ones
COUNT_BATCH = 1000

OPERATIONS = (
    ('read', 'Read'),
    ('write', 'Write'),
    ('create', 'Create'),
    ('unlink', 'Delete'),
)
OPERATION_SEQUENCE = {'read': 10, 'write': 20, 'create': 30, 'unlink': 40}


def model_has_permission(model, operation):
    """Model-level access (ir.model.access) for ``model``'s user, as a boolean.

    18.0 replaced ``check_access_rights`` with ``has_access``; on an empty
    recordset both answer the same question: may this user perform *operation*
    on the model at all, record rules aside.
    """
    if hasattr(model, 'has_access'):  # 18.0+
        return model.has_access(operation)
    return model.check_access_rights(operation, raise_exception=False)


def record_allowed(records, operation):
    """Would Odoo let ``records``'s user perform ``operation`` on them?"""
    try:
        if hasattr(records, 'has_access'):  # 18.0+
            if not records.has_access(operation):
                return False
        else:
            records.check_access_rights(operation)
            records.check_access_rule(operation)
        if checks_attachment_apart(records):
            records.check(operation)
    except AccessError:
        return False
    return True


def checks_attachment_apart(model):
    """Up to 18.0 attachments check the linked document in their own method."""
    return compat.ATTACHMENT_CHECK and model._name == 'ir.attachment'


def filter_allowed(records, operation):
    """The part of ``records`` their user may perform ``operation`` on."""
    if hasattr(records, '_filtered_access'):  # 18.0+
        return records._filtered_access(operation)
    return records._filter_access_rules(operation)


def has_own_checks(model):
    """Models that check more than what the Write / Delete counts apply."""
    return checks_attachment_apart(model) or (
        not hasattr(model, 'has_access')
        and type(model).check_access_rule is not models.BaseModel.check_access_rule)


def user_groups(user):
    """Every group ``user`` belongs to, implied groups included.

    14.0-18.0 flatten implied groups into ``groups_id`` when the user is saved;
    19.0 splits the direct links (``group_ids``) from the transitive closure
    (``all_group_ids``), so the closure is preferred when it exists.
    """
    for fname in ('all_group_ids', 'groups_id', 'group_ids'):
        if fname in user._fields:
            return user[fname]
    return user.env['res.groups'].browse()


class RecordRuleTester(models.TransientModel):
    _name = 'record.rule.tester'
    _description = 'Record Rule Tester'

    # _rec_name falls back to this field, so the breadcrumb reads
    # "Marie Duval on res.partner" instead of "record.rule.tester,1"
    name = fields.Char(string='Test', compute='_compute_name')

    user_id = fields.Many2one(
        'res.users', string='User', required=True, ondelete='cascade',
        default=lambda self: self.env.user,
        help='The user whose access is being tested. Nothing is ever done in '
             'this user name: the tester only runs read-only searches as them.',
    )
    model_id = fields.Many2one(
        'ir.model', string='Model', required=True, ondelete='cascade',
        help='The model to test, for example Sales Order (sale.order).',
    )
    model_name = fields.Char(
        related='model_id.model', string='Technical Model', readonly=True)
    record_id = fields.Integer(
        string='Record ID',
        help='Optional. The database id of one specific record. Leave it at 0 '
             'to test the model only; fill it in to get a verdict on whether '
             'this user can read that exact record, and which rule hides it.',
    )
    count_limit = fields.Integer(
        string='Count Cap', required=True, default=DEFAULT_COUNT_LIMIT,
        help='Counts stop at this many records so that testing a huge model '
             'stays fast. A count that reached the cap is flagged as capped.',
    )

    state = fields.Selection(
        [('draft', 'Not Run'), ('done', 'Done')],
        string='Status', default='draft', readonly=True)

    # ------------------------------------------------------------- results ---
    access_state = fields.Selection(
        [('unknown', 'Not run'), ('ok', 'Has access'), ('no_access', 'No access')],
        string='Model Access', default='unknown', readonly=True,
        help='Whether an access control line grants this user read on the '
             'model. Without one, record rules never even get a say.',
    )
    access_message = fields.Text(string='Access Summary', readonly=True)
    readable_count = fields.Integer(
        string='Readable Records', readonly=True,
        help='How many records of this model the user can read, obtained by '
             'running the search as that user.',
    )
    reference_count = fields.Integer(
        string='Your Own Readable Records', readonly=True,
        help='How many records YOU, the administrator running this test, can '
             'read - same model, same cap, and likewise with every company you '
             'are allowed to access enabled. It is a comparison figure, not a '
             'database total: your own record rules apply to it too.',
    )
    counts_capped = fields.Boolean(
        string='Counts Capped', readonly=True,
        help='Ticked when at least one count stopped at the cap, so the real '
             'number is that value or more.',
    )
    company_names = fields.Char(
        string='Companies Used', readonly=True,
        help='The companies enabled while evaluating, which is every company '
             'the tested user is allowed to access. Multi-company record rules '
             'are evaluated against exactly these.',
    )
    global_rule_count = fields.Integer(string='Global Rules', readonly=True)
    group_rule_count = fields.Integer(string='Group Rules', readonly=True)

    record_verdict = fields.Selection(
        [('not_tested', 'No record tested'),
         ('allowed', 'Can read this record'),
         ('denied', 'Cannot read this record'),
         ('missing', 'No such record'),
         ('no_access', 'No access to this model')],
        string='Verdict', default='not_tested', readonly=True)
    record_message = fields.Text(string='Verdict Detail', readonly=True)
    warning = fields.Text(string='Notes', readonly=True)

    op_ids = fields.One2many(
        'record.rule.tester.op', 'tester_id', string='Operations', readonly=True)
    rule_ids = fields.One2many(
        'record.rule.tester.rule', 'tester_id', string='Applicable Rules',
        readonly=True)

    @api.depends('user_id', 'model_id')
    def _compute_name(self):
        for tester in self:
            if tester.user_id and tester.model_id:
                tester.name = _('%(user)s on %(model)s',
                                user=tester.user_id.display_name,
                                model=tester.model_id.model)
            else:
                tester.name = _('Record Rule Tester')

    @api.constrains('count_limit')
    def _check_count_limit(self):
        for tester in self:
            if not 1 <= tester.count_limit <= MAX_COUNT_LIMIT:
                raise ValidationError(_(
                    'The count cap must be between 1 and %s.', MAX_COUNT_LIMIT))

    # ------------------------------------------------------------- helpers ---
    def _check_operator(self):
        """Only a Settings administrator may ask about somebody else's access.

        security/ir.model.access.csv already restricts the three models to
        base.group_system; this is the second lock, on the method itself.
        """
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_(
                'The Record Rule Tester is reserved to Settings administrators.'))

    def _target_context(self):
        """Context to evaluate the tested user's access in.

        Everything that would leak the operator's own session into the tested
        user's evaluation is dropped. ``allowed_company_ids`` above all: left
        in, the counts would be taken in the operator's companies, and reading
        it as another user raises "Access to unauthorized or invalid
        companies". Without it Odoo falls back on the tested user's own
        companies, which is what we want. ``active_test`` is forced off so an
        archived record is never mistaken for a record a rule hides.
        """
        dropped = ('allowed_company_ids', 'active_test', 'active_id',
                   'active_ids', 'active_model', 'params')
        ctx = {
            key: value for key, value in self.env.context.items()
            if key not in dropped
            and not key.startswith('default_')
            and not key.startswith('search_default_')
        }
        ctx['active_test'] = False
        return ctx

    def _target_model(self):
        """The model to test, checked to be something that holds records."""
        model_name = self.model_id.model
        if model_name not in self.env:
            raise UserError(_(
                'The model %s is not in this database registry: the module '
                'defining it is probably not installed.', model_name))
        model = self.env[model_name]
        if model._abstract:
            raise UserError(_(
                '%s is an abstract model. It stores no records, so there is '
                'nothing to count or to test.', model_name))
        return model

    def _capped_count(self, model, domain, cap):
        """Records matching ``domain``, never walking past ``cap``.

        ``search_count(limit=...)`` only exists from 16.0, so the LIMIT goes on
        the search itself - one query either way.
        """
        return len(model.search(domain, limit=cap))

    def _collect_notes(self, model, user, cap):
        notes = []
        if user.id == SUPERUSER_ID:
            notes.append(str(_(
                '%s is the superuser: it bypasses every access right and every '
                'record rule, so these figures are not a meaningful '
                'restriction test. Test a real user instead.',
                user.display_name)))
        if not user.active:
            notes.append(str(_('This user is archived and cannot log in.')))
        if getattr(model, '_transient', False):
            notes.append(str(_(
                '%s is a wizard (transient) model. Its records are short-lived '
                'and deleted by the vacuum job.', model._name)))
        if compat.parents(model):
            notes.append(str(_(
                '%(model)s delegates to %(parents)s through _inherits. Odoo '
                'applies the rules of those parent models too, so they are '
                'listed here with the parent model in the Model column.',
                model=model._name, parents=', '.join(
                    sorted(name for name, _field in compat.parents(model))))))
        if has_own_checks(model):
            notes.append(str(_(
                '%s also has access checks of its own in Python. The verdict '
                'on a Record ID includes them; the Write and Delete counts '
                'only apply the record rules.', model._name)))
        notes.append(str(_(
            'Rule domains are listed exactly as stored, so expressions such as '
            'user.company_id are not expanded. What matters is the evaluated '
            'result: the counts and the verdict are produced by really running '
            'the searches as %s.', user.display_name)))
        notes.append(str(_(
            'Counts stop at %s records, and archived records are included.',
            cap)))
        return notes

    # ---------------------------------------------------------- evaluation ---
    def _rule_chain(self, target_env, model_name, operation, seen=None):
        """``[(model, rule id)]`` of the model and of its _inherits parents."""
        seen = set() if seen is None else seen
        if model_name in seen:
            return []
        seen.add(model_name)
        result = [(model_name, rule_id) for rule_id in compat.applicable_rules(
            target_env, model_name, operation)]
        for parent, _field in compat.parents(target_env[model_name]):
            result += self._rule_chain(target_env, parent, operation, seen)
        return result

    def _failing_chain(self, target_env, records, operation):
        """Ids of the rules, parents included, that refuse ``records``."""
        ids = list(compat.failing_rules(target_env, records, operation))
        for parent, field in compat.parents(records):
            parent_ids = records.sudo().mapped(field).ids
            if parent_ids:
                ids += self._failing_chain(
                    target_env, target_env[parent].browse(parent_ids), operation)
        return ids

    def _evaluate_operation(self, target, model_name, operation, cap, readable):
        """One operation, as a dict. Never raises: a denied model is a result.

        Every evaluation runs inside a savepoint so that a refused query, or a
        record rule whose domain is broken, leaves the cursor usable.
        ``readable`` is the list of ids the read search returned (or None).
        """
        result = {
            'operation': operation,
            'sequence': OPERATION_SEQUENCE[operation],
            'acl_allowed': False,
            'rule_count': 0,
            'countable': operation != 'create',
            'record_count': 0,
            'capped': False,
            'note': '',
        }
        try:
            with self.env.cr.savepoint():
                result['acl_allowed'] = model_has_permission(target, operation)
                result['rule_count'] = len(
                    self._rule_chain(target.env, model_name, operation))
        except AccessError as error:
            result['countable'] = False
            result['note'] = str(_('No access: %s', error))
            return result, None

        if not result['acl_allowed']:
            result['countable'] = False
            result['note'] = str(_(
                'No access control line grants this operation on %s, so the '
                'user cannot perform it on any record and the record rules '
                'below never apply to it.', model_name))
            return result, None

        if operation == 'create':
            result['note'] = str(_(
                'Create rules are checked against the values of a NEW record, '
                'so there is no set of existing records to count.'))
            return result, None

        found = None
        try:
            with self.env.cr.savepoint():
                if operation == 'read':
                    found = target.search([], limit=cap).ids
                    result['record_count'] = len(found)
                elif readable is None:
                    # read is denied: nothing the user can both see and change
                    result['record_count'] = 0
                else:
                    # the same check Odoo makes before writing or deleting
                    for start in range(0, len(readable), COUNT_BATCH):
                        batch = target.browse(readable[start:start + COUNT_BATCH])
                        result['record_count'] += len(
                            filter_allowed(batch, operation))
        except AccessError as error:
            result['countable'] = False
            result['note'] = str(_('No access: %s', error))
            return result, None
        except Exception as error:  # pylint: disable=broad-except
            # A record rule domain is administrator-authored Python evaluated
            # by safe_eval; a broken one can raise almost anything. Surfacing
            # that is the whole point of this tool, so it must not escape as a
            # red traceback in the client.
            _logger.warning(
                'record_rule_tester: %s count failed on %s: %s',
                operation, model_name, error)
            result['countable'] = False
            result['note'] = str(_(
                'The count could not be taken: %s. This usually means a record '
                'rule on this model has an invalid domain.', error))
            return result, None

        seen = found if operation == 'read' else readable
        result['capped'] = seen is not None and len(seen) >= cap
        if result['capped']:
            result['note'] = str(_(
                'Capped: only the first %s readable records were counted.', cap))
        elif operation != 'read':
            result['note'] = str(_(
                'Records the user can both see and %s.', operation))
        return result, found

    def _evaluate_record(self, target, model, op_results):
        """Verdict on one record id for read, write and delete.

        Fills ``record_result`` and ``blocked_by`` on the operation results and
        returns the values of the verdict plus the ids of the blocking rules.
        """
        model_name = model._name
        record_id = self.record_id
        for result in op_results:
            result['record_result'] = 'na'
            result['blocked_by'] = ''
        if record_id <= 0:
            return {
                'record_verdict': 'not_tested',
                'record_message': str(_(
                    'Fill in a Record ID to get a verdict on one specific '
                    'record.')),
            }, []
        # exists() is a plain SELECT on the table: it answers "is there such a
        # row" without consulting access rights, which is exactly what tells
        # "no such record" apart from "the user cannot see it".
        if not model.browse(record_id).exists():
            return {
                'record_verdict': 'missing',
                'record_message': str(_(
                    'There is no %(model)s with id %(record)s in the database, '
                    'so no record rule is involved.',
                    model=model_name, record=record_id)),
            }, []

        user = self.user_id
        env = target.env
        # The browser starts with only the default company switched on.
        default_env = None
        if len(user.sudo().company_ids) > 1 and user.id != SUPERUSER_ID:
            default_env = self.env(user=user.id, su=False, context=dict(
                env.context, allowed_company_ids=[user.sudo().company_id.id]))
        blocking = []
        answers = {}
        for result in op_results:
            operation = result['operation']
            if operation == 'create':
                continue
            try:
                with self.env.cr.savepoint():
                    record = target.browse(record_id)
                    allowed = record_allowed(record, operation)
                    failing = []
                    if not allowed and result['acl_allowed']:
                        failing = self._failing_chain(env, record, operation)
                    narrower = (
                        allowed and default_env is not None
                        and not record_allowed(
                            default_env[model_name].browse(record_id), operation))
            except Exception as error:  # pylint: disable=broad-except
                _logger.warning(
                    'record_rule_tester: could not test %s on %s#%s: %s',
                    operation, model_name, record_id, error)
                result['blocked_by'] = str(_('Could not be tested: %s', error))
                continue
            answers[operation] = allowed
            result['record_result'] = 'yes' if allowed else 'no'
            if narrower:
                result['blocked_by'] = str(_(
                    'Not with only %s switched on: another of their companies '
                    'must be enabled.', user.sudo().company_id.display_name))
            elif not allowed:
                rules = self.env[compat.RULE_MODEL].sudo().browse(failing)
                blocking += failing
                if not result['acl_allowed']:
                    result['blocked_by'] = str(_('No access control line'))
                elif rules:
                    result['blocked_by'] = ', '.join(rules.mapped('name'))
                else:
                    result['blocked_by'] = str(_('The model\'s own checks'))

        values = {'user': user.display_name, 'model': model_name,
                  'record': record_id}
        read = answers.get('read')
        if read is None:
            return {
                'record_verdict': 'not_tested',
                'record_message': op_results[0]['blocked_by'],
            }, blocking
        if not read and not op_results[0]['acl_allowed']:
            return {
                'record_verdict': 'no_access',
                'record_message': str(_(
                    'No access control line grants read on %s to this user. '
                    'Record rules are not the reason - the model itself is out '
                    'of reach.', model_name)),
            }, blocking
        if read:
            lines = [str(_('%(user)s can read %(model)s #%(record)s.', **values))]
        else:
            lines = [str(_('%(user)s cannot read %(model)s #%(record)s.', **values))]
            rules = self.env[compat.RULE_MODEL].sudo().browse(
                self._failing_chain(env, target.browse(record_id), 'read'))
            infos = [compat.rule_info(rule) for rule in rules]
            global_names = [i['name'] for i in infos if not i['groups']]
            group_names = [i['name'] for i in infos if i['groups']]
            if global_names:
                lines.append(str(_(
                    'Excluded by the global rule(s): %s. A global rule is ANDed '
                    'with every other rule, so a single one that does not match '
                    'is enough to hide the record.', ', '.join(global_names))))
            if group_names:
                lines.append(str(_(
                    'None of the group rules that apply to this user matched: '
                    '%s. Group rules are ORed, so the record stays hidden until '
                    'at least one of them matches.', ', '.join(group_names))))
            if not infos:
                lines.append(str(_(
                    'No rule is to blame: %s refuses it through access checks '
                    'of its own (an attachment, for example, follows the '
                    'document it is attached to).', model_name)))
        if op_results[0]['blocked_by'] and read:
            lines.append(op_results[0]['blocked_by'])
        return {
            'record_verdict': 'allowed' if read else 'denied',
            'record_message': '\n'.join(lines),
        }, blocking

    def _build_rule_values(self, target_env, model_name, user):
        """One line per rule Odoo would apply to this user and model."""
        pairs = set()
        for operation, _label in OPERATIONS:
            pairs.update(self._rule_chain(target_env, model_name, operation))
        groups_of_user = user_groups(user)
        values = []
        for rule_model, rule_id in sorted(pairs):
            # browsed as the operator: the lines are displayed to them
            info = compat.rule_info(
                self.env[compat.RULE_MODEL].sudo().browse(rule_id))
            is_global = not info['groups']
            matching = info['groups'] & groups_of_user
            values.append({
                'tester_id': self.id,
                'sequence': 10 if is_global else 20,
                'rule_id': rule_id,
                'rule_model': rule_model,
                'rule_name': info['name'],
                'kind': 'global' if is_global else 'group',
                'domain_force': info['domain'],
                'group_names': ', '.join(matching.mapped('display_name')),
                'perm_read': info['perm_read'],
                'perm_write': info['perm_write'],
                'perm_create': info['perm_create'],
                'perm_unlink': info['perm_unlink'],
            })
        return values

    # -------------------------------------------------------------- action ---
    def action_run(self):
        """Evaluate the tested user's access and fill the result section in."""
        self.ensure_one()
        self._check_operator()
        model = self._target_model()
        model_name = model._name
        user = self.user_id
        cap = self.count_limit
        context = self._target_context()
        # The environment is built directly rather than through
        # with_user().with_context(): with_context() deliberately RE-INJECTS
        # allowed_company_ids when the replacement context does not carry it,
        # so it cannot be used to drop the operator's company switcher. Left in
        # place, Odoo raises "Access to unauthorized or invalid companies" the
        # moment a rule domain is evaluated for a user who is not allowed into
        # those companies.
        target_env = self.env(user=user.id, context=context, su=False)
        target = target_env[model_name]

        self.op_ids.unlink()
        self.rule_ids.unlink()

        rule_values = self._build_rule_values(target_env, model_name, user)
        op_results = []
        readable = None
        for operation, _label in OPERATIONS:
            result, found = self._evaluate_operation(
                target, model_name, operation, cap, readable)
            if operation == 'read':
                readable = found
            op_results.append(result)
        verdict, blocking_rule_ids = self._evaluate_record(
            target, model, op_results)
        read_result = op_results[0]

        try:
            with self.env.cr.savepoint():
                company_ids = target.env.companies.ids
        except AccessError:
            company_ids = []

        own_count = 0
        try:
            with self.env.cr.savepoint():
                own_count = self._capped_count(
                    self.env(context=context)[model_name], [], cap)
        except AccessError:
            own_count = 0

        if read_result['acl_allowed']:
            access_state = 'ok'
            access_message = str(_(
                '%(user)s may read %(model)s and can see %(count)s of its '
                'records (cap %(cap)s).',
                user=user.display_name, model=model_name,
                count=read_result['record_count'], cap=cap))
        else:
            access_state = 'no_access'
            access_message = str(_(
                '%(user)s has no access control line granting read on '
                '%(model)s. The model is out of reach whatever the record '
                'rules say.', user=user.display_name, model=model_name))

        for values in rule_values:
            values['blocks_record'] = values['rule_id'] in blocking_rule_ids
        self.env['record.rule.tester.rule'].create(rule_values)
        self.env['record.rule.tester.op'].create(
            [dict(result, tester_id=self.id) for result in op_results])

        global_rules = sum(1 for v in rule_values if v['kind'] == 'global')
        write_values = {
            'state': 'done',
            'access_state': access_state,
            'access_message': access_message,
            'readable_count': read_result['record_count'],
            'reference_count': own_count,
            'counts_capped': any(result['capped'] for result in op_results),
            'company_names': ', '.join(
                self.env['res.company'].browse(company_ids).mapped('display_name')),
            'global_rule_count': global_rules,
            'group_rule_count': len(rule_values) - global_rules,
            'warning': '\n'.join(self._collect_notes(model, user, cap)),
        }
        write_values.update(verdict)
        self.write(write_values)
        return False


class RecordRuleTesterOp(models.TransientModel):
    _name = 'record.rule.tester.op'
    _description = 'Record Rule Tester Operation Result'
    _order = 'sequence, id'

    tester_id = fields.Many2one(
        'record.rule.tester', string='Test', required=True, ondelete='cascade',
        index=True)
    sequence = fields.Integer(string='Sequence', default=10)
    operation = fields.Selection(
        list(OPERATIONS), string='Operation', required=True)
    acl_allowed = fields.Boolean(
        string='Model Access',
        help='Ticked when an access control line grants this operation on the '
             'model. Without it the operation is refused before record rules '
             'are consulted at all.')
    rule_count = fields.Integer(
        string='Rules',
        help='How many record rules Odoo applies to this user for this '
             'operation on this model.')
    countable = fields.Boolean(
        string='Counted',
        help='Unticked when no count is possible: model access is denied, or '
             'the operation is Create, which validates new values instead of '
             'filtering existing records.')
    record_count = fields.Integer(
        string='Records',
        help='How many existing records the operation may be performed on, '
             'obtained by running the search as the tested user.')
    capped = fields.Boolean(
        string='Capped',
        help='Ticked when the count stopped at the cap: the real number is '
             'that value or more.')
    record_result = fields.Selection(
        [('yes', 'Yes'), ('no', 'No'), ('na', '-')], string='This Record',
        default='na',
        help='May the user perform this operation on the record of the Record '
             'ID? Create concerns new records only.')
    blocked_by = fields.Char(string='Decided By')
    note = fields.Char(string='Note')


class RecordRuleTesterRule(models.TransientModel):
    _name = 'record.rule.tester.rule'
    _description = 'Record Rule Tester Applicable Rule'
    _order = 'sequence, rule_name, id'

    tester_id = fields.Many2one(
        'record.rule.tester', string='Test', required=True, ondelete='cascade',
        index=True)
    sequence = fields.Integer(string='Sequence', default=10)
    rule_id = fields.Many2one(
        compat.RULE_MODEL, string='Record Rule', ondelete='cascade')
    rule_model = fields.Char(string='Model')
    rule_name = fields.Char(string='Rule')
    kind = fields.Selection(
        [('global', 'Global'), ('group', 'Group')], string='Kind',
        help='Global rules carry no group: Odoo applies them to everybody and '
             'ANDs them together, so no group rule can widen them. Group rules '
             'are ORed with each other.')
    domain_force = fields.Text(
        string='Domain',
        help='The domain exactly as stored on the rule. Expressions such as '
             'user.company_id are NOT expanded here - what the user really '
             'ends up seeing is the evaluated result shown in the counts and '
             'in the verdict.')
    group_names = fields.Char(
        string='Through Groups',
        help="The tested user's groups this rule is attached to. Empty for a "
             'global rule, which applies to everybody.')
    blocks_record = fields.Boolean(
        string='Blocks the Record',
        help='Ticked when this rule is one of those refusing read, write or '
             'delete on the tested record, as reported by Odoo itself.')
    perm_read = fields.Boolean(string='Read')
    perm_write = fields.Boolean(string='Write')
    perm_create = fields.Boolean(string='Create')
    perm_unlink = fields.Boolean(string='Delete')
