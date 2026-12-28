/* Brooks IS Dashboard - form-leads.js
   Form leads by Twine stage: the breakdown under Team Metrics -> Form
   Conversion, and Marketing -> Form Leads (the same numbers per source).

   One of the page's script files (see index.html for the load order). They
   share one global scope: a function or constant defined in any file can be
   used from any other. */
"use strict";

const FS_TIPS = {
  far: "Counts every lead that ever reached the step, even if it moved on. Contacted = Responsive, Quoted or Won in Twine. Quoted = Quoted or Won. Sold = a real subscription in PestRoutes.",
  now: "Each net lead once, by its latest stage in Twine. These add up to net leads. No stage yet = the lead is in Twine but nobody has set a stage. Stage not updated does not mean nobody called: most New Leads have calls on them.",
  source: "Net form leads (deduped, existing customers left out), each counted under one source. Google LSA includes phone leads, which rarely get a Twine stage, so its stage numbers read low.",
};

const fsEl = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

const fsPct = (n, of) => (of ? (100 * n / of).toFixed(1) + "%" : "–");

const fsFrom = (d) => (d.clipped ? "Leads since Dec 18, 2026, when Twine started" : "");

function formTiles(cols, f) {
  const box = fsEl("div", "fs-tiles");
  for (const [key, label, tip] of cols) {
    const t = fsEl("div", "fs-tile");
    t.title = tip;
    const v = f[key] ?? 0;
    t.append(fsEl("div", "fs-tile-label", label),
      fsEl("div", "fs-tile-val" + (key === "conv_pct" ? " good" : ""), key === "conv_pct" ? v.toFixed(1) + "%" : v.toLocaleString()));
    box.append(t);
  }
  return box;
}

function fsBar(n, max, cls) {
  const track = fsEl("div", "fs-track " + (cls || ""));
  const fill = fsEl("div", "fs-fill");
  fill.style.width = (max ? 100 * n / max : 0) + "%";
  track.append(fill);
  return track;
}

/* how far leads got: ever reached each step */
function formFunnel(t, title) {
  const card = fsEl("div", "fs-card fs-funnel");
  const h = fsEl("h3", "", title);
  h.append(infoIcon(FS_TIPS.far));
  card.append(h);
  [["Net leads", t.net, "s0"], ["Contacted", t.contacted, "s1"], ["Quoted", t.quoted, "s2"],
    ["Won in Twine", t.won, "s3"], ["Sold in PestRoutes", t.sold, "sold"]].forEach(([label, n, cls]) => {
    const step = fsEl("div", "fs-step");
    step.title = `${label}: ${n.toLocaleString()} of ${t.net.toLocaleString()} net leads`;
    const row = fsEl("div", "fs-step-row");
    const num = fsEl("span");
    num.append(fsEl("b", "", n.toLocaleString()), fsEl("span", "fs-p", fsPct(n, t.net)));
    row.append(fsEl("span", "fs-step-name", label), num);
    step.append(row, fsBar(n, t.net, cls));
    card.append(step);
  });
  return card;
}

/* where leads stand now: every current stage, grouped */
function formDispositions(d) {
  const t = d.total;
  const card = fsEl("div", "fs-card fs-now");
  const h = fsEl("h3", "", "Where leads stand now");
  h.append(infoIcon(FS_TIPS.now));
  card.append(h);
  const max = Math.max(1, ...Object.values(t.stages));
  for (const g of d.groups) {
    const n = g.stages.reduce((a, s) => a + (t.stages[s] || 0), 0);
    const head = fsEl("div", "fs-row fs-group");
    head.append(fsEl("span", "", g.label), fsEl("span"), fsEl("span", "fs-n", n.toLocaleString()), fsEl("span", "fs-p", fsPct(n, t.net)));
    card.append(head);
    for (const s of g.stages) {
      const c = t.stages[s] || 0;
      const row = fsEl("div", "fs-row");
      row.append(fsEl("span", "", s), fsBar(c, max), fsEl("span", "fs-n", c.toLocaleString()), fsEl("span", "fs-p", fsPct(c, t.net)));
      card.append(row);
    }
  }
  return card;
}

async function fsFetch(url, a, b) {
  try { return await (await fetch(`${url}?start_day=${a}&end_day=${b}`)).json(); }
  catch (e) { return { error: "Couldn't reach the server." }; }
}

let fsToken = 0;

async function loadFormStages(a, b) {
  const token = ++fsToken, box = $("#fl-stages");
  box.replaceChildren();
  const d = await fsFetch("/api/formstages", a, b);
  if (token !== fsToken) return;
  if (!d || d.error) { box.replaceChildren(noData((d && d.error) || "No data.")); return; }
  if (!d.total.net) { box.replaceChildren(noData("No form leads since Twine started (Dec 18, 2026) in these dates.")); return; }
  const cards = fsEl("div", "fs-cards");
  cards.append(formFunnel(d.total, "How far leads got"), formDispositions(d));
  box.replaceChildren(fsEl("div", "fs-range sub", fsFrom(d)), cards);
}

/* ---------- Marketing -> Form Leads ---------- */
const MFS = { data: null, view: "rates", pick: null, token: 0 };

async function loadFormLeads(a, b) {
  const token = ++MFS.token;
  $("#mfs-table").replaceChildren(noData("Loading…"));
  $("#mfs-funnel").replaceChildren();
  $("#mfs-range").textContent = "";
  const d = await fsFetch("/api/marketing/formleads", a, b);
  if (token !== MFS.token) return;
  if (!d || d.error) { $("#mfs-table").replaceChildren(noData((d && d.error) || "No data.")); return; }
  MFS.data = d;
  if (!d.sources.some((r) => r.source === MFS.pick)) MFS.pick = null;
  renderFormLeads();
}

function mfsViewToggle() {
  $("#mfs-view").replaceChildren(...[["rates", "Rates"], ["counts", "Stage counts"], ["share", "Stage %"]].map(([k, label]) => {
    const b = fsEl("button", MFS.view === k ? "on" : "", label);
    b.type = "button";
    b.addEventListener("click", () => { MFS.view = k; renderFormLeads(); });
    return b;
  }));
}

function renderFormLeads() {
  const d = MFS.data;
  mfsViewToggle();
  if (!d.total.net) { $("#mfs-table").replaceChildren(noData("No form leads since Twine started (Dec 18, 2026) in these dates.")); return; }
  $("#mfs-range").textContent = fsFrom(d);
  const stages = d.groups.flatMap((g) => g.stages);
  const share = (n, r) => (r.net ? 100 * n / r.net : 0);
  const at = (r, s) => r.stages[s] || 0;
  const rates = MFS.view === "rates";
  const row = (r, name) => {
    const o = { source: name, net: r.net, __total: name === "All sources" };
    if (rates) {
      Object.assign(o, { contacted: share(r.contacted, r), quoted: share(r.quoted, r), won: share(r.won, r), sold: share(r.sold, r),
        nonresp: share(at(r, "Non-responsive"), r), unq: share(at(r, "Unqualified"), r),
        wait: share(at(r, "No stage yet") + at(r, "New Lead"), r), miss: share(at(r, "Not in Twine"), r) });
    } else {
      stages.forEach((s, i) => { o["s" + i] = MFS.view === "share" ? share(at(r, s), r) : at(r, s); });
    }
    return o;
  };
  const cols = [["source", "Source", "click a source for its funnel"], ["net", "Net leads", "deduped, existing customers left out"]];
  if (rates) {
    cols.push(["contacted", "Contacted", "ever Responsive, Quoted or Won"], ["quoted", "Quoted", "ever Quoted or Won"],
      ["won", "Won", "marked Won in Twine"], ["sold", "Conv%", "sold in PestRoutes ÷ net leads"],
      ["nonresp", "Non-responsive", "Non-responsive right now"], ["unq", "Unqualified", "Unqualified right now"],
      ["wait", "Stage not updated", "still New Lead, or no stage set. Many of these have been called or texted"], ["miss", "Not in Twine", "no Twine contact with this phone or email"]);
  } else {
    const short = { "No stage yet": "No stage", "Non-responsive": "Non-resp.", "Do Not Contact": "DNC", "Spam / Wrong Number": "Spam", Unqualified: "Unqual." };
    stages.forEach((s, i) => cols.push(["s" + i, short[s] || s, s]));
  }
  const pctFmt = (v) => v.toFixed(1) + "%", fmt = {};
  if (MFS.view !== "counts") cols.slice(2).forEach(([k]) => { fmt[k] = pctFmt; });
  $("#mfs-table").replaceChildren(simpleTable(cols, [...d.sources.map((r) => row(r, r.source)), row(d.total, "All sources")], {
    fmt, sortable: true, defaultSort: "net", pin: (r) => r.__total,
    hl: new Set(rates ? ["contacted", "sold"] : []),
    onName: (r) => { MFS.pick = r.__total || r.source === MFS.pick ? null : r.source; renderFormFunnel(); },
  }));
  noteInto("#mfs-table", FS_TIPS.source, true);
  renderFormFunnel();
}

function renderFormFunnel() {
  const d = MFS.data, r = d.sources.find((x) => x.source === MFS.pick);
  $("#mfs-funnel").replaceChildren(formFunnel(r || d.total, r ? `How far ${r.source} leads got` : "How far all leads got"));
}
