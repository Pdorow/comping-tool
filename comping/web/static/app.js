"use strict";
(() => {
  const TOKEN = document.querySelector('meta[name="comping-token"]').content;
  const main = document.getElementById("main");
  const list = document.getElementById("deal-list");
  const foot = document.getElementById("sidebar-foot");
  const sheet = document.getElementById("sheet");
  const S = { deals: [], selected: null, deal: null, tab: "comps", open: new Set(), answers: {}, error: null, busy: false, env: {} };

  const CONDITIONS = [
    ["C1", "New construction"], ["C2", "Fully remodeled"], ["C3", "Updated, move-in ready"],
    ["C4", "Dated but livable"], ["C5", "Needs major work"], ["C6", "Not livable"],
  ];
  const COND = Object.fromEntries(CONDITIONS);
  const CONFIDENCE = { A: ["High confidence", "good"], B: ["Good confidence", "good"], C: ["Fair confidence", "fair"], D: ["Low confidence", "low"] };
  const LABEL = { High: ["High confidence", "good"], Fair: ["Fair confidence", "fair"], Low: ["Low confidence", "low"] };
  const LINE = {
    time: "Market movement since the sale", gla: "Size", gla_sf: "Size", bath_full: "Full baths", bath_half: "Half baths",
    garage_stall: "Garage", bsmt_finish: "Finished basement", condition: "Condition", concessions: "Seller concessions",
    conditions_of_sale: "Sale terms", expenditures: "Repairs the buyer faced", attachment: "Attached home", lot: "Lot", age: "Age", style: "House style",
  };
  const KIND = { detached: "Detached house", zero_lot_line: "Twin home (zero lot line)", condo: "Condo" };
  const STYLE = { ranch: "Ranch (1 story)", "1.5_story": "1.5 story", "2_story": "2 story", bi_level: "Bi-level / raised ranch", split_level: "Split / tri-level" };

  // ---------- helpers
  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k === "value") e.value = v;
      else if (k === "checked" || k === "hidden" || k === "disabled" || k === "open" || k === "selected") e[k] = !!v;
      else e.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat(3)) if (kid != null && kid !== false) e.append(kid.nodeType ? kid : String(kid));
    return e;
  }
  const NS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs, ...kids) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v != null) e.setAttribute(k, v);
    for (const kid of kids.flat()) if (kid != null) e.append(kid.nodeType ? kid : String(kid));
    return e;
  }
  const usd = (x) => (x == null || isNaN(x) ? "–" : "$" + Math.round(x).toLocaleString("en-US"));
  const signed = (x) => (x >= 0 ? "+" : "−") + "$" + Math.abs(Math.round(x)).toLocaleString("en-US");
  const kusd = (x) => "$" + (x >= 1e6 ? (x / 1e6).toFixed(2) + "M" : Math.round(x / 1000) + "k");
  const num = (x) => (x == null || x === "" ? null : Number(x).toLocaleString("en-US"));
  const street = (a) => String(a || "").split(",")[0];
  const town = (a) => String(a || "").split(",").slice(1).join(",").trim();
  const lineName = (k) => LINE[k] || String(k || "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  function when(iso) {
    if (!iso) return null;
    const d = new Date(String(iso).length <= 10 ? iso + "T12:00:00" : iso);
    return isNaN(d) ? String(iso) : d.toLocaleDateString("en-US", { month: "short", year: "numeric" });
  }
  async function api(path, body) {
    const r = await fetch(path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json", "X-Comping-Token": TOKEN }, body: JSON.stringify(body),
    });
    const j = await r.json().catch(() => ({ error: "The tool did not answer." }));
    if (!r.ok) { const e = new Error(j.error || "Something went wrong."); e.status = r.status; e.existing = j.existing; throw e; }
    return j;
  }
  const chevron = () => svg("svg", { class: "chev", viewBox: "0 0 12 12", "aria-hidden": "true" },
    svg("path", { d: "M4 1.5 8.5 6 4 10.5", fill: "none", stroke: "currentColor", "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round" }));
  function condSelect(name, value, placeholder, onchange) {
    return h("select", { class: "input", name, onchange, "aria-label": placeholder },
      h("option", { value: "", selected: !value }, placeholder),
      CONDITIONS.map(([v, t]) => h("option", { value: v, selected: value === v }, t)));
  }

  // ---------- sidebar
  function renderSidebar() {
    list.replaceChildren(...(S.deals.length ? S.deals.map((d) => {
      const r = d.run, busy = d.job === "running";
      const attn = !busy && (!r || r.status === "needs_human");
      const state = busy ? "Working…" : !r ? "Not valued yet" : r.status === "needs_human" ? "Needs your input" : (r.premise === "arv" ? "After repairs" : "As it sits") + (r.label ? ` · ${r.label}` : "");
      return h("button", { class: "deal", type: "button", "aria-current": S.selected === d.slug ? "true" : null, onclick: () => select(d.slug) },
        h("span", { class: "street" }, street(d.address)), h("span", { class: "worth" }, r && r.point ? kusd(r.point) : ""),
        h("span", { class: "town" }, town(d.address)), h("span", { class: "state" + (attn ? " attn" : "") }, state));
    }) : [h("p", { class: "empty-list" }, "Houses you value appear here.")]));
    foot.replaceChildren("Runs only on this Mac.",
      S.env.photo_rating ? h("span", { class: "foot-ok" }, "Photo rating is on.")
        : h("button", { class: "btn plain foot-link", type: "button", onclick: openKeySheet }, "Turn on photo rating"));
  }
  function openKeySheet() {
    const input = h("input", { class: "input", type: "password", name: "key", autocomplete: "off", spellcheck: "false", placeholder: "sk-ant-…", "aria-label": "Anthropic key" });
    const err = h("span", { class: "err", role: "alert" });
    const form = h("form", { method: "dialog", onsubmit: async (e) => {
      e.preventDefault(); err.textContent = "";
      try { await api("/api/photo-key", { key: input.value.trim() }); input.value = ""; S.env.photo_rating = true; sheet.close(); renderSidebar(); }
      catch (x) { err.textContent = x.message || "Could not save the key."; }
    } },
      h("header", {}, h("h2", {}, "Turn on photo rating"), h("button", { class: "btn plain", type: "button", onclick: () => sheet.close() }, "Cancel")),
      h("div", { class: "body" },
        h("p", { class: "hint" }, "With an Anthropic key, the tool looks at each comp's listing photos and rates its condition itself, so it does not have to guess from records. Paste your key once. It is saved only on this Mac."),
        h("div", { class: "field" }, input)),
      h("footer", {}, err, h("button", { class: "btn primary", type: "submit" }, "Save key")));
    sheet.replaceChildren(form); sheet.showModal(); input.focus();
  }

  // ---------- the answer
  function mainBlock(out) {
    if (!out) return null;
    const a = out.arv, m = out.market_as_is;
    if (out.premise === "arv") return a ? { label: "Value after repairs", b: a, other: m && ["As it sits today", m] } : null;
    return m ? { label: "Value as it sits", b: m, other: a && ["After repairs", a] } : null;
  }
  function rangePlot(b) {
    const xs = [b.low, b.high, ...b.comps.map((c) => c.adjusted)];
    let lo = Math.min(...xs), hi = Math.max(...xs);
    const pad = Math.max((hi - lo) * 0.12, hi * 0.01); lo -= pad; hi += pad;
    const W = 760, x = (v) => 8 + ((v - lo) / (hi - lo)) * (W - 16);
    const g = svg("svg", { class: "rangeplot", viewBox: `0 0 ${W} 62`, role: "img",
      "aria-label": `Likely range ${usd(b.low)} to ${usd(b.high)}; each dot is one comp adjusted to this house` });
    g.append(svg("rect", { class: "track", x: 0, y: 14, width: W, height: 8, rx: 4 }),
      svg("rect", { class: "band", x: x(b.low), y: 10, width: Math.max(x(b.high) - x(b.low), 2), height: 16, rx: 8 }));
    b.comps.forEach((c) => g.append(svg("circle", { class: "dot", cx: x(c.adjusted), cy: 18, r: 5.5 }, svg("title", {}, `${street(c.address)}: ${usd(c.adjusted)}`))));
    g.append(svg("circle", { class: "pin", cx: x(b.point), cy: 18, r: 7.5 }));
    const near = x(b.high) - x(b.low) < 150;
    g.append(svg("text", { x: x(b.low), y: 50, "text-anchor": near ? "end" : "middle" }, kusd(b.low)),
      svg("text", { x: x(b.high), y: 50, "text-anchor": near ? "start" : "middle" }, kusd(b.high)));
    if (!near) g.append(svg("text", { class: "strong", x: x(b.point), y: 50, "text-anchor": "middle" }, kusd(b.point)));
    return h("div", {}, g, h("p", { class: "small" }, "Each ring is one comp after adjusting it to this house. The blue dot is the value."));
  }
  // what would move the value: one-fact re-runs, computed after the value is up
  function movesBlock(d) {
    const p = d.position;
    if (!p || (!(p.lower || []).length && !(p.higher || []).length)) return null;
    const list = (title, xs) => xs.length ? [h("p", { class: "moves-sub" }, title),
      h("ul", { class: "moves-list" }, xs.map((x) => h("li", {}, x.text, x.control ? h("span", { class: "moves-how" }, " " + x.control) : null)))] : null;
    return h("div", { class: "moves" }, h("h3", {}, "What would move it"),
      list("What would put it lower", p.lower || []), list("What would put it higher", p.higher || []));
  }
  function answerCard(d, mb) {
    const out = d.run, b = mb.b, conf = LABEL[b.label] || CONFIDENCE[b.grade] || ["Confidence not graded", ""];
    const pc = (d.plain || {}).confidence || null;
    const tc = (d.facts || {}).target_condition || d.subject.target_condition;
    const guessed = b.comps.filter((c) => /listing_text|assessor_prior|assumed_typical/.test(c.rating_status || "")).map((c) => street(c.address));
    const list = (xs) => xs.length < 2 ? xs.join("") : xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1];
    const why = ((d.plain || {})[out.premise === "arv" ? "arv" : "market_as_is"] || {}).grade_reasons || [];
    return h("section", { class: "card answer" },
      h("p", { class: "label" }, mb.label, out.premise === "arv" && COND[tc] ? `, finished as "${COND[tc]}"` : null),
      h("p", { class: "value" }, usd(b.point)),
      h("p", { class: "range" }, "Likely between ", h("strong", {}, usd(b.low)), " and ", h("strong", {}, usd(b.high))),
      (out.sanity || []).filter((c) => c.failed).map((c) => h("p", { class: "sanity" }, `${c.text}. Check this value before relying on it.`)),
      (out.sanity || []).filter((c) => c.warned).map((c) => h("p", { class: "sanity soft" }, `${c.text}. Worth a second look.`)),
      h("div", { class: "chips" },
        h("span", { class: "chip " + conf[1], title: pc && pc.label ? null : why.map((w) => w.text).join(" ") }, conf[0]),
        h("span", { class: "chip info" }, `${b.n_comps} comp${b.n_comps === 1 ? "" : "s"}`),
        out.provisional ? h("span", { class: "chip fair" }, "Provisional") : null),
      pc && pc.line ? h("p", { class: "conf-why" }, pc.line) : null,
      pc ? h("p", { class: "conf-why" }, pc.text) : null,
      d.job && d.job.state === "done" && d.job.moved ? h("p", { class: "moved" }, d.job.moved) : null,
      d.job && d.job.state === "done" && d.job.refine_stopped ? h("p", { class: "moved" }, "Refining stopped. This is the first value.") : null,
      rangePlot(b),
      movesBlock(d),
      out.provisional ? h("p", { class: "note" }, h("strong", {}, "Provisional. "),
        guessed.length ? `${list(guessed)} ${guessed.length === 1 ? "was" : "were"} rated ${ratedFrom(b.comps, guessed.length)}, not photos. If you know ${guessed.length === 1 ? "its" : "their"} condition, set it under Comps used to firm this up.`
          : "Some sales were rated from their listing description, not photos.") : null,
      (mb.other || out.investor_mao) ? h("div", { class: "also" },
        mb.other ? h("div", {}, h("span", {}, mb.other[0]), h("strong", {}, usd(mb.other[1].point))) : null,
        out.investor_mao ? [h("div", {}, h("span", {}, "Most to pay for a flip"), h("strong", {}, usd(out.investor_mao.flip))),
          h("div", {}, h("span", {}, "Most to pay to wholesale"), h("strong", {}, usd(out.investor_mao.wholesale)))] : null) : null);
  }

  // ---------- what it needs
  function answer(key, value) { if (value === "" || value == null) delete S.answers[key]; else S.answers[key] = value; syncGo(); }
  function syncGo() {
    const b = main.querySelector("#update-btn");
    if (b) b.disabled = S.busy || !Object.keys(S.answers).length;
  }
  function askRow(n, i) {
    const li = (q, why, control, full) => h("li", { class: "ask" + (full ? " full" : "") }, h("p", { class: "q" }, q), why ? h("p", { class: "why" }, why) : null, control ? h("div", { class: "control" }, control) : null);
    if (n.kind === "fact") {
      const key = "fact:" + n.field;
      return li(n.question, "The public records do not have it.", h("div", { class: "with-unit" },
        h("input", { class: "input", inputmode: "decimal", autocomplete: "off", "aria-label": n.question, value: S.answers[key] ?? "",
          oninput: (e) => answer(key, e.target.value.trim()) }), n.unit ? h("span", {}, n.unit) : null));
    }
    if (n.kind === "condition_now") return li("What shape is the house in today?", "Pick the closest.",
      condSelect("c", S.answers["fact:condition"], "Choose…", (e) => answer("fact:condition", e.target.value)));
    if (n.kind === "scope") return [
      n.need_target ? li("What shape will it be in when the work is done?", "The comps have to match that finish level.",
        condSelect("t", S.answers["fact:target_condition"], "Choose…", (e) => answer("fact:target_condition", e.target.value))) : null,
      n.need_plan ? li("What work is planned?", "A line is enough, such as: new kitchen, two baths, flooring, paint.",
        h("input", { class: "input", autocomplete: "off", "aria-label": "Planned work", value: S.answers["fact:scope_notes"] ?? "",
          oninput: (e) => answer("fact:scope_notes", e.target.value.trim()) }), true) : null];
    if (n.kind === "lower_target") {
      // A setting of this house, so it is a picker of its own finish level, not a tick box among the comp questions.
      const cur = S.answers["fact:target_condition"] || n.from;
      const floor = n.to > n.from ? " That gives a floor: finished to a higher level, it should be worth at least that." : "";
      return li("What finish level should this house be valued at?",
        `It is set to "${n.from_name}", and no recent sale nearby was in that shape, so there is nothing to compare it with. ${n.count} nearby sale${n.count === 1 ? " was" : "s were"} "${n.to_name}" (${n.examples.join(", ")}), so it can be valued at that level now.${floor}`,
        h("select", { class: "input", name: "t", "aria-label": "Finish level to value this house at",
          onchange: (e) => answer("fact:target_condition", e.target.value === n.from ? "" : e.target.value) },
          CONDITIONS.map(([v, t]) => h("option", { value: v, selected: cur === v },
            v === n.to ? `${t} (${n.count} sale${n.count === 1 ? "" : "s"})` : v === n.from ? `${t} (no sales)` : t))));
    }
    if (n.kind === "rate") {
      const key = "rate:" + n.comp_id;
      const guess = n.guess ? `The tool's guess from the ${n.guess_source || "records"}: ${COND[n.guess] || n.guess}. It will not use a guess from records alone.` : "Nothing on record says.";
      return li(`What shape was ${n.address} in when it sold?`, [n.sale ? h("span", { class: "sale" }, n.sale + ". ") : null, guess,
        n.remarks ? h("details", { class: "more" }, h("summary", {}, "Read its listing description"), h("p", {}, n.remarks)) : null],
        condSelect("r", S.answers[key], "I don't know", (e) => answer(key, e.target.value)));
    }
    if (n.kind === "text") return li(n.text, null, null, true);
    return null;
  }
  function needsCard(d) {
    let needs = d.needs;
    if (needs.length === 1 && (needs[0].kind === "pull" || needs[0].kind === "run")) {
      const pull = needs[0].kind === "pull";
      return h("section", { class: "card needs" }, h("h2", {}, pull ? "Ready to pull the sales" : "Ready to value"),
        h("p", { class: "hint" }, pull ? "A PropStream window opens. Sign in there and leave it open; the rest runs by itself." : "The sales are saved. This takes a few seconds."),
        h("div", { class: "go" }, h("button", { class: "btn primary large", type: "button", disabled: S.busy, onclick: () => rerun(d, {}) }, pull ? "Pull sales and value it" : "Value this house"),
          S.error ? h("span", { class: "err", role: "alert" }, S.error) : null));
    }
    const wider = needs.some((n) => n.kind === "wider");
    needs = needs.filter((n) => n.kind !== "wider");
    const asks = needs.filter((n) => n.kind !== "text").length;
    const groups = [["About this house", needs.filter((n) => n.kind !== "rate" && n.kind !== "text")],
      ["About nearby sales. It needs 3 whose condition at sale is known.", needs.filter((n) => n.kind === "rate")],
      ["Also", needs.filter((n) => n.kind === "text")]];
    return h("section", { class: "card needs" },
      h("h2", {}, h("span", { class: "badge" }, String(asks || needs.length)), asks ? "The tool needs your help to value this house" : "The tool could not value this house"),
      h("p", { class: "hint" }, !asks ? "Here is what stopped it." : "Answer what you can, then update."),
      groups.map(([title, items]) => items.length ? [
        title !== "Also" || groups[0][1].length || groups[1][1].length ? h("h3", { class: "group" }, title) : null,
        h("ul", { class: "asks" }, items.map(askRow))] : null),
      asks ? h("div", { class: "go" },
        h("button", { class: "btn primary large", id: "update-btn", type: "button", disabled: S.busy || !Object.keys(S.answers).length, onclick: submitAnswers }, "Update value"),
        S.error ? h("span", { class: "err", role: "alert" }, S.error) : null) : null,
      wider ? h("div", { class: "go wider" },
        h("p", { class: "hint" }, "A PropStream window opens. Sign in there and leave it open; the tool searches farther out and further back, then values the house again."),
        h("button", { class: asks ? "btn" : "btn primary large", type: "button", disabled: S.busy, onclick: () => rerun(d, { fresh_capture: true }) }, "Search wider on PropStream"),
        !asks && S.error ? h("span", { class: "err", role: "alert" }, S.error) : null) : null);
  }
  function submitAnswers() {
    const facts = {}, ratings = [];
    for (const [k, v] of Object.entries(S.answers)) {
      if (k.startsWith("fact:")) facts[k.slice(5)] = v; else ratings.push({ comp_id: k.slice(5), condition: v });
    }
    resolve({ facts, ratings });
  }
  async function act(fn) {
    S.busy = true; S.error = null; syncGo();
    try { await fn(); S.answers = {}; await loadDeal(S.deal.slug); window.scrollTo(0, 0); }
    catch (e) { S.error = e.status === 409 ? "One of those sales already has a photo rating. Change it under Left out." : e.message; S.busy = false; renderMain(); return; }
    S.busy = false;
  }
  const resolve = (body) => act(() => api(`/api/deals/${S.deal.slug}/resolve`, body));
  const rerun = (d, extra) => act(() => api(`/api/deals/${d.slug}/run`, { premise: d.premise, facts: d.facts, ...extra }));

  // ---------- progress
  const clock = (s) => (s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`);
  function progressCard(job, d) {
    const running = job.state === "running", capturing = running && job.step === "capture";
    return h("section", { class: "card", id: "progress", "aria-live": "polite" },
      h("h2", {}, running ? "Working on it" : job.state === "failed" ? "It stopped before finishing" : "Stopped"),
      capturing && job.your_turn ? h("div", { class: "callout" }, h("strong", {}, "Open the house in PropStream"), job.your_turn)
        : capturing ? h("div", { class: "callout" }, h("strong", {}, "Sign in to PropStream"), "A PropStream window just opened. Sign in there and leave it open. Everything after that is automatic.") : null,
      h("ol", { class: "steps" }, job.steps.filter((st) => st.state !== "skipped" && !(running && st.key && st.key.startsWith("refine"))).map((st) => h("li", { class: "step " + st.state }, h("span", { class: "mark" }),
        h("span", {}, st.label, st.state === "running" && (st.expect || st.elapsed != null)
          ? h("small", { class: "expect" }, [st.expect, st.elapsed != null ? clock(st.elapsed) + " so far" : null].filter(Boolean).join(" · ")) : null)))),
      job.state === "failed" ? h("p", { class: "err" }, job.error || "Something went wrong.") : null,
      h("div", { class: "needs" }, h("div", { class: "go" },
        running ? h("button", { class: "btn", type: "button", onclick: async () => { await api(`/api/deals/${d.slug}/cancel`, {}); loadDeal(d.slug); } }, "Stop")
          : h("button", { class: "btn primary", type: "button", onclick: () => rerun(d, {}) }, "Try again"))),
      h("details", { class: "more" }, h("summary", {}, "Show the log"), h("pre", {}, job.log.join("\n"))));
  }

  // while the first value is shown and the area sales are checked
  function refineBar(job, d) {
    const p = job.progress, left = p && p.minutes_left;
    const line = job.step === "refine_run" ? "Putting the area sales into the value."
      : p ? `Refining: ${p.done} of ${p.total} area sales checked${left ? `, about ${left} minute${left === 1 ? "" : "s"} left` : ""}.`
        : "Refining: starting on the area sales.";
    const total = p ? p.total : null;
    return h("section", { class: "refine", "aria-live": "polite" },
      h("div", { class: "refine-text" },
        h("strong", {}, "First value. "),
        total ? `Still checking ${total} area sales to refine it.` : "Still checking the area sales to refine it.",
        h("small", {}, line)),
      p && p.total ? h("div", { class: "refine-track" }, h("div", { class: "refine-fill", style: `width:${Math.round(100 * p.done / p.total)}%` })) : null,
      h("button", { class: "linkish", type: "button", onclick: async () => { await api(`/api/deals/${d.slug}/cancel`, {}); loadDeal(d.slug); } }, "Stop refining"));
  }

  // ---------- this house
  function sourceName(src, mine) {
    if (mine || /^user/i.test(src || "")) return "Yours";
    if (/assessor/i.test(src || "")) return "Public record";
    if (/propstream/i.test(src || "")) return "PropStream";
    if (/listing/i.test(src || "")) return "Listing";
    return src ? "On record" : null;
  }
  function factsCard(d) {
    const f = d.facts, rec = d.subject.characteristics, src = d.fact_sources;
    const val = (k) => (f[k] != null && f[k] !== "" ? f[k] : rec[k]);
    const REQUIRED = new Set(["gla_sf", "baths_full", "bsmt_finished_sf", "garage_stalls"]);
    const cell = (label, text, k) => h("div", { class: "fact" }, h("span", {}, label),
      h("strong", { class: text == null ? (REQUIRED.has(k) ? "missing" : "absent") : null }, text == null ? (REQUIRED.has(k) ? "Needed" : "Not on record") : text),
      k && text != null ? h("small", {}, sourceName(src[k], f[k] != null && f[k] !== "")) : null);
    const baths = val("baths_full") == null ? null : `${val("baths_full")} full${val("baths_half") ? `, ${val("baths_half")} half` : ""}`;
    const stalls = val("garage_stalls"), gt = val("garage_type");
    const garage = stalls == null ? null : stalls === 0 || gt === "none" ? "None" : `${stalls}-car${gt && gt !== "none" ? " " + gt.replace("_", " ") : ""}`;
    const cond = d.premise === "arv" ? f.target_condition || d.subject.target_condition : f.condition || d.subject.condition;
    return h("section", { class: "card" },
      h("div", { class: "facts-head" }, h("h2", { class: "section-title" }, "This house"),
        h("button", { class: "btn", type: "button", onclick: () => openSheet(d) }, "Edit")),
      h("div", { class: "facts-grid" },
        cell("Size", val("gla_sf") != null ? num(val("gla_sf")) + (f.gla_sf == null && rec.gla_basis === "total" ? " sq ft including finished lower level" : " sq ft above ground") : null, "gla_sf"),
        cell("Bedrooms", val("beds"), "beds"), cell("Baths", baths, "baths_full"),
        cell("Finished basement", val("bsmt_finished_sf") != null ? (Number(val("bsmt_finished_sf")) ? num(val("bsmt_finished_sf")) + " sq ft" : "None") : null, "bsmt_finished_sf"),
        cell("Garage", garage, "garage_stalls"), cell("Built", val("year_built"), "year_built"),
        cell("Kind of home", KIND[val("attachment")] || null, "attachment"),
        cell("Style", STYLE[val("style")] || null, "style"),
        cell(d.premise === "arv" ? "Condition when done" : "Condition today", COND[cond] || null)));
  }

  // ---------- tabs
  function ratingControl(d, cid) {
    const info = (d.ratings || {})[cid];
    if (!info) return null;
    const r = info.rating, locked = r && r.kind !== "owner";
    const sel = condSelect("s", r && r.kind === "owner" ? r.condition : "", r ? "Choose a different condition…" : "Set its condition…", null);
    const msg = h("span", { class: "small" });
    const save = async (replace) => {
      if (!sel.value) return;
      try { await api(`/api/deals/${d.slug}/rate`, { comp_id: cid, condition: sel.value, replace }); await loadDeal(d.slug); window.scrollTo(0, 0); }
      catch (e) {
        if (e.status === 409) { msg.replaceChildren(`Photos rated it "${COND[(e.existing || {}).condition] || "differently"}". `, h("button", { class: "btn plain", type: "button", onclick: () => save(true) }, "Replace with mine")); }
        else msg.textContent = e.message;
      }
    };
    return h("div", {},
      r ? h("p", { class: "small" }, `${r.kind === "owner" ? "Your rating" : "Rated from photos"}: ${COND[r.condition] || r.condition}`) :
        info.guess ? h("p", { class: "small" }, `No rating yet. The tool's guess from the ${info.guess_source || "records"}: ${COND[info.guess] || info.guess}.`) : null,
      h("div", { class: "setcond" }, sel, h("button", { class: "btn", type: "button", onclick: () => save(false) }, locked ? "Change and value again" : "Save and value again"), msg),
      info.remarks ? h("details", { class: "more" }, h("summary", {}, "Listing description"), h("p", {}, info.remarks)) : null);
  }
  function basementControl(d, c) {
    const info = (d.ratings || {})[c.comp_id] || {}, src = c.bsmt_source || {}, mine = info.basement_mine;
    const BASIS = { owner: "your figure", record: "from the records", stated: "stated in the listing", listing: "from the listing description", photos: "from the listing photos", estimate: "an estimate", unknown: "not known" };
    const text = src.note || (c.bsmt_finished_sf != null ? (Number(c.bsmt_finished_sf) ? `Finished basement ${num(c.bsmt_finished_sf)} sq ft` : "No finished basement") : "Finished basement not known");
    const inp = h("input", { type: "text", inputmode: "numeric", class: "bsmt-in", placeholder: "sq ft", value: mine != null ? String(Math.round(mine)) : "", "aria-label": "Finished basement, sq ft" });
    const msg = h("span", { class: "small" });
    const save = async (clear) => {
      if (!clear && inp.value.trim() === "") return;
      try { await api(`/api/deals/${d.slug}/basement`, { comp_id: c.comp_id, sqft: clear ? null : inp.value }); await loadDeal(d.slug); window.scrollTo(0, 0); }
      catch (e) { msg.textContent = e.message; }
    };
    return h("details", { class: "more bsmt" },
      h("summary", {}, `${text}${src.basis && !src.note ? ` (${BASIS[src.basis] || src.basis})` : ""}. Correct it`),
      h("div", { class: "setcond" }, h("span", { class: "small" }, "Finished basement"), inp,
        h("button", { class: "btn", type: "button", onclick: () => save(false) }, "Save and value again"),
        mine != null ? h("button", { class: "btn plain", type: "button", onclick: () => save(true) }, "Remove mine") : null, msg));
  }
  function tidy(note) {
    return String(note || "").replace(/\s*\(linear\)/, "")
      .replace(/\b(C[1-6])\s*->\s*(C[1-6])\b/g, (m, a, b) => `${COND[a]} to ${(COND[b] || b).toLowerCase()}`).replace(/(\d+\.\d{3,})/g, (m) => String(Math.round(Number(m) * 100) / 100))
      .replace(/%\/mo\b/g, "% a month").replace(/\bmo\b/g, "months").replace(/\bbsmt\b/g, "basement").replace(/\bsf\b/g, "sq ft").replace(/ @ (\d)/g, " at $$$1").replace(/ x /g, " × ");
  }
  function compsTab(d, b) {
    const P = d.plain || {};
    return h("ul", { class: "list" }, b.comps.map((c) => {
      const open = S.open.has(c.comp_id);
      return h("li", { class: "row" },
        h("button", { class: "row-main", type: "button", "aria-expanded": String(open), onclick: () => { open ? S.open.delete(c.comp_id) : S.open.add(c.comp_id); renderMain(); } },
          h("span", { class: "name" }, street(c.address)),
          h("span", { class: "meta" }, [`Sold ${when(c.contract_date) || ""} for ${usd(c.sale_price)}`, COND[c.condition], c.distance_mi != null ? `${Number(c.distance_mi).toFixed(2)} mi away` : null].filter(Boolean).join(", ")),
          h("span", { class: "num" }, h("span", {}, "Adjusted to this house"), h("strong", {}, usd(c.adjusted))), chevron()),
        open ? h("div", { class: "detail" },
          h("table", { class: "adj" }, h("tbody", {},
            h("tr", {}, h("td", {}, "Sold price"), h("td", { class: "amt" }, usd(c.sale_price)), h("td", { class: "why" }, "")),
            (c.lines || []).map((l) => h("tr", {}, h("td", {}, lineName(l.line)), h("td", { class: "amt " + (l.amount >= 0 ? "plus" : "minus") }, signed(l.amount)), h("td", { class: "why" }, tidy(l.note)))),
            h("tr", { class: "total" }, h("td", {}, "Adjusted to this house"), h("td", { class: "amt" }, usd(c.adjusted)), h("td", { class: "why" }, `Counts for ${Math.round((c.weight || 0) * 100)}% of the value`)))),
          (P.weights || {})[c.comp_id] ? h("p", { class: "small" }, P.weights[c.comp_id].text) : null,
          c.condition_note ? h("p", { class: "small" }, `Condition: ${c.condition_note}.`) : null,
          ratingControl(d, c.comp_id), basementControl(d, c)) : null);
    }));
  }
  function leftTab(d) {
    const out = d.run, P = (d.plain || {}).candidates || {};
    const rows = (out.candidates || []).filter((c) => c.status !== "used");
    if (!rows.length) return h("p", { class: "empty" }, (out.candidates || []).length ? "Every sale it looked at was used." : "It stopped before it looked at any sales.");
    return h("ul", { class: "list" }, rows.map((c) => {
      const open = S.open.has(c.comp_id), p = P[c.comp_id];
      return h("li", { class: "row" },
        h("button", { class: "row-main", type: "button", "aria-expanded": String(open), onclick: () => { open ? S.open.delete(c.comp_id) : S.open.add(c.comp_id); renderMain(); } },
          h("span", { class: "name" }, street(c.address) || "Unnamed sale"),
          h("span", { class: "meta" }, p ? p.text : c.status === "support_only" ? "Shown for context only." : "Not usable."), h("span", { class: "num" }), chevron()),
        open ? h("div", { class: "detail" }, ratingControl(d, c.comp_id) || h("p", { class: "small" }, "Nothing to set on this one."),
          p && p.detail ? h("details", { class: "more" }, h("summary", {}, "Technical detail"), h("p", {}, p.detail)) : null) : null);
    }));
  }
  function ratedFrom(comps, n) {
    const k = new Set(comps.map((c) => c.rating_status).filter((x) => /listing_text|assessor_prior|assumed_typical/.test(x || "")));
    if (k.size === 1 && k.has("listing_text")) return n === 1 ? "from its listing description" : "from their listing descriptions";
    if (k.size === 1 && k.has("assessor_prior")) return "from the assessor record";
    if (k.size === 1 && k.has("assumed_typical")) return "as typical, with nothing on record";
    return "from listing descriptions or public records";
  }
  function rateName(r) {
    const m = /^cond:(C[1-6])->(C[1-6])$/.exec(String(r.line || ""));
    return m ? `Finish level, ${COND[m[1]]} to ${COND[m[2]].toLowerCase()}` : lineName(r.line);
  }
  function rateText(r) {
    const u = String(r.unit || "");
    if (u === "pct" && String(r.line || "").startsWith("cond:")) return `${Number(r.value)}% of price`;
    if (u.startsWith("pct") && /mo/.test(u) && Math.abs(Number(r.value)) < 0.005) return "Flat, no measurable change";
    if (u.startsWith("pct")) return Number(r.value).toFixed(2) + "% " + u.replace(/^pct_?/, "").replace(/_/g, " ").replace(/^per /, "a ").replace("of value", "of value each");
    if (/usd|dollar/.test(u)) return usd(r.value) + " " + u.replace(/usd_?/, "").replace(/_/g, " ").replace(/^per /, "a ").replace(/\bsf\b/, "sq ft");
    return `${Number(r.value).toLocaleString("en-US", { maximumFractionDigits: 3 })} ${u.replace(/_/g, " ")}`;
  }
  function worthTab(d) {
    const rates = (d.run.rates_used || []), used = rates.filter((r) => r.used && r.value != null);
    if (!used.length) return h("p", { class: "empty" }, "No feature needed adjusting on this run.");
    const sub = used.some((r) => !r.n) ? "Measured from the area's own recent sales where they show it; the rest are typical figures, marked as such."
      : "Measured for this house from the area's own recent sales, not from a fixed price sheet.";
    return h("div", {}, h("p", { class: "hint" }, sub),
      h("ul", { class: "list" }, used.map((r) => h("li", { class: "row" }, h("div", { class: "row-main static" },
        h("span", { class: "name" }, rateName(r)),
        h("span", { class: "meta" }, r.n ? `From ${num(r.n)} area sales` : r.source === "default" ? "Typical figure, not measured here" : r.is_fallback ? "From the fallback sheet" : ""),
        h("span", { class: "num" }, h("strong", {}, rateText(r)))),
        r.basis ? h("details", { class: "more" }, h("summary", {}, "Technical detail"), h("p", {}, r.basis)) : null))));
  }
  function notesTab(d) {
    const P = d.plain || {}, out = d.run;
    const items = [...(P.escalation_reasons || []), ...(P.flags || []), ...(P.notes || []), ...(P.assumptions || [])];
    return h("div", {},
      items.length ? h("ul", { class: "bullets" }, items.map((x) => h("li", {}, x.text))) : h("p", { class: "empty" }, "Nothing to flag."),
      d.coverage && d.coverage.note ? h("p", { class: "small" }, d.coverage.note) : null,
      d.record_differences.length ? h("p", { class: "small" }, "Your numbers differ from the public record on: " +
        d.record_differences.map((x) => `${lineName(x.fact).toLowerCase()} (yours ${num(x.user)}, record ${num(x.assessor)})`).join("; ") + ".") : null,
      out.memo_markdown ? h("details", { class: "more" }, h("summary", {}, "Full written report"), h("pre", {}, out.memo_markdown)) : null);
  }
  function tabs(d, mb) {
    const out = d.run, left = (out.candidates || []).filter((c) => c.status !== "used").length;
    const defs = [mb ? ["comps", `Comps used (${mb.b.comps.length})`] : null, ["left", `Left out (${left})`], mb ? ["worth", "Feature values"] : null, ["notes", "Notes"]].filter(Boolean);
    if (!defs.some(([k]) => k === S.tab)) S.tab = defs[0][0];
    return [h("div", { class: "segmented", role: "tablist" }, defs.map(([k, t]) => h("button", { type: "button", role: "tab", "aria-selected": String(S.tab === k),
      onclick: () => { S.tab = k; S.open.clear(); renderMain(); } }, t))),
    h("section", { class: "card tabcard", role: "tabpanel" },
      S.tab === "comps" ? compsTab(d, mb.b) : S.tab === "left" ? leftTab(d) : S.tab === "worth" ? worthTab(d) : notesTab(d))];
  }

  // ---------- forms (new house, edit sheet)
  function field(label, name, value, o = {}) {
    const input = h("input", { class: "input" + (o.big ? " big" : ""), name, value: value ?? "", placeholder: o.placeholder, autocomplete: "off", inputmode: o.text ? null : "decimal" });
    return h("label", { class: "field" }, h("span", {}, label), o.unit ? h("div", { class: "with-unit" }, input, h("span", {}, o.unit)) : input, o.hint ? h("small", {}, o.hint) : null);
  }
  function pick(label, name, value, options, hint) {
    return h("label", { class: "field" }, h("span", {}, label),
      h("select", { class: "input", name }, options.map(([v, t]) => h("option", { value: v, selected: (value || "") === v }, t))), hint ? h("small", {}, hint) : null);
  }
  function formBody(d) {
    const f = (d && d.facts) || { mao: {} }, rec = (d && d.subject.characteristics) || {}, m = f.mao || {};
    const ph = (k, unit) => (rec[k] != null && (f[k] == null || f[k] === "") ? `${num(rec[k])}${unit || ""} on record` : d ? "Not on record" : "Look it up");
    const premise = (d && d.premise) || "as_is";
    const arv = h("div", { class: "group", hidden: premise !== "arv" },
      h("div", { class: "grid2" },
        pick("Condition when the work is done", "target_condition", f.target_condition || (d && d.subject.target_condition), [["", "Choose…"], ...CONDITIONS]),
        field("Planned work", "scope_notes", f.scope_notes, { text: true, placeholder: "New kitchen, two baths, flooring, paint" })));
    const tiles = h("div", { class: "tiles", role: "radiogroup", "aria-label": "Which value" },
      h("label", { class: "tile" }, h("input", { type: "radio", name: "premise", value: "as_is", checked: premise === "as_is", onchange: () => { arv.hidden = true; } }),
        h("strong", {}, "As it sits"), h("span", {}, "What it would sell for today, in its current shape.")),
      h("label", { class: "tile" }, h("input", { type: "radio", name: "premise", value: "arv", checked: premise === "arv", onchange: () => { arv.hidden = false; } }),
        h("strong", {}, "After repairs"), h("span", {}, "What it should sell for once the work is finished.")));
    const known = [
      h("div", { class: "grid2" },
        pick("Condition today", "condition", f.condition, [["", d ? "Not set" : "I don't know yet"], ...CONDITIONS]),
        pick("Kind of home", "attachment", f.attachment, [["", rec.attachment && KIND[rec.attachment] ? KIND[rec.attachment] + " on record" : "From the records"], ["detached", KIND.detached], ["zero_lot_line", KIND.zero_lot_line], ["condo", KIND.condo]]),
        pick("Style", "style", f.style, [["", rec.style && STYLE[rec.style] ? STYLE[rec.style] + " on record" : "From the records"]].concat(Object.entries(STYLE)))),
      h("label", { class: "switch group" }, h("input", { type: "checkbox", name: "interior_seen", checked: f.interior_seen }), "I have been inside the house"),
      h("div", { class: "group grid3" },
        field("Size above ground", "gla_sf", f.gla_sf, { unit: "sq ft", placeholder: ph("gla_sf") }),
        field("Finished basement", "bsmt_finished_sf", f.bsmt_finished_sf, { unit: "sq ft", placeholder: ph("bsmt_finished_sf") }),
        field("Year built", "year_built", f.year_built, { placeholder: rec.year_built && !f.year_built ? rec.year_built + " on record" : d ? "Not on record" : "Look it up" }),
        field("Bedrooms", "beds", f.beds, { placeholder: ph("beds") }), field("Full baths", "baths_full", f.baths_full, { placeholder: ph("baths_full") }),
        field("Half baths", "baths_half", f.baths_half, { placeholder: ph("baths_half") }),
        field("Garage stalls", "garage_stalls", f.garage_stalls, { placeholder: ph("garage_stalls") }),
        pick("Garage type", "garage_type", f.garage_type, [["", rec.garage_type ? rec.garage_type.replace("_", " ") + " on record" : "From the records"], ["attached", "Attached"], ["detached", "Detached"], ["built_in", "Built in"], ["none", "No garage"]])),
      h("details", { class: "more group", open: Object.keys(m).length > 0 }, h("summary", {}, "Offer math (optional)"),
        h("p", { class: "small" }, "Fill these in and an after-repairs value also shows the most you can pay."),
        h("div", { class: "group grid2" },
          field("Rehab budget", "mao.rehab_usd", m.rehab_usd, { unit: "$" }), field("Selling costs", "mao.selling_cost_pct", m.selling_cost_pct, { unit: "%" }),
          field("Contingency on rehab", "mao.contingency_pct_of_rehab", m.contingency_pct_of_rehab, { unit: "%" }), field("Profit target", "mao.target_profit_pct_of_arv", m.target_profit_pct_of_arv, { unit: "%" }),
          field("Months held", "mao.holding_months", m.holding_months), field("Holding cost a month", "mao.holding_per_month", m.holding_per_month, { unit: "$" }),
          field("Buying costs", "mao.buy_closing_usd", m.buy_closing_usd, { unit: "$" }), field("Assignment fee", "mao.assignment_fee_usd", m.assignment_fee_usd, { unit: "$" })))];
    return { tiles, arv, known };
  }
  function collect(form) {
    const fd = new FormData(form), facts = { mao: {} };
    for (const [k, v] of fd.entries()) {
      if (k === "address" || k === "premise") continue;
      if (k.startsWith("mao.")) facts.mao[k.slice(4)] = v; else facts[k] = v;
    }
    facts.interior_seen = fd.get("interior_seen") === "on";
    return { premise: fd.get("premise"), facts, address: fd.get("address") };
  }
  function newPage() {
    const { tiles, arv, known } = formBody(null), err = h("span", { class: "err", role: "alert" });
    const form = h("form", { class: "page new", novalidate: true, onsubmit: async (e) => {
      e.preventDefault(); err.textContent = "";
      try { const r = await api("/api/deals", collect(form)); await refresh(); await select(r.slug); } catch (x) { err.textContent = x.message; }
    } },
      h("h1", { class: "title" }, "Value a new house"),
      h("p", { class: "subtitle" }, "Two answers are enough. The tool looks up everything else."),
      h("section", { class: "card" },
        h("div", { class: "group" }, field("Address", "address", "", { text: true, big: true, placeholder: "437 Patricia St, Elkhorn, WI" })),
        h("div", { class: "group" }, h("h3", {}, "Which value do you want?"), tiles), arv,
        h("details", { class: "more group" }, h("summary", {}, "Add facts you already know (optional)"),
          h("p", { class: "small" }, "Anything you leave blank comes from public records. Anything you fill in wins."), h("div", { class: "group" }, known)),
        h("div", { class: "go" }, h("button", { class: "btn primary large", type: "submit" }, "Value this house"), err),
        h("p", { class: "small group" }, "Next, a PropStream window opens. Sign in there and leave it open while the tool pulls the sales.")));
    return form;
  }
  function openSheet(d) {
    const { tiles, arv, known } = formBody(d), err = h("span", { class: "err", role: "alert" });
    const send = async (fresh) => {
      err.textContent = "";
      try { await api(`/api/deals/${d.slug}/run`, { ...collect(form), fresh_capture: fresh }); sheet.close(); S.answers = {}; await loadDeal(d.slug); window.scrollTo(0, 0); }
      catch (x) { err.textContent = x.message; }
    };
    const form = h("form", { novalidate: true, onsubmit: (e) => { e.preventDefault(); send(false); } },
      h("header", {}, h("h2", {}, street(d.address)), h("button", { class: "btn plain", type: "button", onclick: () => sheet.close() }, "Cancel")),
      h("div", { class: "body" },
        h("div", { class: "group" }, h("h3", {}, "Which value do you want?"), tiles), arv,
        h("div", { class: "group" }, h("h3", {}, "What you know about the house"),
          h("p", { class: "small" }, "Blank fields use the public record. Your numbers always win."), h("div", { class: "group" }, known))),
      h("footer", {}, d.has_capture ? h("button", { class: "btn plain", type: "button", title: "Opens PropStream again to get the newest sales and their listing photos", onclick: () => send(true) }, "Pull fresh sales and photos from PropStream") : h("span", {}),
        h("div", { class: "go" }, err, h("button", { class: "btn primary", type: "submit" }, "Save and update value"))));
    sheet.replaceChildren(form); sheet.showModal();
  }

  // ---------- main
  function renderMain() {
    if (S.selected === "new") { main.replaceChildren(newPage()); return; }
    const d = S.deal;
    if (!d) {
      main.replaceChildren(h("div", { class: "page welcome" },
        h("h1", { class: "title" }, "What is it worth?"),
        h("p", {}, "Type an address. The tool pulls the sales, checks the public records, adjusts each comp to your house and shows its work."),
        h("button", { class: "btn primary large", type: "button", onclick: () => select("new") }, "Value a new house"),
        h("p", { class: "disclaimer" }, "This is a comp analysis, not an appraisal.")));
      return;
    }
    const out = d.run, mb = mainBlock(out), job = d.job;
    const refining = !!(job && job.refining && mb);          // the first value is up; checking area sales
    const jobUp = job && job.state !== "done" && !refining;
    const hero = jobUp ? progressCard(job, d) : d.needs.length ? needsCard(d) : mb ? answerCard(d, mb) : needsCard({ ...d, needs: [{ kind: "run" }] });
    const sub = [town(d.address), d.premise === "arv" ? "After repairs" : "As it sits",
      d.counts.area_sales ? `${d.counts.candidates} nearby sales checked` : null].filter(Boolean).join(", ");
    main.replaceChildren(h("div", { class: "page" }, [
      h("header", { class: "title-row" }, [h("div", {}, h("h1", { class: "title" }, street(d.address)), h("p", { class: "subtitle" }, sub)),
        out && !jobUp ? h("a", { class: "btn", href: `/report/${encodeURIComponent(d.slug)}`, target: "_blank", rel: "noopener" }, "Export report") : null].filter(Boolean)),
      refining ? refineBar(job, d) : null,
      !jobUp && d.address_note ? h("p", { class: "sanity" }, d.address_note) : null,
      hero,
      !jobUp && d.needs.length && mb ? answerCard(d, mb) : null,
      factsCard(d),
      out && !jobUp ? tabs(d, mb) : null,
      h("p", { class: "disclaimer" }, "This is a comp analysis, not an appraisal."),
    ].flat().filter(Boolean)));
  }

  // ---------- data
  async function refresh() {
    const st = await api("/api/state");
    S.deals = st.deals; S.env = st; renderSidebar();
  }
  async function loadDeal(slug) {
    S.deal = await api(`/api/deals/${slug}`); S.busy = false; renderMain(); refresh().catch(() => {});
    if (S.deal && S.deal.position_pending && !S.deal.posRetry) {    // the what-ifs take a moment
      setTimeout(async () => {
        if (S.selected !== slug || sheet.open) return;
        const fresh = await api(`/api/deals/${slug}`).catch(() => null);
        if (fresh && S.selected === slug && fresh.position) { fresh.posRetry = true; S.deal = fresh; renderMain(); }
      }, 1500);
    }
  }
  async function select(slug) {
    S.selected = slug; S.error = null; S.answers = {}; S.open.clear(); S.tab = "comps";
    history.replaceState(null, "", slug ? "#" + slug : "#");
    renderSidebar();
    if (slug && slug !== "new") await loadDeal(slug); else { S.deal = null; renderMain(); }
    window.scrollTo(0, 0);
    if (slug === "new") main.querySelector('input[name="address"]')?.focus();
  }
  async function tick() {
    try {
      await refresh();
      const job = S.deal && S.deal.job;
      if (job && job.state === "running" && !sheet.open) {
        const fresh = await api(`/api/deals/${S.deal.slug}`);
        const logOpen = main.querySelector("#progress details")?.open;
        S.deal = fresh; renderMain();
        if (logOpen) { const dd = main.querySelector("#progress details"); if (dd) dd.open = true; }
      }
    } catch (e) { foot.textContent = "Lost contact with the tool. Open Comping again from its folder."; }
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
