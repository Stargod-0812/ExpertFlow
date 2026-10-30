# ADR 0001：保留 Python 标准库与 SQLite 本地运行时

## 问题

2.0 升级时，域服务要不要换成 Web 框架和外部数据库。本地怎么启动，是否仍是一条 `python3 run.py`。

## 选项

1. 继续使用 Python 标准库 HTTP 与 SQLite。入口保持 `python3 run.py`，默认只绑定本机回环地址。
2. 引入 FastAPI（或同类框架），并把业务库迁到 PostgreSQL。
3. 写路径仍用 SQLite，另起一个框架进程只做健康检查或只读接口。

## 决定

采用选项 1。域服务仍是 Python 标准库 + SQLite。本地入口仍是 `python3 run.py`。本决定不引入 FastAPI。界面是否做构建见 ADR 0004。

## 理由

1.0 的回归和本机启动都建立在零第三方包上。标准库 HTTP 与 SQLite 事务已经承担领取、审核、账本和权限。`/api/health` 的 `productionReady` 仍是 false，当前边界是本机单实例试用。换框架补不上真实出款、邮件通道和上游实机。

`run.py` 仍要求 Python 3.10+，演示模式与 `--mode local` 都走同一个进程。静态页由 `expertflow/server.py` 直接读出，白名单只有 `index.html`、`app.js`、`style.css`、`icon.svg`。

## 代价

没有框架自带的依赖注入、自动 OpenAPI 和连接池。路由是手写分派。SQLite 写锁适合本地小数据量。没有 PostgreSQL 压测，单机事务不能写成可水平扩展的服务。Mac / Windows 原生运行没有在本次记录里复验。

## 反例

本机打开 `http://127.0.0.1:8765` 并跑完演示，得不出“公网多租户已经验收”。健康检查里的 `team_postgres` 仍是 `unverified`，`payouts` 仍是 `ledger_only`。仓库里的 Docker 文件和 `--container` 开关存在，本次没有新的容器实机记录，不能把文件在库里当成容器已测。

## 重评条件

出现明确的多进程写者，或运维要求把业务库放到托管 PostgreSQL，或需要从服务端 schema 生成稳定的服务端客户端时，再单独立项评估 FastAPI 与 PostgreSQL。在那之前保持 `python3 run.py`。前端构建的重评条件在 ADR 0004，这里不提前引入 Vite。

## 证据状态

代码入口仍是 `run.py`，业务库仍是 SQLite。`/api/health` 版本字段为 `2.0.0`，`productionReady` 为 false。单元测试记录：81 项通过，1 项跳过（未安装 Crowd-Kit）。`evidence/unit-tests.txt` 仍是 1.0.0 的旧日志，本 ADR 不把它当成 2.0 复跑。PostgreSQL 压测：未测。Mac/Windows 原生测试：未测。浏览器全链路在这次界面补丁之后：浏览器未复测。
