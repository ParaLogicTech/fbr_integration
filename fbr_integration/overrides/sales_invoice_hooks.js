frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		frm.events.show_fbr_status(frm);

		if (frm.doc.docstatus == 1 && frm.has_perm("submit")) {
			if (cint(frm.doc.is_fbr_di_invoice) && !frm.doc.fbr_di_invoice_no) {
				frm.add_custom_button(__("Post FBR Digital Invoice"), () => {
					frm.events.confirm_fbr_posting(frm, "FBR DI", (checked) => frm.events.sync_fbr_di_invoice(frm, checked));
				}, __("FBR Integration"));
			}
			if (cint(frm.doc.is_fbr_pos_invoice) && !frm.doc.fbr_pos_invoice_no) {
				frm.add_custom_button(__("Post FBR POS Invoice"), () => {
					frm.events.confirm_fbr_posting(frm, "FBR POS", (checked) => frm.events.sync_fbr_pos_invoice(frm, checked));
				}, __("FBR Integration"));
			}
		}
	},

	show_fbr_status(frm) {
		for (const d of frm.doc.__onload?.fbr_status || []) {
			const service = d.service == "FBR DI" ? __("FBR Digital Invoice") : __("FBR POS Invoice");
			const time = d.time ? frappe.datetime.str_to_user(d.time) : "";
			const reasons = (d.reasons || []).map((reason) => frappe.utils.escape_html(reason)).join("<br>");

			const [message, color] = {
				"Posted": [__("Posted as {0}", [frappe.utils.escape_html(d.invoice_number).bold()]), "green"],
				"Posting": [__("Being posted"), "orange"],
				"Not Posted": [__("Not posted yet"), "orange"],
				"Paused": [__("Not posted yet: posting is paused"), "orange"],
				"Not Reached": [__("Not posted: could not connect to FBR"), "orange"],
				"Internal Error": [__("Not posted: FBR had an internal error"), "orange"],
				"Rejected": [__("Rejected by FBR"), "red"],
				"Not Authorized": [__("Not posted: FBR refused the security token"), "red"],
				"Number Not Saved": [
					__("FBR registered this invoice as {0}, but the number wasn't saved on it. Don't post it again.", [
						frappe.utils.escape_html(d.invoice_number).bold(),
					]),
					"red",
				],
				"No Clear Answer": [
					__("No clear answer from FBR. It may have registered this invoice. Check with FBR before posting it again."),
					"red",
				],
			}[d.status];

			let html = `${service.bold()}: ${message}`;
			if (time) {
				html += ` <span class="text-muted">(${time})</span>`;
			}
			if (reasons) {
				html += `<br>${reasons}`;
			}
			frm.layout.show_message(`<div>${html}</div>`, color, true);
		}
	},

	refresh_fbr_di_values(frm) {
		return frappe.call({
			method: "fbr_integration.fbr_integration.fbr_di_integration.refresh_fbr_di_values",
			args: {
				invoice: frm.doc,
			},
			freeze: 1,
			freeze_message: __("Recalculating FBR Digital Invoicing Values"),
			callback: (r) => {
				if (r.message) {
					frappe.model.sync(r.message);
					frm.dirty();
					frm.refresh_fields();
				}
			},
		});
	},

	confirm_fbr_posting(frm, service, post) {
		const status = (frm.doc.__onload?.fbr_status || []).find((d) => d.service == service)?.status;
		if (!["Posting", "Number Not Saved", "No Clear Answer"].includes(status)) {
			post(false);
			return;
		}

		frappe.confirm(
			__("FBR may already have registered this invoice, and posting it again could register it twice. Have you checked with FBR that it isn't registered?"),
			() => post(true),
		);
	},

	sync_fbr_di_invoice(frm, checked_with_fbr) {
		return frappe.call({
			method: "fbr_integration.fbr_integration.fbr_di_integration.sync_fbr_di_invoice",
			args: {
				sales_invoice: frm.doc.name,
				checked_with_fbr: checked_with_fbr ? 1 : 0,
			},
			freeze: 1,
			freeze_message: __("Posting to FBR Digital Invoicing Service"),
			always: () => frm.reload_doc(),
		});
	},

	sync_fbr_pos_invoice(frm, checked_with_fbr) {
		return frappe.call({
			method: "fbr_integration.fbr_integration.fbr_pos_integration.sync_fbr_pos_invoice",
			args: {
				sales_invoice: frm.doc.name,
				checked_with_fbr: checked_with_fbr ? 1 : 0,
			},
			freeze: 1,
			freeze_message: __("Posting to FBR POS Service"),
			always: () => frm.reload_doc(),
		});
	},
});
