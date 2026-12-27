# -*- coding: utf-8 -*-
# Part of orphan_attachment_cleaner. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import logging
import re
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

# Attachments on these models are web assets or module data. Odoo creates and
# regenerates them on its own, so they are never orphans and never deleted.
PROTECTED_MODELS = [
    'ir.ui.view',
    'ir.asset',
    'ir.actions.report',
    'ir.module.module',
]

# Files younger than this are left alone: a form or an import may not have
# saved or linked them yet.
GRACE_DAYS = 7

# Ways an attachment id is written inside text (PostgreSQL regular expressions).
LINK_PATTERN = (
    r'(?:/web/(?:image|content)/(?:ir\.attachment/)?'
    r'|/web/(?:image|content)\?[^"\'\s<>\\]*id='
    r'|/website/image/ir\.attachment/'
    r'|/(?:web|html)_editor/image_shape/'
    r'|/mail/(?:attachment|image)/'
    r'|data-(?:attachment|original)-id=\\?["\']'
    r'|ir\.attachment,)([0-9]+)')
LINK_HINT = (r'/web/|/website/|_editor/|/mail/|data-attachment-id|data-original-id'
             r'|ir\.attachment,')

REASON_MISSING_MODEL = 'missing_model'
REASON_MISSING_RECORD = 'missing_record'


def format_size(num_bytes):
    """Return a byte count as a short human readable string."""
    size = float(num_bytes or 0)
    if size < 1024:
        return _('%s bytes') % int(size)
    for unit in ('KB', 'MB', 'GB'):
        size /= 1024.0
        if size < 1024:
            return '%.2f %s' % (size, unit)
    return '%.2f TB' % (size / 1024.0)


class OrphanAttachmentScan(models.TransientModel):
    _name = 'orphan.attachment.scan'
    _description = 'Orphaned Attachment Scan'

    line_ids = fields.One2many(
        'orphan.attachment.scan.line', 'scan_id', string='Orphaned Attachments')
    inspected_count = fields.Integer(string='Attachments Inspected', readonly=True)
    orphan_count = fields.Integer(
        string='Orphans Found', compute='_compute_totals')
    reclaimable_size = fields.Float(
        string='Reclaimable Space (bytes)', compute='_compute_totals')
    reclaimable_size_display = fields.Char(
        string='Reclaimable Space', compute='_compute_totals')
    summary_note = fields.Char(string='Result', compute='_compute_totals')
    confirmed = fields.Boolean(
        string='Yes, permanently delete the selected files')

    @api.depends('line_ids.attachment_count', 'line_ids.total_size', 'inspected_count')
    def _compute_totals(self):
        for scan in self:
            count = sum(scan.line_ids.mapped('attachment_count'))
            size = sum(scan.line_ids.mapped('total_size'))
            scan.orphan_count = count
            scan.reclaimable_size = size
            scan.reclaimable_size_display = format_size(size)
            if count:
                scan.summary_note = _(
                    '%(orphans)s orphaned attachment(s) in %(groups)s model(s) — '
                    '%(size)s can be reclaimed. Nothing has been deleted yet.'
                ) % {
                    'orphans': count,
                    'groups': len(scan.line_ids),
                    'size': format_size(size),
                }
            else:
                scan.summary_note = _(
                    'No orphaned attachments found — %s attachment(s) inspected.'
                ) % scan.inspected_count

    @api.model
    def action_open(self):
        """Menu entry: scan into a saved wizard and open it.

        The lines must exist in the database before the screen opens: the web
        client does not send their files and read-only values back on save.
        """
        return self.create({}).action_scan()

    # ------------------------------------------------------------------
    # Scan
    # ------------------------------------------------------------------
    @api.model
    def _protected_models(self):
        """Models whose attachments are assets/module data and are never touched."""
        return list(PROTECTED_MODELS)

    @api.model
    def _flush_all(self):
        """Pending ORM writes must reach the tables before they are read in SQL."""
        if hasattr(self.env, 'flush_all'):
            self.env.flush_all()
        else:  # 14.0/15.0
            self.env['base'].flush()

    @api.model
    def _table_exists(self, table):
        self.env.cr.execute(
            "SELECT 1 FROM pg_class WHERE oid = to_regclass(%s) AND relkind IN ('r', 'p')",
            ['"%s"' % table.replace('"', '""')])
        return bool(self.env.cr.fetchone())

    @api.model
    def _missing_condition(self, res_model):
        """``(reason, SQL condition)`` under which a file of ``res_model`` has
        lost its record, or ``None`` when that cannot be proven."""
        cr = self.env.cr
        if res_model in self.env:
            model = self.env[res_model]
            # abstract models and SQL views: no table that holds every record
            if model._abstract or not model._auto or not self._table_exists(model._table):
                return None
            return REASON_MISSING_RECORD, (
                'AND NOT EXISTS (SELECT 1 FROM "%s" t WHERE t.id = a.res_id)' % model._table)
        # Not loaded is not the same as gone: an app whose code is missing or
        # fails to load is still listed in ir_model and keeps its table.
        cr.execute('SELECT 1 FROM ir_model WHERE model = %s', [res_model])
        if cr.fetchone() or self._table_exists(res_model.replace('.', '_')):
            return None
        return REASON_MISSING_MODEL, ''

    @api.model
    def _collect_orphans(self):
        """Return ``(line values, number of attachments inspected)``.

        One query per model finds the files whose record is gone. Then every
        file that something still uses is taken out again.
        """
        self._flush_all()
        cr = self.env.cr
        domain_sql = """
               res_model IS NOT NULL AND res_model != ''
           AND (res_field IS NULL OR res_field = '')
           AND res_model NOT IN %s
        """
        protected = tuple(self._protected_models())
        cr.execute('SELECT res_model, COUNT(*) FROM ir_attachment WHERE ' + domain_sql
                   + ' GROUP BY res_model ORDER BY res_model', [protected])
        groups = cr.fetchall()
        inspected = sum(count for _model, count in groups)
        cutoff = fields.Datetime.now() - timedelta(days=GRACE_DAYS)
        candidates = []
        for res_model, _count in groups:
            condition = res_model not in protected and self._missing_condition(res_model)
            if not condition:
                continue
            reason, missing_sql = condition
            # never: files not on a record yet, public or shared by link, web
            # addresses and web assets (url), and recent files
            cr.execute("""
                SELECT a.id, COALESCE(a.file_size, 0)
                  FROM ir_attachment a
                 WHERE a.res_model = %%s
                   AND (a.res_field IS NULL OR a.res_field = '')
                   AND a.res_id > 0
                   AND a.public IS NOT TRUE
                   AND COALESCE(a.access_token, '') = ''
                   AND COALESCE(a.url, '') = ''
                   AND a.type = 'binary'
                   AND a.create_date < %%s
                   AND a.write_date < %%s
                   %s
            """ % missing_sql, [res_model, cutoff, cutoff])
            rows = cr.fetchall()
            if rows:
                candidates.append((res_model, reason, rows))
        used = self._used_ids(
            [row[0] for _model, _reason, rows in candidates for row in rows])
        values = []
        for res_model, reason, rows in candidates:
            rows = [row for row in rows if row[0] not in used]
            if rows:
                values.append(self._prepare_line(
                    res_model, reason, [row[0] for row in rows],
                    sum(row[1] for row in rows)))
        return values, inspected

    # ------------------------------------------------------------------
    # Files that something still uses
    # ------------------------------------------------------------------
    @api.model
    def _used_ids(self, ids):
        """Ids among ``ids`` that must stay because something uses them."""
        ids = tuple(ids)
        if not ids:
            return set()
        cr = self.env.cr
        used = set()
        # every real link: message attachments, mail templates, documents,
        # main attachment, any Many2one / Many2many of any module
        cr.execute("""
            SELECT t.relname, a.attname
              FROM pg_constraint c
              JOIN pg_class t ON t.oid = c.conrelid
              JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
             WHERE c.contype = 'f'
               AND c.confrelid = 'ir_attachment'::regclass
               AND t.relname != %s
        """, [self.env['orphan.attachment.scan.line']._fields['attachment_ids'].relation])
        for table, column in cr.fetchall():
            cr.execute('SELECT "%s" FROM "%s" WHERE "%s" IN %%s' % (column, table, column),
                       [ids])
            used.update(row[0] for row in cr.fetchall())

        # records about an attachment, and attachments shipped as module data
        cr.execute("SELECT res_id FROM ir_attachment "
                   "WHERE res_model = 'ir.attachment' AND res_id IN %s", [ids])
        used.update(row[0] for row in cr.fetchall())
        cr.execute("SELECT res_id FROM ir_model_data "
                   "WHERE model = 'ir.attachment' AND res_id IN %s", [ids])
        used.update(row[0] for row in cr.fetchall())

        # ids kept as plain numbers: settings and user defaults
        numbers = []
        cr.execute("SELECT value FROM ir_config_parameter "
                   "WHERE value ~ '^[0-9]{1,9}(,[0-9]{1,9})*$'")
        numbers += [row[0] for row in cr.fetchall()]
        cr.execute("SELECT d.json_value FROM ir_default d "
                   "JOIN ir_model_fields f ON f.id = d.field_id "
                   "WHERE f.relation = 'ir.attachment'")
        numbers += [row[0] for row in cr.fetchall()]
        for text in numbers:
            used.update(int(number) for number in re.findall(r'[0-9]+', text or ''))

        used.update(self._ids_written_in_text())
        used.update(self._ids_in_json_fields())
        return used.intersection(ids)

    @api.model
    def _ids_written_in_text(self):
        """Attachment ids written inside text: links and images in website pages,
        email templates, descriptions and messages, and reference fields."""
        cr = self.env.cr
        cr.execute("""
            SELECT c.table_name, array_agg(c.column_name::text)
              FROM information_schema.columns c
              JOIN information_schema.tables t
                ON t.table_schema = c.table_schema AND t.table_name = c.table_name
             WHERE c.table_schema = current_schema()
               AND t.table_type = 'BASE TABLE'
               AND c.data_type IN ('text', 'character varying', 'json', 'jsonb')
          GROUP BY c.table_name
        """)
        found = set()
        for table, columns in cr.fetchall():
            # a PostgreSQL function takes at most 100 arguments
            for start in range(0, len(columns), 90):
                text = "concat_ws(' ', %s)" % ', '.join(
                    '"%s"::text' % col for col in columns[start:start + 90])
                cr.execute(
                    'SELECT DISTINCT m[1] FROM "%s" '
                    'CROSS JOIN LATERAL regexp_matches(%s, %%s, \'g\') AS m '
                    'WHERE %s ~ %%s' % (table, text, text),
                    [LINK_PATTERN, LINK_HINT])
                found.update(int(row[0]) for row in cr.fetchall() if len(row[0]) < 10)
        return found

    @api.model
    def _ids_in_json_fields(self):
        """Links that have no database constraint: company-dependent fields and
        properties. Read from ir_model_fields, so that apps which are not loaded
        count too."""
        cr = self.env.cr
        cr.execute("SELECT table_name, column_name FROM information_schema.columns "
                   "WHERE table_schema = current_schema() AND data_type = 'jsonb'")
        existing = set(cr.fetchall())
        cr.execute("SELECT model, name, ttype FROM ir_model_fields "
                   "WHERE (ttype = 'many2one' AND relation = 'ir.attachment') "
                   "OR ttype IN ('properties', 'properties_definition')")
        columns, definitions, properties = [], [], []
        for model_name, name, ttype in cr.fetchall():
            table = (self.env[model_name]._table if model_name in self.env
                     else model_name.replace('.', '_'))
            if (table, name) in existing:
                {'many2one': columns, 'properties': properties,
                 'properties_definition': definitions}[ttype].append((table, name))
        for table, column in definitions:
            cr.execute('SELECT 1 FROM "%s" WHERE "%s"::text LIKE %%s LIMIT 1'
                       % (table, column), ['%"ir.attachment"%'])
            if cr.fetchone():
                columns += properties
                break
        found = set()
        for table, column in columns:
            cr.execute(
                'SELECT DISTINCT m[1] FROM "%s" CROSS JOIN LATERAL '
                'regexp_matches("%s"::text, \'[:, \\[]([0-9]{1,9})\\M\', \'g\') AS m'
                % (table, column))
            found.update(int(row[0]) for row in cr.fetchall())
        return found

    @api.model
    def _prepare_line(self, res_model, reason, attachment_ids, total_size):
        return {
            'res_model': res_model,
            'reason': reason,
            'attachment_count': len(attachment_ids),
            'total_size': total_size,
            'attachment_ids': [(6, 0, attachment_ids)],
            # a model can also be gone because it was renamed: ask first
            'to_clean': reason == REASON_MISSING_RECORD,
        }

    def action_scan(self):
        """Re-run the scan on this wizard. Read only: nothing is deleted."""
        self.ensure_one()
        self.line_ids.unlink()
        values, inspected = self._collect_orphans()
        # sudo: an administrator may not read the files of a deleted record
        self.sudo().write({
            'line_ids': [(0, 0, vals) for vals in values],
            'inspected_count': inspected,
            'confirmed': False,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Orphaned Attachments'),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------
    def action_cleanup(self):
        """Delete the reported attachments. Settings administrators only."""
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_(
                'Only Settings administrators may delete orphaned attachments.'))
        if not self.confirmed:
            raise UserError(_(
                'Tick the confirmation box first: deleted attachments and their '
                'files cannot be recovered.'))
        lines = self.line_ids.filtered(lambda line: line.to_clean)
        if not lines:
            raise UserError(_('Select at least one line to delete.'))
        # last safety net: scan again, so that a file which was deleted,
        # re-linked or used since the report is left alone
        fresh = set()
        for values in self._collect_orphans()[0]:
            fresh.update(values['attachment_ids'][0][2])
        attachments = lines.sudo().mapped('attachment_ids').filtered(
            lambda att: att.id in fresh)
        if not attachments:
            raise UserError(_(
                'None of the selected files is still orphaned. Click Rescan.'))
        removed = len(attachments)
        freed = sum(attachments.mapped('file_size'))
        attachments.unlink()
        _logger.info(
            'Orphaned attachment cleanup by %s: %s attachment(s) deleted, %s freed.',
            self.env.user.login, removed, format_size(freed))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'title': _('Orphaned attachments deleted'),
                'message': _('%(count)s attachment(s) removed, %(size)s reclaimed.') % {
                    'count': removed, 'size': format_size(freed)},
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }


class OrphanAttachmentScanLine(models.TransientModel):
    _name = 'orphan.attachment.scan.line'
    _description = 'Orphaned Attachment Group'
    _order = 'total_size desc, res_model'

    scan_id = fields.Many2one(
        'orphan.attachment.scan', string='Scan', required=True, ondelete='cascade')
    res_model = fields.Char(string='Model', readonly=True)
    reason = fields.Selection(
        [(REASON_MISSING_MODEL, 'Model no longer exists'),
         (REASON_MISSING_RECORD, 'Record no longer exists')],
        string='Reason', readonly=True)
    attachment_count = fields.Integer(string='Attachments', readonly=True)
    total_size = fields.Float(string='Space (bytes)', readonly=True)
    size_display = fields.Char(string='Reclaimable Space', compute='_compute_size_display')
    to_clean = fields.Boolean(string='Delete', default=True)
    attachment_ids = fields.Many2many('ir.attachment', string='Orphaned Files')

    @api.depends('total_size')
    def _compute_size_display(self):
        for line in self:
            line.size_display = format_size(line.total_size)
