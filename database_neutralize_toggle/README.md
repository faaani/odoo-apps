# Sandbox Mode - Database Neutralize Toggle

One reversible switch that stops a restored database from sending real emails
or running live scheduled actions.

Everyone has done it: a production copy is restored for testing, and minutes
later it mails a customer or runs a live cron. Odoo's own `neutralize` is
command-line only, exists only on 16.0 and later, and cannot be undone. This
module gives you the same safety as a single toggle in General Settings - and
switching it back off restores your exact previous configuration.

## What it does

- **Snapshot first:** the active flag of every outgoing mail server, incoming
  mail server and scheduled action is saved before anything is touched.
- **Neutralize:** all outgoing mail servers, incoming mail servers and
  scheduled actions are deactivated in one click.
- **Warning banner:** a fixed red "SANDBOX MODE" banner is rendered
  server-side on every backend page - no JavaScript, no assets, pure inline CSS.
- **Exact restore:** switching the toggle off puts back the exact prior flags -
  a cron that was already disabled before stays disabled.
- **Safe by design:** enabling twice never overwrites the original snapshot;
  records deleted meanwhile are skipped; records created while sandboxed are
  left untouched.
- **Emails are really blocked:** also when no mail server is active and Odoo
  would use the one of its configuration file.
- **Stays safe after a cleanup:** when Odoo's own neutralize ran in the meantime,
  switching Sandbox Mode off does not switch the real servers and jobs on again.
- **Admin only:** everything is restricted to the Administration / Settings
  group, including direct RPC calls.
- **Clean uninstall:** uninstalling the module while Sandbox Mode is active
  automatically restores the saved state and removes the stored parameters -
  nothing is left neutralized behind.

## Installation

1. Copy the `database_neutralize_toggle` folder into your addons path.
2. Restart the Odoo server.
3. Activate developer mode, go to **Apps**, click **Update Apps List**.
4. Search for "Sandbox Mode" and click **Install**.

## Configuration

1. Open **Settings > General Settings** as an administrator.
2. Find the **Sandbox Mode** section.
3. There is exactly one switch - nothing else to configure.

## Usage

1. After restoring a production copy, turn **Sandbox Mode** on and save. All
   mail servers and scheduled actions are snapshotted and deactivated, and the
   red banner appears.
2. Test freely: no email leaves Odoo, and the scheduled actions are off.
3. To leave sandbox, turn the toggle off and save. The exact previous active
   flags are restored and the banner disappears.

## Honest limitations

- It deactivates **all** scheduled actions, with no exceptions - including
  Odoo's own maintenance crons, for as long as sandbox mode is on.
- Emails created in Sandbox Mode are not sent. Those Odoo tries to send at once
  are marked as failed. Those still waiting in the queue are sent when you switch
  it off, so cancel them first.
- Something you do while sandboxed can switch a scheduled action on, for example
  saving an automation rule. Saving the General Settings does not.
- It does not neutralize payment providers, webhooks or any other outbound
  integration - only mail servers and scheduled actions.
- The banner appears in the backend web client; it is not shown on
  website/portal pages.

## Support

Questions, issues or feature requests?
Contact [f.ashraf.dev1@gmail.com](mailto:f.ashraf.dev1@gmail.com)

License: LGPL-3
