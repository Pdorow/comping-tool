/*
 * comping capture script: paste into the DevTools console (or inject with a
 * javascript tool) of the signed-in PropStream page, BEFORE opening the
 * Comparables tab.
 *
 * It only OBSERVES requests the PropStream app makes by itself. It never calls
 * a PropStream endpoint. It records:
 *   GET  /property/<id>?m=...      -> window.__comping.details[<id>] = json
 *   POST /property/comparables     -> window.__comping.comparables.push({body, rows})
 * Every stored object is scrubbed of PII keys (owner, mailing, buyer, seller,
 * grantee, lender, agent, office, phone, email, contact) at any depth, at
 * capture time, before it is stored.
 *
 * Reading the result (the driver can read only ~1,900 characters per call):
 *   window.__compingExport()        -> JSON string of the whole capture
 *   window.__compingChunks(size)    -> number of chunks for a chunk size
 *   window.__compingChunk(i, size)  -> characters [i*size, (i+1)*size) of that
 *                                      string; size defaults to 1800. Call with
 *                                      i = 0,1,2,... until it returns "" and
 *                                      concatenate in order.
 * Safe to paste more than once (idempotent).
 */
(function () {
  'use strict';
  if (window.__compingInstalled) { return; }
  window.__compingInstalled = true;

  var PII = /owner|mail|buyer|seller|grantee|lender|agent|office|phone|email|contact/i;
  window.__comping = window.__comping || { details: {}, comparables: [] };

  function scrub(v) {
    if (Array.isArray(v)) { return v.map(scrub); }
    if (v && typeof v === 'object') {
      var out = {};
      Object.keys(v).forEach(function (k) {
        if (!PII.test(k)) { out[k] = scrub(v[k]); }
      });
      return out;
    }
    return v;
  }

  function parseJson(t) {
    if (typeof t !== 'string') { return t; }
    try { return JSON.parse(t); } catch (e) { return null; }
  }

  function classify(method, url) {
    var u;
    try { u = new URL(url, window.location.href); } catch (e) { return null; }
    var p = u.pathname;
    if (/\/property\/comparables\/?$/.test(p)) {
      return (method || 'GET').toUpperCase() === 'POST' ? { kind: 'comparables' } : null;
    }
    var m = /\/property\/(\d+)\/?$/.exec(p);
    if (m && u.searchParams.has('m')) { return { kind: 'detail', id: m[1] }; }
    return null;
  }

  function store(info, reqBody, respText) {
    try {
      var json = parseJson(respText);
      if (json === null || json === undefined) { return; }
      if (info.kind === 'detail') {
        window.__comping.details[info.id] = scrub(json);
      } else if (info.kind === 'comparables') {
        window.__comping.comparables.push({
          body: scrub(parseJson(reqBody) || {}),
          rows: scrub(json)
        });
      }
    } catch (e) { /* never break the page */ }
  }

  // fetch
  var origFetch = window.fetch;
  if (typeof origFetch === 'function') {
    window.fetch = function (input, init) {
      var p = origFetch.apply(this, arguments);
      try {
        var url = typeof input === 'string' ? input : (input && input.url);
        var method = (init && init.method) || (input && input.method) || 'GET';
        var info = classify(method, url);
        if (info) {
          var bodyP;
          if (init && init.body !== undefined && init.body !== null) {
            bodyP = Promise.resolve(typeof init.body === 'string' ? init.body : null);
          } else if (input && typeof input.clone === 'function') {
            bodyP = input.clone().text().catch(function () { return null; });
          } else { bodyP = Promise.resolve(null); }
          p.then(function (resp) {
            resp.clone().text().then(function (t) {
              bodyP.then(function (b) { store(info, b, t); });
            }).catch(function () {});
          }).catch(function () {});
        }
      } catch (e) { /* observe only */ }
      return p;
    };
  }

  // XMLHttpRequest
  var XO = window.XMLHttpRequest && window.XMLHttpRequest.prototype;
  if (XO) {
    var origOpen = XO.open, origSend = XO.send;
    XO.open = function (method, url) {
      this.__compingInfo = classify(method, url);
      return origOpen.apply(this, arguments);
    };
    XO.send = function (body) {
      try {
        var info = this.__compingInfo;
        if (info) {
          var xhr = this;
          xhr.addEventListener('load', function () {
            var t = '';
            try { t = (xhr.responseType === '' || xhr.responseType === 'text')
                  ? xhr.responseText : JSON.stringify(xhr.response); } catch (e) {}
            store(info, typeof body === 'string' ? body : null, t);
          });
        }
      } catch (e) { /* observe only */ }
      return origSend.apply(this, arguments);
    };
  }

  window.__compingExport = function () { return JSON.stringify(window.__comping); };
  window.__compingChunks = function (size) {
    size = size || 1800;
    return Math.ceil(window.__compingExport().length / size);
  };
  window.__compingChunk = function (i, size) {
    size = size || 1800;
    return window.__compingExport().slice(i * size, (i + 1) * size);
  };
})();
