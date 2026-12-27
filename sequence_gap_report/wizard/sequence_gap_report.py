# -*- coding: utf-8 -*-
# Part of sequence_gap_report. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import re

from odoo import _, fields, models
from odoo.exceptions import UserError

# Longest run of trailing digits: 'INV/2026/00042' -> ('INV/2026/', '00042').
# The prefix part is deliberately unconstrained: no numbering format is assumed.
TRAILING_NUMBER = re.compile(r'^(.*?)(\d+)\Z')

# Width of the date parts an Odoo sequence can print in a prefix or suffix.
DATE_PARTS = {
    'year': 4, 'isoyear': 4, 'y': 2, 'isoy': 2, 'month': 2, 'day': 2,
    'doy': 3, 'woy': 2, 'isoweek': 2, 'weekday': 1, 'h24': 2, 'h12': 2,
    'min': 2, 'sec': 2,
}
PLACEHOLDER = re.compile(r'%\((\w+)\)s')

# Hard ceiling on the number of reported gaps, whatever the user asks for:
# a badly chosen model must never fill the database with report lines.
ABSOLUTE_MAX_GAPS = 5000

# Hard ceiling on the number of scanned values: the column is read in one go,
# so a model with millions of rows is refused instead of eating the worker.
ABSOLUTE_MAX_ROWS = 200000

# A hole wider than this is not a numbering gap but two unrelated series that
# happen to share a prefix (barcodes, VAT or legacy references).
MAX_GAP_SPAN = 1000000

# Reported numbers live in integer columns.
INT4_MAX = 2147483647


class SequenceGapReport(models.TransientModel):
    _name = 'sequence.gap.report'
    _description = 'Sequence Gap Report'

    model_name = fields.Char(
        string='Model', required=True, default='account.move',
        help="Technical name of the model to scan, for example account.move "
             "(invoices and journal entries), sale.order, purchase.order or "
             "stock.picking.")
    field_name = fields.Char(
        string='Numbered Field', required=True, default='name',
        help="Stored text field holding the sequence number, usually 'name'.")
    include_archived = fields.Boolean(
        string='Include Archived', default=True,
        help="Archived documents still consumed a number, so they count as "
             "present by default. Untick to scan active documents only.")
    max_gaps = fields.Integer(
        string='Maximum Gaps', required=True, default=500,
        help="Safety cap on the number of gaps listed. The report says so when "
             "more gaps than this exist.")
    state = fields.Selection(
        [('draft', 'Draft'), ('done', 'Done')], default='draft', required=True)
    summary = fields.Char(string='Result', readonly=True)
    truncated = fields.Boolean(string='Truncated', readonly=True)
    truncation_note = fields.Char(string='Truncation Note', readonly=True)
    line_ids = fields.One2many(
        'sequence.gap.line', 'report_id', string='Gaps', readonly=True)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _get_scan_target(self):
        """Validate the user input and return (recordset, field name)."""
        self.ensure_one()
        model_name = (self.model_name or '').strip()
        field_name = (self.field_name or '').strip()
        if not model_name or model_name not in self.env:
            raise UserError(_(
                'There is no model called "%s" in this database. Install the '
                'application that provides it, or scan another model such as '
                'sale.order, purchase.order or stock.picking.') % model_name)
        model = self.env[model_name]
        if model._abstract or model._transient:
            raise UserError(_(
                '"%s" does not store documents, so it has no numbering to '
                'check.') % model_name)
        field = model._fields.get(field_name)
        if field is None:
            raise UserError(_(
                'There is no field called "%(field)s" on "%(model)s".') % {
                    'field': field_name, 'model': model_name})
        if not field.store or field.type not in ('char', 'text'):
            raise UserError(_(
                'The field "%(field)s" of "%(model)s" is not a stored text '
                'field, so it cannot hold a sequence number.') % {
                    'field': field_name, 'model': model_name})
        return model, field_name

    @staticmethod
    def _affix_regex(affix):
        """Turn a sequence prefix or suffix into a pattern, None if unknown."""
        parts = PLACEHOLDER.split(affix or '')
        for index, part in enumerate(parts):
            if index % 2:
                width = DATE_PARTS.get(re.sub(r'^(range|current)_', '', part))
                if not width:
                    return None
                parts[index] = r'\d{%d}' % width
            else:
                parts[index] = re.escape(part)
        return ''.join(parts)

    def _suffixed_patterns(self):
        """Patterns of the sequences that print something after the number.

        Without them 'SO/0042/2026' would be read as number 2026.
        """
        patterns = []
        sequences = self.env['ir.sequence'].sudo().with_context(
            active_test=False).search_read(
                [('suffix', '!=', False)], ['prefix', 'suffix'], order='id')
        for sequence in sequences:
            prefix = self._affix_regex(sequence['prefix'])
            suffix = self._affix_regex(sequence['suffix'])
            literal = PLACEHOLDER.sub(
                '', (sequence['prefix'] or '') + sequence['suffix'])
            # with date parts only, any long number would match
            if prefix is None or suffix is None or not re.search(r'\D', literal):
                continue
            patterns.append(re.compile(r'^(%s)(\d+)(%s)\Z' % (prefix, suffix)))
        return patterns

    @staticmethod
    def _group_series(rows, field_name, patterns=()):
        """Split every value into prefix + number + suffix.

        Returns ({(prefix, suffix): [(number, row, value, width)]}, ids of the
        rows without a number).
        """
        series = {}
        ignored = set()
        for row in rows:
            value = (row.get(field_name) or '').strip()
            match = None
            for pattern in patterns:
                match = pattern.match(value)
                if match:
                    break
            match = match or (TRAILING_NUMBER.match(value) if value else None)
            if not match:
                ignored.add(row['id'])
                continue
            prefix, digits = match.group(1), match.group(2)
            suffix = match.group(3) if match.lastindex == 3 else ''
            series.setdefault((prefix, suffix), []).append(
                (int(digits), row, value, len(digits)))
        return series, ignored

    @staticmethod
    def _split_owners(entries, owner_field, always):
        """Separate the companies (or journals) that number on their own.

        Journal entries are numbered per journal. Elsewhere one sequence may
        serve all companies, so they are only separated when at least two
        numbers exist in more than one of them.
        """
        owners = {}
        shared = []
        for entry in entries:
            owner = entry[1].get(owner_field) if owner_field else False
            if owner:
                owners.setdefault(tuple(owner), []).append(entry)
            else:
                shared.append(entry)
        if len(owners) < 2:
            return [(False, entries)]
        if not always:
            seen, twice = {}, set()
            for owner, owned in owners.items():
                for entry in owned:
                    if seen.setdefault(entry[0], owner) != owner:
                        twice.add(entry[0])
            if len(twice) < 2:
                return [(False, entries)]
        return [(owner[1], owners[owner] + shared) for owner in sorted(owners)]

    @staticmethod
    def _find_gaps(entries, prefix, suffix, readable, hidden_label):
        """Return (gaps, skipped) for the missing ranges of one series.

        Every existing number counts, but only documents in "readable" are
        named. Holes wider than MAX_GAP_SPAN, or whose numbers do not fit in
        an integer column, are counted apart as implausible.
        """
        known = {}
        for number, row, value, width in entries:
            # duplicates are not gaps; name one the user can read, if any
            name = value if row['id'] in readable else False
            if number not in known or (name and not known[number][0]):
                known[number] = (name, width)
        gaps = []
        skipped = 0
        numbers = sorted(known)
        for lower, upper in zip(numbers, numbers[1:]):
            if upper - lower <= 1:
                continue
            if upper > INT4_MAX or upper - lower - 1 > MAX_GAP_SPAN:
                skipped += 1
                continue
            previous_value, previous_width = known[lower]
            next_value, next_width = known[upper]
            # pad the missing numbers like their neighbours are padded
            width = max(previous_width, next_width)
            gaps.append({
                'prefix': prefix,
                'first_number': lower + 1,
                'first_missing': prefix + str(lower + 1).zfill(width) + suffix,
                'last_missing': prefix + str(upper - 1).zfill(width) + suffix,
                'missing_count': upper - lower - 1,
                'previous_value': previous_value or hidden_label,
                'next_value': next_value or hidden_label,
            })
        return gaps, skipped

    def _scan_context(self):
        """Scan every company the user may access, not only the ticked ones."""
        self.ensure_one()
        context = {'active_test': not self.include_archived}
        companies = self.env.user.company_ids.ids
        if companies:
            context['allowed_company_ids'] = companies
        return context

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Sequence Gap Report'),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'context': dict(self.env.context),
        }

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def action_scan(self):
        """Read the numbered column once and report the holes it contains."""
        self.ensure_one()
        model, field_name = self._get_scan_target()
        max_gaps = min(max(self.max_gaps or 0, 1), ABSOLUTE_MAX_GAPS)

        owner_field = 'journal_id' if model._name == 'account.move' else 'company_id'
        owner = model._fields.get(owner_field)
        if not owner or not owner.store or owner.type != 'many2one':
            owner_field = False

        model = model.with_context(**self._scan_context())
        domain = [(field_name, '!=', False)]
        # as the user: refuses a model or field they may not read, and tells
        # which documents may be named
        readable_rows = model.search_read(
            domain, [field_name], limit=ABSOLUTE_MAX_ROWS + 1, order='id')
        # as superuser: a number held by a hidden document is not a gap
        rows = model.sudo().search_read(
            domain, [field_name] + ([owner_field] if owner_field else []),
            limit=ABSOLUTE_MAX_ROWS + 1, order='id')
        if len(rows) > ABSOLUTE_MAX_ROWS:
            # scanning fewer rows than exist would invent gaps: refuse instead
            raise UserError(_(
                '"%(model)s" holds more than %(cap)s numbered documents. '
                'Scan a narrower model, or a field with fewer values.') % {
                    'model': model._name, 'cap': ABSOLUTE_MAX_ROWS})
        readable = {row['id'] for row in readable_rows}
        series, ignored = self._group_series(
            rows, field_name, self._suffixed_patterns())
        hidden_label = _('(a document you may not read)')
        gaps, skipped, series_count = [], 0, 0
        for prefix, suffix in sorted(series):
            for owner_name, entries in self._split_owners(
                    series[prefix, suffix], owner_field,
                    owner_field == 'journal_id'):
                # a series the user sees nothing of is not even mentioned
                if not any(entry[1]['id'] in readable for entry in entries):
                    continue
                series_count += 1
                found, implausible = self._find_gaps(
                    entries, prefix, suffix, readable, hidden_label)
                gaps += [dict(gap, series_owner=owner_name) for gap in found]
                skipped += implausible

        self.line_ids.unlink()
        self.env['sequence.gap.line'].create([
            dict(vals, report_id=self.id) for vals in gaps[:max_gaps]])

        missing = sum(gap['missing_count'] for gap in gaps)
        truncated = len(gaps) > max_gaps
        note = False
        if truncated and (self.max_gaps or 0) > ABSOLUTE_MAX_GAPS:
            note = _(
                'Maximum Gaps was capped at %(cap)s: only the first %(kept)s '
                'gaps out of %(total)s are listed. Scan a narrower model to '
                'see the rest.') % {
                    'kept': max_gaps, 'total': len(gaps),
                    'cap': ABSOLUTE_MAX_GAPS}
        elif truncated:
            note = _(
                'Only the first %(kept)s gaps out of %(total)s are listed. '
                'Raise "Maximum Gaps" (up to %(cap)s) or scan a narrower '
                'model to see the rest.') % {
                    'kept': max_gaps, 'total': len(gaps),
                    'cap': ABSOLUTE_MAX_GAPS}
        parts = [_(
            'Scanned %(scanned)s document(s) in %(series)s numbering series: '
            '%(gaps)s gap(s) covering %(missing)s missing number(s). '
            '%(ignored)s value(s) without a trailing number were ignored.') % {
                'scanned': len(readable), 'series': series_count,
                'gaps': len(gaps), 'missing': missing,
                'ignored': len(ignored & readable)}]
        if skipped:
            parts.append(_(
                '%(skipped)s hole(s) wider than %(span)s numbers were skipped '
                'as implausible.') % {'skipped': skipped, 'span': MAX_GAP_SPAN})
        parts.append(_(
            'Documents you may not read are not named, and their numbers are '
            'not reported as gaps. A series in which you can read no document '
            'is left out.'))
        summary = ' '.join(parts)
        self.write({
            'state': 'done',
            'truncated': truncated,
            'summary': summary,
            'truncation_note': note,
        })
        return self._reopen()

    def action_reset(self):
        """Clear the result and go back to the scan parameters."""
        self.ensure_one()
        self.line_ids.unlink()
        self.write({
            'state': 'draft',
            'summary': False,
            'truncated': False,
            'truncation_note': False,
        })
        return self._reopen()

    def action_open_lines(self):
        """Open the gaps in a full list view, so they can be sorted/exported."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'sequence_gap_report.action_sequence_gap_line')
        action['domain'] = [('report_id', '=', self.id)]
        action['context'] = {'create': False, 'edit': False, 'delete': False}
        return action


class SequenceGapLine(models.TransientModel):
    _name = 'sequence.gap.line'
    _description = 'Sequence Gap'
    _order = 'prefix, first_number'
    _rec_name = 'first_missing'

    report_id = fields.Many2one(
        'sequence.gap.report', string='Report', required=True,
        ondelete='cascade', index=True)
    prefix = fields.Char(string='Series Prefix', readonly=True)
    series_owner = fields.Char(string='Company / Journal', readonly=True)
    first_number = fields.Integer(string='First Missing Number', readonly=True)
    first_missing = fields.Char(string='Missing From', readonly=True)
    last_missing = fields.Char(string='Missing To', readonly=True)
    missing_count = fields.Integer(string='Missing Numbers', readonly=True)
    previous_value = fields.Char(string='Document Before', readonly=True)
    next_value = fields.Char(string='Document After', readonly=True)
