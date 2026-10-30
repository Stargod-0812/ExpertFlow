# 第三方与来源说明

ExpertFlow 核心业务逻辑和前端为本次独立实现，MIT License，未复制或内置 LabelLLM / Langfuse / Crowd-Kit 的平台源码，不是这些项目的官方版本或授权合作产品。官方名称仅用于描述适配目标。

| 项目 | 使用方式 | 上游许可与注意事项 |
|---|---|---|
| OpenDataLab LabelLLM | 已读公开数据结构；文件契约适配 | 官方仓库标明 Apache-2.0；实际 Fork/分发时保留其许可与通知 |
| Toloka Crowd-Kit | 可选 pip 运行依赖 `1.4.2`；未随 ZIP 打包 | 官方项目 Apache-2.0；安装时由用户的 Python 环境取得对应许可 |
| Langfuse | HTTP 评分 API 适配，不含平台或 SDK 源码 | 官方仓库核心 MIT 与企业目录另行授权；自行部署需检查所选版本 LICENSE |
| Python | 核心使用标准库 | Python 解释器及其 PSF 许可不在此 ZIP 内分发 |
| Playwright / Chromium | 仅用于可选浏览器验证 | 测试工具与浏览器二进制未随 ZIP 打包；使用时遵守各自许可 |

代码、图标为本交付实现；界面只引用操作系统已有字体，没有附送字体文件。仓库来源与已检索 schema 的 blob SHA 见 `docs/INTEGRATIONS.md`。
