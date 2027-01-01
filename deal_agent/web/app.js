// Everything from the server is added as text, never as HTML: seller notes and model output are not trusted.
const $ = (id) => document.getElementById(id);
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined).map((c) => c instanceof Node ? c : String(c)));
  return node;
}
const rupees = (n) => (n < 0 ? "−" : "") + "₹" + Math.abs(n).toLocaleString("en-IN");
const dollars = (n) => n === null || n === undefined ? "unknown" : n === 0 ? "$0" : "$" + n.toFixed(4);
const seconds = (n) => n === null || n === undefined ? "–" : n.toFixed(1) + " s";
const percent = (n) => n === null || n === undefined ? "–" : Math.round(n * 100) + "%";
const count = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;

const problem = async (response) => {
  const data = await response.json().catch(() => ({}));
  return new Error(typeof data.detail === "string" ? data.detail : `Something went wrong (${response.status}).`);
};
async function get(path) {
  const response = await fetch(path);
  if (!response.ok) throw await problem(response);
  return response.json();
}

// ---- Ask ----
let street = null, online = false;
const mine = [];  // online, this browser keeps its own runs; nobody else can open them
const isNight = () => document.documentElement.dataset.theme === "dark";
import("/static/scene.js").then(({ createStreet }) => createStreet($("street"), $("tags"), isNight())).then((made) => { street = made; street.setNight(isNight()); })
  .catch((error) => console.warn("The 3D street could not start. The page works without it.", error));

function nameThemeButton() {
  const text = isNight() ? "Switch to day" : "Switch to night";
  $("theme").setAttribute("aria-label", text);
  $("theme").title = text;
}
$("theme").addEventListener("click", () => {
  document.documentElement.dataset.theme = isNight() ? "light" : "dark";
  try { localStorage.setItem("theme", document.documentElement.dataset.theme); } catch { /* private window: just not remembered */ }
  nameThemeButton();
  street?.setNight(isNight());
});
nameThemeButton();

const STORES = ["NovaKart", "MegaBasket", "TechTown", "DailyDen"];
let doing = null;
function step(text, kind = "") {
  doing?.remove();
  doing = null;
  const item = el("li", kind ? { class: kind } : {}, text);
  $("steps").append(item);
  if (kind === "now") doing = item;
}

function showEvent(event) {
  if (event.type === "thinking") { street?.think(); return step("Thinking", "now"); }
  if (event.type === "tool_start") {
    if (["get_listings", "compare_deals"].includes(event.name)) street?.checking(STORES);
    return;
  }
  if (event.type !== "tool_end") return;
  for (const store of event.down) { street?.down(store); step(`${store} did not answer`, "no"); }
  if (event.error) return step(event.error, "no");
  if (event.name === "ask_user") return step("Needs one detail from you");
  if (event.name === "search_products") return step(event.found ? `Found ${count(event.found, "matching product")}` : "No product matched that search");
  if (event.name === "search_policies") return step(`Read ${count(event.found, "store policy", "store policies")}`);
  if (event.name === "get_offers") { street?.found(event.store, "Offers"); return step(`Read the offers at ${event.store}`); }
  if (event.name === "get_listings") {
    for (const l of event.listed) street?.found(l.store, l.in_stock ? rupees(l.price) : "Sold out");
    return step(`Checked ${count(event.listed.length, "store")} for stock and price`);
  }
  if (event.deals.length) {
    const best = {};
    for (const deal of event.deals) if (!best[deal.store] || deal.final_price < best[deal.store].final_price) best[deal.store] = deal;
    for (const deal of Object.values(best)) street?.found(deal.store, rupees(deal.final_price));
    const low = event.deals.reduce((a, b) => (b.final_price < a.final_price ? b : a));
    return step(event.deals.length === 1 ? `Worked out ${rupees(low.final_price)} at ${low.store}`
      : `Worked out ${event.deals.length} final prices. Lowest: ${rupees(low.final_price)} at ${low.store}`);
  }
  if (event.name === "compare_deals") return step("No store has it in stock", "no");
  if (event.name === "submit_answer" && event.outcome === "rejected") return step("The answer did not match the evidence, so it was sent back", "no");
}

function showAnswer(run) {
  if (online) { const old = mine.findIndex((r) => r.run_id === run.run_id); if (old >= 0) mine.splice(old, 1); mine.unshift(run); }
  step("");
  $("steps").lastChild.remove();
  const answer = run.answer || { kind: "failed", message: "No answer.", notes: [] }, deal = answer.deal;
  $("receipt").replaceChildren();
  $("receipt").hidden = !deal;
  if (deal) {
    const line = (name, amount, kind) => el("div", kind ? { class: kind } : {}, el("dt", {}, name), el("dd", {}, rupees(amount)));
    $("receipt").append(el("div", { class: "receipt print" }, el("h2", {}, deal.product),
      el("p", {}, `${deal.store}, arrives in ${count(deal.delivery_days, "day")}`),
      el("dl", {}, line("Listed price", deal.listed_price), ...deal.lines.map((l) => line(l.label, l.amount)), line("You pay", deal.final_price, "total"))));
    street?.win(deal.store, rupees(deal.final_price));
  } else street?.rest();

  const box = $("answer");
  if (answer.kind === "question") {
    const input = el("textarea", { id: "reply", maxlength: "500", required: "" });
    box.replaceChildren(el("form", { onsubmit: (event) => { event.preventDefault(); send(`/v1/runs/${run.run_id}/reply/stream`, { message: input.value, saved: run.saved }, false); } },
      el("h2", {}, el("label", { for: "reply" }, answer.message)), el("p", {}, " "), el("div", { class: "row" }, input, el("button", { class: "primary" }, "Reply"))));
    input.focus();
    return;
  }
  box.replaceChildren(el("p", { style: "font-size: 20px" }, answer.message),
    ...(answer.notes || []).map((note) => el("p", { class: "note" }, note)));
  if (answer.citations) box.append(el("p", { class: "muted small" }, "From the store policy: " + answer.citations.join(", ")));
  box.append(el("p", { class: "muted small" }, `${count(run.steps, "step")} in ${seconds(run.seconds)}, cost ${dollars(run.cost_usd)}. `,
    el("button", { class: "link", onclick: () => { open("runs"); showRun(run.run_id); } }, "See the full trace")));
}

function fail(message) {
  step("Stopped", "no");
  street?.rest();
  $("receipt").hidden = true;
  $("answer").replaceChildren(el("p", { class: "bad", role: "alert" }, message));
}

async function send(path, body, fresh = true) {
  const button = $("send");
  button.disabled = true;
  button.textContent = "Checking stores";
  $("result").hidden = false;
  $("answer").replaceChildren();
  if (fresh) { $("receipt").replaceChildren(); $("receipt").hidden = true; $("steps").replaceChildren(); street?.reset(); }
  step("Starting", "now");
  try {
    const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!response.ok) throw await problem(response);
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let waiting = "", ended = false;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const parts = (waiting + value).split("\n\n");
      waiting = parts.pop();
      for (const part of parts) {
        const event = JSON.parse(part.slice(6));
        if (event.type === "end") { ended = true; showAnswer(event.run); }
        else if (event.type === "error") throw new Error(event.message);
        else showEvent(event);
      }
    }
    if (!ended) throw new Error("The connection closed before the answer arrived. Please try again.");
  } catch (error) { fail(error.message); }
  finally { button.disabled = false; button.textContent = "Find the best deal"; }
}

// ---- Recorded runs: the public page has no model key ----
let playing = 0;
const pause = (s) => new Promise((done) => setTimeout(done, s * 1000));
async function play(run, button) {
  const me = ++playing, [first, ...later] = run.turns;
  for (const b of $("picks").children) b.setAttribute("aria-pressed", b === button);
  $("result").hidden = false;
  $("answer").replaceChildren();
  $("receipt").replaceChildren();
  $("receipt").hidden = true;
  $("steps").replaceChildren();
  street?.reset();
  const turn = async ({ events, run: ended }) => {
    let clock = 0;
    for (const [at, event] of events) {
      await pause(Math.min(at - clock, 4));
      if (me !== playing) return false;
      clock = at;
      showEvent(event);
    }
    await pause(0.3);
    if (me !== playing) return false;
    showAnswer(ended);
    await pause(ended.answer?.deal ? 1.4 : 0.2);  // time to see the winning shop first
    if (me !== playing) return false;
    $("result").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center" });
    return true;
  };
  if (!(await turn(first))) return;
  for (const next of later) {
    const box = $("reply");
    box.value = next.said;
    box.readOnly = true;
    $("answer").querySelector("form").onsubmit = null;
    const reply = $("answer").querySelector("button");
    await new Promise((done) => reply.addEventListener("click", (event) => { event.preventDefault(); event.stopPropagation(); done(); }, { once: true }));
    if (me !== playing) return;
    $("answer").replaceChildren();
    if (!(await turn(next))) return;
  }
}
async function useRecorded() {
  const { made, runs } = await get("/v1/recorded");
  $("made").textContent = "recorded on " + new Date(made + "T12:00").toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" });
  $("recorded").hidden = false;
  for (const node of document.querySelectorAll("#ask-form > label, #ask-form > .row, #cards, #examples, #online, #tab-health")) node.hidden = true;
  $("shelf-hint").textContent = "The prices below are before coupons and card offers.";
  $("goods").inert = true;
  $("picks").append(...runs.map((run) => {
    const button = el("button", { type: "button", class: "pick", "aria-pressed": "false", onclick: () => play(run, button) },
      el("b", {}, run.title), el("span", { class: "muted small" }, run.question + (run.cards.length ? ` (pays with a ${run.cards[0].bank} ${run.cards[0].card_type} card)` : "")));
    return button;
  }));
}

$("ask-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const cards = [...document.querySelectorAll("#cards input:checked")].map((box) => JSON.parse(box.value));
  send("/v1/ask/stream", { message: $("question").value, cards });
});
$("question").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); $("ask-form").requestSubmit(); }
});
for (const [name, question] of [["Gaming laptop under ₹70,000", "I need a laptop under ₹70,000 for gaming, with at least 16GB RAM and a dedicated graphics card. Cheapest one that fits."],
  ["Running shoes", "Cheap running shoes for me, any brand"], ["Return policy", "Can I return earbuds to TechTown after opening them?"]]) {
  $("examples").append(el("button", { type: "button", class: "chip", onclick: () => { $("question").value = question; $("question").focus(); } }, name));
}
// ---- The shelf: made-up products cannot be guessed, so show them ----
const AISLES = [["phone", "Phones", "#ff6b35"], ["laptop", "Laptops", "#1b6ca8"], ["audio", "Audio", "#d7263d"], ["shoes", "Shoes", "#2e8b6f"], ["kitchen", "Kitchen", "#f2a900"]];
const about = {
  phone: (s) => `${s.ram_gb}GB RAM, ${s.battery_mah.toLocaleString("en-IN")} mAh battery`,
  laptop: (s) => `${s.ram_gb}GB RAM, ${s.gpu.startsWith("dedicated") ? s.gpu.replace("dedicated", "graphics card with") : "no graphics card"}`,
  audio: (s) => s.type[0].toUpperCase() + s.type.slice(1) + (s.noise_cancelling === "yes" ? ", noise cancelling" : ""),
  shoes: (s) => `For ${s.use}`, kitchen: (s) => s.type[0].toUpperCase() + s.type.slice(1),
};
function showAisle(products, category) {
  for (const button of $("aisles").children) button.setAttribute("aria-pressed", button.dataset.category === category);
  const items = new Map();  // one card for a shoe, whatever the number of sizes
  for (const product of products.filter((p) => p.category === category)) {
    const name = product.name.replace(/ Size \d+$/, ""), item = items.get(name) || { ...product, name, sizes: [], price: null };
    if (product.specs.size_uk) item.sizes.push(product.specs.size_uk);
    if (product.price !== null && (item.price === null || product.price < item.price)) item.price = product.price;
    items.set(name, item);
  }
  $("goods").replaceChildren(...[...items.values()].map((item) => el("button", { type: "button", class: "good-item", onclick: () => {
    $("question").value = `Cheapest way to buy the ${item.name}?`;
    scrollTo({ top: 0, behavior: "smooth" });
    $("question").focus({ preventScroll: true });
  } }, el("b", {}, item.name), el("span", { class: "muted small" }, about[category](item.specs) + (item.sizes.length ? `, UK ${item.sizes.join(", ")}` : "")),
    el("span", { class: "price" }, item.price === null ? "Sold out" : "from " + rupees(item.price)))));
}
get("/v1/products").then((products) => {
  $("aisles").append(...AISLES.map(([category, name, tint]) => el("button", { type: "button", class: "aisle", "data-category": category, style: `--tint: ${tint}`, onclick: () => showAisle(products, category) },
    el("img", { src: `/static/products/${category}.webp`, alt: "", width: "480", height: "400" }), name)));
  showAisle(products, "phone");
});
get("/v1/options").then(({ cards }) => $("cards").append(...cards.map((card) => el("label", { class: "chip" },
  el("input", { type: "checkbox", value: JSON.stringify(card) }), `${card.bank} ${card.card_type}`))));
get("/health").then((health) => {
  $("demo").hidden = !health.demo;
  online = health.online;
  $("online").hidden = !online;
  if (health.recorded) return useRecorded();
  if (!health.ok) { $("result").hidden = false; $("receipt").hidden = true; $("answer").replaceChildren(el("p", { class: "note" }, health.problem)); $("steps-title").hidden = true; } });

// ---- Runs, health, evals ----
const text = (name) => ({ name }), num = (name) => ({ name, kind: "num" }), wide = (name) => ({ name, kind: "wide" });
function table(headers, rows) {
  const kind = (i) => headers[i].kind ? { class: headers[i].kind } : {};
  return el("div", { class: "scroll", tabindex: "0", role: "region", "aria-label": "Table" }, el("table", {},
    el("thead", {}, el("tr", {}, ...headers.map((h, i) => el("th", kind(i), h.name)))),
    el("tbody", {}, ...rows.map((row) => el("tr", {}, ...row.map((cell, i) => el("td", kind(i), cell)))))));
}
const states = { done: ["Answered", "good"], stopped: ["Stopped", "bad"], needs_input: ["Waiting for a reply", "warn"], running: ["Running", "muted"] };
const status = (run) => el("span", { class: states[run.status][1] }, states[run.status][0] + (run.stop_reason ? ": " + run.stop_reason : ""));

async function showRuns() {
  const runs = online ? mine.map((r) => ({ ...r, active_s: r.seconds, cost_known: r.cost_usd !== null,
    tokens_in: r.trace.reduce((n, s) => n + s.tokens_in, 0), tokens_out: r.trace.reduce((n, s) => n + s.tokens_out, 0) })) : await get("/v1/runs");
  $("view-runs").replaceChildren(el("section", { class: "panel" }, el("h2", {}, online ? "Your questions" : "Latest runs"), online ? el("p", { class: "muted" }, "Only this page can see them. They are gone when you close or reload it.") : null, runs.length ? table(
    [wide("Question"), text("Result"), num("Steps"), num("Time"), num("Tokens"), num("Cost")],
    runs.map((run) => [el("button", { class: "link", onclick: () => showRun(run.run_id) }, run.request), status(run), run.steps,
      seconds(run.active_s), (run.tokens_in + run.tokens_out).toLocaleString("en-IN"), dollars(run.cost_known ? run.cost_usd : null)]))
    : el("p", { class: "muted" }, "No runs yet. Ask something first.")));
}

async function showRun(id) {
  const own = mine.find((r) => r.run_id === id), run = own ? { ...own, spans: own.trace } : await get("/v1/runs/" + id), spans = run.spans;
  const start = Math.min(...spans.map((s) => s.started)), end = Math.max(...spans.map((s) => s.started + s.ms / 1000)), total = end - start || 1;
  const color = { model: "var(--series-1)", tool: "var(--series-2)" };
  const pretty = (value) => { try { return JSON.stringify(JSON.parse(value), null, 1); } catch { return value || ""; } };
  const bar = (s) => {
    const left = Math.min((s.started - start) / total * 100, 98);
    return el("div", { class: "track", title: `${s.name}: starts at ${(s.started - start).toFixed(2)} s, takes ${(s.ms / 1000).toFixed(2)} s` },
      el("div", { class: "bar", style: `background:${color[s.kind]};left:${left}%;width:${Math.min(s.ms / 10 / total, 100 - left)}%` }));
  };
  $("view-runs").replaceChildren(el("section", { class: "panel" },
    el("p", {}, el("button", { class: "link", onclick: showRuns }, "Back to all runs")), el("p", {}, " "), el("h2", {}, run.request),
    el("p", {}, status(run), `, ${count(run.steps, "step")}, ${seconds(run.seconds)}, cost ${dollars(run.cost_usd)}`),
    el("div", { class: "legend" }, el("span", {}, el("i", { style: "background:var(--series-1)" }), "Model"),
      el("span", {}, el("i", { style: "background:var(--series-2)" }), "Tool")),
    table([num("Step"), wide("Call (open to read it)"), text("Result"), text("When it ran"), num("Time"), num("Tokens in / out")], spans.map((s) => [s.step,
      el("details", {}, el("summary", {}, s.name, s.retries ? el("span", { class: "warn" }, `, tried ${JSON.parse(s.retries).length + 1} times`) : null),
        s.retries ? el("pre", {}, JSON.parse(s.retries).join("\n")) : null, el("pre", {}, pretty(s.input)), el("pre", {}, pretty(s.output))),
      el("span", { class: s.outcome === "ok" ? "good" : "bad" }, s.outcome), bar(s),
      s.ms >= 1000 ? seconds(s.ms / 1000) : Math.round(s.ms) + " ms",
      s.kind === "model" ? s.tokens_in.toLocaleString("en-IN") + " / " + s.tokens_out.toLocaleString("en-IN") : "–"]))));
}

async function showHealth() {
  const { metrics: m, alerts } = await get("/v1/metrics");
  const fact = (name, value) => el("div", {}, el("span", { class: "muted small" }, name), el("b", {}, value));
  $("view-health").replaceChildren(
    el("section", { class: "panel" }, el("h2", {}, "Last 24 hours"), el("p", {}, " "), el("div", { class: "facts" }, fact("Questions", m.runs),
      fact("Answered", m.answered + m.stopped ? percent(m.answered / (m.answered + m.stopped)) : "–"), fact("Typical time", seconds(m.p50_s)),
      fact("95% finish within", seconds(m.p95_s)), fact("Cost per answer", m.answered ? dollars(m.cost_per_answer_usd) : "–"), fact("Spent", dollars(m.spend_usd)))),
    el("section", { class: "panel" }, el("h2", {}, "Alerts"), alerts.length ? table([text("Problem"), text("Now"), text("Limit"), wide("What to do")],
      alerts.map((a) => [el("span", { class: "bad" }, a.name), a.value, a.limit, a.do])) : el("p", { class: "good" }, "Nothing needs attention.")),
    el("section", { class: "panel" }, el("h2", {}, "Tools"), Object.keys(m.tools).length ? table([text("Tool"), num("Calls"), num("Not OK"), num("95% finish within")],
      Object.entries(m.tools).map(([name, t]) => [name, t.calls, t.not_ok, t.p95_ms + " ms"])) : el("p", { class: "muted" }, "No calls yet.")));
}

async function showEvals() {
  const results = await get("/v1/evals");
  $("view-evals").replaceChildren(el("section", { class: "panel" }, el("h2", {}, "Test results"),
    el("p", { class: "muted" }, "“dev” tasks were used to improve the agent. “held” tasks were not, so trust those more. Cost is what a paid key would cost."),
    results.length ? table([text("Model"), text("Tools"), text("Prompt"), text("Tasks"), num("Passed"), num("Runs per task"), num("Typical time"), num("Cost per pass")],
      results.map((r) => [r.model, r.toolset, r.prompt, r.split, `${percent(r.summary.rate)} (${r.summary.passed}/${r.summary.of})`,
        r.runs_per_task, seconds(r.summary.seconds_p50), dollars(r.summary.cost_per_pass_usd)]))
      : el("p", { class: "muted" }, "No results yet. Run: python -m deal_agent.evals.run")));
}

const views = { ask: null, runs: showRuns, health: showHealth, evals: showEvals };
function open(view) {
  for (const name of Object.keys(views)) {
    $("tab-" + name).setAttribute("aria-selected", name === view);
    $("view-" + name).hidden = name !== view;
  }
  scrollTo(0, 0);
}
for (const [name, load] of Object.entries(views)) $("tab-" + name).addEventListener("click", async () => {
  open(name);
  try { await load?.(); }
  catch (error) { $("view-" + name).replaceChildren(el("section", { class: "panel" }, el("p", { class: "bad", role: "alert" }, error.message))); }
});
