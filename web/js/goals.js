/* Brooks IS Dashboard - goals.js
   My Goals (a tab on the agent page) and Settings -> Goals (where managers
   set, confirm and switch on each agent's goal).

   One of the page's script files (see index.html for the load order). They
   share one global scope, exactly as when this was a single app.js: a function
   or constant defined in any file can be used from any other. */
"use strict";

const MG_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
  "October", "November", "December"];
const MG_AUTO_MS = 5 * 60 * 1000;      // the page's own refresh, only while it is on screen

function mgUsd(v) { return (v < 0 ? "-$" : "$") + Math.abs(Math.round(v || 0)).toLocaleString("en-US"); }

/* mgEl("div", "class", child, "text", ...): text is always added as text, never as HTML */
function mgEl(tag, cls, ...kids) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  n.append(...kids.filter((k) => k != null));
  return n;
}

function mgDay(iso) {
  return new Date(iso + "T12:00:00").toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" });
}

/* "1:15 PM", or "Nov 9, 5:02 AM" when it wasn't today */
function mgTime(iso) {
  const d = new Date(iso), t = d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? t
    : `${d.toLocaleDateString("en-US", { month: "short", day: "numeric" })}, ${t}`;
}

function mgPill(pace, extra) {
  const cls = { "On pace": "on", "Slightly behind": "mid", "Behind": "off" }[pace] || "plain";
  return mgEl("span", "mg-pill " + cls, pace + (extra ? ", " + extra : ""));
}

function mgBar(share, label) {
  const b = mgEl("div", "mg-bar"), f = mgEl("div", "mg-fill");
  f.style.width = Math.max(0, Math.min(100, share * 100)) + "%";
  b.setAttribute("role", "img"); b.setAttribute("aria-label", label);
  b.append(f);
  return b;
}

/* ---------- the agent's page ---------- */
const MG = { asQ: "", data: null, note: "", busy: false, timer: null };

async function loadMyGoals(asQ) {
  MG.asQ = asQ;
  noteInto("#mg-body", "Counts the same sales as My Numbers on \"Sold\": renewals are in, upsells are out. A sale shows up once its first " +
    "service is booked. New sales are checked every 5 minutes while this page is open, or when you press Refresh.", true);
  const first = !MG.data;
  if (first) $("#mg-body").replaceChildren(noData("Loading your goals…"));
  try {
    const r = await fetch(`/api/my/goals?x=1${asQ}`), d = await r.json();
    if (!r.ok) { $("#mg-body").replaceChildren(noData(d.error || "Couldn't load your goals right now.")); return; }
    MG.data = d;
    renderMyGoals();
  } catch (e) {
    if (first) $("#mg-body").replaceChildren(noData("Couldn't load your goals right now. Try again in a minute."));
    return;
  }
  if (MG.data.goal) refreshMyGoals(true);
  if (!MG.timer) {
    MG.timer = setInterval(() => {
      if (!document.hidden && $("#mesub-goals").classList.contains("active")) refreshMyGoals(true);
    }, MG_AUTO_MS);
  }
}

function mgNote(text) {
  MG.note = text;
  const n = $("#mg-note"); if (n) n.textContent = text;
}

/* Look for new sales. `auto` is the page's own refresh: it only speaks up when
   something changed. Whatever happens, the last numbers stay on screen. */
async function refreshMyGoals(auto) {
  if (MG.busy) return;
  MG.busy = true;
  const btn = $("#mg-refresh");
  if (btn) btn.disabled = true;
  if (!auto) mgNote("Checking for new sales…");
  const at = () => (MG.data.updated ? mgTime(MG.data.updated) : "the last sync");
  try {
    let d = null;
    for (let i = 0; i < 6; i++) {
      const r = await fetch(`/api/my/goals/refresh?x=1${MG.asQ}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ auto: !!auto }) });
      if (!r.ok) throw new Error("refresh " + r.status);
      d = await r.json();
      if (d.refresh !== "working") break;       // someone else's click is fetching: share its answer
      await new Promise((ok) => setTimeout(ok, 2500));
    }
    const was = MG.data.goal ? MG.data.goal.ytd.sold : 0;
    MG.data = d;
    const more = d.goal ? d.goal.ytd.sold - was : 0;
    MG.note = more > 0 ? `${mgUsd(more)} more sold. Updated ${at()}`
      : d.refresh === "syncing" ? `The full update is running. Showing sales as of ${at()}`
        : d.refresh === "failed" ? `Couldn't check for new sales. Showing sales as of ${at()}`
          : auto || more < 0 ? `Updated ${at()}` : `No new sales yet. Updated ${at()}`;
    renderMyGoals();
  } catch (e) {
    mgNote(`Couldn't check for new sales. Showing sales as of ${at()}`);
  } finally {
    MG.busy = false;
    const b = $("#mg-refresh"); if (b) b.disabled = false;
  }
}

function renderMyGoals() {
  const d = MG.data, g = d.goal, box = $("#mg-body"), hadFocus = document.activeElement && document.activeElement.id === "mg-refresh";
  $("#mg-year").textContent = g ? `${d.year}` : "";
  if (!g) {
    box.replaceChildren(mgEl("div", "mg-card", mgEl("h3", "", `Your ${d.year} goal isn't ready yet`),
      mgEl("p", "mg-soft", "Your manager is still setting it. It will show up here as soon as it's confirmed.")));
    return;
  }
  const kids = [];
  if (d.hidden_why) {
    const banner = $("#me-banner .me-banner");
    if (banner) banner.firstChild.textContent = `Preview of ${d.agent}'s page. `;
    kids.push(mgEl("div", "me-banner", d.hidden_why === "not confirmed"
      ? `${d.agent} can't see this yet: the goal isn't confirmed.`
      : `${d.agent} can't see this yet: My Goals is switched off for them in Settings, Goals.`));
  }
  const top = mgEl("section", "mg-top", mgToday(g), mgMonth(g));
  const chart = mgEl("section", "mg-card mg-wide", mgEl("h3", "", "Goal and sold by month"), mgMonths(g));
  const bottom = mgEl("div", "mg-row", chart);
  if (g.earnings) {
    const e = g.earnings, pct = (100 * e.rate).toFixed(1).replace(/\.0$/, "") + "%";
    const line = (name, amount, how) => mgEl("div", "mg-pay", mgEl("div", "", mgEl("b", "", name), mgEl("b", "", mgUsd(amount))), mgEl("div", "mg-soft", how));
    bottom.append(mgEl("section", "mg-card mg-earn", mgEl("h3", "", "Estimated income"),
      mgEl("div", "mg-big", "About " + mgUsd(e.amount)),
      mgEl("div", "mg-soft", `if you hit your ${mgUsd(g.ytd.goal)} goal`),
      line("Commission", e.commission, e.flat ? `${pct} of what you sell` : `About ${pct} of what you sell, after typical cancellations`),
      e.hourly ? line("Hourly", e.hourly, `${mgUsd(e.wage)} an hour for about ${e.hours.toLocaleString("en-US")} hours`) : null,
      mgEl("p", "mg-fine", e.note)));
  }
  kids.push(top, mgYear(g), bottom);
  box.replaceChildren(...kids);
  if (hadFocus) $("#mg-refresh").focus();
}

function mgToday(g) {
  const t = g.today, month = MG_MONTHS[g.month.n - 1], out = mgEl("div", "mg-today");
  const line = (...k) => mgEl("div", "mg-line", ...k), b = (s) => mgEl("b", "", s);
  const soldLine = () => line(b(`${mgUsd(t.sold)} sold today`), t.to_go > 0 ? `, ${mgUsd(t.to_go)} to go` : "");
  if (g.phase === "after") {
    out.append(mgEl("div", "mg-need", mgUsd(g.ytd.sold)), mgEl("div", "mg-sub", `sold in ${g.year}`));
  } else if (g.phase === "before") {
    out.append(mgEl("div", "mg-need", mgUsd(t.needed)), mgEl("div", "mg-sub", `needed per working day in ${month}`),
      line(t.day ? `Your ${g.year} goal starts ${mgDay(t.day)}.` : ""));
  } else if (g.ytd.hit || g.month.hit) {
    out.append(mgEl("div", "mg-need", mgUsd(t.sold)), mgEl("div", "mg-sub", "sold today"),
      line(b(g.ytd.hit ? `You hit your ${g.year} goal!` : `You hit your ${month} goal!`),
        g.ytd.hit ? " Everything from here is extra." : " Everything from here gets you ahead for the year."));
  } else if (t.works) {
    out.append(mgEl("div", "mg-need", mgUsd(t.needed)), mgEl("div", "mg-sub", "needed today"), soldLine());
    if (t.to_go === 0) out.append(line("That's today's number. Nice work!"));
  } else {
    out.append(mgEl("div", "mg-need", mgUsd(t.needed)), mgEl("div", "mg-sub", t.day ? `needed on ${mgDay(t.day)}` : "needed today"),
      line("You're off today.", t.sold ? " " : "", t.sold ? b(`${mgUsd(t.sold)} sold anyway!`) : ""));
  }
  const btn = mgEl("button", "", "Refresh");
  btn.type = "button"; btn.id = "mg-refresh"; btn.disabled = MG.busy;
  btn.addEventListener("click", () => refreshMyGoals(false));
  const note = mgEl("span", "", MG.note || (MG.data.updated ? `Updated ${mgTime(MG.data.updated)}` : ""));
  note.id = "mg-note"; note.setAttribute("aria-live", "polite");
  out.append(mgEl("div", "mg-refresh", btn, note));
  return out;
}

function mgMonth(g) {
  const m = g.month, name = MG_MONTHS[m.n - 1], days = m.days_left;
  const head = mgEl("div", "mg-head", mgEl("h3", "", g.phase === "during" ? "This month" : name),
    m.hit ? mgEl("span", "mg-pill on", "Goal hit") : g.phase === "during" ? mgPill(m.pace) : null);
  const left = days === 0 ? "No working days left" : `${days} working day${days === 1 ? "" : "s"} left`;
  const plan = g.phase !== "during" ? "" : m.hit ? `${mgUsd(m.sold - m.goal)} past your ${name} goal`
    : m.needed_per_day == null ? `${mgUsd(m.goal - m.sold)} short of the ${name} goal`
      : m.pace === "On pace" ? `${mgUsd(m.needed_per_day)} a day finishes it`
        : `${mgUsd(-m.ahead)} behind the plan. ${mgUsd(m.needed_per_day)} a day gets you there.`;
  return mgEl("div", "mg-month", head,
    mgEl("div", "mg-two", mgEl("span", "", mgEl("b", "", `${mgUsd(m.sold)} sold`), ` of ${mgUsd(m.goal)}`), mgEl("span", "", left)),
    mgBar(m.goal ? m.sold / m.goal : 0, `${mgUsd(m.sold)} of the ${mgUsd(m.goal)} ${name} goal sold`),
    mgEl("div", "mg-soft", plan));
}

/* The year as a path: the dashed plan, and what has been sold so far. */
function mgYear(g) {
  const goal = g.ytd.goal, y = g.ytd, W = 1000, H = 400;
  const plan = [0], sold = [0];
  g.months.forEach((m) => plan.push(plan[plan.length - 1] + m.goal));
  const now = new Date(g.today.date + "T12:00:00"), inMonth = new Date(g.year, g.month.n, 0).getDate();
  const here = g.phase === "before" ? 0 : g.phase === "after" ? 12 : g.month.n - 1 + now.getDate() / inMonth;
  const xs = [0];
  if (g.phase !== "before") {
    g.months.forEach((m) => { if (m.sold != null) { sold.push(sold[sold.length - 1] + m.sold); xs.push(Math.min(m.n, here)); } });
  }
  const top = Math.max(goal, sold[sold.length - 1]) * 1.02 || 1;
  const X = (x) => (x / 12) * W, Y = (v) => H - (v / top) * H;
  const pts = (a, b) => a.map((x, i) => `${X(x).toFixed(1)},${Y(b[i]).toFixed(1)}`).join(" ");
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("preserveAspectRatio", "none"); svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${mgUsd(y.sold)} sold so far of ${mgUsd(goal)}, ${mgUsd(Math.abs(y.ahead))} ${y.ahead < 0 ? "behind" : "ahead of"} the plan`);
  const add = (tag, cls, p) => { const n = document.createElementNS(ns, tag); n.setAttribute("class", cls); n.setAttribute("points", p); svg.append(n); };
  if (xs.length > 1) add("polygon", "mg-area", `0,${H} ${pts(xs, sold)} ${X(here).toFixed(1)},${H}`);
  add("polyline", "mg-plan", pts(plan.map((_, i) => i), plan));
  if (xs.length > 1) add("polyline", "mg-sold", pts(xs, sold));
  const path = mgEl("div", "mg-path", svg), left = (here / 12) * 100, up = (Y(sold[sold.length - 1]) / H) * 100;
  const dot = mgEl("div", "mg-dot"); dot.style.left = left + "%"; dot.style.top = up + "%";
  const lab = mgEl("div", "mg-here", mgEl("b", "", g.phase === "before" ? "You start here" : g.phase === "after" ? "You finished here" : "You are here"),
    g.phase === "before" ? null : mgEl("span", "", mgUsd(y.sold)));
  if (left > 55) lab.style.right = `calc(${100 - left}% + 14px)`; else lab.style.left = `calc(${left}% + 16px)`;
  if (up > 78) lab.style.bottom = `calc(${100 - up}% + 10px)`; else lab.style.top = `calc(${up}% + 10px)`;
  const end = mgEl("div", "mg-end", mgUsd(goal) + " goal");
  path.append(dot, lab, end);
  const axis = mgEl("div", "mg-axis", ...MG_MONTHS.map((m) => mgEl("span", "", m.slice(0, 3))));
  const say = g.phase === "before" ? null : y.hit ? mgEl("span", "mg-pill on", "Goal hit")
    : mgPill(y.pace, y.ahead >= 0 ? `${mgUsd(y.ahead)} ahead` : null);
  const text = y.hit ? `${mgUsd(y.sold)} sold, ${mgUsd(y.sold - goal)} past your ${mgUsd(goal)} goal`
    : g.phase === "during" && y.ahead < 0
      ? `${mgUsd(y.sold)} sold of ${mgUsd(goal)}. You're ${mgUsd(-y.ahead)} behind the plan, with ${12 - g.month.n + 1} month${g.month.n === 12 ? "" : "s"} to close it.`
      : `${mgUsd(y.sold)} sold of ${mgUsd(goal)}`;
  const share = mgBar(goal ? y.sold / goal : 0, `${Math.round((100 * y.sold) / (goal || 1))}% of the year goal sold`);
  return mgEl("section", "mg-card", mgEl("div", "mg-head", mgEl("h3", "", "Your year"), say),
    mgEl("div", "mg-soft mg-gap", text), share, path, axis,
    mgEl("p", "mg-fine", "The dashed line is the plan. It climbs faster in summer, because that's when the leads come in."));
}

function mgMonths(g) {
  const top = Math.max(1, ...g.months.map((m) => Math.max(m.goal, m.sold || 0))), k = (v) => Math.round(v / 1000).toLocaleString("en-US");
  const bars = mgEl("div", "mg-months");
  for (const m of g.months) {
    const goal = mgEl("div", "mg-goal"), sold = mgEl("div", "mg-got"), name = MG_MONTHS[m.n - 1];
    goal.style.height = (100 * m.goal) / top + "%"; sold.style.height = (100 * (m.sold || 0)) / top + "%";
    const col = mgEl("div", "mg-mo" + (g.phase === "during" && m.n === g.month.n ? " now" : ""), mgEl("div", "mg-stack", goal, sold),
      mgEl("span", "", name.slice(0, 3)), mgEl("span", "mg-k", k(m.goal)));
    col.title = `${name}: goal ${mgUsd(m.goal)}` + (m.sold == null ? "" : `, sold ${mgUsd(m.sold)}`);
    col.setAttribute("role", "img"); col.setAttribute("aria-label", col.title);
    bars.append(col);
  }
  return mgEl("div", "", bars, mgEl("div", "mg-key", mgEl("span", "", mgEl("i", "s"), "Sold"),
    mgEl("span", "", mgEl("i", "g"), "Goal, in thousands")));
}

/* one line for managers: what the goal is worth to the agent, and why */
function gsIncome(e) {
  if (!e) return "";
  const c = (v) => "$" + Math.round(100 * v);
  return `Estimated income at this goal: ${mgUsd(e.amount)}` + (e.hourly ? ` (${mgUsd(e.commission)} commission and ${mgUsd(e.hourly)} hourly). ` : " in commission. ") +
    (e.flat ? "Outbound pays a flat 3% with no deductions." :
      `Of every $100 sold, about ${c(e.full)} is kept in full, ${c(e.half)} at half after a paid cancel fee, and ${c(e.lost)} is lost to early cancels.`);
}

/* ---------- Settings -> Goals ---------- */
const GS = { year: 0, data: null, open: null, seq: 0 };

async function gsPost(path, body) {
  try {
    const r = await fetch("/api/goals/" + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const d = await r.json();
    return r.ok ? d : { error: d.error || "That didn't save. Try again." };
  } catch (e) { return { error: "Couldn't reach the server. Try again." }; }
}

async function loadGoalSettings(year) {
  const r = await fetch("/api/goals" + (year ? `?year=${year}` : ""));
  if (!r.ok) { $("#gs-table").replaceChildren(noData("Goals couldn't be loaded. You may need the Goals permission.")); return; }
  GS.data = await r.json(); GS.year = GS.data.year;
  const years = GS.data.years;
  $("#gs-years").replaceChildren(...(years.length < 2 ? [] : years).map((y) => {
    const b = mgEl("button", "year-btn" + (y === GS.year ? " active" : ""), String(y));
    b.addEventListener("click", () => { GS.open = null; $("#gs-edit").replaceChildren(); loadGoalSettings(y); });
    return b;
  }));
  noteInto("#gs-sum", "Each agent starts with a suggested goal: what they sold per working day over the last two years, plus a 10% to 25% stretch. " +
    "It never changes on its own. Click an agent to see the months, change anything and confirm it. Sales are the same as IS #'s on \"Sold\". " +
    "Agents see a goal only when it is confirmed and switched on.", true);
  renderGoalTable();
}

function renderGoalTable() {
  const d = GS.data, box = $("#gs-table"), sum = $("#gs-sum");
  if (!d.rows.length) {
    sum.textContent = "";
    box.replaceChildren(noData(`No ${d.year} goals yet.`));
    return;
  }
  const gap = d.projection ? d.total - d.projection : null;
  sum.textContent = `Goals add up to ${mgUsd(d.total)}.` + (gap == null ? "" : ` The company projection is ${mgUsd(d.projection)}, ` +
    (gap < 0 ? `so they fall ${mgUsd(-gap)} short of it.` : `so they cover it with ${mgUsd(gap)} to spare.`));
  const month = MG_MONTHS[d.month - 1];
  const heads = ["Agent", `Sold in ${d.year - 1}`, `${d.year} goal`, "Status", `Sold in ${d.year}`, "Pace", `Needed per day, ${month}`, "Agent sees it"];
  const table = mgEl("table", "gs-table"), tr = mgEl("tr", "");
  heads.forEach((h, i) => { const th = mgEl("th", [1, 2, 4, 6].includes(i) ? "num" : "", h); th.scope = "col"; tr.append(th); });
  const body = mgEl("tbody", "");
  for (const r of d.rows) {
    const row = mgEl("tr", r.agent === GS.open ? "sel" : ""), cell = (cls, ...k) => row.append(mgEl("td", cls, ...k));
    const name = mgEl("button", "gs-name", r.agent); name.type = "button";
    name.addEventListener("click", () => openGoal(r.agent));
    cell("", name, r.confidence === "Provisional" ? mgEl("span", "gs-tag", "New agent") : null);
    cell("num", r.last_year ? mgUsd(r.last_year) : "None");
    cell("num", mgEl("b", "", mgUsd(r.active)));
    cell("", r.status === "Confirmed" ? mgEl("span", "mg-pill plain", "Confirmed") : r.edited ? "Edited, not confirmed" : "Needs review");
    cell("num", mgUsd(r.sold));
    cell("", d.phase === "before" ? "Not started" : mgPill(r.pace));
    cell("num", r.month_hit ? "Goal hit" : r.needed_per_day == null ? "No days left" : mgUsd(r.needed_per_day));
    if (r.visible == null) cell("", mgEl("span", "mg-soft", "No login"));
    else {
      const on = mgEl("input", ""); on.type = "checkbox"; on.checked = r.visible; on.setAttribute("aria-label", `${r.agent} can open My Goals`);
      on.addEventListener("change", async () => {
        on.disabled = true;
        const res = await gsPost("visible", { agent: r.agent, on: on.checked });
        on.disabled = false;
        if (res.error) { on.checked = !on.checked; toast(res.error, "err", 6000); return; }
        r.visible = on.checked;
        toast(on.checked ? (r.status === "Confirmed" ? `${r.agent} can see My Goals now.` : `Switched on. ${r.agent} sees the goal once you confirm it.`)
          : `My Goals is off for ${r.agent}.`, "ok", 5000);
      });
      cell("", mgEl("label", "gs-switch", on, mgEl("span", "")));
    }
    body.append(row);
  }
  const thead = mgEl("thead", "", tr);
  table.append(thead, body);
  box.replaceChildren(mgEl("div", "table-wrap gs-wrap", table));
  if (d.missing.length) box.append(mgEl("div", "mg-soft gs-missing", "No goal yet: ", ...d.missing.map((a) => {
    const b = mgEl("button", "nav-btn", `Set ${a}'s goal`); b.type = "button";
    b.addEventListener("click", () => renderFirstGoal(a));
    return b;
  })));
}

/* someone with no goal yet (a new hire): the year amount first, then the usual form */
function renderFirstGoal(agent) {
  const i = mgEl("input", ""); i.inputMode = "numeric"; i.autocomplete = "off"; i.placeholder = "$500,000";
  const msg = mgEl("div", "gs-msg bad"), go = mgEl("button", "nav-btn primary", "Set goal"); msg.setAttribute("role", "status");
  const form = mgEl("form", "mg-card gs-form", mgEl("h3", "", agent),
    mgEl("p", "mg-soft", "Type the year goal. It is split by month for you, and you can change the months next."),
    mgEl("div", "gs-fields", mgEl("label", "gs-field", mgEl("span", "", `${GS.year} goal`), i)), msg, mgEl("div", "gs-actions", go));
  form.addEventListener("submit", async (e) => {
    e.preventDefault(); go.disabled = true;
    const r = await gsPost("add", { agent, year: GS.year, active: i.value });
    go.disabled = false;
    if (r.error) { msg.textContent = r.error; return; }
    GS.open = agent;
    await loadGoalSettings(GS.year);
    renderGoalForm(r);
  });
  GS.open = null; renderGoalTable();
  $("#gs-edit").replaceChildren(form); i.focus();
}

async function openGoal(agent) {
  const r = await fetch(`/api/goals/agent?agent=${encodeURIComponent(agent)}&year=${GS.year}`), d = await r.json();
  if (!r.ok) { toast(d.error || "Couldn't open that goal.", "err", 5000); return; }
  GS.open = agent;
  renderGoalTable();
  renderGoalForm(d);
  $("#gs-edit").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderGoalForm(d) {
  const hand = {}, days = {};
  d.months.forEach((m) => { if (m.by_hand) hand[m.n] = String(m.goal); if (m.days_by_hand) days[m.n] = String(m.days); });
  const first = d.agent.split(" ")[0], msg = mgEl("div", "gs-msg"); msg.setAttribute("role", "status");
  const input = (value, label) => { const i = mgEl("input", ""); i.value = value; i.setAttribute("aria-label", label); i.autocomplete = "off"; return i; };
  const field = (label, i) => mgEl("label", "gs-field", mgEl("span", "", label), i);
  const annual = input(mgUsd(d.active), "Year goal"), note = input(d.note || "", "Note");
  annual.inputMode = "numeric"; note.maxLength = 500; note.placeholder = "Only managers see this";
  const goalIn = {}, dayIn = {}, tags = {}, usual = {}, total = mgEl("b", ""), income = mgEl("p", "mg-soft", gsIncome(d.earnings));
  const body = () => ({ agent: d.agent, year: d.year, version: d.version, active: annual.value, note: note.value, manual_months: hand, manual_days: days });
  const paint = () => {
    for (let m = 1; m <= 12; m++) {
      goalIn[m].classList.toggle("hand", m in hand); dayIn[m].classList.toggle("hand", m in days);
      tags[m].style.visibility = m in hand || m in days ? "visible" : "hidden";
    }
    total.textContent = String(Object.values(dayIn).reduce((t, i) => t + (Number(i.value) || 0), 0));
  };
  const say = (text, bad) => { msg.textContent = text; msg.classList.toggle("bad", !!bad); };
  let timer = null;
  const preview = () => {
    clearTimeout(timer); paint();
    const seq = ++GS.seq;
    timer = setTimeout(async () => {
      const r = await gsPost("preview", body());
      if (seq !== GS.seq) return;                 // a newer change is already on its way
      if (r.error) { say(r.error, true); return; }
      for (let m = 1; m <= 12; m++) if (!(m in hand) && goalIn[m] !== document.activeElement) goalIn[m].value = mgUsd(r.months[m]);
      income.textContent = gsIncome(r.earnings);
      const n = Object.keys(hand).length;
      say((n ? `You set ${Object.keys(hand).map((m) => MG_MONTHS[m - 1]).join(", ")}. ` + (n < 12 ? "The other months adjusted, and all" : "All") : "All") +
        ` 12 months add up to the year goal. Not saved yet.`);
    }, 350);
  };
  const months = mgEl("div", "gs-months");
  for (const m of d.months) {
    const name = MG_MONTHS[m.n - 1];
    goalIn[m.n] = input(mgUsd(m.goal), `${name} goal`); goalIn[m.n].inputMode = "numeric"; usual[m.n] = m.usual_days;
    dayIn[m.n] = input(String(m.days), `${name} working days`); dayIn[m.n].inputMode = "numeric"; dayIn[m.n].className = "gs-days";
    // a month (or its days) someone types in is theirs; cleared, it goes back to automatic
    goalIn[m.n].addEventListener("input", () => { if (goalIn[m.n].value.trim()) hand[m.n] = goalIn[m.n].value; else delete hand[m.n]; preview(); });
    goalIn[m.n].addEventListener("blur", () => { if (!goalIn[m.n].value.trim()) preview(); });      // left empty: fill it back in
    dayIn[m.n].addEventListener("input", () => { if (dayIn[m.n].value.trim()) days[m.n] = dayIn[m.n].value; else delete days[m.n]; preview(); });
    dayIn[m.n].addEventListener("blur", () => { if (!dayIn[m.n].value.trim()) { dayIn[m.n].value = String(usual[m.n]); paint(); } });
    tags[m.n] = mgEl("button", "gs-auto", "Set by you. Undo"); tags[m.n].type = "button";
    tags[m.n].setAttribute("aria-label", `Undo your ${name} changes`);
    tags[m.n].addEventListener("click", () => { delete hand[m.n]; delete days[m.n]; dayIn[m.n].value = String(usual[m.n]); preview(); });
    months.append(mgEl("div", "gs-month", mgEl("span", "gs-mname", name), goalIn[m.n],
      mgEl("label", "gs-dayrow", dayIn[m.n], mgEl("span", "", "working days")), tags[m.n]));
  }
  annual.addEventListener("input", preview);
  const act = (label, cls, fn) => { const b = mgEl("button", cls, label); b.type = "button"; b.addEventListener("click", fn); return b; };
  const buttons = mgEl("div", "gs-actions");
  const send = async (path, extra, done) => {
    clearTimeout(timer); GS.seq++;
    buttons.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    const r = await gsPost(path, { ...body(), ...extra });
    buttons.querySelectorAll("button").forEach((b) => { b.disabled = false; });
    if (r.error) { say(r.error, true); return; }
    toast(done, "ok", 4000);
    await loadGoalSettings(GS.year);
    renderGoalForm(r);
  };
  const isOn = d.status === "Confirmed";
  buttons.append(act(isOn ? "Save changes" : "Confirm goal", "nav-btn primary", () => send("save", { confirm: true }, isOn ? "Saved." : `${first}'s goal is confirmed.`)));
  if (!isOn) buttons.append(act("Save without confirming", "nav-btn", () => send("save", { confirm: false }, "Saved, not confirmed.")));
  buttons.append(act("Reset to suggested", "nav-btn", () => {
    if (confirm(`Reset ${d.agent} to the suggested ${mgUsd(d.recommended)}?\n\nYour year goal, months and working days for them are cleared, and ` +
      "the goal goes back to not confirmed, so they stop seeing it until you confirm it again.")) send("reset", {}, `${first} is back to the suggested goal.`);
  }));
  const open = mgEl("a", "", `Open ${first}'s My Goals page`); open.href = "/my/goals?as=" + encodeURIComponent(d.agent); open.target = "_blank"; open.rel = "noopener";
  const did = { recommended: "Suggested goal loaded", added: "Goal set", edited: "Edited", confirmed: "Confirmed", reset: "Reset to suggested" };
  const log = mgEl("details", "gs-log", mgEl("summary", "", "Changes"), ...d.history.map((h) => mgEl("div", "", `${mgTime(h.at)}: ${did[h.action] || h.action} by ${h.who || "the dashboard"}. ` +
    (h.was != null && h.was !== h.active ? `${mgUsd(h.was)} to ${mgUsd(h.active)}` : mgUsd(h.active)))));
  $("#gs-edit").replaceChildren(mgEl("section", "mg-card gs-form", mgEl("div", "mg-head", mgEl("h3", "", d.agent), open),
    mgEl("p", "mg-soft", `Suggested ${mgUsd(d.recommended)}. ${d.reason || ""}`),
    mgEl("div", "gs-fields", field("Year goal", annual), field("Note (optional)", note)),
    months, mgEl("div", "mg-soft", total, " working days this year. Change a month's days for planned leave and its goal moves to the other months."),
    income, msg, buttons, log));
  paint();
}
