# ExpertFlow 学习导读

这份导读带你把仓库读成「一门课」：先建立业务全景，再按图索骥读代码，最后动手改。
目标不是记住每个函数，而是能说清**每条业务规则为什么这样设计**——这是面试和实际做平台时被追问的层次。

> 操作演示（点哪里、看什么）见 [WALKTHROUGH.md](WALKTHROUGH.md)；本文讲代码怎么读、为什么这么写。

## 一、先建立全景：一条数据的生命周期

ExpertFlow 的全部业务可以串成一条线，每个环节对应一组代码：

```
招募入驻          配置投放           作业执行            质量控制            结算              交付
──────────      ──────────        ──────────        ──────────        ──────────        ──────────
申请             建项目            大厅领任务          规则信号(仅提示)     验收即产生应付      导出 DPO/SFT
领域测验    →    导入任务(冻快照) →  租约+草稿     →    人工验收/返工   →   批次          →   独立 eval 评测
运营审核          发布              提交(不可覆盖修订)   分歧仲裁/申诉复核     双人核验外部凭证     模型预测对比
```

记住两个不变量，后面读代码时处处能对上：

1. **钱只跟「验收」走**：没有验收就没有应付；验收后报酬冻结，改规则、仲裁少数派都不回扣。
2. **真相只在服务端事务里**：并发名额、幂等、状态机都靠数据库事务和约束保证，前端只是展示。

## 二、代码地图

后端按业务域分包（`expertflow/services/`），前端按页面分文件（`web/js/views/`），两侧一一对应：

| 业务域 | 后端 | 前端 | 读什么 |
|---|---|---|---|
| 入驻与账号 | `services/onboarding.py` | `views/experts.js` `views/login.js` | 双门槛：测验通过 ≠ 能接单，还要人工审核 |
| 项目与任务配置 | `services/projects.py` | `views/projects.js` | 规则/单价快照：导入时冻结，改价不追溯 |
| 领取与作业 | `services/work.py` | `views/market.js` `views/work.js` | 并发抢占、租约、草稿自动保存 |
| 质量（审核/申诉/仲裁） | `services/quality.py` | `views/quality.js` | 信号仅提示不裁决；申诉必须换人 |
| 结算 | `services/settlement.py` | `views/settlement.js` | 一份作业最多一笔应付；双人核验 |
| 指标/导出/实验 | `services/analytics.py` | `views/analytics.js` | train/eval 隔离；覆盖率与准确率分列 |
| 附件与外部集成 | `services/assets.py` | `views/integrations.js` | 文件签名白名单；外部同步默认关闭 |
| 共享底座 | `db.py`（事务/审计链）`security.py`（认证/校验）`server.py`（HTTP/安全头） | `core/api.js`（唯一 fetch 出口）`core/ui.js`（组件） | 横切关注点集中在这里 |

前端架构一句话：**每个 view 函数返回 HTML 字符串，事件全靠 `js/app.js` 里的 document 级代理（`data-action` 分发）**。没有框架、没有构建，浏览器「查看源代码」看到的就是全部。

## 三、按这个顺序读

**第 1 站：底座（约 30 分钟）**
`db.py` 的 `transaction()` 和 audit 哈希链 → `security.py` 的 `login()`（限流）和 `new_session()`。
理解「写请求都在 `BEGIN IMMEDIATE` 事务里」这一件事，后面所有并发设计都顺理成章。

**第 2 站：钱怎么不出错（约 40 分钟，本仓库最精华）**
`services/work.py` 的 `_claim` → `services/quality.py` 的 `_accept` → `services/settlement.py` 全文。
回答三个问题，答得出才算读懂：
- 两个专家同时抢最后一个名额，为什么不会超发？（提示：锁在事务开始时就拿了）
- 审核员点两次「通过」，为什么账本不会记两笔？（提示：兜底不在 Python 里）
- 为什么确认付款必须换账号？平台自己为什么不转账？

**第 3 站：质量闭环（约 30 分钟）**
`services/quality.py` 的 review/appeal/adjudicate 三个函数对照读。
注意：自动规则信号（`quality.py` 的 `flags_for`）只展示给审核员，**从不自动扣钱或驳回**——
这是「AI 辅助人决策」而非「AI 替代人决策」的产品取舍，面试高频考点。

**第 4 站：数据交付（约 20 分钟）**
`services/analytics.py` 的 `export_data` 和 `create_experiment`。
搞清楚 Gold 为什么不进专家接口、DPO/SFT 为什么只导 train、eval 漏答为什么单独算覆盖率。

**第 5 站：挑一个页面贯通前后端（约 30 分钟）**
推荐任务大厅：`views/market.js` → `core/api.js` → `server.py` 路由 → `services/work.py`。
看清「view 返回 HTML 字符串 + data-action 事件代理」这条唯一的交互通路。

## 四、动手练习（递增难度，都有验收标准）

1. **加一个只读页面**：新页面显示当前用户的审计记录（后端已有 `audit_log`）。
   验收：`node --check` 过；非管理员访问被 403。
2. **改一条业务规则**：把「在手任务上限 5 个」改成可按项目配置。
   验收：改完跑 `python3 scripts/check.py` 全过——注意哪些测试会先红了，那就是快照/兼容要处理的地方。
3. **做一次规则改版**：在演示数据里把某项目单价从 5 改 7，验证旧任务仍按冻结价结算（WALKTHROUGH 有脚本）。
   验收：账本里新旧两批任务金额不同，审计链 `verify` 仍通过。
4. **加一个 AI 预审信号**：提交时调一个外部模型（或本地启发式）给「建议通过/建议返工」，只展示不裁决。
   验收：信号出现在审核页，验收结果仍完全由人工决定；写明你为什么不让它自动驳回。

## 五、这个版本的边界（学什么都要知道不学什么）

`productionReady=false` 是刻意声明。以下**不在**本仓库，不要从代码里反推生产做法：
多租户、TLS/公网部署、真实支付、SSO/MFA、恶意文件扫描、外部资质核验、异地容灾。
它教的是**业务规则与事务设计**，不是基础设施。完整清单见 [JD_ACCEPTANCE.md](JD_ACCEPTANCE.md) 末节。
