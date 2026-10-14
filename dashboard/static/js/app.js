/**
 * DOOM V2 — HOLOGRAPHIC CONTROL HUD CONTROLLER (VANILLA JS)
 * High performance, 60fps canvas visualizers, WebSockets, Neural Voice, Ambient Music DJ & Gesture Engine
 */

document.addEventListener("DOMContentLoaded", () => {
    // ─────────────────────────────────────────────────────────────────────────
    // State Store
    // ─────────────────────────────────────────────────────────────────────────
    const state = {
        telemetryHistory: {
            cpu: Array(30).fill(0),
            ram: Array(30).fill(0)
        },
        coreState: "IDLE", // IDLE, EXECUTING, SPEAKING
        voiceEnabled: true,
        handsFree: true,
        isRecording: false,
        activeTab: "tab-audit",
        wsConnected: false,
        // Music state
        musicPlaying: false,
        currentStationIdx: 0,
        musicVolume: 0.7,
        musicStations: [
            { title: "NEON OVERDRIVE // CYBERPUNK SYNTHWAVE", tag: "FOCUS HIGH", url: "https://ice1.somafm.com/vaporwaves-128-mp3" },
            { title: "CYBER CHILL // LO-FI CODING BEATS", tag: "FLOW STATE", url: "https://ice2.somafm.com/groovesalad-128-mp3" },
            { title: "NIGHT CITY PROTOCOL // INDUSTRIAL DARKWAVE", tag: "INTENSE CODE", url: "https://ice4.somafm.com/defcon-128-mp3" },
            { title: "DEEP SPACE ORBIT // AMBIENT SOUNDSCAPES", tag: "CALM", url: "https://ice2.somafm.com/dronezone-128-mp3" }
        ],
        // Gesture sensor state
        gestureActive: false
    };

    // Dashboard-local audio preference keys (UI gating only — not security).
    const LS_SPEAKER = "doom_dashboard_speaker_enabled";
    const LS_MIC = "doom_dashboard_mic_enabled";
    try {
        const savedSpeaker = localStorage.getItem(LS_SPEAKER);
        if (savedSpeaker === "0" || savedSpeaker === "false") state.voiceEnabled = false;
        if (savedSpeaker === "1" || savedSpeaker === "true") state.voiceEnabled = true;
        const savedMic = localStorage.getItem(LS_MIC);
        if (savedMic === "0" || savedMic === "false") state.handsFree = false;
        if (savedMic === "1" || savedMic === "true") state.handsFree = true;
    } catch (e) { /* ignore storage failures */ }

    // ─────────────────────────────────────────────────────────────────────────
    // DOM Elements
    // ─────────────────────────────────────────────────────────────────────────
    const digitalClock = document.getElementById("digital-clock");
    const uptimeDisplay = document.getElementById("uptime-display");
    const cpuVal = document.getElementById("cpu-val");
    const ramVal = document.getElementById("ram-val");
    const diskVal = document.getElementById("disk-val");
    const cpuGaugeBar = document.getElementById("cpu-gauge-bar");
    const ramGaugeBar = document.getElementById("ram-gauge-bar");
    const diskGaugeBar = document.getElementById("disk-gauge-bar");
    
    const metricRamUsed = document.getElementById("metric-ram-used");
    const metricDiskFree = document.getElementById("metric-disk-free");
    const metricProcesses = document.getElementById("metric-processes");
    const metricNetwork = document.getElementById("metric-network");

    const commandForm = document.getElementById("command-form");
    const commandInput = document.getElementById("command-input");
    const btnExecute = document.getElementById("btn-execute");
    const btnMic = document.getElementById("btn-mic");
    const btnVoiceToggle = document.getElementById("btn-voice-toggle");
    const voiceIcon = document.getElementById("voice-icon");
    const voiceLabel = document.getElementById("voice-label");
    const btnMicToggle = document.getElementById("btn-mic-toggle");
    const btnHandsfreeToggle = document.getElementById("btn-handsfree-toggle");
    const handsfreeIcon = document.getElementById("handsfree-icon") || { textContent: '' };
    const handsfreeLabel = document.getElementById("handsfree-label") || { textContent: '' };
    const btnGestureToggle = document.getElementById("btn-gesture-toggle");
    const btnClapToggle = document.getElementById("btn-clap-toggle");
    const voiceLanguage = document.getElementById("voice-language");
    const clapIcon = document.getElementById("clap-icon") || { textContent: '' };
    const clapLabel = document.getElementById("clap-label") || { textContent: '' };


    // Music Elements
    const btnMusicPlay = document.getElementById("btn-music-play");
    const musicPlayIcon = document.getElementById("music-play-icon");
    const musicEqualizer = document.getElementById("music-equalizer");
    const musicTrackTitle = document.getElementById("music-track-title");
    const musicStationTag = document.getElementById("music-station-tag");
    const btnMusicPrev = document.getElementById("btn-music-prev");
    const btnMusicNext = document.getElementById("btn-music-next");
    const musicVolumeSlider = document.getElementById("music-volume");

    // Gesture Elements
    const gestureHudOverlay = document.getElementById("gesture-hud-overlay");
    const btnCloseGesture = document.getElementById("btn-close-gesture");
    const gestureVideo = document.getElementById("gestureVideo");
    const gestureCanvas = document.getElementById("gestureCanvas");
    const gestureStatusPill = document.getElementById("gesture-status-pill");

    const coreStateText = document.getElementById("core-state-text") || { textContent: '' };
    const termStatusIndicator = document.getElementById("term-status-indicator");
    const responseContent = document.getElementById("response-content");
    const responseMeta = document.getElementById("response-meta");

    const sentinelBanner = document.getElementById("sentinel-banner");
    const sentinelMsg = document.getElementById("sentinel-msg");
    const btnDismissAlert = document.getElementById("btn-dismiss-alert");

    const auditTableBody = document.getElementById("audit-table-body");
    const episodesFeedList = document.getElementById("episodes-feed-list");
    const factsGridList = document.getElementById("facts-grid-list");
    const toolsPillsList = document.getElementById("tools-pills-list");

    const countLogs = document.getElementById("count-logs");
    const countEpisodes = document.getElementById("count-episodes");
    const countFacts = document.getElementById("count-facts");

    // Null-safe helper to update text content
    function safeText(el, text) { if (el) el.textContent = text; }

    function escapeHtml(text) {
        if (!text) return "";
        return String(text)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    // Display-only Markdown fence rendering. Escapes all text. Never executes code.
    function renderMarkdownWithCodeFences(text) {
        const raw = String(text || "");
        if (!raw) return "";
        const fenceRe = /```([A-Za-z0-9_+-]*)[ \t]*\r?\n?([\s\S]*?)```/g;
        let html = "";
        let last = 0;
        let match;
        while ((match = fenceRe.exec(raw)) !== null) {
            html += escapeHtml(raw.slice(last, match.index));
            const lang = escapeHtml((match[1] || "code").trim() || "code");
            const code = escapeHtml(match[2] || "").replace(/\n$/, "");
            html += `<div class="md-code-block"><div class="md-code-lang">${lang}</div><pre class="md-code-pre"><code>${code}</code></pre></div>`;
            last = match.index + match[0].length;
        }
        html += escapeHtml(raw.slice(last));
        return html;
    }

    function setResponseHtml(text) {
        if (!responseContent) return;
        responseContent.innerHTML = renderMarkdownWithCodeFences(text);
    }

    // Every assistant response (typed, spoken, quick action, mode button) is also kept in a visible history so nothing
    // that was shown can vanish when the next status line overwrites the live response panel.
    const responseHistory = [];
    function recordAssistantResponse(source, text, tone) {
        // Phase 3 (DOOM UI): the first real response flips Home from idle-core-focused to
        // conversation-focused (doom-theme.css reflows on this attribute). This is the single
        // function every existing response path already calls -- no new store, no new trigger.
        const centerCol = document.querySelector(".home-col-center");
        if (centerCol) centerCol.dataset.conversation = "active";
        const list = document.getElementById("response-history-list");
        const entry = { t: new Date(), source: String(source || "chat"), text: String(text || ""), tone: tone || "ok" };
        responseHistory.unshift(entry);
        if (responseHistory.length > 30) responseHistory.length = 30;
        if (!list) return;
        list.textContent = "";
        responseHistory.forEach(h => {
            const li = document.createElement("li");
            li.className = "rh-item";
            li.setAttribute("data-tone", h.tone);
            const head = document.createElement("div");
            head.className = "rh-head";
            head.textContent = h.t.toLocaleTimeString() + " · " + h.source;
            const body = document.createElement("div");
            body.className = "rh-body";
            body.textContent = h.text;
            li.appendChild(head); li.appendChild(body);
            list.appendChild(li);
        });
        const wrap = document.getElementById("response-history");
        if (wrap) wrap.hidden = false;
    }
    // ─────────────────────────────────────────────────────────────────────────
    // 1. Digital Master Clock & Uptime
    // ─────────────────────────────────────────────────────────────────────────
    function updateClock() {
        const now = new Date();
        if (digitalClock) digitalClock.textContent = now.toTimeString().split(" ")[0];
    }
    setInterval(updateClock, 1000);
    updateClock();

    // ─────────────────────────────────────────────────────────────────────────
    // 2. Circular Gauge Meter Animator
    // ─────────────────────────────────────────────────────────────────────────
    const GAUGE_CIRCUMFERENCE = 251.2;
    function updateGauge(circleElement, valueElement, percent) {
        if (!circleElement || !valueElement) return;
        const safePercent = Math.min(Math.max(percent || 0, 0), 100);
        valueElement.textContent = Math.round(safePercent);
        const offset = GAUGE_CIRCUMFERENCE - (GAUGE_CIRCUMFERENCE * safePercent) / 100;
        circleElement.style.strokeDashoffset = offset;
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 3. Real-Time Rolling Telemetry Chart (60fps Canvas)
    // ─────────────────────────────────────────────────────────────────────────
    const chartCanvas = document.getElementById("telemetryCanvas");
    const chartCtx = chartCanvas ? chartCanvas.getContext("2d") : null;

    function renderTelemetryChart() {
        if (!chartCtx || !chartCanvas) return;
        const w = chartCanvas.width;
        const h = chartCanvas.height;

        chartCtx.clearRect(0, 0, w, h);

        chartCtx.strokeStyle = "rgba(255, 255, 255, 0.05)";
        chartCtx.lineWidth = 1;
        for (let y = 0; y < h; y += 30) {
            chartCtx.beginPath();
            chartCtx.moveTo(0, y);
            chartCtx.lineTo(w, y);
            chartCtx.stroke();
        }

        const step = w / (state.telemetryHistory.cpu.length - 1);

        drawLine(state.telemetryHistory.cpu, "#00C878", "rgba(0, 200, 120, 0.12)");
        drawLine(state.telemetryHistory.ram, "#9FB4A8", "rgba(159, 180, 168, 0.10)");

        function drawLine(data, strokeColor, fillColor) {
            chartCtx.beginPath();
            chartCtx.strokeStyle = strokeColor;
            chartCtx.lineWidth = 2;

            data.forEach((val, i) => {
                const x = i * step;
                const y = h - (val / 100) * (h - 10) - 5;
                if (i === 0) chartCtx.moveTo(x, y);
                else chartCtx.lineTo(x, y);
            });
            chartCtx.stroke();

            chartCtx.lineTo((data.length - 1) * step, h);
            chartCtx.lineTo(0, h);
            chartCtx.closePath();
            chartCtx.fillStyle = fillColor;
            chartCtx.fill();
        }
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 4. DOOM Core energy centre (V-UI)
    //    Rings/geometry are static SVG rotated by CSS (compositor only). This
    //    canvas draws only the emerald centre + a bounded set of particles:
    //    no shadowBlur (glow is a cached sprite), ~30fps idle / 60fps active,
    //    paused while the core is off-screen or the tab is hidden, and a single
    //    static frame under prefers-reduced-motion. Visual state comes from
    //    #orb-stage[data-core] (set by doom-ui.js from the existing status text).
    // ─────────────────────────────────────────────────────────────────────────
    const coreCanvas = document.getElementById("coreCanvas");
    const coreCtx = coreCanvas ? coreCanvas.getContext("2d") : null;
    const orbStage = document.getElementById("orb-stage");
    let coreAngle = 0;

    const CORE_RGB = {
        IDLE: "0, 168, 107", THINKING: "0, 200, 120", PROCESSING: "0, 255, 136",
        SUCCESS: "57, 255, 154", WARNING: "227, 163, 59", CRITICAL: "229, 72, 77", OFFLINE: "83, 97, 90"
    };
    const CORE_PARTICLES = 18; // bounded
    const particles = Array.from({ length: CORE_PARTICLES }, (_, i) => ({
        dist: 50 + (i % 3) * 13 + Math.random() * 8,
        speed: (0.004 + Math.random() * 0.008) * (i % 2 ? 1 : -1),
        size: 0.9 + Math.random() * 1.1,
        angle: Math.random() * Math.PI * 2
    }));
    const CORE_SIZE = 280; // logical units (matches the SVG viewBox)
    const coreDpr = Math.min(window.devicePixelRatio || 1, 2);
    if (coreCanvas) { coreCanvas.width = coreCanvas.height = Math.round(CORE_SIZE * coreDpr); }
    const SEG_COUNT = 6, SEG_R = 108, SEG_LEN = 74 / SEG_R, SEG_STEP = (Math.PI * 2) / SEG_COUNT;
    let segAngle = 0;
    const reduceMotionMq = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
    const glowSprites = {};

    function coreGlowSprite(rgb) {
        if (glowSprites[rgb]) return glowSprites[rgb];
        const c = document.createElement("canvas");
        c.width = c.height = 128;
        const g = c.getContext("2d");
        const grad = g.createRadialGradient(64, 64, 4, 64, 64, 64);
        grad.addColorStop(0, `rgba(${rgb}, 0.85)`);
        grad.addColorStop(0.35, `rgba(${rgb}, 0.32)`);
        grad.addColorStop(1, `rgba(${rgb}, 0)`);
        g.fillStyle = grad;
        g.fillRect(0, 0, 128, 128);
        glowSprites[rgb] = c;
        return c;
    }

    function coreVisualState() {
        return (orbStage && orbStage.dataset.core) || "IDLE";
    }

    function drawCoreFrame(still) {
        const w = CORE_SIZE;
        const h = CORE_SIZE;
        const cx = w / 2;
        const cy = h / 2;
        const visual = coreVisualState();
        const rgb = CORE_RGB[visual] || CORE_RGB.IDLE;
        const active = visual === "THINKING" || visual === "PROCESSING";
        const speaking = state.coreState === "SPEAKING";

        if (!still) coreAngle += active ? 0.03 : 0.012;
        const amp = speaking ? 9 : (active ? 5 : 2.5);
        const pulse = still ? 0 : Math.sin(coreAngle * (speaking ? 5 : 2.2)) * amp;

        coreCtx.setTransform(coreDpr, 0, 0, coreDpr, 0, 0);
        coreCtx.clearRect(0, 0, w, h);

        // Mechanical segment ring (drawn here so the SVG layers can stay static at idle)
        if (!still) segAngle -= active ? 0.012 : (visual === "WARNING" ? 0.004 : 0.0018);
        coreCtx.lineWidth = 7;
        coreCtx.strokeStyle = "#303833";
        coreCtx.beginPath();
        for (let i = 0; i < SEG_COUNT; i++) {
            const a0 = segAngle + i * SEG_STEP;
            coreCtx.moveTo(cx + Math.cos(a0) * SEG_R, cy + Math.sin(a0) * SEG_R);
            coreCtx.arc(cx, cy, SEG_R, a0, a0 + SEG_LEN);
        }
        coreCtx.stroke();
        coreCtx.lineWidth = 2;
        coreCtx.strokeStyle = `rgba(${rgb}, 0.95)`;
        coreCtx.beginPath();
        for (let i = 0; i < SEG_COUNT; i++) {
            const a0 = segAngle + i * SEG_STEP;
            coreCtx.moveTo(cx + Math.cos(a0) * SEG_R, cy + Math.sin(a0) * SEG_R);
            coreCtx.arc(cx, cy, SEG_R, a0, a0 + 20 / SEG_R);
        }
        coreCtx.stroke();

        const r = 64 + pulse;
        coreCtx.drawImage(coreGlowSprite(rgb), cx - r, cy - r, r * 2, r * 2);

        coreCtx.beginPath();
        coreCtx.arc(cx, cy, 27, 0, Math.PI * 2);
        coreCtx.fillStyle = "#06120D";
        coreCtx.fill();
        coreCtx.lineWidth = 2;
        coreCtx.strokeStyle = `rgba(${rgb}, 0.9)`;
        coreCtx.stroke();

        coreCtx.beginPath();
        coreCtx.arc(cx, cy, 10 + pulse * 0.35, 0, Math.PI * 2);
        coreCtx.fillStyle = `rgba(${rgb}, 0.92)`;
        coreCtx.fill();

        const mult = speaking ? 2.2 : (active ? 1.6 : 1);
        coreCtx.beginPath();
        for (const p of particles) {
            if (!still) p.angle += p.speed * mult;
            const px = cx + Math.cos(p.angle) * p.dist;
            const py = cy + Math.sin(p.angle) * p.dist;
            coreCtx.moveTo(px + p.size, py);
            coreCtx.arc(px, py, p.size, 0, Math.PI * 2);
        }
        coreCtx.fillStyle = `rgba(${rgb}, 0.7)`;
        coreCtx.fill();
    }

    let coreLastDraw = 0;
    let coreStillKey = "";
    function animateCoreReactor(ts) {
        if (!coreCtx || !coreCanvas) return;
        const paused = document.hidden || (orbStage && orbStage.dataset.paused === "1");
        const still = !!(reduceMotionMq && reduceMotionMq.matches);

        if (paused || still) {
            if (!paused) {
                const key = coreVisualState() + "|" + state.coreState;
                if (key !== coreStillKey) { coreStillKey = key; drawCoreFrame(true); }
            }
            setTimeout(() => requestAnimationFrame(animateCoreReactor), 250);
            return;
        }
        coreStillKey = "";

        const visual = coreVisualState();
        const busy = visual === "THINKING" || visual === "PROCESSING" || state.coreState === "SPEAKING";
        const interval = busy ? 15 : 32; // ~60fps active, ~30fps idle
        if (!ts || ts - coreLastDraw >= interval) {
            coreLastDraw = ts || 0;
            drawCoreFrame(false);
        }
        requestAnimationFrame(animateCoreReactor);
    }
    requestAnimationFrame(animateCoreReactor);

    // ─────────────────────────────────────────────────────────────────────────
    // 5. Ambient Cyberpunk Music DJ (Dual Engine: Streaming + Web Audio Synth)
    // ─────────────────────────────────────────────────────────────────────────
    let musicAudio = new Audio();
    let synthContext = null;
    let synthInterval = null;
    let synthGain = null;
    let isSynthRunning = false;

    function startProceduralSynthwave() {
        if (isSynthRunning) return;
        try {
            const AudioContext = window.AudioContext || window.webkitAudioContext;
            if (!synthContext) {
                synthContext = new AudioContext();
            }
            if (synthContext.state === "suspended") {
                synthContext.resume();
            }

            synthGain = synthContext.createGain();
            synthGain.gain.setValueAtTime(state.musicVolume * 0.25, synthContext.currentTime);
            synthGain.connect(synthContext.destination);

            const chordNotes = [
                [130.81, 164.81, 196.00], // C3 minor
                [116.54, 146.83, 174.61], // Bb2
                [103.83, 130.81, 155.56], // Ab2
                [116.54, 146.83, 174.61]  // Bb2
            ];
            let chordIdx = 0;
            let step = 0;

            function playNote(freq, type = "sawtooth", dur = 0.22, vol = 0.18) {
                if (!synthContext || !isSynthRunning) return;
                const osc = synthContext.createOscillator();
                const noteGain = synthContext.createGain();
                const filter = synthContext.createBiquadFilter();

                filter.type = "lowpass";
                filter.frequency.setValueAtTime(800 + Math.sin(step * 0.2) * 400, synthContext.currentTime);

                osc.type = type;
                osc.frequency.setValueAtTime(freq, synthContext.currentTime);

                noteGain.gain.setValueAtTime(vol, synthContext.currentTime);
                noteGain.gain.exponentialRampToValueAtTime(0.001, synthContext.currentTime + dur);

                osc.connect(filter);
                filter.connect(noteGain);
                noteGain.connect(synthGain);

                osc.start();
                osc.stop(synthContext.currentTime + dur);
            }

            isSynthRunning = true;
            synthInterval = setInterval(() => {
                const currentChord = chordNotes[chordIdx];
                const note = currentChord[step % currentChord.length];
                
                // Arpeggiated bass / lead
                playNote(note * (step % 2 === 0 ? 1 : 2), "sawtooth", 0.24, 0.16);
                
                // Sub Bass
                if (step % 4 === 0) {
                    playNote(currentChord[0] * 0.5, "sine", 0.5, 0.25);
                }

                step++;
                if (step >= 16) {
                    step = 0;
                    chordIdx = (chordIdx + 1) % chordNotes.length;
                }
            }, 180);

            state.musicPlaying = true;
            updateMusicUI();
        } catch (e) {
            console.warn("Synthwave engine error:", e);
        }
    }

    function stopProceduralSynthwave() {
        isSynthRunning = false;
        if (synthInterval) {
            clearInterval(synthInterval);
            synthInterval = null;
        }
    }

    function updateMusicUI() {
        const station = state.musicStations[state.currentStationIdx];
        if (musicTrackTitle) musicTrackTitle.textContent = station.title;
        if (musicStationTag) musicStationTag.textContent = `${station.tag} (AUTO-DUCKING ENABLED)`;

        if (state.musicPlaying) {
            if (btnMusicPlay) btnMusicPlay.classList.add("playing");
            if (musicPlayIcon) musicPlayIcon.textContent = "⏸";
            if (musicEqualizer) musicEqualizer.classList.add("active");
            // New HTML music player
            const eqEl = document.getElementById("music-eq");
            if (eqEl) eqEl.classList.add("active");
            const playBtn = document.getElementById("btn-music-play");
            if (playBtn) { const ico = playBtn.querySelector("svg"); if (ico) ico.style.opacity = "0.7"; }
        } else {
            if (btnMusicPlay) btnMusicPlay.classList.remove("playing");
            if (musicPlayIcon) musicPlayIcon.textContent = "▶";
            if (musicEqualizer) musicEqualizer.classList.remove("active");
            const eqEl = document.getElementById("music-eq");
            if (eqEl) eqEl.classList.remove("active");
        }
    }

    function playMusicStation(index) {
        state.currentStationIdx = (index + state.musicStations.length) % state.musicStations.length;
        const station = state.musicStations[state.currentStationIdx];
        
        stopProceduralSynthwave();
        musicAudio.src = station.url;
        musicAudio.volume = state.musicVolume;
        
        musicAudio.play().then(() => {
            state.musicPlaying = true;
            updateMusicUI();
        }).catch(() => {
            console.log("[DOOM MUSIC] Streaming buffer delayed. Engaging Procedural Cyber Synthwave...");
            startProceduralSynthwave();
        });
    }

    function toggleMusic() {
        if (state.musicPlaying) {
            musicAudio.pause();
            stopProceduralSynthwave();
            state.musicPlaying = false;
            updateMusicUI();
        } else {
            playMusicStation(state.currentStationIdx);
        }
    }

    if (btnMusicPlay) btnMusicPlay.addEventListener("click", toggleMusic);
    if (btnMusicNext) btnMusicNext.addEventListener("click", () => playMusicStation(state.currentStationIdx + 1));
    if (btnMusicPrev) btnMusicPrev.addEventListener("click", () => playMusicStation(state.currentStationIdx - 1));
    if (musicVolumeSlider) {
        musicVolumeSlider.addEventListener("input", (e) => {
            state.musicVolume = parseFloat(e.target.value);
            musicAudio.volume = state.musicVolume;
            if (synthGain && synthContext) {
                synthGain.gain.setValueAtTime(state.musicVolume * 0.25, synthContext.currentTime);
            }
        });
    }

    // YouTube Stream Form Handler
    const ytSearchForm = document.getElementById("yt-search-form");
    const ytSearchInput = document.getElementById("yt-search-input");
    if (ytSearchForm && ytSearchInput) {
        ytSearchForm.addEventListener("submit", (e) => {
            e.preventDefault();
            const query = ytSearchInput.value.trim();
            if (query) {
                executeGoal(`play ${query} on youtube`);
                ytSearchInput.value = "";
            }
        });
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 6. In-Browser Neural Voice: Speaker mute + single-invocation lock
    // ─────────────────────────────────────────────────────────────────────────
    let currentSpeechAudio = null;
    let lastSpokenText = "";
    let lastSpokenTime = 0;
    let micGeneration = 0;
    let commandInFlight = false;
    // The dashboard's server-side clap session owns local microphone capture.
    // Keep the browser Web Speech listener from racing it or transcribing the
    // server-side TTS response; manual mic toggling can re-enable that optional
    // browser listener outside a clap conversation.
    let browserRecognitionSuppressed = false;

    function persistAudioPrefs() {
        try {
            localStorage.setItem(LS_SPEAKER, state.voiceEnabled ? "1" : "0");
            localStorage.setItem(LS_MIC, state.handsFree ? "1" : "0");
        } catch (e) { /* ignore */ }
    }

    function syncSpeakerUi() {
        if (!btnVoiceToggle) return;
        if (state.voiceEnabled) {
            btnVoiceToggle.classList.remove("muted");
            btnVoiceToggle.title = "DOOM speech enabled";
            btnVoiceToggle.setAttribute("aria-label", "DOOM speech enabled");
            btnVoiceToggle.setAttribute("aria-pressed", "true");
        } else {
            btnVoiceToggle.classList.add("muted");
            btnVoiceToggle.title = "DOOM speech muted";
            btnVoiceToggle.setAttribute("aria-label", "DOOM speech muted");
            btnVoiceToggle.setAttribute("aria-pressed", "false");
        }
    }

    function syncMicUi() {
        const listening = !!state.handsFree;
        if (btnMicToggle) {
            if (listening) {
                btnMicToggle.classList.remove("muted");
                btnMicToggle.classList.add("active-listen");
                btnMicToggle.title = "DOOM hands-free listening enabled";
                btnMicToggle.setAttribute("aria-label", "DOOM hands-free listening enabled");
                btnMicToggle.setAttribute("aria-pressed", "true");
            } else {
                btnMicToggle.classList.add("muted");
                btnMicToggle.classList.remove("active-listen");
                btnMicToggle.title = "DOOM hands-free listening disabled";
                btnMicToggle.setAttribute("aria-label", "DOOM hands-free listening disabled");
                btnMicToggle.setAttribute("aria-pressed", "false");
            }
        }
        if (btnHandsfreeToggle) {
            if (listening) {
                btnHandsfreeToggle.classList.add("active");
                handsfreeIcon.textContent = "🎙️";
                handsfreeLabel.textContent = "HANDS-FREE ON";
            } else {
                btnHandsfreeToggle.classList.remove("active");
                handsfreeIcon.textContent = "🔇";
                handsfreeLabel.textContent = "HANDS-FREE OFF";
            }
        }
        if (responseMeta && !listening && state.coreState === "IDLE") {
            responseMeta.textContent = "Ready (listening off)";
        }
    }

    function setSpeakerEnabled(on) {
        state.voiceEnabled = !!on;
        persistAudioPrefs();
        syncSpeakerUi();
        syncVoiceMute();                                   // server mirror (also stops anything being spoken when muting)
        if (!state.voiceEnabled) {
            if (speechPollTimer) { clearTimeout(speechPollTimer); speechPollTimer = null; }
            if (state.coreState === "SPEAKING") {
                state.coreState = "IDLE";
                if (coreStateText) coreStateText.textContent = "DOOM ONLINE";
            }
            setVoiceNote("Voice output muted. Text only.", "info");
        } else {
            setVoiceNote("Voice output on.", "ok");
        }
    }

    // The MIC switch governs EVERY microphone listener: the browser's speech recognition and the server's clap sensor.
    function syncClapSensor() {
        try {
            fetch("/api/clap/enabled", {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ enabled: !!state.handsFree })
            }).catch(() => {});
        } catch (e) {}
    }

    function setMicEnabled(on) {
        micGeneration += 1;
        state.handsFree = !!on;
        browserRecognitionSuppressed = false;
        persistAudioPrefs();
        syncMicUi();
        syncClapSensor();
        if (!recognition) return;
        if (!state.handsFree) {
            try { recognition.stop(); } catch (e) {}
            state.isRecording = false;
            if (btnMic) btnMic.classList.remove("recording");
            if (termStatusIndicator) {
                termStatusIndicator.textContent = "";
                termStatusIndicator.classList.remove("active");
            }
        } else if (state.coreState !== "SPEAKING" && state.coreState !== "EXECUTING") {
            try { recognition.start(); } catch (e) {}
        }
    }

    let speechPollTimer = null;

    function setVoiceNote(msg, tone) {
        const el = document.getElementById("voice-status");
        if (!el) return;
        el.textContent = msg || "";
        el.setAttribute("data-tone", tone || "info");
    }

    async function syncVoiceMute() {
        // The browser holds the owner's choice; the server only mirrors it (never un-mutes on its own).
        try {
            await fetch("/api/voice/mute", {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ muted: !state.voiceEnabled })
            });
        } catch (e) { /* offline: text still works */ }
    }

    function finishSpeech() {
        if (speechPollTimer) { clearTimeout(speechPollTimer); speechPollTimer = null; }
        if (state.coreState === "SPEAKING") {
            state.coreState = "IDLE";
            if (coreStateText) coreStateText.textContent = "DOOM ONLINE";
        }
        if (state.musicPlaying) {
            musicAudio.volume = state.musicVolume;
            if (synthGain && synthContext) {
                synthGain.gain.setValueAtTime(state.musicVolume * 0.25, synthContext.currentTime);
            }
        }
        // Resume hands-free listening only AFTER DOOM stopped talking (the mic must not hear DOOM).
        if (state.handsFree && recognition && !commandInFlight && !browserRecognitionSuppressed) {
            try { recognition.start(); } catch (e) {}
        }
    }

    function explainVoiceOutcome(o) {
        const reason = (o && o.reason) ? " (" + o.reason + ")" : "";
        switch (o && o.status) {
            case "UNAVAILABLE_LANGUAGE": return "Local speech is unavailable for " + (o.language || "this language") + ". Text is shown instead.";
            case "UNAVAILABLE": return "Voice unavailable: no local speech engine is ready" + reason + ". Text is shown instead.";
            case "ERROR": return "Voice error" + reason + ". Text is shown instead.";
            default: return "Voice did not start (" + ((o && o.status) || "unknown") + "). Text is shown instead.";
        }
    }

    let lastAudioStatus = "";
    let currentSpokenText = "";

    // The newest request owns the floor: cut whatever DOOM is saying the moment the owner clicks, types or speaks.
    function stopSpeechNow() {
        lastSpokenText = ""; lastSpokenTime = 0; currentSpokenText = "";
        if (speechPollTimer) { clearTimeout(speechPollTimer); speechPollTimer = null; }
        try {
            fetch("/api/voice/stop", { method: "POST" }).catch(() => {});
        } catch (e) {}
        if (state.coreState === "SPEAKING") finishSpeech();
    }

    // True when what the mic heard is (mostly) DOOM's own current speech coming back through the speakers.
    function isEchoOfSpeech(transcript, spoken) {
        const words = s => String(s || "").toLowerCase().replace(/[^a-z0-9\s]/g, " ").split(/\s+/).filter(Boolean);
        const heard = words(transcript);
        if (!heard.length) return true;
        const said = new Set(words(spoken));
        const hits = heard.filter(w => said.has(w)).length;
        return hits / heard.length >= 0.5;
    }

    function pollSpeechUntilSilent() {
        const startedAt = Date.now();
        let started = false;
        const tick = async () => {
            let speaking = false;
            try {
                const res = await fetch("/api/voice/state");
                const data = await res.json();
                speaking = !!data.speaking;
                lastAudioStatus = String(data.audio_status || "");
                if (data.muted) { finishSpeech(); return; }
            } catch (e) { finishSpeech(); return; }
            if (speaking) started = true;
            if (started && !speaking && lastAudioStatus === "FAILED") {
                setVoiceNote("Voice error: the local speech engine failed to speak. Text is shown instead.", "warn");
            }
            const waited = Date.now() - startedAt;
            if ((started && !speaking) || (!started && waited > 2500) || waited > 120000) { finishSpeech(); return; }
            speechPollTimer = setTimeout(tick, 350);
        };
        speechPollTimer = setTimeout(tick, 250);
    }

    // Speak a finished assistant response through the V9 voice (server side, local). Muted = text only, by design.
    async function speakText(text, lang = null) {
        if (!state.voiceEnabled || !text) return;          // muted (or nothing to say): text only

        const clean = String(text).replace(/[*#_`~]/g, "").slice(0, 2000).trim();
        const now = Date.now();
        // Deduplication: the same message is not spoken twice within 6 seconds
        if (lastSpokenText === clean && now - lastSpokenTime < 6000) {
            return { status: "DUPLICATE" };
        }
        lastSpokenText = clean;
        lastSpokenTime = now;

        if (state.musicPlaying) {
            musicAudio.volume = Math.min(state.musicVolume * 0.15, 0.15);
            if (synthGain && synthContext) {
                synthGain.gain.setValueAtTime(state.musicVolume * 0.05, synthContext.currentTime);
            }
        }
        if (speechPollTimer) { clearTimeout(speechPollTimer); speechPollTimer = null; }
        state.coreState = "SPEAKING";
        if (coreStateText) coreStateText.textContent = "DOOM SPEAKING";
        currentSpokenText = clean;                          // lets the mic tell DOOM's own voice (echo) from the owner's

        let outcome;
        try {
            const res = await fetch("/api/voice/speak", {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ text: clean, lang: lang })
            });
            outcome = await res.json().catch(() => ({}));
            if (!res.ok) outcome = { status: "ERROR", reason: "HTTP_" + res.status };
        } catch (e) {
            outcome = { status: "ERROR", reason: "NETWORK" };
        }
        if (outcome.status === "QUEUED") {
            setVoiceNote("", "info");
            pollSpeechUntilSilent();
        } else {
            finishSpeech();
            if (outcome.status === "MUTED" || outcome.status === "DUPLICATE" || outcome.status === "EMPTY") {
                setVoiceNote(outcome.status === "MUTED" ? "Voice output muted. Text only." : "", "info");
            } else {
                setVoiceNote(explainVoiceOutcome(outcome), "warn");       // a playback failure is never silent
            }
        }
        return outcome;
    }

    syncSpeakerUi();
    syncMicUi();
    syncVoiceMute();
    syncClapSensor();

    async function syncVoiceLanguage() {
        if (!voiceLanguage) return;
        try {
            const res = await fetch("/api/voice/language");
            const data = await res.json();
            if (res.ok && data && ["auto", "en", "hi", "mr"].includes(data.language)) {
                voiceLanguage.value = data.language;
            }
        } catch (e) { /* Voice language defaults to Auto when the dashboard is unavailable. */ }
    }
    if (voiceLanguage) {
        voiceLanguage.addEventListener("change", async () => {
            const selected = voiceLanguage.value;
            try {
                // The capture hint is owner-controlled dashboard state.  Keep
                // the existing authenticated boundary rather than silently
                // downgrading this POST to a public preference write.
                const meta = await getAskMeta();
                if (!meta.csrf) throw new Error("ASK session required");
                const res = await fetchSameOrigin("/api/voice/language", {
                    method: "POST", headers: { "Content-Type": "application/json", "X-DOOM-CSRF": meta.csrf },
                    body: JSON.stringify({ language: selected })
                });
                const data = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(data.detail || "language update failed");
            } catch (e) {
                setVoiceNote("Voice language could not be updated. Auto-detect remains active.", "warn");
                await syncVoiceLanguage();
            }
        });
        syncVoiceLanguage();
    }

    if (btnVoiceToggle) {
        btnVoiceToggle.addEventListener("click", () => {
            setSpeakerEnabled(!state.voiceEnabled);
        });
    }

    if (btnMicToggle) {
        btnMicToggle.addEventListener("click", () => {
            setMicEnabled(!state.handsFree);
        });
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 7. Speech-to-Text: Continuous Hands-Free Listening & Music Voice Commands
    // ─────────────────────────────────────────────────────────────────────────
    let recognition = null;
    if ("webkitSpeechRecognition" in window || "SpeechRecognition" in window) {
        const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
        recognition = new SpeechRec();
        recognition.continuous = true;
        recognition.interimResults = false;
        recognition.lang = "en-US";

        recognition.onstart = () => {
            if (!state.handsFree || browserRecognitionSuppressed) {
                try { recognition.stop(); } catch (e) {}
                return;
            }
            state.isRecording = true;
            if (btnMic) btnMic.classList.add("recording");
            if (termStatusIndicator) {
                termStatusIndicator.textContent = "";
                termStatusIndicator.classList.add("active");
            }
            if (responseMeta) responseMeta.textContent = "Listening (hands-free)...";
        };

        recognition.onresult = (event) => {
            const genAtCallback = micGeneration;
            if (!state.handsFree || browserRecognitionSuppressed) return;
            if (genAtCallback !== micGeneration) return; // late callback after mute
            if (state.coreState === "EXECUTING" || commandInFlight) {
                console.log("[DOOM VOICE] Ignoring speech while busy/executing.");
                setVoiceNote("Voice input ignored: DOOM is busy (state " + state.coreState + ").", "info");
                return;
            }
            if (state.coreState === "SPEAKING") {
                // Barge-in: the owner speaking over DOOM interrupts it, unless the mic only heard DOOM itself.
                const heardNow = event.results[event.results.length - 1][0].transcript.trim();
                if (isEchoOfSpeech(heardNow, currentSpokenText)) {
                    console.log("[DOOM VOICE] Ignoring echo of DOOM's own speech.");
                    return;
                }
                stopSpeechNow();
            }

            const lastResultIndex = event.results.length - 1;
            const transcript = event.results[lastResultIndex][0].transcript.trim();
            console.log("[DOOM VOICE] Heard:", transcript);
            if (transcript) setVoiceNote("Heard: " + transcript.slice(0, 120), "info");

            if (!transcript) return;
            if (!state.handsFree || genAtCallback !== micGeneration) return;

            const lower = transcript.toLowerCase();

            // Music Voice Controls
            if (lower.includes("play music") || lower.includes("start music") || lower.includes("play synthwave")) {
                playMusicStation(0);
                speakText("Engaging Cyberpunk Synthwave focus stream, Sir Sujal.");
                return;
            } else if (lower.includes("play lofi") || lower.includes("play lo-fi") || lower.includes("chill music")) {
                playMusicStation(1);
                speakText("Switching to Lo-Fi coding stream.");
                return;
            } else if (lower.includes("pause music") || lower.includes("stop music") || lower.includes("mute music")) {
                if (state.musicPlaying) toggleMusic();
                speakText("Music paused, standing by.");
                return;
            } else if (lower.includes("next music") || lower.includes("next song") || lower.includes("next track") || lower.includes("next station")) {
                playMusicStation(state.currentStationIdx + 1);
                return;
            }

            // Workstation Macros
            if (lower.includes("code mode") || lower === "code") {
                triggerWorkstationMode("code");
            } else if (lower.includes("daily briefing") || lower.includes("morning briefing") || lower.includes("briefing")) {
                triggerWorkstationMode("briefing");
            } else if (lower.includes("standup") || lower.includes("stand up") || lower.includes("status report")) {
                triggerWorkstationMode("standup");
            } else if (lower.includes("lockdown") || lower.includes("lock workstation") || lower.includes("lock screen")) {
                triggerWorkstationMode("lockdown");
            } else if (lower.includes("screen eye") || lower.includes("look at screen") || lower.includes("analyze screen")) {
                triggerWorkstationMode("vision");
            } else {
                let cleanPrompt = transcript;
                for (const w of ["hey doom", "hello doom", "ok doom", "doom"]) {
                    if (lower.startsWith(w)) {
                        cleanPrompt = transcript.slice(w.length).trim().replace(/^[,:]\s*/, "");
                        break;
                    }
                }
                if (cleanPrompt) {
                    // Do not interrupt a manually composed draft with browser speech.
                    const typing = document.activeElement === commandInput
                        && commandInput
                        && commandInput.value
                        && commandInput.value.trim()
                        && commandInput.value.trim() !== cleanPrompt;
                    if (typing) {
                        console.log("[DOOM VOICE] Ignoring speech while typed input is active.");
                        return;
                    }
                    if (!state.handsFree || genAtCallback !== micGeneration) return;
                    // Voice transcripts belong in the read-only response history, never in the
                    // manual command field.  Do not let executeGoal's normal manual-submit
                    // cleanup erase a draft that was typed while hands-free mode was active.
                    recordAssistantResponse("voice transcript", cleanPrompt, "info");
                    executeGoal(cleanPrompt, { clearInput: false });
                }
            }
        };

        recognition.onerror = (e) => {
            console.warn("Speech recognition error:", e.error);
            // Voice INPUT failures must be visible (they were console-only): a blocked microphone or an unreachable
            // browser speech service looks exactly like "DOOM does not hear me".
            const code = String((e && e.error) || "unknown");
            const why = {
                "not-allowed": "Microphone blocked: allow microphone access for this page in the browser, then reload.",
                "service-not-allowed": "This browser does not allow speech recognition for this page.",
                "audio-capture": "No microphone was found or it is in use by another app.",
                "network": "The browser's speech-recognition service is unreachable (it needs an internet connection)."
            }[code];
            if (why) setVoiceNote("Voice input: " + why, "warn");
            else if (code !== "no-speech" && code !== "aborted") setVoiceNote("Voice input error: " + code, "warn");
        };

        recognition.onend = () => {
            if (state.handsFree && !browserRecognitionSuppressed && state.coreState !== "EXECUTING") {
                try { recognition.start(); } catch (err) {}
            } else {
                state.isRecording = false;
                if (btnMic) btnMic.classList.remove("recording");
                if (termStatusIndicator) {
                    termStatusIndicator.textContent = "";
                    termStatusIndicator.classList.remove("active");
                }
                if (responseMeta && state.handsFree && !browserRecognitionSuppressed) responseMeta.textContent = "Ready";
                else if (responseMeta && !state.handsFree) responseMeta.textContent = "Ready (listening off)";
            }
        };

        const startHandsFree = () => {
            if (state.handsFree && !browserRecognitionSuppressed && !state.isRecording) {
                try { recognition.start(); } catch (e) {}
            }
            window.removeEventListener("click", startHandsFree);
            window.removeEventListener("keydown", startHandsFree);
        };
        window.addEventListener("click", startHandsFree);
        window.addEventListener("keydown", startHandsFree);
    }

    if (btnHandsfreeToggle) {
        btnHandsfreeToggle.addEventListener("click", () => {
            setMicEnabled(!state.handsFree);
        });
    }

    if (btnMic) {
        btnMic.addEventListener("click", () => {
            if (!recognition) {
                alert("Speech recognition is not supported in this browser. Please use Chrome or Edge.");
                return;
            }
            if (!state.handsFree) {
                // Header MIC OFF gates all speech input, including push-to-talk.
                return;
            }
            if (state.isRecording) {
                recognition.stop();
            } else {
                recognition.start();
            }
        });
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 8. Workstation Modes (Debounced Click & Voice Handler)
    // ─────────────────────────────────────────────────────────────────────────
    let isModeExecuting = false;

    function showMacroResult(mode, text, tone) {
        const box = document.getElementById("macro-result");
        const body = document.getElementById("macro-result-body");
        const title = document.getElementById("macro-result-title");
        if (!box || !body) return;
        box.hidden = false;
        box.setAttribute("data-tone", tone || "ok");
        if (title) title.textContent = (mode ? mode.toUpperCase() : "ACTION") + " · " + new Date().toLocaleTimeString();
        body.textContent = text;
    }

    async function triggerWorkstationMode(mode) {
        if (!mode) return;
        if (isModeExecuting) {
            showMacroResult(mode, "Another action is still running. Please wait for it to finish.", "warn");
            return;
        }
        isModeExecuting = true;
        stopSpeechNow();                                    // a new action silences the previous answer immediately
        state.coreState = "EXECUTING";
        coreStateText.textContent = `MODE: ${mode.toUpperCase()}`;
        responseMeta.textContent = `Executing ${mode.toUpperCase()} mode...`;
        responseContent.textContent = "⚙️ Executing workstation commands and logging to PostgreSQL...";
        showMacroResult(mode, "Working…", "info");

        let finalText = "";
        try {
            const res = await fetch(`/api/modes/${mode}`, { method: "POST" });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                const why = data.detail || data.error || ("HTTP " + res.status);
                finalText = `${mode.toUpperCase()} could not run: ${why}`;
                responseContent.textContent = finalText;
                responseMeta.textContent = `Mode ${mode.toUpperCase()} failed`;
                showMacroResult(mode, finalText, "warn");
                recordAssistantResponse(`mode:${mode}`, finalText, "error");
            } else {
                finalText = (data.response && String(data.response).trim()) || `${mode.toUpperCase()} completed with no output.`;
                responseContent.textContent = finalText;
                responseMeta.textContent = `Mode ${mode.toUpperCase()} active`;
                showMacroResult(mode, finalText, data.success === false ? "warn" : "ok");
                recordAssistantResponse(`mode:${mode}`, finalText, data.success === false ? "error" : "ok");
                speakText(finalText);
            }
            refreshAuditLogs();
            refreshEpisodes();
        } catch (err) {
            finalText = `Mode error: ${err.message}`;
            responseContent.textContent = finalText;
            showMacroResult(mode, finalText, "warn");
            recordAssistantResponse(`mode:${mode}`, finalText, "error");
        } finally {
            isModeExecuting = false;
            if (state.coreState !== "SPEAKING") {
                state.coreState = "IDLE";
                coreStateText.textContent = "DOOM ONLINE";
            }
        }
    }

    // Root cause of "System Briefing does nothing": the buttons are .macro-btn but this handler was bound to .mode-btn, so
    // no click ever reached the backend. Read-only report modes run; modes that run system commands stay disabled
    // (shell / computer control are OFF) and say so on screen instead of silently doing nothing.
    const READ_ONLY_MODES = new Set(["briefing", "standup"]);
    document.querySelectorAll(".macro-btn, .mode-btn").forEach(btn => {
        btn.addEventListener("click", () => {
            const mode = btn.getAttribute("data-mode");
            if (READ_ONLY_MODES.has(mode)) {
                triggerWorkstationMode(mode);
            } else {
                const msg = (mode || "This action") + " runs system commands, which are switched off in this build "
                    + "(shell and computer control are OFF). Nothing was started.";
                showMacroResult(mode, msg, "warn");
                recordAssistantResponse("mode:" + mode, msg, "error");
            }
        });
    });

    // Phase 5 (DOOM UI) cleanup: the Morning Routine Scheduler's trigger button
    // (#btn-schedule-briefing / #schedule-time-label) does not exist anywhere in the current
    // index.html -- this handler was permanently dead code, unreachable by the owner. It also
    // claimed "DOOM will awaken and brief you automatically," which was never true: nothing in
    // the backend (dashboard/server.py, doom.py) ever reads SCHEDULED_BRIEFING_TIME and acts on
    // it; only the setting's GET/POST storage exists. Removed rather than fixed-in-place, since
    // there is no reachable UI left for it to serve. The scheduler stays disabled, per
    // instruction; building a real trigger would mean a background check loop, which is new
    // scheduling/monitoring and needs separate authorization.

    // ─────────────────────────────────────────────────────────────────────────
    // 10. Iron Man Webcam Hand Gesture Vision Sensor (Speech-Aware)
    // ─────────────────────────────────────────────────────────────────────────
    let videoStream = null;
    let gestureInterval = null;
    let lastFrameData = null;
    let lastGestureTime = 0;

    const tabOrder = ["tab-audit", "tab-episodes", "tab-facts", "tab-agent-studio", "tab-profile"];

    function cycleTab(direction = 1) {
        const activeIdx = tabOrder.indexOf(state.activeTab);
        const nextIdx = (activeIdx + direction + tabOrder.length) % tabOrder.length;
        const nextTabId = tabOrder[nextIdx];
        const tabBtn = document.querySelector(`.tab-btn[data-tab="${nextTabId}"]`);
        if (tabBtn) tabBtn.click();
    }

    async function toggleGestureSensor() {
        state.gestureActive = !state.gestureActive;

        if (state.gestureActive) {
            gestureHudOverlay.style.display = "flex";
            btnGestureToggle.classList.add("active");

            try {
                videoStream = await navigator.mediaDevices.getUserMedia({ video: { width: 320, height: 240 } });
                gestureVideo.srcObject = videoStream;
                gestureStatusPill.textContent = "VISION SENSOR ACTIVE";
                gestureStatusPill.style.color = "var(--neon-green)";

                const ctx = gestureCanvas.getContext("2d");

                gestureInterval = setInterval(() => {
                    // Ignore gestures completely while DOOM is speaking or executing
                    if (!gestureVideo.videoWidth || state.coreState === "SPEAKING" || state.coreState === "EXECUTING" || isModeExecuting) {
                        return;
                    }

                    ctx.drawImage(gestureVideo, 0, 0, 320, 240);
                    const frame = ctx.getImageData(0, 0, 320, 240);

                    if (lastFrameData) {
                        let leftDiff = 0;
                        let rightDiff = 0;
                        let centerDiff = 0;

                        for (let i = 0; i < frame.data.length; i += 16) {
                            const diff = Math.abs(frame.data[i] - lastFrameData.data[i]);
                            if (diff > 45) {
                                const pixelIdx = i / 4;
                                const x = pixelIdx % 320;
                                if (x < 100) leftDiff++;
                                else if (x > 220) rightDiff++;
                                else centerDiff++;
                            }
                        }

                        const now = Date.now();
                        // 3.5 second cooldown between gesture triggers
                        if (now - lastGestureTime > 3500) {
                            if (leftDiff > 65 && rightDiff < 25) {
                                gestureStatusPill.textContent = "🖐️ GESTURE: SWIPE LEFT";
                                cycleTab(-1);
                                lastGestureTime = now;
                            } else if (rightDiff > 65 && leftDiff < 25) {
                                gestureStatusPill.textContent = "🖐️ GESTURE: SWIPE RIGHT";
                                cycleTab(1);
                                lastGestureTime = now;
                            } else if (centerDiff > 180) {
                                gestureStatusPill.textContent = "🖐️ GESTURE: PALM DETECTED";
                                triggerWorkstationMode("briefing");
                                lastGestureTime = now;
                            }
                        }
                    }
                    lastFrameData = frame;
                }, 120);

            } catch (err) {
                alert(`Camera access denied or unavailable: ${err.message}`);
                state.gestureActive = false;
                gestureHudOverlay.style.display = "none";
                btnGestureToggle.classList.remove("active");
            }
        } else {
            gestureHudOverlay.style.display = "none";
            btnGestureToggle.classList.remove("active");
            if (gestureInterval) {
                clearInterval(gestureInterval);
                gestureInterval = null;
            }
            if (videoStream) {
                videoStream.getTracks().forEach(t => t.stop());
                videoStream = null;
            }
        }
    }

    if (btnGestureToggle) btnGestureToggle.addEventListener("click", toggleGestureSensor);
    if (btnCloseGesture) btnCloseGesture.addEventListener("click", toggleGestureSensor);

    // ─────────────────────────────────────────────────────────────────────────
    // 11. WebSocket Client: Real-Time Telemetry, Sentinel & Morning Routine
    // ─────────────────────────────────────────────────────────────────────────
    // ASK UX fix: the telemetry WebSocket is gated by the exact same session as everything
    // else (core/v14/http_boundary.py's SecurityBoundaryMiddleware) -- attempting it, and
    // blindly retrying every 3s forever, while genuinely unauthenticated produced the observed
    // "WebSocket /ws/telemetry -> 403 Forbidden, repeated" log pattern and an endless
    // "Reconnecting..." label that was never going to resolve on its own. getAskMeta() (a plain
    // HTTP call with a real, reliable status code) is checked FIRST, before ever opening the
    // socket or scheduling a retry -- unlike the WS close event, which core/v14/http_boundary.py's
    // _deny() forces every browser to collapse to a generic code-1006 handshake failure
    // (verified in V14.10.1; still true, not re-litigated here).
    let wsLockedListenerArmed = false;
    let currentWs = null;
    document.addEventListener("doom:ask-locked", () => {
        // Requirement: after expiry/revocation, stop protected polling and close authenticated
        // connections -- rather than letting a still-open socket sit idle until it happens to
        // drop on its own. Closing it drives the existing ws.onclose path, which re-checks auth
        // and correctly lands on "Session locked" instead of a blind reconnect attempt.
        if (currentWs && currentWs.readyState === WebSocket.OPEN) currentWs.close();
    });
    function showSessionLocked() {
        state.wsConnected = false;
        const wsDot = document.getElementById("ws-status-dot");
        const wsLabel = document.getElementById("ws-status-label");
        if (wsDot) wsDot.classList.add("disconnected");
        if (wsLabel) wsLabel.textContent = "Session locked";
        const stateText = document.getElementById("core-state-text");
        const subText = document.getElementById("core-sub-text");
        if (stateText) stateText.textContent = "DOOM LOCKED";
        if (subText) subText.textContent = "Unlock ASK to connect.";
        if (!wsLockedListenerArmed) {
            wsLockedListenerArmed = true;
            document.addEventListener("doom:ask-unlocked", () => {
                wsLockedListenerArmed = false;
                initWebSocket();
            }, { once: true });
        }
    }

    async function initWebSocket() {
        const wsLabelEl = document.getElementById("ws-status-label");
        if (wsLabelEl && wsLabelEl.textContent !== "Online") wsLabelEl.textContent = "Checking session…";
        const meta = await getAskMeta();
        if (!meta.authed) {
            showSessionLocked();
            return; // no blind retry while genuinely locked -- doom:ask-unlocked restarts this
        }
        const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
        const wsUrl = `${protocol}//${window.location.host}/ws/telemetry`;
        const ws = new WebSocket(wsUrl);
        currentWs = ws;

        ws.onopen = () => {
            state.wsConnected = true;
            console.log("[DOOM HUD] WebSocket Connected to Telemetry Stream");
            const wsDot = document.getElementById("ws-status-dot");
            const wsLabel = document.getElementById("ws-status-label");
            if (wsDot) wsDot.classList.remove("disconnected");
            if (wsLabel) wsLabel.textContent = "Online";
            // Connected, but no doom_state has arrived yet this connection -- "awaiting" is the
            // truthful word for this specific instant, not yet re-claiming a live execution state
            // (the first telemetry_update message corrects this within ~1.5s if there's more to say).
            if (state.coreState !== "SPEAKING" && state.coreState !== "EXECUTING") {
                const stateText = document.getElementById("core-state-text");
                const subText = document.getElementById("core-sub-text");
                if (stateText) stateText.textContent = "DOOM ONLINE";
                if (subText) subText.textContent = "Awaiting command";
            }
        };

        ws.onmessage = (event) => {
            try {
                const msg = JSON.parse(event.data);
                if (msg.type === "telemetry_update" && msg.data) {
                    handleTelemetryUpdate(msg.data);

                    // Update Home minimal health indicator
                    const healthText = document.getElementById("home-health-text");
                    if (healthText) {
                        healthText.textContent = `SYSTEM HEALTHY // CPU: ${Math.round(msg.data.cpu_percent || 0)}% • RAM: ${Math.round(msg.data.memory_percent || 0)}%`;
                    }

                    // Handle unified DOOM State Machine
                    if (msg.doom_state) {
                        state.coreState = msg.doom_state.state;
                        const stateText = document.getElementById("core-state-text");
                        if (stateText) stateText.textContent = `DOOM ${msg.doom_state.state}`;
                        const subText = document.getElementById("core-sub-text");
                        if (subText) subText.textContent = msg.doom_state.message || "AWAITING COMMAND";
                    }

                    // Handle Active Autonomous Task updates
                    const taskCard = document.getElementById("home-active-task-card");
                    if (msg.active_task) {
                        if (taskCard) {
                            taskCard.style.display = "block";
                            const pctEl = document.getElementById("home-task-pct");
                            const fillEl = document.getElementById("home-task-progress-fill");
                            const goalEl = document.getElementById("home-task-goal");
                            const listEl = document.getElementById("home-task-steps-checklist");

                            if (pctEl) pctEl.textContent = `${msg.active_task.progress}%`;
                            if (fillEl) fillEl.style.width = `${msg.active_task.progress}%`;
                            if (goalEl) goalEl.textContent = msg.active_task.goal;
                            if (listEl && msg.active_task.steps) {
                                listEl.innerHTML = msg.active_task.steps.map(s => {
                                    const icon = s.status === "completed" ? "✓" : (s.status === "active" ? "◉" : "○");
                                    return `<li class="task-step-item ${s.status}"><span>${icon}</span> <span>${s.description}</span></li>`;
                                }).join("");
                            }
                        }
                    } else if (taskCard) {
                        taskCard.style.display = "none";
                    }

                    // Phase 4 (DOOM UI): the Sentinel Watchdog (CPU/RAM threshold check, computed
                    // fresh every ~1.5s tick in /ws/telemetry) is a real, already-active production
                    // alert -- but this handler only ever showed the banner, never hid it once the
                    // condition resolved. A CPU spike that lasted one tick stayed displayed as an
                    // ongoing critical alert indefinitely (until a manual Dismiss click), which is
                    // exactly the kind of stale/false status this project's truthfulness rules
                    // apply to. Now mirrors the live condition each tick, both ways.
                    if (sentinelBanner) {
                        if (msg.sentinel_alert) {
                            sentinelMsg.textContent = `SENTINEL ALERT [${msg.sentinel_alert.level}]: ${msg.sentinel_alert.msg}`;
                            sentinelBanner.style.display = "flex";
                        } else {
                            sentinelBanner.style.display = "none";
                        }
                    }
                } else if (msg.type === "scheduled_briefing") {
                    speakText(msg.response || "Morning protocol initiated, Sir Sujal.");
                } else if (msg.type === "clap_detected") {
                    browserRecognitionSuppressed = true;
                    if (recognition) {
                        try { recognition.stop(); } catch (e) {}
                    }
                    console.log("[DOOM HUD] 👏 Acoustic clap detected!");
                    state.coreState = "EXECUTING";
                    coreStateText.textContent = "DOOM ONLINE";
                    if (termStatusIndicator) {
                        termStatusIndicator.textContent = "";
                        termStatusIndicator.classList.add("active");
                    }
                    responseMeta.textContent = `Online // ${msg.timestamp}`;
                    responseContent.textContent = "DOOM is online. At your service, Sir. Listening for command...";
                    if (btnClapToggle) btnClapToggle.classList.add("recording");
                } else if (msg.type === "clap_command") {
                    console.log("[DOOM HUD] Command received:", msg.command);
                    // Server-side clap/STT is authoritative for hands-free sessions.  Keep its
                    // recognized speech in the read-only history; #command-input is reserved
                    // exclusively for text the owner types.
                    const language = String(msg.language || "unknown").toUpperCase();
                    recordAssistantResponse("voice transcript", `[${language}] ${msg.command}`, "info");
                    responseMeta.textContent = `Command Recognized [${language}]: "${msg.command}"`;
                    responseContent.textContent = `Processing: "${msg.command}"...`;
                    if (msg.speech_available === false) {
                        setVoiceNote(`Local speech is unavailable for ${language}. Text response will be shown.`, "info");
                    }
                } else if (msg.type === "voice_listening") {
                    state.coreState = "LISTENING";
                    coreStateText.textContent = "LISTENING";
                    responseMeta.textContent = `Listening // ${msg.timestamp}`;
                } else if (msg.type === "voice_thinking") {
                    state.coreState = "THINKING";
                    coreStateText.textContent = "THINKING";
                    responseMeta.textContent = `Thinking // ${msg.timestamp}`;
                } else if (msg.type === "voice_speaking") {
                    state.coreState = "SPEAKING";
                    coreStateText.textContent = "SPEAKING";
                    responseMeta.textContent = `Speaking // ${msg.timestamp}`;
                } else if (msg.type === "clap_standby") {
                    if (btnClapToggle) btnClapToggle.classList.remove("recording");
                    state.coreState = "IDLE";
                    coreStateText.textContent = "DOOM ONLINE";
                    if (termStatusIndicator) {
                        termStatusIndicator.textContent = "";
                        termStatusIndicator.classList.remove("active");
                    }
                    responseMeta.textContent = `Standby // ${msg.timestamp}`;
                    responseContent.textContent = "Standing by, Sir.";
                } else if (msg.type === "conversation_ended") {
                    if (btnClapToggle) btnClapToggle.classList.remove("recording");
                    state.coreState = "IDLE";
                    coreStateText.textContent = "DOOM ONLINE";
                    if (termStatusIndicator) {
                        termStatusIndicator.textContent = "";
                        termStatusIndicator.classList.remove("active");
                    }
                    responseMeta.textContent = `Conversation ended // ${msg.timestamp}`;
                    responseContent.textContent = "Hands-free conversation stopped. Clap sensor is standing by.";
                } else if (msg.type === "command_executed" || msg.type === "mode_triggered") {

                    if (btnClapToggle) btnClapToggle.classList.remove("recording");
                    if (msg.response) {
                        responseContent.textContent = msg.response;
                        responseMeta.textContent = `Completed // ${msg.timestamp}`;
                    }
                    refreshAuditLogs();
                    refreshEpisodes();
                }

            } catch (e) {
                console.error("[DOOM HUD] WS parse error:", e);
            }
        };

        ws.onclose = async () => {
            // V14.10.1: a close-code-based "ASK locked" distinction via event.code was verified,
            // live, NOT to work -- core/v14/http_boundary.py's _deny() closes before
            // websocket.accept(), which the WebSocket spec requires every browser to surface as a
            // generic failed-handshake close (code 1006) regardless of the server's intended code.
            // ASK UX fix: that doesn't block checking the REAL reason with a plain HTTP call
            // before deciding how to react -- a transient network blip (still authenticated)
            // should keep retrying as before; a session that is no longer valid (expired,
            // revoked, or the backend that answers this socket restarted and lost it) must stop
            // retrying and show the true reason instead of "Reconnecting..." forever.
            state.wsConnected = false;
            const stillAuthed = (await getAskMeta()).authed;
            if (!stillAuthed) {
                showSessionLocked();
                return;
            }
            const wsDot = document.getElementById("ws-status-dot");
            const wsLabel = document.getElementById("ws-status-label");
            if (wsDot) wsDot.classList.add("disconnected");
            if (wsLabel) wsLabel.textContent = "Reconnecting…";
            // V-UI fix: the center DOOM core previously kept showing its last (or default static
            // placeholder) "DOOM ONLINE" text indefinitely while disconnected, because only
            // ws.onmessage ever wrote to core-state-text/core-sub-text -- the center must never
            // claim online while the authoritative link (this same socket) is down. doom-ui.js's
            // syncCore() already dims the core visually from this same wsDot "disconnected" class;
            // this makes the TEXT inside it agree with that same signal, not just the styling.
            const stateText = document.getElementById("core-state-text");
            const subText = document.getElementById("core-sub-text");
            if (stateText) stateText.textContent = "DOOM OFFLINE";
            if (subText) subText.textContent = "Reconnecting to backend…";
            setTimeout(initWebSocket, 3000);
        };
    }
    initWebSocket();

    // Clap Sensor Calibration button handler (Optional manual tune)
    if (btnClapToggle) {
        btnClapToggle.addEventListener("click", async () => {
            clapLabel.textContent = "CALIBRATING...";
            try {
                const res = await fetch("/api/clap/calibrate", { method: "POST" });
                const data = await res.json();
                clapLabel.textContent = `CLAP ON (${data.threshold})`;
                responseMeta.textContent = `Calibrated // Threshold: ${data.threshold}`;
                responseContent.textContent = `Acoustic sensor calibrated with current room noise (Threshold = ${data.threshold}). Double-clap anytime to awaken DOOM.`;
            } catch (err) {
                clapLabel.textContent = "CLAP SENSOR ON";
                console.error("Clap calibration error:", err);
            }
        });
    }


    if (btnDismissAlert) {
        btnDismissAlert.addEventListener("click", () => {
            sentinelBanner.style.display = "none";
        });
    }

    function handleTelemetryUpdate(data) {
        updateGauge(cpuGaugeBar, cpuVal, data.cpu_percent);
        updateGauge(ramGaugeBar, ramVal, data.memory_percent);
        updateGauge(diskGaugeBar, diskVal, data.disk_percent);

        metricRamUsed.textContent = `${data.memory_used_gb} GB / ${data.memory_total_gb} GB`;
        metricDiskFree.textContent = `${data.disk_free_gb} GB Free`;
        metricProcesses.textContent = `${data.processes} ACTIVE`;
        metricNetwork.textContent = `${data.bytes_recv_mb} / ${data.bytes_sent_mb} MB`;

        if (data.uptime_formatted) {
            if (uptimeDisplay) uptimeDisplay.textContent = `Up ${data.uptime_formatted}`;
            // V-UI: also mirrored into the telemetry bar's UP chip, which stays visible at the
            // compact header widths where .clock-uptime itself is hidden (see style.css ~1480px).
            const tmUptimeVal = document.getElementById("tm-uptime-val");
            if (tmUptimeVal) tmUptimeVal.textContent = data.uptime_formatted;
        }

        state.telemetryHistory.cpu.push(data.cpu_percent || 0);
        state.telemetryHistory.cpu.shift();
        state.telemetryHistory.ram.push(data.memory_percent || 0);
        state.telemetryHistory.ram.shift();

        renderTelemetryChart();
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 12. Interactive Command Execution
    // ─────────────────────────────────────────────────────────────────────────
    const v8AskPanel = document.getElementById("v8-ask-approval");
    const v8AskBody = document.getElementById("v8-ask-body");
    const v8AskApprove = document.getElementById("v8-ask-approve");
    const v8AskCancel = document.getElementById("v8-ask-cancel");
    let v8PendingPlanId = "";
    let v8AskCsrf = "";

    function hideV8AskApproval() {
        v8PendingPlanId = "";
        if (v8AskPanel) v8AskPanel.hidden = true;
        if (v8AskBody) v8AskBody.textContent = "";
    }

    function showV8AskApproval(planId, display) {
        v8PendingPlanId = planId || "";
        if (!v8AskPanel || !v8AskBody) return;
        const action = (display && display.action) || "";
        const name = (display && display.name) || "";
        const control = (display && display.control_type) || "";
        const text = (display && display.text) || "";
        let lines = [action];
        if (name) lines.push(`Target: ${name}`);
        if (control) lines.push(`Type: ${control}`);
        if (action === "TYPE" && text) {
            lines.push(`Text: "${text}"`);
        }
        v8AskBody.textContent = lines.join("\n");
        v8AskPanel.hidden = false;
    }

    const v8AskStatus = document.getElementById("v8-ask-status");
    const v8AskUnlockForm = document.getElementById("v8-ask-unlock-form");
    const v8AskUnlockInput = document.getElementById("v8-ask-unlock");

    async function fetchSameOrigin(url, options) {
        const opts = options || {};
        opts.credentials = "same-origin";
        return fetch(url, opts);
    }

    // Public, prompts-disabled conversation has no ASK cookie. Scope its
    // bounded context to this browser tab, never to the old shared dashboard
    // key. This is correlation only; it is not authentication.
    let publicConversationIdCache = "";

    function publicConversationId() {
        const key = "doom.publicConversationId.v1";
        if (/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(publicConversationIdCache)) {
            return publicConversationIdCache;
        }
        try {
            const existing = sessionStorage.getItem(key);
            if (/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(existing || "")) {
                publicConversationIdCache = existing;
                return publicConversationIdCache;
            }
        } catch (_err) {
            // Storage can be disabled (private/sandboxed browser contexts). The
            // page-local cache below still preserves this tab's conversation.
        }
        publicConversationIdCache = (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function")
            ? crypto.randomUUID()
            : "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
                const n = Math.floor(Math.random() * 16);
                return (c === "x" ? n : ((n & 0x3) | 0x8)).toString(16);
            });
        try { sessionStorage.setItem(key, publicConversationIdCache); } catch (_err) {}
        return publicConversationIdCache;
    }

    async function getPublicV8Enabled() {
        try {
            const res = await fetchSameOrigin("/api/status");
            if (!res.ok) return true;
            const data = await res.json();
            if (!data || typeof data.v8_enabled !== "boolean") return true;
            return data.v8_enabled;
        } catch (_err) {
            return true;
        }
    }

    // V14.16: owner-reversible flag (DOOM_ASK_UNLOCK_PROMPTS_DISABLED). While on, ordinary chat
    // never needs an ASK session (see postTrustedV8Command) and the ASK unlock row/panel are
    // hidden from the normal interface -- restoring the flag (and restarting) brings both back
    // with no code change needed here.
    let askPromptsDisabledCache = false;
    async function getAskPromptsDisabled() {
        try {
            const res = await fetchSameOrigin("/api/status");
            if (!res.ok) return askPromptsDisabledCache;
            const data = await res.json();
            if (data && typeof data.ask_prompts_disabled === "boolean") askPromptsDisabledCache = data.ask_prompts_disabled;
            return askPromptsDisabledCache;
        } catch (_err) {
            return askPromptsDisabledCache;
        }
    }

    async function getAskMeta() {
        const res = await fetchSameOrigin("/api/proactive/session");
        if (!res.ok) return { csrf: "", v8: await getPublicV8Enabled(), authed: false };
        const data = await res.json();
        if (!data || !data.ok) return { csrf: "", v8: await getPublicV8Enabled(), authed: false };
        return { csrf: data.csrf || "", v8: Boolean(data.v8_enabled), authed: true };
    }

    let askWasAuthed = false;
    async function refreshAskStatus() {
        const meta = await getAskMeta();
        v8AskCsrf = meta.csrf || "";
        const promptsDisabled = await getAskPromptsDisabled();
        document.body.dataset.askPromptsDisabled = promptsDisabled ? "1" : "0";
        const v8AskSessionRow = document.getElementById("v8-ask-session");
        if (v8AskSessionRow) v8AskSessionRow.hidden = promptsDisabled;
        if (v8AskStatus) {
            v8AskStatus.textContent = meta.authed ? "active" : "required";
        }
        if (v8AskUnlockForm) v8AskUnlockForm.hidden = Boolean(meta.authed);
        // V-UI fix: the Current Work panel and the MODEL telemetry chip each fetch their
        // ASK-session-gated data exactly once (page load / view switch) and cache whatever they
        // got -- including a locked-state placeholder -- forever. Neither one was re-fetched when
        // the session actually became active, so they kept showing "ASK locked" after a real
        // unlock even though the IDENTITY chip (driven straight off v8AskStatus, below) correctly
        // flipped to ACTIVE. Re-pull both, once, exactly on the locked->active transition.
        if (meta.authed && !askWasAuthed) {
            if (typeof loadWorkContext === "function") loadWorkContext();
            if (typeof loadRoutedModels === "function") loadRoutedModels();
            // ASK UX fix: the one reliable signal other scripts (doom-approvals.js,
            // doom-os-panel.js) and initWebSocket() below have for "a real unlock just
            // happened" -- a plain DOM event, not a new polling loop or a new auth mechanism.
            document.dispatchEvent(new CustomEvent("doom:ask-unlocked"));
        } else if (!meta.authed && askWasAuthed) {
            document.dispatchEvent(new CustomEvent("doom:ask-locked"));
        }
        askWasAuthed = meta.authed;
        return meta;
    }

    if (v8AskUnlockForm) {
        v8AskUnlockForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const secret = v8AskUnlockInput ? String(v8AskUnlockInput.value || "") : "";
            if (v8AskUnlockInput) v8AskUnlockInput.value = "";
            if (!secret) {
                if (v8AskStatus) v8AskStatus.textContent = "required";
                return;
            }
            if (v8AskStatus) v8AskStatus.textContent = "unlocking";
            let res;
            try {
                res = await fetchSameOrigin("/api/proactive/session", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ unlock_secret: secret })
                });
            } catch (_err) {
                if (v8AskStatus) v8AskStatus.textContent = "unlock failed";
                return;
            }
            if (!res.ok) {
                if (v8AskStatus) v8AskStatus.textContent = res.status === 401 ? "required" : ("unlock failed (" + res.status + ")");
                return;
            }
            await refreshAskStatus();
        });
    }
    refreshAskStatus().then(refreshConversationMemoryMode);

    async function getLiveComputerSession() {
        const res = await fetchSameOrigin("/api/proactive/computer/sessions");
        if (!res.ok) return null;
        const data = await res.json();
        const rows = (data && data.sessions) || [];
        return rows.find((s) => String(s.status || "").toUpperCase() === "OBSERVING") || null;
    }

    async function getLiveComputerSessionId() {
        const live = await getLiveComputerSession();
        return live ? String(live.session_id || "") : "";
    }

    async function loadWindowCandidates(sid) {
        const meta = await getAskMeta();
        if (!meta.csrf || !sid || !v8CsCandidates || !v8CsBind) return;
        const res = await fetchSameOrigin(
            "/api/proactive/computer/sessions/" + encodeURIComponent(sid) + "/window-candidates",
            { headers: { "X-DOOM-CSRF": meta.csrf } }
        );
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            v8CsBind.hidden = false;
            if (v8CsBindStatus) v8CsBindStatus.textContent = data.error || ("HTTP " + res.status);
            return;
        }
        const rows = data.candidates || [];
        v8CsCandidates.innerHTML = "";
        rows.forEach((c) => {
            const opt = document.createElement("option");
            opt.value = String(c.candidate_id || "");
            opt.textContent = String(c.title || "") + " — " + String(c.exe || "");
            v8CsCandidates.appendChild(opt);
        });
        v8CsBind.hidden = false;
        if (v8CsBindStatus) v8CsBindStatus.textContent = rows.length ? "Select a window, then bind." : "No candidate windows.";
    }

    async function postV8Authorize(decision) {
        if (!v8PendingPlanId || !v8AskCsrf) return;
        const res = await fetchSameOrigin("/api/proactive/v8/authorize", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-DOOM-CSRF": v8AskCsrf
            },
            body: JSON.stringify({ plan_id: v8PendingPlanId, decision })
        });
        const data = await res.json().catch(() => ({}));
        hideV8AskApproval();
        responseContent.textContent = data.response || data.error || "No response received.";
        responseMeta.textContent = data.status || (res.ok ? "Authorized" : "Authorization failed");
        if (data.response) speakText(data.response);
        refreshAuditLogs();
        refreshEpisodes();
    }

    if (v8AskApprove) {
        v8AskApprove.addEventListener("click", () => postV8Authorize("approve"));
    }
    if (v8AskCancel) {
        v8AskCancel.addEventListener("click", () => postV8Authorize("cancel"));
    }

    // V14.19: this deliberately asks the server whether the current HttpOnly
    // session is valid.  It never derives memory mode from the ASK label.  A
    // CSRF token is also required before the browser can POST private chat.
    const conversationMemoryStatus = document.getElementById("conversation-memory-status");
    function showConversationMemoryMode(privateActive) {
        if (!conversationMemoryStatus) return;
        conversationMemoryStatus.dataset.mode = privateActive ? "private" : "temporary";
        conversationMemoryStatus.textContent = privateActive ? "Private Memory Active" : "Temporary Chat";
    }
    async function refreshConversationMemoryMode(askMeta) {
        try {
            const res = await fetchSameOrigin("/api/conversation/mode");
            const data = res.ok ? await res.json() : null;
            const csrf = askMeta ? askMeta.csrf : v8AskCsrf;
            // Prompts-disabled is part of the selected ordinary-chat route:
            // with it off, authenticated chat remains on the established ASK
            // command route and must not advertise durable private chat here.
            const privateActive = Boolean(data && data.private_available && csrf && askPromptsDisabledCache);
            showConversationMemoryMode(privateActive);
            return privateActive;
        } catch (_err) {
            showConversationMemoryMode(false);
            return false;
        }
    }

    // Private history is rendered only after the server verifies the HttpOnly
    // owner session.  Nothing in this panel uses a browser-supplied owner id.
    const conversationLibrary = document.getElementById("conversation-library");
    const clThread = document.getElementById("cl-thread");
    const clHistory = document.getElementById("cl-history");
    const clFacts = document.getElementById("cl-facts");
    const clStatus = document.getElementById("cl-status");
    const clSearch = document.getElementById("cl-search");
    const clSaveFact = document.getElementById("cl-save-fact");
    const clReminders = document.getElementById("cl-reminders");
    const clReminderTitle = document.getElementById("cl-reminder-title");
    const clReminderDue = document.getElementById("cl-reminder-due");
    const clTimezone = document.getElementById("cl-timezone");
    let activePrivateThread = "default";
    const setLibraryStatus = (text) => { if (clStatus) clStatus.textContent = text || ""; };
    const addLibraryRow = (list, text, factKey) => {
        if (!list) return;
        const li = document.createElement("li");
        li.textContent = text;
        if (factKey) {
            li.className = "cl-fact";
            const forget = document.createElement("button");
            forget.type = "button"; forget.textContent = "Forget";
            forget.addEventListener("click", () => forgetSavedFact(factKey));
            li.appendChild(forget);
        }
        list.appendChild(li);
    };
    const addReminderRow = (row) => {
        if (!clReminders) return;
        const li = document.createElement("li");
        const status = String(row.status || "");
        const due = Number(row.due_at || 0);
        li.textContent = String(row.title || "") + " — " + status + " — " + (due ? new Date(due * 1000).toLocaleString() : "Unknown time") + " (" + String(row.timezone || "UTC") + ")";
        if (status === "DUE") { li.classList.add("cl-reminder-due"); li.textContent += " — visible while this dashboard is running."; }
        if (status === "SCHEDULED" || status === "DUE") {
            for (const [label, action] of [["Complete", "complete"], ["Cancel", "cancel"]]) {
                const button = document.createElement("button");
                button.type = "button"; button.textContent = label;
                button.addEventListener("click", () => updateReminder(String(row.reminder_id || ""), action));
                li.appendChild(button);
            }
        }
        clReminders.appendChild(li);
    };
    async function refreshConversationLibrary(searchText = "") {
        const meta = await refreshAskStatus();
        const available = await refreshConversationMemoryMode(meta);
        if (!conversationLibrary) return;
        conversationLibrary.hidden = !available;
        if (!available) return;
        const params = new URLSearchParams({thread_id: activePrivateThread, limit: "20"});
        if (searchText) params.set("query", searchText.slice(0, 120));
        const [threadsRes, historyRes, factsRes, remindersRes, timezoneRes] = await Promise.all([
            fetchSameOrigin("/api/conversation/threads"),
            fetchSameOrigin(searchText ? "/api/conversation/history/search?" + params : "/api/conversation/history?" + params),
            fetchSameOrigin("/api/conversation/memories?limit=10"),
            fetchSameOrigin("/api/reminders?limit=10"),
            fetchSameOrigin("/api/owner/timezone"),
        ]);
        const [threads, history, facts, reminders, timezone] = await Promise.all([
            threadsRes.json().catch(() => ({})), historyRes.json().catch(() => ({})), factsRes.json().catch(() => ({})), remindersRes.json().catch(() => ({})), timezoneRes.json().catch(() => ({})),
        ]);
        if (clTimezone) clTimezone.value = String(timezone.timezone || "");
        if (!threadsRes.ok || !historyRes.ok || !factsRes.ok || !remindersRes.ok) { setLibraryStatus("Private memory is temporarily unavailable."); return; }
        if (clThread) {
            clThread.innerHTML = "";
            (threads.threads || []).forEach((row) => {
                const option = document.createElement("option");
                option.value = String(row.thread_id || "default");
                option.textContent = option.value + " (" + String(row.exchanges || 0) + ")";
                option.selected = option.value === activePrivateThread;
                clThread.appendChild(option);
            });
            if (!clThread.options.length) { const option = document.createElement("option"); option.value = "default"; option.textContent = "default"; clThread.appendChild(option); }
        }
        if (clHistory) {
            clHistory.innerHTML = "";
            (history.exchanges || []).forEach((row) => addLibraryRow(clHistory, "You: " + String(row.user || "") + "\nDOOM: " + String(row.assistant || "")));
            if (!(history.exchanges || []).length) addLibraryRow(clHistory, searchText ? "No matching transcript turns." : "No stored transcript turns in this thread.");
        }
        if (clFacts) {
            clFacts.innerHTML = "";
            (facts.memories || []).forEach((row) => addLibraryRow(clFacts, String(row.content || ""), String(row.fact_key || "")));
            if (!(facts.memories || []).length) addLibraryRow(clFacts, "No explicit saved facts.");
        }
        if (clReminders) {
            clReminders.innerHTML = "";
            (reminders.reminders || []).forEach((row) => {
                const suffix = row.status === "DUE" ? " — DUE (shown while dashboard is running)" : " — " + String(row.status || "");
                addReminderRow(row);
            });
            if (!(reminders.reminders || []).length) addLibraryRow(clReminders, "No local reminders.");
        }
        const dueCount = (reminders.reminders || []).filter((row) => row.status === "DUE").length;
        if (dueCount) {
            setLibraryStatus(dueCount + " reminder" + (dueCount === 1 ? " is" : "s are") + " due. Shown only while this dashboard is running.");
        } else {
            setLibraryStatus(searchText ? "Showing lexical matches in " + activePrivateThread + "." : "Thread: " + activePrivateThread);
        }
    }
    async function forgetSavedFact(factKey) {
        const meta = await refreshAskStatus();
        if (!meta.csrf) return;
        const res = await fetchSameOrigin("/api/conversation/memories/forget", {method:"POST", headers:{"Content-Type":"application/json","X-DOOM-CSRF":meta.csrf}, body:JSON.stringify({fact_key:factKey})});
        setLibraryStatus(res.ok ? "Saved fact removed." : "Saved fact could not be removed.");
        if (res.ok) refreshConversationLibrary();
    }
    async function saveExplicitFact() {
        const content = String(clSaveFact?.value || "").trim();
        if (!content) { setLibraryStatus("Enter an explicit fact to save."); return; }
        const meta = await refreshAskStatus();
        if (!meta.csrf) { setLibraryStatus("Private Memory Active is required."); return; }
        const res = await fetchSameOrigin("/api/conversation/memories/save", {
            method:"POST", headers:{"Content-Type":"application/json","X-DOOM-CSRF":meta.csrf}, body:JSON.stringify({content})
        });
        const data = await res.json().catch(() => ({}));
        setLibraryStatus(res.ok && data.ok ? "Saved fact committed." : String(data.response || "Saved fact could not be saved."));
        if (res.ok && data.ok) { if (clSaveFact) clSaveFact.value = ""; refreshConversationLibrary(); }
    }
    async function updateReminder(reminderId, action) {
        if (!reminderId || !["complete", "cancel"].includes(action)) return;
        const meta = await refreshAskStatus(); if (!meta.csrf) return;
        const res = await fetchSameOrigin("/api/reminders/" + encodeURIComponent(reminderId) + "/" + action, {
            method:"POST", headers:{"Content-Type":"application/json","X-DOOM-CSRF":meta.csrf}, body:"{}"
        });
        const data = await res.json().catch(() => ({}));
        setLibraryStatus(res.ok && data.ok ? "Reminder " + (action === "complete" ? "completed." : "cancelled.") : "Reminder state was not changed.");
        if (res.ok && data.ok) refreshConversationLibrary();
    }
    document.getElementById("cl-refresh")?.addEventListener("click", () => refreshConversationLibrary());
    clThread?.addEventListener("change", () => { activePrivateThread = clThread.value || "default"; refreshConversationLibrary(); });
    document.getElementById("cl-search-btn")?.addEventListener("click", () => refreshConversationLibrary(clSearch?.value || ""));
    document.getElementById("cl-save-fact-btn")?.addEventListener("click", saveExplicitFact);
    document.getElementById("cl-timezone-save")?.addEventListener("click", async () => {
        const timezone = String(clTimezone?.value || "").trim();
        const meta = await refreshAskStatus(); if (!meta.csrf) return;
        const res = await fetchSameOrigin("/api/owner/timezone", {method:"POST", headers:{"Content-Type":"application/json","X-DOOM-CSRF":meta.csrf}, body:JSON.stringify({timezone})});
        const data = await res.json().catch(() => ({}));
        setLibraryStatus(res.ok && data.ok ? "Timezone saved." : "Timezone must be a valid IANA identifier.");
    });
    document.getElementById("cl-reminder-create")?.addEventListener("click", async () => {
        const title = String(clReminderTitle?.value || "").trim();
        const due_at = String(clReminderDue?.value || "");
        if (!title || !due_at) { setLibraryStatus("Enter reminder text and a local scheduled time."); return; }
        const meta = await refreshAskStatus(); if (!meta.csrf) return;
        const timezone = String(clTimezone?.value || "").trim();
        if (!timezone) { setLibraryStatus("Save your IANA timezone before creating a reminder."); return; }
        const res = await fetchSameOrigin("/api/reminders", {method:"POST", headers:{"Content-Type":"application/json","X-DOOM-CSRF":meta.csrf}, body:JSON.stringify({title, due_at, timezone})});
        const data = await res.json().catch(() => ({}));
        setLibraryStatus(res.ok && data.ok ? "Reminder committed locally." : String(data.response || "Reminder was not created."));
        if (res.ok && data.ok) { if (clReminderTitle) clReminderTitle.value = ""; if (clReminderDue) clReminderDue.value = ""; refreshConversationLibrary(); }
    });
    document.getElementById("cl-new-thread")?.addEventListener("click", () => {
        const value = window.prompt("New private thread name (letters, numbers, _ or -):", "");
        if (!value || !/^[A-Za-z0-9_-]{1,64}$/.test(value)) { if (value) setLibraryStatus("Invalid thread name."); return; }
        activePrivateThread = value; refreshConversationLibrary();
    });
    document.getElementById("cl-delete-thread")?.addEventListener("click", async () => {
        if (!window.confirm("Delete the selected conversation transcript? Explicit saved facts are not affected.")) return;
        const meta = await refreshAskStatus(); if (!meta.csrf) return;
        const res = await fetchSameOrigin("/api/conversation/history/delete", {method:"POST", headers:{"Content-Type":"application/json","X-DOOM-CSRF":meta.csrf}, body:JSON.stringify({thread_id:activePrivateThread})});
        setLibraryStatus(res.ok ? "Conversation transcript deleted." : "Conversation deletion failed.");
        if (res.ok) { activePrivateThread = "default"; refreshConversationLibrary(); }
    });
    refreshConversationLibrary();
    // This browser-only polling exists only while the authenticated private
    // panel is visible. It does not create a service or imply OS delivery.
    window.setInterval(() => { if (conversationLibrary && !conversationLibrary.hidden) refreshConversationLibrary(); }, 30000);

    async function postTrustedV8Command(goalText) {
        const askMeta = await refreshAskStatus();
        v8AskCsrf = askMeta.csrf || "";
        const privateMemoryActive = await refreshConversationMemoryMode(askMeta);
        if (askMeta.v8 && !askMeta.csrf) {
            // V14.16: with ASK prompts disabled, ordinary conversation is answered by the
            // strictly conversation-only /api/converse path instead of being blocked -- it
            // cannot execute a tool or touch private data regardless of this flag (see the
            // route's own docstring in dashboard/server.py). Any genuinely privileged request
            // still comes back as a truthful refusal, not a 401 and not a popup.
            if (await getAskPromptsDisabled()) {
                showConversationMemoryMode(false);
                const res = await fetchSameOrigin("/api/converse", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ goal: goalText, conversation_id: publicConversationId() })
                });
                const data = await res.json().catch(() => ({}));
                // Echoed by the server solely as an opaque correlation value;
                // accept only the UUID shape and never treat it as authority.
                if (data && /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(data.conversation_id || "")) {
                    publicConversationIdCache = data.conversation_id;
                }
                return { v8: true, blocked: false, res: res, data: data };
            }
            return {
                v8: true,
                blocked: true,
                data: {
                    error: "ASK session required. Unlock ASK first.",
                    status: "IDENTITY_REQUIRED"
                }
            };
        }
        if (askMeta.v8 && askMeta.csrf) {
            // V14.19: an already-authenticated dashboard session can use the
            // owner-scoped, transcript-persistent conversation path without a
            // repeated unlock. It remains triage-only: action-shaped text is
            // refused before a model can role-play execution.
            if (await getAskPromptsDisabled() && privateMemoryActive) {
                const res = await fetchSameOrigin("/api/conversation/private", {
                    method: "POST",
                    headers: { "Content-Type": "application/json", "X-DOOM-CSRF": askMeta.csrf },
                    body: JSON.stringify({ goal: goalText, thread_id: activePrivateThread })
                });
                const data = await res.json().catch(() => ({}));
                return { v8: true, blocked: false, res: res, data: data };
            }
            const computerSessionId = await getLiveComputerSessionId();
            const res = await fetchSameOrigin("/api/proactive/v8/command", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-DOOM-CSRF": v8AskCsrf
                },
                body: JSON.stringify({
                    goal: goalText,
                    computer_session_id: computerSessionId
                })
            });
            const data = await res.json().catch(() => ({}));
            return { v8: true, blocked: false, res: res, data: data };
        }
        return { v8: false, blocked: false, res: null, data: null };
    }

    async function executeGoal(goalText, options = {}) {
        const clearInputOnFinish = options.clearInput !== false;
        if (!goalText || !goalText.trim()) return;
        if (commandInFlight) {
            console.log("[DOOM] Ignoring overlapping command while one is in flight.");
            return;
        }
        commandInFlight = true;
        stopSpeechNow();                                    // a new command silences the previous answer immediately

        state.coreState = "EXECUTING";
        coreStateText.textContent = "DOOM EXECUTING";
        if (termStatusIndicator) {
            termStatusIndicator.textContent = "";
            termStatusIndicator.classList.add("active");
        }
        btnExecute.disabled = true;

        responseMeta.textContent = "Orchestrating agent goal...";
        responseContent.textContent = "Routing model, reasoning task intent, executing tools...";
        hideV8AskApproval();

        try {
            const routed = await postTrustedV8Command(goalText);
            let res;
            let data;
            if (routed.blocked) {
                setResponseHtml(routed.data.error);
                responseMeta.textContent = "IDENTITY_REQUIRED";
                return;
            }
            if (routed.v8) {
                res = routed.res;
                data = routed.data;
            } else if (await getPublicV8Enabled()) {
                setResponseHtml("ASK session required. Unlock ASK first.");
                responseMeta.textContent = "IDENTITY_REQUIRED";
                return;
            } else {
                res = await fetchSameOrigin("/api/command", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ goal: goalText })
                });
                data = await res.json();
            }

            if (data.status === "APPROVAL_REQUIRED" && data.plan_id) {
                showV8AskApproval(data.plan_id, data.display || {});
                setResponseHtml("Waiting for explicit ASK approval.");
                responseMeta.textContent = "APPROVAL_REQUIRED";
            } else {
                const shown = data.response || data.error || "No response received.";
                setResponseHtml(shown);
                responseMeta.textContent = data.latency_ms
                    ? `Completed in ${data.latency_ms}ms // ${data.timestamp}`
                    : (data.status || `HTTP ${res.status}`);
                recordAssistantResponse(`you: ${goalText.slice(0, 60)}`, shown, (res && res.ok && data.ok !== false) ? "ok" : "error");
                if (data.response) speakText(data.response);
            }

            refreshAuditLogs();
            refreshEpisodes();
        } catch (err) {
            setResponseHtml(`Error executing command: ${err.message}`);
            responseMeta.textContent = "Execution Failed";
        } finally {
            commandInFlight = false;
            if (termStatusIndicator) {
                termStatusIndicator.textContent = "";
                termStatusIndicator.classList.remove("active");
            }
            btnExecute.disabled = false;
            // Only a manual text submission clears the manual text field.  Browser speech
            // passes clearInput:false so a concurrent typed draft is never lost.
            if (clearInputOnFinish && commandInput) commandInput.value = "";
            if (state.coreState !== "SPEAKING") {          // speech in progress owns the state; finishSpeech() restores it
                state.coreState = "IDLE";
                coreStateText.textContent = "DOOM ONLINE";
                if (state.handsFree && recognition) {
                    try { recognition.start(); } catch (e) {}
                }
            }
        }
    }

    if (commandForm) {
        commandForm.addEventListener("submit", (e) => {
            e.preventDefault();
            executeGoal(commandInput.value);
        });
    }

    document.querySelectorAll(".quick-chip").forEach(chip => {
        chip.addEventListener("click", () => {
            const mode = chip.getAttribute("data-mode");
            if (mode) {                                   // Briefing / Standup are real workstation actions, not V8 text intents
                triggerWorkstationMode(mode);
                return;
            }
            const cmd = chip.getAttribute("data-cmd");
            commandInput.value = cmd;
            executeGoal(cmd);
        });
    });

    window.addEventListener("keydown", (e) => {
        if ((e.ctrlKey && e.key === "k") || (e.key === "/" && document.activeElement !== commandInput)) {
            e.preventDefault();
            commandInput.focus();
        } else if (e.ctrlKey && e.key === "m") {
            e.preventDefault();
            btnMic.click();
        }
    });

    // ─────────────────────────────────────────────────────────────────────────
    // 13. REST Data Fetchers (PostgreSQL Feeds & Tools)
    // ─────────────────────────────────────────────────────────────────────────
    async function refreshAuditLogs() {
        try {
            const res = await fetch("/api/logs?limit=20");
            const data = await res.json();
            const logs = data.logs || [];

            if (countLogs) countLogs.textContent = logs.length;

            if (!auditTableBody) return;

            if (logs.length === 0) {
                auditTableBody.innerHTML = `<div class="empty-feed">No command logs found. Execute a goal to start logging.</div>`;
                return;
            }

            auditTableBody.innerHTML = logs.map(l => {
                // V14.14: a null/missing status (command_logs never recorded a real outcome) is a
                // genuine third state -- neutral "Unknown" -- never defaulted to success OR error.
                // Only a status the backend actually recorded drives success/error styling.
                const rawStatus = l.status;
                const hasStatus = rawStatus !== null && rawStatus !== undefined && String(rawStatus).trim() !== '';
                const isSuccess = hasStatus && String(rawStatus).toUpperCase() === 'SUCCESS';
                const statusClass = !hasStatus ? '' : (isSuccess ? 'success' : 'error');
                const dotClass = !hasStatus ? '' : (isSuccess ? 'activity-dot-success' : 'activity-dot-error');
                const dotColor = !hasStatus ? 'var(--text-muted)' : (isSuccess ? 'var(--green)' : 'var(--red)');
                const statusLabel = !hasStatus ? 'Unknown' : String(rawStatus);
                const dotIcon = !hasStatus
                    ? '<circle cx="12" cy="12" r="3"/>'
                    : (isSuccess
                        ? '<polyline points="20 6 9 17 4 12"/>'
                        : '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>');
                return `
                <div class="activity-item">
                    <div class="activity-timeline-dot ${dotClass}">
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="${dotColor}" stroke-width="2">
                            ${dotIcon}
                        </svg>
                    </div>
                    <div class="activity-content">
                        <div class="activity-content-header">
                            <span class="activity-goal">${escapeHtml(l.user_input || 'Command')}</span>
                            <span class="activity-time">${l.created_at || ''}</span>
                        </div>
                        <div class="activity-meta">
                            <span class="activity-meta-pill">${escapeHtml(l.model_used || 'auto')}</span>
                            <span class="activity-meta-pill">${escapeHtml(l.tool_called || 'direct')}</span>
                            <span class="activity-meta-pill">${l.latency_ms ? l.latency_ms + 'ms' : '-'}</span>
                            <span class="activity-meta-pill ${statusClass}">${escapeHtml(statusLabel)}</span>
                        </div>
                    </div>
                </div>`;
            }).join("");
        } catch (e) {
            console.error("Logs fetch error:", e);
        }
    }

    async function refreshEpisodes() {
        try {
            const res = await fetch("/api/memory/episodes?limit=15");
            const data = await res.json();
            const episodes = data.episodes || [];

            if (countEpisodes) countEpisodes.textContent = episodes.length;

            if (!episodesFeedList) return;

            if (episodes.length === 0) {
                episodesFeedList.innerHTML = `<div class="empty-feed">No episodic memories recorded yet.</div>`;
                return;
            }

            episodesFeedList.innerHTML = episodes.map(ep => `
                <div class="memory-episode-item">
                    <span class="episode-time">${(ep.timestamp || ep.created_at || '').slice(11, 16) || 'recent'}</span>
                    <span class="episode-text">${escapeHtml(ep.goal || 'Action')} — ${escapeHtml(ep.outcome || '')}</span>
                </div>
            `).join("");
        } catch (e) {
            console.error("Episodes fetch error:", e);
        }
    }

    async function refreshFacts() {
        try {
            const res = await fetch("/api/memory/facts");
            const data = await res.json();
            const facts = data.facts || [];

            if (countFacts) countFacts.textContent = facts.length;

            if (!factsGridList) return;

            if (facts.length === 0) {
                factsGridList.innerHTML = `<div class="empty-feed">No knowledge base facts recorded yet.</div>`;
                return;
            }

            factsGridList.innerHTML = facts.map(f => `
                <div class="memory-fact-card">
                    <div class="memory-fact-key">${escapeHtml(f.key)}</div>
                    <div class="memory-fact-val">${escapeHtml(f.value)}</div>
                    <span class="memory-fact-cat">${(f.category || 'general').toLowerCase()}</span>
                </div>
            `).join("");
        } catch (e) {
            console.error("Facts fetch error:", e);
        }
    }

    async function loadToolsCatalogue() {
        try {
            const res = await fetch("/api/tools");
            const data = await res.json();
            const tools = data.tools || [];
            // For home page quick ref (legacy)
            const toolsPillsList = document.getElementById("tools-pills-list");
            if (tools.length > 0 && toolsPillsList) {
                toolsPillsList.innerHTML = tools.map(t => `<span class="tool-pill" title="${escapeHtml(t.description)}"><span class="tool-dot"></span>${t.name}</span>`).join("");
            }
        } catch (e) {
            console.error("Tools fetch error:", e);
        }
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 14. Tab Navigation Controller
    // ─────────────────────────────────────────────────────────────────────────
    document.querySelectorAll(".tab-btn").forEach(btn => {
        btn.addEventListener("click", () => {
            document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
            document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));

            btn.classList.add("active");
            const targetId = btn.getAttribute("data-tab");
            state.activeTab = targetId;
            const targetPanel = document.getElementById(targetId);
            if (targetPanel) {
                targetPanel.classList.add("active");
            }
        });
    });

    const btnRefreshTabs = document.getElementById("btn-refresh-tabs");
    if (btnRefreshTabs) {
        btnRefreshTabs.addEventListener("click", () => {
            refreshAuditLogs();
            refreshEpisodes();
            refreshFacts();
        });
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 15. Developer Arsenal: In-HUD API Tester & Latency Benchmarker
    // ─────────────────────────────────────────────────────────────────────────
    const apiMethod = document.getElementById("api-method");
    const apiUrl = document.getElementById("api-url");
    const apiBodyWrap = document.getElementById("api-body-wrap");
    const apiRequestBody = document.getElementById("api-request-body");
    const btnApiSend = document.getElementById("btn-api-send");
    const apiStatusPill = document.getElementById("api-status-pill");
    const apiLatencyPill = document.getElementById("api-latency-pill");
    const apiTypePill = document.getElementById("api-type-pill");
    const apiResponseJson = document.getElementById("api-response-json");
    const btnGenTypescript = document.getElementById("btn-gen-typescript");
    const btnGenPydantic = document.getElementById("btn-gen-pydantic");
    const btnCopyJson = document.getElementById("btn-copy-json");

    let lastAPIResponseData = null;

    if (apiMethod) {
        apiMethod.addEventListener("change", () => {
            const m = apiMethod.value;
            if (["POST", "PUT", "PATCH"].includes(m)) {
                apiBodyWrap.style.display = "flex";
            } else {
                apiBodyWrap.style.display = "none";
            }
        });
    }

    if (btnApiSend) {
        btnApiSend.addEventListener("click", async () => {
            const url = apiUrl.value.trim();
            const method = apiMethod.value;
            if (!url) return;

            let body = null;
            if (["POST", "PUT", "PATCH"].includes(method) && apiRequestBody.value.trim()) {
                try {
                    body = JSON.parse(apiRequestBody.value.trim());
                } catch (e) {
                    alert("Invalid JSON in Request Body!");
                    return;
                }
            }

            btnApiSend.disabled = true;
            btnApiSend.textContent = "SENDING...";
            apiStatusPill.textContent = "PROBING...";
            apiStatusPill.className = "text-amber";
            apiResponseJson.textContent = `// Dispatching ${method} request to ${url}...`;

            try {
                const res = await fetch("/api/dev/test_endpoint", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ url, method, body })
                });
                const data = await res.json();
                lastAPIResponseData = data.response;

                if (data.status_code) {
                    apiStatusPill.textContent = `${data.status_code} ${data.reason || 'OK'}`;
                    apiStatusPill.className = data.status_code < 400 ? "pill-green" : "text-amber";
                }
                apiLatencyPill.textContent = `${data.latency_ms || 0} ms`;
                apiTypePill.textContent = (data.headers && data.headers["content-type"]) ? data.headers["content-type"].split(";")[0] : "application/json";

                apiResponseJson.textContent = typeof data.response === "object"
                    ? JSON.stringify(data.response, null, 2)
                    : (data.response || data.output || "No payload returned.");

            } catch (err) {
                apiStatusPill.textContent = "FAIL";
                apiStatusPill.className = "text-amber";
                apiResponseJson.textContent = `Error testing endpoint: ${err.message}`;
            } finally {
                btnApiSend.disabled = false;
                btnApiSend.textContent = "SEND REQUEST ⚡";
            }
        });
    }

    async function generateTypesFromAPI(targetLang) {
        if (!lastAPIResponseData) {
            alert("Please send a request first to get a JSON response!");
            return;
        }
        apiResponseJson.textContent = `// Generating ${targetLang.toUpperCase()} models via Groq 500 T/S...`;
        try {
            const res = await fetch("/api/dev/generate_types", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ json_data: lastAPIResponseData, target_lang: targetLang })
            });
            const data = await res.json();
            apiResponseJson.textContent = data.code || "// Failed to generate types.";
        } catch (e) {
            apiResponseJson.textContent = `// Type generation error: ${e.message}`;
        }
    }

    if (btnGenTypescript) btnGenTypescript.addEventListener("click", () => generateTypesFromAPI("typescript"));
    if (btnGenPydantic) btnGenPydantic.addEventListener("click", () => generateTypesFromAPI("pydantic"));
    if (btnCopyJson) {
        btnCopyJson.addEventListener("click", () => {
            navigator.clipboard.writeText(apiResponseJson.textContent);
            btnCopyJson.textContent = "✓ COPIED!";
            setTimeout(() => { btnCopyJson.textContent = "📋 Copy JSON"; }, 1500);
        });
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 16. Developer Arsenal: Codebase Scaffolder Client
    // ─────────────────────────────────────────────────────────────────────────
    const scaffoldProjectName = document.getElementById("scaffold-project-name");
    const scaffoldDescription = document.getElementById("scaffold-description");
    const scaffoldTargetDir = document.getElementById("scaffold-target-dir");
    const btnScaffoldGenerate = document.getElementById("btn-scaffold-generate");
    const scaffoldLogBox = document.getElementById("scaffold-log-box");
    const btnModeScaffold = document.getElementById("btn-mode-scaffold");

    if (btnModeScaffold) {
        btnModeScaffold.addEventListener("click", () => {
            const tabBtn = document.getElementById("btn-tab-scaffolder");
            if (tabBtn) tabBtn.click();
        });
    }

    document.querySelectorAll(".template-card").forEach(card => {
        card.addEventListener("click", () => {
            document.querySelectorAll(".template-card").forEach(c => c.classList.remove("active"));
            card.classList.add("active");
            const radio = card.querySelector("input[type='radio']");
            if (radio) radio.checked = true;
        });
    });

    if (btnScaffoldGenerate) {
        btnScaffoldGenerate.addEventListener("click", async () => {
            const projectName = scaffoldProjectName.value.trim() || "DevProject";
            const description = scaffoldDescription ? scaffoldDescription.value.trim() : "";
            const checkedRadio = document.querySelector("input[name='scaffold-template']:checked");
            const template = checkedRadio ? checkedRadio.value : "fastapi_postgres";
            const targetDir = scaffoldTargetDir.value.trim() || null;

            btnScaffoldGenerate.disabled = true;
            btnScaffoldGenerate.textContent = "GENERATING CODEBASE...";
            scaffoldLogBox.textContent = `[DOOM SCAFFOLDER] Assembling ${template} architecture for '${projectName}'...${description ? '\n[AI CUSTOMIZER] Synthesizing domain logic: ' + description : ''}`;

            try {
                const res = await fetch("/api/dev/scaffold", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ project_name: projectName, template, description, target_dir: targetDir })
                });
                const data = await res.json();

                if (data.success) {
                    scaffoldLogBox.textContent = `[SUCCESS] ${data.output}\n\n📁 Project Directory: ${data.data.path}\n📄 Files Generated (${data.data.files.length}):\n${data.data.files.map(f => '  ✓ ' + f).join('\n')}`;
                    speakText(`Codebase ${projectName} generated successfully on your workstation, Sir Sujal.`);
                    refreshFacts();
                } else {
                    scaffoldLogBox.textContent = `[FAILED] ${data.output}`;
                }
            } catch (err) {
                scaffoldLogBox.textContent = `[ERROR] Scaffolding failed: ${err.message}`;
            } finally {
                btnScaffoldGenerate.disabled = false;
                btnScaffoldGenerate.textContent = "🚀 GENERATE COMPLETE CODEBASE NOW";
            }
        });
    }

    // ─────────────────────────────────────────────────────────────────────────
    // 17. AI Agent Studio V2 — Antigravity-Style Intelligence Panel
    // ─────────────────────────────────────────────────────────────────────────
    const agentChatFeed     = document.getElementById("agent-chat-feed");
    const agentPromptInput  = document.getElementById("agent-prompt-input");
    const btnAgentSend      = document.getElementById("btn-agent-send");
    const agentFilePath     = document.getElementById("agent-file-path");
    const agentTypingIndicator = document.getElementById("agent-typing-indicator");
    const typingLabelText   = document.getElementById("typing-label-text");
    const btnClearAgentChatV2 = document.getElementById("btn-clear-agent-chat-v2");
    const btnAgentNewChat   = document.getElementById("btn-agent-new-chat");
    const statMessages      = document.getElementById("stat-messages");
    const statTokens        = document.getElementById("stat-tokens");
    const statModelDisplay  = document.getElementById("stat-model-display");
    const statModeDisplay   = document.getElementById("stat-mode-display");
    let activeAgentMode     = "pair_programmer";
    let activeAgentModel    = "auto";
    let agentConversation   = [];
    let agentMsgCount       = 0;
    let agentTokenEst       = 0;

    // Set welcome timestamp
    const welcomeTs = document.getElementById("welcome-ts");
    if (welcomeTs) welcomeTs.textContent = new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});

    /* ── Routed model panel: rendered from the REAL routing policy (/api/agent/models). Only approved providers
       (Groq -> NVIDIA -> Ollama) ever appear; paid providers never do. Ineligible ones are shown but not selectable. ── */
    const REASON_TEXT = {
        OWNER_ATTESTATION_MISSING: "awaiting your $0 attestation",
        NOT_CONFIGURED: "no API key configured",
        ENDPOINT_NOT_OFFICIAL_HOST: "endpoint is not the official host",
        MODEL_DEPRECATED: "configured model is deprecated",
        NO_MODEL_CONFIGURED: "no model configured",
        DISABLED_BY_OPERATOR: "disabled in configuration"
    };
    function describeEligibility(m) {
        if (m.eligibility === "LOCAL_FREE") return "Local · $0";
        if (m.eligibility === "FREE_ELIGIBLE") return "Free tier · owner-attested";
        const why = (m.reasons || []).map(r => REASON_TEXT[r] || r).join(", ");
        return "Not eligible" + (why ? ": " + why : "");
    }
    function modelStatusLabel(m) {
        if (m.id === "auto") return m.status === "ACTIVE" ? "Active" : "Local";
        if (m.status === "READY") return "Ready";
        if (m.status === "UNAVAILABLE") return "Offline";
        if (m.status === "DISABLED") return "Off";
        return "Skipped";
    }
    function renderRoutedModels(data) {
        const list = document.getElementById("agent-model-list");
        if (!list || !data || !Array.isArray(data.models)) return;
        list.textContent = "";
        const order = data.models.slice().sort((a, b) => (a.id === "auto" ? -1 : b.id === "auto" ? 1 : a.priority - b.priority));
        const ids = order.filter(m => m.routable).map(m => m.id);
        if (!ids.includes(activeAgentModel)) activeAgentModel = "auto";
        order.forEach(m => {
            const usable = !!m.routable;
            const row = document.createElement("div");
            row.className = "model-option" + (m.id === activeAgentModel ? " active" : "") + (usable ? "" : " is-ineligible");
            row.setAttribute("data-model", m.id);
            row.setAttribute("aria-disabled", usable ? "false" : "true");
            row.title = m.id === "auto" ? (m.desc || "") : (m.model || "") + " — " + describeEligibility(m);
            const dot = document.createElement("span");
            dot.className = "model-dot " + (m.id === "auto" ? "model-dot-multi" : (m.status === "READY" ? "model-dot-ok" : "model-dot-off"));
            const info = document.createElement("div");
            info.className = "model-info";
            const nm = document.createElement("span");
            nm.className = "model-name";
            nm.textContent = (m.priority ? m.priority + ". " : "") + m.name;
            const sub = document.createElement("span");
            sub.className = "model-sub";
            sub.textContent = m.id === "auto"
                ? (m.active_provider && m.active_provider !== "fallback" ? "Now: " + m.active_provider.toUpperCase() + " · " + (m.model || "") : "Now: rule engine (no eligible model)")
                : (m.model || "no model") + " · " + describeEligibility(m);
            info.appendChild(nm);
            info.appendChild(sub);
            const badge = document.createElement("span");
            badge.className = "model-badge " + (m.status === "READY" || m.id === "auto" ? "badge-fast" : "badge-off");
            badge.textContent = modelStatusLabel(m);
            row.appendChild(dot); row.appendChild(info); row.appendChild(badge);
            list.appendChild(row);
        });
        const label = document.getElementById("stat-model-display");
        if (label) {
            const cur = order.find(m => m.id === activeAgentModel) || order[0];
            label.textContent = (cur && cur.id !== "auto") ? cur.name.toUpperCase() : "AUTO";
        }
        // V14.10: Home telemetry "MODEL" chip -- reuses this same /api/agent/models payload
        // (no second fetch, no new source of truth); shows the real active provider or an
        // honest "no eligible model" state, never a guessed/hardcoded name.
        const tmModelVal = document.getElementById("tm-model-val");
        const tmModelChip = document.getElementById("tm-model");
        if (tmModelVal) {
            const autoEntry = order.find(m => m.id === "auto");
            if (autoEntry && autoEntry.active_provider && autoEntry.active_provider !== "fallback") {
                tmModelVal.textContent = autoEntry.active_provider.toUpperCase() + (autoEntry.model ? " · " + autoEntry.model : "");
                if (tmModelChip) tmModelChip.dataset.tone = "ok";
            } else {
                tmModelVal.textContent = "NO ELIGIBLE MODEL";
                if (tmModelChip) tmModelChip.dataset.tone = "warn";
            }
        }
    }
    async function loadRoutedModels() {
        try {
            const res = await fetch("/api/agent/models");
            if (res.status === 401 || res.status === 403) {
                // V14.10.1: same distinction as loadWorkContext() -- a locked ASK session is not a
                // routing-policy failure, so the chip must not say "UNAVAILABLE" for it.
                const list = document.getElementById("agent-model-list");
                if (list) {
                    list.textContent = "";
                    const locked = document.createElement("div");
                    locked.className = "model-sub";
                    locked.textContent = "Unlock ASK to see routed models.";
                    list.appendChild(locked);
                }
                activeAgentModel = "auto";
                const tmModelVal = document.getElementById("tm-model-val");
                const tmModelChip = document.getElementById("tm-model");
                if (tmModelVal) tmModelVal.textContent = "ASK LOCKED";
                if (tmModelChip) tmModelChip.dataset.tone = "warn";
                return;
            }
            if (!res.ok) throw new Error("HTTP " + res.status);
            renderRoutedModels(await res.json());
        } catch (e) {
            const list = document.getElementById("agent-model-list");
            if (list) {
                list.textContent = "";
                const err = document.createElement("div");
                err.className = "model-sub";
                err.textContent = "Routing policy unavailable (" + (e.message || "error") + "). Auto-Router will be used.";
                list.appendChild(err);
            }
            activeAgentModel = "auto";
            const tmModelVal = document.getElementById("tm-model-val");
            const tmModelChip = document.getElementById("tm-model");
            if (tmModelVal) tmModelVal.textContent = "UNAVAILABLE";
            if (tmModelChip) tmModelChip.dataset.tone = "warn";
        }
    }
    document.addEventListener("click", ev => {
        const row = ev.target.closest && ev.target.closest("#agent-model-list .model-option");
        if (!row || row.getAttribute("aria-disabled") === "true") return;
        document.querySelectorAll("#agent-model-list .model-option").forEach(o => o.classList.remove("active"));
        row.classList.add("active");
        activeAgentModel = row.getAttribute("data-model") || "auto";
        const label = document.getElementById("stat-model-display");
        if (label) label.textContent = activeAgentModel === "auto" ? "AUTO" : activeAgentModel.toUpperCase();
    });
    loadRoutedModels();

    /* ── Mode option click ── */
    const modeShortLabels = { pair_programmer:"PAIR", architect:"ARCH", debugger:"BUG", reviewer:"REV" };
    document.querySelectorAll(".agent-mode-option").forEach(opt => {
        opt.addEventListener("click", () => {
            document.querySelectorAll(".agent-mode-option").forEach(o => o.classList.remove("active"));
            opt.classList.add("active");
            activeAgentMode = opt.dataset.agentMode;
            if (statModeDisplay) statModeDisplay.textContent = modeShortLabels[activeAgentMode] || "PAIR";
        });
    });

    /* ── Quick chips ── */
    document.querySelectorAll(".agent-chip").forEach(chip => {
        chip.addEventListener("click", () => {
            if (agentPromptInput) {
                agentPromptInput.value = chip.dataset.quick;
                agentPromptInput.focus();
            }
        });
    });

    /* ── Clear / New Chat ── */
    function clearAgentChat() {
        agentConversation = [];
        agentMsgCount = 0;
        agentTokenEst = 0;
        if (statMessages) statMessages.textContent = "0";
        if (statTokens) statTokens.textContent = "0";
        const ts = new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
        agentChatFeed.innerHTML = `
            <div class="agent-msg-v2 agent-msg-ai">
                <div class="agent-msg-avatar"><div class="avatar-ai-dot"></div><span>D</span></div>
                <div class="agent-msg-content-wrap">
                    <div class="agent-msg-meta-row">
                        <span class="agent-msg-sender">DOOM AI</span>
                        <span class="agent-msg-timestamp">${ts}</span>
                    </div>
                    <div class="agent-msg-text"><p>New session started. Standing by, <strong>Sir Sujal</strong>.</p></div>
                </div>
            </div>`;
    }
    if (btnClearAgentChatV2) btnClearAgentChatV2.addEventListener("click", clearAgentChat);
    if (btnAgentNewChat)     btnAgentNewChat.addEventListener("click", clearAgentChat);

    /* ── Ctrl+Enter to send ── */
    if (agentPromptInput) {
        agentPromptInput.addEventListener("keydown", e => {
            if (e.ctrlKey && e.key === "Enter") { e.preventDefault(); sendAgentMessage(); }
        });
        // Auto-resize
        agentPromptInput.addEventListener("input", () => {
            agentPromptInput.style.height = "auto";
            agentPromptInput.style.height = Math.min(agentPromptInput.scrollHeight, 160) + "px";
        });
    }
    if (btnAgentSend) btnAgentSend.addEventListener("click", sendAgentMessage);

    /* ── Voice mic for agent ── */
    const btnAgentMic = document.getElementById("btn-agent-mic");
    if (btnAgentMic && 'webkitSpeechRecognition' in window) {
        btnAgentMic.addEventListener("click", () => {
            const rec = new webkitSpeechRecognition();
            rec.lang = "en-US"; rec.interimResults = false;
            rec.onresult = e => { if (agentPromptInput) agentPromptInput.value = e.results[0][0].transcript; };
            rec.start();
        });
    }

    /* ── Append V2 user bubble ── */
    function appendUserBubbleV2(text) {
        const ts = new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
        const div = document.createElement("div");
        div.className = "agent-msg-v2 agent-msg-user";
        div.innerHTML = `
            <div class="agent-msg-avatar"><span>S</span></div>
            <div class="agent-msg-content-wrap">
                <div class="agent-msg-meta-row">
                    <span class="agent-msg-sender">Sujal</span>
                    <span class="agent-msg-timestamp">${ts}</span>
                </div>
                <div class="agent-msg-text"><p>${escapeHtml(text)}</p></div>
            </div>`;
        agentChatFeed.appendChild(div);
        agentChatFeed.scrollTop = agentChatFeed.scrollHeight;
    }

    /* ── Show/hide typing indicator ── */
    function showTyping(model) {
        if (agentTypingIndicator) {
            agentTypingIndicator.style.display = "flex";
            if (typingLabelText) typingLabelText.textContent = `DOOM (${modelLabels[model] || model}) is thinking`;
            agentChatFeed.scrollTop = agentChatFeed.scrollHeight;
        }
    }
    function hideTyping() {
        if (agentTypingIndicator) agentTypingIndicator.style.display = "none";
    }

    /* ── Append V2 AI response bubble ── */
    function appendAIBubbleV2(data) {
        const ts = new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
        const raw = String((data && data.response) || "");

        // Agent Studio may supply structured code_blocks; V8 RESPOND returns raw markdown.
        // Structured blocks: display them. Otherwise: render fences display-only (no execution).
        let bodyHtml = "";
        if (data.code_blocks && data.code_blocks.length) {
            const plainText = raw.replace(/```[\s\S]*?```/g, "").trim();
            const codeHtml = data.code_blocks.map((cb, idx) => `
                <div class="agent-code-box" id="cbox-${idx}-${Date.now()}">
                    <div class="code-box-header">
                        <span class="code-lang-tag">📄 ${cb.language || "code"}</span>
                        <div class="code-box-actions">
                            <button class="btn-code-action" onclick="agentCopyCode(this,${JSON.stringify(cb.code)})">📋 Copy</button>
                            <button class="btn-code-action" onclick="agentSaveFile(this,${JSON.stringify(cb.suggested_file||'solution.txt')},${JSON.stringify(cb.code)})">💾 Save to File</button>
                            <button class="btn-code-action" onclick="agentRunTerminal(this,${JSON.stringify(cb.code)})">⚡ Run</button>
                        </div>
                    </div>
                    <pre style="margin:0;padding:0.65rem;font-size:0.74rem;font-family:var(--font-mono);overflow-x:auto;background:rgba(0,0,0,0.45);color:#9CF0C4;white-space:pre-wrap;">${escapeHtml(cb.code)}</pre>
                </div>`).join("");
            bodyHtml = escapeHtml(plainText) + codeHtml;
        } else {
            bodyHtml = renderMarkdownWithCodeFences(raw);
        }

        const div = document.createElement("div");
        div.className = "agent-msg-v2 agent-msg-ai";
        div.innerHTML = `
            <div class="agent-msg-avatar"><div class="avatar-ai-dot"></div><span>D</span></div>
            <div class="agent-msg-content-wrap">
                <div class="agent-msg-meta-row">
                    <span class="agent-msg-sender">DOOM AI</span>
                    <span class="agent-msg-timestamp">${ts} · ${data.latency_ms||0}ms · ${(modelLabels[data.model]||data.model||"").toUpperCase()}</span>
                </div>
                <div class="agent-msg-text" style="white-space:pre-wrap;">${bodyHtml}</div>
            </div>`;
        agentChatFeed.appendChild(div);
        agentChatFeed.scrollTop = agentChatFeed.scrollHeight;
    }

    /* ── Render a "thinking" placeholder bubble ── */
    function appendThinkingBubble(model, mode) {
        const modeLabels = { pair_programmer: "PAIR PROGRAMMER", architect: "ARCHITECT", debugger: "BUG HUNTER" };
        const div = document.createElement("div");
        div.className = "agent-msg-bubble agent-bot";
        div.id = "agent-thinking-bubble";
        div.innerHTML = `
            <div class="msg-author-header">
                <span class="author-icon">🤖</span>
                <span class="author-name">DOOM AI AGENT</span>
                <span class="author-tag">${modeLabels[mode] || "AGENT"}</span>
            </div>
            <div class="step-card plan"><span>⚙ PROCESSING — ${model.toUpperCase()} @ ${new Date().toLocaleTimeString()}</span></div>
            <div class="msg-body" id="agent-thinking-text" style="color: var(--text-muted); font-style: italic;">Reasoning... Please wait.</div>`;
        agentChatFeed.appendChild(div);
        agentChatFeed.scrollTop = agentChatFeed.scrollHeight;
        return div;
    }

    /* ── Build the full bot response bubble from API data ── */
    function buildBotResponseBubble(data) {
        const modeLabels = { pair_programmer: "PAIR PROGRAMMER", architect: "ARCHITECT", debugger: "BUG HUNTER" };
        const modeTag = modeLabels[data.mode] || "AGENT";

        let stepsHtml = "";
        if (data.steps && data.steps.length) {
            stepsHtml = data.steps.map(s => `
                <div class="step-card ${s.type}">
                    <span>${s.type === "plan" ? "📋" : "🔧"} [${s.type.toUpperCase()}] ${escapeHtml(s.title)}: <em>${escapeHtml(s.desc)}</em></span>
                </div>`).join("");
        }

        // Render the raw text (strip code blocks — shown separately below)
        const plainText = data.response.replace(/```[\s\S]*?```/g, "").trim();

        let codeBlocksHtml = "";
        if (data.code_blocks && data.code_blocks.length) {
            codeBlocksHtml = data.code_blocks.map((cb, idx) => `
                <div class="agent-code-box" id="code-box-${idx}-${Date.now()}">
                    <div class="code-box-header">
                        <span class="code-lang-tag">📄 ${cb.language || "code"}</span>
                        <div class="code-box-actions">
                            <button class="btn-code-action" onclick="agentCopyCode(this, ${JSON.stringify(cb.code)})">📋 Copy</button>
                            <button class="btn-code-action btn-save-file" onclick="agentSaveFile(this, ${JSON.stringify(cb.suggested_file || "solution.txt")}, ${JSON.stringify(cb.code)})">💾 Save to File</button>
                            <button class="btn-code-action btn-run-term" onclick="agentRunTerminal(this, ${JSON.stringify(cb.code)})">⚡ Run</button>
                        </div>
                    </div>
                    <pre style="margin:0; padding:0.65rem; font-size:0.74rem; font-family:var(--font-mono); overflow-x:auto; background:rgba(0,0,0,0.45); color:#9CF0C4; white-space:pre-wrap;">${escapeHtml(cb.code)}</pre>
                </div>`).join("");
        }

        const div = document.createElement("div");
        div.className = "agent-msg-bubble agent-bot";
        div.innerHTML = `
            <div class="msg-author-header">
                <span class="author-icon">🤖</span>
                <span class="author-name">DOOM AI AGENT</span>
                <span class="author-tag">${modeTag}</span>
                <span style="margin-left:auto; font-size:0.6rem; color:var(--text-muted);">${data.latency_ms}ms · ${data.timestamp}</span>
            </div>
            ${stepsHtml}
            <div class="msg-body" style="white-space:pre-wrap;">${escapeHtml(plainText)}</div>
            ${codeBlocksHtml}`;
        return div;
    }

    /* ── Main: Send agent message ── */
    async function sendAgentMessage() {
        const prompt = agentPromptInput ? agentPromptInput.value.trim() : "";
        if (!prompt) return;

        const selectedModel = activeAgentModel || "groq";
        const filePath = agentFilePath ? agentFilePath.value.trim() : "";

        agentConversation.push({ role: "user", content: prompt });
        appendUserBubbleV2(prompt);
        agentPromptInput.value = "";
        agentPromptInput.style.height = "auto";

        agentMsgCount++;
        agentTokenEst += Math.ceil(prompt.length / 4);
        if (statMessages) statMessages.textContent = agentMsgCount;
        if (statTokens)   statTokens.textContent   = agentTokenEst;

        if (btnAgentSend) { btnAgentSend.disabled = true; const lbl = document.getElementById("agent-send-label"); if(lbl) lbl.textContent = "..."; }
        showTyping(selectedModel);

        let fileContent = null;
        if (filePath) {
            try {
                const fc = await fetch(`/api/agent/read_file?path=${encodeURIComponent(filePath)}`);
                if (fc.ok) fileContent = (await fc.json()).content;
            } catch {}
        }

        try {
            const routed = await postTrustedV8Command(prompt);
            let data;
            if (routed.blocked) {
                hideTyping();
                data = { response: routed.data.error, latency_ms: 0, model: "v8" };
                agentConversation.push({ role: "assistant", content: data.response });
                appendAIBubbleV2(data);
                return;
            }
            if (routed.v8) {
                data = routed.data || {};
                if (data.status === "APPROVAL_REQUIRED" && data.plan_id) {
                    hideTyping();
                    showV8AskApproval(data.plan_id, data.display || {});
                    data = { response: "Waiting for explicit ASK approval.", latency_ms: data.latency_ms || 0, model: "v8" };
                    agentConversation.push({ role: "assistant", content: data.response });
                    appendAIBubbleV2(data);
                    return;
                }
                data = {
                    response: data.response || data.error || "No response received.",
                    latency_ms: data.latency_ms || 0,
                    model: "ollama"
                };
            } else {
                const res = await fetch("/api/agent/chat", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        prompt,
                        model: selectedModel,
                        mode: activeAgentMode,
                        file_path: filePath || null,
                        file_content: fileContent
                    })
                });
                data = await res.json();
            }
            agentConversation.push({ role: "assistant", content: data.response });

            hideTyping();
            appendAIBubbleV2(data);

            // Update token estimate with response
            agentTokenEst += Math.ceil((data.response || "").length / 4);
            agentMsgCount++;
            if (statMessages) statMessages.textContent = agentMsgCount;
            if (statTokens)   statTokens.textContent   = agentTokenEst;

            const shortSpeech = data.response.replace(/```[\s\S]*?```/g, "").replace(/[#*`_]/g, "").trim().split("\n")[0].slice(0, 200);
            speakText(shortSpeech);

        } catch (err) {
            hideTyping();
            const errDiv = document.createElement("div");
            errDiv.className = "agent-msg-v2 agent-msg-ai";
            errDiv.innerHTML = `
                <div class="agent-msg-avatar"><span>D</span></div>
                <div class="agent-msg-content-wrap">
                    <div class="agent-msg-meta-row"><span class="agent-msg-sender">DOOM AI</span></div>
                    <div class="agent-msg-text" style="color:var(--neon-amber);">⚠ Agent error: ${escapeHtml(err.message)}</div>
                </div>`;
            agentChatFeed.appendChild(errDiv);
        } finally {
            if (btnAgentSend) { btnAgentSend.disabled = false; const lbl = document.getElementById("agent-send-label"); if(lbl) lbl.textContent = "Send"; }
            agentChatFeed.scrollTop = agentChatFeed.scrollHeight;
        }
    }

    /* ── Global: Copy code block ── */
    window.agentCopyCode = function(btn, code) {
        navigator.clipboard.writeText(code);
        btn.textContent = "✓ Copied!";
        setTimeout(() => { btn.textContent = "📋 Copy"; }, 1500);
    };

    /* ── Global: Save generated code directly to disk ── */
    window.agentSaveFile = async function(btn, suggestedPath, code) {
        const targetPath = window.prompt("💾 Save to file path:", suggestedPath);
        if (!targetPath) return;
        btn.textContent = "SAVING...";
        try {
            const res = await fetch("/api/agent/write_code_file", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ file_path: targetPath, content: code })
            });
            const data = await res.json();
            if (data.success) {
                btn.textContent = "✓ Saved!";
                speakText(`File saved to ${targetPath}, Sir Sujal.`);
            } else {
                btn.textContent = "⚠ Failed";
            }
        } catch { btn.textContent = "⚠ Error"; }
        setTimeout(() => { btn.textContent = "💾 Save to File"; }, 2500);
    };

    /* ── Global: Run code in terminal ── */
    window.agentRunTerminal = async function(btn, code) {
        const command = window.prompt("⚡ Execute command:", code.split("\n")[0]);
        if (!command) return;
        btn.textContent = "RUNNING...";
        try {
            const res = await fetch("/api/agent/run_code_terminal", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ command })
            });
            const data = await res.json();
            btn.textContent = data.success ? "✓ Done!" : "⚠ Error";
            if (data.output) {
                const outDiv = document.createElement("div");
                outDiv.style.cssText = "font-family:var(--font-mono); font-size:0.72rem; color:#9CF0C4; background:rgba(0,0,0,0.4); padding:0.4rem 0.65rem; border-radius:4px; margin-top:0.4rem; white-space:pre-wrap;";
                outDiv.textContent = data.output;
                btn.closest(".agent-code-box").appendChild(outDiv);
            }
            speakText(`Command executed, Sir Sujal.`);
        } catch { btn.textContent = "⚠ Error"; }
        setTimeout(() => { btn.textContent = "⚡ Run"; }, 2500);
    };

    // ─────────────────────────────────────────────────────────────────────────
    // DOOM V3: PRIMARY NAVIGATION CONTROLLER & VIEW LOADERS
    // ─────────────────────────────────────────────────────────────────────────
    function switchDOOMView(targetView) {
        if (!targetView) return;
        const navBtns = document.querySelectorAll(".nav-btn, .v3-nav-btn, [data-view]");
        navBtns.forEach(b => {
            if (b.dataset.view === targetView) {
                b.classList.add("active");
            } else if (b.classList.contains("nav-btn") || b.classList.contains("v3-nav-btn")) {
                b.classList.remove("active");
            }
        });

        document.querySelectorAll(".view-panel").forEach(p => p.classList.remove("active"));
        const panel = document.getElementById(`view-${targetView}`);
        if (panel) panel.classList.add("active");

        if (targetView === "tasks") { loadTasksView(); loadResumableTasks(); }
        if (targetView === "system") loadSystemView();
        if (targetView === "activity") refreshAuditLogs();
        if (targetView === "workspace") loadWorkspaceOverview();
        if (targetView === "memory") {
            refreshFacts();
            refreshEpisodes();
            if (typeof loadMemoryProfile === "function") loadMemoryProfile();
        }
        if (targetView === "home") { updateGreeting(); loadWorkContext(); }
    }
    window.switchDOOMView = switchDOOMView;

    function setupDOOMV3Nav() {
        const navBtns = document.querySelectorAll(".nav-btn, .v3-nav-btn, [data-view]");
        navBtns.forEach(btn => {
            btn.addEventListener("click", (e) => {
                const targetView = btn.dataset.view;
                if (targetView) {
                    switchDOOMView(targetView);
                }
            });
        });

        // Brand logo click navigates to Home
        const brand = document.querySelector(".header-brand");
        if (brand) {
            brand.style.cursor = "pointer";
            brand.addEventListener("click", () => switchDOOMView("home"));
        }
    }

    function setupControlCenterSubnav() {
        // Support both old .cc-subnav-btn and new .subnav-btn selectors
        const ccBtns = document.querySelectorAll(".subnav-btn, .cc-subnav-btn");
        ccBtns.forEach(btn => {
            btn.addEventListener("click", () => {
                const targetCC = btn.dataset.cc;
                ccBtns.forEach(b => b.classList.remove("active"));
                btn.classList.add("active");

                // Support both old .cc-section-panel and new .system-panel selectors
                document.querySelectorAll(".system-panel, .cc-section-panel").forEach(p => p.classList.remove("active"));
                // Try new panel naming first (cc-panel-hardware for the hardware tab)
                let panel = document.getElementById(`cc-panel-${targetCC}`);
                if (!panel) panel = document.getElementById(`cc-panel-telemetry`);
                if (panel) panel.classList.add("active");
            });
        });
    }

    function updateGreeting() {
        const hour = new Date().getHours();
        const greetingEl = document.getElementById("home-greeting-text");
        if (!greetingEl) return;
        if (hour < 12) greetingEl.textContent = "Good morning, Sir.";
        else if (hour < 17) greetingEl.textContent = "Good afternoon, Sir.";
        else greetingEl.textContent = "Good evening, Sir.";
    }

    async function loadTasksView() {
        const container = document.getElementById("tasks-active-container");
        const historyGrid = document.getElementById("tasks-history-grid");
        try {
            const res = await fetch("/api/tasks");
            // Phase 3 (DOOM UI): a denied/failed fetch must read as "unknown", never as a
            // confident "no active task" -- and must not leave the initial skeleton loader
            // frozen forever if this was the only call. res.ok was not being checked at all
            // before, so a 401 body (no active_task/history keys) silently fell through to the
            // same empty-state branches a genuinely-empty, successful response would take.
            if (res.status === 401 || res.status === 403) {
                if (container) container.innerHTML = `<div class="task-card-v3"><span style="color:var(--text-muted); font-size:0.85rem;">Unlock ASK to see task status.</span></div>`;
                if (historyGrid) historyGrid.innerHTML = `<span style="color:var(--text-muted); font-size:0.8rem;">Unlock ASK to see task history.</span>`;
                return;
            }
            if (!res.ok) throw new Error("HTTP " + res.status);
            const data = await res.json();

            if (data.active_task && container) {
                const t = data.active_task;
                if (t.status === "WAITING_FOR_APPROVAL") {
                    // V14.x: System A's legacy per-tool HIGH/CRITICAL-risk approval gate -- this
                    // task cannot progress on its own; the owner must approve or reject it here.
                    // The browser never sees operation_token/pending_tool_call/raw args -- only
                    // the safe summary from GET /api/tasks/{id}/pending_approval.
                    container.innerHTML = `
                        <div class="task-card-v3" style="border-color: var(--yellow, #e5b800);">
                            <div style="display:flex; justify-content:space-between; align-items:center;">
                                <span class="active-task-tag">⚠ WAITING FOR YOUR APPROVAL // ${escapeHtml(t.task_id)}</span>
                            </div>
                            <h3 style="color:#ffffff; font-size:1.1rem; margin:0.4rem 0;">${escapeHtml(t.goal)}</h3>
                            <div id="pending-approval-detail-${escapeHtml(t.task_id)}" style="font-size:0.85rem; color:var(--text-secondary); margin:0.5rem 0;">Loading approval details…</div>
                            <div style="display:flex; gap:0.5rem; margin-top:0.5rem;">
                                <button class="approve-pending-btn" data-task-id="${escapeHtml(t.task_id)}" style="padding:6px 14px; border-radius:4px; background:var(--green); color:#000; border:none; cursor:pointer;">Approve</button>
                                <button class="reject-pending-btn" data-task-id="${escapeHtml(t.task_id)}" style="padding:6px 14px; border-radius:4px; background:var(--red); color:#fff; border:none; cursor:pointer;">Reject (cancels task)</button>
                            </div>
                            <div class="pending-approval-message" style="font-size:0.8rem; color:var(--text-muted); margin-top:0.5rem;"></div>
                        </div>
                    `;
                    loadPendingApprovalDetail(t.task_id);
                    wirePendingApprovalButtons(container);
                } else {
                    container.innerHTML = `
                        <div class="task-card-v3" style="border-color: var(--neon-cyan);">
                            <div style="display:flex; justify-content:space-between; align-items:center;">
                                <span class="active-task-tag">◉ RUNNING // ${t.task_id}</span>
                                <span class="active-task-pct">${t.progress}%</span>
                            </div>
                            <h3 style="color:#ffffff; font-size:1.1rem; margin:0.4rem 0;">${t.goal}</h3>
                            <div class="task-progress-bar-wrap">
                                <div class="task-progress-fill" style="width: ${t.progress}%;"></div>
                            </div>
                            <div style="font-size:0.8rem; color:var(--text-secondary); margin-bottom:0.6rem;">Current: <strong>${t.current_step}</strong></div>
                            <ul class="task-steps-checklist">
                                ${(t.steps || []).map(s => {
                                    const icon = s.status === 'completed' ? '✓' : (s.status === 'active' ? '◉' : '○');
                                    return `<li class="task-step-item ${s.status}"><span>${icon}</span> <span>${s.description}</span></li>`;
                                }).join("")}
                            </ul>
                        </div>
                    `;
                }
            } else if (container) {
                container.innerHTML = `<div class="task-card-v3"><span style="color:var(--text-muted); font-size:0.85rem;">No active task running. Initiate a goal from Home or Chat to watch the execution loop.</span></div>`;
            }

            if (historyGrid && data.history) {
                if (data.history.length === 0) {
                    historyGrid.innerHTML = `<span style="color:var(--text-muted); font-size:0.8rem;">No previous tasks recorded yet.</span>`;
                } else {
                    historyGrid.innerHTML = data.history.map(t => `
                        <div class="task-card-v3">
                            <div style="display:flex; justify-content:space-between; align-items:center;">
                                <span style="font-size:0.7rem; font-family:var(--font-mono); color:var(--text-muted);">${t.created_at || ''}</span>
                                <span class="status-${t.status === 'COMPLETED' ? 'live' : 'ready'}" style="font-size:0.65rem; padding:2px 6px; border-radius:3px;">${t.status}</span>
                            </div>
                            <strong style="color:#ffffff; font-size:0.9rem;">${t.goal}</strong>
                            <div style="font-size:0.75rem; color:var(--text-secondary);">${t.result ? t.result.slice(0, 140) + '...' : 'In progress...'}</div>
                            <div style="font-size:0.7rem; font-family:var(--font-mono); color:var(--neon-cyan); margin-top:0.3rem;">
                                Tools: ${(t.tools_used || []).join(', ') || 'Direct'} • Duration: ${t.duration_ms || 0}ms
                            </div>
                        </div>
                    `).join("");
                }
            }
        } catch (e) {
            console.error("Tasks fetch error:", e);
            // Honest "unknown", not a silent no-op that leaves the page-load skeleton loader
            // frozen in place forever if this call never succeeds.
            if (container) container.innerHTML = `<div class="task-card-v3"><span style="color:var(--text-muted); font-size:0.85rem;">Task status unavailable right now.</span></div>`;
            if (historyGrid) historyGrid.innerHTML = `<span style="color:var(--text-muted); font-size:0.8rem;">Task history unavailable right now.</span>`;
        }
    }

    // Phase 4/5 (DOOM UI): task-awareness for paused/failed, resumable tasks. Both routes already
    // existed and were already authorized (GET /api/tasks/resumable since V14.12's safe
    // projection, POST /api/tasks/{id}/resume since V14.4) -- this wires an existing,
    // already-safe-projected capability into a view for the first time.
    //
    // Phase 5 / 5.1 audit findings addressed here (see V14_PHASE5_PRODUCTION_HARDENING_REPORT.md
    // and V14_PHASE5_1_TASK_INTEGRITY_REPORT.md):
    // (a) resume_task() only restores STATE -- by this engine's own documented design
    //     ("CognitiveState is never persisted"), nothing re-executes automatically afterward. The
    //     UI action is labelled "Restore Checkpoint", not "Resume" -- it does not resume
    //     execution, and it never silently resubmits the goal on the owner's behalf.
    // (b) task_engine.py now fails closed, inside the engine itself, under the same lock that
    //     guards self._active_task: resume_task() raises TaskConflictError (-> HTTP 409) instead
    //     of silently swapping the active-task slot while a different task is genuinely locked
    //     by a live worker (task_concurrency_manager), and create_task() checkpoints a still-
    //     locked previous task before replacing it instead of dropping it. The client-side check
    //     below is now a courtesy (avoids an unnecessary round trip for the common case); the
    //     route handles the authoritative 409 either way.
    // (c) a corrupted/unreadable checkpoint is reported as RECOVERY_REQUIRED, never relabelled as
    //     a successful restore.
    async function loadResumableTasks() {
        const section = document.getElementById("tasks-resumable-section");
        const list = document.getElementById("tasks-resumable-list");
        if (!section || !list) return;
        try {
            const res = await fetch("/api/tasks/resumable");
            if (!res.ok) { section.hidden = true; return; }
            const data = await res.json();
            const tasks = data.resumable_tasks || [];
            if (!tasks.length) { section.hidden = true; return; }
            section.hidden = false;
            list.innerHTML = tasks.map(t => `
                <div class="task-card-v3" data-task-id="${escapeHtml(t.task_id)}">
                    <div style="display:flex; justify-content:space-between; align-items:center;">
                        <span style="font-size:0.65rem; padding:2px 6px; border-radius:3px; color:var(--amber);">${escapeHtml(t.status)}</span>
                        <button class="resume-task-btn" data-task-id="${escapeHtml(t.task_id)}" style="padding:4px 12px; border-radius:4px; background:var(--cyan-dim); color:var(--cyan); border:1px solid var(--border-mid); cursor:pointer; font-size:0.72rem;">Restore Checkpoint</button>
                    </div>
                    <strong style="color:#ffffff; font-size:0.9rem;">${escapeHtml(t.goal || "")}</strong>
                    ${t.error ? `<div style="font-size:0.75rem; color:var(--text-secondary);">${escapeHtml(String(t.error).slice(0, 140))}</div>` : ""}
                    <div style="font-size:0.7rem; color:var(--text-muted); margin-top:0.3rem;">Restores this task's last saved state. It does not resume execution or resend your request -- you do that yourself, afterward.</div>
                    <div class="resume-task-note" style="font-size:0.75rem; color:var(--text-secondary); margin-top:0.4rem;"></div>
                </div>
            `).join("");
            list.querySelectorAll(".resume-task-btn").forEach(btn => {
                btn.addEventListener("click", async () => {
                    const taskId = btn.dataset.taskId;
                    const card = btn.closest(".task-card-v3");
                    const note = card ? card.querySelector(".resume-task-note") : null;
                    // Client-side courtesy check only -- the route (task_engine.resume_task(),
                    // Phase 5.1) is the authoritative, lock-protected guard and returns 409 either
                    // way; this just avoids an unnecessary round trip for the common case.
                    try {
                        const activeRes = await fetch("/api/tasks");
                        if (activeRes.ok) {
                            const activeData = await activeRes.json();
                            const active = activeData.active_task;
                            if (active && active.task_id && active.task_id !== taskId) {
                                if (note) note.textContent = `Cannot restore: "${active.goal}" is currently active. Wait for it to finish first.`;
                                return;
                            }
                        }
                    } catch (e) { /* if the guard check itself fails, fall through to the attempt */ }
                    btn.disabled = true;
                    btn.textContent = "Restoring…";
                    let body = {};
                    try {
                        const r = await fetch(`/api/tasks/${encodeURIComponent(taskId)}/resume`, { method: "POST" });
                        body = await r.json().catch(() => ({}));
                        if (!r.ok) {
                            btn.disabled = false;
                            btn.textContent = "Restore Checkpoint";
                            if (note) note.textContent = body.detail || "Restore failed.";
                            return;
                        }
                    } catch (e) {
                        btn.disabled = false;
                        btn.textContent = "Restore Checkpoint";
                        if (note) note.textContent = "Restore failed.";
                        return;
                    }
                    // Show the honest "this did not execute anything" message before the list
                    // refresh (which will likely remove this card, since a restored task is no
                    // longer PAUSED/FAILED/PARTIAL_SUCCESS) can erase it. Never auto-resubmits the
                    // goal -- the owner reads it here and sends it themselves if they want to.
                    if (note) note.textContent = body.message || "";
                    loadTasksView();
                    setTimeout(loadResumableTasks, 4000);
                });
            });
        } catch (e) {
            // A genuine fetch failure hides the section rather than showing a stale/empty list --
            // this is a secondary awareness panel, not load-bearing like the active task card.
            section.hidden = true;
        }
    }

    // V14.x: System A approval recovery -- server-mediated, token-free. The approve/reject
    // buttons never see or send operation_token/pending_tool_call/raw args; approval acceptance
    // is reported separately from execution (Design A: the owner must repeat the original
    // request to continue -- see approve_pending's response "message").
    async function loadPendingApprovalDetail(taskId) {
        try {
            const res = await fetch(`/api/tasks/${taskId}/pending_approval`);
            if (!res.ok) return;
            const data = await res.json();
            const el = document.getElementById(`pending-approval-detail-${taskId}`);
            if (!el) return;
            el.textContent = data.pending ? `DOOM wants to: ${data.pending.summary}` : "No pending approval found for this task.";
        } catch (e) {
            console.error("Pending approval fetch error:", e);
        }
    }

    function wirePendingApprovalButtons(container) {
        container.querySelectorAll(".approve-pending-btn").forEach(btn => {
            btn.addEventListener("click", async () => {
                const taskId = btn.dataset.taskId;
                btn.disabled = true;
                const msgEl = container.querySelector(".pending-approval-message");
                try {
                    const res = await fetch(`/api/tasks/${taskId}/approve_pending`, {
                        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}"
                    });
                    const data = await res.json().catch(() => ({}));
                    if (msgEl) {
                        msgEl.textContent = (res.ok && data.ok)
                            ? (data.message || "Approved. This only clears the authorization -- it has not been run. Repeat your original request to continue.")
                            : `Could not approve: ${data.detail || "unknown error"}`;
                    }
                } catch (e) {
                    console.error("Approve-pending error:", e);
                    if (msgEl) msgEl.textContent = "Could not reach the server to approve this action.";
                }
                btn.disabled = false;
                loadTasksView();
            });
        });
        container.querySelectorAll(".reject-pending-btn").forEach(btn => {
            btn.addEventListener("click", async () => {
                const taskId = btn.dataset.taskId;
                btn.disabled = true;
                try {
                    await fetch(`/api/tasks/${taskId}/cancel`, {
                        method: "POST", headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ reason: "Rejected by owner" })
                    });
                } catch (e) {
                    console.error("Reject (cancel) error:", e);
                }
                btn.disabled = false;
                loadTasksView();
            });
        });
    }

    async function loadSystemView() {
        try {
            // Load Intelligence Providers Matrix
            const intelRes = await fetch("/api/system/intelligence");
            const intelData = await intelRes.json();
            const intelList = document.getElementById("cc-intelligence-list");
            if (intelList && intelData.providers) {
                intelList.textContent = "";
                intelData.providers.forEach(p => {
                    const card = document.createElement("div");
                    card.className = "intelligence-card" + (p.status === "READY" ? " active-provider" : "");
                    const dot = document.createElement("span");
                    dot.className = "intel-dot";
                    dot.style.background = p.status === "READY" ? "var(--green)" : "var(--text-muted)";
                    const nm = document.createElement("span");
                    nm.className = "intel-name";
                    nm.textContent = (p.priority ? p.priority + ". " : "") + p.name;
                    const detail = document.createElement("span");
                    detail.className = "intel-detail";
                    detail.textContent = (p.model || "") + " · " + (p.eligibility === "LOCAL_FREE" ? "Local · $0" :
                        p.eligibility === "FREE_ELIGIBLE" ? "Free tier · owner-attested" : "Not eligible (" + (p.reasons || []).join(", ") + ")");
                    const st = document.createElement("span");
                    st.className = "intel-status " + (p.status === "READY" ? "active" : "unavailable");
                    st.textContent = p.status === "READY" ? "Ready" : (p.status === "NOT_ELIGIBLE" ? "Skipped" : "Offline");
                    card.appendChild(dot); card.appendChild(nm); card.appendChild(detail); card.appendChild(st);
                    intelList.appendChild(card);
                });
            }

            // Load Tools Registry with Risk Levels — grouped by category
            const toolsRes = await fetch("/api/system/tools");
            const toolsData = await toolsRes.json();
            const toolsBadgeCount = document.getElementById("tools-badge-count");
            const toolsCatContainer = document.getElementById("tools-category-container");
            if (toolsBadgeCount && toolsData.count) toolsBadgeCount.textContent = `${toolsData.count} Tools`;

            if (toolsCatContainer && toolsData.tools) {
                // Group tools by category
                const toolCategories = {};
                const defaultCats = { system: 'System & OS', file: 'Files & Storage', browser: 'Browser & Web', code: 'Code & Dev', media: 'Media & Audio', ai: 'AI & Models', db: 'Database', network: 'Network', other: 'Other' };
                toolsData.tools.forEach(t => {
                    const catKey = (t.category || 'other').toLowerCase();
                    if (!toolCategories[catKey]) toolCategories[catKey] = [];
                    toolCategories[catKey].push(t);
                });

                // If no categories from API, group by name prefix
                if (Object.keys(toolCategories).length <= 1 && toolCategories.other) {
                    const tools = toolCategories.other;
                    delete toolCategories.other;
                    const nameCategories = { 'screenshot': 'system', 'cpu': 'system', 'ram': 'system', 'disk': 'system', 'process': 'system', 'file': 'file', 'read': 'file', 'write': 'file', 'browse': 'browser', 'web': 'browser', 'search': 'browser', 'code': 'code', 'python': 'code', 'run': 'code', 'music': 'media', 'audio': 'media', 'play': 'media', 'groq': 'ai', 'llm': 'ai', 'model': 'ai', 'postgres': 'db', 'db': 'db', 'sql': 'db', 'email': 'network', 'http': 'network', 'api': 'network' };
                    tools.forEach(t => {
                        const name = t.name.toLowerCase();
                        let assigned = 'other';
                        for (const [kw, cat] of Object.entries(nameCategories)) {
                            if (name.includes(kw)) { assigned = cat; break; }
                        }
                        if (!toolCategories[assigned]) toolCategories[assigned] = [];
                        toolCategories[assigned].push(t);
                    });
                }

                const riskDotClass = { 'SAFE': 'tool-item-safe', 'LOW': 'tool-item-low', 'MEDIUM': 'tool-item-medium', 'HIGH': 'tool-item-high', 'CRITICAL': 'tool-item-critical' };

                toolsCatContainer.innerHTML = Object.entries(toolCategories).map(([catKey, tools]) => {
                    const catName = defaultCats[catKey] || (catKey.charAt(0).toUpperCase() + catKey.slice(1));
                    const toolItems = tools.map(t => `
                        <div class="tool-item">
                            <span class="tool-item-dot ${riskDotClass[t.risk_level] || 'tool-item-low'}"></span>
                            <div>
                                <div class="tool-item-name">${t.name}</div>
                                <div class="tool-item-desc">${(t.description || '').slice(0, 60)}${t.description && t.description.length > 60 ? '...' : ''}</div>
                            </div>
                        </div>
                    `).join('');
                    return `
                        <div class="tool-category" id="cat-${catKey}">
                            <div class="tool-category-header" onclick="this.parentElement.classList.toggle('expanded')">
                                <div class="tool-cat-left">
                                    <span class="tool-cat-name">${catName}</span>
                                    <span class="tool-cat-count">${tools.length}</span>
                                </div>
                                <svg class="tool-cat-chevron" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"/></svg>
                            </div>
                            <div class="tool-items">${toolItems}</div>
                        </div>
                    `;
                }).join('');
            }
        } catch (e) {
            console.error("System view load error:", e);
        }
    }

    async function loadMemoryProfile() {
        try {
            const res = await fetch("/api/memory/profile");
            if (!res.ok) return;
            const p = await res.json();

            const profileBlock = document.getElementById("memory-profile-block");
            if (profileBlock) {
                profileBlock.innerHTML = `
                    <div class="memory-profile-name">${escapeHtml(p.name || 'Sujal')}</div>
                    <div class="memory-profile-role">${escapeHtml(p.title || 'Sir')}</div>
                    <span class="memory-profile-tag">${escapeHtml(p.access_level || 'Root / Level 10')}</span>
                `;
            }

            // Phase 3 (DOOM UI): human-readable rendering, fixed only after inspecting the real
            // contract (memory/user_profile.py). A preference value can be a plain string OR a
            // list (e.g. favorite_topics); a project is a {name, status, goal} dict, never a
            // string -- the previous `${v}`/`${pr}` template interpolation silently stringified
            // both via JS's default Object/Array toString(), producing "[object Object]" for a
            // dict value and an unreadable comma-joined run-on for a list. Nothing here invents
            // data: every value still comes straight from the same /api/memory/profile payload.
            const prefsBlock = document.getElementById("memory-prefs-block");
            if (prefsBlock) {
                const prefs = p.preferences || {};
                const entries = Object.entries(prefs);
                prefsBlock.innerHTML = entries.length
                    ? entries.map(([k, v]) => {
                        const display = Array.isArray(v) ? v.join(", ") : (v && typeof v === "object" ? JSON.stringify(v) : String(v));
                        return `<div class="memory-kv-item"><span class="memory-kv-key">${escapeHtml(k)}</span><span class="memory-kv-val">${escapeHtml(display)}</span></div>`;
                    }).join('')
                    : '<span class="empty-feed">No preferences stored yet.</span>';
            }

            const projBlock = document.getElementById("memory-projects-block");
            if (projBlock) {
                const projects = p.projects || [];
                projBlock.innerHTML = projects.length
                    ? projects.map(pr => {
                        if (pr && typeof pr === "object") {
                            const name = pr.name || "Untitled project";
                            const extra = [pr.status, pr.goal].filter(Boolean).join(" — ");
                            return `<div class="memory-kv-item"><span class="memory-kv-val"><strong>${escapeHtml(name)}</strong>${extra ? " — " + escapeHtml(extra) : ""}</span></div>`;
                        }
                        return `<div class="memory-kv-item"><span class="memory-kv-val">${escapeHtml(String(pr))}</span></div>`;
                    }).join('')
                    : '<span style="font-size:0.8rem;color:var(--text-secondary)">DOOM V3 — Personal AI OS</span>';
            }
        } catch (e) {
            console.log("Memory profile not loaded:", e.message);
        }
    }

    // Double-clap calibration button in System / Sensors
    const btnClapCalibrate = document.getElementById("btn-clap-calibrate");
    if (btnClapCalibrate) {
        btnClapCalibrate.addEventListener("click", async () => {
            btnClapCalibrate.textContent = "Calibrating (be quiet)...";
            try {
                const res = await fetch("/api/clap/calibrate", { method: "POST" });
                const data = await res.json();
                btnClapCalibrate.textContent = `Calibrated (${data.threshold} RMS)`;
                setTimeout(() => { btnClapCalibrate.textContent = "Calibrate Threshold"; }, 3000);
            } catch {
                btnClapCalibrate.textContent = "Calibration Failed";
                setTimeout(() => { btnClapCalibrate.textContent = "Calibrate Threshold"; }, 2500);
            }
        });
    }

    // Initial Data Loads & DOOM V3 Navigation Setup
    setupDOOMV3Nav();
    setupControlCenterSubnav();
    updateGreeting();
    refreshAuditLogs();
    refreshEpisodes();
    refreshFacts();
    loadToolsCatalogue();
    updateMusicUI();
    loadWorkContext();
    loadRecentActivity();

    // V14.10: Current Work panel (Home) -- the canonical, evidence-sourced Work Context API
    // (core/v14/work_context.py via GET /api/work_context, already used by request_triage's
    // deterministic query answers). Never infers a project/task itself; only ever shows what the
    // backend already verified (reliable_project: USER/IDE/GIT/DOOM_TASK), or an honest idle state.
    async function loadWorkContext() {
        const card = document.getElementById("home-current-work");
        const badge = document.getElementById("cw-badge");
        const body = document.getElementById("cw-body");
        const meta = document.getElementById("cw-meta");
        if (!card || !badge || !body) return;
        if (meta) meta.textContent = "";
        try {
            const res = await fetch("/api/work_context");
            if (res.status === 401 || res.status === 403) {
                // V14.10.1: a locked ASK session is an expected, legitimate state -- not a service
                // failure. Showing "unavailable" here would wrongly suggest something is broken.
                card.dataset.state = "locked";
                badge.textContent = "ASK locked";
                body.textContent = "Unlock ASK to see your current work context.";
                return;
            }
            if (!res.ok) throw new Error("HTTP " + res.status);
            const data = await res.json();
            const wc = (data && data.work_context) || {};
            const project = wc.reliable_project || null;
            const task = (wc.current_task && wc.current_task.value) || null;
            if (project || task) {
                card.dataset.state = "active";
                badge.textContent = "Active";
                const title = project ? `Project: ${project}` : `Task: ${task}`;
                const extra = [];
                if (project && task && task !== project) extra.push(task);
                if (wc.activity_type && wc.activity_type.value) extra.push(wc.activity_type.value);
                if (wc.ide && wc.ide.value) extra.push(wc.ide.value);
                if (wc.branch && wc.branch.value) extra.push("branch " + wc.branch.value);
                if (wc.current_file && wc.current_file.value) extra.push(wc.current_file.value);
                body.textContent = extra.length ? `${title} — ${extra.join(" · ")}` : title;
            } else {
                card.dataset.state = "idle";
                badge.textContent = "No active context";
                body.textContent = "No active project or task detected right now.";
            }
            // Phase 3 (DOOM UI): "last verified" is real evidence (core/v14/work_context.py's
            // last_updated epoch, already in this same response) -- shown only when present, never
            // computed/guessed client-side, and never implying this snapshot survives a restart.
            if (meta && wc.last_updated) {
                const d = new Date(wc.last_updated * 1000);
                meta.textContent = "Last verified " + d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
            }
        } catch (e) {
            card.dataset.state = "error";
            badge.textContent = "Unavailable";
            body.textContent = "Current work context is unavailable right now.";
        }
    }

    // Phase 3 (DOOM UI) 4.3: Workspace overview -- reuses the SAME /api/work_context payload
    // already used by Home's Current Work card (no new backend route, no filesystem access of
    // any kind). The full Cyber IDE iframe stays unloaded (no src set) until the owner explicitly
    // clicks to open it -- previously it eagerly loaded on every dashboard page load regardless
    // of whether Workspace was ever visited.
    async function loadWorkspaceOverview() {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v || "Unknown"; };
        try {
            const res = await fetch("/api/work_context");
            if (!res.ok) return;
            const data = await res.json();
            const wc = (data && data.work_context) || {};
            set("wo-project", wc.reliable_project);
            set("wo-workspace", wc.workspace && wc.workspace.value);
            set("wo-file", wc.current_file && wc.current_file.value);
            set("wo-branch", wc.branch && wc.branch.value);
        } catch (e) {
            // Leave the honest "Unknown" placeholders already in the markup.
        }
    }
    const btnOpenIde = document.getElementById("btn-open-ide");
    if (btnOpenIde) {
        btnOpenIde.addEventListener("click", () => {
            const frame = document.getElementById("workspace-ide-frame");
            const overview = document.getElementById("workspace-overview");
            if (frame && !frame.getAttribute("src")) frame.src = frame.dataset.src;
            if (frame) frame.hidden = false;
            if (overview) overview.hidden = true;
        });
    }

    // V14.11: Recent Activity (Home) -- a read-only, deduplicated projection over existing
    // canonical records (GET /api/activity/recent: task history, episodic memory, proactive
    // approvals; see dashboard/recent_activity.py). Fetched exactly ONCE, at initial page load only
    // (deliberately NOT re-fetched on every Home-view-switch like loadWorkContext() -- this function
    // only ever APPENDS rows, so a repeated call would duplicate them; this history also doesn't
    // change moment-to-moment the way live IDE/git state does, so a single load-time fetch is
    // sufficient and avoids both duplicate rows and an unnecessary extra call). Populates the feed
    // BEFORE any client-typed-command entry exists, in newest-first order (already sorted server-
    // side); addHomeActivity() below is completely untouched and keeps prepending new typed commands
    // above these on top, since a just-typed command is always more recent than any historical record.
    const ACTIVITY_DOT_TONE = {
        "Completed": "ok", "Approved": "ok",
        "Failed": "err", "Rejected": "err", "Expired": "err", "Revoked": "err",
        "Pending approval": "warn", "Cancelled": "warn", "Partially completed": "warn", "Needs recovery": "warn",
    };
    async function loadRecentActivity() {
        const feed = document.getElementById("home-recent-activity");
        if (!feed) return;
        try {
            const res = await fetch("/api/activity/recent?limit=3");
            if (res.status === 401 || res.status === 403) return; // ASK locked -- stay on the empty state, not an error
            if (!res.ok) return; // a genuine failure here degrades to "no backend activity shown", never a fake row
            const data = await res.json();
            const items = (data && data.items) || [];
            if (!items.length) return; // genuinely empty -- the existing empty-state placeholder stays
            const emptyState = document.getElementById("home-activity-empty");
            if (emptyState) emptyState.remove();
            items.forEach((it) => {
                const row = document.createElement("div");
                row.className = "home-activity-item";
                const dot = document.createElement("span");
                dot.className = "hai-dot" + (ACTIVITY_DOT_TONE[it.status] ? " hai-dot-" + ACTIVITY_DOT_TONE[it.status] : "");
                const text = document.createElement("span");
                text.className = "hai-text";
                text.textContent = `${it.status}: ${it.title}`;
                const timeEl = document.createElement("span");
                timeEl.className = "hai-time";
                timeEl.textContent = new Date(it.timestamp * 1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
                row.appendChild(dot); row.appendChild(text); row.appendChild(timeEl);
                feed.appendChild(row);
            });
        } catch (e) {
            // A genuine fetch failure (network/parse) leaves the feed exactly as it already was --
            // never a fabricated row, and the honest empty state remains if nothing else populated it.
        }
    }

    // Home activity feed update on command completion
    const origExecuteGoalRef = window._origExecuteGoal;
    function addHomeActivity(text) {
        const feed = document.getElementById("home-recent-activity");
        if (!feed) return;
        const emptyState = document.getElementById("home-activity-empty");
        if (emptyState) emptyState.remove();
        const item = document.createElement("div");
        item.className = "home-activity-item";
        const now = new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
        item.innerHTML = `<span class="hai-dot"></span><span class="hai-text">${escapeHtml(text.slice(0, 80))}</span><span class="hai-time">${now}</span>`;
        feed.insertBefore(item, feed.firstChild);
        // Phase 2 3.4: Home prefers 3 meaningful entries + a "View all" link to the full
        // Execution Timeline (view=activity) rather than a long repetitive feed.
        while (feed.children.length > 3) feed.removeChild(feed.lastChild);
    }

    // Patch executeGoal to update home activity feed
    const origExecuteGoal = executeGoal;
    async function executeGoalPatched(goalText) {
        await origExecuteGoal(goalText);
        addHomeActivity(goalText);
    }
    // Wire up command form with patched executor
    if (commandForm) {
        commandForm.removeEventListener('submit', commandForm._handler);
    }

    // Orb container state class manager (maps DoomState to CSS)
    function setOrbState(stateName) {
        const orb = document.getElementById("orb-container");
        if (!orb) return;
        orb.className = 'orb-container'; // reset
        if (stateName) orb.classList.add(`state-${stateName.toUpperCase()}`);
    }

    // Patch the WS message handler to update orb state class
    const origHandleTelemetry = handleTelemetryUpdate;
    function handleTelemetryUpdatePatched(data) {
        origHandleTelemetry(data);
        // Update home health pill
        const healthText = document.getElementById("home-health-text");
        if (healthText) healthText.textContent = `System healthy — CPU: ${Math.round(data.cpu_percent || 0)}% · RAM: ${Math.round(data.memory_percent || 0)}%`;
    }
});

