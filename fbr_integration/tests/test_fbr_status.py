import json

import requests
from frappe.utils import add_to_date, now_datetime

from fbr_integration.fbr_integration import fbr_di_integration as di
from fbr_integration.fbr_integration import fbr_pos_integration as pos
from fbr_integration.fbr_integration.fbr_status import get_fbr_status, get_rejection_reasons
from fbr_integration.fbr_integration.utils import FBRRequestError
from fbr_integration.tests.test_fbr_di import (
	FBR_NUMBER,
	POST_URL,
	FBRDITestCase,
	get_accepted_reply,
	get_rejected_reply,
	get_rejected_row_reply,
)
from fbr_integration.tests.test_fbr_pos import POST_URL as POS_URL
from fbr_integration.tests.test_fbr_pos import FBRPOSTestCase
from fbr_integration.tests.test_fbr_pos import get_accepted_reply as get_accepted_pos_reply
from fbr_integration.tests.test_fbr_pos import get_rejected_reply as get_rejected_pos_reply
from fbr_integration.tests.utils import TEST_RECORDS, get_last_request_name, make_tax_invoice

test_dependencies = TEST_RECORDS


class TestFBRDIStatus(FBRDITestCase):
	def get_status(self, invoice):
		invoice.reload()
		invoice.run_method("onload")
		statuses = invoice.get_onload("fbr_status")
		self.assertEqual([d.service for d in statuses], ["FBR DI"])
		return statuses[0]

	def fail_to_post(self, invoice, reply, **kwargs):
		self.reply(POST_URL, reply, **kwargs)
		self.assertRaises(FBRRequestError, di.sync_fbr_di_invoice, invoice.name, get_last_request_name(invoice))
		return self.get_status(invoice)

	def test_invoices_without_a_status(self):
		self.assertEqual(get_fbr_status(make_tax_invoice()), [])
		self.assertEqual(get_fbr_status(make_tax_invoice(has_stin=0, submit=True)), [])

		invoice = make_tax_invoice(submit=True)
		self.change_settings(enable_fbr_di=0)
		self.assertEqual(get_fbr_status(invoice), [])

	def test_not_posted(self):
		invoice = make_tax_invoice(submit=True)
		self.assertEqual(self.get_status(invoice).status, "Not Posted")
		self.change_settings(pause_posting=1)
		self.assertEqual(self.get_status(invoice).status, "Paused")

	def test_posted(self):
		invoice = make_tax_invoice(submit=True)
		self.fail_to_post(invoice, get_rejected_reply("HS Code cannot be empty.", "0044"))
		self.reply(POST_URL, get_accepted_reply())
		di.sync_fbr_di_invoice(invoice.name)

		status = self.get_status(invoice)
		self.assertEqual((status.status, status.invoice_number, status.reasons), ("Posted", FBR_NUMBER, None))
		self.assertTrue(status.time)

	def test_rejected(self):
		invoice = make_tax_invoice(submit=True)
		status = self.fail_to_post(invoice, get_rejected_reply("HS Code cannot be empty.", "0044"))
		self.assertEqual((status.status, status.reasons), ("Rejected", ["HS Code cannot be empty."]))

		status = self.fail_to_post(invoice, get_rejected_row_reply("Provided UoM is not allowed.", "0099"))
		self.assertEqual((status.status, status.reasons), ("Rejected", ["Row #2: Provided UoM is not allowed."]))

	def test_internal_error(self):
		invoice = make_tax_invoice(submit=True)
		status = self.fail_to_post(invoice, get_rejected_reply("Some thing went wrong. Please try again later.", "500"))
		self.assertEqual(status.status, "Internal Error")

	def test_rejected_with_a_number(self):
		invoice = make_tax_invoice(submit=True)
		reply = {**get_rejected_reply("HS Code cannot be empty.", "0044"), "invoiceNumber": FBR_NUMBER}
		status = self.fail_to_post(invoice, reply)
		self.assertEqual(status.status, "No Clear Answer")

	def test_no_clear_answer(self):
		invoice = make_tax_invoice(submit=True)
		for reply in (
			requests.exceptions.ReadTimeout("Read timed out."),
			requests.exceptions.ConnectionError("Connection aborted."),
			"<html>Service Unavailable</html>",
			{},
		):
			self.assertEqual(self.fail_to_post(invoice, reply).status, "No Clear Answer")

		self.assertEqual(self.fail_to_post(invoice, "Error", status=500).status, "No Clear Answer")

	def test_refused_token(self):
		invoice = make_tax_invoice(submit=True)
		self.assertEqual(self.fail_to_post(invoice, "Unauthorized", status=401).status, "Not Authorized")

	def test_number_not_saved(self):
		invoice = make_tax_invoice(submit=True)
		di.log_fbr_di_request("Completed", invoice.name, {}, FBR_NUMBER)
		status = self.get_status(invoice)
		self.assertEqual((status.status, status.invoice_number), ("Number Not Saved", FBR_NUMBER))

	def test_older_rejection_log(self):
		# Rejections with only an error code used to be logged as an invalid response
		invoice = make_tax_invoice(submit=True)
		log = di.log_fbr_di_request("Failed", invoice.name, {}, error_type="Invalid Response Code")
		log.db_set("output", json.dumps(get_rejected_reply("", "0074")))
		status = self.get_status(invoice)
		self.assertEqual((status.status, status.reasons), ("Rejected", ["0074"]))

	def test_not_reached(self):
		invoice = make_tax_invoice(submit=True)
		status = self.fail_to_post(invoice, requests.exceptions.ConnectTimeout("Connection timed out."))
		self.assertEqual(status.status, "Not Reached")

	def test_logs_of_a_deleted_invoice(self):
		invoice = make_tax_invoice(submit=True)
		log = di.log_fbr_di_request("Failed", invoice.name, {}, error_type="FBR DI Error")
		self.assertEqual(self.get_status(invoice).status, "Rejected")
		log.db_set("creation", add_to_date(invoice.creation, minutes=-10), update_modified=False)
		self.assertEqual(self.get_status(invoice).status, "Not Posted")

	def test_request_without_a_result(self):
		invoice = make_tax_invoice(submit=True)
		log = di.log_fbr_di_request("Queued", invoice.name, {})
		self.assertEqual(self.get_status(invoice).status, "Posting")

		log.db_set("modified", add_to_date(now_datetime(), minutes=-10), update_modified=False)
		self.assertEqual(self.get_status(invoice).status, "No Clear Answer")

	def test_reasons(self):
		self.assertEqual(get_rejection_reasons(json.dumps(get_rejected_reply("", "0074"))), ["0074"])
		for output in (None, "", "<html>", "[]", "{}", '{"validationResponse": "Error"}',
			'{"validationResponse": {"invoiceStatuses": ["Error"]}}',
			'{"validationResponse": {"invoiceStatuses": 1}}'):
			self.assertEqual(get_rejection_reasons(output), [])


class TestFBRPOSStatus(FBRPOSTestCase):
	def test_status(self):
		invoice = self.make_unposted_invoice()
		self.assertEqual(get_fbr_status(invoice)[0].status, "Not Reached")

		self.reply(POS_URL, get_rejected_pos_reply("POSID is not registered"))
		self.assertRaises(FBRRequestError, pos.sync_fbr_pos_invoice, invoice.name)
		status = get_fbr_status(invoice)[0]
		self.assertEqual((status.service, status.status), ("FBR POS", "Rejected"))
		self.assertEqual(status.reasons, ["POSID is not registered", "Invoice not generated."])

		self.reply(POS_URL, get_rejected_pos_reply(None))
		self.assertRaises(FBRRequestError, pos.sync_fbr_pos_invoice, invoice.name)
		status = get_fbr_status(invoice)[0]
		self.assertEqual((status.status, status.reasons), ("No Clear Answer", ["Invoice not generated."]))

		self.reply(POS_URL, get_accepted_pos_reply())
		pos.sync_fbr_pos_invoice(invoice.name, get_last_request_name(invoice))
		invoice.reload()
		self.assertEqual(get_fbr_status(invoice)[0].status, "Posted")
