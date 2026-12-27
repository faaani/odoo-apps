# Schedule Activities in Bulk

Odoo schedules activities one record at a time. Assigning a follow-up call to forty customers, or a review task on thirty suppliers, means opening forty records. This module adds a **Schedule Activity** action to Contacts: select the records, fill the activity once, and it is created on all of them.

## Installation
1. Open Apps, search for Schedule Activities in Bulk and click Install.
2. Only the standard mail module is required.

## Configuration
1. None for Contacts.
2. For another model with activities, an administrator can, in developer mode, create a server action under Settings &rarr; Technical &rarr; Server Actions for that model, of type Execute Code, with the code `action = env['ir.actions.actions']._for_xml_id('mass_schedule_activity.action_mass_activity_wizard')`, then click Create Contextual Action.

## Usage
1. Open the Contacts list, tick the records you want.
2. Choose Actions &rarr; Schedule Activity in the toolbar.
3. Pick the activity type, assignee and due date, add a summary, then click Schedule.
4. Each scheduled record now carries the activity, visible in its chatter and in the assignee's To-Do list.
5. Records you may not act on, records the assignee may not open and deleted records are skipped; the notification says which. Activities can be assigned to internal users only.

## Notes
Identical behavior on every supported series (14.0 – 20.0).

Free, LGPL-3, Odoo 14.0 – 20.0.

## Support

Questions, bugs or feature requests: f.ashraf.dev1@gmail.com
