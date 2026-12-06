"use strict";
(() => {
  const TOKEN = document.querySelector('meta[name="comping-token"]').content;
  const main = document.getElementById("main");
  const list = document.getElementById("deal-list");
  const foot = document.getElementById("rail-foot");
  const S = { deals: [], selected: null, deal: null, open: new Set(), formError: null, env: {},
    rate: null };   // rate: {cid, condition, note, replace, error, existing, busy} while a sale is being rated

  const CONDITIONS = [
    ["", "Let the tool decide"],
    ["C1", "New construction"], ["C2", "Fully remodeled"], ["C3", "Updated, move-in ready"],
    ["C4", "Dated but livable"], ["C5", "Needs major work"], ["C6", "Not livable"],
  ];
  const COND_NAME = Object.fromEntries(CONDITIONS);
  const LINE_NAME = {
    time: "Market trend", gla: "Size", gla_sf: "Size", bath_full: "Full bath", bath_half: "Half bath",
    garage_stall: "Garage stall", bsmt_finish: "Finished basement", condition: "Condition",
    concessions: "Seller concessions", conditions_of_sale: "Conditions of sale",
    expenditures: "Repairs after sale", attachment: "Attached home", bsmt_finished_sf: "Finished basement", garage_stalls: "Garage stalls", baths_full: "Full baths", baths_half: "Half baths", beds: "Bedrooms", year_built: "Year built", lot: "Lot", age: "Age",
  };
  const STATUS = { complete: "Valued", needs_human: "Needs you", needs_review: "Review", running: "Running", failed: "Stopped" };

  // ---------- helpers
  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k === "value") e.value = v;
      else if (k === "checked") e.checked = !!v;
      else e.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid.nodeType ? kid : String(kid));
    return e;
  }
  // a pipeline message in plain words, the original wording one click away
  function say(p, raw) {
    if (!p) return raw || "";
    return [p.text, p.detail && p.detail !== p.text
      ? h("details", { class: "orig" }, h("summary", {}, "details"), h("span", {}, p.detail)) : null];
  }
  const plainList = (deal, key) => {
    const out = deal.run || {}, P = (deal.plain || {})[key];
    return (out[key] || []).map((t, i) => (P && P[i] && P[i].detail === t ? P[i] : { text: t, detail: null }));
  };
  const NS = "http://www.w3.org/2000/svg";
  function s(tag, attrs, ...kids) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v != null) e.setAttribute(k, v);
    for (const kid of kids.flat()) if (kid != null) e.append(kid.nodeType ? kid : String(kid));
    return e;
  }
  const usd = (x) => (x == null || isNaN(x) ? "–" : "$" + Math.round(x).toLocaleString("en-US"));
  const signed = (x) => (x == null ? "–" : (x >= 0 ? "+" : "−") + "$" + Math.abs(Math.round(x)).toLocaleString("en-US"));
  const kusd = (x) => "$" + (x >= 1e6 ? (x / 1e6).toFixed(2) + "m" : Math.round(x / 1000) + "k");
  const pct = (x, d = 1) => (x == null ? "–" : (x * 100).toFixed(d) + "%");
  const num = (x) => (x == null ? "–" : Number(x).toLocaleString("en-US"));
  const street = (a) => String(a || "").split(",")[0];
  const town = (a) => String(a || "").split(",").slice(1).join(",").trim();
  const lineName = (k) => LINE_NAME[k] || String(k || "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  function when(iso) {
    if (!iso) return "–";
    const d = new Date(String(iso).length <= 10 ? iso + "T12:00:00" : iso);
    return isNaN(d) ? String(iso) : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  }
  async function api(path, body) {
    const r = await fetch(path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json", "X-Comping-Token": TOKEN },
      body: JSON.stringify(body),
    });
    const j = await r.json().catch(() => ({ error: "The tool did not answer." }));
    if (!r.ok) throw new Error(j.error || "Something went wrong.");
    return j;
  }

  // ---------- left rail
  function renderRail() {
    list.replaceChildren(...(S.deals.length ? S.deals.map((d) => {
      const r = d.run, busy = d.job === "running";
      const state = busy ? "Working" : r ? (STATUS[r.status] || r.status) : "Not run";
      return h("button", { class: "deal", type: "button", "aria-current": S.selected === d.slug ? "true" : null,
        onclick: () => select(d.slug) },
        h("span", { class: "street" }, street(d.address)),
        h("span", { class: "worth" }, r && r.point ? kusd(r.point) : ""),
        h("span", { class: "town" }, town(d.address) || (d.premise === "arv" ? "After repair" : "As is")),
        h("span", { class: "state" + (busy ? " busy" : "") }, state));
    }) : [h("p", { class: "empty-list" }, "No houses yet.")]));
    foot.textContent = S.env.photo_rating === false
      ? "Photo rating is off: no Anthropic key is set on this computer."
      : "Runs on this computer only.";
  }

  // ---------- price rail (the comps sliding from sold price to adjusted value)
  function pricePlot(block) {
    const comps = block.comps || [];
    const xs = [block.low, block.high, block.point];
    comps.forEach((c) => xs.push(c.sale_price, c.adjusted));
    let lo = Math.min(...xs), hi = Math.max(...xs);
    const pad = Math.max((hi - lo) * 0.08, hi * 0.01);
    lo -= pad; hi += pad;
    const W = 560, L = 128, R = 14, top = 26, row = 34, H = top + comps.length * row + 14;
    const x = (v) => L + ((v - lo) / (hi - lo)) * (W - L - R);
    const step = [1e3, 2e3, 5e3, 1e4, 2e4, 2.5e4, 5e4, 1e5, 2e5, 5e5].find((t) => (hi - lo) / t <= 6) || 1e6;
    const g = s("svg", { class: "railplot", viewBox: `0 0 ${W} ${H}`, role: "img",
      "aria-label": `Each comp's sold price and adjusted value against the range ${usd(block.low)} to ${usd(block.high)}` });
    for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) {
      g.append(s("line", { class: "grid", x1: x(t), x2: x(t), y1: top - 6, y2: H - 6 }),
        s("text", { x: x(t), y: 12, "text-anchor": "middle" }, kusd(t)));
    }
    g.append(s("rect", { class: "band", x: x(block.low), y: top - 6, width: Math.max(x(block.high) - x(block.low), 1), height: H - top }),
      s("line", { class: "point", x1: x(block.point), x2: x(block.point), y1: top - 6, y2: H - 6 }));
    const wmax = Math.max(...comps.map((c) => c.weight || 0), 0.01);
    comps.forEach((c, i) => {
      const y = top + i * row + 10;
      g.append(
        s("text", { class: "name", x: 0, y: y + 4 }, street(c.address).slice(0, 22)),
        s("line", { class: "move", x1: x(c.sale_price), x2: x(c.adjusted), y1: y, y2: y, "stroke-width": 1.5 + 4.5 * ((c.weight || 0) / wmax) }),
        s("circle", { class: "sold", cx: x(c.sale_price), cy: y, r: 4.5 }),
        s("circle", { class: "adj", cx: x(c.adjusted), cy: y, r: 5 }));
    });
    return h("div", {}, g, h("div", { class: "plot-key" },
      h("span", {}, h("i", { class: "k-sold" }), "Sold price"),
      h("span", {}, h("i", { class: "k-adj" }), "Adjusted to this house (thicker line, more weight)"),
      h("span", {}, h("i", { class: "k-band" }), "Value range")));
  }

  // ---------- verdict
  function mainBlock(out) {
    if (!out) return null;
    const a = out.arv, m = out.market_as_is;
    return out.premise === "arv" ? (a ? ["After-repair value", a, m && ["As is", m]] : m ? ["As-is value", m, null] : null)
      : (m ? ["As-is value", m, a && ["After repair", a]] : a ? ["After-repair value", a, null] : null);
  }
  function verdict(deal) {
    const out = deal.run, mb = mainBlock(out);
    if (!mb) {
      const why = out ? plainList(deal, "escalation_reasons") : [];
      return h("section", { class: "verdict" }, h("div", {},
        h("p", { class: "kind" }, deal.premise === "arv" ? "After-repair value" : "As-is value"),
        h("p", { class: "figure none" }, out ? "No value yet" : "Not run yet"),
        h("p", { class: "span" }, out ? "The tool stopped instead of guessing." : "Check the facts on the right, then run it.")),
        why.length ? h("div", { class: "notice stop" }, h("h3", {}, "What it needs"), h("ul", {}, why.map((w) => h("li", {}, say(w))))) : null);
    }
    const [kind, b, other] = mb;
    return h("section", { class: "verdict" },
      h("div", {},
        h("p", { class: "kind" }, kind + (out.provisional ? ", provisional" : "")),
        h("p", { class: "figure" }, usd(b.point)),
        h("p", { class: "span" }, `${usd(b.low)} to ${usd(b.high)}`),
        h("p", { class: "grade" }, h("b", { class: "g-" + b.grade }, b.grade || "?"),
          `confidence, from ${b.n_comps} comp${b.n_comps === 1 ? "" : "s"}`),
        other ? h("p", { class: "also" }, `${other[0]}: `, h("strong", {}, usd(other[1].point)), ` (grade ${other[1].grade})`) : null,
        out.investor_mao ? h("p", { class: "also" }, "Most you can pay: ", h("strong", {}, usd(out.investor_mao.flip)),
          " to flip, ", h("strong", {}, usd(out.investor_mao.wholesale)), " to wholesale") : null),
      pricePlot(b));
  }

  // ---------- comps ledger
  function compsTable(block, plain) {
    const W = (plain && plain.weights) || {};
    const wmax = Math.max(...block.comps.map((c) => c.weight || 0), 0.01);
    const rows = [];
    block.comps.forEach((c) => {
      const open = S.open.has(c.comp_id);
      rows.push(h("tr", {},
        h("td", {}, h("button", { class: "opener", type: "button", "aria-expanded": String(open),
          onclick: () => { open ? S.open.delete(c.comp_id) : S.open.add(c.comp_id); renderMain(); } }, street(c.address)),
          h("span", { class: "minor" }, `${c.distance_mi != null ? c.distance_mi + " mi, " : ""}${COND_NAME[c.condition] || c.condition || "condition unknown"}`,
            c.rating_status && !/photo|human/.test(c.rating_status) ? h("span", { class: "tag" }, "no photos") : null)),
        h("td", { class: "hide-s date" }, when(c.contract_date), c.contract_date_estimated ? h("span", { class: "minor" }, "date estimated") : null),
        h("td", { class: "n" }, usd(c.sale_price)),
        h("td", { class: "n " + (c.net >= 0 ? "up" : "down") }, signed(c.net), h("span", { class: "minor" }, pct(c.gross_pct) + " gross")),
        h("td", { class: "n" }, h("strong", {}, usd(c.adjusted))),
        h("td", { class: "n hide-s" }, h("span", { class: "weightbar" }), pct(c.weight, 0))));
      rows[rows.length - 1].querySelector(".weightbar").style.width = (2.5 * (c.weight || 0) / wmax) + "rem";
      if (open) {
        rows.push(h("tr", { class: "detail" }, h("td", { colspan: "6" },
          h("div", { class: "lines" }, (c.lines || []).flatMap((l) => [
            h("span", {}, lineName(l.line)), h("span", { class: "amt " + (l.amount >= 0 ? "up" : "down") }, signed(l.amount)),
            h("span", { class: "why" }, l.note || "")])),
          (c.lines || []).length ? null : h("span", { class: "minor" }, "No adjustments."),
          h("p", { class: "minor" }, "Weight: ", say(W[c.comp_id], c.weight_reason)),
          rateBox(S.deal, c.comp_id))));
      }
    });
    return h("table", {}, h("thead", {}, h("tr", {},
      h("th", {}, "Comp"), h("th", { class: "hide-s" }, "Under contract"), h("th", { class: "n" }, "Sold for"),
      h("th", { class: "n" }, "Adjustments"), h("th", { class: "n" }, "Adjusted"), h("th", { class: "n hide-s" }, "Weight"))),
      h("tbody", {}, rows));
  }

  function rateValue(r) {
    const u = String(r.unit || "");
    if (u.startsWith("pct")) return Number(r.value).toFixed(2) + "% " + u.replace(/^pct_?/, "").replace(/_/g, " ").replace(/^per /, "a ");
    if (u.includes("usd") || u.includes("dollar")) return usd(r.value) + " " + u.replace(/usd_?/, "").replace(/_/g, " ").replace(/^per /, "a ");
    return `${Number(r.value).toLocaleString("en-US", { maximumFractionDigits: 3 })} ${u.replace(/_/g, " ")}`;
  }
  function ratesTable(rates) {
    const used = rates.filter((r) => r.used), rest = rates.filter((r) => !r.used);
    const row = (r) => h("tr", {},
      h("td", { class: "who" }, lineName(r.line), r.is_fallback ? h("span", { class: "tag" }, "fallback") : null),
      h("td", { class: "n nowrap" }, r.value == null ? "–" : rateValue(r)),
      h("td", {}, h("span", { class: "minor" }, r.basis || r.method || "")));
    return h("div", {},
      used.length ? h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Feature"), h("th", { class: "n nowrap" }, "Worth here"), h("th", {}, "Measured from"))),
        h("tbody", {}, used.map(row))) : h("p", { class: "sub" }, "No rate was applied on this run."),
      rest.length ? h("details", { class: "fold" }, h("summary", {}, `${rest.length} measured but not applied`),
        h("table", {}, h("tbody", {}, rest.map(row)))) : null);
  }

  function leftOut(out, plain) {
    const C = (plain && plain.candidates) || {};
    const rows = (out.candidates || []).filter((c) => c.status !== "used");
    if (!rows.length) return null;
    return h("section", { class: "block" }, h("h2", {}, "Sales it looked at and left out"),
      h("table", {}, h("tbody", {}, rows.map((c) => h("tr", {},
        h("td", { class: "who" }, street(c.address) || c.comp_id, h("span", { class: "minor" }, c.status === "support_only" ? "Shown as context only" : "Rejected")),
        h("td", {}, h("span", { class: "minor" }, say(C[c.comp_id], c.reason)), rateBox(S.deal, c.comp_id)))))));
  }

  // ---------- rate a sale's condition (owner knowledge)
  const condLabel = (c) => COND_NAME[c] || c || "unknown";
  async function saveRating(deal, body) {
    S.rate.busy = true; S.rate.error = null; renderMain();
    const r = await fetch(`/api/deals/${deal.slug}/rate`, {
      method: "POST", headers: { "Content-Type": "application/json", "X-Comping-Token": TOKEN },
      body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({ error: "The tool did not answer." }));
    if (r.status === 409) { Object.assign(S.rate, { busy: false, existing: j.existing }); renderMain(); return; }
    if (!r.ok) { Object.assign(S.rate, { busy: false, error: j.error || "Something went wrong." }); renderMain(); return; }
    S.rate = null;
    await loadDeal(deal.slug);
  }
  function rateBox(deal, cid) {
    const info = (deal.ratings || {})[cid];
    if (!info) return null;
    const cur = info.rating, R = S.rate && S.rate.cid === cid ? S.rate : null;
    const busy = deal.job && deal.job.state === "running";
    const mine = cur && cur.kind === "owner";
    const status = cur ? h("span", { class: "rated " + cur.kind },
      cur.kind === "owner" ? `Your rating: ${condLabel(cur.condition)}` + (cur.rated_on ? `, ${when(cur.rated_on)}` : "")
        : cur.kind === "photos" ? `Rated from photos: ${condLabel(cur.condition)}` : `Reviewed: ${condLabel(cur.condition)}`,
      cur.note ? h("q", {}, cur.note) : null) : null;
    if (!R) {
      return h("div", { class: "ratebox" }, status,
        h("button", { type: "button", class: "linkish", disabled: busy || null,
          onclick: () => { S.rate = { cid, condition: (cur && cur.condition) || info.guess || "", note: (mine && cur.note) || "" }; renderMain(); } },
          cur ? "Change" : "Set condition"),
        mine ? h("button", { type: "button", class: "linkish", disabled: busy || null,
          onclick: () => { S.rate = { cid }; saveRating(deal, { comp_id: cid, condition: null }); } }, "Remove") : null);
    }
    const sel = h("select", { name: "rate-condition", "aria-label": "Condition when it sold",
      onchange: (e) => { R.condition = e.target.value; R.existing = null; } },
      CONDITIONS.slice(1).map(([v, t]) => h("option", { value: v, selected: v === R.condition || null }, t)));
    if (!R.condition) sel.selectedIndex = -1;
    const note = h("input", { type: "text", name: "rate-note", maxlength: "200", value: R.note || "",
      placeholder: "Optional: how you know (I was inside, saw the listing…)", autocomplete: "off",
      oninput: (e) => { R.note = e.target.value; } });
    const ev = [];
    if (info.guess) ev.push(h("p", {}, `The tool guessed ${condLabel(info.guess)} from the ${info.guess_source || "records"}`,
      info.evidence.length ? ": " : ".", info.evidence.length ? h("span", { class: "quotes" }, info.evidence.join(" · ")) : null));
    if (info.remarks) ev.push(h("details", { class: "fold small" }, h("summary", {}, "Listing text"), h("p", {}, info.remarks)));
    const over = R.existing || (cur && cur.kind !== "owner" && R.condition && R.condition !== cur.condition ? cur : null);
    return h("div", { class: "ratebox open" },
      h("p", { class: "ask" }, "What condition was it in when it sold?"),
      ev.length ? h("div", { class: "evidence" }, ev) : h("p", { class: "minor" }, "No listing text or assessor notes for this sale."),
      h("div", { class: "row" }, sel, note),
      over ? h("label", { class: "warn" }, h("input", { type: "checkbox", name: "rate-replace", checked: R.replace || null,
        onchange: (e) => { R.replace = e.target.checked; } }),
        ` It is already rated ${condLabel(over.condition)}` + (over.kind === "photos" ? " from its photos" : over.kind === "owner" ? " by you" : " by a reviewer")
        + `. Replace that with ${condLabel(R.condition)}?`) : null,
      R.error ? h("p", { class: "error" }, R.error) : null,
      h("div", { class: "row" },
        h("button", { type: "button", class: "primary small", disabled: R.busy || busy || null,
          onclick: () => {
            if (!R.condition) { R.error = "Pick a condition."; renderMain(); return; }
            if (over && !R.replace) { R.error = "Tick the box to replace the existing rating."; renderMain(); return; }
            saveRating(deal, { comp_id: cid, condition: R.condition, note: R.note, replace: !!R.replace });
          } }, R.busy ? "Saving…" : "Save and value again"),
        h("button", { type: "button", class: "linkish", onclick: () => { S.rate = null; renderMain(); } }, "Cancel")),
      h("p", { class: "minor" }, "Saved as your own knowledge with today's date. The house is valued again from saved sales; PropStream is not contacted."));
  }

  // ---------- facts form
  function field(label, name, value, opts = {}) {
    return h("label", { class: "field" }, h("span", {}, label),
      h("input", { type: "text", inputmode: opts.text ? null : "decimal", name, value: value ?? "", placeholder: opts.placeholder, autocomplete: "off" }),
      opts.hint ? h("small", {}, opts.hint) : null);
  }
  function select_(label, name, value, options, hint) {
    return h("label", { class: "field" }, h("span", {}, label),
      h("select", { name }, options.map(([v, t]) => h("option", { value: v, selected: (value || "") === v }, t))),
      hint ? h("small", {}, hint) : null);
  }
  function factsForm(deal) {
    const isNew = !deal, f = (deal && deal.facts) || { mao: {} }, rec = (deal && deal.subject.characteristics) || {};
    const src = (deal && deal.fact_sources) || {};
    const premise = (deal && deal.premise) || "as_is";
    const srcNote = (t) => (!t ? null : /^user/.test(t) ? "Your answer" + (t.match(/owner-stated (\d{4}-\d{2}-\d{2})/) ? ", given " + t.match(/owner-stated (\d{4}-\d{2}-\d{2})/)[1] : "")
      : "Records: " + String(t).replace(/_/g, " "));
    const fromRecord = (k, unit = "") => {
      if (f[k] != null && f[k] !== "") return { hint: src[k] && !/^user/.test(src[k]) ? srcNote(src[k]) : "Your number" };
      return rec[k] != null ? { placeholder: `${num(rec[k])}${unit} on record`, hint: srcNote(src[k]) } : { placeholder: "Not on record" };
    };
    const m = f.mao || {};
    const form = h("form", { class: "facts", novalidate: true, onsubmit: (e) => { e.preventDefault(); submit(form, deal); } },
      h("h2", {}, isNew ? "Value a new house" : "House facts"),
      h("p", { class: "lede" }, isNew ? "Type the address. Leave any fact blank and the tool looks it up; fill one in and your number wins."
        : "Blank means the tool uses public records. Your numbers always win."),
      isNew ? field("Address", "address", "", { text: true, placeholder: "437 Patricia St, Elkhorn, WI" }) : null,
      h("div", { class: "seg", role: "radiogroup", "aria-label": "Which value" },
        h("label", {}, h("input", { type: "radio", name: "premise", value: "as_is", checked: premise === "as_is" }), h("span", {}, "As it sits")),
        h("label", {}, h("input", { type: "radio", name: "premise", value: "arv", checked: premise === "arv" }), h("span", {}, "After repairs"))),
      select_("Condition today", "condition", f.condition, CONDITIONS),
      select_("Condition when the work is done", "target_condition", f.target_condition, CONDITIONS, "Needed for an after-repairs value"),
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "interior_seen", checked: f.interior_seen }), "I have been inside"),
      h("div", { class: "pair" },
        field("Sq ft above ground", "gla_sf", f.gla_sf, fromRecord("gla_sf")),
        field("Finished basement", "bsmt_finished_sf", f.bsmt_finished_sf, fromRecord("bsmt_finished_sf")),
        field("Bedrooms", "beds", f.beds, fromRecord("beds")),
        field("Year built", "year_built", f.year_built, { ...fromRecord("year_built"), placeholder: rec.year_built ? rec.year_built + " on record" : "Not on record" }),
        field("Full baths", "baths_full", f.baths_full, fromRecord("baths_full")),
        field("Half baths", "baths_half", f.baths_half, fromRecord("baths_half")),
        field("Garage stalls", "garage_stalls", f.garage_stalls, fromRecord("garage_stalls")),
        select_("Garage", "garage_type", f.garage_type, [["", rec.garage_type ? rec.garage_type.replace("_", " ") + " on record" : "From records"], ["attached", "Attached"], ["detached", "Detached"], ["built_in", "Built in"], ["none", "None"]])),
      select_("Kind of home", "attachment", f.attachment, [["", rec.attachment && rec.attachment !== "unknown" ? rec.attachment.replace(/_/g, " ") + " on record" : "From records"],
        ["detached", "Detached house"], ["zero_lot_line", "Zero lot line (twin home)"], ["condo", "Condo"]], srcNote(src.attachment)),
      h("details", { class: "fold", open: Object.keys(m).length > 0 },
        h("summary", {}, "Offer math (optional)"),
        h("p", { class: "lede" }, "Fill these in and an after-repair run also gives the most you can pay."),
        h("div", { class: "pair" },
          field("Rehab budget $", "mao.rehab_usd", m.rehab_usd), field("Selling costs %", "mao.selling_cost_pct", m.selling_cost_pct),
          field("Contingency % of rehab", "mao.contingency_pct_of_rehab", m.contingency_pct_of_rehab), field("Profit target % of value", "mao.target_profit_pct_of_arv", m.target_profit_pct_of_arv),
          field("Months held", "mao.holding_months", m.holding_months), field("Holding cost $ a month", "mao.holding_per_month", m.holding_per_month),
          field("Buying costs $", "mao.buy_closing_usd", m.buy_closing_usd), field("Assignment fee $", "mao.assignment_fee_usd", m.assignment_fee_usd))),
      S.formError ? h("p", { class: "error", role: "alert" }, S.formError) : null,
      h("div", { class: "actions" },
        h("button", { class: "primary", type: "submit", disabled: deal && deal.job && deal.job.state === "running" },
          isNew ? "Pull sales and value it" : "Save and run again"),
        !isNew && deal.has_capture ? h("button", { class: "quiet", type: "button", onclick: () => submit(form, deal, true),
          title: "Opens PropStream again for the newest sales" }, "Pull fresh sales") : null));
    return form;
  }
  async function submit(form, deal, fresh) {
    const fd = new FormData(form), facts = { mao: {} };
    for (const [k, v] of fd.entries()) {
      if (k === "address" || k === "premise") continue;
      if (k.startsWith("mao.")) facts.mao[k.slice(4)] = v; else facts[k] = v;
    }
    facts.interior_seen = fd.get("interior_seen") === "on";
    const body = { premise: fd.get("premise"), facts, fresh_capture: !!fresh };
    try {
      S.formError = null;
      if (deal) { await api(`/api/deals/${deal.slug}/run`, body); await loadDeal(deal.slug); window.scrollTo(0, 0); }
      else { const r = await api("/api/deals", { ...body, address: fd.get("address") }); await refresh(); await select(r.slug); }
    } catch (e) { S.formError = e.message; renderMain(); main.querySelector(".error")?.scrollIntoView({ block: "center" }); }
  }

  // ---------- progress
  function progress(job, slug) {
    const running = job.state === "running", capturing = running && job.step === "capture";
    return h("section", { class: "progress", "aria-live": "polite" },
      h("ol", {}, job.steps.map((st) => h("li", { class: st.state }, st.label))),
      capturing ? h("p", { class: "ask" }, "A PropStream window is open. Sign in there and leave it open; the rest runs on its own.") : null,
      job.state === "failed" ? h("p", { class: "error" }, "Stopped: " + (job.error || "see the log below")) : null,
      job.state === "cancelled" ? h("p", { class: "error" }, "Stopped.") : null,
      h("pre", {}, job.log.join("\n")),
      running ? h("div", { class: "actions" }, h("button", { class: "quiet", type: "button",
        onclick: async () => { await api(`/api/deals/${slug}/cancel`, {}); loadDeal(slug); } }, "Stop")) : null);
  }

  // ---------- main
  function renderMain() {
    const keep = document.activeElement && document.activeElement.name;
    if (S.selected === "new") {
      main.replaceChildren(h("div", { class: "form-page" }, factsForm(null)));
    } else if (!S.deal) {
      main.replaceChildren(h("div", { class: "welcome" },
        h("h1", {}, "What is it worth?"),
        h("p", {}, "Give it an address. It pulls the sales, checks the public records, adjusts each comp to your house, and shows its work."),
        h("button", { class: "primary", type: "button", onclick: () => select("new") }, "Value a new house"),
        h("p", { class: "disclaimer" }, "This is a comp analysis, not an appraisal.")));
    } else {
      const d = S.deal, out = d.run, mb = mainBlock(out), job = d.job;
      const showJob = job && (job.state !== "done");
      const checks = out ? [...plainList(d, "flags"), ...plainList(d, "notes")] : [];
      main.replaceChildren(...[
        h("header", { class: "head" }, h("div", {},
          h("h1", { class: "address" }, street(d.address)),
          h("p", { class: "sub" }, [town(d.address), d.run_meta && d.run_meta.created_at ? "run " + when(d.run_meta.created_at) : null,
            d.counts.area_sales ? `${d.counts.candidates} nearby sales, ${d.counts.area_sales} area sales` : null].filter(Boolean).join(", ")))),
        showJob ? progress(job, d.slug) : null,
        verdict(d),
        out && out.provisional ? h("div", { class: "notice" }, h("h3", {}, "Provisional"),
          h("p", {}, "Comp condition was read from listing text and assessor records because photos were not available. Confidence is capped and the range is wider until photo ratings replace them.")) : null,
        mb && out.escalation_reasons && out.escalation_reasons.length ? h("div", { class: "notice stop" }, h("h3", {}, "Needs you"),
          h("ul", {}, plainList(d, "escalation_reasons").map((w) => h("li", {}, say(w))))) : null,
        h("div", { class: "cols" },
          h("div", {},
            mb ? h("section", { class: "block" }, h("h2", {}, "The comps"),
              h("p", { class: "lede" }, "Each sale is adjusted toward this house. Open one to see every adjustment."), compsTable(mb[1], d.plain)) : null,
            out && (out.rates_used || []).length ? h("section", { class: "block" }, h("h2", {}, "What each feature is worth here"),
              h("p", { class: "lede" }, "Measured for this deal from the area's own sales, not from a fixed sheet."), ratesTable(out.rates_used)) : null,
            checks.length ? h("section", { class: "block" }, h("h2", {}, "Check before you trust it"),
              h("div", { class: "notice" }, h("ul", {}, checks.map((c) => h("li", {}, say(c)))))) : null,
            out ? leftOut(out, d.plain) : null,
            d.coverage && d.coverage.note ? h("section", { class: "block" }, h("h2", {}, "Where the facts came from"), h("p", { class: "sub" }, d.coverage.note),
              d.record_differences.length ? h("p", { class: "sub" }, "Your numbers differ from the record on: " + d.record_differences.map((x) => `${lineName(x.fact)} (yours ${num(x.user)}, record ${num(x.assessor)})`).join("; ") + ".") : null) : null,
            out && out.memo_markdown ? h("section", { class: "block" }, h("details", { class: "fold" }, h("summary", {}, "Full written memo"), h("pre", {}, out.memo_markdown))) : null,
            h("p", { class: "disclaimer" }, "This is a comp analysis, not an appraisal.")),
          factsForm(d))].filter(Boolean));
    }
    if (keep) main.querySelector(`[name="${CSS.escape(keep)}"]`)?.focus();
  }

  // ---------- data
  async function refresh() {
    const st = await api("/api/state");
    S.deals = st.deals; S.env = st;
    renderRail();
  }
  async function loadDeal(slug) {
    S.deal = await api(`/api/deals/${slug}`);
    renderMain();
  }
  async function select(slug) {
    S.selected = slug; S.formError = null; S.open.clear();
    history.replaceState(null, "", slug ? "#" + slug : "#");
    renderRail();
    if (slug && slug !== "new") await loadDeal(slug); else { S.deal = null; renderMain(); }
    main.focus({ preventScroll: true }); window.scrollTo(0, 0);
  }
  function editing() {
    const a = document.activeElement;
    return a && main.contains(a) && /^(INPUT|SELECT)$/.test(a.tagName);
  }
  async function tick() {
    try {
      await refresh();
      const job = S.deal && S.deal.job;
      if (S.deal && job && job.state === "running") {
        const fresh = await api(`/api/deals/${S.deal.slug}`);
        if (editing() && fresh.job && fresh.job.state === "running") {
          // keep what is being typed; only the progress panel changes
          S.deal.job = fresh.job;
          const old = main.querySelector(".progress");
          if (old) old.replaceWith(progress(fresh.job, S.deal.slug));
        } else { S.deal = fresh; renderMain(); }
      }
    } catch (e) { foot.textContent = "Lost contact with the tool. Is it still running in Terminal?"; }
    setTimeout(tick, S.deal && S.deal.job && S.deal.job.state === "running" ? 1500 : 5000);
  }

  document.getElementById("new-btn").addEventListener("click", () => select("new"));
  (async () => {
    try { await refresh(); } catch (e) { /* tick reports it */ }
    const want = decodeURIComponent(location.hash.slice(1));
    if (want && (want === "new" || S.deals.some((d) => d.slug === want))) await select(want);
    else if (S.deals.length) await select(S.deals[0].slug);
    else renderMain();
    setTimeout(tick, 2000);
  })();
})();
