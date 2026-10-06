/* ==========================================================================
   DOOM V14.3.2 — pending approvals panel (dashboard is the only approving channel)
   Lists the owner's pending canonical approvals and sends APPROVE / REJECT.
   - Builds text nodes only (never parses HTML); shows safe metadata only.
   - Keeps nothing in browser storage, puts nothing but the approval id in URLs, and
     never receives the approval grant (the server keeps it).
   - Never assumes success: every decision is followed by a re-fetch.
   CSRF is attached by csrf_fetch.js (loaded first). Works without the panel markup.
   ========================================================================== */
(function (root) {
    "use strict";

    var API = "/api/v14/approvals";
    var POLL_MS = 15000;
    var MESSAGES = {
        APPROVAL_EXPIRED: "That request expired. Nothing was approved.",
        APPROVAL_CONSUMED: "That request was already used.",
        APPROVAL_INVALID_STATE: "Already decided (another tab or window may have answered first).",
        APPROVAL_REJECTED: "That request was already rejected.",
        APPROVAL_REVOKED: "That request was withdrawn.",
        APPROVAL_INVALIDATED: "That request is no longer valid (its voice session or enrollment changed).",
        APPROVAL_NOT_FOUND: "That request no longer exists. It may have expired or been decided.",
        APPROVAL_ORIGIN_INVALID: "DOOM could not verify where that request came from. Nothing was approved.",
        APPROVAL_CHANNEL_NOT_ALLOWED: "Approvals are only accepted from the dashboard.",
        APPROVALS_DISABLED: "Approvals are turned off.",
        EXECUTION_DISABLED: "File operations are not enabled, so nothing was approved.",
        IDENTITY_REQUIRED: "Unlock ASK to review approvals.",
        CSRF_FAILURE: "Your session changed. Please try again.",
        NETWORK: "Network error. Nothing was approved; DOOM will retry shortly."
    };

    function messageFor(code) {
        return MESSAGES[code] || ("Request failed (" + String(code || "UNKNOWN").slice(0, 48) + ").");
    }

    function fmtTime(ms) {
        var d = new Date(Number(ms) || 0);
        var p = function (n) { return (n < 10 ? "0" : "") + n; };
        return p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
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

    function renderItems(doc, list, items, now, onDecide) {
        clear(list);
        (items || []).forEach(function (item) {
            var expired = Number(item.expires_unix_ms) <= now;
            var summary = (item.description && item.description.summary) || item.action || "Pending action";
            var li = doc.createElement("li");
            li.className = "v143-item" + (expired ? " is-expired" : "");
            li.setAttribute("data-approval-id", String(item.approval_id || ""));

            var main = doc.createElement("div");
            main.className = "v143-main";
            main.appendChild(text(doc, "span", "v143-summary", summary));
            main.appendChild(text(doc, "span", "v143-meta",
                String(item.action || "") + " · " + String(item.risk || "") + " risk · from " +
                String(item.origin_channel || "unknown") + " · requested " + fmtTime(item.created_unix_ms) +
                " · " + (expired ? "EXPIRED" : "expires " + fmtTime(item.expires_unix_ms))));
            li.appendChild(main);

            var actions = doc.createElement("div");
            actions.className = "v143-actions";
            [["approve", "Approve"], ["reject", "Reject"]].forEach(function (pair) {
                var btn = text(doc, "button", "v143-" + pair[0], pair[1]);
                btn.setAttribute("type", "button");
                btn.setAttribute("aria-label", pair[1] + ": " + summary);
                btn.disabled = expired;
                btn.addEventListener("click", function () { return onDecide(item.approval_id, pair[0], li); });
                actions.appendChild(btn);
            });
            li.appendChild(actions);
            list.appendChild(li);
        });
    }

    function createPanel(opts) {
        var doc = opts.doc;
        var panel = opts.panel, list = opts.list, status = opts.status, count = opts.count;
        var fetchFn = opts.fetchFn;
        var clock = opts.clock || function () { return Date.now(); };
        var busy = false;

        function setStatus(msg, tone) {
            if (!status) return;
            status.textContent = msg || "";
            status.setAttribute("data-tone", tone || "info");
        }

        async function refresh() {
            var res;
            try {
                res = await fetchFn(API, { method: "GET", credentials: "same-origin" });
            } catch (_err) {
                setStatus(messageFor("NETWORK"), "warn");
                return { ok: false, error: "NETWORK" };
            }
            var data = {};
            try { data = await res.json(); } catch (_err) { data = {}; }
            if (res.status === 401 || res.status === 403 || !data.ok || !data.enabled) {
                panel.hidden = true;           // locked, foreign or disabled: show nothing
                clear(list);
                return { ok: false, error: data.error || data.status || res.status };
            }
            var items = Array.isArray(data.approvals) ? data.approvals : [];
            panel.hidden = items.length === 0 && !(status && status.textContent);
            if (count) count.textContent = items.length ? String(items.length) : "";
            renderItems(doc, list, items, clock(), decide);
            return { ok: true, count: items.length };
        }

        async function decide(approvalId, kind, li) {
            if (busy) return { ok: false, error: "BUSY" };
            busy = true;
            var buttons = li && li.querySelectorAll ? li.querySelectorAll("button") : [];
            Array.prototype.forEach.call(buttons, function (b) { b.disabled = true; });
            var outcome;
            try {
                var res = await fetchFn(API + "/" + encodeURIComponent(String(approvalId || "")) + "/" + kind,
                    { method: "POST", credentials: "same-origin" });
                var data = {};
                try { data = await res.json(); } catch (_err) { data = {}; }
                if (res.ok && data.ok) {
                    if (kind !== "approve") {
                        setStatus("Rejected. Nothing will run.", "ok");
                    } else if (data.executed === true && data.verified === true) {
                        setStatus("Approved and completed. The result was verified.", "ok");
                    } else if (data.executed === true) {
                        setStatus("Approved and run, but the result could not be verified. Check it manually.", "warn");
                    } else if (typeof data.outcome === "string" && data.outcome) {
                        setStatus("Approved, but it did not run (" + String(data.outcome).slice(0, 48) + ").", "warn");
                    } else {
                        setStatus("Approved. It will run only when DOOM's approved-action execution is enabled.", "ok");
                    }
                    outcome = { ok: true, status: data.status, executed: data.executed === true,
                                verified: data.verified === true };
                } else {
                    var code = data.error || (res.status === 403 ? "CSRF_FAILURE" : "HTTP_" + res.status);
                    setStatus(messageFor(code), "warn");
                    outcome = { ok: false, error: code };
                }
            } catch (_err) {
                setStatus(messageFor("NETWORK"), "warn");
                outcome = { ok: false, error: "NETWORK" };
            } finally {
                busy = false;
            }
            await refresh();                    // the server is the source of truth
            return outcome;
        }

        return { refresh: refresh, decide: decide };
    }

    var api = { createPanel: createPanel, messageFor: messageFor, renderItems: renderItems, POLL_MS: POLL_MS };
    if (typeof module !== "undefined" && module.exports) module.exports = api;

    if (root && root.document && root.fetch) {
        var start = function () {
            var doc = root.document;
            var panel = doc.getElementById("v143-approvals");
            if (!panel) return;
            var instance = createPanel({
                doc: doc, panel: panel,
                list: doc.getElementById("v143-list"),
                status: doc.getElementById("v143-status"),
                count: doc.getElementById("v143-count"),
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
