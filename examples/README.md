# 导入样本

全部内容为虚构演示。preference_tasks.jsonl 用于 A/B 项目；classification_tasks.json 用于标签包含“售后、物流、商品咨询”的分类项目；rubric_tasks.csv 用于二元评分；sft_tasks.jsonl 用于文本撰写。

model_predictions.json 对应默认种子代码项目已验收的 CODE-001/002/003，用于“数据与评测”的预测 JSON 输入框。candidate/baseline 是人工构造名称和结果，不代表真实模型。

外部编号在项目内去重；重复导入会跳过。所有数据默认只保存在本机。