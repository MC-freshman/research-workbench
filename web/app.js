/* 科研研究工作台 · 前端（零构建，原生 JS；schema 驱动表单编辑） */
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
    facets: null,
    facetSel: { purpose: new Set(), mechanism: new Set() },
    handoffExported: false,
    formValues: null,
    entityQuery: "",
    entityStatus: "",
  };

  const el = (id) => document.getElementById(id);

  /* ---------- 中文文案字典 ---------- */
  const TYPE_CN = {
    source: "证据来源",
    paper: "论文",
    claim: "主张",
    evidence_span: "证据片段",
    gap: "研究空白",
    candidate: "候选研究点",
    experiment: "实验",
    decision: "决策",
  };

  /* 表单首屏只放判断与编辑最常用的字段，其余收进「更多字段」 */
  const CORE_FIELDS = {
    source: ["title", "kind", "url", "retrievedAt", "access", "trustTier"],
    paper: ["title", "sourceId", "year", "venue", "fullTextStatus", "abstract"],
    claim: ["text", "paperId", "kind", "status", "confidence", "spanIds"],
    evidence_span: ["quote", "claimId", "locator", "verified"],
    gap: ["statement", "regionType", "confidence", "priority", "status", "searchBoundary"],
    candidate: ["gapId", "problemStatement", "falsifiableHypothesis", "contributionType", "ccfTarget", "status"],
    experiment: ["candidateId", "design", "result", "sandbox"],
    decision: ["candidateId", "experimentId", "verdict", "rationale"],
  };

  const STATUS_FIELD = {
    paper: ["paper.fullTextStatus", "fullTextStatus"],
    claim: ["claim.status", "status"],
    gap: ["gap.status", "status"],
    candidate: ["candidate.status", "status"],
    experiment: ["experiment.result.state", "result.state"],
    decision: ["decision.verdict", "verdict"],
  };

  const GLOBAL_FIELD_CN = {
    id: "编号",
    title: "标题",
    year: "年份",
    doi: "DOI",
    url: "链接",
    notes: "备注",
    scores: "四维评分",
    searchBoundary: "检索边界",
    ccfTarget: "CCF 目标",
    provenance: "采集来源",
    locator: "定位信息",
    design: "实验设计",
    sandbox: "沙箱与授权",
    result: "实验结果",
    approvals: "批准记录",
    ccfAssessment: "CCF 评估",
  };

  const FIELD_CN = {
    source: {
      kind: "来源类型",
      publisher: "出版方",
      retrievedAt: "获取时间",
      access: "获取权限",
      trustTier: "可信层级",
      provenance: { collector: "采集人", query: "检索式", window: "检索时间窗" },
    },
    paper: {
      sourceId: "来源编号",
      venue: "发表载体",
      ccfRank: "CCF 等级",
      ccfCatalogId: "CCF 目录 ID",
      ccfCatalogVersion: "CCF 目录版本",
      paperType: "论文类型",
      peerReviewed: "是否同行评审",
      fullTextStatus: "全文状态",
      abstract: "摘要",
      keywords: "关键词",
      codeUrl: "代码链接",
      dataUrl: "数据链接",
      retracted: "是否撤稿",
    },
    claim: {
      paperId: "论文编号",
      text: "主张内容",
      kind: "主张类型",
      status: "核验状态",
      confidence: "置信度",
      spanIds: "证据片段编号",
      tags: "标签",
    },
    evidence_span: {
      claimId: "主张编号",
      quote: "原文引文",
      sourceSha256: "来源内容 sha256",
      verified: "是否已核验",
      verifier: "核验人",
      locator: {
        page: "页码",
        section: "章节",
        paragraph: "段落",
        figure: "图",
        table: "表",
        logLine: "日志行号",
        timestamp: "时间戳",
      },
    },
    gap: {
      statement: "空白描述",
      regionType: "空白类型",
      confidence: "置信度",
      representativeWorkIds: "代表工作编号",
      counterexampleIds: "反例编号",
      priority: "优先级",
      status: "状态",
      searchBoundary: {
        queries: "检索式",
        databases: "数据库",
        accessedAt: "检索时间",
        unvisited: "未访问来源",
      },
      scores: {
        novelty: "新颖性",
        feasibility: "可行性",
        impact: "影响力",
        evidenceStrength: "证据强度",
      },
    },
    candidate: {
      gapId: "空白编号",
      problemStatement: "问题陈述",
      nearestNeighborIds: "最近邻编号",
      contributionType: "贡献类型",
      falsifiableHypothesis: "可证伪假设",
      successCriteria: "成功判据",
      failureCriteria: "失败判据",
      risks: "风险",
      status: "状态",
      ccfTarget: {
        minRank: "最低 CCF 等级",
        venues: "目标载体",
        rationale: "理由",
        catalogId: "CCF 目录 ID",
        catalogVersion: "CCF 目录版本",
      },
    },
    experiment: {
      candidateId: "候选编号",
      design: {
        baseline: "基线方案",
        treatment: "实验方案",
        ablations: "消融项",
        metrics: "评估指标",
        stoppingRule: "停止规则",
        repetitions: "重复次数",
      },
      sandbox: {
        isolation: "隔离方式",
        permissions: "权限范围",
        codeSha256: "代码 sha256",
        dataSha256: "数据 sha256",
        envSha256: "环境 sha256",
        authorizedBy: "授权人",
        authorizedAt: "授权时间",
      },
      result: {
        state: "结果状态",
        summary: "结果摘要",
        evidence: "证据",
        logsSha256: "日志 sha256",
      },
    },
    decision: {
      candidateId: "候选编号",
      experimentId: "实验编号",
      verdict: "结论",
      rationale: "理由",
      nextActions: "后续动作",
      approvals: { by: "批准人", at: "批准时间", scope: "批准范围" },
      ccfAssessment: { rank: "CCF 等级", venues: "会议/期刊", shortfalls: "差距" },
    },
  };

  const ENUM_CN = {
    "source.kind": { bibliographic: "文献/书目", production: "生产环境", standard: "标准", patent: "专利", code: "代码", dataset: "数据集", "local-document": "本地文档" },
    "source.access": { open: "开放获取", restricted: "受限", "metadata-only": "仅元数据" },
    "source.trustTier": { "peer-reviewed-a": "同行评审 A", "peer-reviewed-b": "同行评审 B", "peer-reviewed-other": "同行评审其他", preprint: "预印本", production: "生产环境", vendor: "厂商文档", patent: "专利", code: "代码", unknown: "未知" },
    "paper.ccfRank": { A: "A 类", B: "B 类", C: "C 类", none: "非 CCF", unknown: "未知" },
    "paper.paperType": { full: "长文", short: "短文", demo: "演示", findings: "Findings", workshop: "研讨会", unknown: "未知" },
    "paper.fullTextStatus": { parsed: "全文已解析", "metadata-only": "仅元数据", missing: "缺失" },
    "claim.kind": { problem: "问题", method: "方法", hypothesis: "假设", result: "结果", limitation: "局限", definition: "定义" },
    "claim.status": { supported: "已支持", contested: "有争议", unsupported: "未支持", unverified: "未核验" },
    "gap.regionType": { uncovered: "未覆盖", "partially-covered": "部分覆盖", "conflicting-evidence": "证据冲突", "context-gap": "情境空白", "measurement-gap": "测量空白", "not-detected": "未检测到" },
    "gap.status": { candidate: "候选", screened: "已筛选", approved: "已确认", rejected: "已驳回" },
    "candidate.contributionType": { theory: "理论", method: "方法", data: "数据", system: "系统", empirical: "实证" },
    "candidate.ccfTarget.minRank": { B: "B 类及以上", A: "A 类及以上" },
    "candidate.status": { draft: "草稿", screened: "已筛选", approved: "已采纳", rejected: "已否决" },
    "experiment.result.state": { passed: "通过", failed: "失败", negative: "负例成立", "not-run": "未运行" },
    "decision.verdict": { proceed: "继续写作", revise: "改题", augment: "补实验", stop: "停止" },
    "decision.ccfAssessment.rank": { A: "A 类", B: "B 类", C: "C 类", none: "非 CCF", unknown: "未知" },
  };

  const PATTERN_HINT = {
    "^[a-f0-9]{64}$": "64 位十六进制字符串",
    "^https?://": "以 http:// 或 https:// 开头",
    "^[a-z][a-z0-9_-]{2,63}$": "小写字母开头，可含数字、下划线、连字符",
  };

  const LONG_FIELDS = new Set([
    "statement", "rationale", "problemStatement", "falsifiableHypothesis",
    "quote", "abstract", "notes", "summary", "baseline", "treatment",
    "stoppingRule", "isolation", "permissions",
  ]);

  function typeName(type) { return TYPE_CN[type] || type; }

  function fieldLabel(type, key, parents) {
    let node = FIELD_CN[type];
    for (const p of parents) {
      node = node && typeof node === "object" ? node[p] : undefined;
    }
    if (typeof node === "string") return node;
    if (GLOBAL_FIELD_CN[key]) return GLOBAL_FIELD_CN[key];
    return key;
  }

  function enumText(type, relKey, value) {
    if (value === null || value === undefined || value === "") return "-";
    const table = ENUM_CN[type + "." + relKey];
    return table && table[value] ? table[value] : value;
  }

  /* ---------- 状态徽标与摘要 ---------- */
  const BADGE_TONE = {
    "gap.status": { approved: "ok", rejected: "bad", candidate: "info", screened: "muted" },
    "candidate.status": { approved: "ok", rejected: "bad", screened: "warn", draft: "muted" },
    "claim.status": { supported: "ok", contested: "warn", unsupported: "bad", unverified: "muted" },
    "claim.kind": { problem: "info", method: "info", hypothesis: "info", result: "ok", limitation: "warn", definition: "muted" },
    "experiment.result.state": { passed: "ok", failed: "bad", negative: "warn", "not-run": "muted" },
    "decision.verdict": { proceed: "ok", revise: "warn", augment: "warn", stop: "bad" },
    "paper.fullTextStatus": { parsed: "ok", "metadata-only": "warn", missing: "bad" },
    "paper.ccfRank": { A: "ok", B: "info", C: "muted", none: "muted", unknown: "muted" },
    "source.kind": { bibliographic: "info", production: "warn", standard: "info", patent: "info", code: "info", dataset: "info", "local-document": "muted" },
    "source.trustTier": { "peer-reviewed-a": "ok", "peer-reviewed-b": "ok", "peer-reviewed-other": "info", preprint: "warn", production: "warn", vendor: "info", patent: "info", code: "info", unknown: "muted" },
    "source.access": { open: "ok", restricted: "warn", "metadata-only": "muted" },
  };

  function badge(text, tone) {
    const node = document.createElement("span");
    node.className = "badge " + (tone || "muted");
    node.textContent = text;
    return node;
  }

  function statusBadge(key, value) {
    const type = key.split(".")[0];
    const relKey = key.split(".").slice(1).join(".");
    const tones = BADGE_TONE[key] || {};
    const node = badge(enumText(type, relKey, value), tones[value] || "muted");
    node.title = String(value === null || value === undefined ? "-" : value);
    return node;
  }

  function entityBadge(entity) {
    const payload = entity.payload || {};
    switch (entity.type) {
      case "gap": return statusBadge("gap.status", payload.status);
      case "candidate": return statusBadge("candidate.status", payload.status);
      case "claim": return statusBadge("claim.status", payload.status);
      case "experiment": return statusBadge("experiment.result.state", (payload.result || {}).state);
      case "decision": return statusBadge("decision.verdict", payload.verdict);
      case "paper": return statusBadge("paper.fullTextStatus", payload.fullTextStatus);
      case "source": return statusBadge("source.kind", payload.kind);
      case "evidence_span": {
        const node = badge(payload.verified ? "已核验" : "未核验", payload.verified ? "ok" : "warn");
        node.title = String(payload.verified);
        return node;
      }
      default:
        return null;
    }
  }

  function isolationText(value) {
    if (!value) return "-";
    return String(value).includes("not-a-security-boundary")
      ? "本地受限进程（非安全沙箱）" : String(value);
  }

  function domainText(value) {
    const table = { "security-agent": "安全智能体", general: "通用" };
    return table[value] || value || "-";
  }

  function catalogText(value) {
    const table = { seed: "种子目录（未全量）", partial: "部分目录", full: "全量目录" };
    return table[value] || value || "-";
  }

  function entityTitle(entity) {
    const payload = entity.payload || {};
    return String(payload.title || payload.statement || payload.text ||
      payload.problemStatement || payload.rationale || payload.summary ||
      typeName(entity.type)).slice(0, 80);
  }

  function entityStatusValue(entity) {
    const payload = entity.payload || {};
    if (entity.type === "paper") return payload.fullTextStatus || "";
    if (entity.type === "experiment") return (payload.result || {}).state || "";
    if (entity.type === "decision") return payload.verdict || "";
    return payload.status || "";
  }

  function entityStatusText(entity, value) {
    const pair = STATUS_FIELD[entity.type];
    if (!pair || !value) return "";
    const dot = pair[0].lastIndexOf(".");
    if (dot < 0) return value;
    return enumText(pair[0].slice(0, dot), pair[0].slice(dot + 1), value);
  }

  function hasValue(value) {
    if (value === null || value === undefined) return false;
    if (typeof value === "string") return value.trim() !== "";
    if (Array.isArray(value)) return value.length > 0;
    if (typeof value === "object") return Object.keys(value).length > 0;
    return true;
  }

  function renderEntityStatusFilter() {
    const select = el("entity-status-filter");
    if (!select) return;
    const values = [];
    state.entities.forEach((entity) => {
      const value = entityStatusValue(entity);
      if (value && !values.includes(value)) values.push(value);
    });
    if (state.entityStatus && !values.includes(state.entityStatus)) state.entityStatus = "";
    select.innerHTML = '<option value="">全部状态</option>';
    values.sort().forEach((value) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = entityStatusText(state.entities.find((e) => entityStatusValue(e) === value), value);
      if (state.entityStatus === value) option.selected = true;
      select.appendChild(option);
    });
    select.disabled = values.length === 0;
  }

  function entitySummary(entity) {
    const payload = entity.payload || {};
    switch (entity.type) {
      case "paper":
        return [payload.venue, payload.year ? payload.year + " 年" : "",
          enumText("paper", "ccfRank", payload.ccfRank)].filter(Boolean).join(" · ");
      case "claim":
        return [enumText("claim", "kind", payload.kind),
          "置信度 " + (payload.confidence === null || payload.confidence === undefined
            ? "-" : Number(payload.confidence).toFixed(2))].join(" · ");
      case "evidence_span": {
        const locator = payload.locator || {};
        return "第 " + (locator.page || "?") + " 页" +
          (locator.section ? " · " + locator.section : "");
      }
      case "gap":
        return [enumText("gap", "regionType", payload.regionType),
          "优先级 " + (payload.priority === null || payload.priority === undefined
            ? "-" : Number(payload.priority).toFixed(1))].join(" · ");
      case "candidate":
        return [enumText("candidate", "contributionType", payload.contributionType),
          "CCF 目标 " + enumText("candidate.ccfTarget", "minRank", (payload.ccfTarget || {}).minRank)].join(" · ");
      case "experiment": {
        const result = payload.result || {};
        return ["隔离：" + isolationText((payload.sandbox || {}).isolation),
          "证据 " + (result.evidence || []).length + " 条"].join(" · ");
      }
      case "decision":
        return String(payload.rationale || "").slice(0, 60);
      case "source":
        return [enumText("source", "kind", payload.kind),
          enumText("source", "trustTier", payload.trustTier)].join(" · ");
      default:
        return "";
    }
  }

  async function copyText(text, button) {
    const original = button.textContent;
    try {
      await navigator.clipboard.writeText(text);
    } catch (err) {
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      try {
        document.execCommand("copy");
      } catch (fallbackError) { /* 复制不可用时保持原文 */ }
      area.remove();
    }
    button.textContent = "已复制";
    setTimeout(() => { button.textContent = original; }, 1600);
  }

  /* ---------- 安全 Markdown 渲染（零依赖） ---------- */
  function escapeHtml(text) {
    return String(text === null || text === undefined ? "" : text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(raw) {
    const url = String(raw || "").trim();
    if (/^https?:\/\//i.test(url) || url.startsWith("#") || url.startsWith("/")) return url;
    return "#";
  }

  function renderInline(raw) {
    let text = escapeHtml(raw);
    const codes = [];
    text = text.replace(/`([^`]+)`/g, (_, code) => {
      codes.push(code);
      return "\u0000C" + (codes.length - 1) + "\u0000";
    });
    text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
      const safe = safeUrl(url);
      if (safe === "#") return label; /* 相对路径 / 不安全协议：降级成纯文字，不弹新标签页 */
      const external = /^https?:\/\//i.test(safe);
      return '<a href="' + escapeHtml(safe) + '"' +
        (external ? ' target="_blank" rel="noopener noreferrer"' : "") + ">" + label + "</a>";
    });
    text = text.replace(/\u0000C(\d+)\u0000/g,
      (_, index) => "<code>" + (codes[Number(index)] || "") + "</code>");
    return text;
  }

  function renderMarkdown(markdown) {
    const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
    const html = [];
    const headings = [];
    let index = 0;
    let headingSeq = 0;

    const isBlank = (line) => !line.trim();
    const isFence = (line) => /^```/.test(line.trim());
    const isHeading = (line) => /^(#{1,6})\s+/.test(line);
    const isQuote = (line) => /^\s*>/.test(line);
    const isList = (line) => /^\s*([-*]|\d+\.)\s+/.test(line);
    const isRule = (line) => /^\s*([-*_])\s*(\1\s*){2,}$/.test(line);

    function isTableStart(at) {
      return /^\|/.test(lines[at].trim()) && at + 1 < lines.length &&
        /^\|?[\s:|-]*-{3,}[\s:|-]*\|?$/.test(lines[at + 1].trim());
    }

    function isBlockStart(line) {
      return isFence(line) || isHeading(line) || isQuote(line) ||
        isRule(line) || isList(line) || /^\|/.test(line.trim());
    }

    function splitRow(row) {
      let text = row.trim();
      if (text.startsWith("|")) text = text.slice(1);
      if (text.endsWith("|")) text = text.slice(0, -1);
      return text.split("|").map((cell) => cell.trim());
    }

    function renderTable(header, rows) {
      const head = "<thead><tr>" +
        header.map((cell) => "<th>" + renderInline(cell) + "</th>").join("") +
        "</tr></thead>";
      const body = rows.length
        ? "<tbody>" + rows.map((row) =>
          "<tr>" + header.map((_, cellIndex) =>
            "<td>" + renderInline(row[cellIndex] || "") + "</td>").join("") + "</tr>").join("") + "</tbody>"
        : "";
      return '<div class="md-table-wrap"><table>' + head + body + "</table></div>";
    }

    while (index < lines.length) {
      const line = lines[index];
      if (isBlank(line)) { index++; continue; }

      if (isFence(line)) {
        const code = [];
        index++;
        while (index < lines.length && !isFence(lines[index])) {
          code.push(lines[index]);
          index++;
        }
        index++;
        html.push('<pre class="md-code"><code>' + escapeHtml(code.join("\n")) + "</code></pre>");
        continue;
      }

      const heading = line.match(/^(#{1,6})\s+(.*)$/);
      if (heading) {
        const level = heading[1].length;
        const text = heading[2].trim();
        const id = "report-h-" + (++headingSeq);
        headings.push({ level, text: text.replace(/[*`]/g, ""), id });
        html.push("<h" + level + ' id="' + id + '">' + renderInline(text) + "</h" + level + ">");
        index++;
        continue;
      }

      if (isTableStart(index)) {
        const header = splitRow(lines[index]);
        const rows = [];
        index += 2;
        while (index < lines.length && /^\|/.test(lines[index].trim())) {
          rows.push(splitRow(lines[index]));
          index++;
        }
        html.push(renderTable(header, rows));
        continue;
      }

      if (isQuote(line)) {
        const quoted = [];
        while (index < lines.length && isQuote(lines[index])) {
          quoted.push(lines[index].replace(/^\s*>\s?/, ""));
          index++;
        }
        html.push('<blockquote class="md-quote">' +
          quoted.filter((text) => text.trim())
            .map((text) => "<p>" + renderInline(text) + "</p>").join("") +
          "</blockquote>");
        continue;
      }

      if (isRule(line)) { html.push("<hr>"); index++; continue; }

      if (isList(line)) {
        const ordered = /^\s*\d+\.\s+/.test(line);
        const items = [];
        while (index < lines.length && isList(lines[index])) {
          items.push(lines[index].replace(/^\s*([-*]|\d+\.)\s+/, ""));
          index++;
        }
        const tag = ordered ? "ol" : "ul";
        html.push("<" + tag + ">" +
          items.map((item) => "<li>" + renderInline(item) + "</li>").join("") +
          "</" + tag + ">");
        continue;
      }

      const paragraph = [line];
      index++;
      while (index < lines.length && !isBlank(lines[index]) && !isBlockStart(lines[index])) {
        paragraph.push(lines[index]);
        index++;
      }
      html.push("<p>" + renderInline(paragraph.join(" ")) + "</p>");
    }
    return { html: html.join("\n"), headings };
  }

  function renderToc(headings) {
    const nav = el("report-toc");
    nav.innerHTML = "";
    const items = (headings || []).filter((item) => item.level >= 2);
    if (items.length < 2) {
      nav.hidden = true;
      return;
    }
    const title = document.createElement("div");
    title.className = "report-toc-title";
    title.textContent = "目录";
    nav.appendChild(title);
    const list = document.createElement("ol");
    items.forEach((item) => {
      const li = document.createElement("li");
      li.className = "toc-level-" + item.level;
      // 用 button 而不是 <a href="#id">：hash 路由把非视图 hash 一律拉回 #project，
      // Ctrl/中键/新标签页打开目录条目会被带回项目视图（本次修复）。
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = item.text;
      btn.addEventListener("click", () => {
        const target = document.getElementById(item.id);
        if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
      });
      li.appendChild(btn);
      list.appendChild(li);
    });
    nav.appendChild(list);
    nav.hidden = false;
  }

  /* ---------- 报告元信息与摘要卡 ---------- */
  const REPORT_KINDS = [
    [/^stage1-/, "阶段一", "阶段一报告"],
    [/^stage2-/, "阶段二", "阶段二报告"],
    [/^paper-outline-/, "论文大纲", "论文大纲"],
    [/^paper-draft-/, "其他", "论文草稿"],
    [/^audit-failplan-/, "其他", "审计报告（FailPlan）"],
    [/^figure-contracts-/, "其他", "图表契约"],
    [/^paper-review-trajectory-/, "其他", "论文评审轨迹"],
  ];

  function reportMeta(name) {
    for (const [pattern, group, label] of REPORT_KINDS) {
      if (pattern.test(name)) return { group, label };
    }
    return { group: "其他", label: name.replace(/\.(md|json)$/i, "") };
  }

  function localTime(iso) {
    if (!iso) return "-";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso);
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function formatSize(bytes) {
    const value = Number(bytes) || 0;
    if (value < 1024) return value + " B";
    return (value / 1024).toFixed(1) + " KB";
  }

  function summaryCard(title, headline, metrics, caveats) {
    const card = document.createElement("section");
    card.className = "report-summary";
    const head = document.createElement("div");
    head.className = "report-summary-title";
    head.textContent = title;
    card.appendChild(head);
    const lead = document.createElement("p");
    lead.className = "report-summary-lead";
    lead.textContent = headline;
    card.appendChild(lead);
    if (metrics.length) {
      const grid = document.createElement("div");
      grid.className = "report-metrics";
      metrics.forEach(([label, value]) => {
        const item = document.createElement("span");
        item.className = "report-metric";
        const strong = document.createElement("b");
        strong.textContent = String(value);
        item.appendChild(strong);
        item.appendChild(document.createTextNode(label));
        grid.appendChild(item);
      });
      card.appendChild(grid);
    }
    if (caveats && caveats.length) {
      const details = document.createElement("details");
      details.className = "report-caveats";
      const summary = document.createElement("summary");
      summary.textContent = "限制与提醒（" + caveats.length + "）";
      details.appendChild(summary);
      const list = document.createElement("ul");
      caveats.forEach((text) => {
        const li = document.createElement("li");
        li.textContent = String(text);
        list.appendChild(li);
      });
      details.appendChild(list);
      card.appendChild(details);
    }
    return card;
  }

  function buildSummaryCard(name, data) {
    const riskCn = { high: "高", medium: "中", low: "低" };
    const experimentState = (data.experiment && data.experiment.result && data.experiment.result.state) ||
      (data.experimentState) || "";
    const verdict = (data.decision && data.decision.verdict) || "";
    if (/^stage1-/.test(name) || data.stage === "stage1") {
      const extraction = data.extraction || {};
      const gaps = (data.gaps || []).length;
      const rate = extraction.complianceRate;
      return summaryCard(
        "阶段一摘要",
        "检索到 " + (data.papers || []).length + " 篇论文，保留 " + (data.claims || 0) +
        " 条带引文主张，生成 " + gaps + " 个空白候选。",
        [
          ["论文", (data.papers || []).length],
          ["主张", data.claims || 0],
          ["证据片段", data.spans || 0],
          ["空白候选", gaps],
          ["抽取合规率", rate === null || rate === undefined ? "-" : Math.round(rate * 100) + "%"],
        ],
        data.caveats || []);
    }
    if (/^stage2-/.test(name) || data.stage === "stage2") {
      const overall = data.diff && data.diff.overallRisk;
      return summaryCard(
        "阶段二摘要",
        "整体撞题风险" + (riskCn[overall] || overall || "未知") +
        "；实验" + (enumText("experiment", "result.state", experimentState)) +
        "；决策为" + (enumText("decision", "verdict", verdict)) + "。",
        [
          ["最近邻", (data.neighbors || []).length],
          ["撞题风险", riskCn[overall] || overall || "-"],
          ["实验", enumText("experiment", "result.state", experimentState)],
          ["决策", enumText("decision", "verdict", verdict)],
          ["CCF", (data.ccf && data.ccf.rank) || "-"],
        ],
        data.caveats || []);
    }
    if (/^paper-outline-/.test(name) || data.schema === "research-paper-outline/v1") {
      const counts = data.counts || {};
      return summaryCard(
        "论文大纲摘要",
        "已从交接包重组大纲，共 " + (data.sections || []).length + " 个章节。",
        [
          ["章节", (data.sections || []).length],
          ["论文", counts.papers || 0],
          ["主张", counts.claims || 0],
          ["证据映射", counts.spans || 0],
        ],
        data.caveats || []);
    }
    return summaryCard("报告摘要", "该报告没有结构化摘要，正文如下。", [], data.caveats || []);
  }

  async function reportSummary(mdName) {
    const jsonName = mdName.replace(/\.md$/i, ".json");
    if (!state.reports.some((report) => report.name === jsonName)) return null;
    const payload = await api(
      "/api/projects/" + state.project.id + "/reports/" + encodeURIComponent(jsonName));
    let data;
    try {
      data = JSON.parse(payload.content);
    } catch (err) {
      return null;
    }
    return buildSummaryCard(mdName, data);
  }

  /* ---------- 通用工具 ---------- */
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
    /* #result 位于项目面板内：只在它不可见（非项目视图）时用 toast 兜底，避免同一句出现两次 */
    if (currentView !== "project") {
      toast(text, ok ? "ok" : "err");
    }
  }

  function parsePathTokens(path) {
    const keys = [];
    path.split(".").forEach((seg) => {
      const m = seg.match(/^([^\[\]]*)((?:\[\d+\])*)$/);
      if (!m) return;
      if (m[1]) keys.push(m[1]);
      (m[2].match(/\[\d+\]/g) || []).forEach((b) => keys.push(parseInt(b.slice(1, -1), 10)));
    });
    return keys;
  }

  function getByPath(obj, path) {
    let node = obj;
    for (const k of parsePathTokens(path)) {
      if (node === null || node === undefined) return undefined;
      node = node[k];
    }
    return node;
  }

  function setByPath(obj, path, value) {
    const keys = parsePathTokens(path);
    if (!keys.length) return;
    let node = obj;
    for (let i = 0; i < keys.length - 1; i++) {
      const k = keys[i];
      if (node[k] === null || node[k] === undefined || typeof node[k] !== "object") {
        node[k] = typeof keys[i + 1] === "number" ? [] : {};
      }
      node = node[k];
    }
    const last = keys[keys.length - 1];
    if (value === null || value === undefined) delete node[last];
    else node[last] = value;
  }

  /* 递归清掉 null / 空串 / 空数组 / 空对象，得到可直接提交的 payload */
  function prune(value) {
    if (Array.isArray(value)) {
      const out = value.map(prune).filter((v) => v !== undefined);
      return out.length ? out : undefined;
    }
    if (value && typeof value === "object") {
      const out = {};
      let any = false;
      Object.keys(value).forEach((k) => {
        const v = prune(value[k]);
        if (v !== undefined) { out[k] = v; any = true; }
      });
      return any ? out : undefined;
    }
    return (value === null || value === undefined || value === "") ? undefined : value;
  }

  /* ---------- 健康与项目 ---------- */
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
      health.status === "ok" ? "服务正常" : "服务异常",
      "契约 " + health.contractsLoaded + " 类",
      "领域 " + domainText(health.domainId),
      "目录 " + catalogText(health.catalogCompleteness),
      "项目 " + health.projects + " 个",
      health.dataDirWritable ? "数据目录可写" : "数据目录不可写",
    ].join(" · ");
    el("version").textContent = "v" + health.version;
  }

  function renderDomainHint() {
    if (!state.domain) return;
    const summary = state.domain.summary;
    el("domain-hint").textContent =
      "当前领域：" + summary.name + "；CCF 目录版本 " + summary.catalog.version +
      "（" + catalogText(summary.catalog.completeness) + "，" + summary.catalog.venueCount + " 个会议/期刊）；" +
      (summary.catalogReady ? "目录已全量。" : "目录为种子，筛选结论会标注“目录不完整”。");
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
      sub.textContent = domainText(project.domain) + " · 创建于 " + localTime(project.createdAt);
      item.appendChild(sub);
      item.title = "项目编号 " + project.id;
      if (state.project && state.project.id === project.id) item.classList.add("active");
      item.addEventListener("click", () => selectProject(project.id));
      list.appendChild(item);
    });
  }

  function renderStats(stats) {
    const node = el("stats");
    node.innerHTML = "";
    const rows = [["实体总数", stats.total], ["审计记录", stats.auditEntries]];
    Object.keys(stats.byType || {}).sort().forEach((type) => rows.push([typeName(type), stats.byType[type]]));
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
      button.textContent = typeName(row.type);
      button.title = row.type + " · " + (row.title || "");
      if (row.type === state.type) button.classList.add("active");
      button.addEventListener("click", async () => {
        state.type = row.type;
        state.editingId = null;
        state.formValues = null;
        hideEvidence();
        el("editor-title").textContent = typeName(row.type) + " · 编辑器";
        el("editor-status").textContent = "";
        renderTabs();
        try {
          await schemaFor(row.type);
        } catch (err) {
          showResult("契约加载失败：" + err.message, false);
        }
        renderForm();
        await loadEntities().catch((err) => showResult(err.message, false));
      });
      wrap.appendChild(button);
    });
  }

  function renderEntities() {
    const list = el("entity-list");
    const count = el("entity-count");
    list.innerHTML = "";
    const query = state.entityQuery.trim().toLowerCase();
    const rows = state.entities.filter((entity) => {
      if (state.entityStatus && entityStatusValue(entity) !== state.entityStatus) return false;
      if (!query) return true;
      const haystack = [entity.id, entityTitle(entity), entitySummary(entity)]
        .join(" ").toLowerCase();
      return haystack.includes(query);
    });
    if (count) {
      count.textContent = state.entities.length
        ? "显示 " + rows.length + " / " + state.entities.length + " 条"
        : "";
    }
    if (!rows.length) {
      const empty = document.createElement("li");
      empty.textContent = state.entities.length ? "没有匹配的实体" : "该类型暂无实体";
      empty.className = "meta";
      list.appendChild(empty);
      return;
    }
    rows.forEach((entity) => {
      const item = document.createElement("li");
      const head = document.createElement("strong");
      head.textContent = entityTitle(entity);
      item.appendChild(head);
      const meta = document.createElement("span");
      meta.className = "entity-meta";
      const badgeNode = entityBadge(entity);
      if (badgeNode) meta.appendChild(badgeNode);
      const summary = entitySummary(entity);
      if (summary) meta.appendChild(document.createTextNode(summary));
      item.appendChild(meta);
      const sub = document.createElement("span");
      sub.className = "sub";
      sub.textContent = "更新于 " + localTime(entity.updatedAt);
      item.appendChild(sub);
      item.title = "编号 " + entity.id;
      if (state.editingId === entity.id) item.classList.add("active");
      item.addEventListener("click", () => { openEntity(entity); });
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
    try {
      window.localStorage.setItem(PROJECT_KEY, project.id);
    } catch (err) {
      /* 存储被禁用时忽略 */
    }
    renderProjects();
    showPanelsForProject();
    el("project-title").textContent = project.name;
    el("project-meta").textContent =
      domainText(project.domain) + " · 创建于 " + localTime(project.createdAt);
    el("project-meta").title = "项目编号 " + project.id;
    await refreshAll();
    resetReportView();
    hideEvidence();
    clearResultCard("handoff-card");
    clearResultCard("outline-card");
    await Promise.all([loadFlow(), loadReports()]);
    await loadFacets().catch((err) => setFacetStatus(err.message, false));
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
    renderEntityStatusFilter();
    renderEntities();
  }

  const AUDIT_CN = {
    "project.create": "创建项目",
    "entity.create": "新建实体",
    "entity.update": "更新实体",
    "entity.delete": "删除实体",
    "confirmation.gap": "确认空白",
    "confirmation.decision": "确认决策",
    "handoff.export": "导出交接包",
    "outline.generate": "生成论文大纲",
  };

  function auditTone(action) {
    if (action.endsWith(".delete")) return "bad";
    if (action.startsWith("confirmation.")) return "warn";
    if (action === "entity.update") return "info";
    if (action === "project.create" || action === "entity.create") return "ok";
    return "info";
  }

  function auditSentence(row) {
    const detail = row.detail || {};
    switch (row.action) {
      case "project.create":
        return "创建项目「" + (detail.name || "-") + "」，领域 " + domainText(detail.domain);
      case "entity.create":
      case "entity.update":
      case "entity.delete": {
        const verb = { create: "新建", update: "更新", delete: "删除" }[row.action.split(".")[1]] || "操作";
        return verb + " " + typeName(detail.type) + " " + (detail.id || "");
      }
      case "confirmation.gap":
        return "空白 " + (detail.gapId || "-") + " → " +
          enumText("gap", "status", detail.status) + (detail.note ? "；备注：" + detail.note : "");
      case "confirmation.decision":
        return "决策 " + (detail.decisionId || "-") + " → " +
          enumText("decision", "verdict", detail.verdict) +
          (detail.experimentState ? "；实验 " + enumText("experiment", "result.state", detail.experimentState) : "") +
          (detail.note ? "；备注：" + detail.note : "");
      case "handoff.export":
        return "导出论文交接包（决策 " + (detail.decisionId || "-") + "）";
      case "outline.generate": {
        const counts = detail.counts || {};
        return "生成论文大纲（论文 " + (counts.papers || 0) + " / 主张 " +
          (counts.claims || 0) + " / 证据 " + (counts.spans || 0) + "）";
      }
      default:
        return row.action;
    }
  }

  function renderAudit(rows) {
    const list = el("audit-list");
    list.innerHTML = "";
    if (!rows.length) {
      const empty = document.createElement("li");
      empty.textContent = "暂无审计记录";
      empty.className = "meta";
      list.appendChild(empty);
      return;
    }
    rows.forEach((row) => {
      const item = document.createElement("li");
      const head = document.createElement("div");
      head.className = "audit-head";
      head.appendChild(badge(AUDIT_CN[row.action] || row.action, auditTone(row.action)));
      const time = document.createElement("span");
      time.className = "audit-time";
      time.textContent = localTime(row.at);
      head.appendChild(time);
      item.appendChild(head);
      const text = document.createElement("div");
      text.className = "audit-text";
      text.textContent = auditSentence(row);
      item.appendChild(text);
      const details = document.createElement("details");
      details.className = "audit-raw";
      const summary = document.createElement("summary");
      summary.textContent = "原始记录";
      details.appendChild(summary);
      const pre = document.createElement("pre");
      pre.textContent = JSON.stringify(row.detail, null, 2);
      details.appendChild(pre);
      item.appendChild(details);
      list.appendChild(item);
    });
  }

  async function loadAudit() {
    if (!state.project) return;
    const payload = await api("/api/projects/" + state.project.id + "/audit?limit=30");
    renderAudit(payload.audit || []);
  }

  /* ---------- 研究推进指引（六步流水线） ---------- */

  const PIPELINE_ORDER = [
    ["stage1", "阶段一 · 采集与空白"],
    ["confirm-gap", "确认空白 · 确认点 1"],
    ["stage2", "阶段二 · 候选验证"],
    ["experiment", "实验验证（可选）"],
    ["decision", "决策确认 · 确认点 2"],
    ["handoff", "论文交接与大纲"],
  ];

  function pipelineDone() {
    const flow = state.flow;
    return {
      "stage1": flow.gaps.length > 0,
      "confirm-gap": flow.gaps.some((g) => g.payload.status === "approved" || g.payload.status === "rejected"),
      "stage2": flow.candidates.length > 0,
      "experiment": flow.experiments.some((e) => {
        const st = (e.payload.result || {}).state;
        return st && st !== "not-run";
      }),
      "decision": flow.decisions.length > 0,
      "handoff": state.handoffExported === true || state.reports.some((r) => /^outline/.test(r.name)),
    };
  }

  function pipelineCurrentStep(done) {
    const skipped = {
      "confirm-gap": state.flow.candidates.length > 0,
      "experiment": state.flow.decisions.length > 0,
    };
    return PIPELINE_ORDER.map(([id]) => id).find((id) => !done[id] && !skipped[id]) || null;
  }

  function hintSegments(stepId) {
    const flow = state.flow;
    const pid = state.project ? state.project.id : "prj-xxxxxxxx";
    const approved = flow.gaps.find((g) => g.payload.status === "approved") || flow.gaps[0];
    const candidate = flow.candidates[0];
    switch (stepId) {
      case "stage1":
        return {
          title: "下一步：阶段一 · 证据采集与空白发现",
          desc: "在项目根目录运行下面命令（需要 .env 里的智谱凭据）。跑完后空白会出现在下方「空白 · 确认点 1」，报告在「阶段报告」里。",
          command: "python stage1.py --project " + pid + " --topic \"研究主题\" --max-papers 3",
        };
      case "confirm-gap":
        return {
          title: "下一步：确认空白（人工确认点 1）",
          desc: "在下方「空白 · 确认点 1」列点某条空白下的「确认空白」或「驳回」。只有确认过的空白才进入阶段二验证。",
        };
      case "stage2":
        return {
          title: "下一步：阶段二 · 候选可行性验证",
          desc: "确认空白后，在命令行运行下面命令。它会生成候选、最近邻查重、反证、provisional CCF 评估、最小实验计划与决策草案。",
          command: "python stage2.py --project " + pid + " --gap " +
            (approved ? approved.id : "gap-xxxxxxxx"),
        };
      case "experiment":
        return {
          title: "下一步（可选）：执行最小实验",
          desc: "实验默认「未运行」。要真跑，在命令行运行下面命令。不跑实验也可以直接做决策，但「未运行」时不能选「继续写作」。",
          command: "python stage2.py --project " + pid + " --candidate " +
            (candidate ? candidate.id : "cnd-xxxxxxxx") +
            " --authorize-experiment --experiment-script projects/" + pid + "/experiments/min.py",
        };
      case "decision":
        return {
          title: "下一步：决策确认（人工确认点 2）",
          desc: "在「决策 · 确认点 2」列点「继续写作 / 改题 / 补实验 / 停止」。实验为「未运行」时「继续写作」会被拒绝。",
        };
      case "handoff":
        return {
          title: "下一步：论文交接",
          desc: "点「确认继续并导出论文交接包」导出证据包，再点「生成论文大纲」；大纲会出现在「阶段报告」里。",
        };
      default:
        return {
          title: "六步已全部走完",
          desc: "交接包与论文大纲已生成；可回到任意步骤补充证据或验证新候选。",
        };
    }
  }

  function renderPipeline() {
    if (!state.project) return;
    const wrap = el("pipeline");
    const box = el("pipeline-hint");
    wrap.innerHTML = "";
    const done = pipelineDone();
    const currentId = pipelineCurrentStep(done);
    PIPELINE_ORDER.forEach(([id, label], index) => {
      const chip = document.createElement("span");
      chip.className = "pipe-step" + (done[id] ? " done" : "") + (id === currentId ? " current" : "");
      const num = document.createElement("span");
      num.className = "num";
      num.textContent = done[id] ? "✓" : String(index + 1);
      chip.appendChild(num);
      chip.appendChild(document.createTextNode(label));
      chip.title = done[id] ? "已完成" : (id === currentId ? "当前步骤" : "未开始");
      wrap.appendChild(chip);
    });
    box.innerHTML = "";
    const hint = hintSegments(currentId);
    const title = document.createElement("strong");
    title.textContent = hint.title;
    box.appendChild(title);
    const desc = document.createElement("p");
    desc.className = "pipeline-desc";
    desc.textContent = hint.desc || "";
    box.appendChild(desc);
    if (hint.command) {
      const command = document.createElement("div");
      command.className = "command-block";
      const code = document.createElement("code");
      code.textContent = hint.command;
      command.appendChild(code);
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "mini secondary";
      copy.textContent = "复制命令";
      copy.addEventListener("click", () => copyText(hint.command, copy));
      command.appendChild(copy);
      box.appendChild(command);
    }
    box.hidden = false;
  }

  /* ---------- 研究流程与人工确认 ---------- */

  function flowItem(title, badgeNode, summary, details) {
    const item = document.createElement("li");
    const strong = document.createElement("strong");
    strong.textContent = title;
    item.appendChild(strong);
    const meta = document.createElement("span");
    meta.className = "flow-meta";
    if (badgeNode) meta.appendChild(badgeNode);
    if (summary) meta.appendChild(document.createTextNode(summary));
    item.appendChild(meta);
    if (details && details.length) {
      const box = document.createElement("details");
      box.className = "flow-detail";
      const summaryNode = document.createElement("summary");
      summaryNode.textContent = "详情";
      box.appendChild(summaryNode);
      details.forEach(([label, value]) => {
        const row = document.createElement("div");
        row.className = "detail-row";
        const key = document.createElement("span");
        key.className = "detail-label";
        key.textContent = label;
        const text = document.createElement("span");
        text.className = "detail-value";
        text.textContent = value || "-";
        row.appendChild(key);
        row.appendChild(text);
        box.appendChild(row);
      });
      item.appendChild(box);
    }
    return item;
  }

  function flowClickGuard(event) {
    return Boolean(event.target.closest("button") || event.target.closest("summary"));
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
    renderPipeline();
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
        const item = flowItem(
          String(payload.statement || "未填写空白描述").slice(0, 80),
          statusBadge("gap.status", payload.status),
          " · " + enumText("gap", "regionType", payload.regionType) +
          " · 优先级 " + (payload.priority == null ? "-" : Number(payload.priority).toFixed(1)),
          [
            ["空白描述", payload.statement],
            ["空白编号", gap.id],
            ["更新时间", localTime(gap.updatedAt)],
          ]);
        const actions = document.createElement("div");
        actions.className = "mini-actions";
        actions.appendChild(miniButton("确认空白", () => confirmGap(gap.id, "approve")));
        actions.appendChild(miniButton("驳回", () => confirmGap(gap.id, "reject"), true));
        item.appendChild(actions);
        item.addEventListener("click", (event) => {
          if (flowClickGuard(event)) return;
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
        const item = flowItem(
          String(payload.problemStatement || "未填写问题陈述").slice(0, 80),
          statusBadge("candidate.status", payload.status),
          " · 贡献类型 " + enumText("candidate", "contributionType", payload.contributionType) +
          " · CCF 目标 " + enumText("candidate.ccfTarget", "minRank", (payload.ccfTarget || {}).minRank),
          [
            ["问题陈述", payload.problemStatement],
            ["可证伪假设", payload.falsifiableHypothesis],
            ["候选编号", candidate.id],
            ["来源空白", payload.gapId],
            ["更新时间", localTime(candidate.updatedAt)],
          ]);
        item.addEventListener("click", (event) => {
          if (flowClickGuard(event)) return;
          openEntityOfType(candidate).catch((err) => showResult(err.message, false));
        });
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
        const design = payload.design || {};
        experimentStates[experiment.id] = result.state;
        const item = flowItem(
          "最小实验" + (design.treatment ? "：" + String(design.treatment).slice(0, 60) : ""),
          statusBadge("experiment.result.state", result.state),
          " · 隔离：" + isolationText(sandbox.isolation) +
          " · 证据 " + ((result.evidence || []).length) + " 条",
          [
            ["基线", design.baseline],
            ["处理", design.treatment],
            ["指标", (design.metrics || []).join("、")],
            ["停止规则", design.stoppingRule],
            ["结果摘要", result.summary],
            ["日志哈希", result.logsSha256],
            ["实验编号", experiment.id],
            ["更新时间", localTime(experiment.updatedAt)],
          ]);
        item.addEventListener("click", (event) => {
          if (flowClickGuard(event)) return;
          openEntityOfType(experiment).catch((err) => showResult(err.message, false));
        });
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
        const expState = payload.experimentId
          ? enumText("experiment", "result.state", experimentStates[payload.experimentId])
          : "-";
        const item = flowItem(
          "决策 · " + enumText("decision", "verdict", payload.verdict),
          statusBadge("decision.verdict", payload.verdict),
          " · 实验状态 " + expState,
          [
            ["理由", payload.rationale],
            ["后续动作", (payload.nextActions || []).join("；")],
            ["决策编号", decision.id],
            ["实验编号", payload.experimentId],
            ["更新时间", localTime(decision.updatedAt)],
          ]);
        const actions = document.createElement("div");
        actions.className = "mini-actions";
        [["继续写作", "proceed"], ["改题", "revise"], ["补实验", "augment"], ["停止", "stop"]]
          .forEach(([label, verdict]) => {
            actions.appendChild(miniButton(label,
              () => confirmDecision(decision.id, verdict), verdict === "stop"));
          });
        item.appendChild(actions);
        item.addEventListener("click", (event) => {
          if (flowClickGuard(event)) return;
          openEntityOfType(decision).catch((err) => showResult(err.message, false));
        });
        list.appendChild(item);
      });
    }
  }

  /* ---------- G1 facet 重组 ---------- */

  function setFacetStatus(text, ok) {
    const node = el("facet-status");
    node.textContent = text || "";
    node.className = "meta" + (ok === false ? " warn" : "");
  }

  async function loadFacets() {
    if (!state.project) return;
    const payload = await api(
      "/api/projects/" + state.project.id + "/candidates/facets");
    state.facets = payload;
    state.facetSel = { purpose: new Set(), mechanism: new Set() };
    renderFacetPicker();
  }

  function renderFacetPicker() {
    const pool = el("facet-pool");
    pool.innerHTML = "";
    const gapSelect = el("facet-gap");
    const previous = gapSelect.value;
    gapSelect.innerHTML = "";
    (state.flow.gaps || []).forEach((gap) => {
      const option = document.createElement("option");
      option.value = gap.id;
      option.textContent = String(gap.payload.statement || gap.id).slice(0, 70) +
        " · " + (gap.payload.status || "");
      gapSelect.appendChild(option);
    });
    if (previous) gapSelect.value = previous;

    const data = state.facets || {};
    const rows = data.neighbors || [];
    if (!rows.length) {
      const empty = document.createElement("p");
      empty.className = "meta";
      empty.textContent = (data.caveats || []).join("；") || "没有可用的阶段二 facet 数据";
      pool.appendChild(empty);
      el("recombine-candidate").disabled = true;
      setFacetStatus("", true);
      return;
    }
    el("recombine-candidate").disabled = false;
    setFacetStatus("run " + (data.runId || "-") + " · 重排 " +
      (data.rerankStatus || "-"), true);
    if ((data.caveats || []).length) {
      const warn = document.createElement("p");
      warn.className = "meta warn";
      warn.textContent = data.caveats.join("；");
      pool.appendChild(warn);
    }
    const byId = {};
    rows.forEach((row) => { byId[row.neighborId] = row; });
    /* 直接使用阶段二已有的 taxonomy 分组，不重新分组 */
    const groups = (data.taxonomy || []).length
      ? data.taxonomy.map((group) => ({
          label: group.label || group.distance,
          ids: group.neighborIds || [],
        }))
      : [{ label: "全部", ids: rows.map((row) => row.neighborId) }];
    groups.forEach((group) => {
      const wrap = document.createElement("div");
      wrap.className = "facet-group";
      const title = document.createElement("h4");
      title.textContent = group.label;
      wrap.appendChild(title);
      group.ids.forEach((id) => {
        const row = byId[id];
        if (!row) return;
        const line = document.createElement("div");
        line.className = "facet-row";
        const main = document.createElement("span");
        main.className = "facet-title";
        main.textContent = String(row.title || id).slice(0, 90);
        main.title = row.title || id;
        line.appendChild(main);
        ["purpose", "mechanism"].forEach((facet) => {
          const label = document.createElement("label");
          label.className = "facet-check";
          const box = document.createElement("input");
          box.type = "checkbox";
          box.checked = state.facetSel[facet].has(id);
          box.addEventListener("change", () => {
            if (box.checked) state.facetSel[facet].add(id);
            else state.facetSel[facet].delete(id);
          });
          const score = Number((row.facetBreakdown || {})[facet] || 0).toFixed(2);
          label.append(box, document.createTextNode(
            (facet === "purpose" ? " 目的 " : " 机制 ") + score));
          line.appendChild(label);
        });
        wrap.appendChild(line);
      });
      pool.appendChild(wrap);
    });
  }

  async function recombineCandidate() {
    if (!state.project) return;
    const gapId = el("facet-gap").value;
    if (!gapId) {
      setFacetStatus("先选择一个空白", false);
      return;
    }
    el("recombine-candidate").disabled = true;
    const output = el("facet-result");
    try {
      const payload = await api(
        "/api/projects/" + state.project.id + "/candidates/recombine", {
          method: "POST",
          body: JSON.stringify({
            gapId: gapId,
            runId: (state.facets || {}).runId || undefined,
            purpose: Array.from(state.facetSel.purpose),
            mechanism: Array.from(state.facetSel.mechanism),
          }),
        });
      output.textContent = "已生成草案候选 " + payload.candidate.id +
        "（模式 " + payload.mode + "）\n" + (payload.caveats || []).join("\n");
      output.className = "result ok";
      await loadFlow();
    } catch (err) {
      output.textContent = "facet 重组失败：" + err.message;
      output.className = "result err";
    } finally {
      el("recombine-candidate").disabled = false;
    }
  }

  async function openEntityOfType(entity) {
    setView("project");
    if (state.type !== entity.type) {
      state.type = entity.type;
      renderTabs();
      await loadEntities();
    }
    await openEntity(entity);
  }

  async function confirmGap(gapId, decision) {
    const label = decision === "approve" ? "确认该空白进入验证" : "驳回该空白";
    const note = window.prompt(label + "（" + gapId + "），可填写理由（留空直接确认）");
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
    const note = window.prompt("确认“" + labels[verdict] + "”（" + decisionId + "）？可填写理由（留空直接确认）");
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

  function clearResultCard(id) {
    const node = el(id);
    if (!node) return;
    node.hidden = true;
    node.innerHTML = "";
  }

  function renderChecksCard(id, title, subtitle, metrics, caveats) {
    const node = el(id);
    node.innerHTML = "";
    node.hidden = false;
    const head = document.createElement("div");
    head.className = "result-card-head";
    const strong = document.createElement("strong");
    strong.textContent = title;
    head.appendChild(strong);
    const sub = document.createElement("span");
    sub.className = "meta";
    sub.textContent = subtitle || "";
    head.appendChild(sub);
    node.appendChild(head);
    const grid = document.createElement("div");
    grid.className = "result-metrics";
    metrics.forEach(([label, value]) => {
      const item = document.createElement("span");
      item.className = "report-metric";
      const strong = document.createElement("b");
      strong.textContent = String(value);
      item.appendChild(strong);
      item.appendChild(document.createTextNode(label));
      grid.appendChild(item);
    });
    node.appendChild(grid);
    if (caveats && caveats.length) {
      const details = document.createElement("details");
      details.className = "result-caveats";
      const summary = document.createElement("summary");
      summary.textContent = "限制与提醒（" + caveats.length + "）";
      details.appendChild(summary);
      const list = document.createElement("ul");
      caveats.forEach((text) => {
        const li = document.createElement("li");
        li.textContent = text;
        list.appendChild(li);
      });
      details.appendChild(list);
      node.appendChild(details);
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
    clearResultCard("handoff-card");
    try {
      const payload = await api("/api/projects/" + state.project.id + "/handoff", {
        method: "POST",
        body: JSON.stringify({ decisionId: target.id }),
      });
      el("handoff-status").textContent =
        "已导出 " + payload.path + " · sha256 " + payload.bundleSha256.slice(0, 12);
      const checks = payload.checks || {};
      renderChecksCard("handoff-card", "论文交接包已导出",
        "决策 " + payload.decisionId,
        [
          ["主张", checks.claims || 0],
          ["论文", checks.papers || 0],
          ["仅元数据论文", checks.metadataOnlyPapers || 0],
          ["实验状态", enumText("experiment", "result.state", checks.experimentState)],
          ["CCF", checks.ccfRank || "-"],
          ["主张均有证据", checks.allClaimsHaveSpans ? "是" : "否"],
        ],
        payload.caveats || []);
      state.handoffExported = true;
      renderPipeline();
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
    clearResultCard("outline-card");
    try {
      const payload = await api("/api/projects/" + state.project.id + "/outline", {
        method: "POST",
        body: JSON.stringify({ decisionId: target.id }),
      });
      el("outline-status").textContent =
        "已生成 " + payload.path + " · sha256 " + payload.outlineSha256.slice(0, 12);
      const counts = payload.counts || {};
      renderChecksCard("outline-card", "论文大纲已生成", "决策 " + payload.decisionId,
        [
          ["论文", counts.papers || 0],
          ["主张", counts.claims || 0],
          ["证据映射", counts.spans || 0],
        ],
        payload.caveats || []);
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
    renderPipeline();
  }

  function renderReports() {
    const list = el("report-list");
    list.innerHTML = "";
    const docs = state.reports.filter((report) => /\.md$/i.test(report.name));
    if (!docs.length) {
      const empty = document.createElement("li");
      empty.textContent = "暂无阶段报告";
      empty.className = "meta";
      list.appendChild(empty);
      return;
    }
    const groups = { "阶段一": [], "阶段二": [], "论文大纲": [], "其他": [] };
    docs.forEach((report) => groups[reportMeta(report.name).group].push(report));
    Object.keys(groups).forEach((group) => {
      if (!groups[group].length) return;
      const header = document.createElement("li");
      header.className = "report-group";
      header.textContent = group;
      list.appendChild(header);
      groups[group].forEach((report) => {
        const meta = reportMeta(report.name);
        const item = document.createElement("li");
        item.textContent = meta.label;
        const sub = document.createElement("span");
        sub.className = "sub";
        sub.textContent = localTime(report.modifiedAt) + " · " + formatSize(report.bytes);
        item.appendChild(sub);
        item.title = report.name;
        if (state.reportName === report.name) item.classList.add("active");
        item.addEventListener("click",
          () => openReport(report.name).catch((err) => showResult(err.message, false)));
        list.appendChild(item);
      });
    });
  }

  function resetReportView() {
    state.reportName = null;
    const view = el("report-view");
    view.innerHTML = '<p class="report-empty">选择左侧报告查看内容</p>';
    renderToc([]);
  }

  async function openReport(name) {
    setView("reports");
    const payload = await api("/api/projects/" + state.project.id + "/reports/" + encodeURIComponent(name));
    state.reportName = name;
    const view = el("report-view");
    view.innerHTML = "";
    if (/\.json$/i.test(name)) {
      const pre = document.createElement("pre");
      pre.className = "report-json";
      pre.textContent = payload.content;
      view.appendChild(pre);
      renderToc([]);
    } else {
      let card = null;
      try {
        card = await reportSummary(name);
      } catch (err) {
        card = null;
      }
      if (card) view.appendChild(card);
      const rendered = renderMarkdown(payload.content);
      const body = document.createElement("div");
      body.className = "report-body";
      body.innerHTML = rendered.html;
      view.appendChild(body);
      renderToc(rendered.headings);
    }
    renderReports();
  }

  /* ---------- 契约与表单 ---------- */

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

  function syncJsonMirror() {
    try {
      el("editor").value = JSON.stringify(prune(state.formValues) || {}, null, 2);
    } catch (err) { /* 忽略镜像失败 */ }
  }

  function renderProperties(container, type, schema, values, base, parents, keys) {
    const props = schema.properties || {};
    const names = Array.isArray(keys) ? keys : Object.keys(props);
    names.forEach((key) => {
      if (!props[key]) return;
      const required = (schema.required || []).includes(key);
      renderField(container, type, key, props[key],
        values ? values[key] : undefined,
        base ? base + "." + key : key, parents, required);
    });
  }

  function renderField(container, type, key, schema, value, basePath, parents, required) {
    if (schema.type === "object") {
      renderObjectField(container, type, key, schema, value, basePath, parents);
      return;
    }
    if (schema.type === "array" && schema.items && schema.items.type === "object") {
      renderCardArrayField(container, type, key, schema, value, basePath, parents);
      return;
    }

    const row = document.createElement("div");
    row.className = "form-row";
    row.setAttribute("data-row", basePath);

    const label = document.createElement("span");
    label.className = "form-label";
    label.appendChild(document.createTextNode(fieldLabel(type, key, parents)));
    if (required) {
      const star = document.createElement("b");
      star.className = "req";
      star.textContent = "*";
      label.appendChild(star);
    }
    row.appendChild(label);

    const hints = [];
    let control = null;

    if (schema.enum) {
      control = document.createElement("select");
      control.setAttribute("data-path", basePath);
      control.setAttribute("data-vtype", "enum");
      const blank = document.createElement("option");
      blank.value = "";
      blank.textContent = required ? "（请选择）" : "（未设置）";
      control.appendChild(blank);
      schema.enum.forEach((v) => {
        const opt = document.createElement("option");
        opt.value = String(v);
        const cn = enumText(type, parents.concat(key).join("."), v);
        opt.textContent = cn === v ? v : cn + "（" + v + "）";
        if (value === v) opt.selected = true;
        control.appendChild(opt);
      });
    } else if (schema.type === "boolean") {
      control = document.createElement("select");
      control.setAttribute("data-path", basePath);
      control.setAttribute("data-vtype", "bool");
      [[null, required ? "（请选择）" : "（未设置）"], [true, "是"], [false, "否"]].forEach(([v, text]) => {
        const opt = document.createElement("option");
        opt.value = v === null ? "" : String(v);
        opt.textContent = text;
        if (value === v) opt.selected = true;
        control.appendChild(opt);
      });
    } else if (schema.type === "integer" || schema.type === "number") {
      control = document.createElement("input");
      control.type = "number";
      if (schema.minimum !== undefined) control.min = schema.minimum;
      if (schema.maximum !== undefined) control.max = schema.maximum;
      control.step = schema.type === "integer" ? "1" : "0.1";
      control.value = value === null || value === undefined ? "" : String(value);
      control.setAttribute("data-path", basePath);
      control.setAttribute("data-vtype", "number");
      if (schema.minimum !== undefined && schema.maximum !== undefined) {
        hints.push("范围 " + schema.minimum + "–" + schema.maximum);
      }
    } else if (schema.type === "array") {
      control = document.createElement("textarea");
      control.rows = 3;
      control.value = Array.isArray(value) ? value.join("\n") : "";
      control.setAttribute("data-path", basePath);
      control.setAttribute("data-vtype", "lines");
      hints.push("每行一条" + (schema.minItems ? "（至少 " + schema.minItems + " 条）" : ""));
    } else {
      /* 字符串 */
      const isLong = LONG_FIELDS.has(key) || (schema.maxLength || 0) >= 1000;
      if (isLong) {
        control = document.createElement("textarea");
        control.rows = 4;
      } else {
        control = document.createElement("input");
        control.type = "text";
      }
      control.value = value === null || value === undefined ? "" : String(value);
      if (schema.maxLength) control.maxLength = schema.maxLength;
      control.spellcheck = false;
      control.setAttribute("data-path", basePath);
      control.setAttribute("data-vtype", "text");
      if (key === "id") {
        control.readOnly = Boolean(state.editingId);
        hints.push(state.editingId ? "系统编号，不可修改" : "留空由系统自动生成");
      }
      if (schema.format === "date-time") {
        hints.push("格式如 2026-12-04T10:00:00Z");
      } else if (schema.pattern && PATTERN_HINT[schema.pattern]) {
        hints.push(PATTERN_HINT[schema.pattern]);
      }
    }

    if (schema.format === "date-time") {
      const inline = document.createElement("div");
      inline.className = "form-inline";
      inline.appendChild(control);
      const nowButton = document.createElement("button");
      nowButton.type = "button";
      nowButton.className = "mini secondary";
      nowButton.textContent = "现在";
      nowButton.addEventListener("click", () => {
        const stamp = new Date().toISOString().replace(/\.\d+Z$/, "Z");
        control.value = stamp;
        setByPath(state.formValues, basePath, stamp);
        syncJsonMirror();
      });
      inline.appendChild(nowButton);
      row.appendChild(inline);
    } else {
      row.appendChild(control);
    }

    if (hints.length) {
      const hint = document.createElement("span");
      hint.className = "field-hint";
      hint.textContent = hints.join("；");
      row.appendChild(hint);
    }

    container.appendChild(row);
  }

  function renderObjectField(container, type, key, schema, value, basePath, parents) {
    const fieldset = document.createElement("fieldset");
    fieldset.className = "entity-sub";
    fieldset.setAttribute("data-sub", basePath);
    const legend = document.createElement("legend");
    legend.textContent = fieldLabel(type, key, parents);
    fieldset.appendChild(legend);
    const inner = document.createElement("div");
    inner.className = "stack-gap";
    fieldset.appendChild(inner);
    renderProperties(inner, type, schema, value || {}, basePath, parents.concat(key));
    container.appendChild(fieldset);
  }

  function renderCardArrayField(container, type, key, schema, value, basePath, parents) {
    const fieldset = document.createElement("fieldset");
    fieldset.className = "entity-sub";
    fieldset.setAttribute("data-sub", basePath);
    const legend = document.createElement("legend");
    legend.textContent = fieldLabel(type, key, parents) + "（" + (value || []).length + " 条）";
    fieldset.appendChild(legend);
    const inner = document.createElement("div");
    inner.className = "stack-gap";
    const cards = document.createElement("div");
    cards.className = "sub-cards";
    (value || []).forEach((item, index) => {
      cards.appendChild(renderCard(type, key, schema.items, item || {}, basePath, index, parents));
    });
    inner.appendChild(cards);
    const add = document.createElement("button");
    add.type = "button";
    add.className = "mini secondary";
    add.textContent = "+ 添加一条";
    add.addEventListener("click", () => {
      const list = getByPath(state.formValues, basePath);
      const arr = Array.isArray(list) ? list : [];
      arr.push({});
      setByPath(state.formValues, basePath, arr);
      renderForm();
    });
    inner.appendChild(add);
    fieldset.appendChild(inner);
    container.appendChild(fieldset);
  }

  function renderCard(type, key, itemSchema, item, basePath, index, parents) {
    const card = document.createElement("div");
    card.className = "sub-card";
    const head = document.createElement("div");
    head.className = "sub-card-head";
    const tag = document.createElement("span");
    tag.textContent = "记录 " + (index + 1);
    head.appendChild(tag);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "mini danger";
    remove.textContent = "移除";
    remove.addEventListener("click", () => {
      const list = getByPath(state.formValues, basePath) || [];
      list.splice(index, 1);
      setByPath(state.formValues, basePath, list.length ? list : null);
      renderForm();
    });
    head.appendChild(remove);
    card.appendChild(head);
    const inner = document.createElement("div");
    inner.className = "stack-gap";
    renderProperties(inner, type, itemSchema, item, basePath + "[" + index + "]", parents.concat(key));
    card.appendChild(inner);
    return card;
  }

  function renderForm() {
    const form = el("entity-form");
    form.innerHTML = "";
    const schema = state.schemas[state.type];
    if (!state.formValues || !schema) {
      const hint = document.createElement("div");
      hint.className = "form-empty";
      hint.textContent = schema
        ? "点击「新建实体」填写新记录，或从左侧列表选择一条已有记录。"
        : "契约加载中…";
      form.appendChild(hint);
      return;
    }
    const props = schema.properties || {};
    const required = new Set(schema.required || []);
    const core = (CORE_FIELDS[state.type] || Object.keys(props)).filter((key) => props[key]);
    required.forEach((key) => {
      if (props[key] && !core.includes(key)) core.push(key);
    });
    const extra = Object.keys(props).filter((key) => !core.includes(key));
    renderProperties(form, state.type, schema, state.formValues, "", [], core);
    if (extra.length) {
      const details = document.createElement("details");
      details.className = "advanced-fields";
      const summary = document.createElement("summary");
      const filled = extra.filter((key) => hasValue(state.formValues[key])).length;
      summary.textContent = "更多字段（可选 " + extra.length + " 项" +
        (filled ? "，已填写 " + filled + " 项" : "") + "）";
      details.appendChild(summary);
      const inner = document.createElement("div");
      inner.className = "stack-gap";
      renderProperties(inner, state.type, schema, state.formValues, "", [], extra);
      details.appendChild(inner);
      form.appendChild(details);
    }
    syncJsonMirror();
  }

  function onFormInput(event) {
    const target = event.target;
    const path = target.getAttribute && target.getAttribute("data-path");
    if (!path || !state.formValues) return;
    const vtype = target.getAttribute("data-vtype");
    let value;
    if (vtype === "lines") {
      const lines = target.value.split("\n").map((s) => s.trim()).filter(Boolean);
      value = lines.length ? lines : null;
    } else if (vtype === "number") {
      value = target.value === "" ? null : Number(target.value);
    } else if (vtype === "bool") {
      value = target.value === "" ? null : target.value === "true";
    } else if (vtype === "enum") {
      value = target.value === "" ? null : target.value;
    } else {
      value = target.value === "" ? null : target.value;
    }
    setByPath(state.formValues, path, value);
    syncJsonMirror();
  }

  function applyJson() {
    try {
      const parsed = JSON.parse(el("editor").value);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("顶层必须是一个 JSON 对象");
      }
      state.formValues = parsed;
      renderForm();
      showResult("已将 JSON 应用到表单", true);
    } catch (err) {
      showResult("JSON 解析失败：" + err.message, false);
    }
  }

  function clearFieldErrors() {
    document.querySelectorAll(".field-error").forEach((n) => n.classList.remove("field-error"));
    document.querySelectorAll(".field-msg").forEach((n) => n.remove());
  }

  function markError(path, message) {
    const form = el("entity-form");
    let target = null;
    try {
      target = form.querySelector('[data-path="' + path + '"]');
    } catch (err) { /* path 含特殊字符时忽略 */ }
    let row = null;
    if (target) row = target.closest(".form-row") || target.closest(".sub-card");
    if (!row) {
      try {
        row = form.querySelector('fieldset[data-sub="' + path + '"]');
      } catch (err) { /* 同上 */ }
    }
    if (!row) row = form;
    row.classList.add("field-error");
    const msg = document.createElement("span");
    msg.className = "field-msg";
    msg.textContent = message;
    row.appendChild(msg);
  }

  function collectRequiredErrors(type, schema, values, base, out) {
    (schema.required || []).forEach((key) => {
      const path = base ? base + "." + key : key;
      const v = values ? values[key] : undefined;
      if (v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length)) {
        out.push([path, "「" + fieldLabel(type, key, base ? base.split(".") : []) + "」为必填"]);
        return;
      }
      const prop = (schema.properties || {})[key] || {};
      if (prop.type === "object") {
        collectRequiredErrors(type, prop, v, path, out);
      }
    });
  }

  /* ---------- 证据链抽屉 ---------- */
  function hideEvidence() {
    const panel = el("evidence-panel");
    panel.hidden = true;
    panel.innerHTML = "";
  }

  function evidenceCard(title, badgeNode) {
    const card = document.createElement("section");
    card.className = "evidence-card";
    const head = document.createElement("div");
    head.className = "evidence-head";
    const strong = document.createElement("strong");
    strong.textContent = title;
    head.appendChild(strong);
    if (badgeNode) head.appendChild(badgeNode);
    card.appendChild(head);
    return card;
  }

  function evidenceRow(label, value) {
    const row = document.createElement("div");
    row.className = "evidence-row";
    const key = document.createElement("span");
    key.className = "evidence-label";
    key.textContent = label;
    row.appendChild(key);
    const box = document.createElement("div");
    box.className = "evidence-value";
    if (typeof Node !== "undefined" && value instanceof Node) box.appendChild(value);
    else box.textContent = value || "-";
    row.appendChild(box);
    return row;
  }

  async function renderEvidence(entity) {
    const panel = el("evidence-panel");
    if (!entity || !state.project ||
        (entity.type !== "claim" && entity.type !== "experiment")) {
      hideEvidence();
      return;
    }
    panel.hidden = false;
    panel.innerHTML = '<p class="evidence-loading">正在加载证据链…</p>';
    try {
      if (entity.type === "claim") await renderClaimEvidence(panel, entity);
      else await renderExperimentEvidence(panel, entity);
    } catch (err) {
      panel.innerHTML = "";
      const message = document.createElement("p");
      message.className = "evidence-error";
      message.textContent = "证据加载失败：" + err.message;
      panel.appendChild(message);
    }
  }

  async function renderClaimEvidence(panel, entity) {
    const data = await api("/api/projects/" + state.project.id + "/claims/" +
      encodeURIComponent(entity.id) + "/evidence");
    const claim = data.claim || {};
    const paper = data.paper;
    const source = data.source;
    const spans = data.spans || [];
    const caveats = data.caveats || [];
    panel.innerHTML = "";
    const statusNode = paper
      ? statusBadge("paper.fullTextStatus", paper.fullTextStatus)
      : badge("论文缺失", "bad");
    const card = evidenceCard("证据链 · 主张", statusNode);
    card.appendChild(evidenceRow("主张内容", claim.text));
    card.appendChild(evidenceRow("所属论文",
      paper ? (paper.title || "（无标题）")
        : "未关联到论文（编号 " + (claim.paperId || "缺失") + "）"));
    if (paper) {
      const full = String(paper.fullTextStatus || "");
      const explain = full === "parsed" ? "全文已解析，可回到页码核对引文。"
        : full === "metadata-only" ? "仅有元数据（摘要/题录），引用其结论前需补全文。"
          : "全文缺失，当前不能作为直接证据。";
      card.appendChild(evidenceRow("全文状态", explain));
    }
    if (source && source.url) {
      const link = document.createElement("a");
      link.href = safeUrl(source.url);
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = source.url;
      card.appendChild(evidenceRow("来源链接", link));
    }
    if (caveats.length) {
      const list = document.createElement("ul");
      list.className = "evidence-caveats";
      caveats.forEach((text) => {
        const li = document.createElement("li");
        li.textContent = text;
        list.appendChild(li);
      });
      card.appendChild(list);
    }
    const spanList = document.createElement("div");
    spanList.className = "evidence-spans";
    const heading = document.createElement("h4");
    heading.textContent = "证据片段（" + spans.length + " / " + (spans.length + (data.missingSpanIds || []).length) + "）";
    spanList.appendChild(heading);
    spans.forEach((span) => {
      const block = document.createElement("div");
      block.className = "evidence-span";
      const quote = document.createElement("blockquote");
      quote.textContent = span.quote || "（无引文）";
      block.appendChild(quote);
      const meta = document.createElement("div");
      meta.className = "evidence-meta";
      const verified = Boolean(span.verified);
      const verifyBadge = badge(verified ? "已核验" : "未核验", verified ? "ok" : "warn");
      verifyBadge.title = String(verified);
      meta.appendChild(verifyBadge);
      const locator = span.locator || {};
      const bits = [];
      if (locator.page) bits.push("第 " + locator.page + " 页");
      if (locator.section) bits.push(locator.section);
      bits.push("编号 " + span.id);
      const hash = String(span.sourceSha256 || "");
      if (hash) bits.push("哈希 " + hash.slice(0, 12) + "…");
      meta.appendChild(document.createTextNode(" " + bits.join(" · ")));
      meta.title = "完整哈希 " + (hash || "-");
      block.appendChild(meta);
      spanList.appendChild(block);
    });
    (data.missingSpanIds || []).forEach((spanId) => {
      const block = document.createElement("div");
      block.className = "evidence-span missing";
      block.textContent = "缺失：证据片段 " + spanId + " 不存在。";
      spanList.appendChild(block);
    });
    if (!spans.length && !(data.missingSpanIds || []).length) {
      const empty = document.createElement("p");
      empty.className = "evidence-empty";
      empty.textContent = "该主张尚未绑定证据片段。";
      spanList.appendChild(empty);
    }
    card.appendChild(spanList);
    panel.appendChild(card);
  }

  async function renderExperimentEvidence(panel, entity) {
    const data = await api("/api/projects/" + state.project.id + "/experiments/" +
      encodeURIComponent(entity.id) + "/provenance");
    const design = data.design || {};
    const sandbox = data.sandbox || {};
    const result = data.result || {};
    const resultState = result.state;
    const caveats = data.caveats || [];
    panel.innerHTML = "";
    const card = evidenceCard("证据链 · 实验", statusBadge("experiment.result.state", resultState));
    card.appendChild(evidenceRow("基线", design.baseline));
    card.appendChild(evidenceRow("处理", design.treatment));
    card.appendChild(evidenceRow("指标", (design.metrics || []).join("、") || "未填写"));
    card.appendChild(evidenceRow("停止规则", design.stoppingRule));
    card.appendChild(evidenceRow("隔离方式", isolationText(sandbox.isolation)));
    card.appendChild(evidenceRow("授权", sandbox.authorizedBy && sandbox.authorizedBy !== "none"
      ? sandbox.authorizedBy + " @ " + localTime(sandbox.authorizedAt)
      : "未授权"));
    card.appendChild(evidenceRow("结果状态", enumText("experiment", "result.state", resultState)));
    card.appendChild(evidenceRow("结果摘要", result.summary));
    if (caveats.length) {
      const list = document.createElement("ul");
      list.className = "evidence-caveats";
      caveats.forEach((text) => {
        const li = document.createElement("li");
        li.textContent = text;
        list.appendChild(li);
      });
      card.appendChild(list);
    }
    const evidence = data.evidence || [];
    const files = document.createElement("div");
    if (!evidence.length) {
      files.className = "evidence-empty";
      files.textContent = "暂无证据文件。";
    } else {
      const list = document.createElement("ul");
      list.className = "evidence-files";
      evidence.forEach((path) => {
        const li = document.createElement("li");
        li.textContent = path;
        list.appendChild(li);
      });
      files.appendChild(list);
    }
    card.appendChild(evidenceRow("证据文件（" + evidence.length + "）", files));
    card.appendChild(evidenceRow("日志哈希", result.logsSha256 || "无"));
    panel.appendChild(card);
  }

  /* ---------- 实体编辑动作 ---------- */

  function openEntity(entity) {
    state.editingId = entity.id;
    state.formValues = JSON.parse(JSON.stringify(entity.payload));
    el("editor-title").textContent = "编辑 · " + typeName(entity.type) + " · " + entity.id;
    el("editor-status").textContent = "sha256 " + entity.sha256.slice(0, 12);
    schemaFor(entity.type).then(() => {
      renderForm();
      showResult("已载入 " + entity.id, true);
    }).catch((err) => showResult("契约加载失败：" + err.message, false));
    renderEntities();
    renderEvidence(entity).catch((err) => showResult("证据链加载失败：" + err.message, false));
  }

  async function saveEntity() {
    if (!state.project) {
      showResult("请先选择或创建项目", false);
      return;
    }
    if (!state.formValues) {
      showResult("请先新建或选择一个实体", false);
      return;
    }
    clearFieldErrors();
    let schema;
    try {
      schema = await schemaFor(state.type);
    } catch (err) {
      showResult("契约加载失败：" + err.message, false);
      return;
    }
    const errors = [];
    collectRequiredErrors(state.type, schema, state.formValues, "", errors);
    if (errors.length) {
      errors.forEach(([p, m]) => markError(p, m));
      showResult("还有 " + errors.length + " 项必填未填写（已在表中标红）", false);
      return;
    }
    const payload = prune(state.formValues);
    if (!payload || typeof payload !== "object") {
      showResult("表单为空，无法保存", false);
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
      state.formValues = JSON.parse(JSON.stringify(saved.payload));
      el("editor-title").textContent = "编辑 · " + typeName(state.type) + " · " + saved.id;
      el("editor-status").textContent = "sha256 " + saved.sha256.slice(0, 12);
      renderForm();
      showResult("已保存 " + saved.id, true);
      await refreshAll();
      await loadFlow();
      await loadAudit();
    } catch (err) {
      const details = err.payload && err.payload.error && err.payload.error.details;
      const code = err.payload && err.payload.error && err.payload.error.code;
      if (details && details.length) {
        details.forEach((d) => markError(d.path, (d.rule || "") + "：" + (d.detail || "")));
        showResult("保存失败：" +
          details.map((d) => d.path + " " + d.rule + ": " + d.detail).join("；"), false);
      } else {
        showResult("保存失败 [" + (code || err.status) + "] " + err.message, false);
      }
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
      state.formValues = null;
      hideEvidence();
      el("editor-title").textContent = "实体编辑器";
      el("editor-status").textContent = "";
      renderForm();
      await refreshAll();
      await loadFlow();
      await loadAudit();
    } catch (err) {
      showResult("删除失败：" + err.message, false);
    }
  }

  /* ---------- 视图切换（P2） ---------- */
  const VIEWS = ["project", "flow", "reports", "audit"];
  const VIEW_PANEL = {
    project: "project-panel",
    flow: "flow-panel",
    reports: "reports-panel",
    audit: "audit-panel",
  };
  let currentView = "project";

  function setView(view, opts) {
    const pushHash = !opts || opts.pushHash !== false;
    const target = VIEWS.includes(view) ? view : "project";
    currentView = target;
    const hasProject = Boolean(state.project);
    VIEWS.forEach((name) => {
      const panel = el(VIEW_PANEL[name]);
      if (panel) panel.hidden = !(hasProject && name === target);
    });
    const empty = el("empty-panel");
    if (empty) empty.hidden = hasProject;
    document.querySelectorAll(".view-nav-item").forEach((btn) => {
      const active = btn.dataset.view === target;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-current", active ? "page" : "false");
    });
    const listPanel = el("report-list-panel");
    if (listPanel) listPanel.hidden = !hasProject;
    const bar = el("command-bar");
    if (bar) bar.hidden = !hasProject;
    if (pushHash && window.location.hash !== "#" + target) {
      window.location.hash = target;
    }
  }

  function applyViewFromHash(initial) {
    const raw = (window.location.hash || "").replace(/^#/, "");
    if (!VIEWS.includes(raw)) {
      /* 报告内锚点 / 相对链接：不改视图、不改写 URL（只有启动时才把未知 hash 归一到项目视图） */
      if (initial !== true) return;
      setView("project", { pushHash: false });
      try {
        window.history.replaceState(null, "", "#project");
      } catch (err) {
        /* file:// 等场景下 replaceState 可能抛错，不能因此中断启动 */
      }
      return;
    }
    setView(raw, { pushHash: false });
  }

  function showPanelsForProject() {
    setView(currentView, { pushHash: false });
  }

  /* ---------- 主题（P2） ---------- */
  const THEME_KEY = "rw-theme";
  const PROJECT_KEY = "rw-project";

  function setTheme(mode) {
    const light = mode === "light";
    document.body.classList.toggle("light", light);
    try {
      window.localStorage.setItem(THEME_KEY, light ? "light" : "dark");
    } catch (err) {
      /* 存储被禁用时忽略 */
    }
    const btn = el("theme-toggle");
    const label = btn ? btn.querySelector(".btn-label") : null;
    if (label) label.textContent = light ? "深色" : "浅色";
  }

  function applyTheme() {
    let mode = "dark";
    try {
      mode = window.localStorage.getItem(THEME_KEY) || "dark";
    } catch (err) {
      mode = "dark";
    }
    setTheme(mode === "light" ? "light" : "dark");
  }

  /* ---------- 左栏折叠与移动端抽屉（P2） ---------- */
  const RAIL_KEY = "rw-rail";

  function sidebarCollapsed() {
    const box = el("sidebar");
    if (!box) return false;
    if (window.innerWidth <= 768) return !box.classList.contains("sheet-open");
    return box.classList.contains("rail");
  }

  function setRail(collapsed) {
    const box = el("sidebar");
    if (!box) return;
    if (window.innerWidth <= 768) {
      box.classList.remove("rail");
      box.classList.toggle("sheet-open", !collapsed);
    } else {
      box.classList.remove("sheet-open");
      box.classList.toggle("rail", Boolean(collapsed));
    }
    if (window.innerWidth > 768) {
      try {
        window.localStorage.setItem(RAIL_KEY, collapsed ? "1" : "0");
      } catch (err) {
        /* 存储被禁用时忽略 */
      }
    }
    const btn = el("rail-toggle");
    if (btn) btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
  }

  function applyRail() {
    let saved = "0";
    try {
      saved = window.localStorage.getItem(RAIL_KEY) || "0";
    } catch (err) {
      saved = "0";
    }
    setRail(window.innerWidth <= 768 ? true : saved === "1");
  }

  /* ---------- 断点变化（本次修复） ----------
     原来 applyRail() 只在 boot() 跑一次，跨断点后 rail / sheet-open / localStorage
     三者可能不一致；这里只在跨 768 / 1024 时重新对齐，连续拖动不打断当前状态。 */
  let lastNarrow = null;
  let lastOverlay = null;

  function syncBreakpoints(force) {
    const narrow = window.innerWidth <= 768;
    const overlay = window.innerWidth <= INSPECTOR_OVERLAY_MAX;
    if (force || lastNarrow === null || narrow !== lastNarrow) {
      lastNarrow = narrow;
      applyRail();
    }
    if (force || lastOverlay === null || overlay !== lastOverlay) {
      lastOverlay = overlay;
      reopenInspector();
    }
  }

  /* ---------- 内联 SVG 图标（P4） ---------- */
  const ICON_PATHS = {
    project: '<path d="M2 4.5h4l1.2 1.5H14v7H2z"/>',
    flow: '<path d="M2 4h9M9 2l2 2-2 2M14 12H5M7 10l-2 2 2 2"/>',
    reports: '<path d="M4 2h6l3 3v9H4z"/><path d="M10 2v3h3"/>',
    audit: '<path d="M3 4h10M3 8h10M3 12h6"/>',
    search: '<circle cx="7" cy="7" r="4"/><path d="M10.5 10.5L14 14"/>',
    theme: '<circle cx="8" cy="8" r="3.5"/><path d="M8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2"/>',
    rail: '<path d="M2 3h12v10H2z"/><path d="M6 3v10"/>',
  };

  function icon(name) {
    if (!ICON_PATHS[name]) return document.createDocumentFragment();
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.4");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    svg.innerHTML = ICON_PATHS[name] || "";
    return svg;
  }

  function hydrateIcons(root) {
    (root || document).querySelectorAll("[data-icon]").forEach((node) => {
      if (node.dataset.iconReady === "1") return;
      node.insertBefore(icon(node.dataset.icon), node.firstChild);
      node.dataset.iconReady = "1";
    });
  }

  /* ---------- toast（P4） ---------- */
  function toast(message, kind) {
    const host = el("toast-host");
    if (!host) return;
    while (host.children.length >= 4) host.removeChild(host.firstChild);
    const node = document.createElement("div");
    node.className = "toast " + (kind || "info");
    node.setAttribute("role", kind === "err" ? "alert" : "status");
    node.textContent = String(message == null ? "" : message);
    host.appendChild(node);
    window.setTimeout(() => node.classList.add("out"), 3600);
    window.setTimeout(() => {
      if (node.parentNode) node.parentNode.removeChild(node);
    }, 4200);
  }

  /* ---------- ⌘K 命令面板（P4） ---------- */
  function paletteEntries() {
    const rows = [];
    state.projects.forEach((project) => {
      rows.push({ label: "项目 · " + project.name, run: () => selectProject(project.id) });
    });
    state.entities.forEach((entity) => {
      const payload = entity.payload || entity;
      const text = payload.title || payload.text || payload.statement ||
        payload.problemStatement || payload.quote || entity.id;
      rows.push({
        label: "实体 · " + String(text).slice(0, 60),
        run: () => openEntityOfType(entity),
      });
    });
    state.reports.filter((report) => /\.md$/i.test(report.name)).forEach((report) => {
      rows.push({ label: "报告 · " + report.name, run: () => openReport(report.name) });
    });
    return rows;
  }

  function renderPalette(query) {
    const list = el("palette-list");
    if (!list) return;
    list.textContent = "";
    const needle = String(query || "").trim().toLowerCase();
    paletteEntries()
      .filter((row) => !needle || row.label.toLowerCase().includes(needle))
      .slice(0, 40)
      .forEach((row) => {
        const item = document.createElement("li");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "palette-item";
        btn.textContent = row.label;
        btn.addEventListener("click", () => {
          closePalette();
          Promise.resolve(row.run()).catch((err) => showResult(err.message, false));
        });
        item.appendChild(btn);
        list.appendChild(item);
      });
  }

  let paletteOpener = null;

  function openPalette() {
    const box = el("palette");
    if (!box) return;
    paletteOpener = document.activeElement;
    renderPalette("");
    box.hidden = false;
    const input = el("palette-input");
    if (input) {
      input.value = "";
      input.focus();
    }
  }

  function closePalette() {
    const box = el("palette");
    if (box) box.hidden = true;
    if (paletteOpener && typeof paletteOpener.focus === "function") {
      paletteOpener.focus();
    }
    paletteOpener = null;
  }

  /* ---------- 底部命令条（P4） ---------- */
  function runCommand(action) {
    if (!state.project) {
      toast("请先选择或创建项目", "err");
      return;
    }
    if (action === "handoff") {
      const handoff = el("export-handoff");
      if (handoff) handoff.click();
      return;
    }
    if (action === "outline") {
      const outline = el("generate-outline");
      if (outline) outline.click();
      return;
    }
    if (action === "gap") {
      const gap = (state.flow.gaps || []).find((row) => {
        const status = (row.payload || {}).status;
        return status !== "approved" && status !== "rejected";
      });
      if (!gap) {
        toast("没有待确认的空白", "err");
        return;
      }
      setView("flow");
      confirmGap(gap.id, "approve").catch((err) => showResult(err.message, false));
      return;
    }
    if (action === "decision") {
      // 契约里 decision.verdict 是必填 enum，没有 status/confirmed 之类的「待确认」字段；
      // 唯一真实的人工确认证据是 approvals 里 by=user:workbench 的记录
      // （后端 POST /confirmations/decision 写入）。判据与取值都按真实数据，不硬编码 verdict。
      const decisions = state.flow.decisions || [];
      const pending = decisions.find((row) => {
        const payload = row.payload || {};
        const approvals = Array.isArray(payload.approvals) ? payload.approvals : [];
        return !approvals.some((item) => item && item.by === "user:workbench");
      });
      if (!pending) {
        toast(decisions.length
          ? "没有待确认的决策：现有 " + decisions.length +
            " 条均已有工作台确认记录（approvals.by=user:workbench）"
          : "没有决策记录，先运行阶段二", "err");
        return;
      }
      const verdict = (pending.payload || {}).verdict;
      if (!verdict) {
        toast("当前契约无待确认态：decision.verdict 为必填，请到「流程 · 决策」列确认", "err");
        return;
      }
      setView("flow");
      confirmDecision(pending.id, verdict).catch((err) => showResult(err.message, false));
    }
  }

  /* ---------- 快捷键（P4） ---------- */
  function bindKeys() {
    document.addEventListener("keydown", (event) => {
      const key = String(event.key || "").toLowerCase();
      const meta = event.metaKey || event.ctrlKey;
      if (meta && key === "k") {
        event.preventDefault();
        openPalette();
        return;
      }
      if (meta && key === "b") {
        event.preventDefault();
        setRail(!sidebarCollapsed());
        return;
      }
      if (key === "escape") {
        closePalette();
        dismissInspector();
      }
    });
  }

  /* ---------- 检查器浮层同步（P2） ----------
     ≤1024px 时检查器是浮层。Esc 关闭后不能被 MutationObserver 立刻重算弹回，
     所以用 inspectorDismissed 记住「用户已手动关闭」：
     只有内容真的换了（新选中）或显式重开时才清除该标志。 */
  const INSPECTOR_OVERLAY_MAX = 1024;
  let inspectorDismissed = false;

  function inspectorOverlayActive() {
    return window.innerWidth <= INSPECTOR_OVERLAY_MAX;
  }

  function inspectorHasContent() {
    const box = el("inspector");
    if (!box) return false;
    return [...box.children].some((node) => node.tagName !== "H2" && !node.hidden);
  }

  function applyInspectorOpen() {
    const box = el("inspector");
    if (!box) return;
    box.classList.toggle("open", inspectorHasContent() && !inspectorDismissed);
  }

  function dismissInspector() {
    if (!inspectorOverlayActive()) return;
    inspectorDismissed = true;
    applyInspectorOpen();
  }

  function reopenInspector() {
    inspectorDismissed = false;
    applyInspectorOpen();
  }

  function watchInspector() {
    const box = el("inspector");
    if (!box || !window.MutationObserver) return;
    new window.MutationObserver((records) => {
      // 只有内容/可见性变化才算「新选中」；我们自己改的 box.class 不算
      const contentChanged = records.some((record) =>
        !(record.type === "attributes" && record.target === box && record.attributeName === "class"));
      if (contentChanged) inspectorDismissed = false;
      applyInspectorOpen();
    }).observe(box, {
      attributes: true,
      childList: true,
      subtree: true,
    });
    applyInspectorOpen();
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
        toast("创建失败：" + err.message, "err");
        showResult("创建失败：" + err.message, false);
      }
    });
    el("entity-form").addEventListener("submit", (event) => event.preventDefault());
    el("entity-form").addEventListener("input", onFormInput);
    el("entity-form").addEventListener("change", onFormInput);
    el("new-entity").addEventListener("click", async () => {
      if (!state.project) {
        showResult("请先选择或创建项目", false);
        return;
      }
      state.editingId = null;
      state.formValues = {};
      hideEvidence();
      el("editor-title").textContent = "新建 · " + typeName(state.type);
      el("editor-status").textContent = "";
      try {
        await schemaFor(state.type);
      } catch (err) {
        showResult("契约加载失败：" + err.message, false);
        return;
      }
      renderForm();
      renderEntities();
      showResult("填写表单后点击「校验并保存」；编号留空将自动生成", true);
    });
    el("template-entity").addEventListener("click", async () => {
      if (!state.project) {
        showResult("请先选择或创建项目", false);
        return;
      }
      try {
        const schema = await schemaFor(state.type);
        state.formValues = sampleFromSchema(schema);
        state.editingId = null;
        el("editor-title").textContent = "新建 · " + typeName(state.type) + "（必填模板）";
        el("editor-status").textContent = "模板仅含必填字段";
        renderForm();
        renderEntities();
        showResult("已插入必填模板；请补全内容后保存", true);
      } catch (err) {
        showResult("模板生成失败：" + err.message, false);
      }
    });
    el("apply-json").addEventListener("click", applyJson);
    el("entity-search").addEventListener("input", (event) => {
      state.entityQuery = event.target.value || "";
      renderEntities();
    });
    el("entity-status-filter").addEventListener("change", (event) => {
      state.entityStatus = event.target.value || "";
      renderEntities();
    });
    el("refresh-entities").addEventListener("click", () => loadEntities().catch((err) => showResult(err.message, false)));
    el("save-entity").addEventListener("click", saveEntity);
    el("delete-entity").addEventListener("click", deleteEntity);
    el("refresh-audit").addEventListener("click", () => loadAudit().catch(() => {}));
    el("refresh-flow").addEventListener("click",
      () => loadFlow().catch((err) => showResult(err.message, false)));
    el("refresh-reports").addEventListener("click",
      () => loadReports().catch((err) => showResult(err.message, false)));
    el("refresh-facets").addEventListener("click",
      () => loadFacets().catch((err) => setFacetStatus(err.message, false)));
    el("recombine-candidate").addEventListener("click", recombineCandidate);
    el("export-handoff").addEventListener("click", exportHandoff);
    el("generate-outline").addEventListener("click", generateOutline);
    document.querySelectorAll(".view-nav-item").forEach((btn) => {
      btn.addEventListener("click", () => setView(btn.dataset.view));
    });
    el("rail-toggle").addEventListener("click", () => setRail(!sidebarCollapsed()));
    el("theme-toggle").addEventListener("click", () => {
      setTheme(document.body.classList.contains("light") ? "dark" : "light");
    });
    el("open-palette").addEventListener("click", openPalette);
    const paletteInput = el("palette-input");
    if (paletteInput) {
      paletteInput.addEventListener("input", (event) => renderPalette(event.target.value));
    }
    const paletteBox = el("palette");
    if (paletteBox) {
      paletteBox.addEventListener("click", (event) => {
        if (event.target === paletteBox) closePalette();
      });
    }
    document.querySelectorAll("#command-bar [data-command]").forEach((btn) => {
      btn.addEventListener("click", () => runCommand(btn.dataset.command));
    });
    window.addEventListener("hashchange", applyViewFromHash);
    window.addEventListener("resize", () => syncBreakpoints(false));
    bindKeys();
  }

  async function boot() {
    applyTheme();
    syncBreakpoints(true);
    hydrateIcons();
    bind();
    watchInspector();
    try {
      applyViewFromHash(true);
    } catch (err) {
      /* file:// 等场景下 replaceState 可能抛错，不能因此中断启动 */
    }
    try {
      state.health = await api("/api/health");
      renderHealth();
      const contracts = await api("/api/contracts");
      state.contracts = contracts.types || [];
      state.domain = await api("/api/domain");
      renderDomainHint();
      renderTabs();
      await schemaFor(state.type);
      renderForm();
      await loadProjects();
      let savedProject = null;
      try {
        savedProject = window.localStorage.getItem(PROJECT_KEY);
      } catch (err) {
        savedProject = null;
      }
      if (savedProject && state.projects.some((row) => row.id === savedProject)) {
        await selectProject(savedProject).catch(() => {});
      }
    } catch (err) {
      el("health").textContent = "启动失败：" + err.message;
      el("health").className = "health fail";
    }
  }

  boot();
})();
