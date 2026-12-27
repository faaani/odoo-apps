# -*- coding: utf-8 -*-
# Part of attachment_upload_guard. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import base64
import re

from odoo import _, api, models, SUPERUSER_ID
from odoo.addons.base.models import ir_attachment as base_attachment
from odoo.exceptions import UserError
from odoo.tools import str2bool

PARAM_ENABLED = 'attachment_upload_guard.enabled'
PARAM_BLOCKED_EXT = 'attachment_upload_guard.blocked_extensions'
PARAM_MAX_MB = 'attachment_upload_guard.max_size_mb'
DEFAULT_BLOCKED = 'exe,bat,cmd,com,scr,pif,msi,jar,vbs,ps1,sh,dll'
DEFAULT_MAX_MB = 25
# ir.config_parameter.get_param() returns the DEFAULT for any falsy stored
# value, so "block nothing" cannot be stored as an empty string — it is kept
# as this sentinel instead.
NO_BLOCKED_SENTINEL = 'none'
# Attachments Odoo itself creates: web assets, view/report artefacts, module
# data. Blocking these would break the UI, so they are always allowed.
SYSTEM_MODELS = ('ir.ui.view', 'ir.asset', 'ir.actions.report', 'ir.module.module')


def _refusal(message):
    """A plain UserError, marked so upload routes can tell it apart. Not a
    subclass: the web client only shows the text of the standard classes."""
    error = UserError(message)
    error.upload_refused = True
    return error


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    @api.model
    def _upload_guard_config(self):
        icp = self.env['ir.config_parameter'].sudo()
        try:
            enabled = str2bool(icp.get_param(PARAM_ENABLED, 'True'))
        except ValueError:
            enabled = True
        try:
            max_mb = int(icp.get_param(PARAM_MAX_MB, DEFAULT_MAX_MB))
        except (TypeError, ValueError):
            max_mb = DEFAULT_MAX_MB
        raw = icp.get_param(PARAM_BLOCKED_EXT, DEFAULT_BLOCKED) or ''
        if raw.strip().lower() == NO_BLOCKED_SENTINEL:
            raw = ''
        # people also type "*.exe", or separate with spaces and semicolons
        blocked = {e.lstrip('*.').rstrip('.') for e in re.split(r'[\s,;]+', raw.lower())}
        blocked.discard('')
        return {'enabled': enabled, 'max_mb': max(max_mb, 0), 'blocked': blocked}

    @api.model
    def _upload_guard_size_of(self, vals):
        # like create(): "raw" wins over "datas" (which 20.0 no longer has)
        value = vals.get('raw')
        # a string in "raw" is plain text up to 19.0 and base64 since 20.0
        encoded = isinstance(value, str) and 'datas' not in self._fields
        if not value and 'datas' in self._fields:
            value, encoded = vals.get('datas'), True
        if isinstance(value, dict):  # 20.0: {'filename': ..., 'content': ...}
            value = value.get('content')
        if not value:
            return 0
        if hasattr(value, 'size'):  # 20.0 BinaryValue
            return value.size
        if encoded:
            try:
                return len(base64.b64decode(value))
            except Exception:  # noqa: BLE001 — unparsable payload is core's problem, not ours
                return 0
        return len(value.encode() if isinstance(value, str) else value)

    @api.model
    def _upload_guard_name_of(self, vals):
        name = vals.get('name')
        if not name:  # 20.0 takes the name from the file itself
            value = vals.get('raw')
            name = value.get('filename') if isinstance(value, dict) else getattr(value, 'filename', '')
        return name or ''

    @api.model
    def _upload_guard_extension(self, name):
        # Windows drops trailing dots and spaces ("a.exe." runs as "a.exe"),
        # and a file called just ".bat" is still a batch file
        name = re.sub(r'[\s.]+$', '', name)
        return name.rsplit('.', 1)[1].strip().lower() if '.' in name else ''

    @api.model
    def _upload_guard_check(self, vals, size=None):
        # env.su alone is NOT an exemption: the chatter/Discuss upload route
        # creates attachments with sudo() while env.uid stays the real user,
        # and that is exactly the path this policy must cover.
        if self.env.uid == SUPERUSER_ID:
            return  # module install, crons, mail gateway: genuine system work
        if self.env.su and vals.get('res_model') in SYSTEM_MODELS:
            return  # web assets / report artefacts, which must never be blocked
        # server code only: a remote caller chooses its context, but not sudo
        if self.env.su and self.env.context.get('upload_guard_skip'):
            return
        config = self._upload_guard_config()
        if not config['enabled']:
            return
        name = self._upload_guard_name_of(vals)
        ext = self._upload_guard_extension(name)
        if ext and ext in config['blocked']:
            raise _refusal(_(
                'Files of type ".%(ext)s" cannot be attached here. '
                'Blocked file types: %(list)s.'
            ) % {'ext': ext, 'list': ', '.join(sorted(config['blocked']))})
        if config['max_mb']:
            if size is None:
                size = self._upload_guard_size_of(vals)
            limit = config['max_mb'] * 1024 * 1024
            if size > limit:
                raise _refusal(_(
                    'The file "%(name)s" is %(size).1f MB, which is larger than '
                    'the %(max)s MB limit for attachments.'
                ) % {'name': name or _('unnamed'),
                     'size': size / (1024.0 * 1024.0), 'max': config['max_mb']})

    @api.model_create_multi
    def create(self, vals_list):
        # 20.0 streams form uploads to disk: no content here, only its size
        flag = getattr(base_attachment, 'CREATE_FROM_STREAM_FLAG', None)
        streamed = flag is not None and self.env.context.get('ir_attachment_from_stream') is flag
        for vals in vals_list:
            self._upload_guard_check(vals, size=vals.get('file_size') if streamed else None)
        return super(IrAttachment, self).create(vals_list)

    def write(self, vals):
        # renaming a clean file to .exe, or swapping its payload for an
        # oversized one, must not slip past a create-only guard
        if 'name' in vals or 'datas' in vals or 'raw' in vals:
            for record in self:
                merged = {
                    'name': vals.get('name', record.name),
                    'res_model': vals.get('res_model', record.res_model),
                }
                if 'datas' in vals or 'raw' in vals:
                    merged['datas'] = vals.get('datas')
                    merged['raw'] = vals.get('raw')
                    self._upload_guard_check(merged)
                else:
                    # size unchanged: only re-check the name policy
                    self._upload_guard_check(merged)
        return super(IrAttachment, self).write(vals)
