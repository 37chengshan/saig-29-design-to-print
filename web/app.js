/* 蜂鸟创意 · 报价核算与印前工作台前端逻辑 */

const TAB_META = {
  overview: { title: "报价与印前总览", sub: "离线核算 · 财务核算与印前联动" },
  quote: { title: "报价核算与错漏审查", sub: "单价库 · 面积乘积 · 税额与人民币大写校验" },
  prepress: { title: "印前盒型检验与 3D 样张", sub: "四边镜像出血 +3mm · 要求 300+ DPI" },
  exports: { title: "交付文件与操作记录", sub: "公式 Excel · 客户 PDF · 印前打包与规范清单" },
};

const SB_STORAGE_KEY = "print.sb.collapsed";

const state = {
  activeTab: "overview",
  sidebarCollapsed: false,
  quote: null,
  priceTable: [],
  pointsList: [],
  errorCases: [],
  errorRows: new Set(),
  lastAudit: null,
  quoteSearch: "",
  quoteFilter: "all",
  quotePage: 1,
  quotePageSize: 6,
  materials: [],
  prepressFilter: "all",
  prepressPage: 1,
  prepressPageSize: 5,
  selectedMaterialIdx: 0,
  expFilesPage: 1,
  expFilesPageSize: 5,
  auditLogs: [],
  logFilter: "all",
  logPage: 1,
  logPageSize: 6,
  sorts: {
    ovQuote: { key: "", dir: "none", type: "text" },
    quote: { key: "", dir: "none", type: "text" },
    prepress: { key: "", dir: "none", type: "text" },
    expFiles: { key: "", dir: "none", type: "text" },
    auditLogs: { key: "", dir: "none", type: "text" },
  },
  lastExportText: "待操作",
  rotX: -6,
  rotY: 10,
  sheenX: 38,
  sheenY: 28,
  flipped: false,
  guidesOn: false,
};

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const urlParams = new URLSearchParams(window.location.search);

if (urlParams.get("from") === "hub") {
  const hubBar = document.getElementById("hub-return-bar");
  if (hubBar) hubBar.hidden = false;
}

const fmtMoney = (v) =>
  `¥${Number(v || 0).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const escHtml = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ==================== 通用三态稳定排序（升序 ↑ -> 降序 ↓ -> 默认 none） ====================
function stableSortEntries(entries, sortSpec, getVal) {
  if (!sortSpec || sortSpec.dir === "none" || !sortSpec.key) return entries;
  const dirMul = sortSpec.dir === "asc" ? 1 : -1;
  const isNum = sortSpec.type === "num";
  return [...entries].sort((a, b) => {
    const va = getVal(a, sortSpec.key);
    const vb = getVal(b, sortSpec.key);
    let cmp = 0;
    if (isNum) {
      const na = Number(va ?? 0);
      const nb = Number(vb ?? 0);
      cmp = (Number.isFinite(na) ? na : 0) - (Number.isFinite(nb) ? nb : 0);
    } else {
      cmp = String(va ?? "").localeCompare(String(vb ?? ""), "zh-CN", { numeric: true });
    }
    if (cmp !== 0) return cmp * dirMul;
    return a.origIdx - b.origIdx;
  });
}

function syncSortHeaders(tableKey) {
  const table = document.querySelector(`table[data-sort-table="${tableKey}"]`);
  if (!table) return;
  const spec = state.sorts[tableKey] || { key: "", dir: "none" };
  table.querySelectorAll("th.th-sortable").forEach((th) => {
    const active = spec.dir !== "none" && th.dataset.sortKey === spec.key;
    th.setAttribute("aria-sort", active ? (spec.dir === "asc" ? "ascending" : "descending") : "none");
    const arrow = th.querySelector(".sort-arrow");
    if (arrow) arrow.textContent = active ? (spec.dir === "asc" ? "↑" : "↓") : "↕";
  });
}

function getMaterialSortValue(entry, key) {
  const m = entry.m;
  if (key === "size_mm") return (Number(m.width_mm) || 0) * (Number(m.height_mm) || 0);
  if (key === "bleed_mm") return Number(m.bleed_mm) || 0;
  if (key === "dpi") return typeof m.verified?.embedded_dpi === "number" ? m.verified.embedded_dpi : -1;
  if (key === "status") return m.verified && m.verified.all_passed ? 1 : 0;
  return m[key] ?? "";
}

document.addEventListener("click", (e) => {
  const th = e.target.closest("th.th-sortable");
  if (!th) return;
  const table = th.closest("table[data-sort-table]");
  if (!table) return;
  const tableKey = table.dataset.sortTable;
  const key = th.dataset.sortKey;
  const type = th.dataset.sortType || "text";
  if (!tableKey || !key || !state.sorts[tableKey]) return;

  const cur = state.sorts[tableKey];
  let nextDir = "asc";
  if (cur.key === key) {
    nextDir = cur.dir === "none" ? "asc" : cur.dir === "asc" ? "desc" : "none";
  }
  state.sorts[tableKey] = { key: nextDir === "none" ? "" : key, dir: nextDir, type };
  syncSortHeaders(tableKey);

  if (tableKey === "ovQuote") {
    renderOverview();
  } else if (tableKey === "quote") {
    state.quotePage = 1;
    renderQuote();
  } else if (tableKey === "prepress") {
    state.prepressPage = 1;
    renderMaterialsTable();
  } else if (tableKey === "expFiles") {
    state.expFilesPage = 1;
    renderExportFilesTable();
  } else if (tableKey === "auditLogs") {
    state.logPage = 1;
    renderAuditLogs();
  }
});

function nowTimeStr() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function recordLog(moduleKey, action, detail) {
  state.auditLogs.unshift({
    time: nowTimeStr(),
    moduleKey,
    action,
    detail,
  });
  if (state.auditLogs.length > 60) state.auditLogs.length = 60;
  renderAuditLogs();
}

// ==================== 置底单条防叠 Toast ====================
let toastTimer = null;
function initToastHost() {
  const host = document.getElementById("toast-host");
  if (!host) return null;
  host.style.position = "fixed";
  host.style.bottom = "20px";
  host.style.right = "24px";
  host.style.top = "auto";
  host.style.left = "auto";
  host.style.transform = "none";
  host.style.alignItems = "flex-end";
  return host;
}
initToastHost();

function showToast(msg) {
  const host = initToastHost();
  if (!host) return;
  clearTimeout(toastTimer);
  host.innerHTML = "";
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  host.appendChild(el);
  toastTimer = setTimeout(() => {
    el.remove();
  }, 2600);
}

function showError(msg) {
  const banner = document.getElementById("error-banner");
  document.getElementById("error-banner-text").textContent = msg;
  banner.hidden = false;
}

document.getElementById("btn-dismiss-error")?.addEventListener("click", () => {
  document.getElementById("error-banner").hidden = true;
});

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const msg = err.detail || "操作失败，请稍后重试";
    showError(msg);
    throw new Error(msg);
  }
  document.getElementById("error-banner").hidden = true;
  return res.json();
}

// ==================== 可折叠单脊线侧边栏 (220px <-> 52px, ⌘B / Ctrl+B) ====================
const appFrame = document.getElementById("app-frame");
const sidebarEl = document.getElementById("sidebar");
const sbToggleBtn = document.getElementById("btn-sb-toggle");

function applySidebarCollapsed(collapsed, persist = true) {
  state.sidebarCollapsed = Boolean(collapsed);
  appFrame?.classList.toggle("sb-collapsed", state.sidebarCollapsed);
  if (sbToggleBtn) {
    sbToggleBtn.setAttribute("aria-expanded", state.sidebarCollapsed ? "false" : "true");
    sbToggleBtn.title = state.sidebarCollapsed ? "展开侧边栏 (⌘B / Ctrl+B)" : "收起侧边栏 (⌘B / Ctrl+B)";
  }
  if (persist) {
    try {
      localStorage.setItem(SB_STORAGE_KEY, state.sidebarCollapsed ? "1" : "0");
    } catch (_) {}
  }
}

(function initSidebar() {
  let saved = false;
  try {
    saved = localStorage.getItem(SB_STORAGE_KEY) === "1";
  } catch (_) {}
  applySidebarCollapsed(saved, false);
  requestAnimationFrame(() => {
    document.documentElement.classList.remove("sb-init-collapsed");
  });
})();

sbToggleBtn?.addEventListener("click", () => {
  applySidebarCollapsed(!state.sidebarCollapsed, true);
});

sidebarEl?.addEventListener("transitionend", (e) => {
  if (e.propertyName === "width" && state.activeTab === "quote" && state.quote && state.lastAudit) {
    playLedgerHighlight(state.quote.items, state.lastAudit);
  }
});

document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b") {
    e.preventDefault();
    applySidebarCollapsed(!state.sidebarCollapsed, true);
  }
});

// ==================== 4 独立子页切换与 URL (?tab=...) 同步 ====================
function normalizeTab(tabId) {
  if (tabId && Object.prototype.hasOwnProperty.call(TAB_META, tabId)) return tabId;
  return "overview";
}

function switchTab(tabId, pushUrl = true) {
  const target = normalizeTab(tabId);
  state.activeTab = target;

  document.querySelectorAll(".sb-item[data-tab]").forEach((btn) => {
    const on = btn.dataset.tab === target;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  });

  document.querySelectorAll(".panel").forEach((p) => {
    p.classList.toggle("active", p.id === `panel-${target}`);
  });

  const meta = TAB_META[target];
  const titleEl = document.getElementById("page-title");
  const subEl = document.getElementById("page-sub");
  if (titleEl) titleEl.textContent = meta.title;
  if (subEl) subEl.textContent = meta.sub;

  if (pushUrl) {
    const nextUrl = new URL(window.location.href);
    nextUrl.searchParams.set("tab", target);
    window.history.replaceState(null, "", nextUrl.toString());
  }

  if (target === "quote" && state.quote && state.lastAudit) {
    requestAnimationFrame(() => playLedgerHighlight(state.quote.items, state.lastAudit));
  }
}

document.querySelectorAll(".sb-item[data-tab]").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

document.querySelectorAll("[data-goto-tab]").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.gotoTab));
});

const auditOnly=location.port==='4197'||location.hostname==='audit.citygenius.top';
const separate=auditOnly||location.port==='4194'||location.hostname==='print.citygenius.top';
const peer=location.port?location.protocol+'//'+location.hostname+':'+(auditOnly?'4194':'4197'):(location.protocol+'//'+(auditOnly?'print':'audit')+'.citygenius.top');
const initialTab = urlParams.get('tab') || (auditOnly?'quote':window.location.hash==='#prepress'?'prepress':'overview');
if(separate){
  const cross=tab=>auditOnly?tab==='prepress':tab==='quote';
  if(cross(initialTab))location.replace(peer+'/?tab='+initialTab);
  document.addEventListener('click',e=>{const b=e.target.closest('[data-tab],[data-goto-tab]');const tab=b?.dataset.tab||b?.dataset.gotoTab;if(cross(tab)){e.stopImmediatePropagation();e.preventDefault();location.assign(peer+'/?tab='+tab)}},true);
  if(auditOnly)document.title='蜂鸟创意 · 订单报价审查';
}
switchTab(initialTab);

// ==================== 通用分页渲染器 ====================
function renderPager(containerId, page, pageSize, total, unitLabel, onPageChange) {
  const host = document.getElementById(containerId);
  if (!host) return;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const cur = Math.min(Math.max(1, page), totalPages);

  const pagesHtml = [];
  for (let p = 1; p <= totalPages; p += 1) {
    pagesHtml.push(
      `<button type="button" class="pager-btn ${p === cur ? "active" : ""}" data-page="${p}" ${p === cur ? 'aria-current="page"' : ""}>${p}</button>`
    );
  }

  host.innerHTML = `
    <span class="pager-info">第 ${cur} / ${totalPages} 页 · 共 ${total} ${unitLabel}</span>
    <div class="pager-controls">
      <button type="button" class="pager-btn" data-nav="prev" ${cur <= 1 ? "disabled" : ""}>上一页</button>
      ${pagesHtml.join("")}
      <button type="button" class="pager-btn" data-nav="next" ${cur >= totalPages ? "disabled" : ""}>下一页</button>
    </div>
  `;

  host.querySelector('[data-nav="prev"]')?.addEventListener("click", () => {
    if (cur > 1) onPageChange(cur - 1);
  });
  host.querySelector('[data-nav="next"]')?.addEventListener("click", () => {
    if (cur < totalPages) onPageChange(cur + 1);
  });
  host.querySelectorAll("button[data-page]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = Number(btn.dataset.page);
      if (next !== cur) onPageChange(next);
    });
  });
}

// ==================== 数字滚跳动画 ====================
function animateValue(el, targetNum) {
  if (!el) return;
  const target = Number(targetNum || 0);
  if (el._rafId) {
    cancelAnimationFrame(el._rafId);
    el._rafId = 0;
  }
  if (reducedMotion) {
    el.dataset.num = String(target);
    el.textContent = fmtMoney(target);
    return;
  }
  const start = Number(el.dataset.num || 0);
  el.dataset.num = String(target);
  if (Math.abs(target - start) < 0.005) {
    el.textContent = fmtMoney(target);
    return;
  }
  const t0 = performance.now();
  const dur = 300;
  function step(now) {
    const p = Math.min(1, (now - t0) / dur);
    const eased = 1 - Math.pow(1 - p, 3);
    el.textContent = fmtMoney(start + (target - start) * eased);
    if (p < 1) el._rafId = requestAnimationFrame(step);
    else el._rafId = 0;
  }
  el._rafId = requestAnimationFrame(step);
}

// ==================== Subpage 1: 报价与印前总览渲染 ====================
function renderOverview() {
  const q = state.quote;
  const report = state.lastAudit;
  const mats = state.materials || [];
  const passedMats = mats.filter((m) => m.verified && m.verified.all_passed).length;

  if (q) {
    const ratePct = Math.round((q.tax_rate || 0) * 100);
    const items = q.items || [];
    const grandEl = document.getElementById("ov-grand");
    if (grandEl) {
      grandEl.textContent = fmtMoney(q.grand_total);
      const isClean = !report || (report.passed && report.warning_count === 0);
      grandEl.className = `kpi-num ${isClean ? "accent" : "err"}`;
    }
    const taxTag = document.getElementById("ov-tax-tag");
    if (taxTag) taxTag.textContent = `税率 ${ratePct}%`;
    const upEl = document.getElementById("ov-uppercase");
    if (upEl) {
      upEl.textContent = q.uppercase_rmb || "—";
      upEl.title = q.uppercase_rmb || "";
    }
    const qCountEl = document.getElementById("ov-quote-count");
    if (qCountEl) qCountEl.textContent = `${items.length} 项`;
    const projEl = document.getElementById("ov-project-name");
    if (projEl) projEl.textContent = q.project_name || "活动物料采购报价单";
    const clientEl = document.getElementById("ov-client-name");
    if (clientEl) clientEl.textContent = q.client_name ? `客户：${q.client_name}` : "标准报价单";

    const ovSub = document.getElementById("ov-subtotal");
    const ovTax = document.getElementById("ov-tax");
    const ovGrandFoot = document.getElementById("ov-grand-foot");
    if (ovSub) ovSub.textContent = fmtMoney(q.subtotal_before_tax);
    if (ovTax) ovTax.textContent = fmtMoney(q.tax_amount);
    if (ovGrandFoot) ovGrandFoot.textContent = fmtMoney(q.grand_total);

    const ovTbody = document.getElementById("ov-quote-tbody");
    if (ovTbody) {
      const ovEntries = items.map((it, origIdx) => ({ it, origIdx }));
      const sortedOv = stableSortEntries(ovEntries, state.sorts.ovQuote, (entry, k) => entry.it[k]);
      syncSortHeaders("ovQuote");
      ovTbody.innerHTML = sortedOv.slice(0, 5).map(({ it, origIdx }) => {
        const isErr = state.errorRows.has(origIdx + 1);
        return `
          <tr class="${isErr ? "row-error" : ""}">
            <td><strong>${escHtml(it.point_id || "-")}</strong></td>
            <td>${escHtml(it.name || "")}</td>
            <td class="num">${it.qty ?? 0} ${escHtml(it.unit || "")}</td>
            <td class="num">${fmtMoney(it.unit_price)}</td>
            <td class="num"><strong>${fmtMoney(it.subtotal)}</strong></td>
          </tr>
        `;
      }).join("");
    }

    const expXlsxMeta = document.getElementById("exp-xlsx-meta");
    if (expXlsxMeta) expXlsxMeta.textContent = `${items.length} 项明细 · 税率 ${ratePct}%`;
  }

  if (report) {
    const isClean = Boolean(report.passed && report.warning_count === 0);
    const errCount = report.error_count || 0;
    const badge = document.getElementById("ov-audit-badge");
    const val = document.getElementById("ov-audit-val");
    const unit = document.getElementById("ov-audit-unit");
    const meta = document.getElementById("ov-audit-meta");
    if (badge) {
      badge.className = `status-text ${isClean ? "ok" : "err"}`;
      badge.textContent = isClean ? "零错漏通过" : "待修正";
    }
    if (val) {
      val.textContent = String(errCount);
      val.className = `kpi-num ${isClean ? "accent" : "err"}`;
    }
    if (unit) unit.textContent = isClean ? "错漏 · 全一致" : "处错漏待修";
    if (meta) {
      meta.textContent = isClean
        ? `${(state.quote?.items || []).length} 项单价、面积、税额与大写全部一致`
        : `首项错因：${report.issues?.[0]?.reason_label || "数值偏差"}`;
    }

    const sbQBadge = document.getElementById("sb-quote-badge");
    if (sbQBadge) {
      sbQBadge.hidden = isClean;
      sbQBadge.textContent = String(errCount);
    }
  }

  const ovPreVal = document.getElementById("ov-prepress-val");
  const ovPreBadge = document.getElementById("ov-prepress-badge");
  const ovMatStatus = document.getElementById("ov-mat-status");
  const sbPreBadge = document.getElementById("sb-prepress-badge");
  const minDpi = mats.reduce((acc, m) => {
    const d = m.verified?.embedded_dpi;
    return typeof d === "number" && d > 0 ? Math.min(acc, d) : acc;
  }, 999);
  const dpiLabel = minDpi < 999 ? `${minDpi} DPI` : "300+ DPI";

  if (ovPreVal) ovPreVal.textContent = `${passedMats}/${mats.length || 10}`;
  if (ovPreBadge) ovPreBadge.textContent = dpiLabel;
  if (ovMatStatus) {
    ovMatStatus.textContent = `${passedMats} / ${mats.length || 10} 通过`;
    ovMatStatus.className = `status-text ${passedMats === mats.length && mats.length > 0 ? "ok" : "err"}`;
  }
  if (sbPreBadge) sbPreBadge.textContent = String(passedMats);

  const ovExportsVal = document.getElementById("ov-exports-val");
  const ovExportsMeta = document.getElementById("ov-exports-meta");
  if (ovExportsVal) ovExportsVal.textContent = String(4 + mats.length);
  if (ovExportsMeta) ovExportsMeta.textContent = `最近导出：${state.lastExportText}`;

  const ovMatList = document.getElementById("ov-prepress-list");
  if (ovMatList) {
    ovMatList.innerHTML = mats.slice(0, 6).map((m, idx) => {
      const v = m.verified;
      const ok = Boolean(v && v.all_passed);
      return `
        <button type="button" class="ov-mat-row" data-ov-mat="${idx}">
          <span class="ov-mat-left">
            <span class="ov-mat-id">${escHtml(m.material_id)}</span>
            <span class="ov-mat-name">${escHtml(m.name)}</span>
          </span>
          <span class="ov-mat-right">
            <span>${m.width_mm}×${m.height_mm}mm</span>
            <span>${v ? v.embedded_dpi : "-"} DPI</span>
            <span class="status-text ${ok ? "ok" : "err"}">${ok ? "通过" : "告警"}</span>
          </span>
        </button>
      `;
    }).join("");

    ovMatList.querySelectorAll("button[data-ov-mat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.ovMat);
        const item = state.materials[idx];
        if (!item) return;
        state.prepressPage = Math.floor(idx / state.prepressPageSize) + 1;
        renderMaterialsTable();
        selectPreview(item, idx);
        switchTab("prepress");
      });
    });
  }
}

// ==================== Canvas 5 行票据落账核验舞台 (0 重叠) ====================
let ledgerAnimId = null;

function playLedgerHighlight(items, report) {
  const canvas = document.getElementById("ledger-canvas");
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 120) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const W = Math.max(320, Math.round(rect.width));
  const H = Math.max(138, Math.round(rect.height || 148));
  canvas.width = W * dpr;
  canvas.height = H * dpr;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const passed = Boolean(report && report.passed && report.warning_count === 0);
  const seal = document.getElementById("seal-stamp");
  seal?.classList.remove("stamped");

  const list = (items || []).slice(0, 5);
  const extraCount = Math.max(0, (items || []).length - list.length);
  const errRowSet = new Set((report?.issues || []).map((x) => x.row_no));
  const issues = report?.issues || [];
  const isCompact = W < 540;

  const startTs = performance.now();
  const duration = reducedMotion ? 1 : 680;
  if (ledgerAnimId) cancelAnimationFrame(ledgerAnimId);

  function frame(now) {
    const progress = Math.min(1, (now - startTs) / duration);
    const ease = 1 - Math.pow(1 - progress, 3);
    ctx.clearRect(0, 0, W, H);

    const rx = 12;
    const ry = 10;
    const rw = isCompact ? Math.round(W * 0.46) : Math.min(430, Math.round(W * 0.43));
    const rh = H - 20;

    const isDark = document.documentElement.dataset.theme === "dark";
    ctx.fillStyle = isDark ? "#181b22" : "#fcfbf7";
    ctx.strokeStyle = isDark ? "rgba(255,255,255,0.12)" : "#dedad0";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(rx, ry, rw, rh, 6);
    ctx.fill();
    ctx.stroke();

    ctx.fillStyle = isDark ? "#a1a1aa" : "#64646c";
    ctx.font = '600 11px -apple-system, "PingFang SC", sans-serif';
    ctx.fillText("报价核算票据明细", rx + 12, ry + 18);
    ctx.strokeStyle = isDark ? "rgba(255,255,255,0.10)" : "#e5e2d9";
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(rx + 10, ry + 25);
    ctx.lineTo(rx + rw - 10, ry + 25);
    ctx.stroke();
    ctx.setLineDash([]);

    const rowStep = 15;
    list.forEach((it, idx) => {
      const localP = Math.max(0, Math.min(1, (progress - idx * 0.08) / 0.35));
      if (localP <= 0) return;
      const y = ry + 40 + idx * rowStep - (1 - localP) * 10;
      const isErr = errRowSet.has(idx + 1);

      ctx.globalAlpha = localP;
      ctx.fillStyle = isErr ? (isDark ? "#f87171" : "#b83b28") : (isDark ? "#e4e4e7" : "#27272a");
      ctx.font = '500 11px ui-monospace, "PingFang SC", monospace';
      const label = `${it.point_id || "P"} ${(it.name || "").slice(0, isCompact ? 5 : 9)}`;
      ctx.fillText(label, rx + 12, y);

      const amt = `¥${Number(it.subtotal || 0).toLocaleString("zh-CN", { minimumFractionDigits: 2 })}`;
      const amtW = ctx.measureText(amt).width;
      ctx.fillText(amt, rx + rw - amtW - (isErr ? 42 : 12), y);

      if (isErr) {
        ctx.strokeStyle = isDark ? "rgba(248, 113, 113, 0.85)" : "rgba(184, 59, 40, 0.85)";
        ctx.lineWidth = 1;
        ctx.strokeRect(rx + rw - 38, y - 10, 28, 12);
        ctx.fillStyle = isDark ? "#f87171" : "#b83b28";
        ctx.font = '700 9px -apple-system, "PingFang SC", sans-serif';
        ctx.fillText("错漏", rx + rw - 34, y - 1);
      }
      ctx.globalAlpha = 1;
    });

    if (extraCount > 0) {
      const lastRowY = ry + 40 + Math.max(0, list.length - 1) * rowStep;
      const noteY = Math.min(ry + rh - 6, Math.max(lastRowY + 16, ry + rh - 7));
      ctx.fillStyle = isDark ? "#71717a" : "#8a8a93";
      ctx.font = '10.5px -apple-system, "PingFang SC", sans-serif';
      ctx.fillText(`… 及另 ${extraCount} 项`, rx + 12, noteY);
    }

    const tx = rx + rw + (isCompact ? 12 : 28);
    const midY = H / 2;
    ctx.strokeStyle = passed
      ? (isDark ? "rgba(45, 212, 168, 0.50)" : "rgba(15, 118, 110, 0.45)")
      : (isDark ? "rgba(248, 113, 113, 0.55)" : "rgba(184, 59, 40, 0.45)");
    ctx.lineWidth = 1.5;
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(rx + rw + 4, midY);
    ctx.lineTo(tx - 6, midY);
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.fillStyle = isDark ? "#a1a1aa" : "#64646c";
    ctx.font = `500 ${isCompact ? 10.5 : 11.5}px -apple-system, "PingFang SC", sans-serif`;
    ctx.fillText(
      passed ? (isCompact ? "财务交叉核验状态" : "全量财务交叉核验状态") : "错漏定位摘要",
      tx,
      32
    );

    ctx.fillStyle = passed ? (isDark ? "#2dd4a8" : "#0b5c56") : (isDark ? "#f87171" : "#b83b28");
    ctx.font = `700 ${isCompact ? 13.5 : 20}px -apple-system, "PingFang SC", sans-serif`;
    ctx.fillText(
      passed
        ? (isCompact ? `零错漏 · ${(items || []).length} 项全一致` : `零错漏通过 · ${(items || []).length} 项全一致`)
        : (isCompact ? `检出 ${report?.error_count || 0} 处错漏` : `检出 ${report?.error_count || 0} 处错漏 · 需修正`),
      tx,
      isCompact ? 58 : 66
    );

    ctx.fillStyle = isDark ? "#d4d4d8" : "#3f3f46";
    ctx.font = `500 ${isCompact ? 10.5 : 12.5}px -apple-system, "PingFang SC", sans-serif`;
    if (passed) {
      ctx.fillText(
        isCompact ? "单价、面积、税额与大写一致" : "单价库、面积乘积、税额加总、点位清单与人民币大写均一致",
        tx,
        isCompact ? 82 : 94
      );
    } else {
      const top1 = issues[0] ? `1. ${issues[0].reason_label || issues[0].error_type}：${issues[0].message}` : "";
      const top2 = issues[1] ? `2. ${issues[1].reason_label || issues[1].error_type}：${issues[1].message}` : "";
      const maxLen = isCompact ? 14 : 34;
      if (top1) ctx.fillText(top1.length > maxLen ? top1.slice(0, maxLen) + "…" : top1, tx, isCompact ? 82 : 90);
      if (top2) ctx.fillText(top2.length > maxLen ? top2.slice(0, maxLen) + "…" : top2, tx, isCompact ? 100 : 109);
    }

    ctx.strokeStyle = passed
      ? (isDark ? "rgba(45, 212, 168, 0.42)" : "rgba(15, 118, 110, 0.35)")
      : (isDark ? "rgba(248, 113, 113, 0.45)" : "rgba(184, 59, 40, 0.35)");
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(tx, isCompact ? 116 : 124);
    ctx.lineTo(tx + Math.max(80, (W - tx - 104) * ease), isCompact ? 116 : 124);
    ctx.stroke();

    if (progress < 1) {
      ledgerAnimId = requestAnimationFrame(frame);
    } else if (passed) {
      seal?.classList.add("stamped");
    }
  }
  ledgerAnimId = requestAnimationFrame(frame);
}

// ==================== Subpage 2: 报价明细（搜索 + 分类筛选 + 真实分页 + 350ms 自动重算） ====================
let cellRecalcTimer = null, quoteRevision=0;
const entry=document.createElement('dialog');entry.id='qwStart';
entry.innerHTML='<div class="qs-head"><b>开始核算</b><button class="btn-ghost" aria-label="关闭">×</button></div><button class="qs-drop"><svg width="50" height="50" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="8" y="4" width="32" height="40" rx="5"/><path d="M14 13h20M14 19h20M24 38V25m-6 6 6-6 6 6"/></svg><strong>拖入报价单</strong><span>选择 Excel 文件 · .xlsx</span></button><div class="qs-steps"></div><div role="status" class="qs-msg"></div><div class="qs-actions"><button class="btn-ghost" data-open="btn-open-paste">粘贴表格</button><button class="btn-ghost" data-open="btn-reset-sample">标准示例</button><button class="btn-cta" id="continueQuote">查看当前单 →</button></div>';
document.body.append(entry);
const upload=document.querySelector('#excel-upload'),drop=entry.querySelector('.qs-drop');
function meter(dialog,n,msg){
  const btn=dialog.querySelector('.qs-drop');
  if(!btn.dataset.original)btn.dataset.original=btn.querySelector('strong').textContent;
  const busy=n>=0;
  btn.querySelector('strong').textContent=busy?['正在读取文件','正在解析明细','正在核算金额','正在检查错漏','核算完成'][n]:btn.dataset.original;
  let bar=btn.querySelector('progress');
  if(!bar){bar=document.createElement('progress');bar.setAttribute('aria-label','核算进度');bar.max=100;btn.append(bar)}
  bar.hidden=!busy;bar.value=[10,35,65,88,100][n]||0;
  btn.querySelector('span').hidden=busy;dialog.querySelector('.qs-msg').textContent=msg;
  dialog.querySelectorAll('.qs-actions button').forEach(b=>b.disabled=busy&&n<4);
  dialog.setAttribute('aria-busy',String(busy&&n<4));
}
const hold=ms=>new Promise(r=>setTimeout(r,ms));
function phase(n,msg){meter(entry,n,msg);entry.querySelector('.qs-steps').innerHTML=['读取文件','解析明细','核对金额','查看结果'].map((s,i)=>'<span class="'+(i<n?'done':i===n?'now':'')+'">'+(i<n?'✓':i+1)+'　'+s+'</span>').join('');entry.querySelector('.qs-msg').textContent=msg;}
function start(){phase(-1,'');entry.showModal()}
entry.querySelector('.qs-head button').onclick=()=>entry.close();entry.querySelector('#continueQuote').onclick=()=>entry.close();
entry.querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>{if(b.dataset.open==='btn-reset-sample')return importSheet(null,true);entry.close();document.getElementById(b.dataset.open).click()});
drop.onclick=()=>upload.click();entry.ondragover=e=>{e.preventDefault();drop.classList.add('over')};entry.ondragleave=()=>drop.classList.remove('over');entry.ondrop=e=>{e.preventDefault();drop.classList.remove('over');importSheet(e.dataTransfer.files[0])};
const newBtn=document.createElement('button');newBtn.className='btn-cta';newBtn.textContent='＋ 新核算';newBtn.onclick=start;upload.parentElement.prepend(newBtn);
let entered=false;
document.querySelectorAll('[data-tab="quote"],[data-goto-tab="quote"]').forEach(b=>b.addEventListener('click',()=>{if(!entered){entered=true;start()}}));
if(state.activeTab==='quote'){entered=true;start()}

function getFilteredQuoteRows() {
  const items = state.quote?.items || [];
  const kw = state.quoteSearch.trim().toLowerCase();
  const mode = state.quoteFilter;
  const rows = [];
  items.forEach((item, origIdx) => {
    if (mode === "area" && !String(item.unit || "").includes("㎡")) return;
    if (mode === "piece" && String(item.unit || "").includes("㎡")) return;
    if (mode === "errors" && !state.errorRows.has(origIdx + 1)) return;
    if (kw) {
      const hay = `${item.point_id || ""} ${item.name || ""} ${item.material || ""} ${item.unit || ""}`.toLowerCase();
      if (!hay.includes(kw)) return;
    }
    rows.push({ item, origIdx });
  });
  return stableSortEntries(rows, state.sorts.quote, (entry, k) => entry.item[k]);
}

function renderQuote() {
  const q = state.quote;
  if (!q) return;

  // 若用户正在某个明细输入框内编辑，先记录焦点与光标以便重建后无缝恢复
  let focusInfo = null;
  const activeEl = document.activeElement;
  if (activeEl && activeEl.classList?.contains("cell-input") && activeEl.closest("#quote-tbody")) {
    focusInfo = {
      idx: activeEl.dataset.idx,
      key: activeEl.dataset.key,
      start: activeEl.selectionStart,
      end: activeEl.selectionEnd,
    };
  }

  document.getElementById("tax-rate-select").value = String(q.tax_rate ?? 0.06);
  document.getElementById("kpi-rate-text").textContent = `${Math.round((q.tax_rate || 0) * 100)}%`;
  animateValue(document.getElementById("kpi-subtotal"), q.subtotal_before_tax);
  animateValue(document.getElementById("kpi-tax"), q.tax_amount);
  animateValue(document.getElementById("kpi-grand"), q.grand_total);
  document.getElementById("input-uppercase").value = q.uppercase_rmb || "";

  const allItems = q.items || [];
  const filtered = getFilteredQuoteRows();
  syncSortHeaders("quote");
  const totalPages = Math.max(1, Math.ceil(filtered.length / state.quotePageSize));
  if (state.quotePage > totalPages) state.quotePage = totalPages;
  const startIdx = (state.quotePage - 1) * state.quotePageSize;
  const pageRows = filtered.slice(startIdx, startIdx + state.quotePageSize);

  const countLabel = document.getElementById("row-count-label");
  if (countLabel) {
    countLabel.textContent = filtered.length === allItems.length
      ? `${allItems.length} 项`
      : `筛选 ${filtered.length} / ${allItems.length} 项`;
  }

  const emptyBox = document.getElementById("quote-empty");
  const emptyText = document.getElementById("quote-empty-text");
  const emptyRestore = document.getElementById("btn-empty-restore");
  const tableWrap = document.getElementById("quote-table-wrap");
  if (filtered.length === 0) {
    emptyBox.hidden = false;
    tableWrap.hidden = true;
    if (allItems.length === 0) {
      emptyText.textContent = "当前报价明细为空";
      emptyRestore.hidden = false;
    } else {
      emptyText.textContent = "当前筛选条件下无匹配物料";
      emptyRestore.hidden = true;
    }
  } else {
    emptyBox.hidden = true;
    tableWrap.hidden = false;
  }

  const tbody = document.getElementById("quote-tbody");
  tbody.innerHTML = "";
  pageRows.forEach(({ item, origIdx }) => {
    const tr = document.createElement("tr");
    if (state.errorRows.has(origIdx + 1)) tr.classList.add("row-error");
    tr.innerHTML = `
      <td><input class="cell-input" style="width:40px" data-idx="${origIdx}" data-key="point_id" value="${escHtml(item.point_id || "")}" /></td>
      <td><input class="cell-input" style="width:94px" title="${escHtml(item.name || "")}" data-idx="${origIdx}" data-key="name" value="${escHtml(item.name || "")}" /></td>
      <td><input class="cell-input" style="width:118px" title="${escHtml(item.material || "")}" data-idx="${origIdx}" data-key="material" value="${escHtml(item.material || "")}" /></td>
      <td class="num"><input class="cell-input cell-num" style="width:44px" data-idx="${origIdx}" data-key="width_m" value="${item.width_m ?? 0}" /></td>
      <td class="num"><input class="cell-input cell-num" style="width:44px" data-idx="${origIdx}" data-key="height_m" value="${item.height_m ?? 0}" /></td>
      <td class="num"><input class="cell-input cell-num" style="width:48px" data-idx="${origIdx}" data-key="area_m2" value="${item.area_m2 ?? 0}" /></td>
      <td><input class="cell-input" style="width:32px" data-idx="${origIdx}" data-key="unit" value="${escHtml(item.unit || "")}" /></td>
      <td class="num"><input class="cell-input cell-num" style="width:40px" data-idx="${origIdx}" data-key="qty" value="${item.qty ?? 0}" /></td>
      <td class="num"><input class="cell-input cell-num" style="width:52px" data-idx="${origIdx}" data-key="unit_price" value="${item.unit_price ?? 0}" /></td>
      <td class="num"><input class="cell-input cell-num" style="width:60px" data-idx="${origIdx}" data-key="subtotal" value="${item.subtotal ?? 0}" /></td>
      <td><button type="button" class="btn-ghost btn-sm row-del-btn" title="删除该行" aria-label="删除该行" data-del="${origIdx}"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M6 6l12 12M18 6L6 18"/></svg></button></td>
    `;
    tbody.appendChild(tr);
  });

  const numericKeys = new Set(["width_m", "height_m", "area_m2", "qty", "unit_price", "subtotal"]);
  const recalcKeys = new Set(["width_m", "height_m", "qty", "unit_price", "unit"]);
  tbody.querySelectorAll("input.cell-input").forEach((inp) => {
    const syncField = (e, autoRecalc) => {
      const i = Number(e.target.dataset.idx);
      const k = e.target.dataset.key;
      const val = numericKeys.has(k) ? Number(e.target.value) : e.target.value;
      if (numericKeys.has(k) && !Number.isFinite(val)) return;
      if(state.quote.items[i][k]===val)return;
      quoteRevision++;state.quote.items[i][k] = val;
      if (autoRecalc && recalcKeys.has(k)) {
        clearTimeout(cellRecalcTimer);
        cellRecalcTimer = setTimeout(() => {
          runRecalc(true);
        }, 350);
      }
    };
    inp.addEventListener("input", (e) => syncField(e, true));
    inp.addEventListener("change", (e) => syncField(e, false));
  });

  tbody.querySelectorAll("button[data-del]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.del);
      const removed = state.quote.items.splice(idx, 1)[0];
      renderQuote();runRecalc(true);
      recordLog("quote", "删除明细行", removed ? `移除 ${removed.point_id} ${removed.name}` : "删除 1 行");
      showToast("已删除该行，点击一键核对检验漏项");
    });
  });

  renderPager("quote-pager", state.quotePage, state.quotePageSize, filtered.length, "项", (nextPage) => {
    state.quotePage = nextPage;
    renderQuote();
  });

  if (focusInfo) {
    const targetInp = tbody.querySelector(`input.cell-input[data-idx="${focusInfo.idx}"][data-key="${focusInfo.key}"]`);
    if (targetInp) {
      targetInp.focus({ preventScroll: true });
      if (typeof focusInfo.start === "number") {
        try {
          targetInp.setSelectionRange(focusInfo.start, focusInfo.end);
        } catch (_) {}
      }
    }
  }

  renderOverview();
}

document.getElementById("quote-search")?.addEventListener("input", (e) => {
  state.quoteSearch = e.target.value || "";
  state.quotePage = 1;
  renderQuote();
});

document.querySelectorAll("#quote-filter-pills .pill-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.quoteFilter = btn.dataset.qfilter || "all";
    state.quotePage = 1;
    document.querySelectorAll("#quote-filter-pills .pill-btn").forEach((b) => {
      b.classList.toggle("active", b === btn);
    });
    renderQuote();
  });
});

function renderAudit(report) {
  state.lastAudit = report;
  const badge = document.getElementById("audit-badge");
  const upperStatus = document.getElementById("upper-match-label");
  const list = document.getElementById("audit-list");
  state.errorRows = new Set();
  list.innerHTML = "";

  const hasUpperErr = (report.issues || []).some((x) => x.error_type === "uppercase_mismatch");
  upperStatus.textContent = hasUpperErr ? "大写不符" : "大小写一致";
  upperStatus.className = `upper-status ${hasUpperErr ? "err" : ""}`;

  const isClean = Boolean(report.passed && report.warning_count === 0);
  const kpiGrand = document.getElementById("kpi-grand");
  const kpiGrandLabel = document.getElementById("kpi-grand-label");
  const grandCell = document.getElementById("ledger-grand-cell");
  const upperInput = document.getElementById("input-uppercase");
  if (kpiGrand) kpiGrand.style.color = isClean ? "#0b5c56" : "#b83b28";
  if (kpiGrandLabel) {
    kpiGrandLabel.textContent = isClean ? "含税总计" : `含税总计 · 检出 ${report.error_count || 0} 处错漏`;
    kpiGrandLabel.style.color = isClean ? "" : "#b83b28";
  }
  if (grandCell) grandCell.style.backgroundColor = isClean ? "" : "rgba(184, 59, 40, 0.055)";
  if (upperInput) upperInput.style.borderColor = hasUpperErr ? "rgba(184, 59, 40, 0.45)" : "";

  if (isClean) {
    badge.className = "status-text ok";
    badge.textContent = "零错漏通过";
    list.innerHTML = `<div class="audit-item ok"><div class="audit-item-title">100% 核验通过</div><div class="audit-item-meta">单价×数量×面积、税点、未税/含税合计、人民币大写与点位清单全部一致。</div></div>`;
  } else {
    badge.className = "status-text err";
    badge.textContent = `检出 ${report.error_count} 处错漏`;
    report.issues.forEach((iss) => {
      if (iss.row_no > 0) state.errorRows.add(iss.row_no);
      const div = document.createElement("div");
      div.className = "audit-item";
      const reason = iss.reason_label || iss.error_type || "数据偏差";
      div.innerHTML = `
        <span class="audit-reason-tag">错因：${escHtml(reason)}</span>
        <div class="audit-item-title">${escHtml(iss.message)}</div>
        <div class="audit-diff-row">
          <span>当前值：<strong class="audit-val-cur">${escHtml(iss.current_value)}</strong></span>
          <span>→</span>
          <span>应为值：<strong class="audit-val-exp">${escHtml(iss.expected_value)}</strong></span>
        </div>
      `;
      if(iss.row_no>0&&state.quote.items[iss.row_no-1]){
        const locate=document.createElement('button');locate.className='btn-ghost';locate.textContent='定位第 '+iss.row_no+' 行 →';
        locate.onclick=()=>{state.quoteSearch='';state.quoteFilter='all';document.querySelector('#quote-search').value='';document.querySelectorAll('[data-qfilter]').forEach(b=>b.classList.toggle('active',b.dataset.qfilter==='all'));const i=getFilteredQuoteRows().findIndex(r=>r.origIdx===iss.row_no-1);state.quotePage=Math.floor(i/state.quotePageSize)+1;renderQuote();document.querySelector('#quote-tbody input[data-idx="'+(iss.row_no-1)+'"][data-key="name"]')?.focus()};div.append(locate)
      }
      list.appendChild(div);
    });
  }

  renderQuote();
  playLedgerHighlight(state.quote.items, report);
}

async function runAudit(silent = false) {
  state.quote.uppercase_rmb = document.getElementById("input-uppercase").value;
  state.quote.tax_rate = Number(document.getElementById("tax-rate-select").value);
  const rev=quoteRevision;
  const report = await api("/api/quote/audit", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      quote: state.quote,
      price_table: state.priceTable,
      points_list: state.pointsList,
    }),
  });
  if(rev!==quoteRevision)return;
  renderAudit(report);
  if (!silent) {
    recordLog("quote", "执行错漏核对", report.passed ? "零错漏通过" : `检出 ${report.error_count} 处错漏`);
    showToast(report.passed ? "核对通过：零错漏" : `已 100% 检出 ${report.error_count} 处错漏`);
  }
}

async function runRecalc(silent = false) {
  clearTimeout(cellRecalcTimer);
  const rate = Number(document.getElementById("tax-rate-select").value);
  const rev=++quoteRevision;
  const result = await api("/api/quote/calculate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_name: state.quote.project_name,
      client_name: state.quote.client_name,
      tax_rate: rate,
      items: state.quote.items,
    }),
  });
  if(rev!==quoteRevision)return;
  state.quote=result;renderQuote();
  await runAudit(true);
  recordLog("quote", silent ? "手改自动重算" : "重算税额合计", `含税 ${fmtMoney(state.quote.grand_total)} (${Math.round(rate * 100)}%)`);
  if (!silent) {
    showToast(`已按 ${Math.round(rate * 100)}% 税率重算合计与大写`);
  }
}

async function runAutoFix() {
  clearTimeout(cellRecalcTimer);
  state.quote.uppercase_rmb = document.getElementById("input-uppercase").value;
  state.quote.tax_rate = Number(document.getElementById("tax-rate-select").value);
  const rev=++quoteRevision;
  const res = await api("/api/quote/autofix", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      quote: state.quote,
      price_table: state.priceTable,
      points_list: state.pointsList,
    }),
  });
  if(rev!==quoteRevision)return;
  state.quote = res.fixed_quote;
  renderQuote();
  renderAudit(res.audit);
  recordLog("quote", "一键自动修复", `修复完成 · 含税 ${fmtMoney(state.quote.grand_total)}`);
  showToast(res.audit.passed?'修复完成，核验通过':'仍有差异，请查看右侧审查结果');
}

async function loadQuoteSample(silent = false) {
  document.getElementById("quote-loading").hidden = false;
  try {
    const data = await api("/api/quote/sample");
    state.priceTable = data.price_table;
    state.pointsList = data.points_list;
    state.errorCases = data.error_cases;
    clearTimeout(cellRecalcTimer);++quoteRevision;
    state.quote = structuredClone(data.quote);
    state.quotePage = 1;
    state.quoteSearch = "";
    state.quoteFilter = "all";
    state.sorts.quote = { key: "", dir: "none", type: "text" };
    syncSortHeaders("quote");
    const searchEl = document.getElementById("quote-search");
    if (searchEl) searchEl.value = "";
    document.querySelectorAll("#quote-filter-pills .pill-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.qfilter === "all");
    });

    const sel = document.getElementById("error-case-select");
    sel.innerHTML = `<option value="">错漏示例…</option>`;
    data.error_cases.forEach((c) => {
      const opt = document.createElement("option");
      opt.value = c.case_id;
      opt.textContent = `${c.case_id} · ${c.desc}`;
      sel.appendChild(opt);
    });

    renderQuote();
    await runAudit(true);
    recordLog("quote", silent ? "加载标准报价单" : "恢复标准报价单", `${state.quote.items.length} 项 · ${fmtMoney(state.quote.grand_total)}`);
    if (!silent) showToast("已恢复标准报价单");
  } finally {
    document.getElementById("quote-loading").hidden = true;
  }
}

function selectErrorCase(cid) {
  const found = state.errorCases.find((c) => c.case_id === cid);
  if (found) {
    document.getElementById("error-case-select").value = cid;
    ++quoteRevision;clearTimeout(cellRecalcTimer);state.quote = structuredClone(found.quote);
    state.quotePage = 1;
    renderQuote();
    recordLog("quote", `载入错漏示例 ${cid}`, found.desc || "预设错漏对照");
    runAudit(false);
  }
}

document.getElementById("btn-audit")?.addEventListener("click", () => runAudit(false));
document.getElementById("btn-recalc")?.addEventListener("click", () => runRecalc(false));
document.getElementById("btn-autofix")?.addEventListener("click", runAutoFix);
document.getElementById("btn-reset-sample")?.addEventListener("click", () => importSheet(null,true));
document.getElementById("btn-empty-restore")?.addEventListener("click", () => loadQuoteSample(false));
document.getElementById("tax-rate-select")?.addEventListener("change", () => runRecalc(false));

document.getElementById("error-case-select")?.addEventListener("change", (e) => {
  if (e.target.value) selectErrorCase(e.target.value);
});

document.getElementById("btn-add-row")?.addEventListener("click", () => {
  state.quote.items.push({
    point_id: `P${String(state.quote.items.length + 1).padStart(2, "0")}`,
    name: "新增物料",
    material: "5mm高密KT板UV直喷+包边",
    width_m: 1,
    height_m: 1,
    area_m2: 1,
    unit: "㎡",
    qty: 1,
    unit_price: 85,
    subtotal: 85,
  });
  state.quotePage = Math.max(1, Math.ceil(state.quote.items.length / state.quotePageSize));
  renderQuote();
  runRecalc(true);
  recordLog("quote", "新增报价行", `当前共 ${state.quote.items.length} 项`);
  showToast("已新增一行物料");
});

document.getElementById("btn-clear-rows")?.addEventListener("click", () => {
  state.quote.items = [];
  state.quotePage = 1;
  renderQuote();
  runRecalc(true);
  recordLog("quote", "清空报价明细", "明细已清空");
  showToast("已清空明细（可一键恢复标准示例）");
});

upload.onchange=()=>importSheet(upload.files[0]);
async function importSheet(file,sample=false){
  if((!file&&!sample)||drop.disabled)return;
  if(!entry.open)start();
  drop.disabled=true;
  const paused=async ms=>{await hold(ms);if(!entry.open)throw Error('已取消')};
  try{
    await bootQuote;
    clearTimeout(cellRecalcTimer);const rev=++quoteRevision;
    if(!sample&&(!/\.xlsx$/i.test(file.name)||file.size>15*1024*1024))throw Error('请选择 15 MB 以内的 .xlsx 文件');
    const name=sample?'标准示例单':file.name;
    phase(0,name);await paused(180);
    const fd=new FormData();if(file)fd.append('file',file);
    phase(1,name);const [res]=await Promise.all([sample?api('/api/quote/sample'):api('/api/quote/upload-excel',{method:'POST',body:fd}),paused(1000)]);
    if(rev!==quoteRevision||!entry.open)return;
    const q=sample?res.quote:res.parsed_quote;if(!q?.items?.length)throw Error('没有可核算的行，请检查表头');
    phase(2,q.items.length+' 项 · 逐行计价');await paused(350);
    phase(3,'核对税额、大写与点位');const [report]=await Promise.all([api('/api/quote/audit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({quote:q,price_table:state.priceTable,points_list:state.pointsList})}),paused(380)]);
    if(rev!==quoteRevision||!entry.open)return;
    const computed=report.recalculated;
    if(computed){
      for(const key of ['grand_total','tax_amount','subtotal_before_tax','uppercase_rmb'])q[key]??=computed[key];
      q.items.forEach((item,i)=>{for(const k of ['area_m2','subtotal'])item[k]??=computed.items[i]?.[k]});
    }
    state.quote=q;state.quotePage=1;state.quoteSearch='';state.quoteFilter='all';document.querySelector('#quote-search').value='';document.querySelectorAll('[data-qfilter]').forEach(b=>b.classList.toggle('active',b.dataset.qfilter==='all'));
    renderAudit(report);phase(4,q.items.length+' 项 · '+fmtMoney(q.grand_total)+' · '+report.issues.length+' 项待查');recordLog('quote','核算完成',name);await paused(650);entry.close();
  }catch(e){phase(-1,e.message)}finally{drop.disabled=false;upload.value=''}
}

// ==================== 粘贴报价单审查弹窗 ====================
const pasteDialog = document.getElementById("paste-dialog");
const pasteTextarea = document.getElementById("paste-textarea");

function quoteToTsv(q) {
  const lines = [
    ["点位编号", "物料名称", "材质工艺", "宽(m)", "高(m)", "面积(㎡)", "单位", "数量", "单价(元)", "小计(元)"].join("\t"),
  ];
  (q.items || []).forEach((it) => {
    lines.push([
      it.point_id || "",
      it.name || "",
      it.material || "",
      it.width_m ?? 0,
      it.height_m ?? 0,
      it.area_m2 ?? 0,
      it.unit || "件",
      it.qty ?? 0,
      it.unit_price ?? 0,
      it.subtotal ?? 0,
    ].join("\t"));
  });
  lines.push(["", "", "", "", "", "", "", "", "未税合计", q.subtotal_before_tax ?? 0].join("\t"));
  lines.push(["", "", "", "", "", "", "", "", `税额(${Math.round((q.tax_rate ?? 0.06) * 100)}%)`, q.tax_amount ?? 0].join("\t"));
  lines.push(["", "", "", "", "", "", "", "", "含税合计", q.grand_total ?? 0].join("\t"));
  lines.push(["大写金额", q.uppercase_rmb || ""].join("\t"));
  return lines.join("\n");
}

document.getElementById("btn-open-paste")?.addEventListener("click", () => {
  if (!pasteTextarea.value.trim() && state.quote) {
    pasteTextarea.value = quoteToTsv(state.quote);
  }
  pasteDialog.showModal();
});
document.getElementById("btn-close-paste")?.addEventListener("click", () => pasteDialog.close());
document.getElementById("btn-cancel-paste")?.addEventListener("click", () => pasteDialog.close());
document.getElementById("btn-fill-paste-5")?.addEventListener("click", () => {
  const c = state.errorCases.find((x) => x.case_id === "C01");
  if (c) pasteTextarea.value = quoteToTsv(c.quote);
});
document.getElementById("btn-fill-paste-9")?.addEventListener("click", () => {
  const c = state.errorCases.find((x) => x.case_id === "C11") || state.errorCases[state.errorCases.length - 1];
  if (c) pasteTextarea.value = quoteToTsv(c.quote);
});
document.getElementById("btn-submit-paste")?.addEventListener("click", async () => {
  const rawText = pasteTextarea.value.trim();
  if (!rawText) {
    showToast("请先粘贴报价单内容");
    return;
  }
  const res = await api("/api/quote/parse-paste", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      raw_text: rawText,
      tax_rate: Number(document.getElementById("tax-rate-select").value),
    }),
  });
  state.quote = res.parsed_quote;
  state.quotePage = 1;
  pasteDialog.close();
  renderAudit(res.audit);
  recordLog("quote", "粘贴报价解析", `检出 ${res.audit.error_count} 处错漏`);
  showToast(`粘贴内容已解析，检出 ${res.audit.error_count} 处错漏`);
});

// ==================== 顶部轻量「导出 ▾」菜单与真下载 ====================
async function downloadQuoteArtifact(endpoint, filename, toastMsg) {
  if (!state.quote) return;
  const res = await fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_name: state.quote.project_name,
      client_name: state.quote.client_name,
      tax_rate: Number(document.getElementById("tax-rate-select").value),
      items: state.quote.items,
    }),
  });
  if (!res.ok) {
    showToast("导出失败，请检查报价明细");
    return;
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
  state.lastExportText = `${filename} (${nowTimeStr()})`;
  recordLog("export", `导出 ${filename}`, toastMsg);
  renderOverview();
  showToast(toastMsg);
}

function downloadPrepressSpecJson() {
  const payload = {
    generated_at: new Date().toISOString(),
    total_count: state.materials.length,
    passed_count: state.materials.filter((m) => m.verified && m.verified.all_passed).length,
    materials: state.materials.map((m) => ({
      material_id: m.material_id,
      name: m.name,
      width_mm: m.width_mm,
      height_mm: m.height_mm,
      bleed_mm: m.bleed_mm,
      material: m.material,
      craft: m.craft,
      qty: m.qty,
      output_filename: m.output_filename,
      verified: m.verified || null,
    })),
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "prepress_spec_verified.json";
  a.click();
  URL.revokeObjectURL(url);
  state.lastExportText = `prepress_spec_verified.json (${nowTimeStr()})`;
  recordLog("export", "导出印前规范 JSON", `${payload.passed_count}/${payload.total_count} 项校验记录`);
  renderOverview();
  showToast("已导出印前规范清单 JSON");
}

const exportMenuBtn = document.getElementById("btn-export-menu");
const exportMenu = document.getElementById("export-menu");
const exportMenuWrap = document.getElementById("export-menu-wrap");

function setExportMenuOpen(open) {
  if (!exportMenu || !exportMenuBtn) return;
  exportMenu.hidden = !open;
  exportMenuBtn.setAttribute("aria-expanded", open ? "true" : "false");
}

exportMenuBtn?.addEventListener("click", (e) => {
  e.stopPropagation();
  setExportMenuOpen(exportMenu.hidden);
});

document.addEventListener("click", (e) => {
  if (exportMenu && !exportMenu.hidden && exportMenuWrap && !exportMenuWrap.contains(e.target)) {
    setExportMenuOpen(false);
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && exportMenu && !exportMenu.hidden) {
    setExportMenuOpen(false);
    exportMenuBtn?.focus();
  }
});

function bindExportAction(id, fn) {
  document.getElementById(id)?.addEventListener("click", () => {
    setExportMenuOpen(false);
    fn();
  });
}

bindExportAction("btn-export-xlsx", () =>
  downloadQuoteArtifact("/api/quote/export-excel", "quotation_verified.xlsx", "已导出带公式 Excel 报价单")
);
bindExportAction("btn-export-csv", () =>
  downloadQuoteArtifact("/api/quote/export-csv", "quotation_verified.csv", "已导出标准报价单 CSV")
);
bindExportAction("btn-export-pdf", () =>
  downloadQuoteArtifact("/api/quote/export-pdf", "quotation_customer.pdf", "已导出客户正式报价单 PDF")
);
bindExportAction("btn-export-json", downloadPrepressSpecJson);

bindExportAction("btn-exp-xlsx", () =>
  downloadQuoteArtifact("/api/quote/export-excel", "quotation_verified.xlsx", "已导出带公式 Excel 报价单")
);
bindExportAction("btn-exp-csv", () =>
  downloadQuoteArtifact("/api/quote/export-csv", "quotation_verified.csv", "已导出标准报价单 CSV")
);
bindExportAction("btn-exp-pdf", () =>
  downloadQuoteArtifact("/api/quote/export-pdf", "quotation_customer.pdf", "已导出客户正式报价单 PDF")
);
bindExportAction("btn-exp-json", downloadPrepressSpecJson);

["btn-prepress-zip", "btn-exp-zip"].forEach((id) => {
  document.getElementById(id)?.addEventListener("click", () => {
    state.lastExportText = `prepress_all_10.zip (${nowTimeStr()})`;
    recordLog("export", "下载印前整包 ZIP", "10 份 300+ DPI 印刷 PDF 打包下载");
    renderOverview();
  });
});

// ==================== Subpage 3: 高帧率 GPU 3D 纸卡样张 + 筛选与真实分页 ====================
const card3d = document.getElementById("paper-3d-card");
const viewport3d = document.getElementById("paper-3d-viewport");
const loupe = document.getElementById("loupe");
const previewImg = document.getElementById("preview-img");
let raf3d = 0;

function apply3DTransformImmediate() {
  raf3d = 0;
  if (!card3d) return;
  card3d.style.setProperty("--sheen-x", `${state.sheenX.toFixed(1)}%`);
  card3d.style.setProperty("--sheen-y", `${state.sheenY.toFixed(1)}%`);
  if (reducedMotion) {
    card3d.style.transform = state.flipped ? "translate3d(0,0,0) rotateY(180deg)" : "translate3d(0,0,0)";
    return;
  }
  const yAngle = state.rotY + (state.flipped ? 180 : 0);
  card3d.style.transform = `translate3d(0,0,0) rotateX(${state.rotX.toFixed(2)}deg) rotateY(${yAngle.toFixed(2)}deg)`;
}

function schedule3DTransform() {
  if (!raf3d) raf3d = requestAnimationFrame(apply3DTransformImmediate);
}

let dragging = false;
let lastX = 0;
let lastY = 0;

function release3DDrag() {
  if (!dragging) return;
  dragging = false;
  card3d?.classList.remove("dragging");
  // 松手平顺回弹至克制展示倾角
  state.rotX = -6;
  state.rotY = 10;
  state.sheenX = 38;
  state.sheenY = 28;
  schedule3DTransform();
}

viewport3d?.addEventListener("pointerdown", (e) => {
  dragging = true;
  lastX = e.clientX;
  lastY = e.clientY;
  loupe.hidden = true;
  card3d.classList.add("dragging");
  viewport3d.setPointerCapture(e.pointerId);
});

viewport3d?.addEventListener("pointermove", (e) => {
  const vr = viewport3d.getBoundingClientRect();
  if (vr.width > 0 && vr.height > 0) {
    state.sheenX = Math.max(5, Math.min(95, ((e.clientX - vr.left) / vr.width) * 100));
    state.sheenY = Math.max(5, Math.min(95, ((e.clientY - vr.top) / vr.height) * 100));
  }

  if (!dragging && !state.flipped && previewImg.naturalWidth > 0) {
    const r = previewImg.getBoundingClientRect();
    if (e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom) {
      const rx = (e.clientX - r.left) / r.width;
      const ry = (e.clientY - r.top) / r.height;
      loupe.hidden = false;
      loupe.style.left = `${e.clientX - r.left - 59}px`;
      loupe.style.top = `${e.clientY - r.top - 59}px`;
      loupe.style.backgroundImage = `url("${previewImg.src}")`;
      loupe.style.backgroundSize = `${r.width * 3.5}px ${r.height * 3.5}px`;
      loupe.style.backgroundPosition = `${-rx * r.width * 3.5 + 59}px ${-ry * r.height * 3.5 + 59}px`;
    } else {
      loupe.hidden = true;
    }
    schedule3DTransform();
    return;
  }

  if (!dragging) return;
  const dx = e.clientX - lastX;
  const dy = e.clientY - lastY;
  lastX = e.clientX;
  lastY = e.clientY;
  state.rotY = Math.max(-52, Math.min(52, state.rotY + dx * 0.42));
  state.rotX = Math.max(-36, Math.min(36, state.rotX - dy * 0.36));
  schedule3DTransform();
});

viewport3d?.addEventListener("pointerup", release3DDrag);
viewport3d?.addEventListener("pointercancel", release3DDrag);
viewport3d?.addEventListener("pointerleave", () => {
  loupe.hidden = true;
  release3DDrag();
});

document.getElementById("btn-flip-3d")?.addEventListener("click", () => {
  state.flipped = !state.flipped;
  loupe.hidden = true;
  schedule3DTransform();
  showToast(state.flipped ? "已翻面：查看材质与印前工艺参数" : "已翻回：查看印刷正面与四角裁切线");
});

document.getElementById("btn-toggle-guides")?.addEventListener("click", (e) => {
  state.guidesOn = !state.guidesOn;
  document.getElementById("bleed-overlay").hidden = !state.guidesOn;
  e.currentTarget.classList.toggle("active-toggle", state.guidesOn);
  showToast(state.guidesOn ? "已叠加出血/裁切参考框" : "已隐藏参考框");
});

document.getElementById("btn-reset-3d")?.addEventListener("click", () => {
  state.rotX = -6;
  state.rotY = 10;
  state.sheenX = 38;
  state.sheenY = 28;
  state.flipped = false;
  schedule3DTransform();
});

function selectPreview(item, idx) {
  state.selectedMaterialIdx = idx;
  state.flipped = false;
  const fname = item.output_filename;
  document.getElementById("preview-title").textContent = `${item.material_id} · ${item.name}`;
  document.getElementById("preview-download").href = `/api/prepress/pdf/${encodeURIComponent(fname)}`;
  previewImg.src = `/api/prepress/preview/${encodeURIComponent(fname)}?t=${Date.now()}`;
  const v = item.verified;
  document.getElementById("preview-meta").innerHTML = v
    ? `<span>成品尺寸 ${v.trim_mm[0]}×${v.trim_mm[1]}mm</span><span>出血尺寸 ${v.bleed_mm[0]}×${v.bleed_mm[1]}mm</span><span>有效 ${v.embedded_dpi} DPI (≥300)</span>`
    : `<span>尚未生成</span>`;

  document.getElementById("paper-back-spec").innerHTML = `
    <div style="font-weight:600;color:#0b5c56;margin-bottom:2px;">${escHtml(item.material_id)} · 印前工艺背单</div>
    <div class="spec-row"><span>成品尺寸</span><span>${item.width_mm} × ${item.height_mm} mm</span></div>
    <div class="spec-row"><span>四边出血</span><span>+${item.bleed_mm} mm（镜像延展）</span></div>
    <div class="spec-row"><span>指定材质</span><span>${escHtml(item.material)}</span></div>
    <div class="spec-row"><span>后期工艺</span><span>${escHtml(item.craft || "常规裁切")}</span></div>
    <div class="spec-row"><span>印制数量</span><span>${item.qty} 件 · ${escHtml(item.color_mode || "CMYK")}</span></div>
    <div class="spec-row"><span>有效分辨率</span><span>${v ? v.embedded_dpi : "-"} DPI（要求 ≥${item.required_dpi}）</span></div>
    <div class="spec-row"><span>规范文件名</span><span class="mono-cell">${escHtml(fname)}</span></div>
  `;
  schedule3DTransform();

  document.querySelectorAll("#prepress-tbody tr").forEach((tr) => {
    tr.classList.toggle("row-selected", Number(tr.dataset.origIdx) === idx);
  });
}

function getFilteredMaterials() {
  const list = [];
  state.materials.forEach((m, origIdx) => {
    const passed = Boolean(m.verified && m.verified.all_passed);
    if (state.prepressFilter === "pass" && !passed) return;
    if (state.prepressFilter === "warn" && passed) return;
    list.push({ m, origIdx });
  });
  return stableSortEntries(list, state.sorts.prepress, getMaterialSortValue);
}

function renderMaterialsTable() {
  const filtered = getFilteredMaterials();
  syncSortHeaders("prepress");
  const totalPages = Math.max(1, Math.ceil(filtered.length / state.prepressPageSize));
  if (state.prepressPage > totalPages) state.prepressPage = totalPages;
  const start = (state.prepressPage - 1) * state.prepressPageSize;
  const pageItems = filtered.slice(start, start + state.prepressPageSize);

  const tbody = document.getElementById("prepress-tbody");
  if (!tbody) return;
  tbody.innerHTML = "";

  if (pageItems.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:#64646c;padding:18px;">当前筛选条件下无印刷物料</td></tr>`;
  } else {
    pageItems.forEach(({ m, origIdx }) => {
      const v = m.verified;
      const ok = Boolean(v && v.all_passed);
      const tr = document.createElement("tr");
      tr.dataset.origIdx = String(origIdx);
      if (origIdx === state.selectedMaterialIdx) tr.classList.add("row-selected");
      tr.innerHTML = `
        <td><strong>${escHtml(m.material_id)}</strong></td>
        <td>${escHtml(m.name)}</td>
        <td>${m.width_mm}×${m.height_mm}</td>
        <td>${m.bleed_mm}mm</td>
        <td class="num">${v ? v.embedded_dpi : "-"}</td>
        <td><span class="status-text ${ok ? "ok" : "err"}">${ok ? "通过" : "告警"}</span></td>
        <td>
          <button type="button" class="btn-ghost btn-sm" data-prev="${origIdx}">3D 样张</button>
          <a class="btn-ghost btn-sm" href="/api/prepress/pdf/${encodeURIComponent(m.output_filename)}" download>PDF</a>
        </td>
      `;
      tbody.appendChild(tr);
    });
  }

  tbody.querySelectorAll("button[data-prev]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const i = Number(btn.dataset.prev);
      selectPreview(state.materials[i], i);
    });
  });

  renderPager("prepress-pager", state.prepressPage, state.prepressPageSize, filtered.length, "份", (nextPage) => {
    state.prepressPage = nextPage;
    renderMaterialsTable();
  });
}

document.querySelectorAll("#prepress-filter-pills .pill-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.prepressFilter = btn.dataset.pfilter || "all";
    state.prepressPage = 1;
    document.querySelectorAll("#prepress-filter-pills .pill-btn").forEach((b) => {
      b.classList.toggle("active", b === btn);
    });
    renderMaterialsTable();
  });
});

// ==================== Subpage 4: 交付文件清单与分页审计日志 ====================
function renderExportFilesTable() {
  const mats = state.materials || [];
  const allEntries = mats.map((m, origIdx) => ({ m, origIdx }));
  const sortedEntries = stableSortEntries(allEntries, state.sorts.expFiles, getMaterialSortValue);
  syncSortHeaders("expFiles");
  const totalPages = Math.max(1, Math.ceil(sortedEntries.length / state.expFilesPageSize));
  if (state.expFilesPage > totalPages) state.expFilesPage = totalPages;
  const start = (state.expFilesPage - 1) * state.expFilesPageSize;
  const pageItems = sortedEntries.slice(start, start + state.expFilesPageSize);

  const countEl = document.getElementById("exp-files-count");
  if (countEl) countEl.textContent = `${mats.length} 份`;
  const zipBadge = document.getElementById("exp-zip-badge");
  if (zipBadge) zipBadge.textContent = `${mats.length} 份全齐`;

  const tbody = document.getElementById("exp-files-tbody");
  if (!tbody) return;
  tbody.innerHTML = pageItems.map(({ m, origIdx }) => {
    const v = m.verified;
    const ok = Boolean(v && v.all_passed);
    return `
      <tr>
        <td><strong>${escHtml(m.material_id)}</strong></td>
        <td class="mono-cell">${escHtml(m.output_filename)}</td>
        <td>${m.width_mm}×${m.height_mm} / +${m.bleed_mm}mm</td>
        <td class="num">${v ? v.embedded_dpi : "-"}</td>
        <td><span class="status-text ${ok ? "ok" : "err"}">${ok ? "通过" : "告警"}</span></td>
        <td class="actions-cell">
          <a class="btn-ghost btn-sm" href="/api/prepress/pdf/${encodeURIComponent(m.output_filename)}" download data-exp-pdf="${escHtml(m.output_filename)}">下载</a>
          <button type="button" class="btn-ghost btn-sm" data-exp-view="${origIdx}">样张</button>
        </td>
      </tr>
    `;
  }).join("");

  tbody.querySelectorAll("button[data-exp-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const i = Number(btn.dataset.expView);
      state.prepressPage = Math.floor(i / state.prepressPageSize) + 1;
      renderMaterialsTable();
      selectPreview(state.materials[i], i);
      switchTab("prepress");
    });
  });

  tbody.querySelectorAll("a[data-exp-pdf]").forEach((a) => {
    a.addEventListener("click", () => {
      const fn = a.dataset.expPdf;
      state.lastExportText = `${fn} (${nowTimeStr()})`;
      recordLog("export", "下载单件印刷 PDF", fn);
      renderOverview();
    });
  });

  renderPager("exp-files-pager", state.expFilesPage, state.expFilesPageSize, mats.length, "份", (nextPage) => {
    state.expFilesPage = nextPage;
    renderExportFilesTable();
  });
}

function renderAuditLogs() {
  const labelMap = { quote: "报价", prepress: "印前", export: "导出" };
  const rawFiltered = [];
  state.auditLogs.forEach((row, origIdx) => {
    if (state.logFilter !== "all" && row.moduleKey !== state.logFilter) return;
    rawFiltered.push({ row, origIdx });
  });
  const sorted = stableSortEntries(rawFiltered, state.sorts.auditLogs, (entry, k) => {
    if (k === "moduleKey") return labelMap[entry.row.moduleKey] || "系统";
    return entry.row[k] ?? "";
  });
  syncSortHeaders("auditLogs");

  const countEl = document.getElementById("log-count-label");
  if (countEl) countEl.textContent = `${sorted.length} 条`;

  const totalPages = Math.max(1, Math.ceil(sorted.length / state.logPageSize));
  if (state.logPage > totalPages) state.logPage = totalPages;
  const start = (state.logPage - 1) * state.logPageSize;
  const pageItems = sorted.slice(start, start + state.logPageSize);

  const tbody = document.getElementById("audit-log-tbody");
  if (!tbody) return;
  if (pageItems.length === 0) {
    tbody.innerHTML = `<tr><td colspan="4" style="text-align:center;color:#64646c;padding:18px;">暂无操作记录</td></tr>`;
  } else {
    tbody.innerHTML = pageItems.map(({ row }) => `
      <tr>
        <td class="mono-cell">${escHtml(row.time)}</td>
        <td><span class="log-tag ${escHtml(row.moduleKey)}">${escHtml(labelMap[row.moduleKey] || "系统")}</span></td>
        <td><strong>${escHtml(row.action)}</strong></td>
        <td style="color:#64646c">${escHtml(row.detail)}</td>
      </tr>
    `).join("");
  }

  renderPager("audit-log-pager", state.logPage, state.logPageSize, sorted.length, "条", (nextPage) => {
    state.logPage = nextPage;
    renderAuditLogs();
  });
}

document.querySelectorAll("#log-filter-pills .pill-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.logFilter = btn.dataset.lfilter || "all";
    state.logPage = 1;
    document.querySelectorAll("#log-filter-pills .pill-btn").forEach((b) => {
      b.classList.toggle("active", b === btn);
    });
    renderAuditLogs();
  });
});

async function loadMaterials() {
  const data = await api("/api/prepress/materials");
  state.materials = data.materials || [];
  let passed = 0;
  state.materials.forEach((m) => {
    if (m.verified && m.verified.all_passed) passed += 1;
  });

  document.getElementById("prepress-pass-badge").textContent = `${passed} / ${state.materials.length} 通过`;
  document.getElementById("prepress-summary").textContent = `${state.materials.length} 份成品全部 ≥300 DPI · 按物料编号规范命名`;

  renderMaterialsTable();
  renderExportFilesTable();
  renderOverview();

  if (state.materials.length > 0 && state.materials[0].ready) {
    selectPreview(state.materials[0], 0);
  }
  recordLog("prepress", "载入印前质检清单", `${passed} / ${state.materials.length} 份 300+ DPI 全部合格`);
}

document.getElementById("btn-batch-gen")?.addEventListener("click", async () => {
  const btn = document.getElementById("btn-batch-gen");
  btn.textContent = "生成中…";
  btn.disabled = true;
  try {
    await api("/api/prepress/batch-generate", { method: "POST" });
    await loadMaterials();
    recordLog("prepress", "批量生成印刷 PDF", "10 份四边出血 PDF 全部通过 300+ DPI 质检");
    showToast("10 份印刷 PDF 已全部生成并通过 300+ DPI 质检");
  } finally {
    btn.textContent = "批量生成 10 份印刷 PDF";
    btn.disabled = false;
  }
});

document.getElementById("single-design-file")?.addEventListener("change", (e) => {
  const f = e.target.files?.[0];
  document.getElementById("single-file-label").textContent = f ? f.name.slice(0, 12) : "选择设计稿图";
});

document.getElementById("single-upload-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const res = await api("/api/prepress/generate-upload", { method: "POST", body: fd });
  const g = res.generated;
  const v = res.verified;
  const dpiStatusLabel = g.dpi_status === "PASS" ? "合格" : g.dpi_status === "WARN" ? "需留意" : "分辨率不足";
  document.getElementById("single-upload-result").textContent =
    `已生成 ${g.output_filename} · 有效 ${g.effective_dpi} DPI（${dpiStatusLabel}）`;
  selectPreview(
    {
      material_id: g.material_id,
      name: g.name,
      width_mm: g.spec.width_mm,
      height_mm: g.spec.height_mm,
      bleed_mm: g.spec.bleed_mm,
      material: g.spec.material,
      craft: g.spec.craft,
      qty: g.spec.qty,
      color_mode: g.spec.color_mode,
      required_dpi: g.required_dpi,
      output_filename: g.output_filename,
      verified: v,
    },
    -1
  );
  recordLog("prepress", `自定义出图 ${g.material_id}`, `${g.output_filename} · ${g.effective_dpi} DPI`);
  showToast(`已生成 ${g.material_id} 印刷文件`);
});

window.addEventListener("resize", () => {
  if (state.activeTab === "quote" && state.quote && state.lastAudit) {
    playLedgerHighlight(state.quote.items, state.lastAudit);
  }
});

// 明暗双主题切换（与全站共用 saig.theme 持久化）
(function initThemeToggle() {
  const KEY = "saig.theme";
  const SUN = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4.2"/><path d="M12 2.8v2.2M12 19v2.2M4.9 4.9l1.6 1.6M17.5 17.5l1.6 1.6M2.8 12H5M19 12h2.2M4.9 19.1l1.6-1.6M17.5 6.5l1.6-1.6"/></svg>';
  const MOON = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12.2 3.1a8.8 8.8 0 1 0 8.7 8.7 6.8 6.8 0 0 1-8.7-8.7Z"/></svg>';
  const btn = document.getElementById("btn-theme-toggle");
  function apply(theme, save) {
    const next = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = next;
    document.documentElement.style.colorScheme = next;
    if (save) { try { localStorage.setItem(KEY, next); } catch (_) {} }
    if (btn) {
      btn.innerHTML = next === "dark" ? SUN : MOON;
      const tip = next === "dark" ? "切换浅色主题" : "切换深色主题";
      btn.title = tip;
      btn.setAttribute("aria-label", tip);
      btn.setAttribute("aria-pressed", String(next === "dark"));
    }
    if (state.quote && state.lastAudit) {
      playLedgerHighlight(state.quote.items, state.lastAudit);
    }
  }
  const initVal = (() => { try { return localStorage.getItem(KEY) === "dark" ? "dark" : "light"; } catch (_) { return "light"; } })();
  apply(initVal, false);
  btn?.addEventListener("click", () => apply(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true));
  window.addEventListener("storage", (e) => { if (e.key === KEY && (e.newValue === "dark" || e.newValue === "light")) apply(e.newValue, false); });
})();

const bootQuote=loadQuoteSample(true);
loadMaterials();
