# Agent Semantic Middleware（agent-contract）中文说明

**中文** · [English README](README.md)

- **版本：** 1.0.0（V1）
- **包名 / 命令：** `agent_contract` / `agent-contract`
- **许可：** Apache-2.0
- **Python：** 3.10+
- **运行时依赖：** 无（纯标准库）

## 一句话定位

agent-contract 是 Agent 之间握手的“语义中间件”参考实现：把双方的工具/消息声明变成可校验的契约，
**静态检查**彼此是否兼容，并在调用经过它时**运行时拦截**违约请求或响应。

它解决的是“我们的工具名看起来差不多，但语义真的对得上吗”这个问题：幂等性、副作用、失败语义、
超时假设、前置/后置条件是否冲突，都能给出带 JSON Pointer 的确定性报告；检查不了的地方会明确说
“未验证”，而不是默认通过。

## 专业词汇注释

| 术语 | 白话解释 | 在本项目里指什么 |
| --- | --- | --- |
| MCP | 给模型/Agent 暴露工具的一套协议与描述格式 | 本项目只**适配工具定义**（如 `tools/list`），不实现 MCP 的传输与生命周期 |
| 契约（Contract） | 双方事先说好的“我能做什么、需要什么条件” | `AgentContract`：JSON 文档，含消息、参数、前置/后置条件、副作用范围 |
| 语义键 `semantic_key` | 忽略工具名字差异后的“同一件事”的标识 | 双方按 `(direction, semantic_key)` 配对消息，例如 `order.create` |
| 安全表达式 | 不用 `eval` 也能安全求值的条件写法 | 受限 Python 子集（比较、布尔、算术、`present(x)`）；缺失字段会 fail-closed |
| DNF / 有界求解 | 把条件化成“或”的若干“与”分支，再找有没有自相矛盾 | `agent_contract.formal` 的求解器；只证明它能证明的，其余上报 `unverified_condition` |
| ContractGuard | 包在业务处理函数外面的运行时守卫 | 检查请求前置条件、响应后置条件、观察到的副作用、幂等缓存与超时 |
| W3C Trace Context / OTLP | 跨服务追踪的标准上下文与导出格式 | 每次检查/守卫输出 `traceparent` 和 OTLP 形状的 JSON；不包含网络导出器 |
| JSON Pointer | 指向 JSON 文档里某个具体位置的路径 | 每条问题都带位置，例如 `/messages/0/preconditions/0` |

## 示例说明

### 1. 安装与静态检查

```console
$ python -m pip install -e .
$ agent-contract --version
agent-contract 1.0.0
$ agent-contract validate examples/compatible/provider.json
$ agent-contract check examples/compatible/provider.json examples/compatible/consumer.json
```

- 兼容示例退出码为 `0`；`examples/conflict/`、`examples/logical_conflict/`、`examples/unverified/` 退出码为 `1`；
  `examples/type_error/` 为 `2`。加 `--json` 可得到机器可读报告，`--trace-out trace.json` 可保存追踪。
- 不确定怎么用某个规则时，运行 `agent-contract explain logical_contradiction`。

### 2. 适配 MCP 工具定义

```console
$ agent-contract adapt-mcp examples/mcp/weather-server.json
```

`adapt-mcp` 接受 `tools/list` 结果、JSON-RPC 响应、server manifest、单个工具或 `mcpServers` 配置，
输出一份可继续校验的契约；`--emit-contract` 打印内部契约 JSON。多个服务器同时带工具时会报
`ambiguous_servers`，不会擅自选择一个。

### 3. 运行时守卫（最小代码）

```python
from agent_contract.interceptor import ContractGuard, RuntimeViolation

guard = ContractGuard(provider_contract)
guarded = guard.wrap(handler, "order.create")

try:
    guarded({"request_id": "req-1", "order": {"status": "pending"}})
except RuntimeViolation as violation:
    print(violation.code)  # 例如 missing_field / postcondition_failed
    print(violation.expression)  # 触发条件（如适用）
```

`wrap()` 依次检查前置条件、`request_id` 幂等缓存、处理函数超时、响应后置条件与观察到的副作用。
处理函数返回 `{"observed_side_effects": ...}` 时守卫会采用它，否则需通过
`side_effects_extractor=` 告诉守卫实际发生了什么。

## 能力与诚实边界

**能做的：**

- JSON 契约校验、MCP 工具定义适配、安全表达式求值、DNF 有界矛盾检测、8 类兼容性规则；
- 运行时前置/后置条件、副作用、幂等缓存和 `expected_max_seconds` 超时检查；
- 本地 W3C `traceparent` / OTLP-JSON 追踪；零第三方运行时依赖。

**诚实的边界：**

- 守卫是**进程内中间件**，直接调用处理函数就会绕过所有检查；不是传输层强制。
- 形式检查是**有界且不完备**的：算术、链式比较、条件里的 `present()` 等会被报告为未验证，
  默认作为错误让 CI 失败（`--no-fail-on-unverified` 可降级为警告）。
- 静态规则只看声明的名称、参数、范围与表达式，**不能证明业务正确性**，也不验证真实副作用。
- 未匹配消息默认是错误（`--no-strict-unmatched` 可降级）；**零条匹配消息始终是错误**。
- 不实现网络传输、支付、Agent 运行时、完整 MCP 服务端/客户端，也不生成代码。
- 是参考实现，不是经过第三方认证或审计的生产级中间件。
- 超时后 Python 无法强制杀死工作线程；已发生的副作用不能自动回滚。

## 与 ATS 其他组件 / OMNI 的关系

- ATS 组件：本仓库负责**契约与握手语义检查**；同系列还有
  [agent-supply](https://github.com/jiangyilun666/agent-supply)（供应链/技能审计）、
  [agent-sandbox](https://github.com/jiangyilun666/agent-sandbox)（逻辑沙箱与回执）、
  [agent-deal](https://github.com/jiangyilun666/agent-deal)（托管与争议状态机）。
- OMNI 是独立的本地优先桌面 Agent 项目（[omni](https://github.com/jiangyilun666/omni)），
  与本组件没有代码级依赖；本组件只是 ATS 证据链中的契约检查层，不声称已被 OMNI 生产集成。

## 验证与测试（本轮实测）

在本机 Windows 上运行（2026-12-19）：

```text
python -m pytest -q                      -> 319 passed
python -m pytest --cov=agent_contract    -> 97.32% statement + branch coverage（门禁 95%）
python -m ruff check .                   -> All checks passed!
python -m ruff format --check .          -> 32 files already formatted
python -m mypy src                       -> Success: no issues found in 16 source files
```

CI 配置为 Python 3.10/3.11/3.12 × Ubuntu/Windows/macOS，运行 pytest、ruff lint/format 与 mypy。

## 文档导航

- 详细技术参考（英文，主要文档）：[README.md](README.md)
- 变更记录：[CHANGELOG.md](CHANGELOG.md)
- 示例目录：`examples/`（compatible / conflict / logical_conflict / unverified / type_error / mcp）
