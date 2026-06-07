// Global variables
let activeChart = null;

// DOM Elements
const deptSelect = document.getElementById("dept-select");
const queryInput = document.getElementById("query-input");
const queryForm = document.getElementById("query-form");
const chatMessages = document.getElementById("chat-messages");
const sendBtn = document.getElementById("send-btn");
const traceTimeline = document.getElementById("trace-timeline");
const latencyTag = document.getElementById("latency-tag");
const chartPlaceholderText = document.getElementById("chart-placeholder-text");
const samplesContainer = document.getElementById("samples-container");
const dbStatsGrid = document.getElementById("db-stats-grid");
const runSuiteBtn = document.getElementById("run-suite-btn");
const clearChatBtn = document.getElementById("clear-chat-btn");

// Modal Elements
const suiteModal = document.getElementById("suite-modal");
const closeModalBtn = document.getElementById("close-modal-btn");
const testSuiteTbody = document.getElementById("test-suite-tbody");

// -------------------------------------------------------------
// Initialization
// -------------------------------------------------------------
document.addEventListener("DOMContentLoaded", () => {
    fetchDbStatus();
    fetchSampleQueries();
    
    // Bind form submit
    queryForm.addEventListener("submit", handleQuerySubmit);
    
    // Clear Chat/Trace
    clearChatBtn.addEventListener("click", () => {
        chatMessages.innerHTML = `
            <div class="chat-message bot-message message-glass">
                <p>Welcome to **DRISHTI**. Select your department context and query bank-entities, outstanding NPAs, fraud delays, compliance audit returns, or regulatory policy circulars. Click any sample query below to begin.</p>
                <div class="citations-container">
                    <span class="citation-badge">System: Loaded</span>
                </div>
            </div>`;
        traceTimeline.innerHTML = `<div class="trace-step-placeholder">Execution trace logs of the 13 agentic nodes will display here during query runs</div>`;
        latencyTag.textContent = "0ms";
        clearChart();
    });
    
    // Test Suite Modal binds
    runSuiteBtn.addEventListener("click", runTestSuite);
    closeModalBtn.addEventListener("click", () => { suiteModal.style.display = "none"; });
});

// -------------------------------------------------------------
// Fetch Backend Stats & Samples
// -------------------------------------------------------------
async function fetchDbStatus() {
    try {
        const res = await fetch("/api/db-status");
        const data = await res.json();
        
        // Update pills
        const sqlitePill = document.getElementById("sqlite-pill");
        const mongoPill = document.getElementById("mongo-pill");
        
        if (data.sqlite.active) {
            sqlitePill.querySelector(".pill-dot").className = "pill-dot green";
        } else {
            sqlitePill.querySelector(".pill-dot").className = "pill-dot amber";
        }
        
        // Update stats hub text
        let statsHtml = "<h4>Record Counts</h4>";
        for (const [t, c] of Object.entries(data.sqlite.record_counts)) {
            if (t !== "error") {
                statsHtml += `<div><strong>${t}:</strong> ${c} rows</div>`;
            }
        }
        for (const [col, c] of Object.entries(data.nosql_json.record_counts)) {
            if (col !== "error") {
                statsHtml += `<div><strong>${col}:</strong> ${c} docs</div>`;
            }
        }
        dbStatsGrid.innerHTML = statsHtml;
        
    } catch (e) {
        console.error("Failed to fetch database status:", e);
    }
}

async function fetchSampleQueries() {
    try {
        const res = await fetch("/api/sample-queries");
        const queries = await res.json();
        
        samplesContainer.innerHTML = "";
        queries.forEach(qItem => {
            const pill = document.createElement("div");
            pill.className = "sample-pill";
            pill.textContent = qItem.query;
            pill.addEventListener("click", () => {
                queryInput.value = qItem.query;
                deptSelect.value = qItem.dept;
                queryInput.focus();
            });
            samplesContainer.appendChild(pill);
        });
    } catch (e) {
        console.error("Failed to fetch sample queries:", e);
    }
}

// -------------------------------------------------------------
// Query Executor & Streaming Reader
// -------------------------------------------------------------
async function handleQuerySubmit(event) {
    event.preventDefault();
    const query = queryInput.value.trim();
    if (!query) return;
    
    const dept = deptSelect.value;
    
    // 1. Reset inputs & UI
    queryInput.value = "";
    queryInput.disabled = true;
    sendBtn.disabled = true;
    
    // Append User Message
    appendMessage(query, "user-message");
    
    // Clear Visual chart & setup bot bubble placeholder
    clearChart();
    const botMessageDiv = appendMessage("Thinking...", "bot-message");
    const citationsDiv = botMessageDiv.querySelector(".citations-container");
    const textP = botMessageDiv.querySelector("p");
    
    // Clear Trace Timeline
    traceTimeline.innerHTML = "";
    const startTime = performance.now();
    
    try {
        // 2. Fetch connection with stream
        const response = await fetch("/api/query", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ query, dept })
        });
        
        if (!response.body) {
            textP.textContent = "Error: Stream response body is empty.";
            enableInputs();
            return;
        }
        
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split("\n");
            buffer = lines.pop(); // keep leftover partial line
            
            for (const line of lines) {
                if (!line.trim() || !line.startsWith("data: ")) continue;
                
                const data = JSON.parse(line.slice(6));
                
                // 3. Process Events
                if (data.event === "node_complete") {
                    updateTraceStep(data.node, "complete");
                }
                else if (data.event === "token") {
                    if (textP.textContent === "Thinking...") {
                        textP.textContent = "";
                    }
                    textP.textContent += data.text;
                    // Auto-scroll chat
                    chatMessages.scrollTop = chatMessages.scrollHeight;
                }
                else if (data.event === "complete") {
                    // Update final latency
                    const endTime = performance.now();
                    latencyTag.textContent = `${Math.round(endTime - startTime)}ms`;
                    
                    // Render Chart if spec is present
                    if (data.viz_spec) {
                        renderChart(data.viz_spec);
                    }
                    
                    // Add Quality/Confidence citations
                    citationsDiv.innerHTML = "";
                    const confBadge = document.createElement("span");
                    confBadge.className = `citation-badge ${data.status === 'PASS' ? 'sec-label' : 'sec-warn'}`;
                    confBadge.textContent = `Confidence: ${Math.round(data.confidence * 100)}% (${data.status})`;
                    citationsDiv.appendChild(confBadge);
                    
                    // Extract query references from text and add badges
                    const refs = data.text.match(/\[Source:[^\]]+\]/g);
                    if (refs) {
                        const uniqueRefs = [...new Set(refs)];
                        uniqueRefs.forEach(ref => {
                            const badge = document.createElement("span");
                            badge.className = "citation-badge";
                            badge.textContent = ref.replace("[Source: ", "").replace("]", "");
                            citationsDiv.appendChild(badge);
                        });
                    }
                }
                else if (data.event === "error") {
                    textP.textContent = `Exception Alert: ${data.message}`;
                    updateTraceStep("error_handler", "active");
                }
            }
        }
        
    } catch (e) {
        textP.textContent = `Pipeline Error: ${e}`;
        console.error(e);
    } finally {
        enableInputs();
        fetchDbStatus(); // refresh footer counts
    }
}

// -------------------------------------------------------------
// UI Helpers
// -------------------------------------------------------------
function appendMessage(text, className) {
    const div = document.createElement("div");
    div.className = `chat-message ${className} message-glass`;
    
    const p = document.createElement("p");
    p.textContent = text;
    div.appendChild(p);
    
    // Add citation row for bot messages
    if (className === "bot-message") {
        const citRow = document.createElement("div");
        citRow.className = "citations-container";
        citRow.innerHTML = '<span class="citation-badge">Thinking...</span>';
        div.appendChild(citRow);
    }
    
    chatMessages.appendChild(div);
    chatMessages.scrollTop = chatMessages.scrollHeight;
    return div;
}

function enableInputs() {
    queryInput.disabled = false;
    sendBtn.disabled = false;
    queryInput.focus();
}

function updateTraceStep(node, status) {
    // Check if step row exists, otherwise append
    let stepRow = document.getElementById(`step-${node}`);
    if (!stepRow) {
        stepRow = document.createElement("div");
        stepRow.id = `step-${node}`;
        stepRow.className = "trace-step";
        
        const circle = document.createElement("div");
        circle.className = "trace-circle";
        
        const name = document.createElement("span");
        name.className = "trace-name";
        name.textContent = node;
        
        const statusSpan = document.createElement("span");
        statusSpan.className = "trace-status";
        statusSpan.textContent = "active";
        
        stepRow.appendChild(circle);
        stepRow.appendChild(name);
        stepRow.appendChild(statusSpan);
        traceTimeline.appendChild(stepRow);
    }
    
    // Update step styling
    stepRow.className = `trace-step ${status}`;
    stepRow.querySelector(".trace-status").textContent = status;
    traceTimeline.scrollTop = traceTimeline.scrollHeight;
}

// -------------------------------------------------------------
// Chart.js Visualizer
// -------------------------------------------------------------
function renderChart(spec) {
    clearChart();
    chartPlaceholderText.style.display = "none";
    
    const canvas = document.getElementById("viz-canvas");
    canvas.style.display = "block";
    
    document.getElementById("chart-type-tag").textContent = spec.type.toUpperCase();
    
    activeChart = new Chart(canvas, spec);
}

function clearChart() {
    if (activeChart) {
        activeChart.destroy();
        activeChart = null;
    }
    const canvas = document.getElementById("viz-canvas");
    canvas.style.display = "none";
    chartPlaceholderText.style.display = "block";
    document.getElementById("chart-type-tag").textContent = "Chart.js";
}

// -------------------------------------------------------------
// Test Harness Diagnostics Suite
// -------------------------------------------------------------
async function runTestSuite() {
    suiteModal.style.display = "flex";
    testSuiteTbody.innerHTML = `<tr><td colspan="6" style="text-align:center;">Running test harness queries...</td></tr>`;
    
    try {
        const res = await fetch("/api/run-test-suite", { method: "POST" });
        const results = await res.json();
        
        testSuiteTbody.innerHTML = "";
        results.forEach(row => {
            const tr = document.createElement("tr");
            
            const qTd = document.createElement("td");
            qTd.textContent = row.query;
            const dTd = document.createElement("td");
            dTd.textContent = row.dept;
            
            const vTd = document.createElement("td");
            vTd.textContent = row.is_valid ? "VALID" : "INVALID";
            vTd.style.color = row.is_valid ? "var(--accent-green)" : "var(--accent)";
            
            const sTd = document.createElement("td");
            sTd.textContent = row.validation_status || "N/A";
            sTd.style.color = (row.validation_status === "PASS") ? "var(--accent-green)" : "var(--accent-amber)";
            
            const cTd = document.createElement("td");
            cTd.textContent = row.confidence !== undefined ? `${Math.round(row.confidence * 100)}%` : "N/A";
            
            const lTd = document.createElement("td");
            lTd.textContent = row.latency_ms !== undefined ? `${row.latency_ms}ms` : "N/A";
            
            tr.appendChild(qTd);
            tr.appendChild(dTd);
            tr.appendChild(vTd);
            tr.appendChild(sTd);
            tr.appendChild(cTd);
            tr.appendChild(lTd);
            testSuiteTbody.appendChild(tr);
        });
        
    } catch (e) {
        testSuiteTbody.innerHTML = `<tr><td colspan="6" style="text-align:center; color:var(--accent);">Test runner failed: ${e}</td></tr>`;
    }
}
