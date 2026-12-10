# 科研研究工作台（Research Workbench）

本地运行的科研研究工作台：**文献证据与空白发现（阶段一）→ 想法可行性验证（阶段二）→ 人工确认 → 论文写作交接**。
整条流水线以数据契约驱动：每个结论（主张 / 空白 / 候选 / 实验 / 决策）都必须回指可核验的证据，写入前强制过契约校验，关键节点强制人工确认并落审计。

```text
arXiv/OpenAlex/S2/GitHub/NVD 采集 → PDF 解析 → LLM 主张抽取（引文逐字回核）
→ 覆盖矩阵与空白候选 → 多源最近邻查重 → 差异表与撞题风险 → 独立红队反证
→ provisional CCF 适配 → 最小实验设计 → 受限执行（需显式授权）
→ proceed/revise/augment/stop 决策 → 论文交接包 / 大纲生成
```

## 特性

- **证据纪律冻结在契约里**：`claim` 必须绑定 `evidence_span`（含 `sourceSha256`）；`paper.fullTextStatus` 区分 `parsed / metadata-only / missing`，仅元数据不得伪装全文。
- **多源适配**：arXiv（免 key）、OpenAlex、Semantic Scholar（不可用时显式降级）、GitHub 代码/仓库、NVD CVE 2.0。
- **两个人工确认点**：空白确认、决策确认（`proceed/revise/augment/stop`）；实验为 `not-run` 时 `proceed` 一律 `409` 拒绝。
- **实验默认不执行**：只有显式授权且脚本位于项目目录内才运行；执行器为 `local-restricted-process(not-a-security-boundary)`，明示不是安全沙箱。
- **口径诚实**：CCF 评估一律 `provisional`，种子目录未登记 venue 一律 `unknown`，不宣称达到 CCF-A/B。
- **零构建工作台**：纯标准库 HTTP 服务 + 静态前端；支持打包成单文件 exe 直接运行。

## 快速开始

### 方式一：下载 exe（Windows，免安装）

从 [Releases](https://github.com/MC-freshman/research-workbench/releases) 下载 `ResearchWorkbench-v0.1.0.exe`，双击运行——会自动打开 `http://127.0.0.1:8765/`。

- 项目数据写在 exe 同目录的 `projects/` 下（可随时拷走）。
- 需要启用 LLM 主张抽取时，在 exe 同目录放一个 `.env`：

```text
ZHIPU_API_KEY=你的key
ZHIPU_BASE_URL=https://open.bigmodel.cn/api/paas/v4
ZHIPU_MODEL=glm-4-flash
```

> 说明：exe 内置完整工作台（浏览、实体管理、确认点、交接、大纲、自检）。
> 阶段一/二的批量采集 CLI 需要命令行交互，建议用下面的源码方式运行。

### 方式二：源码运行

```powershell
git clone https://github.com/MC-freshman/research-workbench.git
cd research-workbench
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt

python run.py --check      # 自检
python run.py              # 启动工作台 http://127.0.0.1:8765/
```

打开 `http://127.0.0.1:8765/` 后按 `Ctrl+F5` 强制刷新。静态资源响应带 `Cache-Control: no-store`，源码启动时会直接读到最新前端；如果页面仍是旧版，先确认没有打开旧的 `dist\ResearchWorkbench.exe`——exe 内置的是打包时冻结的旧前端，源码改动不会自动进入 exe。需要 exe 时请按文末“打包 exe”重新构建。

要求：Python 3.10+。工作台本身仅标准库；`requirements.txt` 里的 `pypdf` 供阶段一 PDF 解析、`matplotlib` 供图件重绘。

## 阶段一：证据与空白发现

```powershell
# 需要项目 venv 与 .env 中的智谱凭据
.\.venv\Scripts\python stage1.py --project prj-xxxxxxxx --topic "prompt injection defense for LLM agents" --max-papers 3
```

流程：arXiv 检索 → 下载 PDF 按页解析（`pypdf`）→ 按页分块调用智谱模型抽取主张
（problem/method/hypothesis/result/limitation/definition），**每条引文逐字回核，回核失败的条目直接丢弃**
→ 术语提及级覆盖矩阵与空白候选（LLM 归纳，失败退回启发式）→ 产物入库并写 `reports/` 报告。

**必须知道的限制**（报告里也会标注）：

- arXiv 是预印本源，**不满足 CCF-A 正式长文输入门槛**；
- CCF 目录当前是种子子集（`catalog-incomplete`），未登记 venue 一律 unknown；
- 主张由 LLM 抽取，引文已逐字回核，但**未做跨论文事实核验**；
- 覆盖是术语提及级，不等于系统性覆盖证明；最近邻查重与对抗反证属阶段二。

## 阶段二：候选可行性验证

```powershell
# 从阶段一的 gap 出发（推荐）
.\.venv\Scripts\python stage2.py --project prj-xxxxxxxx --gap gap-xxxxxxxx

# 或直接给主题（会建一个 synthetic gap）
.\.venv\Scripts\python stage2.py --project prj-xxxxxxxx --topic "LLM agent permission boundary"

# 显式授权后才运行最小实验脚本（默认 not-run）
.\.venv\Scripts\python stage2.py --project prj-xxxxxxxx --candidate cnd-xxxxxxxx `
    --authorize-experiment --experiment-script projects/prj-xxxxxxxx/experiments/min.py
```

执行顺序：候选生成 → OpenAlex/arXiv/GitHub/Semantic Scholar 多源最近邻（S2 不可用时降级并标注）→ 差异表与撞题风险 → 独立红队反证 → provisional CCF 评估与短板 → 最小实验计划 → （可选）受限执行 → proceed/revise/augment/stop 决策 → `reports/stage2-*.md/json`。

**阶段二硬口径**：

- 默认不执行实验；只有 `--authorize-experiment` 且脚本位于项目目录内才运行。
- 执行器是 `local-restricted-process(not-a-security-boundary)`，**不是安全沙箱**，不能运行不可信代码。
- CCF 等级一律 `provisional`；目录为 seed 或证据为预印本时不宣称达到 CCF-A/B。
- 无实验（not-run）时决策只能是 `augment/revise/stop`，不会 `proceed`。

## 计划、续跑与历史报告

```powershell
# 只写计划，不检索、不建实体
.\.venv\Scripts\python stage1.py --project prj-xxxxxxxx --topic "..." --dry-run
.\.venv\Scripts\python stage2.py --project prj-xxxxxxxx --gap gap-xxxxxxxx --dry-run

# 从最近未完成的检查点续跑（检查点写在项目 runs/ 下）
.\.venv\Scripts\python stage1.py --project prj-xxxxxxxx --topic "..." --resume
.\.venv\Scripts\python stage2.py --project prj-xxxxxxxx --gap gap-xxxxxxxx --resume

# 历史报告只读回填：stage2 补算 compareLevel；stage1 标注无历史抽取统计
.\.venv\Scripts\python replay_reports.py --all
```

阶段二默认最多用 3 篇已解析论文做全文贡献比较，可用 `--fulltext-compare-limit` 调整；其余邻居仍按摘要比较并在差异表中标注 `compareLevel`。

### 贡献结构检索（A1/A2/A4，默认关闭）

默认仍是单检索式关键词匹配。启用后先把候选拆成 problem / method / innovation，再做五维概念扩展，最后按 purpose / mechanism / evaluation / application 四面重排：

```powershell
.\.venv\Scripts\python stage2.py --project prj-xxxxxxxx --gap gap-xxxxxxxx --search-v2 `
    --max-queries 2 --search-per-dim 1
```

小流量默认值：最多 2 条检索式、每维 1 条扩展、只对前 12 条候选做 facet 重排，`--max-neighbors` 仍为 8。模型不可用或重排失败时，报告会写 `facet 重排：已降级（沿用来源轮转排序）`，不会静默当作已完成；本能力不改任何契约。

追加 `--citation-expansion` 会再做一跳 OpenAlex 引文扩展（前向引用 + 后向参考，种子默认 2 条，默认关闭），并在报告中登记跳数、种子、前后向条数，以及 `near / far / very-far / unknown` 距离分层；引文来源不可用时标为降级，不伪造结果。

距离分层同时就是最近邻的分组（taxonomy）：`near / far / very-far / unknown / input` 直接复用 facet 分数，不另叠一层排序；阶段二报告会增加一张分组表，并标出每条的类型（paper/code/repo/vuln）。

### 领域过程脚手架

`domain/*.json` 的 `processTemplates` 提供书面程序模板：从空白到候选、实验预登记、论文写作交接，各含阶段、产物、审稿角色与停止规则。`GET /api/domain` 会返回完整模板；核心 `app/*.py` 不写任何领域常量。

### 远程模型（推荐）

`llm.py` 是 OpenAI 兼容客户端，任何提供 `/chat/completions` 的远程端点都可用。两种变量写法等价，`ZHIPU_*` 优先：

```text
# .env（任选一组）
ZHIPU_API_KEY=sk-...
ZHIPU_BASE_URL=https://api.deepseek.com/v1
ZHIPU_MODEL=deepseek-chat
```

```text
OPENAI_API_KEY=sk-...
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o-mini
```

`*_BASE_URL` 只写到 `/v1` 这一层，程序会自己拼 `/chat/completions`。验证命令（读取 `.env` / 环境变量，不写入项目数据）：

```powershell
.\.venv\Scripts\python entry.py llm-probe
```

`ok=true` 且 `noKey=false` 表示远程 key 路径可用；失败时返回 `ok=false` 与具体错误。临时验证也可以直接传参：

```powershell
.\.venv\Scripts\python entry.py llm-probe --base-url https://api.deepseek.com/v1 `
    --model deepseek-chat --api-key sk-...
```

命令行传 key 会留在 shell 历史里，日常建议写进 `.env`。远程端点默认必须有 key；只有内部网关确实无 key 时才用 `LLM_ALLOW_NO_KEY=1` 显式放行。

### 本地模型端点

`llm.py` 是 OpenAI 兼容客户端。本地端点（`localhost / 127.0.0.1 / ::1 / 0.0.0.0`）**可以不带 API key**，也不会发送 `Authorization` 头：

```powershell
# 探测本地 Ollama / vLLM 等端点；--no-key 强制不带凭据
.\.venv\Scripts\python entry.py llm-probe --base-url http://127.0.0.1:11434/v1 `
    --model qwen2.5 --no-key
```

远程端点默认仍要求 key；内部网关确实无 key 时可用 `LLM_ALLOW_NO_KEY=1` 显式放行。探测只发一条最小请求，不写入任何项目数据。

### 模型双路径：`api` 与 `bridge`

所有模型调用点只有两条路径，默认 `api`：

- **`api`**：`app/api.py` + `app/llm.py` 直连 OpenAI 兼容远程端点，从 `.env` / 环境变量读 key；不需要宿主。
- **`bridge`**：`app/bridge.py` 只发任务、`app/bridge_store.py` 落任务/租约/结果/事件，用宿主 harness 的额度；**不创建模型客户端、不读 key**，需要另起 `mcp_server.py` 由 agent 作答。

`--llm-mode` 只接受这两个值；旧名 `direct` 在代码里按 `api` 的别名兼容。阶段一（`extract_claims`、`synthesize_gaps`）与阶段二（`build_candidate`、`build_diff_table`、`red_team`、`assess_ccf`、`design_experiment`、`contribution`、`query_expand`、`neighbors_rerank`、`candidate_scoring`）的全部调用点在两种模式下都已覆盖：bridge 下不存在“偷偷回落到直连”的路径，未接桥的调用点直接报错停住。每个 run 的 `stage1-*.json` / `stage2-*.json` 记录 `llmMode`、`model`、`usageSource`；bridge 另记 `bridgeStore`（任务与结果的可回读目录）。`--dry-run` 只写计划，不创建任何客户端。

### MCP 宿主桥接（bridge 模式）

让 harness 里的 agent 用自己的模型代替系统直连模型。系统只发任务、收结果，不调用模型、不读 key：

```powershell
# 1) 阶段一以桥接模式起跑；没有 agent 回答时暂停并返回 waiting-for-agent
.\.venv\Scripts\python stage1.py --project prj-xxxxxxxx --topic "prompt injection" `
    --llm-mode bridge --run-id stage1-bridge-demo --max-papers 1

# 2) 另开一个进程启动 MCP server（stdio），交给 harness 连接
.\.venv\Scripts\python mcp_server.py --data-dir projects `
    --project prj-xxxxxxxx --run-id stage1-bridge-demo

# 3) agent 循环：initialize → tools/list → research_next_task
#    → 宿主模型生成 → research_validate_result → research_submit_result

# 4) 结果 accepted 后恢复；同一 taskId 会命中缓存，不重复落库
.\.venv\Scripts\python stage1.py --project prj-xxxxxxxx --topic "prompt injection" `
    --llm-mode bridge --run-id stage1-bridge-demo --max-papers 1 --resume
```

阶段二桥接（P7，候选、差异、红队、CCF、实验设计）：

```powershell
.\.venv\Scripts\python stage2.py --project prj-xxxxxxxx --gap gap-xxxxxxxx `
    --llm-mode bridge --run-id s2-bridge-demo
# 依次回答 build_candidate、build_diff_table、red_team、assess_ccf、design_experiment
.\.venv\Scripts\python stage2.py --project prj-xxxxxxxx --gap gap-xxxxxxxx `
    --llm-mode bridge --run-id s2-bridge-demo --resume
```

阶段二候选、差异、红队、CCF、实验设计，以及 search-v2 的贡献分解、概念扩展、facet 重排均已接桥；一个 run 内可多次暂停/恢复。任务超时、额度超限或结果非法时按调用点停住或降级，不静默伪造。

P5 候选评分（八维、必须带引用）接在候选主链上，**默认关闭**；只有显式加 `--score-candidate` 才会发起 `candidate_scoring` 调用，避免无意消耗 token。

P7 证据图谱以 `projects/<pid>/graph/evidence-graph.json` 为文件级产物，节点为 paper / claim / limitation / contribution（另加 assumption / condition / benchmark 作结构边端点），边为 supports / contradicts / addresses / fails_under（R1 另需 assumes / evaluated_on）。每条边必须绑定非空 `spanIds`，无出处的边拒绝写入。规则 R1（未验假设）/ R2（未测失效）/ R3（基准偏置）/ R4（矛盾未决）**零 LLM、确定性可复算**；语义弱匹配一律标 `degraded`，不冒充确定结论。C3 贡献 × 局限二部图只统计 `contribution → limitation` 的 `addresses` 真实边，每条保留 `spanIds`；局限解决状态按 `resolution` 显式标注，含 `unknown` 时留空并标降级。阶段二报告**默认不包含**该段，只有显式加 `--evidence-graph` 才附加，缺图谱时只写“不产出结论”。只读接口：`GET /api/projects/{pid}/graph`、`/graph/rules`、`/graph/bipartite`。C1 的 LLM 描述与 gap 实体写入仍未实现。

运行与故障处理见 [MCP 桥接运行手册](docs/MCP桥接运行手册-20261204.md)。

验收/联调可用假 agent（不调用模型）：

```powershell
.\.venv\Scripts\python tools\mcp_fake_agent.py --project prj-xxxxxxxx `
    --run-id stage1-bridge-demo --answer-file answer.json
.\.venv\Scripts\python tools\mcp_fake_agent.py --project prj-xxxxxxxx `
    --run-id stage1-bridge-demo --check-invalid
```

四个工具：`research_next_task`、`research_submit_result`、`research_task_status`、`research_validate_result`。任务与结果只写 `projects/<pid>/runs/mcp/<runId>/`；agent 不能提交 `verified`、`sourceSha256`、`entityId` 等系统字段，引文逐字回核、契约校验与落库仍在阶段代码里完成。阶段一与阶段二的全部模型调用点都已接桥；agent 超时或失败时按调用点停住或降级并写警告，不静默伪造。

## 工作台：确认点与论文写作衔接

`python run.py` 打开的页面包含：

- **表单编辑器**：实体编辑默认是按 JSON Schema 自动生成的中文表单——枚举显示中文下拉框（如“继续写作（proceed）”）、长文本用多行输入、字符串数组每行一条、嵌套对象分组展示、必填项带星号并在缺失/校验失败时标红提示；编号留空由系统自动生成，编辑已有时只读。原始 JSON 收进“原始 JSON（高级）”折叠面板，可粘贴 JSON 后一键“应用 JSON → 表单”。
- **研究流程与人工确认**：空白（确认点 1）、候选、实验日志、决策（确认点 2）四列并列；点击条目可跳回实体编辑器。
- **阶段报告**：列出 `projects/<id>/reports/` 下的报告，点击直接查看。
- **论文交接**：确认“继续写作”后导出 `handoff/*.json`（`research-paper-handoff/v1`，
  含项目、空白、候选、实验、决策、paper/claim/source 证据、逐项 caveat 与 `bundleSha256`）。
- **论文大纲**：点“生成论文大纲”，从交接数据生成结构化大纲；不调用 LLM、不引入新事实。

两个人工确认点：

1. **空白确认**：`POST /api/projects/{pid}/confirmations/gap`，把 `gap.status` 置为 `approved / rejected`，并写审计。
2. **决策确认**：`POST /api/projects/{pid}/confirmations/decision`，由研究者选择
   `proceed / revise / augment / stop`，追加 `approvals` 并写审计。
   硬护栏：实验为 `not-run` 时，`proceed` 一律 `409 CONFLICT` 拒绝。

命令行等价入口：

```powershell
python entry.py health
python entry.py init-project --name 研究主题名称
python entry.py list-projects
python entry.py handoff --project prj-xxxxxxxx --confirm-continue
python entry.py outline --project prj-xxxxxxxx --decision dec-xxxxxxxx
python entry.py run-experiment --project prj-xxxxxxxx --experiment exp-xxxxxxxx `
    --script projects/prj-xxxxxxxx/experiments/audit.py --authorize --timeout 120
python entry.py audit --project prj-xxxxxxxx --limit 20
# P6：按同子问题/同指标规则列出可比 claim 对（零模型调用）
python entry.py conflicts --project prj-xxxxxxxx --pairs-only
# P6：对规则挑出的 claim 对逐个判定并双向写回（每对一次模型调用）
python entry.py conflicts --project prj-xxxxxxxx --max-pairs 20
```

`--confirm-continue` / `--authorize` 是研究者的显式确认；缺失时 CLI 分别以 `NEED_CONFIRMATION` / `NEED_AUTHORIZATION` 退出。`conflicts` 只合并冲突条目，不覆盖人工 `supported`，每对与整批都写审计。

**新增 CLI 参数（摘要）**

| 参数 / 子命令 | 作用 | 默认 |
| --- | --- | --- |
| `--isolation auto\|wsl\|local` | 实验隔离档位；`wsl` 真隔离优先，`local` 为 fail-closed 降级 | `auto` |
| `--consent-local` | 允许 `local` 降级执行；当次显式同意，结果标 `not-a-security-boundary` | 关闭 |
| `--score-candidate` | 开启 P5 八维候选评分（每候选一次模型调用） | 关闭 |
| `--evidence-graph` | 阶段二报告附加 P7 证据图谱段；缺图谱只写“不产出结论” | 关闭 |
| `conflicts` 子命令 | 按同子问题/同指标规则列可比 claim 对并判定冲突 | `--pairs-only` 可只看对 |

实验隔离有两档，由 `--isolation auto|wsl|local` 选择：

- `wsl`（真隔离，默认优先）：WSL root 下的 mount/net/pid 命名空间；项目整份复制后只读挂载，`/mnt` 遮蔽，网络只剩 `lo`，并加 `ulimit` 与 `timeout`。
- `local`（fail-closed 降级）：探测不到真隔离时**默认拒绝执行**；只有同时加 `--consent-local`（当次显式同意）才在本机受限子进程运行，并在结果里标 `not-a-security-boundary`。

每个实验的 `result` 记录 `isolationTier` 与 `isolationEvidenceSha256`（证据 JSON 在 run 目录，可复算）；退出码 0 只表示脚本正常退出，**不构成安全边界或研究结论**，隔离自检失败按 `failed` 记录。

## 负例护栏（M5）

`tests/test_m5_negative.py` 与 `tests/acceptance_m5.py` 固化：

- **同义词漏检**：覆盖严格按 `domain/*.json` 的 `terms` / `synonymGroups` 计算；未登记别名显式落为 `uncovered`，不会假装已覆盖。
- **已知已做反例**：跨源同 DOI 去重；差异表对每个 `neighborId` 都必须有行；高严重度撞题直接 `stop`。
- **仅摘要防伪装**：交接包保留 `fullTextStatus`，统计 `metadataOnlyPapers`，对未绑定证据片段的主张逐条点名写入 `caveats`。
- **沙箱失败/阴性路径**：默认 `not-run`；退出码 1 → `failed`；退出码 3 → `negative`；项目目录之外的脚本一律拒绝；无真隔离且未显式同意时 `ISOLATION_UNAVAILABLE` 拒绝执行。
- **领域解耦**：核心 `app/*.py` 不含领域常量；`domain/example-bio.json` 提供非计算机模板（`completeness=seed`、`catalogReady=false`，不代表任何官方分级）。

## HTTP API（摘要）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | /api/health | 健康检查（契约数、领域、数据目录可写、项目数） |
| GET | /api/contracts | 契约类型清单 |
| GET | /api/contracts/{type} | 单个契约的 JSON Schema |
| GET | /api/domain | 领域摘要、数据源、术语、CCF 目录 |
| GET/POST | /api/projects | 列出 / 创建项目 |
| GET | /api/projects/{pid} | 项目元数据 |
| GET | /api/projects/{pid}/stats | 实体计数 |
| GET | /api/projects/{pid}/audit | 审计记录 |
| GET | /api/projects/{pid}/export | 导出项目 bundle |
| GET | /api/projects/{pid}/reports | 阶段报告列表 |
| GET | /api/projects/{pid}/reports/{name} | 读取单个报告（md/json） |
| POST | /api/projects/{pid}/confirmations/gap | 确认点 1：确认/驳回空白 |
| POST | /api/projects/{pid}/confirmations/decision | 确认点 2：确认继续/改题/补实验/停止 |
| POST | /api/projects/{pid}/handoff | 导出论文交接包（需 proceed 且实验非 not-run） |
| POST | /api/projects/{pid}/outline | 生成论文大纲（同交接守卫；不调用 LLM） |
| GET | /api/projects/{pid}/candidates/facets | 阶段二 facet 池（复用 taxonomy 与 facetBreakdown） |
| POST | /api/projects/{pid}/candidates/recombine | G1 facet 重组草案候选（确定性，不调用模型） |
| GET/POST | /api/projects/{pid}/entities/{type} | 列出 / 创建实体 |
| GET/PUT/DELETE | /api/projects/{pid}/entities/{type}/{id} | 读取 / 更新 / 删除实体 |

错误码：`BAD_JSON 400`、`FORBIDDEN_PATH 400`、`NOT_FOUND 404`、`METHOD_NOT_ALLOWED 405`、
`CONFLICT 409`、`PAYLOAD_TOO_LARGE 413`、`SCHEMA_INVALID 422`。

## 目录

```text
contracts/   八个数据契约（source/paper/claim/evidence_span/gap/candidate/experiment/decision）
app/         契约校验、项目存储、领域配置、HTTP API/服务、CLI
app/arxiv.py     arXiv 检索与 PDF 下载（免 key）
app/pdftext.py   PDF 文本抽取与按页分块
app/llm.py       智谱 OpenAI 兼容客户端（标准库实现）
app/extract.py   主张抽取 + 引文逐字回核
app/coverage.py  术语提及覆盖 + 空白候选（LLM/启发式）
app/stage1.py    阶段一编排
app/openalex.py   OpenAlex 适配器
app/semanticscholar.py  Semantic Scholar 适配器（可降级）
app/github.py     GitHub 代码/仓库与公告适配器
app/nvd.py        NVD CVE 2.0 适配器（生产漏洞证据）
app/candidates.py 阶段二候选构建
app/neighbors.py  多源最近邻与去重
app/diff.py       差异表与撞题风险
app/adversarial.py 独立红队反证
app/ccf.py        provisional CCF 适配评估
app/experiment_design.py 最小实验设计
app/runner.py     实验执行器（真隔离优先，fail-closed 降级）
app/stage2.py     阶段二编排
app/bridge.py     bridge 模式任务/结果接口（不调用模型）
app/bridge_store.py  任务、租约、结果与事件落盘（CLI/MCP 共用）
app/isolation.py  隔离适配层（WSL 命名空间 / 本机受限进程 + 证据哈希）
app/graph.py      P7 证据图谱（节点/边/R1–R4/二部图）
app/fulltext.py   全文级贡献比较
app/finding_notes.py  finding 备注与结构化比较单元
app/gap_write.py  gap 写入与证据 id 校验
app/conflict.py   P6 claim 冲突判定
app/recombine.py  G1 facet 重组草案（复用阶段二 facet，不调用模型）
app/metrics_v1.py 确定性/统计指标与差异检验
app/prereg.py     实验预登记与哈希守卫
app/protocol.py   检索协议与筛查计数
app/coverage_matrix.py  覆盖矩阵
app/handoff.py    论文写作交接包（证据 + 决策 + 哈希）
app/outline.py    论文大纲生成（不调用 LLM）
web/         零构建静态工作台
domain/      安全与 Agent 领域配置 + CCF 种子目录；example-bio.json 为非 CS 解耦模板
projects/    运行期创建：project.json + db.sqlite + imports/ + reports/ + handoff/
tests/       单元、接口、负例回归与验收脚本
run.py       工作台启动器
entry.py     统一 CLI 入口
stage1.py    阶段一 CLI
stage2.py    阶段二 CLI
```

## 打包 exe（维护者）

```powershell
.\.venv\Scripts\python -m pip install pyinstaller
.\.venv\Scripts\python -m PyInstaller --onefile --clean --noconfirm --name ResearchWorkbench `
    --add-data "contracts;contracts" --add-data "domain;domain" --add-data "web;web" run.py
# 产物：dist/ResearchWorkbench.exe；冒烟：dist\ResearchWorkbench.exe --check
```

## 测试

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
# 独立验收
.\.venv\Scripts\python tests\acceptance_m1.py
.\.venv\Scripts\python tests\acceptance_m3.py
.\.venv\Scripts\python tests\acceptance_m4.py
.\.venv\Scripts\python tests\acceptance_m5.py
```

当前读数：单元测试 **362 OK（skipped=1）**（真实 WSL 隔离用例默认跳过，设 `RESEARCH_TEST_WSL=1` 才跑；等价口径：`pytest -q` 报 361 passed / 1 skipped，同一套 362 例，2026-12-09 实跑复核）；acceptance_m1/m3/m4/m5 分别 **14/14、15/15、13/13、8/8**，全 0 fail。

## 当前状态（2026-12-05）

- 基线提交 `8862891`；本段更新随后提交，最新以 `git log -1` 为准。
- 测试：**362 OK（skipped=1）**；验收 **14/15/13/8**，0 fail；`run.py --check` EXIT=0。
- A6 宿主通道：第三次重载后真实宿主 **6 跳闭环**，`D-A6-02` closed；stdout（U+2217/GBK）与 stdin（中文参数/surrogateescape）两半均已修。
- 发现召回：同一 8 条 known-done 集，在关键词、扩展关键词、结构化锚点、2 跳引文（92 个去重候选）四条路径上 recall 均为 **0/8**；按判据 **<4/8 封盘**——“发现层不足，C1 须人工补检索”，不再追加预算。G4 随之为“未实现 / 已封盘”。
- 8/8 回指只证明来源已有、可按标识/标题回指，**不计入发现召回**，也不用于“未检出/空白”陈述。
- 历史口径：`ccfRank=unknown` 是正式口径（未匹配本地 CCF seed），**不代表低于 B**；旧报告只加时间标注，不回改读数。

## 外部服务与凭据

| 用途 | 服务 | key |
| --- | --- | --- |
| 语义抽取与空白归纳 | 任意 OpenAI 兼容端点（智谱 / DeepSeek / OpenAI / 本地 vLLM） | 远程需 key；本地可免 key |
| 预印本检索 | arXiv | 免 key |
| 书目主源 | OpenAlex | 可选（免 key 限流，建议申请） |
| 漏洞与生产证据 | NVD | 可选（有 key 提升限额） |
| 语义近邻与推荐 | Semantic Scholar | 可选（无 key 时自动降级并标注） |
| 代码查重 | GitHub API | 可选（有 token 提升限额） |

凭据只放 `.env`（exe 同目录或项目根）或环境变量，不写入代码、不进入报告与导出。

## 许可证

[MIT](LICENSE)
