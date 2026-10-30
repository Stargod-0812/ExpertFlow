# 开源项目适配：实现、配置与未验证项

核验日期：2026-10-28。当前交付不依赖第三方服务，也不捆绑上游平台源码。直接网络拉取依赖在构建环境不可用，因此没有把可选组件标记为已部署。

## LabelLLM：受限文件桥接

已检查官方仓库：
- https://github.com/opendatalab/LabelLLM
- `backend/app/schemas/data.py`，已读内容 blob SHA：`6c8c78b5096f67b7bcf11355fecbaa653cd70513`
- `backend/app/schemas/message.py`，已读内容 blob SHA：`438cd737c5edd68046e94da010d3288f81f56a2d`
- `docker-compose.yaml`，已读取部署依赖配置

桥接输出遵循已读 DataCreate/Message 字段：questionnaire_id、conversation_id、prompt、conversation、reference_evaluation、custom。消息使用 message_id、parent_id、message_type(send/receive)、content、user_id。UUID 由任务 ID 确定性生成，A/B 为 prompt 的两个子消息。ExpertFlow 外部编号、原题、背景、切分和 trace 元数据放入 custom.expertflow。

操作：项目详情→导出数据→LabelLLM；或导入任务→LabelLLM 格式。当前支持单题和最多两个候选回答，拒绝多个 send 消息以避免静默丢失多轮上下文。**只桥接任务材料，不迁移专家身份、审核历史、报酬、附件或上游复杂工具配置。** 不导出 Gold 标准答案，但作为原始任务桥会包含 Gold 题目的题面；不要将桥接文件直接当成训练集。

上游部署需要独立环境与账号。本交付没有验证其 UI 导入器是否直接接受 JSONL，也没有生成完整的上游标注工具配置；在上游可能需做文件封装或项目模板适配。文件 schema 契约测试与实际服务导入是两个验收项。

## Crowd-Kit：可选真实 Python 调用

官方仓库：https://github.com/Toloka/crowd-kit
版本来源：https://pypi.org/project/crowd-kit/1.4.2/

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r integrations/requirements-crowdkit.txt
python run.py --open
```

Windows 激活命令为 `.venv\Scripts\activate`。可选依赖直接固定 `crowd-kit==1.4.2`；其传递依赖由 pip 解析，当前没有经过实机验证的全量 lockfile，不能宣称可重复供应链构建。

实际入口为 `quality.aggregate(..., backend='auto'|'native'|'crowdkit')`。安装且可调用时执行 `crowdkit.aggregation.MajorityVote`；未安装则 `auto` 明确返回 `native-majority`。显式要求 crowdkit 而不可用时返回错误。对同一专家重复票去重，平票保留空结论，不随算法默认 tie-break 自动决定真值。

当前使用的是多数聚合，**没有实现专家可靠性推断、Dawid-Skene、IRT 或复杂偏好排名**。界面中的专家画像来自实际验收记录，不声称来自这些模型。

## Langfuse：人工评分 outbox

官方 API 文档：
- https://langfuse.com/docs/api-and-data-platform/features/public-api
- https://langfuse.com/docs/evaluation/evaluation-methods/scores-via-sdk

1. 在你自己的 Langfuse 中准备有效的项目凭据和已有 Trace。
2. 复制 `.env.example` 为 `.env`，填写 `LANGFUSE_BASE_URL`、`LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY`。
3. 明确允许外发后设置 `EXPERTFLOW_ALLOW_EXTERNAL_SYNC=1`，重启本地应用。
4. 导入任务时填入 trace_id；作业验收通过产生 score outbox。
5. 管理员在“集成与运行”手动投递并检查状态；应在真实 Langfuse 中逐条核验结果。

协议为 `POST /api/public/scores`，HTTP Basic(public_key:secret_key)。载荷包括稳定 id、traceId、name、value=1、dataType=BOOLEAN、固定英文验收说明与内部项目/提交标识。不发送原始题面、专家邮箱或审核自由文本。接口地址可连接受信任的 HTTPS 服务，仅 localhost 允许 HTTP；拒绝携带凭据/路径的 base URL 和 HTTP 重定向。

**验收通过分数表示专家作业通过质量审核，不表示模型答案正确。** 它不能被直接当作模型质量提升指标。待真实模型评测集成时，应建立清楚的 score name、对象和 Rubric 语义。

现有验证只使用本机模拟 HTTP 服务检查地址、鉴权、载荷、外发开关和重定向拒绝；真实 Langfuse v3/v4 的存储、Trace 关联与幂等行为未经验证。当前为至少一次投递，多次重试保留相同载荷；仍需根据目标服务版本核验跨日/重复 score 的行为。

## 真实模型与支付

本版没有调用模型 API、运行训练或发起资金转账。模型预测对比使用显式导入的预测文件；财务只生成应付和登记外部凭证。用演示数据替代真实支付来验证产品流程不等同于完成支付集成。
