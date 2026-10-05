/**
 * DOOM V14.1 — same-origin CSRF attachment.
 * Every state-changing same-origin /api/ request carries the owner session's CSRF token
 * (header X-DOOM-CSRF). The token is read from the authenticated session endpoint; the
 * session cookie itself stays HttpOnly. Load this before any other script.
 */
(function () {
    "use strict";
    var SESSION_URL = (document.currentScript && document.currentScript.dataset.sessionUrl) || "/api/proactive/session";
    var nativeFetch = window.fetch.bind(window);
    var csrf = "";

    function isSameOriginApi(url) {
        if (typeof url !== "string") url = (url && url.url) || "";
        if (url.indexOf(location.origin + "/") === 0) url = url.slice(location.origin.length);
        return url.indexOf("/api/") === 0;
    }

    async function currentCsrf() {
        if (csrf) return csrf;
        try {
            var res = await nativeFetch(SESSION_URL, { credentials: "same-origin" });
            if (res.ok) {
                var data = await res.json();
                csrf = (data && data.ok && data.csrf) ? String(data.csrf) : "";
            }
        } catch (_err) {
            csrf = "";
        }
        return csrf;
    }

    async function send(input, init) {
        var opts = Object.assign({}, init || {});
        var method = String(opts.method || "GET").toUpperCase();
        if (!isSameOriginApi(input)) return nativeFetch(input, init);
        opts.credentials = opts.credentials || "same-origin";
        if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
            var token = await currentCsrf();
            var headers = new Headers(opts.headers || {});
            if (token && !headers.has("X-DOOM-CSRF")) headers.set("X-DOOM-CSRF", token);
            opts.headers = headers;
        }
        return nativeFetch(input, opts);
    }

    window.fetch = async function (input, init) {
        var res = await send(input, init);
        if (isSameOriginApi(input) && (res.status === 401 || res.status === 403)) {
            // Session or token changed (e.g. a new unlock): refresh once and retry.
            var stale = csrf;
            csrf = "";
            var method = String((init && init.method) || "GET").toUpperCase();
            if (stale && method !== "GET" && method !== "HEAD") {
                if (await currentCsrf()) return send(input, init);
            }
        }
        return res;
    };
})();
