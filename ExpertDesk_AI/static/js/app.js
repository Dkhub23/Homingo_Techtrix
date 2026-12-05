const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const csrfToken = () => $('meta[name="csrf-token"]')?.content || "";
document.addEventListener("click", e => {
  const o = e.target.closest("[data-open]"); if (o) $("#" + o.dataset.open).classList.add("open");
  if (e.target.closest("[data-close]")) $(".modal.open")?.classList.remove("open");
  const t = e.target.closest(".tab");
  if (t) { const box = t.closest(".panel"); $$(".tab", box).forEach(x => x.classList.remove("on")); $$(".tp", box).forEach(x => x.classList.remove("on"));
    t.classList.add("on"); $("#" + t.dataset.tab).classList.add("on");
    if (t.dataset.tabKey) {
      const url = new URL(window.location.href);
      url.searchParams.set("tab", t.dataset.tabKey);
      history.replaceState(null, "", url.toString());
      $$("input[data-sync-tab]").forEach(input => { input.value = t.dataset.tabKey; });
    }
  }
});
// upload modal
const fi = $("#fileInput"), drop = $("#drop");
if (fi) {
  const show = () => $("#chosen").textContent = [...fi.files].map(f => f.name).join(", ");
  drop.onclick = $("#choose").onclick = () => fi.click(); fi.onchange = show;
  drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); }; drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = e => { e.preventDefault(); fi.files = e.dataTransfer.files; drop.classList.remove("over"); show(); };
}
const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() }, body: JSON.stringify(body) }).then(r => r.json());
const themeOptions = $$(".theme-option");
themeOptions.forEach(themeOption => themeOption.addEventListener("click", async () => {
  const root = document.documentElement;
  const next = themeOption.dataset.themeChoice;
  if (root.dataset.theme === next) return;
  themeOptions.forEach(option => { option.disabled = true; });
  try {
    const response = await fetch("/api/theme", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() },
      body: JSON.stringify({ theme: next })
    });
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || "Could not save theme.");
    if (!["light", "dark"].includes(result.theme)) throw new Error("The server returned an invalid theme.");
    root.dataset.theme = result.theme;
    themeOptions.forEach(option => {
      option.setAttribute("aria-pressed", String(option.dataset.themeChoice === result.theme));
    });
  } catch (e) {
    window.alert(e.message || "Could not save theme preference. Please try again.");
  } finally {
    themeOptions.forEach(option => { option.disabled = false; });
  }
}));
const docSelect = $("#daDoc"), checkInvoiceLink = $("#checkInvoiceLink");
if (docSelect && checkInvoiceLink) {
  const updateCheckLink = () => {
    const id = docSelect.value;
    const type = docSelect.selectedOptions[0]?.dataset.type;
    const enabled = Boolean(id && ["Invoice", "Receipt", "Purchase Order", "Utility Bill", "Restaurant Bill", "Hotel Bill", "Medical Bill", "Telecom Bill", "Transport Bill", "Retail Bill", "Service Invoice", "GST Tax Invoice", "Electricity Bill", "Water Bill", "Supplier Invoice", "International Invoice", "Freelance Invoice", "Construction Bill", "E-commerce Invoice", "Other"].includes(type));
    checkInvoiceLink.href = enabled ? `/check-invoice?doc=${encodeURIComponent(id)}` : "/check-invoice";
    checkInvoiceLink.classList.toggle("disabled", !enabled);
    checkInvoiceLink.setAttribute("aria-disabled", String(!enabled));
    checkInvoiceLink.tabIndex = enabled ? 0 : -1;
  };
  docSelect.addEventListener("change", updateCheckLink);
  updateCheckLink();
}
const lineItems = $("#lineItems"), lineItemTemplate = $("#lineItemTemplate"), addLineItem = $("#addLineItem");
if (lineItems && lineItemTemplate && addLineItem) {
  addLineItem.addEventListener("click", () => {
    lineItems.appendChild(lineItemTemplate.content.cloneNode(true));
    scheduleInvoiceRecheck();
  });
  lineItems.addEventListener("click", e => {
    const remove = e.target.closest("[data-remove-line]");
    if (!remove) return;
    const rows = $$(".line-item-row", lineItems);
    if (rows.length === 1) $$("input", rows[0]).forEach(input => { input.value = ""; });
    else remove.closest(".line-item-row").remove();
    scheduleInvoiceRecheck();
  });
}
const invoiceForm = $(".invoice-edit-form");
const taxComponents = $("#taxComponents"), taxComponentTemplate = $("#taxComponentTemplate");
const addTaxComponent = $("#addTaxComponent"), additionalCharges = $("#additionalCharges");
const chargeTemplate = $("#chargeTemplate"), addCharge = $("#addCharge");
const recheckInvoice = $("#recheckInvoice");
let invoiceRecheckTimer;
const fieldValue = name => invoiceForm?.elements.namedItem(name)?.value ?? "";
const numberOrNull = value => String(value).trim() === "" ? null : value;
const collectInvoiceData = () => ({
  invoice_number: fieldValue("invoice_number"),
  vendor: fieldValue("vendor"),
  invoice_date: fieldValue("invoice_date"),
  due_date: fieldValue("due_date"),
  seller_tax_id: fieldValue("seller_tax_id") || null,
  seller_address: fieldValue("seller_address") || null,
  buyer_name: fieldValue("buyer_name") || null,
  buyer_tax_id: fieldValue("buyer_tax_id") || null,
  buyer_address: fieldValue("buyer_address") || null,
  buyer_required: fieldValue("buyer_required") === "true",
  purchase_order_number: fieldValue("purchase_order_number") || null,
  subtotal: numberOrNull(fieldValue("subtotal")),
  tax: numberOrNull(fieldValue("tax")),
  total_tax: numberOrNull(fieldValue("tax")),
  total: numberOrNull(fieldValue("total")),
  currency: fieldValue("currency") || null,
  exchange_rate: numberOrNull(fieldValue("exchange_rate")),
  conversion_currency: fieldValue("conversion_currency") || null,
  converted_total: numberOrNull(fieldValue("converted_total")),
  discount_amount: numberOrNull(fieldValue("discount_amount")),
  discount_timing: fieldValue("discount_timing") || null,
  tax_inclusive: fieldValue("tax_inclusive") === "" ? null : fieldValue("tax_inclusive") === "true",
  paid_amount: numberOrNull(fieldValue("paid_amount")),
  balance_due: numberOrNull(fieldValue("balance_due")),
  line_items: $$(".line-item-row", lineItems || document).map(row => ({
    description: $('input[name="line_description"]', row)?.value || "",
    quantity: numberOrNull($('input[name="line_quantity"]', row)?.value),
    rate: numberOrNull($('input[name="line_rate"]', row)?.value),
    amount: numberOrNull($('input[name="line_amount"]', row)?.value)
  })).filter(item => item.description || item.quantity !== null || item.rate !== null || item.amount !== null),
  tax_components: $$(".tax-component-row", taxComponents || document).map(row => ({
    name: $('input[name="tax_name"]', row)?.value || "Tax",
    rate: numberOrNull($('input[name="tax_rate"]', row)?.value),
    amount: numberOrNull($('input[name="tax_amount"]', row)?.value),
    taxable_base: numberOrNull($('input[name="taxable_base"]', row)?.value)
  })).filter(item => item.rate !== null || item.amount !== null || item.taxable_base !== null),
  additional_charges: $$(".charge-row", additionalCharges || document).map(row => ({
    name: $('input[name="charge_name"]', row)?.value || "Additional charge",
    amount: numberOrNull($('input[name="charge_amount"]', row)?.value)
  })).filter(item => item.amount !== null)
});
const formatInvoiceMoney = (value, currency) => {
  if (value === null || value === undefined) return "Unable to verify";
  const amount = Number(value);
  if (!Number.isFinite(amount)) return "Unable to verify";
  if (!currency) return `${amount.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} (currency unknown)`;
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(amount);
  } catch {
    return `${amount.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`;
  }
};
const renderInvoiceValidation = result => {
  const status = $("#calculationStatus");
  if (!status || !result) return;
  const statusLabels = { valid: "All checks passed.", warning: "Manual review required — some amounts cannot be verified.", invalid: "Calculation mismatch detected." };
  status.className = `validation-status status-${result.status || "warning"}`;
  status.textContent = statusLabels[result.status] || "Unable to verify calculations.";
  const currency = result.currency || fieldValue("currency");
  $("#extractedSubtotal").textContent = formatInvoiceMoney(result.extracted_subtotal, currency);
  $("#calculatedSubtotal").textContent = formatInvoiceMoney(result.calculated_subtotal, currency);
  $("#extractedTax").textContent = formatInvoiceMoney(result.extracted_tax, currency);
  $("#calculatedTax").textContent = formatInvoiceMoney(result.calculated_tax, currency);
  $("#extractedTotal").textContent = formatInvoiceMoney(result.extracted_total, currency);
  $("#calculatedTotal").textContent = formatInvoiceMoney(result.calculated_total, currency);
  const conversionResult = $("#currencyConversionResult");
  if (result.currency_conversion) {
    const conversion = result.currency_conversion;
    conversionResult.hidden = false;
    conversionResult.textContent = `Converted total: extracted ${formatInvoiceMoney(conversion.extracted_total, conversion.target_currency)}; calculated ${formatInvoiceMoney(conversion.calculated_total, conversion.target_currency)} at ${conversion.rate} ${conversion.target_currency} per ${conversion.source_currency}.`;
  } else {
    conversionResult.hidden = true;
    conversionResult.textContent = "";
  }

  const componentBox = $("#calculatedComponents");
  componentBox.replaceChildren();
  const components = result.tax_components || [];
  components.forEach(component => {
    const row = document.createElement("p");
    const rate = component.rate ? ` (${component.rate}%)` : "";
    const base = component.taxable_base !== null && component.taxable_base !== undefined
      ? ` on taxable base ${formatInvoiceMoney(component.taxable_base, currency)}`
      : "";
    row.textContent = `${component.name}${rate}: extracted ${formatInvoiceMoney(component.extracted_amount, currency)}; calculated ${formatInvoiceMoney(component.calculated_amount, currency)}${base}`;
    componentBox.appendChild(row);
  });

  const messageList = $("#calculationMessages");
  messageList.replaceChildren();
  (result.validation_errors || []).forEach(message => {
    const item = document.createElement("li");
    item.className = "calculation-error";
    item.textContent = message;
    messageList.appendChild(item);
  });
  (result.validation_warnings || []).forEach(message => {
    const item = document.createElement("li");
    item.className = "calculation-warning";
    item.textContent = message;
    messageList.appendChild(item);
  });
};
const runInvoiceRecheck = async () => {
  if (!invoiceForm || !recheckInvoice) return;
  recheckInvoice.disabled = true;
  try {
    const response = await fetch("/api/invoices/recheck", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() },
      body: JSON.stringify({ invoice: collectInvoiceData() })
    });
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || "Could not re-check this invoice.");
    renderInvoiceValidation(result);
  } catch (error) {
    const status = $("#calculationStatus");
    status.className = "validation-status status-invalid";
    status.textContent = error.message || "Could not re-check this invoice.";
  } finally {
    recheckInvoice.disabled = false;
  }
};
function scheduleInvoiceRecheck() {
  if (!invoiceForm || !recheckInvoice) return;
  clearTimeout(invoiceRecheckTimer);
  invoiceRecheckTimer = setTimeout(runInvoiceRecheck, 300);
}
if (invoiceForm && recheckInvoice) {
  invoiceForm.addEventListener("input", event => {
    if (!event.target.matches("input, select")) return;
    scheduleInvoiceRecheck();
  });
  invoiceForm.addEventListener("change", scheduleInvoiceRecheck);
  recheckInvoice.addEventListener("click", runInvoiceRecheck);
  const initialValidation = $("#initialInvoiceValidation");
  if (initialValidation) renderInvoiceValidation(JSON.parse(initialValidation.textContent));
}
if (taxComponents && taxComponentTemplate && addTaxComponent) {
  addTaxComponent.addEventListener("click", () => {
    taxComponents.appendChild(taxComponentTemplate.content.cloneNode(true));
    scheduleInvoiceRecheck();
  });
  taxComponents.addEventListener("click", event => {
    if (event.target.closest("[data-remove-tax]")) {
      event.target.closest(".tax-component-row").remove();
      scheduleInvoiceRecheck();
    }
  });
}
if (additionalCharges && chargeTemplate && addCharge) {
  addCharge.addEventListener("click", () => {
    additionalCharges.appendChild(chargeTemplate.content.cloneNode(true));
    scheduleInvoiceRecheck();
  });
  additionalCharges.addEventListener("click", event => {
    if (event.target.closest("[data-remove-charge]")) {
      event.target.closest(".charge-row").remove();
      scheduleInvoiceRecheck();
    }
  });
}
// chat
const chat = $("#chat");
const chatForm = $("#chatForm"), chatInput = $("#chatIn");
if (chat && chatForm && chatInput) {
  chat.scrollTop = chat.scrollHeight;
  const add = (cls, txt) => { const d = document.createElement("div"); d.className = "msg " + cls; d.textContent = txt; chat.appendChild(d); chat.scrollTop = chat.scrollHeight; return d; };
  const activeChat = $(".recent-chat-item.active");
  $$(".suggestion-chip", chatForm).forEach(button => button.addEventListener("click", () => {
    chatInput.value = button.dataset.suggestion || "";
    chatInput.focus();
  }));
  const addDisclaimer = container => {
    const note = document.createElement("small");
    note.className = "ai-disclaimer";
    note.textContent = "Informational only. Verify against original records; no legal or tax decisions.";
    container.appendChild(note);
  };
  const addReportButton = (container, taskId) => {
    const button = document.createElement("button");
    button.className = "btn ghost small-btn";
    button.textContent = "Save answer as PDF";
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const response = await fetch(`/api/assistant/report/${taskId}`, { method: "POST", headers: { "X-CSRF-Token": csrfToken() } });
        const result = await response.json();
        if (!response.ok || result.error) throw new Error(result.error || "Could not create the report.");
        location.href = result.url;
      } catch (e) {
        window.alert(e.message || "Could not create the report. Please try again.");
      } finally {
        button.disabled = false;
      }
    });
    const actions = container.querySelector(".message-actions") || document.createElement("div");
    actions.className = "message-actions";
    actions.appendChild(button);
    if (!actions.parentNode) container.appendChild(actions);
  };
  const addCopyButton = container => {
    const actions = container.querySelector(".message-actions") || document.createElement("div");
    actions.className = "message-actions";
    const button = document.createElement("button");
    button.className = "btn ghost small-btn";
    button.type = "button";
    button.dataset.copyAnswer = "";
    button.textContent = "Copy";
    actions.appendChild(button);
    if (!actions.parentNode) container.appendChild(actions);
  };
  chat.addEventListener("click", async event => {
    const button = event.target.closest("[data-copy-answer]");
    if (!button) return;
    try {
      await navigator.clipboard.writeText($(".message-markdown", button.closest(".msg")).innerText);
      button.textContent = "Copied";
      window.setTimeout(() => { button.textContent = "Copy"; }, 1500);
    } catch (error) {
      button.textContent = "Copy unavailable";
    }
  });
  let sending = false;
  const submitMessage = async (message, retry = false, previousError = null) => {
    if (sending) return;
    sending = true;
    chat.querySelector(".chat-empty")?.remove();
    if (!retry) {
      chatInput.value = "";
      if (activeChat && activeChat.textContent.trim() === "New chat") activeChat.textContent = message.slice(0, 48);
      add("user", message);
    }
    const loading = document.createElement("div");
    loading.className = "msg assistant is-loading";
    loading.setAttribute("role", "status");
    loading.setAttribute("aria-label", "ExpertDesk AI is typing");
    const dots = document.createElement("span");
    dots.className = "typing-indicator";
    for (let index = 0; index < 3; index += 1) dots.appendChild(document.createElement("span"));
    loading.append(dots, document.createTextNode(" Thinking…"));
    chat.appendChild(loading);
    chat.scrollTop = chat.scrollHeight;
    const sendButton = $("#send", chatForm);
    sendButton.disabled = true;
    try {
      const wsDoc = $("#wsDoc");
      const r = await post("/api/chat", {
        message,
        doc_id: wsDoc ? wsDoc.value : "",
        session_id: chatForm.dataset.sessionId
      });
      if (r.error) throw new Error(r.error);
      if (typeof r.reply_html !== "string") throw new Error("The assistant returned an invalid response. Please retry.");
      loading.classList.remove("is-loading");
      loading.removeAttribute("role");
      loading.removeAttribute("aria-label");
      loading.classList.add("assistant-answer");
      const markdown = document.createElement("div");
      markdown.className = "message-markdown";
      markdown.innerHTML = r.reply_html;
      loading.appendChild(markdown);
      addDisclaimer(loading);
      addCopyButton(loading);
      if (r.task_id) addReportButton(loading, r.task_id);
      if (r.session_id) chatForm.dataset.sessionId = r.session_id;
    } catch (error) {
      loading.remove();
      const failed = add("assistant message-error", "");
      const messageNode = document.createElement("p");
      messageNode.className = "message-error-text";
      messageNode.textContent = error.message || "Could not reach the assistant. Check your connection and try again.";
      failed.appendChild(messageNode);
      const actions = document.createElement("div");
      actions.className = "message-actions";
      const retryButton = document.createElement("button");
      retryButton.className = "btn ghost small-btn";
      retryButton.type = "button";
      retryButton.textContent = "Retry";
      retryButton.addEventListener("click", () => submitMessage(message, true, failed));
      actions.appendChild(retryButton);
      failed.appendChild(actions);
    } finally {
      if (previousError) previousError.remove();
      sendButton.disabled = false;
      sending = false;
      chatInput.focus();
    }
  };
  chatForm.addEventListener("submit", e => {
    e.preventDefault();
    const message = chatInput.value.trim();
    if (!message) { chatInput.focus(); return; }
    submitMessage(message);
  });
  chatInput.addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      chatForm.requestSubmit();
    }
  });
}
// document assistant
const out = $("#daOut");
if (out) $$(".da").forEach(b => b.onclick = async () => {
  out.hidden = false; out.textContent = "Working…"; $("#daNote").hidden = true;
  try {
    const r = await post("/api/assistant", { doc_id: $("#daDoc").value, action: b.dataset.a, question: $("#daQ").value });
    if (r.error) { out.textContent = r.error; return; }
    out.textContent = r.result;
    $("#daNote").hidden = false;
    if (r.sources && r.sources.length) {
      const sourceBox = document.createElement("section");
      sourceBox.className = "document-sources";
      const heading = document.createElement("h4");
      heading.textContent = "Document source references";
      sourceBox.appendChild(heading);
      r.sources.forEach(source => {
        const entry = document.createElement("div");
        entry.className = "document-source";
        const link = document.createElement("a");
        link.href = source.url;
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = source.page ? `Open page ${source.page}` : "Open original document";
        const excerpt = document.createElement("p");
        excerpt.textContent = source.excerpt || "Source text is unavailable.";
        entry.append(link, excerpt);
        sourceBox.appendChild(entry);
      });
      out.appendChild(sourceBox);
    }
    const actions = document.createElement("div");
    actions.className = "message-actions";
    const reportButton = document.createElement("button");
    reportButton.className = "btn ghost small-btn";
    reportButton.textContent = "Save answer as PDF";
    reportButton.addEventListener("click", async () => {
      reportButton.disabled = true;
      try {
        const response = await fetch(`/api/assistant/report/${r.task_id}`, { method: "POST", headers: { "X-CSRF-Token": csrfToken() } });
        const result = await response.json();
        if (!response.ok || result.error) throw new Error(result.error || "Could not create the report.");
        location.href = result.url;
      } catch (e) {
        window.alert(e.message || "Could not create the report. Please try again.");
      } finally {
        reportButton.disabled = false;
      }
    });
    actions.appendChild(reportButton);
    out.appendChild(actions);
  } catch (e) { out.textContent = "Could not reach the assistant. Check your connection and try again."; }
});
const workflowButton = $("#runWorkflow"), workflowOutput = $("#workflowResult");
if (workflowButton && workflowOutput) {
  workflowButton.addEventListener("click", async () => {
    const documentId = $("#workflowDocument").value;
    if (!documentId) { window.alert("Select a source document first."); return; }
    workflowButton.disabled = true;
    workflowOutput.hidden = false;
    workflowOutput.textContent = "Preparing a source-based summary…";
    try {
      const response = await fetch("/api/workflows", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() },
        body: JSON.stringify({
          workflow: $("#workflowType").value,
          doc_id: documentId,
          question: $("#workflowQuestion").value
        })
      });
      const result = await response.json();
      if (!response.ok || result.error) throw new Error(result.error || "Could not run this workflow.");
      workflowOutput.textContent = result.result;
      if (result.sources && result.sources.length) {
        const sourceList = document.createElement("section");
        sourceList.className = "document-sources";
        const heading = document.createElement("h4");
        heading.textContent = "Source references";
        sourceList.appendChild(heading);
        result.sources.forEach(source => {
          const link = document.createElement("a");
          link.href = source.url;
          link.target = "_blank";
          link.rel = "noopener";
          link.textContent = source.page ? `Open page ${source.page}` : "Open source document";
          sourceList.appendChild(link);
        });
        workflowOutput.appendChild(sourceList);
      }
    } catch (error) {
      workflowOutput.textContent = error.message || "Could not run this workflow.";
    } finally {
      workflowButton.disabled = false;
    }
  });
}
