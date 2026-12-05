# A7：research-workbench-mcp 平台安装与 versionCall（2026-12-05）

## 结论

- **安装**：`mcp_server.py` 与 `app/` 已复制到 doubao 平台
  `runtime/software/research-workbench-mcp/`；`bodies` 已登记。
- **versionCall**：发布 `software/research-workbench-mcp 1.0.3`，配方
  `verify.versionCall` 为导入已安装 body 并打印 `SERVER_NAME/SERVER_VERSION`。
  手工执行与网关 `live_capabilities` 均返回 `research-workbench-bridge/1.0.1`。
- **网关真实调用（第十二批）**：在 dispatch 处报 `TRANSPORT_UNREACHABLE`。平台
  `mcp-stdio` 把 `{capability,arguments}` 作为**单个位置参数**传给 body；本 bridge
  是长驻 JSON-lines 服务、需要 `--project`/`--run-id`。这是平台网关的 dispatch
  形态缺口，不是本机权限，也不是安装或 versionCall 缺失。
- **第十三批（A13）已闭合网关侧**：发布 `software/_gateway 1.0.5`，对
  `mcp-stdio` 增加可配置长驻会话（`initialize → tools/list → tools/call`），正确传
  `--project`/`--run-id`/`--data-dir`；实测完整任务循环 `next → validate → submit →
  status=accepted` 通过。`1.0.4` 字节未动，共享配方 `research-workbench-mcp 1.0.3`
  未污染。宿主侧（Trae 工具挂载）仍未复测，见第 5 节。
- `SOFTWARE_NOT_INSTALLED` 与“recipe declares no versionCall”两类错误已消失；
  没有把 dispatch 失败写成绿。

## 1. 安装

```powershell
$src='E:\ai\ai软件开发\科研研究系统'
$dst='E:\ai\doubao\runtime\software\research-workbench-mcp'
Copy-Item "$src\mcp_server.py" $dst -Force
Copy-Item "$src\app" "$dst\app" -Recurse -Force
```

`doubao/bridge/software-gateway-config.json` 的 `bodies` 增加：

```json
"research-workbench-mcp": "E:/ai/doubao/runtime/software/research-workbench-mcp/mcp_server.py"
```

配置备份：`doubao/runtime/maintenance/a12-a7/software-gateway-config.backup.json`。

## 2. versionCall

手工探针（doubao Python 3.12.4，cwd 为 body 目录）：

```text
python -c "import mcp_server; print(mcp_server.SERVER_NAME + '/' + mcp_server.SERVER_VERSION)"
-> research-workbench-bridge/1.0.1  (exit 0)
```

发布 `software/research-workbench-mcp/versions/1.0.3/`：

- `recipes/windows.json` 的 `verify.versionCall` 使用上述命令，
  `expectedVersionOutput=research-workbench-bridge/1.0.1`。
- `current.json` 指向 `1.0.3`；`available=[1.0.0,1.0.1,1.0.2,1.0.3]`。
- `SHA256SUMS` 11/11 复算 `bad=[]`；`1.0.2` 的 11 条复算 `bad=[]`（字节未动）。

## 3. 网关探针（真实请求）

请求：

```json
{"schema":"ai-software-call/v1","kind":"request","softwareId":"research-workbench-mcp",
 "softwareVersion":"1.0.3","capability":"research_task_status",
 "arguments":{"taskId":"req-000000000000000000000000"},
 "idempotencyKey":"a12-a7-probe-001","runId":"a12-a7-01"}
```

结果：

```json
{"ok": false, "error": {"code": "TRANSPORT_UNREACHABLE",
 "message": "body returned no structured response: list index out of range",
 "named": {"softwareId": "research-workbench-mcp",
  "stderrTail": "mcp_server.py: error: the following arguments are required: --project, --run-id"}}}
```

判读：

- 请求已越过 `live_capabilities`（body 存在、interpreter 存在、versionCall 非空且退出 0），
  否则会先报 `SOFTWARE_NOT_INSTALLED` / `CAPABILITY_UNAVAILABLE`。
- 失败发生在 `invoke` 的 `mcp-stdio` 分支：网关执行
  `[python, mcp_server.py, '{"capability":...,"arguments":...}']`，
  而服务端 argparse 只接受 `--project`/`--run-id` 等命名参数。
- 这与本机权限无关：body 可读可执行，doubao Python 可导入 body；缺的是平台网关
  对“长驻 MCP stdio 会话”的 dispatch 能力。

证据：`doubao/runtime/software/evidence/software-calls/<n>/request.json` 与
`response.json`（本轮追加的序号）。

## 4. 剩余（第十二批视角）

- 若平台网关要支持真正的 MCP stdio，需要 `initialize → tools/list → tools/call`
  的持久会话，而不是把 JSON 当一个位置参数。
- 另一种闭合方式是为本 body 写一个平台专用 one-shot 适配器（从环境/配置读
  `project`/`run-id`，调用 `McpServer.handle`）。本轮不做，避免把平台适配塞进共享配方。
- 在此之前，网关路径保持 `TRANSPORT_UNREACHABLE`；`versionCall` 与安装层已不再是缺口。

## 5. 第十三批：网关长驻 MCP 会话（A13，2026-12-05）

**改动**

- `software/_gateway/versions/1.0.5/`：新增 `PersistentMcpSession`，按
  `(softwareId, project, runId, dataDir, argv)` 复用子进程；请求字段或配置提供
  `project`/`runId`/`dataDir`，启动命令为
  `python <body> --project <project> --run-id <runId> [--data-dir <dir>]`。
- 会话策略：调用串行；`idleTimeoutSeconds` 到期由 reaper 回收；只读工具
  （`research_task_status`、`research_validate_result`）断线可重启重试一次，
  变更工具（`research_next_task`、`research_submit_result`）不自动重试，返回可重试的
  `TRANSPORT_UNREACHABLE`；可选 `authTokenEnv` 校验请求 `authToken`；
  `mode="one-shot"` 保留旧位置参数派发作对照。
- 平台配置 `doubao/bridge/software-gateway-config.json` 增加
  `mcpSessions.research-workbench-mcp`（`persistent`、空闲 60s、启动 20s、调用 120s），
  备份 `doubao/runtime/maintenance/a13-gateway/software-gateway-config.backup.json`。

**实测（`doubao/runtime/maintenance/a13-gateway/A13-live-loop.json`）**

- 长驻：`--listen 127.0.0.1:18765`（pid 10840）；同一 run 连续请求复用同一 body 进程
  （`a12-bridge-01`：23616/8128；`a13-bridge-02`：300/24760）。
- 空闲回收：60s 后 `mcp_server.py` 进程 0 个；再次请求拉起新进程 17080/24880。
- 完整循环（b99 临时副本，新 run `a13-bridge-02`）：任务
  `req-6e32e9456d51cd4110f80b48` 依次 `leased → validate ok(78B) → accepted →
  status=accepted`，结果为传输层探针，**不是研究结论**。
- 负向对照：`mode="one-shot"` 仍报 `TRANSPORT_UNREACHABLE`，`stderrTail` 为
  `mcp_server.py: error: the following arguments are required: --project, --run-id`。
- 宿主侧：`ToolSearch` 仍查不到四个 `research_*` 工具，**待宿主重载后复测**；本轮
  没有用 stdio 探针冒充宿主循环。
- 成本：宿主 LLM **0** 次、bridge 额度 **0** 次；本地网关 HTTP 8 次、外部 HTTP 0 次。

**改动面与回滚**

- 其他 body：`mcpSessions` 只对 `research-workbench-mcp` 生效；没有该键的 recipe
  仍走 one-shot，`cli-wrapper`/`mcp-http` 分支未改。
- 共享配方：`research-workbench-mcp 1.0.3` 字节未动；`_gateway 1.0.4` 未动，
  1.0.5 为新目录。
- 回滚：`software/_gateway/current.json` 指回 `1.0.4`，并移除 doubao 配置的
  `mcpSessions`（或恢复上述备份）；回滚后研究 bridge 的 dispatch 恢复为
  `TRANSPORT_UNREACHABLE`。
