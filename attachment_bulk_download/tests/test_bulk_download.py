# -*- coding: utf-8 -*-
# Part of attachment_bulk_download. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
import io
import zipfile

from odoo.exceptions import UserError
from odoo.service import server
from odoo.tests import HttpCase, new_test_user, tagged

WIZARD = 'attachment.bulk.download.wizard'


@tagged('post_install', '-at_install')
class TestBulkDownload(HttpCase):

    @classmethod
    def base_url(cls):
        # with --http-port=0 the configuration does not say where the server is
        url = super(TestBulkDownload, cls).base_url()
        httpd = getattr(server.server, 'httpd', None)
        if url.endswith(':0') and httpd:
            return '%s%s' % (url[:-1], httpd.server_port)
        return url

    def setUp(self):
        super(TestBulkDownload, self).setUp()
        self.user = new_test_user(
            self.env, 'abd_employee', 'base.group_user', password='abd_employee_pw')
        other = self.env['res.company'].create({'name': 'ABD Other Company'})
        Partner = self.env['res.partner']
        self.visible = Partner.create({'name': 'Visible Contact'})
        # the standard multi-company rule hides this one from the employee
        self.hidden = Partner.create({'name': 'Hidden Contact', 'company_id': other.id})

    def _file(self, record, name, content=b'data', **vals):
        return self.env['ir.attachment'].create(dict(
            vals, name=name, raw=content,
            res_model=record._name, res_id=record.id))

    def _wizard(self, records, user=None):
        return self.env[WIZARD].with_user(user or self.user).create({
            'res_model': records._name,
            'res_ids': ','.join(str(i) for i in records.ids),
        })

    def _names(self, content):
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            return {name: archive.read(name) for name in archive.namelist()}

    def test_download_over_http(self):
        self._file(self.visible, 'contract.pdf', b'first')
        self._file(self.visible, 'contract.pdf', b'second')
        wizard = self._wizard(self.visible)
        self.authenticate('abd_employee', 'abd_employee_pw')
        response = self.url_open('/attachment_bulk_download/%s' % wizard.id)
        self.assertEqual(response.status_code, 200)
        self.assertIn('Visible%20Contact.zip', response.headers['Content-Disposition'])
        self.assertEqual(self._names(response.content), {
            'Visible Contact/contract.pdf': b'first',
            'Visible Contact/contract (2).pdf': b'second',
        })
        # a request prepared by somebody else looks like an unknown one
        foreign = self._wizard(self.visible, self.env.ref('base.user_admin'))
        response = self.url_open('/attachment_bulk_download/%s' % foreign.id)
        self.assertEqual(response.status_code, 404)

    def test_no_file_of_an_unreadable_record(self):
        self.assertFalse(self.env['res.partner'].with_user(self.user).search([('id', '=', self.hidden.id)]))
        self._file(self.visible, 'mine.txt')
        self._file(self.hidden, 'private.txt', b'secret')
        self._file(self.hidden, 'public.txt', b'secret', public=True)
        # own upload on a record the user can no longer read
        own = self._file(self.hidden, 'own.txt', b'secret')
        self.env.cr.execute('UPDATE ir_attachment SET create_uid=%s WHERE id=%s', (self.user.id, own.id))
        # a model the employee has no access to at all
        param = self.env['ir.config_parameter'].search([], limit=1)
        self._file(param, 'system.txt', b'secret', public=True)
        self.env.invalidate_all()

        wizard = self._wizard(self.visible + self.hidden)
        self.assertEqual(list(self._names(wizard._abd_build_zip()[1])), ['Visible Contact/mine.txt'])
        for records in (self.hidden, param):
            with self.assertRaises(UserError):
                self._wizard(records)._abd_build_zip()
        self.authenticate('abd_employee', 'abd_employee_pw')
        response = self.url_open('/attachment_bulk_download/%s' % self._wizard(self.hidden).id)
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(b'PK', response.content[:2])

    def test_names(self):
        twins = self.env['res.partner'].create([{'name': 'Sam Lee'}, {'name': 'Sam Lee'}])
        for partner in twins:
            self._file(partner, 'cv.pdf')
        long_name = 'x' * 150 + '.pdf'
        self._file(self.visible, long_name)
        self._file(self.visible, '../../etc/passwd')
        names = self._names(self._wizard(twins + self.visible)._abd_build_zip()[1])
        self.assertIn('Sam Lee (id %s)/cv.pdf' % twins[0].id, names)
        self.assertIn('Sam Lee (id %s)/cv.pdf' % twins[1].id, names)
        self.assertIn('Visible Contact/%s.pdf' % ('x' * 116), names)
        self.assertIn('Visible Contact/_.._etc_passwd', names)

    def test_limits(self):
        self._file(self.visible, 'big.bin', b'0' * (1024 * 1024 + 1))
        settings = self.env['res.config.settings']
        settings.create({'attachment_bulk_download_max_mb': 1}).execute()
        with self.assertRaises(UserError):
            self._wizard(self.visible)._abd_build_zip()
        settings.create({'attachment_bulk_download_max_mb': 0}).execute()
        self.assertEqual(self.env[WIZARD]._abd_max_mb(), 0)
        self.assertEqual(len(self._names(self._wizard(self.visible)._abd_build_zip()[1])), 1)
        # too many records: the dialog must say so, not "no files"
        res = self.env[WIZARD].with_context(
            active_model='res.partner', active_ids=list(range(1, 5002))
        ).default_get(['over_limit', 'attachment_count'])
        self.assertTrue(res['over_limit'])

    def test_offer_on_another_model(self):
        Action = self.env['ir.actions.act_window']
        get_view = getattr(Action, 'get_view', None) or Action.fields_view_get  # 15.0 and older
        arch = get_view(view_type='form')['arch']
        self.assertIn('binding_model_id', arch)
        action = self.env.ref('attachment_bulk_download.action_attachment_bulk_download').copy()
        action.binding_model_id = self.env['ir.model']._get('res.users')
        bindings = self.env['ir.actions.actions'].get_bindings('res.users')
        self.assertIn(action.id, [a['id'] for a in bindings.get('action', [])])
