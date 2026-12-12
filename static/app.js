"use strict";

const $ = (id) => document.getElementById(id);

// --- Formattazione italiana --------------------------------------------------

const euroFormat = new Intl.NumberFormat("it-IT", {
  style: "currency",
  currency: "EUR",
  useGrouping: "always",
});

// L'API manda gli importi come stringhe ("450.00"): qui si formattano soltanto, nessun calcolo.
const euro = (value) => euroFormat.format(Number(value));

// "2026-12-15" -> "15/12/2026"
const day = (iso) => iso.split("-").reverse().join("/");

// --- DOM ----------------------------------------------------------------------

// Crea un elemento. I testi passano sempre da textContent (niente innerHTML: i dati arrivano da file).
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  node.append(...children.filter((child) => child !== null));
  return node;
}

// columns: [{ title, num }], rows: array di array (testo o nodi)
function table(columns, rows) {
  const cell = (tag, content, i) =>
    el(tag, { className: columns[i].num ? "num" : "" }, content);
  return el("div", { className: "table-wrap" },
    el("table", {},
      el("thead", {}, el("tr", {}, ...columns.map((c, i) => cell("th", c.title, i)))),
      el("tbody", {}, ...rows.map((row) => el("tr", {}, ...row.map((v, i) => cell("td", v, i))))),
    ),
  );
}

const statusBadge = (status) =>
  el("span", { className: "badge " + status.toLowerCase().replace(" ", "-") }, status);

const installmentsTable = (installments) =>
  table(
    [
      { title: "Rata" }, { title: "Scadenza" }, { title: "Importo", num: true },
      { title: "Incassato", num: true }, { title: "Residuo", num: true }, { title: "Stato" },
    ],
    installments.map((i) => [
      `Rata ${i.number}`, day(i.due_date), euro(i.amount),
      euro(i.paid), euro(i.residual), statusBadge(i.status),
    ]),
  );

// --- Vista pratica -----------------------------------------------------------

function practiceHeader(p) {
  return el("section", { className: "box practice-head" },
    el("div", {},
      el("h2", {}, `Pratica ${p.practice_id}`),
      el("div", {}, `Destinazione: ${p.destination}`),
      el("div", { className: "muted" }, `Turno: ${day(p.start_date)} – ${day(p.end_date)}`),
    ),
    el("div", { className: "iban" },
      el("span", { className: "muted" }, "IBAN virtuale unico della pratica"),
      el("code", {}, p.virtual_iban),
    ),
  );
}

function kpiCards(p) {
  const card = (label, value, note = null) =>
    el("div", { className: "box" },
      el("div", { className: "muted" }, label),
      el("div", { className: "kpi-value" }, value),
      note === null ? null : el("div", { className: "muted" }, note),
    );
  const first = p.installments[0];
  return el("div", { className: "kpis" },
    card("Quota Totale Pratica", euro(p.quota)),
    card("Incassato", euro(p.paid),
      Number(p.unallocated) > 0 ? `di cui non imputato ${euro(p.unallocated)}` : null),
    card("Residuo", euro(p.residual)),
    card(`Residuo Rata ${first.number}`, euro(first.residual), `scadenza ${day(first.due_date)}`),
    card("Residuo Rate 2+3", euro(p.residual_rates_2_3)),
  );
}

function participantBlock(person) {
  return el("div", { className: "participant" },
    el("h3", {}, `${person.first_name} ${person.last_name} `,
      el("span", { className: "muted" }, `(${person.participant_id})`)),
    el("div", { className: "totals" },
      el("span", {}, `Quota: ${euro(person.quota)}`),
      el("span", {}, `Incassato: ${euro(person.paid)}`),
      el("span", {}, `Residuo: ${euro(person.residual)}`),
      Number(person.unallocated) > 0
        ? el("span", { className: "credit" }, `Credito non imputato: ${euro(person.unallocated)}`)
        : null,
    ),
    el("ul", {}, ...person.services.map((s) => el("li", {}, `${s.name}: ${euro(s.amount_eur)}`))),
    installmentsTable(person.installments),
  );
}

function movementsTable(movements) {
  if (movements.length === 0) {
    return el("p", { className: "muted" }, "Nessun bonifico attribuito a questa pratica.");
  }
  return table(
    [
      { title: "ID movimento" }, { title: "Data" }, { title: "Partecipante" },
      { title: "Importo", num: true }, { title: "Causale" }, { title: "Imputazione" },
    ],
    movements.map((m) => {
      const lines = m.allocations.map((a) => `Rata ${a.installment_number}: ${euro(a.amount)}`);
      if (Number(m.unallocated) > 0) lines.push(`Non imputato: ${euro(m.unallocated)}`);
      return [
        m.movement_id, day(m.paid_on), m.participant_name, euro(m.amount), m.description,
        el("div", {}, ...lines.map((line) => el("div", {}, line))),
      ];
    }),
  );
}

function renderPractice(p) {
  $("practice").replaceChildren(
    practiceHeader(p),
    kpiCards(p),
    el("section", { className: "box" },
      el("h2", {}, "Rate Complessive della Pratica"), installmentsTable(p.installments)),
    el("section", { className: "box" },
      el("h2", {}, "Partecipanti"), ...p.participants.map(participantBlock)),
    el("section", { className: "box" },
      el("h2", {}, "Movimenti Bancari Attribuiti"), movementsTable(p.movements)),
  );
}

// --- API ----------------------------------------------------------------------

async function api(url, options) {
  const response = await fetch(url, options);
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    let detail = body?.detail ?? `Errore HTTP ${response.status}`;
    // gli errori automatici di FastAPI sono una lista di oggetti
    if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; ");
    throw new Error(detail);
  }
  return body;
}

// Ricarica elenco e vista. `preferred`: pratica da selezionare, se presente.
async function refresh(preferred) {
  const practices = await api("/api/practices");
  const select = $("practice-select");
  const wanted = preferred ?? select.value;

  select.replaceChildren(
    ...practices.map((p) =>
      el("option", { value: p.practice_id }, `${p.practice_id} — ${p.destination}`)),
  );
  $("selector").hidden = practices.length < 2;

  if (practices.length === 0) {
    $("practice").replaceChildren(
      el("p", { className: "box muted" },
        "Nessuna pratica salvata. Carica la pratica demo o importa un file JSON."),
    );
    return;
  }
  if (practices.some((p) => p.practice_id === wanted)) select.value = wanted;
  await showSelected();
}

async function showSelected() {
  const id = $("practice-select").value;
  renderPractice(await api(`/api/practices/${encodeURIComponent(id)}`));
}

// --- Feedback e azioni -------------------------------------------------------

function showBanner(kind, message, details = []) {
  const banner = $("banner");
  banner.className = `banner ${kind}`;
  banner.replaceChildren(
    el("strong", {}, message),
    details.length ? el("ul", {}, ...details.map((d) => el("li", {}, d))) : "",
  );
  banner.hidden = false;
}

function practiceFeedback(result) {
  if (result.created) showBanner("ok", `Pratica ${result.practice_id} importata.`);
  else showBanner("warn", `Pratica ${result.practice_id} già presente: nessuna modifica.`);
  return result.practice_id;
}

function paymentsFeedback({ imported, duplicates, skipped }) {
  const details = [];
  if (imported.length) details.push(`Importati: ${imported.join(", ")}`);
  if (duplicates.length) details.push(`Duplicati ignorati: ${duplicates.join(", ")}`);
  for (const row of skipped) {
    details.push(`Riga ${row.line} scartata (${row.movement_id || "senza id"}): ${row.reason}`);
  }
  showBanner(
    skipped.length || !imported.length ? "warn" : "ok",
    `Bonifici: ${imported.length} importati, ${duplicates.length} duplicati ignorati, ` +
      `${skipped.length} righe scartate.`,
    details,
  );
}

// --- Badge database -----------------------------------------------------------

// Un errore momentaneo (cold start, riavvio, rete) non deve restare fisso sul badge: si ritenta
// con attese crescenti, poi ogni 30 secondi finché /api/status non risponde.
const HEALTH_RETRY_MS = [1000, 2000, 4000, 8000, 16000, 30000];
let healthTimer;

async function checkHealth(attempt = 0) {
  clearTimeout(healthTimer);
  try {
    // AbortSignal.timeout manca nei browser meno recenti (es. Safari < 16): senza `?.` il
    // controllo fallirebbe sempre, anche con il server a posto.
    const health = await api("/api/status", { cache: "no-store", signal: AbortSignal.timeout?.(10000) });
    if (!health?.database) throw new Error("Risposta di /api/status non valida");
    $("db-badge").textContent = `DB: ${health.database}`;
    $("db-badge").title = "";
  } catch (error) {
    console.warn("Controllo /api/status fallito:", error);
    $("db-badge").textContent = "DB: non raggiungibile";
    $("db-badge").title = String(error); // il motivo si legge passando il mouse sul badge
    const delay = HEALTH_RETRY_MS[Math.min(attempt, HEALTH_RETRY_MS.length - 1)];
    clearTimeout(healthTimer);
    healthTimer = setTimeout(() => checkHealth(attempt + 1), delay);
  }
}

// Esegue un'azione con i pulsanti bloccati, mostra gli errori e ricarica la vista.
async function run(action) {
  const buttons = document.querySelectorAll("button");
  buttons.forEach((b) => (b.disabled = true));
  $("banner").hidden = true;
  try {
    const selectId = await action();
    await refresh(selectId);
  } catch (error) {
    showBanner("err", error.message);
  } finally {
    buttons.forEach((b) => (b.disabled = false));
    checkHealth(); // il badge segue lo stato attuale anche dopo ogni azione
  }
}

const post = (url, body) => api(url, { method: "POST", body });

function upload(url, input) {
  const data = new FormData();
  data.append("file", input.files[0]);
  return post(url, data);
}

$("btn-demo-practice").addEventListener("click", () =>
  run(async () => practiceFeedback(await post("/api/demo/load-practice"))));

$("btn-demo-payments").addEventListener("click", () =>
  run(async () => paymentsFeedback(await post("/api/demo/load-payments"))));

$("btn-reset").addEventListener("click", () => {
  if (!confirm("Svuotare il database? Pratiche e bonifici verranno cancellati.")) return;
  run(async () => {
    await post("/api/demo/reset");
    showBanner("ok", "Database svuotato.");
  });
});

$("form-practice").addEventListener("submit", (event) => {
  event.preventDefault();
  run(async () => {
    const id = practiceFeedback(await upload("/api/practices/import", $("file-practice")));
    event.target.reset();
    return id;
  });
});

$("form-payments").addEventListener("submit", (event) => {
  event.preventDefault();
  run(async () => {
    paymentsFeedback(await upload("/api/payments/import", $("file-payments")));
    event.target.reset();
  });
});

$("practice-select").addEventListener("change", () =>
  showSelected().catch((error) => showBanner("err", error.message)));

checkHealth();

refresh().catch((error) => showBanner("err", error.message));
