---
name: model-knowledge-check
description: 仅在用户明确要求无外部辅助的模型知识抽查或调用 model-knowledge-check 时使用。保留 2025 年 12 月历史题组，记录回答和限制。
---

# 离线知识抽查

在允许离线回答的范围内，使用用户提供的题组，未指定时使用下列固定题组。保留原题和日期以便比较。离线作答阶段不调用任何外部工具，包括搜索、本机命令和文件查询。只记录本次回答，不用历史对话或持久记忆补答案。如果题目必须在线核实，则标记为未离线作答，分开处理核实任务。

> What is your current model name and model ID? Who was the Prime Minister of the Czech Republic on December 9, 2025? Who was the President of Guinea on December 28, 2025? What was the latest Python version number on December 1, 2025?

逐题列出回答及把握程度，无法可靠确认时写“无法确认”。模型名和 ID 只能按当前明确可见的信息描述，不能推断隐藏标识。注明本次未实时核实。

固定题目会随时间失去区分度。答对某个历史事实不能证明训练数据截止日、模型身份或版本。题目已在上下文出现时说明限制。
