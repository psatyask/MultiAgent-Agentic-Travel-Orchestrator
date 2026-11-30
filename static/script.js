/* =========================================================
   MultiAgent-AgenticTravelPlanner — frontend
   ---------------------------------------------------------
   Works with your existing backend:
     POST /api/travel  -> { success, answer, thread_id, error }

   Optional live mode:
     POST /api/travel/stream  (Server-Sent Events)
     If this endpoint exists, the board shows the REAL agent and
     tool events from LangGraph. If not, it falls back to
     /api/travel and shows an estimated progress (marked ESTIMATED).
   ========================================================= */

let currentThreadId = localStorage.getItem("travel_thread_id") || null;
let latestAnswerMarkdown = "";

/* ---------------------------------------------------------
   1. Agents and tools
   Edit these to match your LangGraph node names and tools.
   `match` = words that identify the agent/tool in event names.
   --------------------------------------------------------- */

const AGENTS = [
    {
        id: "supervisor",
        flt: "SUP-01",
        name: "Supervisor Agent",
        icon: "🧭",
        role: "Reads your request and sends work to the right agents.",
        tools: ["openai", "langgraph"],
        match: ["supervisor", "router", "orchestrator", "planner", "manager"],
        estSeconds: 2,
    },
    {
        id: "flight",
        flt: "FLT-02",
        name: "Flight Agent",
        icon: "✈️",
        role: "Finds live flights between your origin and destination airports.",
        tools: ["aviationstack"],
        match: ["flight", "aviation"],
        estSeconds: 4,
    },
    {
        id: "hotel",
        flt: "HTL-03",
        name: "Hotel Agent",
        icon: "🏨",
        role: "Searches hotels that match your budget and dates.",
        tools: ["tavily"],
        match: ["hotel", "stay", "accommodation", "lodging"],
        estSeconds: 4,
    },
    {
        id: "destination",
        flt: "DST-04",
        name: "Destination Agent",
        icon: "🗺️",
        role: "Researches sights, local tips, weather and costs.",
        tools: ["tavily"],
        match: ["destination", "research", "sightseeing", "attraction", "places", "explore"],
        estSeconds: 4,
    },
    {
        id: "itinerary",
        flt: "ITN-05",
        name: "Itinerary Agent",
        icon: "📝",
        role: "Writes the final day-by-day plan with a budget breakdown.",
        tools: ["openai", "postgres"],
        match: ["itinerary", "writer", "final", "summar", "compose", "report"],
        estSeconds: null, // last step: runs until the answer arrives
    },
];

const TOOLS = {
    openai:        { label: "OpenAI GPT-6.2 Terra", match: ["openai", "chatopenai", "gpt", "llm", "chat_model", "chatmodel"] },
    langgraph:     { label: "LangGraph",         match: ["langgraph"] },
    aviationstack: { label: "AviationStack",     match: ["aviation", "flight"] },
    tavily:        { label: "Tavily Search",     match: ["tavily", "search", "web"] },
    postgres:      { label: "PostgreSQL memory", match: ["postgres", "checkpoint", "memory", "database"] },
};

const STATUS_TEXT = {
    queued:  "QUEUED",
    running: "IN FLIGHT",
    done:    "LANDED",
    skipped: "NOT USED",
};

/* ---------------------------------------------------------
   2. Run state
   --------------------------------------------------------- */

const run = {
    active: false,
    mode: "live",
    startTime: 0,
    timerId: null,
    rafId: null,
    simTimers: [],
    agentOrder: [],          // ids in board order (includes any unknown agents)
    agentStatus: {},         // id -> queued | running | done | skipped
    agentMeta: {},           // id -> agent object
    toolCounts: {},          // key -> number of calls
    toolActive: {},          // key -> number of calls in progress
    lastChange: 0,
    shownProgress: 0,
    targetProgress: 0,
    finished: false,
};

/* ---------------------------------------------------------
   3. Small helpers
   --------------------------------------------------------- */

const $ = (id) => document.getElementById(id);

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function elapsedText(ms) {
    const total = Math.floor(ms / 1000);
    const m = String(Math.floor(total / 60)).padStart(2, "0");
    const s = String(total % 60).padStart(2, "0");
    return `${m}:${s}`;
}

function findAgentId(name) {
    if (!name) return null;
    const n = String(name).toLowerCase();

    for (const agent of Object.values(run.agentMeta)) {
        if (agent.id === n) return agent.id;
    }
    for (const agent of AGENTS) {
        if (agent.match.some((word) => n.includes(word))) return agent.id;
    }
    return null;
}

function findToolKey(name) {
    if (!name) return null;
    const n = String(name).toLowerCase();

    if (TOOLS[n]) return n;
    for (const [key, tool] of Object.entries(TOOLS)) {
        if (tool.match.some((word) => n.includes(word))) return key;
    }
    return null;
}

/* Guess origin / destination from the text, only for the route labels */
function guessRoute(query) {
    const q = ` ${query.toLowerCase()} `;
    const stop = new Set(["a", "the", "day", "days", "complete", "budget", "full", "my", "week", "weekend"]);
    const end = String.raw`(?=\s+(?:to|from|with|under|including|for|on|in|and)\b|[.,!?]|$)`;

    const clean = (text) => {
        if (!text) return null;
        const words = text.trim().split(/\s+/).filter((w) => !stop.has(w) && !/^\d+$/.test(w));
        if (!words.length) return null;
        const label = words.join(" ").toUpperCase();
        return label.length > 14 ? label.slice(0, 13) + "…" : label;
    };

    const fromMatch = q.match(new RegExp(String.raw`\bfrom\s+([a-z][a-z\s]*?)` + end));
    const toMatch = q.match(new RegExp(String.raw`\bto\s+([a-z][a-z\s]*?)` + end));
    let tripMatch = null;

    for (const m of q.matchAll(/([a-z]+)\s+trip\b/g)) {
        if (!stop.has(m[1])) { tripMatch = m; break; }
    }

    let origin = clean(fromMatch && fromMatch[1]);
    let dest = clean(toMatch && toMatch[1]) || clean(tripMatch && tripMatch[1]);

    if (/all countr|global|worldwide/.test(q)) {
        origin = origin || "WORLD";
        dest = dest || "WORLD";
    }

    return { origin: origin || "ORIGIN", dest: dest || "DESTINATION" };
}

/* ---------------------------------------------------------
   4. Crew cards (always visible)
   --------------------------------------------------------- */

function renderCrew() {
    const grid = $("crewGrid");
    if (!grid) return; // crew cards are not on the page
    grid.innerHTML = "";

    AGENTS.forEach((agent) => {
        const card = el("div", "crew-card");
        card.id = `crew-${agent.id}`;

        const top = el("div", "crew-top");
        top.append(el("div", "crew-icon", agent.icon), el("div", "crew-state", "STANDBY"));

        const tools = el("div", "crew-tools");
        agent.tools.forEach((key) => tools.append(el("span", "mini-chip", TOOLS[key]?.label || key)));

        card.append(top, el("div", "crew-name", agent.name), el("div", "crew-role", agent.role), tools);
        grid.append(card);
    });
}

function setCrewCard(id, status) {
    const card = $(`crew-${id}`);
    if (!card) return;

    card.classList.remove("running", "done");
    if (status === "running" || status === "done") card.classList.add(status);

    const state = card.querySelector(".crew-state");
    state.textContent = { queued: "QUEUED", running: "WORKING", done: "DONE", skipped: "STANDBY" }[status] || "STANDBY";
}

function resetCrewCards() {
    AGENTS.forEach((agent) => setCrewCard(agent.id, "standby"));
}

/* ---------------------------------------------------------
   5. Mission control panel
   --------------------------------------------------------- */

function setStatusPill(state, text) {
    const pill = $("statusPill");
    pill.classList.remove("busy", "error");
    if (state) pill.classList.add(state);
    $("statusText").textContent = text;
}

function addLog(parts) {
    // parts: [[text, className], ...]
    const list = $("logList");
    const item = el("li");

    item.append(el("span", "t", elapsedText(Date.now() - run.startTime)));
    parts.forEach(([text, cls]) => item.append(el("span", cls || "", text)));

    list.append(item);
    list.scrollTop = list.scrollHeight;
}

function addBoardRow(agent) {
    const row = el("div", "board-row");
    row.id = `row-${agent.id}`;

    const toolsText = agent.tools.map((key) => TOOLS[key]?.label || key).join(", ") || "—";

    row.append(
        el("span", "flt", agent.flt),
        el("span", "agent-cell", `${agent.icon} ${agent.name}`),
        el("span", "tool-cell", toolsText),
        el("span", "status-cell", STATUS_TEXT.queued),
    );

    $("boardRows").append(row);

    run.agentOrder.push(agent.id);
    run.agentMeta[agent.id] = agent;
    run.agentStatus[agent.id] = "queued";
}

/* An agent we did not know about showed up in the live events */
function addUnknownAgent(name) {
    const id = String(name).toLowerCase().replace(/[^a-z0-9_]+/g, "_");
    if (run.agentMeta[id]) return id;

    const n = run.agentOrder.length + 1;
    const label = String(name).replace(/[_-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

    addBoardRow({
        id,
        flt: `AGT-${String(n).padStart(2, "0")}`,
        name: label,
        icon: "🤖",
        tools: [],
    });
    return id;
}

function addToolChip(key, label) {
    if ($(`chip-${key}`)) return;

    const chip = el("span", "tool-chip");
    chip.id = `chip-${key}`;
    chip.append(el("span", "tool-dot"), el("span", "", label), el("span", "tool-count", ""));
    $("toolChips").append(chip);

    run.toolCounts[key] = 0;
    run.toolActive[key] = 0;
}

function setAgentStatus(id, status) {
    if (!run.agentMeta[id] || run.agentStatus[id] === status) return;

    const previous = run.agentStatus[id];
    run.agentStatus[id] = status;
    run.lastChange = Date.now();

    const row = $(`row-${id}`);
    const cell = row.querySelector(".status-cell");
    row.classList.remove("running", "done", "skipped");
    if (status !== "queued") row.classList.add(status);

    cell.textContent = STATUS_TEXT[status];
    cell.classList.remove("flip");
    void cell.offsetWidth; // restart the flip animation
    cell.classList.add("flip");

    setCrewCard(id, status);

    const agent = run.agentMeta[id];

    if (status === "running") {
        $("mcTitle").textContent = `${agent.name} is working…`;
        setStatusPill("busy", `${agent.name} running`);
        addLog([[agent.name, "agent"], [" took off"]]);
    } else if (status === "done" && previous === "running") {
        addLog([[agent.name, "agent"], [" landed ", ""], ["✓", "ok"]]);
    }

    updateTargetProgress();
}

function setToolActive(key, isActive, label, detail) {
    if (!key) return;
    if (!$(`chip-${key}`)) addToolChip(key, label || TOOLS[key]?.label || key);

    const chip = $(`chip-${key}`);
    const name = TOOLS[key]?.label || label || key;

    if (isActive) {
        run.toolActive[key] += 1;
        run.toolCounts[key] += 1;
        addLog([["→ ", "tool"], [name, "tool"], [detail ? `  ${detail}` : "  called"]]);
    } else {
        run.toolActive[key] = Math.max(0, run.toolActive[key] - 1);
    }

    chip.classList.toggle("active", run.toolActive[key] > 0);
    chip.classList.toggle("used", run.toolCounts[key] > 0);
    chip.querySelector(".tool-count").textContent = run.toolCounts[key] ? `×${run.toolCounts[key]}` : "";
}

function clearActiveTools() {
    Object.keys(run.toolActive).forEach((key) => {
        run.toolActive[key] = 0;
        $(`chip-${key}`)?.classList.remove("active");
    });
}

/* Progress = finished agents + half of the running ones */
function updateTargetProgress() {
    const ids = run.agentOrder.filter((id) => run.agentStatus[id] !== "skipped");
    if (!ids.length) return;

    let score = 0;
    ids.forEach((id) => {
        if (run.agentStatus[id] === "done") score += 1;
        if (run.agentStatus[id] === "running") score += 0.5;
    });

    run.targetProgress = run.finished ? 1 : Math.min(0.96, score / ids.length);
}

/* Moves the plane along the arc and draws the flown trail */
function animateRoute() {
    const path = $("routePath");
    const flown = $("routeFlown");
    const plane = $("plane");
    const length = path.getTotalLength();

    flown.style.strokeDasharray = `${length}`;

    const tick = () => {
        // While waiting, creep forward a little so the plane never looks frozen
        let target = run.targetProgress;
        if (!run.finished && run.active) {
            const total = Math.max(1, run.agentOrder.length);
            const waited = (Date.now() - run.lastChange) / 1000;
            target = Math.min(0.97, target + (0.45 / total) * (1 - Math.exp(-waited / 12)));
        }

        run.shownProgress += (target - run.shownProgress) * 0.06;
        if (Math.abs(target - run.shownProgress) < 0.0005) run.shownProgress = target;

        const p = Math.max(0, Math.min(1, run.shownProgress));
        const point = path.getPointAtLength(p * length);
        const ahead = path.getPointAtLength(Math.min(length, p * length + 1));
        const behind = path.getPointAtLength(Math.max(0, p * length - 1));
        const angle = Math.atan2(ahead.y - behind.y, ahead.x - behind.x) * (180 / Math.PI);

        plane.setAttribute("transform", `translate(${point.x} ${point.y}) rotate(${angle})`);
        flown.style.strokeDashoffset = `${length * (1 - p)}`;

        const percent = Math.round(p * 100);
        $("progressFill").style.width = `${percent}%`;
        $("progressText").textContent = `${percent}%`;

        if (run.active || Math.abs(target - run.shownProgress) > 0.001) {
            run.rafId = requestAnimationFrame(tick);
        }
    };

    cancelAnimationFrame(run.rafId);
    run.rafId = requestAnimationFrame(tick);
}

function startMission(message) {
    // Reset state
    run.simTimers.forEach(clearTimeout);
    Object.assign(run, {
        active: true,
        mode: "live",
        startTime: Date.now(),
        lastChange: Date.now(),
        simTimers: [],
        agentOrder: [],
        agentStatus: {},
        agentMeta: {},
        toolCounts: {},
        toolActive: {},
        shownProgress: 0,
        targetProgress: 0,
        finished: false,
    });

    $("boardRows").innerHTML = "";
    $("toolChips").innerHTML = "";
    $("logList").innerHTML = "";
    $("routeSvg").closest(".route-stage").classList.remove("landed");
    resetCrewCards();

    AGENTS.forEach(addBoardRow);
    Object.entries(TOOLS).forEach(([key, tool]) => addToolChip(key, tool.label));

    const route = guessRoute(message);
    $("originCode").textContent = route.origin;
    $("destCode").textContent = route.dest;

    $("mcTitle").textContent = "Preparing your flight plan…";
    setModeTag("live");
    $("mcTimer").textContent = "00:00";

    clearInterval(run.timerId);
    run.timerId = setInterval(() => {
        $("mcTimer").textContent = elapsedText(Date.now() - run.startTime);
    }, 250);

    $("missionControl").classList.remove("hidden");
    $("missionControl").scrollIntoView({ behavior: "smooth", block: "start" });

    setStatusPill("busy", "Crew is working");
    addLog([["Tower: ", "agent"], [`request received for ${route.origin} → ${route.dest}`]]);

    animateRoute();
}

function setModeTag(mode) {
    run.mode = mode;
    const tag = $("modeTag");

    if (mode === "live") {
        tag.textContent = "LIVE";
        tag.classList.remove("estimated");
        tag.title = "Showing real agent and tool events from the backend.";
    } else {
        tag.textContent = "ESTIMATED";
        tag.classList.add("estimated");
        tag.title = "The backend has no /api/travel/stream endpoint, so this progress is an estimate, not real agent events.";
    }
}

function finishMission(success) {
    run.simTimers.forEach(clearTimeout);
    run.simTimers = [];
    clearInterval(run.timerId);
    clearActiveTools();

    run.agentOrder.forEach((id) => {
        const status = run.agentStatus[id];
        if (!success) {
            if (status === "running") setAgentStatus(id, "queued");
            return;
        }
        if (status === "running") setAgentStatus(id, "done");
        // In live mode, an agent with no events didn't run.
        // In estimated mode we can't know, so treat all as done.
        if (status === "queued") setAgentStatus(id, run.mode === "live" ? "skipped" : "done");
    });

    const time = elapsedText(Date.now() - run.startTime);
    $("mcTimer").textContent = time;

    if (success) {
        run.finished = true;
        run.targetProgress = 1;
        $("routeSvg").closest(".route-stage").classList.add("landed");
        $("mcTitle").textContent = `Landed — plan ready in ${time}`;
        setStatusPill(null, "Plan ready");
        addLog([["Tower: ", "agent"], ["all agents landed. Plan ready ", ""], ["✓", "ok"]]);
    } else {
        $("mcTitle").textContent = "Flight aborted";
        setStatusPill("error", "Something went wrong");
        addLog([["Tower: ", "agent"], ["request failed", "err"]]);
    }

    run.active = false;
}

/* ---------------------------------------------------------
   6. Live mode: /api/travel/stream (Server-Sent Events)
   Event shapes (one JSON object per "data:" line):
     {"type":"agent","name":"flight_agent","status":"start"|"end"}
     {"type":"tool","name":"tavily_search","status":"start"|"end","detail":"hotels in Tokyo"}
     {"type":"log","message":"anything"}
     {"type":"done","answer":"...markdown...","thread_id":"..."}
     {"type":"error","error":"message"}
   --------------------------------------------------------- */

function handleStreamEvent(event) {
    if (!event || !event.type) return;

    if (event.type === "agent") {
        const id = findAgentId(event.name) || addUnknownAgent(event.name);
        setAgentStatus(id, event.status === "end" ? "done" : "running");
        return;
    }

    if (event.type === "tool") {
        const key = findToolKey(event.name) || String(event.name).toLowerCase();
        setToolActive(key, event.status !== "end", event.name, event.detail);

        // A tool call means its agent is running
        if (event.agent) {
            const id = findAgentId(event.agent);
            if (id && run.agentStatus[id] === "queued") setAgentStatus(id, "running");
        }
        return;
    }

    if (event.type === "log" && event.message) {
        addLog([[String(event.message)]]);
    }
}

/* Returns {answer, thread_id}, or null if the stream endpoint doesn't exist */
async function runLive(message) {
    let response;

    try {
        response = await fetch("/api/travel/stream", {
            method: "POST",
            headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
            body: JSON.stringify({ message, thread_id: currentThreadId }),
        });
    } catch {
        return null;
    }

    const type = response.headers.get("content-type") || "";
    if (!response.ok || !type.includes("text/event-stream") || !response.body) {
        return null;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });

        let split;
        while ((split = buffer.indexOf("\n\n")) !== -1) {
            const chunk = buffer.slice(0, split);
            buffer = buffer.slice(split + 2);

            const data = chunk
                .split("\n")
                .filter((line) => line.startsWith("data:"))
                .map((line) => line.slice(5).trim())
                .join("\n");

            if (!data) continue;

            let event;
            try {
                event = JSON.parse(data);
            } catch {
                continue;
            }

            if (event.type === "done") {
                return { answer: event.answer || "", thread_id: event.thread_id };
            }
            if (event.type === "error") {
                throw new Error(event.error || "Something went wrong.");
            }
            handleStreamEvent(event);
        }
    }

    throw new Error("The connection closed before the plan was finished.");
}

/* ---------------------------------------------------------
   7. Fallback: /api/travel with estimated progress
   --------------------------------------------------------- */

function startEstimatedTimeline() {
    setModeTag("estimated");
    addLog([["Tower: ", "agent"], ["live agent events not connected, showing estimated progress"]]);

    let delay = 300;

    AGENTS.forEach((agent, index) => {
        run.simTimers.push(setTimeout(() => {
            if (!run.active) return;

            const prev = AGENTS[index - 1];
            if (prev) {
                prev.tools.forEach((key) => setToolActive(key, false));
                setAgentStatus(prev.id, "done");
            }

            setAgentStatus(agent.id, "running");
            agent.tools.forEach((key) => setToolActive(key, true));
        }, delay));

        if (agent.estSeconds) delay += agent.estSeconds * 1000;
    });
}

async function runClassic(message) {
    startEstimatedTimeline();

    const response = await fetch("/api/travel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, thread_id: currentThreadId }),
    });

    let data;
    try {
        data = await response.json();
    } catch {
        throw new Error(`Server returned an invalid response (HTTP ${response.status}).`);
    }

    if (!response.ok || !data.success) {
        throw new Error(data.error || "Something went wrong.");
    }

    return { answer: data.answer, thread_id: data.thread_id };
}

/* ---------------------------------------------------------
   8. UI actions (same names as before)
   --------------------------------------------------------- */

function setPrompt(text) {
    const input = $("userInput");
    input.value = text;
    input.focus();
}

function setLoading(isLoading) {
    $("sendBtn").disabled = isLoading;
    $("btnText").classList.toggle("hidden", isLoading);
    $("btnLoader").classList.toggle("hidden", !isLoading);
}

function showError(message) {
    const errorBox = $("errorBox");
    errorBox.textContent = message;
    errorBox.classList.remove("hidden");
}

function hideError() {
    const errorBox = $("errorBox");
    errorBox.classList.add("hidden");
    errorBox.textContent = "";
}

function renderMarkdown(markdown) {
    if (typeof marked === "undefined") return null;
    const html = marked.parse(markdown);
    return typeof DOMPurify !== "undefined" ? DOMPurify.sanitize(html) : html;
}

function showResult(answer, threadId) {
    latestAnswerMarkdown = answer;

    const resultBox = $("resultBox");
    const html = renderMarkdown(answer);

    if (html !== null) {
        resultBox.innerHTML = html;
    } else {
        resultBox.innerText = answer;
    }

    $("threadInfo").textContent = `Thread ID: ${threadId}`;

    // Chips for the agents that worked on this plan
    const used = $("usedAgents");
    used.innerHTML = "";
    run.agentOrder
        .filter((id) => run.agentStatus[id] === "done")
        .forEach((id) => {
            const agent = run.agentMeta[id];
            used.append(el("span", "mini-chip", `${agent.icon} ${agent.name}`));
        });

    const resultSection = $("resultSection");
    resultSection.classList.remove("hidden");
    resultSection.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function sendMessage() {
    if (run.active) return;

    hideError();

    const message = $("userInput").value.trim();

    if (!message) {
        showError("Please enter your travel request first.");
        return;
    }

    setLoading(true);
    $("resultSection").classList.add("hidden");
    startMission(message);

    try {
        let result = await runLive(message);
        if (result === null) {
            result = await runClassic(message);
        }

        currentThreadId = result.thread_id;
        if (currentThreadId) localStorage.setItem("travel_thread_id", currentThreadId);

        finishMission(true);

        // Let the plane land before showing the plan
        await new Promise((resolve) => setTimeout(resolve, 700));
        showResult(result.answer, result.thread_id);

    } catch (error) {
        finishMission(false);
        showError(error.message);
    } finally {
        setLoading(false);
    }
}

function newTrip() {
    if (run.active) return;

    currentThreadId = null;
    latestAnswerMarkdown = "";
    localStorage.removeItem("travel_thread_id");

    $("userInput").value = "";
    $("resultBox").innerHTML = "";
    $("resultSection").classList.add("hidden");
    $("missionControl").classList.add("hidden");
    hideError();
    resetCrewCards();
    setStatusPill(null, "New trip — all agents ready");

    $("userInput").focus();
    window.scrollTo({ top: 0, behavior: "smooth" });
}

function copyResult() {
    const text = latestAnswerMarkdown || $("resultBox").innerText;

    if (!text) {
        return;
    }

    navigator.clipboard.writeText(text)
        .then(() => {
            const copyBtn = document.querySelector(".copy-btn");
            const oldText = copyBtn.textContent;

            copyBtn.textContent = "Copied!";

            setTimeout(() => {
                copyBtn.textContent = oldText;
            }, 1400);
        })
        .catch(() => {
            showError("Could not copy result.");
        });
}

function downloadPDF() {
    const pdfContent = $("pdfContent");

    if (!latestAnswerMarkdown || !pdfContent) {
        showError("No travel plan available to download.");
        return;
    }

    const downloadBtn = document.querySelector(".download-btn");
    const oldText = downloadBtn.textContent;
    const pdfTitle = pdfContent.querySelector(".pdf-title");

    downloadBtn.textContent = "Preparing PDF...";
    downloadBtn.disabled = true;
    pdfTitle.style.display = "block"; // show the title in the PDF only

    const options = {
        margin: 0.5,
        filename: "travel-plan.pdf",
        image: { type: "jpeg", quality: 0.98 },
        html2canvas: { scale: 2, useCORS: true, backgroundColor: "#ffffff" },
        jsPDF: { unit: "in", format: "a4", orientation: "portrait" },
        pagebreak: { mode: ["avoid-all", "css", "legacy"] },
    };

    const restore = () => {
        pdfTitle.style.display = "";
        downloadBtn.textContent = oldText;
        downloadBtn.disabled = false;
    };

    html2pdf()
        .set(options)
        .from(pdfContent)
        .save()
        .then(restore)
        .catch(() => {
            restore();
            showError("Could not download PDF.");
        });
}

document.addEventListener("keydown", function (event) {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        sendMessage();
    }
});

renderCrew();