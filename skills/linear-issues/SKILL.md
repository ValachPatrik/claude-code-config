---
name: linear-issues
description: Use before you create a Linear issue, split one, or set or change an issue's milestone, project or due date, and when a request asks which milestone an issue belongs to.
---

# Linear issues

## Milestone and due date

Unless the request names a milestone or says to leave it empty:

- **No deadline in the request:** set the project's next upcoming milestone. That is the open
  milestone with the nearest target date that has not passed. Set the issue's due date to that
  milestone's target date.
- **The request gives a deadline:** set the first milestone whose target date is on or after the
  deadline. Set the issue's due date to the deadline from the request, not the milestone's date.
- **No milestone fits** (none upcoming, or none after the deadline): leave the milestone empty, set
  only the due date that applies, and tell me.

Read the dates with `list_milestones` at the time you set them. Do not take them from memory or an
older message.

A milestone or due date set on a parent issue can move to its open sub-issues (it did in the UI, not
through the MCP `save_issue`). Read the open sub-issues before and after, set each one by this rule,
and name them in the report.

The Linear rules for PRs (one issue per PR, closing words) are in the `pull-requests` skill.
