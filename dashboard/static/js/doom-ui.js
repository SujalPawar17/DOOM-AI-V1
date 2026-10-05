/* ==========================================================================
   DOOM — Visual Identity Layer (V-UI) presentation script
   Presentation only. It never calls fetch/WebSocket, never stores anything,
   and never reads input values (its only request is the static IDE skin sheet). It mirrors status elements that app.js
   already maintains into the telemetry bar, the DOOM Core state and the
   sentinel severity. Removing this file leaves every feature working.
   ========================================================================== */
(function () {
    "use strict";

    const $ = (id) => document.getElementById(id);

    // DoomState / legacy core text -> DOOM Core visual state
    function coreVisualState(raw) {
        const t = (raw || "").toUpperCase();
        if (/ERROR|FAILED|CRITICAL/.test(t)) return "CRITICAL";
        if (/WAITING_FOR_APPROVAL|APPROVAL|WARNING/.test(t)) return "WARNING";
        if (/COMPLETED|SUCCESS/.test(t)) return "SUCCESS";
        if (/SPEAKING|EXECUTING|MODE:/.test(t)) return "PROCESSING";
        if (/THINKING|PLANNING|VERIFYING|LISTENING/.test(t)) return "THINKING";
        return "IDLE";
    }
    const TONE = { IDLE: "ok", THINKING: "live", PROCESSING: "live", SUCCESS: "ok", WARNING: "warn", CRITICAL: "crit", OFFLINE: "off" };

    function setChip(chipId, valId, value, tone) {
        const chip = $(chipId), val = $(valId);
        if (val && val.textContent !== value) val.textContent = value;
        if (chip && chip.dataset.tone !== tone) chip.dataset.tone = tone;
    }

    // ── Cognitive core + link ────────────────────────────────────────────
    function syncCore() {
        const stage = $("orb-stage");
        const dot = $("ws-status-dot");
        const offline = !!(dot && dot.classList.contains("disconnected"));
        const text = ($("core-state-text") || {}).textContent || "";
        const visual = offline ? "OFFLINE" : coreVisualState(text);
        if (stage && stage.dataset.core !== visual) stage.dataset.core = visual;

        let word = text.replace(/^DOOM\s+/i, "").replace(/_/g, " ").trim().toUpperCase() || "IDLE";
        if (word === "ONLINE") word = "IDLE";
        if (word.length > 22) word = word.slice(0, 21) + "…";
        setChip("tm-core", "tm-core-val", offline ? "OFFLINE" : word, TONE[visual]);

        const label = ($("ws-status-label") || {}).textContent || "Online";
        setChip("tm-link", "tm-link-val", offline ? "OFFLINE" : label.toUpperCase(), offline ? "crit" : "ok");
    }

    // ── Voice / listening toggles (class state set by app.js) ───────────
    function syncVoice() {
        const v = $("btn-voice-toggle"), m = $("btn-mic-toggle");
        if (v) {
            const on = !v.classList.contains("muted");
            setChip("tm-voice", "tm-voice-val", on ? "ON" : "MUTED", on ? "ok" : "off");
        }
        if (m) {
            const on = !m.classList.contains("muted");
            setChip("tm-listen", "tm-listen-val", on ? "ON" : "OFF", on ? "ok" : "off");
        }
    }

    // ── Identity: ASK session status words only (never the secret) ───────
    function syncIdentity() {
        const s = (($("v8-ask-status") || {}).textContent || "").trim().toLowerCase();
        let key = "required", label = "ASK LOCKED", tone = "warn";
        if (s === "active") { key = "active"; label = "ASK ACTIVE"; tone = "ok"; }
        else if (s === "unlocking") { key = "unlocking"; label = "VERIFYING"; tone = "live"; }
        else if (s.indexOf("failed") !== -1) { key = "failed"; label = "UNLOCK FAILED"; tone = "crit"; }
        const box = $("v8-ask-session");
        if (box && box.dataset.ask !== key) box.dataset.ask = key;
        setChip("tm-identity", "tm-identity-val", label, tone);
    }

    // ── System health (mirrors the home health pill) ─────────────────────
    function syncHealth() {
        const t = ($("home-health-text") || {}).textContent || "";
        const cpu = /CPU:\s*(\d+)%/i.exec(t), ram = /RAM:\s*(\d+)%/i.exec(t);
        const v = (cpu && ram) ? `CPU ${cpu[1]}% · RAM ${ram[1]}%` : "--";
        const el = $("tm-health-val");
        if (el && el.textContent !== v) el.textContent = v;
    }

    // ── Sentinel severity: label + colour + icon (not colour alone) ──────
    function syncSentinel() {
        const banner = $("sentinel-banner"), msg = $("sentinel-msg"), sev = $("sentinel-sev");
        if (!banner || !msg) return;
        const m = /\[([A-Z_]+)\]/i.exec(msg.textContent || "");
        const level = m ? m[1].toUpperCase() : "";
        let severity = "info";
        if (/CRIT|HIGH|ERROR|SEVERE|EMERGENCY/.test(level)) severity = "critical";
        else if (/WARN|MEDIUM|CAUTION/.test(level)) severity = "warning";
        if (banner.dataset.severity !== severity) banner.dataset.severity = severity;
        if (sev) sev.textContent = severity.toUpperCase();
    }

    // ── Navigation: expose the active view to assistive tech ─────────────
    function syncNav() {
        document.querySelectorAll(".primary-nav .nav-btn").forEach((b) => {
            if (b.classList.contains("active")) b.setAttribute("aria-current", "page");
            else b.removeAttribute("aria-current");
        });
    }

    // ── Pause DOOM Core motion when not visible (CPU) ────────────────────
    let stageVisible = true;
    function syncPaused() {
        const stage = $("orb-stage");
        if (!stage) return;
        const paused = document.hidden || !stageVisible ? "1" : "0";
        if (stage.dataset.paused !== paused) stage.dataset.paused = paused;
    }

    // ── Workspace IDE skin: link the DOOM sheet into the same-origin iframe ──
    function skinWorkspace() {
        const frame = $("workspace-ide-frame");
        if (!frame) return;
        const apply = () => {
            try {
                const doc = frame.contentDocument;
                if (!doc || !doc.head || doc.getElementById("doom-ide-theme")) return;
                const link = doc.createElement("link");
                link.id = "doom-ide-theme";
                link.rel = "stylesheet";
                link.href = "/css/doom-ide-theme.css?v=1.0";
                doc.head.appendChild(link);
            } catch (e) { /* not same-origin: leave the IDE's own styling */ }
        };
        frame.addEventListener("load", apply);
        apply();
    }

    function observe(el, fn, opts) {
        if (!el) return;
        new MutationObserver(fn).observe(el, opts);
    }

    function init() {
        const text = { childList: true, characterData: true, subtree: true };
        const cls = { attributes: true, attributeFilter: ["class"] };
        observe($("core-state-text"), syncCore, text);
        observe($("ws-status-dot"), syncCore, cls);
        observe($("ws-status-label"), syncCore, text);
        observe($("btn-voice-toggle"), syncVoice, cls);
        observe($("btn-mic-toggle"), syncVoice, cls);
        observe($("v8-ask-status"), syncIdentity, text);
        observe($("home-health-text"), syncHealth, text);
        observe($("sentinel-msg"), syncSentinel, text);
        observe($("primary-nav"), syncNav, { attributes: true, attributeFilter: ["class"], subtree: true });

        const stage = $("orb-stage");
        if (stage && "IntersectionObserver" in window) {
            new IntersectionObserver((entries) => {
                stageVisible = entries.some((e) => e.isIntersecting);
                syncPaused();
            }).observe(stage);
        }
        document.addEventListener("visibilitychange", syncPaused);

        syncCore(); syncVoice(); syncIdentity(); syncHealth(); syncSentinel(); syncNav(); syncPaused();
        skinWorkspace();
    }

    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
    else init();
})();
