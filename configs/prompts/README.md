# 单篇挖掘提示词

本目录的研究任务指令对应当前软件能够执行的工作。规划调用先建立篇内实体和出处索引；专业抽取调用在分派的证据中重建样品、器件、工艺或测量记录。启用视觉模块时，系统还将原图像素与逐图上下文交给视觉模型。

| 实际调用 | 读取的模板 | 模型交回的内容 |
| --- | --- | --- |
| 篇内抽取规划 T00 | `extraction_plan.md` | 实体别名与来源、关系、待核问题、各任务获分派的表与证据 |
| 材料生长与处理 | `prompt_contract.md`、`material_growth.md` | 按样品、层和制备步骤组织的字段事实 |
| 材料表征 | `prompt_contract.md`、`material_characterization.md` | 带材料状态、方法、原单位与出处的表征值 |
| 器件结构、来料与工艺 | `prompt_contract.md`、`device_fabrication.md` | 器件结构、来料和分步骤工艺的字段事实 |
| 器件性能 | `prompt_contract.md`、`device_performance.md` | 绑定器件与测试条件的电学、光谱及阵列观测 |
| 可选视觉取证 | `vision_analysis.md` | 每张图的图例、标注、坐标轴和可辨识程度 |

专业模板会附上本次任务允许的字段、分行依据、字段专属词表和编号证据。每个候选字段可关联多处证据。模型区分同一观测的范围、扫描范围与多次读数，照录原文和原报统计量。程序对可归属的双侧有限观测范围统一单位并计算中点，作者报告的代表值优先。专业调用的输出采用 `contracts/runtime/sparse_claim_result.schema.json`，该格式与后续生成的行记录分别验证。现行写入契约和审阅用新版 35 表字典分别维护。

`table_prompt_registry.json` 和 `contracts/` 中的业务字段、表归属及 JSON 协议保留了原平台的兼容接口。本项目重新编写了上表中的七份任务与通用模板，并将共用提示片段收录在项目内的 `skills/hgcdte-literature-extraction/SKILL.md`。模型接收本次运行实际提交的 prompt。离线 replay 只返回已保存的回答，可验证组装、追踪与协议兼容性；新提示词对模型抽取准确率的影响需要另行评估。

开题架构中的文献知识抽取智能体用于提取有出处的定义、适用条件、作者解释与局限，拟为 RAG 提供独立知识条目。该角色及独立反证阅读等研究角色尚待接入调度。当前可执行任务族和调用次数以本次运行记录为准。

变更模板后可运行 `python scripts/refresh_prompt_freeze.py --version VERSION` 更新清单，并用 `python scripts/verify_prompt_freeze.py` 检查。新实验宜使用独立运行目录，保留既有实验采用的提示词和证据版本。
