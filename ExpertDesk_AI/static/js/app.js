const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const csrfToken = () => $('meta[name="csrf-token"]')?.content || "";
document.addEventListener("click", e => {
  const o = e.target.closest("[data-open]"); if (o) $("#" + o.dataset.open).classList.add("open");
  if (e.target.closest("[data-close]")) $(".modal.open")?.classList.remove("open");
  const t = e.target.closest(".tab");
  if (t) { const box = t.closest(".panel"); $$(".tab", box).forEach(x => x.classList.remove("on")); $$(".tp", box).forEach(x => x.classList.remove("on"));
    t.classList.add("on"); $("#" + t.dataset.tab).classList.add("on"); }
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
    const enabled = Boolean(id && ["Invoice", "Receipt", "Other"].includes(type));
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
  addLineItem.addEventListener("click", () => lineItems.appendChild(lineItemTemplate.content.cloneNode(true)));
  lineItems.addEventListener("click", e => {
    const remove = e.target.closest("[data-remove-line]");
    if (!remove) return;
    const rows = $$(".line-item-row", lineItems);
    if (rows.length === 1) $$("input", rows[0]).forEach(input => { input.value = ""; });
    else remove.closest(".line-item-row").remove();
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
    const actions = document.createElement("div");
    actions.className = "message-actions";
    actions.appendChild(button);
    container.appendChild(actions);
  };
  const send = async e => {
    e.preventDefault();
    const m = chatInput.value.trim();
    if (!m) { chatInput.focus(); return; }
    chat.querySelector(".chat-empty")?.remove();
    chatInput.value = "";
    if (activeChat && activeChat.textContent.trim() === "New chat") activeChat.textContent = m.slice(0, 48);
    add("user", m);
    const w = add("assistant is-loading", "Thinking…");
    const sendButton = $("#send", chatForm);
    sendButton.disabled = true;
    try {
      const wsDoc = $("#wsDoc");
      const r = await post("/api/chat", {
        message: m,
        doc_id: wsDoc ? wsDoc.value : "",
        session_id: chatForm.dataset.sessionId
      });
      if (r.error) { w.textContent = r.error; return; }
      w.textContent = r.reply;
      addDisclaimer(w);
      if (r.task_id) addReportButton(w, r.task_id);
    } catch (e) { w.textContent = "Could not reach the assistant. Check your connection and try again."; }
    finally { w.classList.remove("is-loading"); sendButton.disabled = false; }
  };
  chatForm.addEventListener("submit", send);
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

      const workflowButton = $("#runWorkflow"), workflowOutput = $("#workflowResult");
      if (workflowButton && workflowOutput) workflowButton.addEventListener("click", async () => {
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
