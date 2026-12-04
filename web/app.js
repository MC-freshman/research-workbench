/* 科研研究工作台 · M1 前端（零构建，原生 JS） */
(() => {
  const state = {
    health: null,
    contracts: [],
    domain: null,
    projects: [],
    project: null,
    type: "source",
    entities: [],
    editingId: null,
    schemas: {},
    reports: [],
    reportName: null,
    flow: { gaps: [], candidates: [], experiments: [], decisions: [] },
  };

  const el = (id) => document.getElementById(id);

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    let payload = null;
    try {
      payload = await response.json();
    } catch (err) {
      payload = { error: { code: "NON_JSON", message: "服务返回了非 JSON 响应" } };
    }
    if (!response.ok) {
      const error = new Error((payload.error && payload.error.message) || "请求失败");
      error.status = response.status;
      error.payload = payload;
      throw error;
    }
    return payload;
  }

  function showResult(text, ok) {
    const box = el("result");
    box.textContent = text;
    box.className = "result " + (ok ? "ok" : "err");
  }

  function renderHealth() {
    const node = el("health");
    const health = state.health;
    if (!health) {
      node.textContent = "健康检查失败";
      node.className = "health fail";
      return;
    }
    node.className = "health " + (health.status === "ok" ? "ok" : "fail");
    node.textContent = [
      health.status === "ok" ? "健康" : "异常",
      "契约 " + health.contractsLoaded,
      "领域 " + health.domainId,
      "目录 " + health.catalogCompleteness,
      "项目 " + health.projects,
      health.dataDirWritable ? "可写" : "不可写",
    ].join(" · ");
    el("version").textContent = "v" + health.version;
  }

  function renderDomainHint() {
    if (!state.domain) return;
    const summary = state.domain.summary;
    el("domain-hint").textContent =
      "领域：" + summary.name + "；CCF 目录 " + summary.catalog.version +
      "（" + summary.catalog.completeness + "，" + summary.catalog.venueCount + " 个 venue）；" +
      (summary.catalogReady ? "目录已全量" : "目录为种子，筛选需标注 catalog-incomplete");
  }

  function renderProjects() {
    const list = el("project-list");
    list.innerHTML = "";
    if (!state.projects.length) {
      const empty = document.createElement("li");
      empty.textContent = "还没有项目";
      empty.className = "meta";
      list.appendChild(empty);
      return;
    }
    state.projects.forEach((project) => {
      const item = document.createElement("li");
      item.textContent = project.name;
      const sub = document.createElement("span");
      sub.className = "sub";
      sub.textContent = project.id + " · " + project.domain;
      item.appendChild(sub);
      if (state.project && state.project.id === project.id) item.classList.add("active");
      item.addEventListener("click", () => selectProject(project.id));
      list.appendChild(item);
    });
  }

  function renderStats(stats) {
    const node = el("stats");
    node.innerHTML = "";
    const rows = [["实体总数", stats.total], ["审计记录", stats.auditEntries]];
    Object.keys(stats.byType || {}).sort().forEach((type) => rows.push([type, stats.byType[type]]));
    rows.forEach(([label, value]) => {
      const chip = document.createElement("span");
      chip.className = "stat";
      chip.textContent = label;
      const strong = document.createElement("strong");
      strong.textContent = value;
      chip.appendChild(strong);
      node.appendChild(chip);
    });
  }

  function renderTabs() {
    const wrap = el("type-tabs");
    wrap.innerHTML = "";
    state.contracts.forEach((row) => {
      const button = document.createElement("button");
      button.textContent = row.type;
      button.title = row.title;
      if (row.type === state.type) button.classList.add("active");
      button.addEventListener("click", () => {
        state.type = row.type;
        state.editingId = null;
        el("editor").value = "";
        el("editor-title").textContent = "实体编辑器 · " + row.type;
        renderTabs();
        loadEntities();
      });
      wrap.appendChild(button);
    });
  }

  function renderEntities() {
    const list = el("entity-list");
    list.innerHTML = "";
    if (!state.entities.length) {
      const empty = document.createElement("li");
      empty.textContent = "该类型暂无实体";
      empty.className = "meta";
      list.appendChild(empty);
      return;
    }
    state.entities.forEach((entity) => {
      const item = document.createElement("li");
      const title = entity.payload.title || entity.payload.statement || entity.payload.text ||
        entity.payload.problemStatement || entity.payload.summary || entity.id;
      item.textContent = String(title).slice(0, 80);
      const sub = document.createElement("span");
      sub.className = "sub";
      sub.textContent = entity.id + " · " + entity.updatedAt;
      item.appendChild(sub);
      if (state.editingId === entity.id) item.classList.add("active");
      item.addEventListener("click", () => openEntity(entity));
      list.appendChild(item);
    });
  }

  async function loadProjects() {
    const payload = await api("/api/projects");
    state.projects = payload.projects || [];
    renderProjects();
  }

  async function selectProject(projectId) {
    const project = await api("/api/projects/" + projectId);
    state.project = project;
    renderProjects();
    el("project-panel").hidden = false;
    el("empty-panel").hidden = true;
    el("project-title").textContent = project.name;
    el("project-meta").textContent =
      project.id + " · " + project.domain + " · " + project.createdAt;
    await refreshAll();
    el("flow-panel").hidden = false;
    el("reports-panel").hidden = false;
    await Promise.all([loadFlow(), loadReports()]);
    el("audit-panel").hidden = false;
    await loadAudit();
  }

  async function refreshAll() {
    const stats = await api("/api/projects/" + state.project.id + "/stats");
    renderStats(stats);
    await loadEntities();
  }

  async function loadEntities() {
    const payload = await api(
      "/api/projects/" + state.project.id + "/entities/" + state.type + "?limit=200");
    state.entities = payload.entities || [];
    renderEntities();
  }

  async function loadAudit() {
    if (!state.project) return;
    const payload = await api("/api/projects/" + state.project.id + "/audit?limit=30");
    const list = el("audit-list");
    list.innerHTML = "";
    (payload.audit || []).forEach((row) => {
      const item = document.createElement("li");
      item.textContent = row.at + " · " + row.action + " · " + JSON.stringify(row.detail);
      list.appendChild(item);
    });
  }

  /* ---------- 研究流程与人工确认 ---------- */

  function flowItem(title, sub) {
    const item = document.createElement("li");
    const strong = document.createElement("strong");
    strong.textContent = title;
    item.appendChild(strong);
    const meta = document.createElement("span");
    meta.className = "sub";
    meta.textContent = sub;
    item.appendChild(meta);
    return item;
  }

  function miniButton(text, handler, danger) {
    const button = document.createElement("button");
    button.textContent = text;
    button.className = "mini" + (danger ? " danger" : " secondary");
    button.addEventListener("click", handler);
    return button;
  }

  function flowEmpty(listId, text) {
    const list = el(listId);
    list.innerHTML = "";
    const empty = document.createElement("li");
    empty.textContent = text;
    empty.className = "meta";
    list.appendChild(empty);
  }

  async function loadFlow() {
    if (!state.project) return;
    const base = "/api/projects/" + state.project.id + "/entities/";
    const [gaps, candidates, experiments, decisions] = await Promise.all([
      api(base + "gap?limit=200"),
      api(base + "candidate?limit=200"),
      api(base + "experiment?limit=200"),
      api(base + "decision?limit=200"),
    ]);
    state.flow = {
      gaps: gaps.entities || [],
      candidates: candidates.entities || [],
      experiments: experiments.entities || [],
      decisions: decisions.entities || [],
    };
    renderFlow();
  }

  function renderFlow() {
    const flow = state.flow;
    if (!flow.gaps.length) {
      flowEmpty("flow-gaps", "暂无空白，先跑阶段一");
    } else {
      const list = el("flow-gaps");
      list.innerHTML = "";
      flow.gaps.forEach((gap) => {
        const payload = gap.payload;
        const item = flowItem(String(payload.statement || gap.id).slice(0, 90),
          gap.id + " · " + payload.status + " · 优先级 " + (payload.priority == null ? "-" : payload.priority));
        const actions = document.createElement("div");
        actions.className = "mini-actions";
        actions.appendChild(miniButton("确认空白", () => confirmGap(gap.id, "approve")));
        actions.appendChild(miniButton("驳回", () => confirmGap(gap.id, "reject"), true));
        item.appendChild(actions);
        item.addEventListener("click", (event) => {
          if (event.target.tagName === "BUTTON") return;
          openEntityOfType(gap).catch((err) => showResult(err.message, false));
        });
        list.appendChild(item);
      });
    }

    if (!flow.candidates.length) {
      flowEmpty("flow-candidates", "暂无候选，跑阶段二生成");
    } else {
      const list = el("flow-candidates");
      list.innerHTML = "";
      flow.candidates.forEach((candidate) => {
        const payload = candidate.payload;
        const item = flowItem(String(payload.problemStatement || candidate.id).slice(0, 90),
          candidate.id + " · " + payload.status + " · " + payload.contributionType + " · gap " + payload.gapId);
        item.addEventListener("click", () => openEntityOfType(candidate).catch((err) => showResult(err.message, false)));
        list.appendChild(item);
      });
    }

    const experimentStates = {};
    if (!flow.experiments.length) {
      flowEmpty("flow-experiments", "暂无实验设计");
    } else {
      const list = el("flow-experiments");
      list.innerHTML = "";
      flow.experiments.forEach((experiment) => {
        const payload = experiment.payload;
        const result = payload.result || {};
        const sandbox = payload.sandbox || {};
        experimentStates[experiment.id] = result.state;
        const item = flowItem(experiment.id + " · " + result.state,
          (sandbox.isolation || "-") + " · 日志 " + String(result.logsSha256 || "-").slice(0, 12) +
          " · 证据 " + ((result.evidence || []).length));
        item.addEventListener("click", () => openEntityOfType(experiment).catch((err) => showResult(err.message, false)));
        list.appendChild(item);
      });
    }

    if (!flow.decisions.length) {
      flowEmpty("flow-decisions", "暂无决策");
    } else {
      const list = el("flow-decisions");
      list.innerHTML = "";
      flow.decisions.forEach((decision) => {
        const payload = decision.payload;
        const expState = payload.experimentId ? (experimentStates[payload.experimentId] || "-") : "-";
        const item = flowItem(decision.id + " · " + payload.verdict,
          String(payload.rationale || "").slice(0, 90) + " · 实验 " + expState);
        const actions = document.createElement("div");
        actions.className = "mini-actions";
        [["继续写作", "proceed"], ["改题", "revise"], ["补实验", "augment"], ["停止", "stop"]]
          .forEach(([label, verdict]) => {
            actions.appendChild(miniButton(label,
              () => confirmDecision(decision.id, verdict), verdict === "stop"));
          });
        item.appendChild(actions);
        item.addEventListener("click", (event) => {
          if (event.target.tagName === "BUTTON") return;
          openEntityOfType(decision).catch((err) => showResult(err.message, false));
        });
        list.appendChild(item);
      });
    }
  }

  async function openEntityOfType(entity) {
    if (state.type !== entity.type) {
      state.type = entity.type;
      renderTabs();
      await loadEntities();
    }
    openEntity(entity);
  }

  async function confirmGap(gapId, decision) {
    const label = decision === "approve" ? "确认该空白进入验证" : "驳回该空白";
    const note = window.prompt(label + "，可填写理由（留空直接确认）");
    if (note === null) return;
    try {
      const payload = await api("/api/projects/" + state.project.id + "/confirmations/gap", {
        method: "POST",
        body: JSON.stringify({ gapId: gapId, decision: decision, note: note }),
      });
      await loadFlow();
      await loadAudit();
      showResult("已记录空白确认：" + gapId + " → " + payload.status, true);
    } catch (err) {
      showResult("空白确认失败：" + err.message, false);
    }
  }

  async function confirmDecision(decisionId, verdict) {
    const labels = { proceed: "继续写作", revise: "改题", augment: "补实验", stop: "停止" };
    const note = window.prompt("确认“" + labels[verdict] + "”？可填写理由（留空直接确认）");
    if (note === null) return;
    try {
      const payload = await api("/api/projects/" + state.project.id + "/confirmations/decision", {
        method: "POST",
        body: JSON.stringify({ decisionId: decisionId, verdict: verdict, note: note }),
      });
      await loadFlow();
      await loadAudit();
      showResult("决策 " + decisionId + " 已记录：" + labels[payload.verdict], true);
    } catch (err) {
      showResult("决策确认失败：" + err.message, false);
    }
  }

  async function exportHandoff() {
    if (!state.project) return;
    const decisions = state.flow.decisions || [];
    const target = decisions.find((row) => row.payload.verdict === "proceed") || decisions[0];
    if (!target) {
      showResult("没有决策记录，先运行阶段二", false);
      return;
    }
    if (!window.confirm("将决策 " + target.id + " 的证据包导出给 paper-author，确认继续？")) return;
    try {
      const payload = await api("/api/projects/" + state.project.id + "/handoff", {
        method: "POST",
        body: JSON.stringify({ decisionId: target.id }),
      });
      el("handoff-status").textContent =
        "已导出 " + payload.path + " · sha256 " + payload.bundleSha256.slice(0, 12);
      await loadAudit();
      showResult("论文交接包已导出：" + payload.path, true);
    } catch (err) {
      showResult("交接失败：" + err.message, false);
    }
  }

  async function generateOutline() {
    if (!state.project) return;
    const decisions = state.flow.decisions || [];
    const target = decisions.find((row) => row.payload.verdict === "proceed") || decisions[0];
    if (!target) {
      showResult("没有决策记录，先运行阶段二", false);
      return;
    }
    if (!window.confirm("基于决策 " + target.id + " 生成论文大纲？")) return;
    try {
      const payload = await api("/api/projects/" + state.project.id + "/outline", {
        method: "POST",
        body: JSON.stringify({ decisionId: target.id }),
      });
      el("outline-status").textContent =
        "已生成 " + payload.path + " · sha256 " + payload.outlineSha256.slice(0, 12);
      await loadReports();
      await loadAudit();
      showResult("论文大纲已生成：" + payload.path, true);
    } catch (err) {
      showResult("大纲生成失败：" + err.message, false);
    }
  }

  /* ---------- 阶段报告 ---------- */

  async function loadReports() {
    if (!state.project) return;
    const payload = await api("/api/projects/" + state.project.id + "/reports");
    state.reports = payload.reports || [];
    renderReports();
  }

  function renderReports() {
    const list = el("report-list");
    list.innerHTML = "";
    if (!state.reports.length) {
      const empty = document.createElement("li");
      empty.textContent = "暂无阶段报告";
      empty.className = "meta";
      list.appendChild(empty);
      return;
    }
    state.reports.forEach((report) => {
      const item = document.createElement("li");
      item.textContent = report.name;
      const sub = document.createElement("span");
      sub.className = "sub";
      sub.textContent = report.kind + " · " + report.bytes + " B · " + report.modifiedAt;
      item.appendChild(sub);
      if (state.reportName === report.name) item.classList.add("active");
      item.addEventListener("click", () => openReport(report.name).catch((err) => showResult(err.message, false)));
      list.appendChild(item);
    });
  }

  async function openReport(name) {
    const payload = await api("/api/projects/" + state.project.id + "/reports/" + encodeURIComponent(name));
    state.reportName = name;
    el("report-view").textContent = payload.content;
    renderReports();
  }

  function openEntity(entity) {
    state.editingId = entity.id;
    el("editor").value = JSON.stringify(entity.payload, null, 2);
    el("editor-title").textContent = "编辑 " + entity.id;
    el("editor-status").textContent = "sha256 " + entity.sha256.slice(0, 12);
    renderEntities();
    showResult("已载入 " + entity.id, true);
  }

  async function schemaFor(type) {
    if (state.schemas[type]) return state.schemas[type];
    const payload = await api("/api/contracts/" + type);
    state.schemas[type] = payload.schema;
    return payload.schema;
  }

  function sampleFromSchema(schema) {
    if (!schema) return {};
    if (schema.const !== undefined) return schema.const;
    if (schema.enum) return schema.enum[0];
    switch (schema.type) {
      case "string":
        return "";
      case "integer":
      case "number":
        return schema.minimum !== undefined ? schema.minimum : 0;
      case "boolean":
        return false;
      case "array":
        return [];
      case "object": {
        const result = {};
        (schema.required || []).forEach((key) => {
          result[key] = sampleFromSchema((schema.properties || {})[key] || {});
        });
        return result;
      }
      default:
        return null;
    }
  }

  async function insertTemplate() {
    const schema = await schemaFor(state.type);
    const sample = sampleFromSchema(schema);
    el("editor").value = JSON.stringify(sample, null, 2);
    state.editingId = null;
    el("editor-title").textContent = "新建 " + state.type;
    el("editor-status").textContent = "模板仅含必填字段";
    showResult("已插入模板；请补全内容后保存", true);
  }

  async function saveEntity() {
    let payload;
    try {
      payload = JSON.parse(el("editor").value);
    } catch (err) {
      showResult("JSON 解析失败：" + err.message, false);
      return;
    }
    try {
      let saved;
      if (state.editingId) {
        saved = await api("/api/projects/" + state.project.id + "/entities/" + state.type + "/" + state.editingId, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
      } else {
        saved = await api("/api/projects/" + state.project.id + "/entities/" + state.type, {
          method: "POST",
          body: JSON.stringify(payload),
        });
      }
      state.editingId = saved.id;
      el("editor").value = JSON.stringify(saved.payload, null, 2);
      el("editor-title").textContent = "编辑 " + saved.id;
      el("editor-status").textContent = "sha256 " + saved.sha256.slice(0, 12);
      showResult("已保存 " + saved.id, true);
      await refreshAll();
      await loadFlow();
      await loadAudit();
    } catch (err) {
      const details = err.payload && err.payload.error && err.payload.error.details;
      const code = err.payload && err.payload.error && err.payload.error.code;
      showResult("保存失败 [" + (code || err.status) + "] " + err.message +
        (details ? "\n" + details.map((d) => d.path + " " + d.rule + ": " + d.detail).join("\n") : ""), false);
    }
  }

  async function deleteEntity() {
    if (!state.editingId) {
      showResult("请先选择已存在的实体", false);
      return;
    }
    if (!window.confirm("确认删除 " + state.editingId + " ？此操作会写入审计。")) return;
    try {
      await api("/api/projects/" + state.project.id + "/entities/" + state.type + "/" + state.editingId, {
        method: "DELETE",
      });
      showResult("已删除 " + state.editingId, true);
      state.editingId = null;
      el("editor").value = "";
      await refreshAll();
      await loadFlow();
      await loadAudit();
    } catch (err) {
      showResult("删除失败：" + err.message, false);
    }
  }

  function bind() {
    el("create-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = new FormData(event.target);
      try {
        const project = await api("/api/projects", {
          method: "POST",
          body: JSON.stringify({
            name: form.get("name"),
            domain: form.get("domain"),
            description: form.get("description"),
          }),
        });
        event.target.reset();
        await loadProjects();
        await selectProject(project.id);
      } catch (err) {
        window.alert("创建失败：" + err.message);
      }
    });
    el("new-entity").addEventListener("click", () => {
      state.editingId = null;
      el("editor").value = "";
      el("editor-title").textContent = "新建 " + state.type;
      el("editor-status").textContent = "";
      renderEntities();
      showResult("填写 JSON 后点击“校验并保存”", true);
    });
    el("template-entity").addEventListener("click", () => insertTemplate().catch((err) => showResult(err.message, false)));
    el("refresh-entities").addEventListener("click", () => loadEntities().catch((err) => showResult(err.message, false)));
    el("save-entity").addEventListener("click", saveEntity);
    el("delete-entity").addEventListener("click", deleteEntity);
    el("refresh-audit").addEventListener("click", () => loadAudit().catch(() => {}));
    el("refresh-flow").addEventListener("click",
      () => loadFlow().catch((err) => showResult(err.message, false)));
    el("refresh-reports").addEventListener("click",
      () => loadReports().catch((err) => showResult(err.message, false)));
    el("export-handoff").addEventListener("click", exportHandoff);
    el("generate-outline").addEventListener("click", generateOutline);
  }

  async function boot() {
    bind();
    try {
      state.health = await api("/api/health");
      renderHealth();
      const contracts = await api("/api/contracts");
      state.contracts = contracts.types || [];
      state.domain = await api("/api/domain");
      renderDomainHint();
      renderTabs();
      await loadProjects();
    } catch (err) {
      el("health").textContent = "启动失败：" + err.message;
      el("health").className = "health fail";
    }
  }

  boot();
})();
