# -*- coding: utf-8 -*-
# Part of attachment_upload_guard. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import io
import json
from unittest.mock import MagicMock, patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged
from werkzeug.datastructures import FileStorage

from ..controllers import main
from ..models import ir_http

MB = 1024 * 1024


@tagged('post_install', '-at_install')
class TestUploadGuard(TransactionCase):

    def setUp(self):
        super(TestUploadGuard, self).setUp()
        self._policy('exe,bat', 1)
        self.admin = self.env.ref('base.user_admin')
        self.files = self.env['ir.attachment'].with_user(self.admin)

    def _policy(self, extensions, max_mb):
        settings = self.env['res.config.settings'].create({
            'attachment_guard_enabled': True,
            'attachment_guard_extensions': extensions,
            'attachment_guard_max_mb': max_mb,
        })
        settings.set_values()

    def _refused(self, **vals):
        with self.assertRaises(UserError, msg=str(vals.get('name'))) as refused:
            self.files.create(vals)
        # a subclass would reach the screen as "Something went wrong"
        self.assertIs(type(refused.exception), UserError)

    def test_types_and_disguises(self):
        for name in ('a.exe', 'A.EXE', 'file.exe.', 'file.exe ', 'file.exe . .', '.bat'):
            self._refused(name=name, raw=b'x')
        for name in ('a.pdf', 'exe', 'a.exe.txt', 'notes.'):
            self.files.create({'name': name, 'raw': b'x'})
        clean = self.files.create({'name': 'a.txt', 'raw': b'x'})
        with self.assertRaises(UserError):
            clean.write({'name': 'a.exe.'})

    def test_size_limit(self):
        self.files.create({'name': 'ok.bin', 'raw': b'x' * MB})
        self._refused(name='big.bin', raw=b'x' * (MB + 1))
        self._refused(name='text.bin', raw='x' * (3 * MB))
        if hasattr(self.files, '_upload_file'):  # 20.0 streams to disk
            with self.assertRaises(UserError):
                self.files._upload_file(io.BytesIO(b'x' * (2 * MB)), {'name': 's.bin'})
        if 'datas' in self.env['ir.attachment']._fields:
            self._refused(name='both.bin', datas=b'eA==', raw=b'x' * (2 * MB))
        clean = self.files.create({'name': 'a.bin', 'raw': b'x'})
        with self.assertRaises(UserError):
            clean.write({'raw': b'x' * (2 * MB)})

    def test_extension_list_as_typed(self):
        self._policy('*.exe; .MSI bat.', 1)
        for name in ('a.exe', 'a.msi', 'a.bat'):
            self._refused(name=name, raw=b'x')
        self._policy('', 0)
        self.files.create({'name': 'a.exe', 'raw': b'x' * (2 * MB)})

    def test_caller_cannot_switch_it_off(self):
        with self.assertRaises(UserError):
            self.files.with_context(upload_guard_skip=True).create({'name': 'a.exe', 'raw': b'x'})
        self.files.sudo().with_context(upload_guard_skip=True).create({'name': 'a.exe', 'raw': b'x'})

    def _form_upload(self, name, content):
        """The route of form fields, without a server: its reply when refused."""
        route = main.UploadGuardBinary.upload_attachment.__wrapped__
        with patch.object(main, 'request', MagicMock()) as request:
            request.env = self.env(user=self.admin)
            request.httprequest.files.getlist.return_value = [
                FileStorage(io.BytesIO(content), filename=name)]
            return json.loads(route(main.UploadGuardBinary(), 'res.partner', '1', None))[0]

    def test_form_upload_says_why(self):
        self.assertIn('.exe', self._form_upload('a.exe', b'x')['error'])
        self.assertIn('1 MB', self._form_upload('big.bin', b'x' * (MB + 1))['error'])

    def test_chatter_upload_says_why(self):
        with patch.object(ir_http, 'request', MagicMock()) as request:
            request.httprequest.path = '/mail/attachment/upload'
            error = UserError('No such files here.')
            error.upload_refused = True
            self.env['ir.http']._handle_error(error)
        self.assertIn('No such files here.', request.make_response.call_args[0][0])
