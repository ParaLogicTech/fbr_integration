import json
from typing import ClassVar
from unittest.mock import patch

import frappe
import requests
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

from fbr_integration.fbr_integration import fbr_pos_integration as pos
from fbr_integration.fbr_integration.utils import FBRConnectionError, FBRRequestError, FBRResponseError
from fbr_integration.tests.utils import (
	FURTHER_TAX,
	HS_CODE,
	ITEM,
	OTHER_CODE_ITEM,
	OTHER_HS_CODE,
	SALES_TAX,
	TEST_RECORDS,
	FBRTestCase,
	get_last_request_name,
	get_request_logs,
	make_item_tax_template,
	make_tax_invoice,
)

test_dependencies = TEST_RECORDS

POST_URL = "http://fbr-pos.test/invoice"
FBR_NUMBER = "123456TEST0000001"


# The replies' fields are the ones the integration reads: this format isn't checked against a real FBR POS service

def get_accepted_reply(invoice_number=FBR_NUMBER):
	return {
		"InvoiceNumber": invoice_number,
		"Code": "100",
		"Response": "Fiscal Invoice Number generated successfully.",
		"Errors": None,
	}


def get_rejected_reply(errors, code="101", response="Invoice not generated."):
	return {"InvoiceNumber": "Not Available", "Code": code, "Response": response, "Errors": errors}


class FBRPOSTestCase(FBRTestCase):
	settings_doctype = "FBR POS Settings"
	enable_field = "enable_fbr_pos"
	settings: ClassVar[dict] = {
		"post_invoice_data_endpoint": POST_URL,
		"post_invoice_auth_token": "test-token",
		"default_fbr_pos_id": 987654,
		"ignore_connection_error_on_submit": 1,
	}

	def make_unposted_invoice(self, **values):
		"""Submitted while the FBR POS service can't be reached"""
		self.reply(POST_URL, requests.exceptions.ConnectionError("NewConnectionError: Connection refused"))
		return make_tax_invoice(submit=True, **values)


class TestFBRPOSValues(FBRPOSTestCase):
	"""What an invoice reports to FBR"""

	def test_values(self):
		invoice = make_tax_invoice([(ITEM, 2, 100), (OTHER_CODE_ITEM, 1, 50)], [(SALES_TAX, 18), (FURTHER_TAX, 4)])
		self.assertEqual((invoice.is_fbr_pos_invoice, invoice.fbr_pos_id), (1, 987654))
		self.assertEqual([
			(d.fbr_pos_pct_code, d.fbr_pos_quantity, d.fbr_pos_sale_value, d.fbr_pos_tax_rate, d.fbr_pos_tax_charged,
				d.fbr_pos_further_tax, d.fbr_pos_total_amount)
			for d in invoice.fbr_pos_items
		], [
			(HS_CODE, 2, 200, 18, 36, 8, 244),
			(OTHER_HS_CODE, 1, 50, 18, 9, 2, 61),
		])
		self.assertEqual(
			(invoice.fbr_pos_total_quantity, invoice.fbr_pos_total_sale_value, invoice.fbr_pos_total_tax_charged,
				invoice.fbr_pos_further_tax, invoice.fbr_pos_total_bill_amount),
			(3, 250, 45, 10, 305),
		)

	def test_which_invoices_are_reported(self):
		self.assertEqual(make_tax_invoice(has_stin=0).is_fbr_pos_invoice, 0)

		untaxed = make_tax_invoice(taxes=[])
		self.assertEqual((untaxed.is_fbr_pos_invoice, untaxed.fbr_pos_items, untaxed.fbr_pos_id), (0, [], None))

		no_tax = make_item_tax_template("_Test FBR No Tax", {SALES_TAX: 0})
		invoice = make_tax_invoice([(ITEM, 1, 100), (ITEM, 1, 200, {"item_tax_template": no_tax})])
		self.assertEqual([d.fbr_pos_sale_value for d in invoice.fbr_pos_items], [100])
		self.assertEqual(invoice.fbr_pos_total_sale_value, 100)

		self.change_settings(enable_fbr_pos=0)
		self.assertEqual(make_tax_invoice().is_fbr_pos_invoice, 0)

	def test_posting_time_cannot_be_set(self):
		self.assertRaises(frappe.ValidationError, make_tax_invoice, set_posting_time=1)

	def test_invoice_data(self):
		invoice = make_tax_invoice()
		data = pos.get_invoice_data(invoice)
		self.assertEqual((data.USIN, data.RefUSIN, data.POSID, data.InvoiceType, data.PaymentMode, data.BuyerNTN),
			(invoice.name, None, 987654, 1, 5, "1234567-8"))
		self.assertEqual((data.TotalQuantity, data.TotalSaleValue, data.TotalTaxCharged, data.TotalBillAmount),
			(2, 200, 36, 236))

		row = data.Items[0]
		self.assertEqual((row.ItemCode, row.PCTCode, row.InvoiceType, row.Quantity, row.SaleValue, row.TaxRate, row.TaxCharged),
			(ITEM, HS_CODE, 1, 2, 200, 18, 36))

	def test_returns_are_reported(self):
		invoice = self.make_unposted_invoice()
		self.reply(POST_URL, get_accepted_reply())
		return_invoice = make_sales_return(invoice.name)
		return_invoice.insert()
		return_invoice.submit()

		data = self.get_sent()
		self.assertEqual((data["InvoiceType"], data["RefUSIN"], data["TotalSaleValue"], data["TotalBillAmount"]),
			(3, invoice.name, -200, -236))

	def test_payment_modes(self):
		def get_mode(*modes, **values):
			return pos.get_payment_mode(frappe._dict({
				"payments": [frappe._dict({"mode_of_payment": mode, "amount": amount}) for mode, amount in modes],
				**values,
			}), as_str=True)

		for mode_type in ("Cash", "Card", "Cheque"):
			frappe.get_doc({
				"doctype": "Mode of Payment", "mode_of_payment": f"_Test FBR {mode_type}", "type": mode_type,
			}).insert()
			self.assertEqual(get_mode((f"_Test FBR {mode_type}", 100)), mode_type.upper())

		self.assertEqual(get_mode(("_Test FBR Cash", 100), ("_Test FBR Card", 50)), "MIXED")
		self.assertEqual(get_mode(("_Test FBR Cash", 100), ("_Test FBR Card", 0)), "CASH")
		self.assertEqual(get_mode(), "MIXED")
		self.assertEqual(get_mode(redeem_loyalty_points=1, loyalty_points=10), "LOYALTY_CARD")
		self.assertEqual(get_mode(("_Test FBR Cash", 100), redeem_loyalty_points=1, loyalty_points=10), "MIXED")


class TestFBRPOSPosting(FBRPOSTestCase):
	def assert_not_posted(self, invoice, exception, error_type, message=None):
		with self.assertRaises(exception) as error:
			pos.sync_fbr_pos_invoice(invoice.name, checked_request=get_last_request_name(invoice))
		if message:
			self.assertIn(message, str(error.exception))

		invoice.reload()
		self.assertFalse(invoice.fbr_pos_invoice_no)

		log = get_request_logs(invoice)[-1]
		self.assertEqual((log.status, log.request_description), ("Failed", error_type))
		return log

	def test_post_on_submit(self):
		self.reply(POST_URL, get_accepted_reply())
		invoice = make_tax_invoice(submit=True)

		invoice.reload()
		self.assertEqual(invoice.fbr_pos_invoice_no, FBR_NUMBER)
		self.assertIn("<svg", invoice.fbr_pos_qrcode)
		self.assertEqual(json.loads(invoice.fbr_pos_json_data), self.get_sent())
		self.assertEqual(self.replies.calls[0].request.headers["Authorization"], "Bearer test-token")
		self.assertEqual([(d.status, d.request_id) for d in get_request_logs(invoice)], [("Completed", FBR_NUMBER)])

	def test_submit_without_connection(self):
		invoice = self.make_unposted_invoice()
		self.assertEqual(invoice.docstatus, 1)
		self.assertFalse(invoice.fbr_pos_invoice_no)
		self.assertIn("connection error", frappe.message_log[-1].message)

		self.reply(POST_URL, get_accepted_reply())
		self.assertEqual(pos.sync_fbr_pos_invoice(invoice.name), FBR_NUMBER)
		self.assertEqual(sorted(d.status for d in get_request_logs(invoice)), ["Completed", "Failed"])

		# Posted once
		self.assertIsNone(pos.sync_fbr_pos_invoice(invoice.name))
		self.assertEqual(len(self.replies.calls), 2)

	def test_logs_are_written_before_the_form_reloads(self):
		with patch.object(pos, "log_fbr_request", wraps=pos.log_fbr_request) as log_request:
			def check_log(auto_commit, enqueue):
				kwargs = log_request.call_args.kwargs
				self.assertEqual((kwargs["auto_commit"], kwargs["enqueue"]), (auto_commit, enqueue))

			# Submitted anyway: saved with the invoice
			invoice = self.make_unposted_invoice()
			check_log(auto_commit=False, enqueue=False)

			self.reply(POST_URL, get_rejected_reply("POSID is not registered"))
			self.assertRaises(FBRResponseError, pos.sync_fbr_pos_invoice, invoice.name)
			check_log(auto_commit=True, enqueue=False)

			# A failed submission is rolled back, but not its log
			draft = make_tax_invoice()
			self.reply(POST_URL, get_rejected_reply("POSID is not registered"))
			self.assertRaises(FBRResponseError, draft.submit)
			check_log(auto_commit=True, enqueue=True)

	def test_number_is_committed_with_the_log(self):
		invoice = self.make_unposted_invoice()
		numbers = []
		self.commit.side_effect = lambda: numbers.append(
			frappe.db.get_value("Sales Invoice", invoice.name, "fbr_pos_invoice_no"),
		)
		self.reply(POST_URL, get_accepted_reply())
		pos.post_fbr_pos_invoice(invoice)
		self.assertEqual(numbers[0], FBR_NUMBER)

	def test_connection_required_on_submit(self):
		self.change_settings(ignore_connection_error_on_submit=0)
		invoice = make_tax_invoice()
		self.reply(POST_URL, requests.exceptions.ConnectionError("Connection refused"))
		self.assertRaises(FBRConnectionError, invoice.submit)

	def test_unclear_submission_is_not_posted_again(self):
		self.change_settings(ignore_connection_error_on_submit=0)
		invoice = make_tax_invoice()
		# Kept from a submission that was rolled back
		pos.log_fbr_pos_request("Failed", invoice.name, {}, error_type="Connection Timeout")

		invoice.submit()
		self.assertEqual(len(self.replies.calls), 0)
		self.assertIn("no clear answer", frappe.message_log[-1].message)

	def test_rejected_on_submit(self):
		invoice = make_tax_invoice()
		self.reply(POST_URL, get_rejected_reply("POSID is not registered"))
		self.assertRaises(FBRResponseError, invoice.submit)

	def test_rejected_invoice(self):
		invoice = self.make_unposted_invoice()
		reply = get_rejected_reply("POSID is not registered")
		self.reply(POST_URL, reply)
		log = self.assert_not_posted(invoice, FBRResponseError, "FBR POS Error", message="POSID is not registered")
		self.assertEqual(json.loads(log.output), reply)

	def test_invalid_replies(self):
		invoice = self.make_unposted_invoice()

		self.reply(POST_URL, get_rejected_reply(None, response="Invoice not generated."))
		self.assert_not_posted(invoice, FBRResponseError, "Invalid Response Code", message="Invoice not generated.")

		for body in ({}, []):
			self.reply(POST_URL, body)
			self.assert_not_posted(invoice, FBRResponseError, "Invalid Response Code")

		for invoice_number in (None, "Not Available"):
			self.reply(POST_URL, get_accepted_reply(invoice_number))
			self.assert_not_posted(invoice, FBRResponseError, "Invoice Number Not Available")

		for body in ("", "<html>Service Unavailable</html>"):
			self.reply(POST_URL, body)
			self.assert_not_posted(invoice, FBRRequestError, "Request Error")

	def test_failed_requests(self):
		invoice = self.make_unposted_invoice()

		self.reply(POST_URL, requests.exceptions.ReadTimeout("Read timed out."))
		self.assert_not_posted(invoice, FBRConnectionError, "Connection Timeout")

		self.reply(POST_URL, requests.exceptions.ConnectionError("Connection aborted."))
		self.assert_not_posted(invoice, FBRConnectionError, "Connection Error")

		self.reply(POST_URL, "Error from FBR", status=500)
		log = self.assert_not_posted(invoice, FBRRequestError, "HTTP Error", message="500")
		self.assertEqual(log.output, "Error from FBR")

	def test_background_posting(self):
		failing = self.make_unposted_invoice()
		posted = self.make_unposted_invoice()

		self.reply(POST_URL, requests.exceptions.ConnectionError("Connection refused"))
		self.reply(POST_URL, get_accepted_reply())
		with patch.object(frappe.local.db, "rollback") as rollback:
			pos.post_fbr_pos_invoices_without_number()

		rollback.assert_called_once()
		self.assertFalse(frappe.db.get_value("Sales Invoice", failing.name, "fbr_pos_invoice_no"))
		self.assertEqual(frappe.db.get_value("Sales Invoice", posted.name, "fbr_pos_invoice_no"), FBR_NUMBER)
		self.assertTrue(frappe.db.exists("Error Log", {"reference_doctype": "Sales Invoice", "reference_name": failing.name}))

	def test_unclear_answers_are_not_retried(self):
		self.reply(POST_URL, requests.exceptions.ReadTimeout("Read timed out."))
		unclear = make_tax_invoice(submit=True)
		self.assertIn("no clear answer", frappe.message_log[-1].message)
		not_reached = self.make_unposted_invoice()

		self.reply(POST_URL, get_accepted_reply())
		pos.post_fbr_pos_invoices_without_number()
		self.assertEqual(len(self.replies.calls), 3)
		self.assertTrue(frappe.db.get_value("Sales Invoice", not_reached.name, "fbr_pos_invoice_no"))
		self.assertFalse(frappe.db.get_value("Sales Invoice", unclear.name, "fbr_pos_invoice_no"))

		# But by a person who checked with FBR
		self.assertRaisesRegex(frappe.ValidationError, "Check with FBR", pos.sync_fbr_pos_invoice, unclear.name)
		self.reply(POST_URL, get_accepted_reply("123456TEST0000002"))
		self.assertEqual(pos.sync_fbr_pos_invoice(unclear.name, checked_request=get_last_request_name(unclear)), "123456TEST0000002")

	def test_disabled(self):
		invoice = self.make_unposted_invoice()
		with patch.dict(frappe.local.conf, {"enable_fbr_pos": 0}):
			self.assertRaises(frappe.ValidationError, pos.sync_fbr_pos_invoice, invoice.name)
			pos.post_fbr_pos_invoices_without_number()

		self.assertEqual(len(self.replies.calls), 1)

	def test_missing_url(self):
		invoice = self.make_unposted_invoice()
		self.change_settings(post_invoice_data_endpoint="")
		self.assertRaises(frappe.ValidationError, pos.sync_fbr_pos_invoice, invoice.name)

	def test_cancel(self):
		self.reply(POST_URL, get_accepted_reply())
		invoice = make_tax_invoice(submit=True)
		invoice.reload()
		frappe.db.savepoint("before_cancel")
		self.assertRaisesRegex(frappe.ValidationError, "already posted", invoice.cancel)
		frappe.db.rollback(save_point="before_cancel")

		self.make_unposted_invoice().cancel()

	def test_posting_needs_submit_permission(self):
		invoice = self.make_unposted_invoice()
		user = frappe.get_doc("User", "test1@example.com")
		user.set("roles", [])
		user.add_roles("Employee")
		frappe.set_user(user.name)
		self.assertRaises(frappe.PermissionError, pos.sync_fbr_pos_invoice, invoice.name)
