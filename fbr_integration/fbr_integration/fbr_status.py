import json

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, cstr, get_datetime, now_datetime

from fbr_integration.fbr_integration.fbr_di_integration import check_fbr_di_enabled, is_fbr_di_paused
from fbr_integration.fbr_integration.fbr_pos_integration import check_fbr_pos_enabled

REJECTED_ERROR_TYPES = ("FBR DI Error", "FBR POS Error")

# Digital Invoicing's "Some thing went wrong. Please try again later."
INTERNAL_ERROR_CODE = "500"

# The connection was never made, so FBR can't have received the invoice
UNREACHABLE_ERRORS = ("ConnectTimeout", "NewConnectionError", "NameResolutionError")

# FBR refused the security token, so it didn't read the invoice
UNAUTHORIZED_ERRORS = ("401 Client Error", "403 Client Error")

# Posted again without asking anyone: FBR didn't get the invoice, or answered that it isn't registered
RETRY_STATUSES = ("Not Posted", "Not Reached", "Not Authorized", "Internal Error", "Rejected")

# Longer than a request can take
QUEUED_MINUTES = 5


def set_fbr_status_onload(invoice, method=None):
	invoice.set_onload("fbr_status", get_fbr_status(invoice))


def get_fbr_status(invoice):
	"""Posting status for each FBR service the invoice is reported to"""
	if invoice.docstatus != 1:
		return []

	out = []
	if cint(invoice.get("is_fbr_di_invoice")):
		out.append(get_service_status(invoice, "FBR DI", invoice.get("fbr_di_invoice_no"), check_fbr_di_enabled(),
			is_fbr_di_paused()))
	if cint(invoice.get("is_fbr_pos_invoice")):
		out.append(get_service_status(invoice, "FBR POS", invoice.get("fbr_pos_invoice_no"), check_fbr_pos_enabled()))

	return [d for d in out if d]


def lock_invoice(sales_invoice):
	"""The invoice, locked. Reads after this see the request logs of a job it waited for."""
	# Starts a new snapshot, after the lock: an older one would miss those logs. Nothing is written before this.
	frappe.db.commit()  # nosemgrep
	frappe.db.sql("select name from `tabSales Invoice` where name = %s for update", sales_invoice)
	return frappe.get_doc("Sales Invoice", sales_invoice, for_update=True)


def can_retry(invoice, service):
	"""Whether an invoice without a number can be posted in the background"""
	return get_service_status(invoice, service, None, enabled=True).status in RETRY_STATUSES


def validate_can_post(invoice, service, checked_request=None):
	"""checked_request: the request someone checked with FBR. A newer one needs another check."""
	status = get_service_status(invoice, service, None, enabled=True)
	if status.status == "Posting":
		frappe.throw(_("Sales Invoice {0} is being posted to FBR").format(frappe.bold(invoice.name)))

	if status.status not in RETRY_STATUSES and status.request != checked_request:
		frappe.throw(_("FBR may already have registered Sales Invoice {0}. Check with FBR before posting it again.").format(
			frappe.bold(invoice.name),
		))


def get_service_status(invoice, service, invoice_number, enabled, paused=False):
	log = get_last_request(invoice, service, posted=bool(invoice_number))
	status = frappe._dict({
		"service": service,
		"invoice_number": invoice_number,
		"time": log.modified if log else None,
		"request": log.name if log else None,
	})

	if invoice_number:
		status.status = "Posted"
	elif not enabled:
		return None
	elif log and log.status == "Completed":
		status.status = "Number Not Saved"
		status.invoice_number = log.request_id
	elif log and log.status == "Failed":
		set_failed_status(status, log)
	elif log and log.status == "Queued":
		is_running = get_datetime(log.modified) > add_to_date(now_datetime(), minutes=-QUEUED_MINUTES)
		status.status = "Posting" if is_running else "No Clear Answer"
	else:
		status.status = "Paused" if paused else "Not Posted"

	return status


def get_last_request(invoice, service, posted=False):
	logs = frappe.get_all("Integration Request", {
		"integration_request_service": service,
		"reference_doctype": invoice.doctype,
		"reference_docname": invoice.name,
		# A deleted invoice's name can be used again, and its logs stay
		"creation": [">=", invoice.creation],
		"status": "Completed" if posted else ["in", ["Queued", "Completed", "Failed"]],
	}, ["name", "status", "modified", "request_id", "request_description", "output", "error"], order_by="creation desc", limit=1)
	return logs[0] if logs else None


def set_failed_status(status, log):
	status.reasons = get_rejection_reasons(log.output)
	is_rejected = log.request_description in REJECTED_ERROR_TYPES
	if status.service == "FBR DI" and log.request_description == "Invalid Response Code":
		is_rejected = bool(status.reasons)

	if log.request_id and log.request_id != "Not Available":
		status.status = "No Clear Answer"
	elif is_rejected:
		status.status = "Internal Error" if is_internal_error(log.output) else "Rejected"
	elif any(d in cstr(log.error) for d in UNAUTHORIZED_ERRORS):
		status.status = "Not Authorized"
	elif any(d in cstr(log.error) for d in UNREACHABLE_ERRORS):
		status.status = "Not Reached"
	else:
		status.status = "No Clear Answer"


def is_internal_error(output):
	validation = get_reply(output).get("validationResponse")
	return isinstance(validation, dict) and cstr(validation.get("errorCode")) == INTERNAL_ERROR_CODE


def get_reply(output):
	try:
		reply = json.loads(output or "{}")
	except ValueError:
		return {}

	return reply if isinstance(reply, dict) else {}


def get_rejection_reasons(output):
	"""FBR's own words, from the reply of either service"""
	reply = get_reply(output)
	if reply.get("Errors") or reply.get("Response"):
		return [cstr(d) for d in (reply.get("Errors"), reply.get("Response")) if d]

	validation = reply.get("validationResponse")
	if not isinstance(validation, dict):
		return []

	reason = validation.get("error") or validation.get("errorCode")
	if reason:
		return [cstr(reason)]

	rows = validation.get("invoiceStatuses")
	return [
		_("Row #{0}: {1}").format(row.get("itemSNo"), row.get("error") or row.get("errorCode"))
		for row in (rows if isinstance(rows, list) else [])
		if isinstance(row, dict) and (row.get("error") or row.get("errorCode"))
	]
