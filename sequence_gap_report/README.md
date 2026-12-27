# Sequence Gap Report

Document numbers can have holes: a deleted draft or order, or a number that was drawn and never used. Auditors and tax authorities ask about them. This module adds a read-only wizard that scans any numbered field of any model and lists every missing number, series by series, with the documents that sit just before and just after the hole.

- Works on any model: `account.move`, `sale.order`, `purchase.order`, `stock.picking`, or anything else. Depends on `base` only.
- Splits each number into a prefix and its counter, so series with different prefixes (a year, a month, a journal) never mix. Suffixes are recognised when they come from an Odoo sequence; other values that do not end in digits are ignored and counted.
- A cancelled or draft document that still has its number is not a gap.
- Companies that number on their own are listed apart (journal entries: each journal). One sequence shared by several companies is read as one series.
- Shows the document before and after every gap, and preserves zero padding in the missing numbers.
- Reads the number column (up to 200,000 numbered documents per scan), with a cap on the number of reported gaps and a clear message when the report is truncated.
- Documents you may not read are not named, and their numbers are not reported as gaps. A series in which you can read no document is left out.
- Strictly read-only: nothing is created, modified or renumbered.

## Installation
1. Copy the `sequence_gap_report` folder into your addons directory.
2. Open Apps, click Update Apps List and search for Sequence Gap Report.
3. Click Install. Only the standard `base` module is required.

## Configuration
1. None. The report is available under Settings &rarr; Sequence Gap Report.
2. The wizard opens on `account.move` / `name`; type any other model and field if you scan something else.
3. Maximum Gaps (default 500) caps how many gaps are listed; the report says so when there are more.

## Usage
1. Go to Settings &rarr; Sequence Gap Report.
2. Enter the model to scan and the field holding the number, usually `name`.
3. Keep Include Archived ticked: archived documents still consumed their number.
4. Click Scan for Gaps. Each line shows the first and last missing number, how many numbers the hole covers, and the documents immediately before and after it.
5. Click Open Full List to sort, group or export the result; click New Scan to check another model.

## Notes
Identical behavior on every supported series (14.0 – 20.0).

Free, LGPL-3, Odoo 14.0 – 20.0.

## Support

Questions, bugs or feature requests: f.ashraf.dev1@gmail.com
