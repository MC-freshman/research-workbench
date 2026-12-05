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
| pap-7aafca76 | AgentDojo: A Dynamic Environment to Evaluate Prompt Injection Attacks and Defenses for LLM Agents | 2024 | parsed |

## 抽取质量

- 抽取返回 3 条，保留 3 条；引文回核失败 0 条，结构无效或被去重 0 条。
- 合规率 100%（保留 / 返回）；计数校验 3 = 3 + 0 + 0。
- 合规率只表示“模型主张能通过引文逐字回核”的比例，不代表事实正确率。

## 共享局限（规则聚合）

> 同一局限被至少 3 篇论文提出时视为领域级问题；按文本相似度聚类，可复算。

本轮没有达到 3 次共享的局限。


## 覆盖矩阵（术语提及级）

| 术语 | 状态 | 论文数 | 主张数 |
| --- | --- | --- | --- |
| LLM agent | partially-covered | 1 | 2 |
| prompt injection | partially-covered | 1 | 3 |

## C1 空白证据（检索协议 / 筛查 / 覆盖矩阵 / G0–G5）

- 检索协议：`sp-20261205022037`（sha256 784fa0eb5a360933…）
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
| gap-d5750b05 | evaluation-comparability | candidate | g2、g3 |

> C1 只证明“在本次协议范围内未检出”，不证明世界上不存在；未过门槛的 gap 停在 candidate，不得据此继续写作。

## 空白候选

### gap-d5750b05 · 现有工作提出了 AgentDojo 类评测环境，但缺少跨攻击入口（工具调用、检索、记忆、多智能体）的防御覆盖对照与统一指标，难以比较不同防御的真实鲁棒性。（priority 57.5）

- 类型：measurement-gap；置信度：0.45
- 证据：证据主张：clm-5e9e1748,clm-45ce12d0,clm-875b2504；判断依据：当前仅有 1 篇论文的 3 条主张，覆盖统计中 20 个术语均为 uncovered；证据强度有限，因此 confidence 不超过 0.5，且不使用 uncovered 作为 regionType。

## 限制与未做

- 仅 arXiv 预印本，未满足 CCF-A 正式长文门槛。
- 未做最近邻查重与对抗反证（属阶段二）。
- 主张由 LLM 抽取，引文已逐字回核；但未做跨论文事实核验。
- token 用量：{"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}。
