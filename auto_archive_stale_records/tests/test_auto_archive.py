# -*- coding: utf-8 -*-
# Part of auto_archive_stale_records. License: LGPL-3 <https://www.gnu.org/licenses/lgpl-3.0.html>.
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAutoArchive(TransactionCase):

    def _partner(self, name, days=400, **vals):
        partner = self.env['res.partner'].create(dict(vals, name='AARTEST %s' % name))
        self._age(partner, days)
        return partner

    def _age(self, partner, days):
        flush = getattr(self.env, 'flush_all', None) or self.env['base'].flush
        flush()
        self.env.cr.execute(
            "UPDATE res_partner SET write_date = now() at time zone 'UTC' - %s * interval '1 day' "
            "WHERE id = %s", (days, partner.id))

    def _rule(self, **vals):
        return self.env['auto.archive.rule'].create(dict({
            'name': 'AARTEST rule',
            'model_id': self.env['ir.model']._get('res.partner').id,
            'filter_domain': "[('name', '=like', 'AARTEST %')]",
            'inactivity_days': 90,
            'enabled': True,
        }, **vals))

    def _cron(self):
        return self.env['auto.archive.rule']._cron_archive()

    def test_only_stale_records_covered_by_the_rule(self):
        stale = self._partner('stale')
        fresh = self._partner('fresh', days=89)
        other = self.env['res.partner'].create({'name': 'Not covered'})
        self._age(other, 400)
        user = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'AARTEST user', 'login': 'aartest'})
        user.active = False
        of_user = user.partner_id
        company = self.env['res.company'].create({'name': 'AARTEST company'}).partner_id
        self._age(of_user, 400)
        self._age(company, 400)
        rule = self._rule(enabled=False)
        self._cron()
        self.assertTrue(stale.active, 'a disabled rule does nothing')
        rule.enabled = True
        self.assertEqual(self._cron(), 1)
        self.assertFalse(stale.active)
        for kept in (fresh, other, of_user, company):
            self.assertTrue(kept.active, kept.name)

    def test_minimum_age_even_if_stored_value_is_zero(self):
        young = self._partner('young', days=6)
        rule = self._rule()
        with self.assertRaises(ValidationError):
            rule.inactivity_days = 0
        flush = getattr(self.env, 'flush_all', None) or self.env['base'].flush
        flush()
        self.env.cr.execute('UPDATE auto_archive_rule SET inactivity_days = 0 WHERE id = %s', (rule.id,))
        getattr(self.env, 'invalidate_all', None) and self.env.invalidate_all()
        rule._run_rule()
        self.assertTrue(young.active)

    def test_archives_through_action_archive_and_skips_refused_records(self):
        good, bad, kept, last = [self._partner(n) for n in ('good', 'bad', 'kept', 'last')]
        cls = type(self.env['res.partner'])
        original = cls.action_archive
        seen = []

        def action_archive(records):
            # stands for a model with its own checks
            seen.append(records.env.context.get('active_test', True))
            todo = records.filtered(lambda r: r.name != 'AARTEST kept')
            res = original(todo)
            if bad in records:
                raise UserError('This one may not be archived.')
            return res

        rule = self._rule()
        with patch.object(cls, 'action_archive', action_archive):
            self.assertEqual(self._cron(), 2)
        self.assertFalse(good.active)
        self.assertFalse(last.active)
        self.assertTrue(bad.active, 'the half-done archiving is rolled back')
        self.assertTrue(kept.active)
        self.assertEqual(rule.last_run_count, 2)
        self.assertTrue(all(seen), 'the model must not be called with active_test off')

    def test_broken_rule_does_not_stop_the_next(self):
        stale = self._partner('stale')
        broken = self._rule(name='AARTEST broken', sequence=1)
        self._rule(sequence=2)
        flush = getattr(self.env, 'flush_all', None) or self.env['base'].flush
        flush()
        self.env.cr.execute("UPDATE auto_archive_rule SET filter_domain = '[(' WHERE id = %s", (broken.id,))
        getattr(self.env, 'invalidate_all', None) and self.env.invalidate_all()
        self.assertEqual(self._cron(), 1)
        self.assertFalse(stale.active)

    def test_filter_with_relative_date_and_unusable_filter(self):
        stale = self._partner('stale')
        # what the filter editor writes for "today", "last 30 days", ...
        self._rule(filter_domain=(
            "[('name', '=like', 'AARTEST %'), ('create_date', '>', "
            "(context_today() + relativedelta(days=-3)).strftime('%Y-%m-%d'))]"))
        self.assertEqual(self._cron(), 1)
        self.assertFalse(stale.active)
        for wrong in ("['|', ('name', '=', 'x')]", "[('no_such_field', '=', 1)]", "[("):
            with self.assertRaises(Exception):
                with self.env.cr.savepoint():
                    self._rule(filter_domain=wrong)

    def test_preview_says_when_records_are_hidden(self):
        company = self.env['res.company'].create({'name': 'AARTEST company'})
        self._partner('here')
        self._partner('there', company_id=company.id)
        rule = self._rule(enabled=False)
        admin = self.env.ref('base.user_admin')
        action = rule.with_user(admin).with_context(
            allowed_company_ids=[self.env.ref('base.main_company').id]).action_preview()
        self.assertEqual(len(action['domain'][0][2]), 2)
        self.assertIn('1 of 2', action['name'])
