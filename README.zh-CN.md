# Weft

[![CI](https://github.com/HowieRuan/Weft/actions/workflows/ci.yml/badge.svg)](https://github.com/HowieRuan/Weft/actions/workflows/ci.yml)

把 Python 作业交给自己的另一台机器。断开连接后，等下次同步再查看执行回执。

**为什么叫 Weft？** Weft（纬线）是在经线之间穿行的线；这里指在你自己的机器之间传递的作业。四字母、一个音节，好记。

**Windows 优先的参考实现 · 0.2 预览版 · MIT**  
[English](README.md) · [第一个作业](examples/gpu-job/README.md) · [Agent 操作手册](skills/weft/SKILL.md) · [协议](docs/protocols.md) · [验证范围](docs/code-review.md)

最小用法只有一个同步目录和一个串行执行器。提交端写请求，执行端运行脚本，写回 JSON。需要在线领取任务和自动重试时，再考虑独立的 HTTP/SQLite 任务总线。**不必同时部署两套。**

**Tailscale 是推荐的私有传输方式，不是硬性依赖。** 文件信箱可以在局域网或公网通过同步工具运行；任务总线与网关可以放在你自己的 HTTPS 入口后面。公网访问需要自行提供 TLS、登录与访问策略——本预览版不内建公网身份系统。参见[传输方式](docs/transport.md)。

> [!WARNING]
> 能写作业信箱，通常就能以执行账户的身份运行代码。只用于你信任的设备，使用独立的非管理员账户和专用信箱。文件路径限制不等于沙箱。这不是面向陌生用户的服务。

## 📬 判断任务状态，看三份记录

| 当前能看到什么 | 能确定什么 | 不能据此判断什么 |
| --- | --- | --- |
| `jobs/in/sample-001.json` | 这份副本里有请求 | 对端已经收件或开始运行 |
| `jobs/heartbeat.json` 带 `current_job` | 执行器在记录时刻报告了该作业 | 计算此刻仍在推进 |
| `jobs/out/sample-001.json` | 执行器写了结果，要读 `ok`、`exit`、`timed_out` | 所有产物都已同步，或严格只执行了一次 |

**离线指收到任务后能继续计算。** 新请求要送达、结果要返回，副本之间仍需有同时在线的传输机会，也可以由持有副本的第三台设备分段同步。同步会传播删除，不是备份。[^1]

## 🧪 先在单机验证

在隔离的 Windows 测试环境使用普通账户，准备 Windows PowerShell 5.1 和 PATH 中的 `python.exe`。从仓库根目录运行：

```powershell
powershell.exe -NoProfile -File .\tests\job_runner_selftest.ps1
```

该测试创建临时信箱，执行合成作业并清理自己的测试目录。无需 GPU、远程服务或管理员安装。成功时最后一行是 `all job-runner self-tests passed`。心跳读取失败说明这次检查没通过，不等于你的实际作业失败。参见[测试说明](tests/README.md)。

接着用[双终端示例](examples/gpu-job/README.md)区分「作业回执」和「程序产物」。扩展到另一台机器时，只同步专用信箱，配置、运行环境和本地状态分开保存；一个信箱只交给一台执行主机。

## 🧭 怎么选执行方式

| 问题 | 同步文件信箱 | HTTP 任务总线 |
| --- | --- | --- |
| 谁执行？ | [PowerShell runner](tools/queue/job_runner.ps1) | [Python worker](tools/taskbus/worker.py) 从 [taskd-lite](tools/taskbus/taskd_lite.py) 领取 |
| 如何记录？ | 请求、回执、本机互斥锁 | SQLite、领取、续租、重试、活动任务去重 |
| 断网怎么办？ | 已送达可继续，送件和回件等同步 | 领取、续租、回报都需要服务可达 |
| 如何处理失败？ | 保留回执，核对后才用新 ID 重试 | 自动重试可能重复产生副作用，尚无每次领取独立的隔离凭据 |
| 适合什么？ | 串行批处理 | 能安全重复执行的在线短任务 |

`worker.py` 不读取文件队列。可选 PIN 网关用于访问已有 Web UI，不参与计算；本仓库不含独立的机群看板。Skill 是 Agent 操作手册，不是 MCP 服务，也不负责让 Agent 自主协商。

## 🧰 按需选用其他组件

| 组件 | 作用与限制 |
| --- | --- |
| [提交器](tools/queue/job_submit.ps1) / [看护](tools/queue/job_watchdog.ps1) | 提交器默认写入共享的 `work`。请给不同作业分配不同目录。看护检查进程，不证明有进度。 |
| [运维队列](tools/node/ops_queue.ps1) / [签名工具](tools/node/ops_sign.ps1) | 改变主机状态的运维动作要签名；该规则不保护普通作业的脚本内容。 |
| [心跳和自愈](tools/node/heartbeat_and_guard.ps1) / [对端观察](tools/hub/peer_watch.ps1) / [体检](scripts/doctor.ps1) | 自愈会改变主机状态。端口可用不是浏览器验收通过。 |
| [取件信箱](tools/fetch/fetch_node.py) / [只读文件服务](tools/node/readonly_file_agent.py) | 文件名也可能含隐私；只开放专用导出目录。复制到信箱的文件对共享方可见。 |
| [PIN 网关](tools/gateway/pin_gateway.mjs) | 需要 Node.js 和兼容的上游应用。页面、插件、长连接、实际历史列表要分别验收。 |
| [任务命令行](tools/taskbus/taskctl.py) / [Skill](skills/weft/SKILL.md) | HTTP 总线共享一个角色。通用命令处理器能执行任意代码，不属于受限能力。 |

## ⚠️ 上线前务必知道

- 有回执通常能阻止同一副本重复执行。如果程序产生了副作用、却在回执落盘前中断，重启后仍可能重跑。**没有回执，只能说明结果待核实。**
- 提交端等待超时，不等于执行端停止。`timeout_s=0` 关闭执行期限；Windows 超时处理只针对直接子进程。输出会被缓冲，超时可能没有输出。
- [系统安装器](scripts/install_agent.ps1)不是试用前提，会注册高权限维护任务并更改系统策略。[替换工具](scripts/deploy_file_runner.ps1)会停止旧执行器并替换入口，不应直接在运行中的队列上试用。先看[运行注意事项](docs/security.md)。
- 仓库、密钥、日志、备份、同步数据分开保存。私网边界依赖实际部署，不由模板保证。

## 📚 深入阅读

[架构](docs/architecture.md) · [传输方式](docs/transport.md) · [队列约定](docs/queue-rules.md) · [排障](docs/pitfalls.md) · [安全报告](SECURITY.md) · [设计取舍](docs/design-assessment.md) · [相关工作](docs/prior-art.md) · [未实现的路线图](docs/roadmap.md) · [全部文档](docs/README.md) · [参与贡献](CONTRIBUTING.md) · [变更记录](CHANGELOG.md) · [许可](LICENSE)

[^1]: Syncthing [官方 FAQ：同步时机与备份边界](https://docs.syncthing.net/users/faq.html#what-is-syncthing)。
