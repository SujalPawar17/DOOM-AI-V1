/* ==========================================================================
   DOOM V14.7.2 — Cognitive OS status + pending plan approvals panel
   Shows the supervised Cognitive OS state (only while it is enabled) and the owner's pending
   OS-stashed plans with APPROVE / REJECT. The dashboard is the single approving channel.
   - Text nodes only (never parses HTML); fixed codes and numbers from the server only.
   - Keeps nothing in browser storage; only a pending id ever appears in a URL.
   - Never assumes success: every decision is followed by a re-fetch and the server's status is shown.
   CSRF is attached by csrf_fetch.js (loaded first). Reuses the v143 panel styles.
   ========================================================================== */
(function (root) {
    "use strict";

    var STATUS_API = "/api/v14/os/status";
    var APPROVALS_API = "/api/v14/os/approvals";
    var POLL_MS = 15000;
    var MESSAGES = {
        PENDING_NOT_FOUND: "That request no longer exists. It may have expired or been decided.",
        NOT_OWNER: "That request belongs to someone else.",
        COGNITIVE_OS_DISABLED: "The Cognitive OS is turned off.",
        COGNITIVE_OS_NOT_READY: "The Cognitive OS is not running.",
        APPROVAL_NOT_USABLE: "That request can't be used any more. Nothing ran.",
        IDENTITY_REQUIRED: "Unlock ASK to review requests.",
        CSRF_FAILURE: "Your session changed. Please try again.",
        NETWORK: "Network error. Nothing was approved; DOOM will retry shortly."
    };

    function messageFor(code) {
        return MESSAGES[code] || ("Request failed (" + String(code || "UNKNOWN").slice(0, 48) + ").");
    }

    function clear(el) {
        while (el && el.firstChild) el.removeChild(el.firstChild);
    }

    function text(doc, tag, cls, value) {
        var el = doc.createElement(tag);
        if (cls) el.className = cls;
        el.textContent = String(value == null ? "" : value);
        return el;
    }

    function num(v) {
        var n = Number(v);
        return isFinite(n) ? n : 0;
    }

    function summarize(data) {
        var r = (data && data.rollout) || {};
        var routes = r.routes || {};
        var lat = ((r.latency_ms || {}).cognitive) || {};
        var gate = (data && data.supervision) || {};
        var parts = ["Cognitive OS " + String(r.state || "UNKNOWN").slice(0, 24),
                     "handled " + num(routes.cognitive),
                     "fallbacks " + num(routes.v8_fallback),
                     "errors " + num(routes.cognitive_error)];
        if (lat.p50 != null) parts.push("median " + Math.round(num(lat.p50)) + " ms");
        if (num(r.slow_requests) > 0) parts.push("slow requests " + num(r.slow_requests));
        if (r.last_issue) parts.push("last issue " + String(r.last_issue).slice(0, 48));
        if (gate.ok === false) parts.push("SUPERVISION: " + (gate.violations || []).slice(0, 4).join(", "));
        return parts.join(" · ");
    }

    function renderItems(doc, list, items, onDecide) {
        clear(list);
        (items || []).forEach(function (item) {
            var d = item.display || {};
            var summary = String(d.action || "Action") + (d.name ? ": " + String(d.name) : "") +
                          (d.text ? " “" + String(d.text) + "”" : "");
            var li = doc.createElement("li");
            li.className = "v143-item";
            li.setAttribute("data-pending-id", String(item.pending_id || ""));
            var main = doc.createElement("div");
            main.className = "v143-main";
            main.appendChild(text(doc, "span", "v143-summary", summary));
            main.appendChild(text(doc, "span", "v143-meta",
                String(d.control_type || "control") + " · " + String(d.risk || "") +
                " risk · requested by the Cognitive OS"));
            li.appendChild(main);
            var actions = doc.createElement("div");
            actions.className = "v143-actions";
            [["approve", "Approve"], ["reject", "Reject"]].forEach(function (pair) {
                var btn = text(doc, "button", "v143-" + pair[0], pair[1]);
                btn.setAttribute("type", "button");
                btn.setAttribute("aria-label", pair[1] + ": " + summary);
                btn.addEventListener("click", function () { return onDecide(item.pending_id, pair[0], li); });
                actions.appendChild(btn);
            });
            li.appendChild(actions);
            list.appendChild(li);
        });
    }

    function createOsPanel(opts) {
        var doc = opts.doc, panel = opts.panel, list = opts.list, status = opts.status,
            summaryEl = opts.summary, count = opts.count, fetchFn = opts.fetchFn;
        var busy = false;

        function setStatus(msg, tone) {
            if (!status) return;
            status.textContent = msg || "";
            status.setAttribute("data-tone", tone || "info");
        }

        async function getJson(url) {
            var res = await fetchFn(url, { method: "GET", credentials: "same-origin" });
            var data = {};
            try { data = await res.json(); } catch (_err) { data = {}; }
            return { res: res, data: data };
        }

        async function refresh() {
            var st;
            try {
                st = await getJson(STATUS_API);
            } catch (_err) {
                setStatus(messageFor("NETWORK"), "warn");
                return { ok: false, error: "NETWORK" };
            }
            if (st.res.status === 401 || st.res.status === 403 || !st.data.ok || !st.data.enabled) {
                panel.hidden = true;                // locked, foreign or the OS is off: show nothing
                clear(list);
                return { ok: false, error: st.data.error || st.res.status };
            }
            if (summaryEl) summaryEl.textContent = summarize(st.data);
            var items = [];
            try {
                var ap = await getJson(APPROVALS_API);
                if (ap.res.ok && ap.data.ok && Array.isArray(ap.data.approvals)) items = ap.data.approvals;
            } catch (_err) { items = []; }
            panel.hidden = false;
            if (count) count.textContent = items.length ? String(items.length) : "";
            renderItems(doc, list, items, decide);
            return { ok: true, count: items.length };
        }

        async function decide(pendingId, kind, li) {
            if (busy) return { ok: false, error: "BUSY" };
            busy = true;
            var buttons = li && li.querySelectorAll ? li.querySelectorAll("button") : [];
            Array.prototype.forEach.call(buttons, function (b) { b.disabled = true; });
            var outcome;
            try {
                var res = await fetchFn(APPROVALS_API + "/" + encodeURIComponent(String(pendingId || "")) + "/" + kind,
                    { method: "POST", credentials: "same-origin",
                      headers: { "Content-Type": "application/json" }, body: "{}" });
                var data = {};
                try { data = await res.json(); } catch (_err) { data = {}; }
                if (res.ok && data.ok) {
                    setStatus(kind === "approve" ? "Approved and completed." : "Rejected. Nothing will run.", "ok");
                    outcome = { ok: true, status: data.status };
                } else if (res.ok && data.status === "FAILED") {
                    setStatus("Approved, but the action did not complete. Nothing was retried.", "warn");
                    outcome = { ok: false, error: "FAILED" };
                } else {
                    var code = data.code || data.error || (res.status === 403 ? "CSRF_FAILURE" : "HTTP_" + res.status);
                    setStatus(messageFor(code), "warn");
                    outcome = { ok: false, error: code };
                }
            } catch (_err) {
                setStatus(messageFor("NETWORK"), "warn");
                outcome = { ok: false, error: "NETWORK" };
            } finally {
                busy = false;
            }
            await refresh();                        // the server is the source of truth
            return outcome;
        }

        return { refresh: refresh, decide: decide };
    }

    var api = { createOsPanel: createOsPanel, messageFor: messageFor, summarize: summarize,
                renderItems: renderItems, POLL_MS: POLL_MS };
    if (typeof module !== "undefined" && module.exports) module.exports = api;

    if (root && root.document && root.fetch) {
        var start = function () {
            var doc = root.document;
            var panel = doc.getElementById("v147-os");
            if (!panel) return;
            var instance = createOsPanel({
                doc: doc, panel: panel,
                list: doc.getElementById("v147-list"),
                status: doc.getElementById("v147-status"),
                summary: doc.getElementById("v147-summary"),
                count: doc.getElementById("v147-count"),
                fetchFn: function (u, o) { return root.fetch(u, o); }
            });
            instance.refresh();
            root.setInterval(function () { if (!doc.hidden) instance.refresh(); }, POLL_MS);
            doc.addEventListener("visibilitychange", function () { if (!doc.hidden) instance.refresh(); });
        };
        if (root.document.readyState === "loading") root.document.addEventListener("DOMContentLoaded", start);
        else start();
    }
})(typeof window !== "undefined" ? window : null);
