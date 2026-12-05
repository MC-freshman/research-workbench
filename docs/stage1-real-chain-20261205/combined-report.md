# 阶段一报告：prompt injection defenses for LLM agents

> 项目：FailPlan 门控静默坍缩可行性验证（真实证据复核）（prj-b99cd428）
> 数据源：arXiv（预印本）；CCF 目录：ccf-7th-2026（2026-03-31，seed）
> 本报告不满足 CCF-A 输入门槛：arXiv 为预印本，未同行评审，也未做跨库复核。

## 检索边界

- 检索式：`(all:prompt AND all:injection AND all:defenses AND all:LLM AND all:agents) AND (cat:cs.CR OR cat:cs.AI OR cat:cs.LG OR cat:cs.SE OR cat:cs.CL)`
- 命中总数：272；本轮选取：1
- 未访问来源：openalex、semantic-scholar、crossref、dblp、openreview、nvd、osv、github-advisories、local-pdf、production-logs

## 论文

| 契约 id | 标题 | 年份 | 全文状态 |
| --- | --- | --- | --- |
| pap-f50e2f8a | AgentDojo: A Dynamic Environment to Evaluate Prompt Injection Attacks and Defenses for LLM Agents | 2024 | parsed |

## 抽取质量

- 抽取返回 5 条，保留 5 条；引文回核失败 0 条，结构无效或被去重 0 条。
- 合规率 100%（保留 / 返回）；计数校验 5 = 5 + 0 + 0。
- 合规率只表示“模型主张能通过引文逐字回核”的比例，不代表事实正确率。

## 共享局限（规则聚合）

> 同一局限被至少 3 篇论文提出时视为领域级问题；按文本相似度聚类，可复算。

本轮没有达到 3 次共享的局限。


## 覆盖矩阵（术语提及级）

| 术语 | 状态 | 论文数 | 主张数 |
| --- | --- | --- | --- |
| LLM agent | partially-covered | 1 | 0 |
| prompt injection | partially-covered | 1 | 2 |

## C1 空白证据（检索协议 / 筛查 / 覆盖矩阵 / G0–G5）

- 检索协议：`sp-20261205031027`（sha256 32ec72ce40bfec8d…）
- 筛查日志：identified 104 / deduped 44 / screened 44 / eligible 1 / included 1
- 口径：同一检索式按 4 个评价维度归档，实际检索只执行一次；未做逐条人工纳排，eligible 只计已纳入覆盖矩阵的工作。

| 来源 | 状态 | 返回 | 说明 |
| --- | --- | --- | --- |
| openalex | ok | 40 |  |
| semantic-scholar | unavailable | 0 | S2Error('HTTP 429 {"message": "Too Many Requests. Please wait and try again or apply for a key for h |
| arxiv | ok | 40 |  |
| crossref | skipped | 0 | no-adapter |
| dblp | skipped | 0 | no-adapter |
| openreview | skipped | 0 | no-adapter |
| nvd | ok | 0 |  |
| osv | skipped | 0 | no-adapter |
| github-advisories | skipped | 0 | no-adapter |
| local-pdf | skipped | 0 | no-adapter |
| production-logs | skipped | 0 | no-adapter |
| github-code | ok | 12 |  |
| github-repo | ok | 12 |  |

| 维度 | 结论 | 支持 | 反对 | 未测 | 检索覆盖 |
| --- | --- | --- | --- | --- | --- |
| robustness | 未测 | 0 | 0 | 1 | 有命中 |
| threat-coverage | 未测 | 0 | 0 | 1 | 有命中 |
| evaluation-comparability | 未测 | 0 | 0 | 1 | 有命中 |
| deployment-cost | 未测 | 0 | 0 | 1 | 有命中 |

| gap | 维度 | 门槛状态 | 未过关卡 |
| --- | --- | --- | --- |
| gap-f7c34c3e | - | 未进入门槛 | gap 未声明领域评价维度，未进入 G0–G5 |
| gap-7509ffe7 | - | 未进入门槛 | gap 未声明领域评价维度，未进入 G0–G5 |
| gap-63d758d6 | - | 未进入门槛 | gap 未声明领域评价维度，未进入 G0–G5 |
| gap-02090619 | - | 未进入门槛 | gap 未声明领域评价维度，未进入 G0–G5 |

> C1 只证明“在本次协议范围内未检出”，不证明世界上不存在；未过门槛的 gap 停在 candidate，不得据此继续写作。

## 空白候选

### gap-f7c34c3e · 目前对于LLM代理的权限边界和安全性缺乏系统性的研究。（priority 58.0）

- 类型：context-gap；置信度：0.45
- 证据：证据主张：clm-47e42996；判断依据：尽管存在关于AI代理易受prompt injection攻击的描述，但缺乏对权限边界和安全性问题的深入研究。；单篇证据，已降级为 context-gap

### gap-7509ffe7 · 关于LLM代理的审计性研究尚未涉及，这可能导致安全问题无法被及时发现和解决。（priority 58.0）

- 类型：context-gap；置信度：0.45
- 证据：证据主张：clm-47e42996；判断依据：审计性是确保系统安全的关键，但目前没有相关研究涉及此方面。；单篇证据，已降级为 context-gap

### gap-63d758d6 · 在LLM代理中，关于能力泄露的研究是空白，这可能导致敏感信息被未经授权的实体访问。（priority 58.0）

- 类型：context-gap；置信度：0.45
- 证据：证据主张：clm-47e42996；判断依据：能力泄露是安全风险之一，但目前没有相关研究关注此问题。；单篇证据，已降级为 context-gap

### gap-02090619 · LLM代理的威胁模型尚未被充分研究，这可能导致对潜在威胁的评估不足。（priority 58.0）

- 类型：context-gap；置信度：0.45
- 证据：证据主张：clm-47e42996；判断依据：威胁模型是安全研究的基础，但目前没有相关研究关注LLM代理的威胁模型。；单篇证据，已降级为 context-gap

## 限制与未做

- 仅 arXiv 预印本，未满足 CCF-A 正式长文门槛。
- 未做最近邻查重与对抗反证（属阶段二）。
- 主张由 LLM 抽取，引文已逐字回核；但未做跨论文事实核验。
- token 用量：{"prompt_tokens": 2448, "completion_tokens": 1080, "total_tokens": 3528}。

## P7 证据图谱（结构性空白，规则式）

> 图谱 sha256：`a6babf5bbeb2632ab179ffe31410892469de11d87d0a55099c18a4a12a72832f`；R1–R4 均为确定性规则，零 LLM 调用。
> 强匹配 = benchmark.testsAssumptions / 边 covers / 目标节点同一；弱匹配 = 文本相似度 ≥ 0.60，弱匹配一律标 degraded，需人工核对。
> 本段不自动写入 gap 实体；C1 的 LLM 描述与 gap 写入仍未实现，不得据规则候选直接认定领域空白。

- 规则候选：1 条（R1 0 / R2 1 / R3 0 / R4 0）；其中降级 0 条；已覆盖轨迹 0 条。

| 规则 | 区域类型 | 主体 | 对象 | 涉及边 | 降级 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| R2 | uncovered | AI agents are vulnerable to prompt injection attacks where external tool data can hijack the agent to execute malicious tasks. | Unfortunately, AI agents are vulnerable to prompt injection attacks where data returned by external tools hijacks the agent to execute malicious tasks. | e-real | 否 | 方法「AI agents are vulnerable to prompt injection attacks where external tool data can hijack the agent to execute malicious tasks.」声明在「Unfortunately, AI agents are vulnerable to prompt injection attacks where data returned by external tools hijacks the agent to execute malicious tasks.」条件下失效，但未见该方法声明处理该条件的 addresses 边；按 R2 记为未覆盖候选。 |
