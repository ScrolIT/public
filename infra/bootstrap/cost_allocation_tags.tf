# Activates tag keys as cost allocation tags, so Cost Explorer, Budgets and
# Cost Anomaly Detection can group and filter by them. The setting is
# account-wide and applies to every value of a key. It is not retroactive:
# spend before activation needs a backfill request in the Billing console.
#
# A key can only be activated once Billing has seen it on a resource, which is
# already the case for these tags (they come from default_tags in provider.tf).
# `Name` and `managed_by` are left out on purpose: `Name` is unique per
# resource and `managed_by` has a single value, so neither helps cost analysis.
locals {
  cost_allocation_tag_keys = toset(["project", "stage"])
}

# The resource was first applied under the name `this`. Keep this block until
# every state that applied it has been planned once with the new name.
moved {
  from = aws_ce_cost_allocation_tag.this
  to   = aws_ce_cost_allocation_tag.project_tags
}

resource "aws_ce_cost_allocation_tag" "project_tags" {
  for_each = local.cost_allocation_tag_keys

  tag_key = each.key
  status  = "Active"
}
