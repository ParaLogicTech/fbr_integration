import json
from typing import ClassVar
from unittest.mock import patch

import frappe
import requests
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from erpnext.stock.doctype.item.test_item import make_item
from frappe.utils import add_days, add_to_date, now_datetime, nowdate

from fbr_integration.fbr_integration import fbr_di_integration as di
from fbr_integration.fbr_integration.utils import FBRConnectionError, FBRRequestError, FBRResponseError
from fbr_integration.tests.utils import (
	COMPANY,
	EXTRA_TAX,
	FURTHER_TAX,
	HS_CODE,
	ITEM,
	NO_CODE_ITEM,
	OTHER_CODE_ITEM,
	OTHER_HS_CODE,
	REGISTERED,
	SALES_TAX,
	SAME_CODE_ITEM,
	TEST_RECORDS,
	UNREGISTERED,
	FBRTestCase,
	get_last_request_name,
	get_request_logs,
	make_address,
	make_item_tax_template,
	make_tax_invoice,
)

test_dependencies = TEST_RECORDS

GATEWAY = "https://gw.fbr.gov.pk/di_data/v1/di"
POST_URL = f"{GATEWAY}/postinvoicedata_sb"
VALIDATE_URL = f"{GATEWAY}/validateinvoicedata_sb"

STANDARD_RATE = "Goods at standard rate (default)"
THIRD_SCHEDULE = " 3rd Schedule Goods "
FBR_NUMBER = "7654321DITEST000001"


# The replies follow the format of FBR's Digital Invoicing gateway, with made-up values

def get_accepted_reply(invoice_number=FBR_NUMBER, rows=1):
	reply = {
		"invoiceNumber": invoice_number,
		"dated": "2026-01-15 12:00:00",
		"validationResponse": {
			"statusCode": "00",
			"status": "Valid",
			"error": "",
			"invoiceStatuses": [{
				"itemSNo": str(i),
				"statusCode": "00",
				"status": "Valid",
				"invoiceNo": f"{invoice_number}-{i}",
				"errorCode": "",
				"error": "",
			} for i in range(1, rows + 1)],
		},
	}
	if not invoice_number:
		del reply["invoiceNumber"]

	return reply


def get_rejected_reply(error, error_code, **values):
	return {
		"dated": "2026-01-15 12:00:00",
		"validationResponse": {
			"statusCode": "01",
			"status": "Invalid",
			"errorCode": error_code,
			"error": error,
			**values,
		},
	}


def get_rejected_row_reply(error, error_code):
	return get_rejected_reply("", None, invoiceStatuses=[
		{"itemSNo": "1", "statusCode": "00", "status": "Valid", "invoiceNo": None, "errorCode": "", "error": ""},
		{"itemSNo": "2", "statusCode": "01", "status": "Invalid", "invoiceNo": None, "errorCode": error_code,
			"error": error},
	])


class FBRDITestCase(FBRTestCase):
	settings_doctype = "FBR Digital Invoicing Settings"
	enable_field = "enable_fbr_di"
	settings: ClassVar[dict] = {
		"security_token": "test-token",
		"use_sandbox": 1,
		"pause_posting": 0,
		"starting_date": None,
		"is_realtime": 0,
		"posting_role": None,
		"merge_hs_codes": 0,
		"validate_on_submit": 0,
	}


class TestFBRDIValues(FBRDITestCase):
	"""What an invoice reports to FBR"""

	def get_rows(self, invoice, *fields):
		return [tuple(row.get(f) for f in fields) for row in invoice.fbr_di_items]

	def test_line_values(self):
		invoice = make_tax_invoice([(ITEM, 2, 100), (OTHER_CODE_ITEM, 1, 50)],
			[(SALES_TAX, 18), (FURTHER_TAX, 4), (EXTRA_TAX, 2)])

		self.assertEqual(invoice.is_fbr_di_invoice, 1)
		self.assertEqual(self.get_rows(invoice, "fbr_di_hs_code", "fbr_di_quantity", "fbr_di_sale_value", "fbr_di_tax_rate",
			"fbr_di_sales_tax", "fbr_di_further_tax", "fbr_di_extra_tax", "fbr_di_total_value"), [
			(HS_CODE, 2, 200, 18, 36, 8, 4, 248),
			(OTHER_HS_CODE, 1, 50, 18, 9, 2, 1, 62),
		])
		self.assertEqual(self.get_rows(invoice, "fbr_di_sale_type", "fbr_di_uom", "fbr_di_retail_value"), [
			(STANDARD_RATE, "Numbers, pieces, units", 0),
			(STANDARD_RATE, "Numbers, pieces, units", 0),
		])

	def test_which_invoices_are_reported(self):
		self.assertEqual(make_tax_invoice().is_fbr_di_invoice, 1)
		self.assertEqual(make_tax_invoice(has_stin=0).is_fbr_di_invoice, 0)

		untaxed = make_tax_invoice(taxes=[])
		self.assertEqual((untaxed.is_fbr_di_invoice, untaxed.fbr_di_items), (0, []))

		self.change_settings(starting_date=add_days(nowdate(), 1))
		self.assertEqual(make_tax_invoice().is_fbr_di_invoice, 0)

		self.change_settings(starting_date=nowdate())
		self.assertEqual(make_tax_invoice().is_fbr_di_invoice, 1)

		self.change_settings(enable_fbr_di=0)
		self.assertEqual(make_tax_invoice().is_fbr_di_invoice, 0)

	def test_returns_are_not_reported(self):
		return_invoice = make_sales_return(make_tax_invoice(submit=True).name)
		return_invoice.insert()
		self.assertEqual((return_invoice.is_fbr_di_invoice, return_invoice.fbr_di_items), (0, []))

	def test_untaxed_lines_are_left_out(self):
		no_tax = make_item_tax_template("_Test FBR No Tax", {SALES_TAX: 0})
		zero_rated = make_item_tax_template("_Test FBR Zero Rated", {SALES_TAX: 0}, fbr_sales_tax_type="Goods at zero-rate")
		exempt = make_item_tax_template("_Test FBR Exempt", {SALES_TAX: 0}, fbr_sales_tax_type="Exempt goods",
			fbr_sro_schedule_no="6th Schd Table I", fbr_sro_serial_no="100")

		invoice = make_tax_invoice([
			(ITEM, 1, 100),
			(ITEM, 1, 200, {"item_tax_template": no_tax}),
			(ITEM, 1, 300, {"item_tax_template": zero_rated}),
			(ITEM, 1, 400, {"item_tax_template": exempt}),
		])
		self.assertEqual(
			self.get_rows(invoice, "fbr_di_sale_type", "fbr_di_sale_value", "fbr_di_sro_schedule_no", "fbr_di_sro_serial_no"),
			[
				(STANDARD_RATE, 100, None, None),
				("Goods at zero-rate", 300, None, None),
				("Exempt goods", 400, "6th Schd Table I", "100"),
			],
		)
		self.assertEqual([row.rate for row in di.get_invoice_data(invoice)["items"]], ["18%", "0%", "Exempt"])

	def test_third_schedule_goods(self):
		frappe.get_doc({
			"doctype": "Item Price", "price_list": "_Test Price List 2", "item_code": ITEM, "price_list_rate": 150,
		}).insert()
		frappe.db.set_single_value("Selling Settings", "retail_price_list", "_Test Price List 2")

		invoice = make_tax_invoice([(ITEM, 2, 100, {"apply_taxes_on_retail": 1})])
		self.assertEqual(
			self.get_rows(invoice, "fbr_di_sale_type", "fbr_di_sale_value", "fbr_di_retail_value", "fbr_di_sales_tax",
				"fbr_di_total_value"),
			[(THIRD_SCHEDULE, 200, 300, 54, 254)],
		)

	def test_merging_lines(self):
		items = [(ITEM, 2, 100), (OTHER_CODE_ITEM, 1, 50), (SAME_CODE_ITEM, 3, 10), (ITEM, 1, 100)]

		# The same item is always merged
		invoice = make_tax_invoice(items)
		self.assertEqual(self.get_rows(invoice, "idx", "fbr_di_item_name", "fbr_di_quantity", "fbr_di_sale_value"), [
			(1, ITEM, 3, 300),
			(2, OTHER_CODE_ITEM, 1, 50),
			(3, SAME_CODE_ITEM, 3, 30),
		])

		# Other items of the HS code too, under its description
		self.change_settings(merge_hs_codes=1)
		invoice = make_tax_invoice(items)
		self.assertEqual(
			self.get_rows(invoice, "idx", "fbr_di_item_name", "fbr_di_quantity", "fbr_di_sale_value", "fbr_di_sales_tax"),
			[(1, "Horses", 6, 330, 59.4), (2, "Boneless beef", 1, 50, 9)],
		)

	def test_lines_at_other_rates_stay_apart(self):
		reduced = make_item_tax_template("_Test FBR Reduced Rate", {SALES_TAX: 10},
			fbr_sales_tax_type="Goods at Reduced Rate")
		self.change_settings(merge_hs_codes=1)

		invoice = make_tax_invoice([(ITEM, 1, 100), (SAME_CODE_ITEM, 1, 100, {"item_tax_template": reduced})])
		# FBR refuses two lines with the same description
		self.assertEqual(self.get_rows(invoice, "fbr_di_item_name", "fbr_di_tax_rate", "fbr_di_sales_tax"),
			[("Horses", 18, 18), ("Horses (2)", 10, 10)])

	def test_sale_value_matches_the_rounded_tax(self):
		row = make_tax_invoice([(ITEM, 1, 100.03)]).fbr_di_items[0]
		# 18% of 100.03 is 18.0054
		self.assertEqual((row.fbr_di_sales_tax, row.fbr_di_sale_value, row.fbr_di_total_value), (18.01, 100.06, 118.07))

	def test_quantity_and_uom(self):
		frappe.get_doc({"doctype": "FBR UOM", "uom_name": "KG", "uom_id": "13"}).insert(ignore_if_duplicate=True)
		frappe.db.set_value("UOM", "Kg", "fbr_uom", "KG")
		frappe.clear_document_cache("UOM", "Kg")

		item_code = "_Test FBR Weighed Item"
		make_item(item_code, {
			"is_stock_item": 0,
			"stock_uom": "Nos",
			"customs_tariff_number": HS_CODE,
			"uom_conversion_graph": [{"from_qty": 1, "from_uom": "Nos", "to_qty": 5, "to_uom": "Kg"}],
		})
		self.assertEqual(self.get_rows(make_tax_invoice([(item_code, 2, 100)]), "fbr_di_quantity", "fbr_di_uom"),
			[(2, di.DEFAULT_UOM)])

		frappe.db.set_value("Customs Tariff Number", HS_CODE, {"fbr_qty_uom": "Convert to UOM", "fbr_convert_uom": "Kg"})
		frappe.clear_document_cache("Customs Tariff Number", HS_CODE)
		self.assertEqual(self.get_rows(make_tax_invoice([(item_code, 2, 100)]), "fbr_di_quantity", "fbr_di_uom"),
			[(10, "KG")])

		# Not convertible: a draft keeps its own UOM, submitting is refused
		invoice = make_tax_invoice([(ITEM, 2, 100)])
		self.assertEqual(self.get_rows(invoice, "fbr_di_quantity", "fbr_di_uom"), [(2, di.DEFAULT_UOM)])
		self.assertRaises(frappe.ValidationError, invoice.submit)

	def test_invoice_without_hs_code(self):
		invoice = make_tax_invoice([(NO_CODE_ITEM, 1, 100)])
		self.assertEqual(invoice.fbr_di_items[0].fbr_di_hs_code, "")
		invoice.submit()

		self.change_settings(validate_on_submit=1)
		invoice = make_tax_invoice([(NO_CODE_ITEM, 1, 100)])
		self.assertRaises(frappe.ValidationError, invoice.submit)
		self.assertEqual(len(self.replies.calls), 0)

	def test_invoice_data(self):
		invoice = make_tax_invoice(
			[(ITEM, 2, 100)],
			[(SALES_TAX, 18), (FURTHER_TAX, 4)],
			company_address=make_address("_Test FBR Seller", "Punjab", "Company", COMPANY),
			customer_address=make_address("_Test FBR Buyer", "Sindh", "Customer", REGISTERED),
		)
		data = di.get_invoice_data(invoice)
		self.assertEqual((data.invoiceType, data.invoiceDate, data.sourceInvoiceNo), ("Sale Invoice", nowdate(), invoice.name))
		self.assertEqual((data.sellerNTNCNIC, data.sellerBusinessName, data.sellerProvince), ("7654321", COMPANY, "Punjab"))
		self.assertEqual((data.buyerNTNCNIC, data.buyerRegistrationType, data.buyerProvince), ("1234567", "Registered", "Sindh"))

		row = data["items"][0]
		self.assertEqual((row.hsCode, row.productDescription, row.quantity, row.uoM, row.rate, row.saleType),
			(HS_CODE, ITEM, 2, di.DEFAULT_UOM, "18%", STANDARD_RATE))
		self.assertEqual(
			(row.valueSalesExcludingST, row.salesTaxApplicable, row.furtherTax, row.extraTax, row.totalValues),
			(200, 36, 8, "", 244),
		)

	def test_unregistered_buyer(self):
		data = di.get_invoice_data(make_tax_invoice(customer=UNREGISTERED))
		self.assertEqual((data.buyerNTNCNIC, data.buyerRegistrationType), ("3520212345671", "Unregistered"))

	def test_sandbox_scenario(self):
		self.assertEqual(di.get_invoice_data(make_tax_invoice()).scenarioId, "SN001")
		self.assertEqual(di.get_invoice_data(make_tax_invoice(customer=UNREGISTERED)).scenarioId, "SN002")

		self.change_settings(use_sandbox=0)
		self.assertNotIn("scenarioId", di.get_invoice_data(make_tax_invoice()))

	def test_refresh_values(self):
		invoice = make_tax_invoice([(ITEM, 1, 100), (SAME_CODE_ITEM, 1, 100)])
		self.assertEqual(len(invoice.fbr_di_items), 2)

		self.change_settings(merge_hs_codes=1)
		refreshed = di.refresh_fbr_di_values(frappe.as_json(invoice))
		self.assertEqual(len(refreshed.fbr_di_items), 1)

		invoice.submit()
		self.assertRaises(frappe.ValidationError, di.refresh_fbr_di_values, frappe.as_json(invoice))

	def test_clean_string(self):
		self.assertEqual(di.clean_string("Cotton\r\nfabric  60\\2<br>white"), "Cotton fabric 60/2 white")
		self.assertEqual(di.format_address("<b>1 Test Road</b><br>Test City"), "1 Test Road Test City")
		self.assertEqual(di.clean_string(None), "")


class TestFBRDIPosting(FBRDITestCase):
	def assert_not_posted(self, invoice, exception, status="Failed", error_type=None, message=None):
		"""Posting is refused and logged, and can be tried again"""
		with self.assertRaises(exception) as error:
			di.sync_fbr_di_invoice(invoice.name, checked_request=get_last_request_name(invoice))
		if message:
			self.assertIn(message, str(error.exception))

		invoice.reload()
		self.assertFalse(invoice.fbr_di_invoice_no)

		log = get_request_logs(invoice)[-1]
		self.assertEqual((log.status, log.request_description), (status, error_type))
		return log

	def test_post(self):
		invoice = make_tax_invoice(submit=True)
		self.assertEqual(len(self.replies.calls), 0)

		self.reply(POST_URL, get_accepted_reply())
		self.assertEqual(di.sync_fbr_di_invoice(invoice.name), FBR_NUMBER)

		invoice.reload()
		self.assertEqual(invoice.fbr_di_invoice_no, FBR_NUMBER)
		self.assertIn("<svg", invoice.fbr_di_qrcode)
		self.assertEqual(json.loads(invoice.fbr_di_json_data), self.get_sent())
		self.assertEqual(self.replies.calls[0].request.headers["Authorization"], "Bearer test-token")

		logs = get_request_logs(invoice)
		self.assertEqual([(d.status, d.request_id) for d in logs], [("Completed", FBR_NUMBER)])
		self.assertEqual(json.loads(logs[0].output), get_accepted_reply())

	def test_live_gateway(self):
		self.change_settings(use_sandbox=0)
		invoice = make_tax_invoice(submit=True)
		self.reply(f"{GATEWAY}/postinvoicedata", get_accepted_reply())
		self.assertEqual(di.sync_fbr_di_invoice(invoice.name), FBR_NUMBER)

	def test_posted_once(self):
		invoice = make_tax_invoice(submit=True)
		self.reply(POST_URL, get_accepted_reply())
		di.sync_fbr_di_invoice(invoice.name)
		self.assertEqual(di.sync_fbr_di_invoice(invoice.name), FBR_NUMBER)
		self.assertEqual(len(self.replies.calls), 1)

	def test_posted_by_another_job(self):
		invoice = make_tax_invoice(submit=True)
		# The other job finishes while this one commits its log
		self.commit.side_effect = lambda: frappe.db.set_value("Sales Invoice", invoice.name, "fbr_di_invoice_no", FBR_NUMBER)

		self.assertEqual(di.post_fbr_di_invoice_data(invoice), FBR_NUMBER)
		self.assertEqual(len(self.replies.calls), 0)
		self.assertEqual([d.status for d in get_request_logs(invoice)], ["Cancelled"])

	def test_number_is_committed_with_the_log(self):
		# The commit unlocks the invoice, and a waiting job must find the number
		invoice = make_tax_invoice(submit=True)
		commits = []

		def check_commit():
			log = get_request_logs(invoice)[-1]
			commits.append((log.status, frappe.db.get_value("Sales Invoice", invoice.name, "fbr_di_invoice_no")))

		self.commit.side_effect = check_commit
		self.reply(POST_URL, get_accepted_reply())
		di.post_fbr_di_invoice_data(invoice)
		self.assertEqual(commits[:2], [("Queued", None), ("Completed", FBR_NUMBER)])

	def test_cancelled_while_waiting(self):
		invoice = make_tax_invoice(submit=True)
		self.commit.side_effect = lambda: frappe.db.set_value("Sales Invoice", invoice.name, "docstatus", 2)

		self.assertFalse(di.post_fbr_di_invoice_data(invoice))
		self.assertEqual(len(self.replies.calls), 0)
		log = get_request_logs(invoice)[0]
		self.assertEqual((log.status, log.request_description), ("Cancelled", "Invoice Cancelled"))

	def test_tried_by_another_job(self):
		invoice = make_tax_invoice(submit=True)
		# The other job gets no clear answer after this one starts
		log = di.log_fbr_di_request("Failed", invoice.name, {}, error_type="Connection Timeout")
		log.db_set("modified", add_to_date(now_datetime(), minutes=1), update_modified=False)

		self.assertIsNone(di.post_fbr_di_invoice_data(invoice))
		self.assertEqual(len(self.replies.calls), 0)
		self.assertIn(("Cancelled", "Tried by Another Job"),
			[(d.status, d.request_description) for d in get_request_logs(invoice)])

	def test_locked_by_another_job(self):
		invoice = make_tax_invoice(submit=True)
		get_value = frappe.local.db.get_value

		def fail_to_lock(doctype, *args, **kwargs):
			if doctype == "Sales Invoice" and kwargs.get("for_update"):
				raise frappe.QueryTimeoutError
			return get_value(doctype, *args, **kwargs)

		with (
			patch.object(frappe.local.db, "rollback"),
			patch.object(frappe.local.db, "get_value", side_effect=fail_to_lock),
		):
			self.assertRaises(frappe.QueryTimeoutError, di.post_fbr_di_invoice_data, invoice)

		self.assertEqual(len(self.replies.calls), 0)
		log = get_request_logs(invoice)[0]
		self.assertEqual((log.status, log.request_description), ("Cancelled", "Not Sent"))

	def test_not_ready_to_post(self):
		self.assertIsNone(di.sync_fbr_di_invoice(make_tax_invoice().name))
		self.assertIsNone(di.sync_fbr_di_invoice(make_tax_invoice(has_stin=0, submit=True).name))

		invoice = make_tax_invoice(submit=True)
		self.change_settings(pause_posting=1)
		self.assertIsNone(di.sync_fbr_di_invoice(invoice.name))

		self.change_settings(pause_posting=0, enable_fbr_di=0)
		self.assertRaises(frappe.ValidationError, di.sync_fbr_di_invoice, invoice.name)

		self.change_settings(enable_fbr_di=1)
		with patch.dict(frappe.local.conf, {"enable_fbr_di": 0}):
			self.assertRaises(frappe.ValidationError, di.sync_fbr_di_invoice, invoice.name)

		self.assertEqual(len(self.replies.calls), 0)

	def test_rejected_invoice(self):
		invoice = make_tax_invoice(submit=True)
		reply = get_rejected_reply("Buyer province is either not provided or invalid.", "0074")
		self.reply(POST_URL, reply)

		log = self.assert_not_posted(invoice, FBRResponseError, error_type="FBR DI Error", message="Buyer province")
		self.assertEqual(json.loads(log.output), reply)

		# Without rows, FBR leaves the list out or sends null
		self.reply(POST_URL, get_rejected_reply("HS Code cannot be empty.", "0044", invoiceStatuses=None))
		self.assert_not_posted(invoice, FBRResponseError, error_type="FBR DI Error", message="HS Code cannot be empty")

		# FBR's own errors come as a rejection too
		self.reply(POST_URL, get_rejected_reply("Some thing went wrong. Please try again later.", "500"))
		self.assert_not_posted(invoice, FBRResponseError, error_type="FBR DI Error", message="Some thing went wrong")

		self.reply(POST_URL, get_accepted_reply())
		self.assertEqual(di.sync_fbr_di_invoice(invoice.name), FBR_NUMBER)
		self.assertEqual([d.status for d in get_request_logs(invoice)].count("Failed"), 3)

	def test_rejected_row(self):
		invoice = make_tax_invoice([(ITEM, 1, 100), (OTHER_CODE_ITEM, 1, 100)], submit=True)
		self.reply(POST_URL, get_rejected_row_reply("Provided UoM is not allowed against the provided HS Code.", "0099"))
		self.assert_not_posted(invoice, FBRResponseError, error_type="FBR DI Error",
			message="FBR DI Row #2: Provided UoM is not allowed")

	def test_invalid_replies(self):
		invoice = make_tax_invoice(submit=True)

		self.reply(POST_URL, get_rejected_reply("", None))
		self.assert_not_posted(invoice, FBRResponseError, error_type="Invalid Response Code")

		row_without_error = get_rejected_row_reply("", None)
		self.reply(POST_URL, row_without_error)
		self.assert_not_posted(invoice, FBRResponseError, error_type="Invalid Response Code", message="Row #2")

		for body in ({}, [], {"validationResponse": None}):
			self.reply(POST_URL, body)
			self.assert_not_posted(invoice, FBRResponseError, error_type="Invalid Response Code")

		for invoice_number in (None, "Not Available"):
			self.reply(POST_URL, get_accepted_reply(invoice_number))
			self.assert_not_posted(invoice, FBRResponseError, error_type="Invoice Number Not Available")

		for body in ("", "<html>Service Unavailable</html>", '{"invoiceNumber": '):
			self.reply(POST_URL, body)
			log = self.assert_not_posted(invoice, FBRRequestError, error_type="Request Error")
			self.assertEqual(log.output or "", body)

	def test_reply_without_rows(self):
		invoice = make_tax_invoice(submit=True)
		reply = get_accepted_reply()
		reply["validationResponse"]["invoiceStatuses"] = None
		self.reply(POST_URL, reply)
		self.assertEqual(di.sync_fbr_di_invoice(invoice.name), FBR_NUMBER)

	def test_error_code_without_message(self):
		invoice = make_tax_invoice([(ITEM, 1, 100), (OTHER_CODE_ITEM, 1, 100)], submit=True)
		self.reply(POST_URL, get_rejected_reply("", "0074"))
		self.assert_not_posted(invoice, FBRResponseError, error_type="FBR DI Error", message="0074")

		self.reply(POST_URL, get_rejected_row_reply("", "0099"))
		self.assert_not_posted(invoice, FBRResponseError, error_type="FBR DI Error", message="Row #2: 0099")

	def test_failed_requests(self):
		invoice = make_tax_invoice(submit=True)

		self.reply(POST_URL, requests.exceptions.ReadTimeout("Read timed out."))
		self.assert_not_posted(invoice, FBRConnectionError, error_type="Connection Timeout")

		self.reply(POST_URL, requests.exceptions.ConnectTimeout("Connection timed out."))
		self.assert_not_posted(invoice, FBRConnectionError, error_type="Connection Error")

		self.reply(POST_URL, requests.exceptions.ConnectionError("Connection aborted."))
		self.assert_not_posted(invoice, FBRConnectionError, error_type="Connection Error")

		for status in (401, 500, 503):
			self.reply(POST_URL, "Error from FBR", status=status)
			log = self.assert_not_posted(invoice, FBRRequestError, error_type="HTTP Error", message=str(status))
			self.assertEqual(log.output, "Error from FBR")

	def test_log_is_committed_before_the_request(self):
		# So that a request that never returns leaves a trace
		invoice = make_tax_invoice(submit=True)
		self.commit.reset_mock()

		def check_log(request):
			self.assertEqual([d.status for d in get_request_logs(invoice)], ["Queued"])
			self.commit.assert_called()
			return 200, {}, json.dumps(get_accepted_reply())

		self.replies.add_callback("POST", POST_URL, callback=check_log)
		self.assertEqual(di.sync_fbr_di_invoice(invoice.name), FBR_NUMBER)

	def test_missing_token(self):
		invoice = make_tax_invoice(submit=True)
		self.change_settings(security_token="")
		self.assertRaises(frappe.ValidationError, di.sync_fbr_di_invoice, invoice.name)
		self.assertEqual(len(self.replies.calls), 0)

	def test_validation_on_submit(self):
		self.change_settings(validate_on_submit=1)
		invoice = make_tax_invoice()

		self.reply(VALIDATE_URL, get_rejected_reply("Buyer province is either not provided or invalid.", "0074"))
		frappe.db.savepoint("before_submit")
		self.assertRaises(FBRResponseError, invoice.submit)
		frappe.db.rollback(save_point="before_submit")

		# Validating gives no number, and isn't logged
		self.reply(VALIDATE_URL, get_accepted_reply(None))
		invoice = frappe.get_doc("Sales Invoice", invoice.name)
		invoice.submit()
		self.assertFalse(invoice.fbr_di_invoice_no)
		self.assertEqual(get_request_logs(invoice), [])
		self.assertEqual(self.enqueued, [])

	def test_realtime_posting(self):
		self.change_settings(is_realtime=1)
		self.reply(VALIDATE_URL, get_accepted_reply(None))
		invoice = make_tax_invoice(submit=True)

		method, kwargs = self.enqueued[0]
		self.assertEqual((method, kwargs["sales_invoice"], kwargs["enqueue_after_commit"]),
			(di._sync_fbr_di_invoice, invoice.name, True))

		# Paused: neither validated nor posted
		self.change_settings(pause_posting=1)
		make_tax_invoice(submit=True)
		self.assertEqual((len(self.enqueued), len(self.replies.calls)), (1, 1))

	def test_background_posting(self):
		failing = make_tax_invoice(submit=True)
		posted = make_tax_invoice(submit=True)

		# Only in real-time mode
		di.post_fbr_di_invoices_without_number()
		self.assertEqual(len(self.replies.calls), 0)

		self.change_settings(is_realtime=1)
		self.reply(POST_URL, get_rejected_reply("Some thing went wrong. Please try again later.", "500"))
		self.reply(POST_URL, get_accepted_reply())
		with patch.object(frappe.local.db, "rollback") as rollback:
			di.post_fbr_di_invoices_without_number()

		rollback.assert_called_once()
		self.assertFalse(frappe.db.get_value("Sales Invoice", failing.name, "fbr_di_invoice_no"))
		self.assertEqual(frappe.db.get_value("Sales Invoice", posted.name, "fbr_di_invoice_no"), FBR_NUMBER)
		self.assertTrue(frappe.db.exists("Error Log", {"reference_doctype": "Sales Invoice", "reference_name": failing.name}))

		# The next run tries only the one that failed
		self.reply(POST_URL, get_accepted_reply("7654321DITEST000002"))
		di.post_fbr_di_invoices_without_number()
		self.assertEqual(self.get_sent()["sourceInvoiceNo"], failing.name)
		self.assertEqual(len(self.replies.calls), 3)

	def test_unclear_answers_are_not_retried(self):
		unclear = make_tax_invoice(submit=True)
		self.reply(POST_URL, requests.exceptions.ReadTimeout("Read timed out."))
		self.assertRaises(FBRConnectionError, di.sync_fbr_di_invoice, unclear.name)

		not_saved = make_tax_invoice(submit=True)
		di.log_fbr_di_request("Completed", not_saved.name, {}, FBR_NUMBER)
		being_posted = make_tax_invoice(submit=True)
		di.log_fbr_di_request("Queued", being_posted.name, {})
		not_reached = make_tax_invoice(submit=True)
		self.reply(POST_URL, requests.exceptions.ConnectTimeout("Connection timed out."))
		self.assertRaises(FBRConnectionError, di.sync_fbr_di_invoice, not_reached.name)

		self.change_settings(is_realtime=1)
		self.reply(POST_URL, get_accepted_reply())
		di.post_fbr_di_invoices_without_number()
		self.assertEqual(len(self.replies.calls), 3)
		self.assertEqual(self.get_sent()["sourceInvoiceNo"], not_reached.name)

		# Nor by the job queued on submit, or by a person who hasn't checked with FBR
		self.assertIsNone(di._sync_fbr_di_invoice(unclear.name, ignore_permissions=True))
		self.assertRaisesRegex(frappe.ValidationError, "Check with FBR", di.sync_fbr_di_invoice, unclear.name)
		self.assertEqual(len(self.replies.calls), 3)
		self.reply(POST_URL, get_accepted_reply("7654321DITEST000002"))
		self.assertEqual(di.sync_fbr_di_invoice(unclear.name, checked_request=get_last_request_name(unclear)), "7654321DITEST000002")

	def test_only_the_checked_request_is_confirmed(self):
		invoice = make_tax_invoice(submit=True)
		checked = di.log_fbr_di_request("Failed", invoice.name, {}, error_type="Connection Timeout").name
		log = di.log_fbr_di_request("Queued", invoice.name, {})
		self.assertRaisesRegex(frappe.ValidationError, "being posted", di.sync_fbr_di_invoice, invoice.name, log.name)

		# Someone else tried it since
		di.log_fbr_di_request("Failed", invoice.name, {}, error_type="Connection Timeout", existing_log=log)
		self.assertRaisesRegex(frappe.ValidationError, "Check with FBR", di.sync_fbr_di_invoice, invoice.name, checked)
		self.assertEqual(len(self.replies.calls), 0)

	def test_unclear_invoices_do_not_hold_up_others(self):
		for _i in range(10):
			invoice = make_tax_invoice(submit=True)
			di.log_fbr_di_request("Failed", invoice.name, {}, error_type="Connection Timeout")

		invoice = make_tax_invoice(submit=True)
		self.change_settings(is_realtime=1)
		self.reply(POST_URL, get_accepted_reply())
		di.post_fbr_di_invoices_without_number()
		self.assertEqual(self.get_sent()["sourceInvoiceNo"], invoice.name)

	def test_cancel(self):
		invoice = make_tax_invoice(submit=True)
		self.reply(POST_URL, get_accepted_reply())
		di.sync_fbr_di_invoice(invoice.name)

		invoice.reload()
		frappe.db.savepoint("before_cancel")
		self.assertRaisesRegex(frappe.ValidationError, "already posted", invoice.cancel)
		frappe.db.rollback(save_point="before_cancel")

		make_tax_invoice(submit=True).cancel()

	def test_copies_are_not_posted(self):
		invoice = make_tax_invoice(submit=True)
		self.reply(POST_URL, get_accepted_reply())
		di.sync_fbr_di_invoice(invoice.name)
		invoice.reload()

		copy = frappe.copy_doc(invoice, ignore_no_copy=False)
		self.assertFalse(copy.fbr_di_invoice_no or copy.fbr_di_qrcode or copy.fbr_di_json_data)

	def test_posting_role(self):
		invoice = make_tax_invoice(submit=True)
		role = frappe.get_doc({"doctype": "Role", "role_name": "_Test FBR Posting"}).insert(ignore_if_duplicate=True).name
		self.change_settings(posting_role=role)

		user = "test@example.com"
		frappe.get_doc("User", user).add_roles("Accounts User", "Accounts Manager")
		frappe.set_user(user)
		self.assertRaises(frappe.ValidationError, di.sync_fbr_di_invoice, invoice.name)

		frappe.set_user("Administrator")
		frappe.get_doc("User", user).add_roles(role)
		frappe.set_user(user)
		self.reply(POST_URL, get_accepted_reply())
		self.assertEqual(di.sync_fbr_di_invoice(invoice.name), FBR_NUMBER)

	def test_posting_needs_submit_permission(self):
		invoice = make_tax_invoice(submit=True)
		user = frappe.get_doc("User", "test1@example.com")
		user.set("roles", [])
		user.add_roles("Employee")
		frappe.set_user(user.name)
		self.assertRaises(frappe.PermissionError, di.sync_fbr_di_invoice, invoice.name)
		self.assertEqual(len(self.replies.calls), 0)
