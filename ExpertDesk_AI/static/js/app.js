const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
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
const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(r => r.json());
// chat
const chat = $("#chat");
if (chat) {
  chat.scrollTop = chat.scrollHeight;
  const add = (cls, txt) => { const d = document.createElement("div"); d.className = "msg " + cls; d.textContent = txt; chat.appendChild(d); chat.scrollTop = chat.scrollHeight; return d; };
  const send = async () => {
    const i = $("#chatIn"), m = i.value.trim(); if (!m) return; i.value = ""; add("user", m); const w = add("assistant", "Thinking…");
    const r = await post("/api/chat", { message: m, doc_id: $("#wsDoc").value });
    w.textContent = r.reply;
    if (r.card) { const c = document.createElement("div"); c.className = "vcard";
      c.innerHTML = `<b>Invoice verification – ${r.card.status}</b><br>Invoice total: ${r.card.total}<br>Calculated total: ${r.card.calc}<br>Difference: ${r.card.diff}<br><a href="${r.card.link}">Review invoice →</a>`; w.appendChild(c); }
  };
  $("#send").onclick = send; $("#chatIn").onkeydown = e => e.key === "Enter" && send();
  $$(".chip").forEach(c => c.onclick = () => { $("#chatIn").value = c.textContent; $("#chatIn").focus(); });
}
// document assistant
const out = $("#daOut");
if (out) $$(".da").forEach(b => b.onclick = async () => {
  out.hidden = false; out.textContent = "Working…"; let tid;
  const r = await post("/api/assistant", { doc_id: $("#daDoc").value, action: b.dataset.a, question: $("#daQ").value });
  if (r.error) { out.textContent = r.error; return; }
  out.textContent = r.result; $("#daNote").hidden = false; tid = r.task_id;
  const rb = document.createElement("button"); rb.className = "btn ghost"; rb.textContent = "Save as PDF report"; rb.style.display = "block"; rb.style.marginTop = "10px";
  rb.onclick = async () => { const x = await fetch("/api/assistant/report/" + tid, { method: "POST" }).then(r => r.json()); location.href = x.url; }; out.appendChild(rb);
});
