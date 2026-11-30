// Copyright (c) 2026, Pragati Dike and contributors
// For license information, please see license.txt

frappe.ui.form.on("Vendor Payment Form", {
	refresh(frm) {
		if (frm.doc.docstatus !== 0 || frm.is_new()) return;

		frm.add_custom_button(__("Send Form"), () => {
			if (frm.is_dirty()) {
				frappe.msgprint(
					__("Please save the document first (saving a draft emails the supplier), then use Send Form to resend the link.")
				);
				return;
			}

			frappe.confirm(
				__("Send the form link for {0} to {1}?", [frm.doc.name, frm.doc.supplier || __("the supplier")]),
				() => {
					frappe.call({
						method: "import.import.doctype.vendor_payment_form.vendor_payment_form.send_vendor_payment_form",
						args: { name: frm.doc.name },
						freeze: true,
						freeze_message: __("Sending form..."),
						callback(r) {
							if (r.message) {
								frappe.show_alert({
									message: __("Form link sent to {0}", [r.message.sent_to]),
									indicator: "green",
								});
								frm.reload_doc();
							}
						},
					});
				}
			);
		}).addClass("btn-primary");

		attach_send_back_handler(frm);
	},
});


function attach_send_back_handler(frm) {
    setTimeout(() => {
        let $btn = frm.page.wrapper
            .find('.page-actions')
            .find('a, button, li, span')
            .filter(function () {
                return $(this).text().trim() === "Send Back for Correction";
            });

        if ($btn.length === 0) {
            setTimeout(() => attach_send_back_handler(frm), 1000);
            return;
        }

        $btn.off('click').on('click', function (e) {
            e.preventDefault();
            e.stopImmediatePropagation();
            show_send_back_dialog(frm);
            return false;
        });
    }, 800);
}

function show_send_back_dialog(frm) {
    let d = new frappe.ui.Dialog({
        title: 'Send Back for Correction',
        fields: [
            {
                label: 'Reason for Sending Back',
                fieldname: 'reason',
                fieldtype: 'Small Text',
                reqd: 1
            }
        ],
        primary_action_label: 'Submit',
        primary_action(values) {
            frm.set_value('remark', values.reason);

            frm.save().then(() => {
                frappe.call({
                    method: "frappe.model.workflow.apply_workflow",
                    args: {
                        doc: frm.doc,
                        action: "Send Back for Correction"
                    },
                    callback: function (r) {
                        if (r.message) {
                            frappe.show_alert({ message: 'Sent back for correction', indicator: 'orange' });
                            frm.reload_doc();
                        }
                    }
                });
            });
            d.hide();
        }
    });
    d.show();
}