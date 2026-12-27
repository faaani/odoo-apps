# -*- coding: utf-8 -*-
# Part of mail_template_usage_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import hashlib
import logging

from odoo import fields, models, tools
from odoo.tools.sql import column_exists, table_exists

_logger = logging.getLogger(__name__)

# One template = one row. Every figure on the row comes from a grouped
# sub-select, so the whole report costs one query no matter how many templates
# the database holds - never a query per template.
BASE_QUERY = """
    SELECT t.id                                        AS id,
           t.id                                        AS template_id,
           t.model_id                                  AS model_id,
           t.model                                     AS model_name,
           t.lang                                      AS lang,
           COALESCE(t.auto_delete, FALSE)              AS auto_delete,
           {active_column}                             AS template_active,
           t.create_date                               AS template_create_date,
           t.write_date                                AS template_write_date,
           COALESCE(t.mtur_send_count, 0)              AS send_count,
           t.mtur_first_used                           AS first_used,
           GREATEST(t.mtur_last_used,
                    msg.last_date, ml.last_date)       AS last_used,
           COALESCE(msg.row_count, 0)                  AS message_count,
           COALESCE(ml.row_count, 0)                   AS mail_count,
           COALESCE(ref.actions, 0)                    AS server_action_count,
           COALESCE(ref.activities, 0)                 AS activity_type_count,
           COALESCE(ref.records, 0)                    AS record_count,
           ref.used_by                                 AS used_by,
           d.module                                    AS module,
           CASE WHEN d.module IS NULL
                THEN 'database' ELSE 'module' END      AS source,
           CASE
               -- created in this database: everything in it is custom
               WHEN d.module IS NULL THEN TRUE
               WHEN m.write_date IS NULL THEN FALSE
               -- edited after the module that ships it was last installed
               -- or upgraded
               WHEN t.write_date > m.write_date THEN TRUE
               ELSE FALSE
           END                                         AS customized
      FROM mail_template t
      LEFT JOIN (
              SELECT mail_template_id, COUNT(*) AS row_count, MAX(date) AS last_date
                FROM mail_message
               WHERE mail_template_id IS NOT NULL
            GROUP BY mail_template_id
           ) msg ON msg.mail_template_id = t.id
      LEFT JOIN (
              SELECT mail_template_id, COUNT(*) AS row_count, MAX(create_date) AS last_date
                FROM mail_mail
               WHERE mail_template_id IS NOT NULL
            GROUP BY mail_template_id
           ) ml ON ml.mail_template_id = t.id
      LEFT JOIN (
              SELECT template_id,
                     SUM(CASE WHEN kind = 'action' THEN 1 ELSE 0 END)   AS actions,
                     SUM(CASE WHEN kind = 'activity' THEN 1 ELSE 0 END) AS activities,
                     SUM(CASE WHEN kind = 'record' THEN 1 ELSE 0 END)   AS records,
                     string_agg(DISTINCT label, ', ')                   AS used_by
                FROM ({references}) u
            GROUP BY template_id
           ) ref ON ref.template_id = t.id
      LEFT JOIN (
              SELECT res_id, MIN(module) AS module
                FROM ir_model_data
               WHERE model = 'mail.template'
                 AND LEFT(module, 2) <> '__'
            GROUP BY res_id
           ) d ON d.res_id = t.id
      LEFT JOIN ir_module_module m ON m.name = d.module
"""

REPORT_QUERY = """
    WITH base AS (
    {base}
    ), counted AS (
    SELECT base.*,
           (server_action_count + activity_type_count
            + record_count)                                    AS reference_count
      FROM base
    )
    SELECT b.*,
           (b.last_used IS NULL AND b.send_count = 0
            AND b.reference_count = 0)                         AS never_used,
           (b.reference_count > 0)                             AS referenced,
           (b.last_used IS NOT NULL OR b.send_count > 0
            OR b.reference_count > 0)                          AS in_use,
           CASE
               WHEN b.last_used >= (now() AT TIME ZONE 'UTC') - interval '90 days'
                    THEN 'recent'
               WHEN b.last_used IS NOT NULL OR b.send_count > 0 THEN 'stale'
               WHEN b.reference_count > 0 THEN 'configured'
               ELSE 'never'
           END                                                 AS usage_status
      FROM counted b
"""

# System parameters that hold the id of a template without being declared by
# a settings field, e.g. sale.default_invoice_email_template.
PARAMETER_PATTERN = '(mail|confirmation)[a-z_]*template|template[a-z_]*mail'


def _quote(text):
    return "'%s'" % str(text).replace("'", "''")


class MailTemplateUsageReport(models.Model):
    _name = 'mail.template.usage.report'
    _description = 'Email Template Usage Report'
    _auto = False
    _rec_name = 'name'
    _order = 'send_count desc, id'

    template_id = fields.Many2one(
        'mail.template', string='Template', readonly=True,
        help='The email template this line reports on.')
    name = fields.Char(
        related='template_id.name', string='Template Name', readonly=True)
    subject = fields.Char(
        related='template_id.subject', string='Subject', readonly=True)
    model_id = fields.Many2one(
        'ir.model', string='Applies To', readonly=True,
        help='Model the template renders on.')
    model_name = fields.Char(string='Model', readonly=True)
    lang = fields.Char(
        string='Language', readonly=True,
        help='Language expression the template renders in. Empty means the '
             'recipient / record language is used.')
    template_active = fields.Boolean(
        string='Enabled', readonly=True,
        help='Unticked for archived templates.')
    auto_delete = fields.Boolean(
        string='Auto Delete', readonly=True,
        help='When ticked, Odoo deletes the email (and its chatter message) '
             'right after sending it. Such templates leave no stored mail '
             'behind, which is why this report keeps its own counter.')
    template_create_date = fields.Datetime(string='Created On', readonly=True)
    template_write_date = fields.Datetime(string='Last Modified On', readonly=True)

    send_count = fields.Integer(
        string='Emails Produced', readonly=True,
        help='Emails/messages produced from this template since this module '
             'was installed. Sends from before the installation cannot be '
             'counted: Odoo stores no link between an email and its template.')
    first_used = fields.Datetime(
        string='First Used', readonly=True,
        help='First send recorded here, i.e. when tracking started to see this '
             'template.')
    last_used = fields.Datetime(
        string='Last Used', readonly=True,
        help='Most recent evidence of use: the last recorded send, or the most '
             'recent mail/message still stored for this template.')
    message_count = fields.Integer(
        string='Messages Stored', readonly=True,
        help='Messages produced from this template that are still stored in '
             'the database (chatter history).')
    mail_count = fields.Integer(
        string='Emails Stored', readonly=True,
        help='Outgoing mails produced from this template that are still stored '
             '(queued, failed, or kept because Auto Delete is off).')

    server_action_count = fields.Integer(
        string='Server Actions', readonly=True,
        help='Server actions and automated actions configured to send this '
             'template, or whose Python code names it.')
    activity_type_count = fields.Integer(
        string='Activity Types', readonly=True,
        help='Activity types offering this template when an activity is '
             'scheduled.')
    record_count = fields.Integer(
        string='Settings and Records', readonly=True,
        help='Places where this template is chosen: stages and other records, '
             'company settings, per-company values, default values and system '
             'parameters.')
    used_by = fields.Char(
        string='Used By', readonly=True,
        help='What points at this template.')
    reference_count = fields.Integer(string='References', readonly=True)
    referenced = fields.Boolean(
        string='Referenced', readonly=True,
        help='Ticked when an action, an activity type, a setting or a record '
             'points at this template.')

    never_used = fields.Boolean(
        string='Never Used', readonly=True,
        help='No send was recorded, no mail or message produced from this '
             'template is stored and nothing points at it. This is NOT a '
             'permission to delete it: templates are also called from Python '
             'code, which this report cannot see.')
    in_use = fields.Boolean(
        string='In Use', readonly=True,
        help='Ticked when the template was used at least once, or when '
             'something points at it.')
    usage_status = fields.Selection(
        [('never', 'Never Used'),
         ('configured', 'Set Up, Nothing Sent Yet'),
         ('recent', 'Used in the Last 90 Days'),
         ('stale', 'Not Used in 90+ Days')],
        string='Usage', readonly=True)

    module = fields.Char(
        string='Module', readonly=True,
        help='Module that shipped this template. Empty when the template was '
             'created in this database.')
    source = fields.Selection(
        [('module', 'Shipped by a Module'),
         ('database', 'Created in this Database')],
        string='Source', readonly=True)
    customized = fields.Boolean(
        string='Customized', readonly=True,
        help='Ticked when the template was created in this database, or when '
             'it was modified after the module shipping it was last installed '
             'or upgraded. Upgrading that module re-applies its own version of '
             'the template, which clears this flag again.')

    # ------------------------------------------------------------------

    def _mtur_reference_sources(self):
        """Return one ``SELECT template_id, kind, label`` for every place of
        this database that can point at a template.

        The fields are read from the live registry, so that the stage, company,
        website... fields of whatever apps are installed are all covered.
        """
        cr = self.env.cr
        sources = []

        def add(template, kind, label, source):
            sources.append(
                'SELECT %s AS template_id, %s::text AS kind, %s::text AS label %s'
                % (template, _quote(kind), _quote(label), source))

        add('template_id', 'action', 'Server Action',
            'FROM ir_act_server WHERE template_id IS NOT NULL')
        add('x.res_id', 'action', 'Server Action Code',
            "FROM ir_model_data x JOIN ir_act_server a ON a.state = 'code' "
            "AND strpos(a.code, x.module || '.' || x.name) > 0 "
            "WHERE x.model = 'mail.template'")
        if 'ref_ir_act_window' in self.env['mail.template']._fields:
            add('id', 'record', 'Action Menu Button',
                'FROM mail_template WHERE ref_ir_act_window IS NOT NULL')

        # before 18.0, per company values are kept in ir_property
        properties = table_exists(cr, 'ir_property')
        if properties:
            add("split_part(value_reference, ',', 2)::int", 'record',
                'Company Property',
                "FROM ir_property WHERE value_reference ~ '^mail[.]template,[0-9]+$'")

        parameter_keys = []
        for model_name in sorted(self.env.registry.models):
            model = self.env[model_name]
            if model_name == 'res.config.settings':
                parameter_keys += [
                    field.config_parameter for field in model._fields.values()
                    if getattr(field, 'comodel_name', None) == 'mail.template'
                    and getattr(field, 'config_parameter', None)]
            if model._abstract or model._transient or not model._auto:
                continue
            for name, field in sorted(model._fields.items()):
                if getattr(field, 'comodel_name', None) != 'mail.template':
                    continue
                # counted above as a server action
                if name == 'template_id' and model_name == 'ir.actions.server':
                    continue
                # our own history columns are not a setting
                if name == 'mail_template_id' and model_name in ('mail.mail', 'mail.message'):
                    continue
                kind = ('activity' if model_name == 'mail.activity.type'
                        else 'record')
                label = model._description or model_name
                if field.type == 'many2many' and field.store:
                    if table_exists(cr, field.relation):
                        add('"%s"' % field.column2, kind, label,
                            'FROM "%s"' % field.relation)
                elif field.type != 'many2one':
                    continue
                elif getattr(field, 'company_dependent', False):
                    if not properties and column_exists(cr, model._table, name):
                        add('v.value::int', kind, label,
                            'FROM "%s" r, jsonb_each_text(r."%s") v '
                            "WHERE v.value ~ '^[0-9]+$'" % (model._table, name))
                elif field.store and column_exists(cr, model._table, name):
                    add('"%s"' % name, kind, label,
                        'FROM "%s" WHERE "%s" IS NOT NULL' % (model._table, name))

        add('d.json_value::int', 'record', 'Default Value',
            'FROM ir_default d JOIN ir_model_fields f ON f.id = d.field_id '
            "WHERE f.relation = 'mail.template' AND f.ttype = 'many2one' "
            "AND d.json_value ~ '^[0-9]+$'")

        condition = 'key ~ %s' % _quote(PARAMETER_PATTERN)
        if parameter_keys:
            condition += ' OR key IN (%s)' % ', '.join(map(_quote, parameter_keys))
        add('value::int', 'record', 'System Parameter',
            "FROM ir_config_parameter WHERE value ~ '^[0-9]{1,9}$' AND (%s)" % condition)
        return ' UNION ALL '.join(sources)

    def _mtur_view_sql(self):
        """Build the SELECT the report view is made of."""
        base = BASE_QUERY.format(
            # mail.template only gained `active` in 16.0.
            active_column='t.active' if 'active' in self.env['mail.template']._fields else 'TRUE',
            references=self._mtur_reference_sources(),
        )
        return REPORT_QUERY.format(base=base)

    def _mtur_create_view(self, force=True):
        # Read-only database view: this module never writes to mail.template
        # through the report. Everything interpolated comes from the running
        # registry; no user input reaches this SQL.
        cr = self.env.cr
        query = self._mtur_view_sql()
        signature = hashlib.sha1(query.encode()).hexdigest()
        if not force:
            cr.execute("SELECT obj_description(to_regclass(%s), 'pg_class')",
                       (self._table,))
            if cr.fetchone()[0] == signature:
                return
        tools.drop_view_if_exists(cr, self._table)
        cr.execute('CREATE VIEW %s AS (%s)' % (self._table, query))
        cr.execute("COMMENT ON VIEW %s IS '%s'" % (self._table, signature))

    def init(self):
        self._mtur_create_view()

    def _register_hook(self):
        # Apps installed or removed later bring or take away fields that point
        # at templates, and init() does not run again for them.
        res = super(MailTemplateUsageReport, self)._register_hook()
        self._mtur_create_view(force=False)
        return res

    def action_view_source_mails(self):
        """Open the emails still stored for this template."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Emails From This Template',
            'res_model': 'mail.mail',
            'view_mode': 'list,form',
            'domain': [('mail_template_id', '=', self.template_id.id)],
            'context': {'create': False},
        }

    def action_view_source_messages(self):
        """Open the chatter messages still stored for this template."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Messages From This Template',
            'res_model': 'mail.message',
            'view_mode': 'list,form',
            'domain': [('mail_template_id', '=', self.template_id.id)],
            'context': {'create': False},
        }
