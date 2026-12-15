"use strict";

const state = {
  summary: null,
  anomalies: null,
  idle: null,
  budgets: [],
  alerts: [],
};

const els = {
  healthPill: document.getElementById("health-pill"),
  filterMonth: document.getElementById("filter-month"),
  filterService: document.getElementById("filter-service"),
  filterEnv: document.getElementById("filter-env"),
  filterOwner: document.getElementById("filter-owner"),
  filterZ: document.getElementById("filter-z"),
  filterCpu: document.getElementById("filter-cpu"),
  filterUnack: document.getElementById("filter-unack"),
  kpiTotalSpend: document.getElementById("kpi-total-spend"),
  kpiSpendMeta: document.getElementById("kpi-spend-meta"),
  kpiAnomalyCount: document.getElementById("kpi-anomaly-count"),
  kpiAnomalyMeta: document.getElementById("kpi-anomaly-meta"),
  kpiSavingsMonthly: document.getElementById("kpi-savings-monthly"),
  kpiSavingsAnnual: document.getElementById("kpi-savings-annual"),
  kpiAlertCount: document.getElementById("kpi-alert-count"),
  kpiAlertMeta: document.getElementById("kpi-alert-meta"),
  dateRangeBadge: document.getElementById("date-range-badge"),
  chartContainer: document.getElementById("daily-chart-container"),
  serviceBreakdown: document.getElementById("service-breakdown"),
  envBreakdown: document.getElementById("env-breakdown"),
  ownerBreakdown: document.getElementById("owner-breakdown"),
  anomaliesTbody: document.getElementById("anomalies-tbody"),
  budgetsList: document.getElementById("budgets-list"),
  alertsFeed: document.getElementById("alerts-feed"),
  idleTbody: document.getElementById("idle-tbody"),
  idleTotalPill: document.getElementById("idle-total-pill"),
  ingestModal: document.getElementById("ingest-modal"),
  ingestFeedback: document.getElementById("ingest-feedback"),
  toast: document.getElementById("toast"),
};

function fmtUsd(value) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number(value || 0));
}

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function showToast(message) {
  els.toast.textContent = message;
  els.toast.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => els.toast.classList.add("hidden"), 3600);
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const payload = await res.json();
      if (payload.detail) msg = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
    } catch (_) {}
    throw new Error(msg);
  }
  if (res.status === 204) return null;
  return res.json();
}

function buildQueryParams(includeAnalysisParams = false) {
  const params = new URLSearchParams();
  if (els.filterMonth.value) params.set("month", els.filterMonth.value);
  if (els.filterService.value) params.set("service", els.filterService.value);
  if (els.filterEnv.value) params.set("env", els.filterEnv.value);
  if (els.filterOwner.value) params.set("owner", els.filterOwner.value);
  if (includeAnalysisParams) {
    if (els.filterZ.value) params.set("z_threshold", els.filterZ.value);
  }
  return params;
}

async function refreshHealth() {
  try {
    const data = await apiFetch("/health");
    els.healthPill.textContent = `API Online · ${data.records} records`;
    els.healthPill.className = "pill pill-success";
  } catch (err) {
    els.healthPill.textContent = "API Offline";
    els.healthPill.className = "pill pill-critical";
  }
}

function populateSelect(selectEl, options, defaultLabel) {
  const prev = selectEl.value;
  selectEl.innerHTML = `<option value="">${defaultLabel}</option>`;
  for (const opt of options) {
    const o = document.createElement("option");
    o.value = opt;
    o.textContent = opt;
    selectEl.appendChild(o);
  }
  if (options.includes(prev)) selectEl.value = prev;
}

async function refreshFilters() {
  const filters = await apiFetch("/api/filters");
  populateSelect(els.filterMonth, filters.months || [], "All Months");
  populateSelect(els.filterService, filters.services || [], "All Services");
  populateSelect(els.filterEnv, filters.envs || [], "All Envs");
  populateSelect(els.filterOwner, filters.owners || [], "All Owners");
  const monthInput = document.getElementById("budget-month");
  if (!monthInput.value && filters.months && filters.months.length > 0) {
    monthInput.value = filters.months[0];
  }
}

function renderDailyChart(dailySeries, anomalies) {
  if (!dailySeries || dailySeries.length === 0) {
    els.chartContainer.innerHTML = `<p class="empty-state">Load demo data or ingest CSV/JSON records to view spend trends.</p>`;
    return;
  }

  const width = 680;
  const height = 230;
  const pad = { top: 20, right: 18, bottom: 32, left: 56 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const maxCost = Math.max(...dailySeries.map((d) => d.total_cost), 10);
  const anomalyDates = new Map();
  for (const a of anomalies || []) {
    const existing = anomalyDates.get(a.usage_date);
    if (!existing || a.severity === "critical") anomalyDates.set(a.usage_date, a.severity);
  }

  const xAt = (i) =>
    dailySeries.length === 1
      ? pad.left + plotW / 2
      : pad.left + (i / (dailySeries.length - 1)) * plotW;
  const yAt = (v) => pad.top + plotH - (v / (maxCost * 1.12)) * plotH;

  const linePts = dailySeries.map((d, i) => `${xAt(i).toFixed(1)},${yAt(d.total_cost).toFixed(1)}`).join(" ");
  const areaPts = `${xAt(0).toFixed(1)},${(pad.top + plotH).toFixed(1)} ${linePts} ${xAt(dailySeries.length - 1).toFixed(1)},${(pad.top + plotH).toFixed(1)}`;

  const gridLines = [0, 0.25, 0.5, 0.75, 1].map((frac) => {
    const val = maxCost * 1.12 * frac;
    const y = yAt(val).toFixed(1);
    return `
      <line x1="${pad.left}" y1="${y}" x2="${width - pad.right}" y2="${y}" stroke="#263248" stroke-dasharray="3 3" />
      <text x="${pad.left - 8}" y="${Number(y) + 4}" text-anchor="end" fill="#94a3b8" font-size="10">$${Math.round(val)}</text>
    `;
  }).join("");

  const dots = dailySeries.map((d, i) => {
    const sev = anomalyDates.get(d.usage_date);
    const cx = xAt(i).toFixed(1);
    const cy = yAt(d.total_cost).toFixed(1);
    if (sev) {
      const fill = sev === "critical" ? "#ef4444" : "#f59e0b";
      return `<circle cx="${cx}" cy="${cy}" r="5.5" fill="${fill}" stroke="#0b1120" stroke-width="2"><title>${escapeHtml(d.usage_date)}: ${fmtUsd(d.total_cost)} (${sev} spike)</title></circle>`;
    }
    return `<circle cx="${cx}" cy="${cy}" r="2.8" fill="#38bdf8"><title>${escapeHtml(d.usage_date)}: ${fmtUsd(d.total_cost)}</title></circle>`;
  }).join("");

  const step = Math.max(1, Math.floor(dailySeries.length / 6));
  const xLabels = dailySeries
    .filter((_, i) => i % step === 0 || i === dailySeries.length - 1)
    .map((d) => {
      const idx = dailySeries.indexOf(d);
      return `<text x="${xAt(idx).toFixed(1)}" y="${height - 8}" text-anchor="middle" fill="#94a3b8" font-size="10">${escapeHtml(d.usage_date.slice(5))}</text>`;
    })
    .join("");

  els.chartContainer.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Daily cloud spend chart">
      <defs>
        <linearGradient id="spendGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.35" />
          <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.02" />
        </linearGradient>
      </defs>
      ${gridLines}
      <polygon points="${areaPts}" fill="url(#spendGrad)" />
      <polyline points="${linePts}" fill="none" stroke="#38bdf8" stroke-width="2.4" stroke-linejoin="round" />
      ${dots}
      ${xLabels}
    </svg>
  `;
}

function renderSpendBreakdown(summary) {
  els.kpiTotalSpend.textContent = fmtUsd(summary.total_cost);
  els.kpiSpendMeta.textContent = `${summary.record_count} records · ${summary.unique_resources} resources`;
  els.dateRangeBadge.textContent =
    summary.date_range.start && summary.date_range.end
      ? `${summary.date_range.start} → ${summary.date_range.end}`
      : "No range";

  if (!summary.by_service.length) {
    els.serviceBreakdown.innerHTML = `<p class="empty-state">No service spend data available.</p>`;
    els.envBreakdown.innerHTML = "";
    els.ownerBreakdown.innerHTML = "";
    return;
  }

  els.serviceBreakdown.innerHTML = summary.by_service
    .map(
      (item) => `
      <div class="breakdown-row">
        <div class="breakdown-top">
          <strong>${escapeHtml(item.key)}</strong>
          <span>${fmtUsd(item.total_cost)} (${item.share_pct}%)</span>
        </div>
        <div class="bar-track">
          <div class="bar-fill" style="width:${Math.min(item.share_pct, 100)}%"></div>
        </div>
      </div>`
    )
    .join("");

  els.envBreakdown.innerHTML = summary.by_env
    .map((e) => `<span class="pill pill-neutral">${escapeHtml(e.key)}: ${fmtUsd(e.total_cost)} (${e.share_pct}%)</span>`)
    .join("");

  els.ownerBreakdown.innerHTML = summary.by_owner
    .map((o) => `<span class="pill pill-info">${escapeHtml(o.key)}: ${fmtUsd(o.total_cost)}</span>`)
    .join("");
}

function renderAnomalies(data) {
  const anomalies = data.anomalies || [];
  const critical = anomalies.filter((a) => a.severity === "critical").length;
  const warning = anomalies.length - critical;
  els.kpiAnomalyCount.textContent = String(anomalies.length);
  els.kpiAnomalyMeta.textContent = `${critical} critical · ${warning} warning (z ≥ ${data.z_threshold})`;

  if (!anomalies.length) {
    els.anomaliesTbody.innerHTML = `<tr><td colspan="10" class="empty-cell">No spend anomalies detected for current filters.</td></tr>`;
    return;
  }

  els.anomaliesTbody.innerHTML = anomalies
    .map(
      (a) => `
      <tr>
        <td>${escapeHtml(a.usage_date)}</td>
        <td><strong>${escapeHtml(a.service)}</strong></td>
        <td><span class="pill pill-neutral">${escapeHtml(a.env)}</span></td>
        <td><strong>${fmtUsd(a.daily_cost)}</strong></td>
        <td>${fmtUsd(a.rolling_mean)}</td>
        <td>+${a.delta_pct}%</td>
        <td>${a.z_score}</td>
        <td>${a.detection_methods.map((m) => `<span class="pill pill-info">${escapeHtml(m)}</span>`).join(" ")}</td>
        <td><span class="pill pill-${a.severity === "critical" ? "critical" : "warning"}">${escapeHtml(a.severity)}</span></td>
        <td>${escapeHtml(a.explanation)}</td>
      </tr>`
    )
    .join("");
}

function renderIdleRecommendations(data) {
  els.kpiSavingsMonthly.textContent = `${fmtUsd(data.total_monthly_savings)}/mo`;
  els.kpiSavingsAnnual.textContent = `${fmtUsd(data.total_annual_savings)}/yr across ${data.candidate_count} candidates`;
  els.idleTotalPill.textContent = `${fmtUsd(data.total_monthly_savings)}/mo Reclaimable`;

  const recs = data.recommendations || [];
  if (!recs.length) {
    els.idleTbody.innerHTML = `<tr><td colspan="8" class="empty-cell">No idle or underutilized resources found below ${data.cpu_threshold}% CPU.</td></tr>`;
    return;
  }

  els.idleTbody.innerHTML = recs
    .map(
      (r) => `
      <tr>
        <td><code>${escapeHtml(r.resource_id)}</code><br><span class="card-subtitle">${escapeHtml(r.region)}</span></td>
        <td><strong>${escapeHtml(r.service)}</strong><br><span class="card-subtitle">${escapeHtml(r.resource_type)} (${escapeHtml(r.attached_state)})</span></td>
        <td><span class="pill pill-neutral">${escapeHtml(r.env)}</span><br><span class="card-subtitle">${escapeHtml(r.owner)}</span></td>
        <td>CPU ${r.avg_cpu_pct}% · Mem ${r.avg_memory_pct}% · Disk ${r.avg_storage_pct}%</td>
        <td>${fmtUsd(r.current_monthly_cost)}</td>
        <td><strong>${escapeHtml(r.recommended_action)}</strong><br><span class="card-subtitle">${escapeHtml(r.recommended_tier)} · ${escapeHtml(r.rationale)}</span></td>
        <td><strong style="color:#4ade80">${fmtUsd(r.estimated_monthly_savings)}/mo</strong><br><span class="card-subtitle">${fmtUsd(r.estimated_annual_savings)}/yr (-${r.savings_pct}%)</span></td>
        <td><span class="pill pill-${r.confidence === "high" ? "success" : "warning"}">${escapeHtml(r.confidence)} (${r.observed_days}d)</span></td>
      </tr>`
    )
    .join("");
}

function budgetColor(status) {
  if (status === "exceeded") return "#ef4444";
  if (status === "warning") return "#f59e0b";
  if (status === "notice") return "#60a5fa";
  return "#22c55e";
}

function budgetPillClass(status) {
  if (status === "exceeded") return "critical";
  if (status === "warning") return "warning";
  if (status === "notice") return "info";
  return "success";
}

function renderBudgets(budgets) {
  if (!budgets.length) {
    els.budgetsList.innerHTML = `<p class="empty-state">No monthly budgets configured yet.</p>`;
    return;
  }

  els.budgetsList.innerHTML = budgets
    .map((b) => {
      const scope = [b.service, b.env, b.owner].filter(Boolean).join(" · ") || "All Cloud Spend";
      const pct = Math.min(b.utilization_pct, 100);
      return `
      <div class="budget-item">
        <div class="budget-top">
          <div>
            <strong>${escapeHtml(b.name)}</strong>
            <span class="card-subtitle"> · ${escapeHtml(b.month)} · ${escapeHtml(scope)}</span>
          </div>
          <div style="display:flex;align-items:center;gap:0.4rem;">
            <span class="pill pill-${budgetPillClass(b.status)}">${b.utilization_pct}% (${escapeHtml(b.status)})</span>
            <button class="btn btn-ghost btn-sm" data-delete-budget="${b.id}" type="button">Delete</button>
          </div>
        </div>
        <div class="budget-progress-track">
          <div class="budget-progress-fill" style="width:${pct}%;background:${budgetColor(b.status)}"></div>
          <div class="tick tick-50" title="50% Info threshold"></div>
          <div class="tick tick-80" title="80% Warning threshold"></div>
        </div>
        <div class="budget-top card-subtitle">
          <span>Actual: <strong>${fmtUsd(b.actual_spend)}</strong> / ${fmtUsd(b.monthly_limit)}</span>
          <span>EOM Projected: ${fmtUsd(b.projected_monthly_spend)}</span>
        </div>
      </div>`;
    })
    .join("");
}

function renderAlerts(alerts) {
  const unackCount = alerts.filter((a) => !a.acknowledged).length;
  els.kpiAlertCount.textContent = String(alerts.length);
  els.kpiAlertMeta.textContent = `${unackCount} unacknowledged · 50%/80%/100%`;

  if (!alerts.length) {
    els.alertsFeed.innerHTML = `<p class="empty-state">No budget threshold alerts triggered.</p>`;
    return;
  }

  els.alertsFeed.innerHTML = alerts
    .map(
      (a) => `
      <div class="alert-item">
        <div class="alert-top">
          <div>
            <span class="pill pill-${escapeHtml(a.severity)}">${a.threshold_pct}% ${escapeHtml(a.severity.toUpperCase())}</span>
            <strong style="margin-left:0.4rem;">${escapeHtml(a.budget_name || "Budget")}</strong>
          </div>
          ${
            a.acknowledged
              ? `<span class="pill pill-neutral">Acknowledged</span>`
              : `<button class="btn btn-secondary btn-sm" data-ack-alert="${a.id}" type="button">Acknowledge</button>`
          }
        </div>
        <p style="font-size:0.84rem;">${escapeHtml(a.message)}</p>
      </div>`
    )
    .join("");
}

async function refreshAll() {
  try {
    await refreshHealth();
    await refreshFilters();

    const baseParams = buildQueryParams(false);
    const anomalyParams = buildQueryParams(true);
    const idleParams = buildQueryParams(false);
    if (els.filterCpu.value) idleParams.set("cpu_threshold", els.filterCpu.value);

    const budgetParams = new URLSearchParams();
    if (els.filterMonth.value) budgetParams.set("month", els.filterMonth.value);

    const alertParams = new URLSearchParams();
    if (els.filterMonth.value) alertParams.set("month", els.filterMonth.value);
    if (els.filterUnack.checked) alertParams.set("unacknowledged_only", "true");

    const [summary, anomalies, idle, budgets, alerts] = await Promise.all([
      apiFetch(`/api/spend/summary?${baseParams}`),
      apiFetch(`/api/anomalies?${anomalyParams}`),
      apiFetch(`/api/recommendations/idle?${idleParams}`),
      apiFetch(`/api/budgets?${budgetParams}`),
      apiFetch(`/api/alerts?${alertParams}`),
    ]);

    state.summary = summary;
    state.anomalies = anomalies;
    state.idle = idle;
    state.budgets = budgets;
    state.alerts = alerts;

    renderSpendBreakdown(summary);
    renderDailyChart(summary.daily_series, anomalies.anomalies);
    renderAnomalies(anomalies);
    renderIdleRecommendations(idle);
    renderBudgets(budgets);
    renderAlerts(alerts);
  } catch (err) {
    showToast(`Error loading dashboard: ${err.message}`);
  }
}

// Event bindings
document.getElementById("btn-apply-filters").addEventListener("click", refreshAll);
document.getElementById("btn-reset-filters").addEventListener("click", () => {
  els.filterMonth.value = "";
  els.filterService.value = "";
  els.filterEnv.value = "";
  els.filterOwner.value = "";
  els.filterZ.value = "2.0";
  els.filterCpu.value = "15";
  els.filterUnack.checked = false;
  refreshAll();
});

els.filterUnack.addEventListener("change", refreshAll);

document.getElementById("btn-seed").addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/ingest/seed?reset=true", { method: "POST" });
    showToast(`Loaded ${res.inserted_count} demo billing records (${fmtUsd(res.total_cost_ingested)}).`);
    await refreshAll();
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("btn-clear").addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/data", { method: "DELETE" });
    showToast(`Cleared ${res.deleted_records} records and ${res.deleted_budgets} budgets.`);
    await refreshAll();
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("budget-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = {
    name: document.getElementById("budget-name").value.trim(),
    month: document.getElementById("budget-month").value,
    monthly_limit: Number(document.getElementById("budget-limit").value),
    service: document.getElementById("budget-service").value.trim() || null,
    env: document.getElementById("budget-env").value.trim() || null,
    owner: document.getElementById("budget-owner").value.trim() || null,
  };
  try {
    await apiFetch("/api/budgets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    e.target.reset();
    showToast(`Budget '${payload.name}' created.`);
    await refreshAll();
  } catch (err) {
    showToast(err.message);
  }
});

els.budgetsList.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-delete-budget]");
  if (!btn) return;
  try {
    await apiFetch(`/api/budgets/${btn.dataset.deleteBudget}`, { method: "DELETE" });
    showToast("Budget deleted.");
    await refreshAll();
  } catch (err) {
    showToast(err.message);
  }
});

els.alertsFeed.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-ack-alert]");
  if (!btn) return;
  try {
    await apiFetch(`/api/alerts/${btn.dataset.ackAlert}/acknowledge`, { method: "POST" });
    showToast("Alert acknowledged.");
    await refreshAll();
  } catch (err) {
    showToast(err.message);
  }
});

// Ingest modal handlers
function openModal() {
  els.ingestFeedback.textContent = "";
  els.ingestModal.classList.remove("hidden");
}

function closeModal() {
  els.ingestModal.classList.add("hidden");
}

document.getElementById("btn-open-ingest").addEventListener("click", openModal);
document.getElementById("btn-close-ingest").addEventListener("click", closeModal);
document.getElementById("modal-backdrop").addEventListener("click", closeModal);

document.getElementById("csv-upload-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fileInput = document.getElementById("csv-file-input");
  if (!fileInput.files.length) return;
  const formData = new FormData();
  formData.append("file", fileInput.files[0]);
  try {
    const res = await apiFetch("/api/ingest/csv", { method: "POST", body: formData });
    els.ingestFeedback.textContent = `Ingested ${res.inserted_count} CSV rows (${fmtUsd(res.total_cost_ingested)}).`;
    await refreshAll();
  } catch (err) {
    els.ingestFeedback.textContent = `Error: ${err.message}`;
  }
});

document.getElementById("json-ingest-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const raw = document.getElementById("json-payload-input").value.trim();
  if (!raw) return;
  try {
    const parsed = JSON.parse(raw);
    const body = Array.isArray(parsed) ? { records: parsed } : parsed;
    const res = await apiFetch("/api/ingest/json", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    els.ingestFeedback.textContent = `Ingested ${res.inserted_count} JSON records (${fmtUsd(res.total_cost_ingested)}).`;
    await refreshAll();
  } catch (err) {
    els.ingestFeedback.textContent = `Error: ${err.message}`;
  }
});

refreshAll();
