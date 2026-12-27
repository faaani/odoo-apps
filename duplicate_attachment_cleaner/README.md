# Find Duplicate Attachments

The same PDF gets attached to the same record again and again, and Odoo keeps every copy as its own attachment. This module groups attachments by the checksum Odoo already stores and shows every group of identical files: how many copies exist, the space the extra copies account for, where they are and how many can be removed. Clean-up is a second, explicitly confirmed step that keeps one copy on every record that has the file.

## Two scopes
- **Same record only (default)** — a group is the same file attached several times to the same record.
- **Anywhere in the database** — also lists identical files on different records. Clean-up still keeps one copy on every record.

## What is never deleted
- The last copy on a record. Copies count as the same only with the same record, company, file name and description, and their bytes are compared before deleting.
- A copy used by a message, a template, a document or any other relational field.
- A copy whose link (`/web/image/<id>`, `/web/content/<id>` and the like) is written in text stored in the database.
- Public files, files shared by an access link, URL attachments and files that are not attached to a record.
- Files that store a binary field of a record, attachments of `ir.ui.view`, `ir.asset`, `ir.actions.report` and `ir.module.module`, and empty files.

So copies that were each sent in their own message are reported but stay. A link saved outside the database (a browser bookmark, another program) cannot be seen by the module: if it points at an extra copy without an access token, it stops working.

## Installation
1. Copy the `duplicate_attachment_cleaner` folder into your addons path.
2. Open Apps, click Update Apps List, search for Find Duplicate Attachments and click Install.
3. No dependency beyond the standard base module.

## Configuration
1. Nothing to configure. Access is granted to the Settings / Administration group only.
2. Choose the scope: Same record only (default) or Anywhere in the database.
3. Optional: raise "Ignore Files Smaller Than (KB)" to skip small icons and signatures.
4. Optional: change "Groups To List" if you want more or fewer groups on screen (1000 at most); the totals always cover the whole database.
5. Take a backup before your first clean-up, as you would for any bulk deletion.

## Usage
1. Go to Settings &rarr; Attachments &rarr; Find Duplicate Attachments.
2. Pick the scope, then click Scan for Duplicates. The result is a report: no attachment is modified.
3. Read the groups: file name, number of copies, how many can be removed, redundant space and where the copies are.
4. Untick any group you want to keep as it is.
5. Click "Clean Up Ticked Groups...", check the numbers, tick the confirmation box and click Delete Extra Copies.
6. The extra copies that nothing uses are deleted, and the scan is refreshed with a summary. Copies that Odoo does not let you delete, or whose contents cannot be confirmed, stay.

## Good to know
Odoo stores one physical file per checksum in the filestore, so the gain is a smaller attachment table and shorter attachment lists; files kept in the database also free their space. To find links, the scan and the clean-up read the text stored in the database, which takes longer on a large one.

## Notes
Identical behavior on every supported series (14.0 – 20.0).

Free, LGPL-3, Odoo 14.0 – 20.0.

## Support

Questions, bugs or feature requests: f.ashraf.dev1@gmail.com
