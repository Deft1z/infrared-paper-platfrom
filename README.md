# 科学文献多智能体抽取与证据审阅平台

本项目以红外材料与探测器文献为应用场景，将一篇论文的原始章节、表格和图像关联到材料域 16 张表和器件域 19 张表。单篇运行可暂停、跨进程续跑，并追踪模型输入输出、证据、耗时、token 和费用。审阅页左侧展示全文，右侧在智能体流程和 35 表之间切换。

## 从一篇可复现的示例开始

在仓库根目录使用 Python 3.11 或更高版本。以下为 Windows PowerShell 命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[workflow,review,dev]"
.\.venv\Scripts\python examples/offline_demo/run_demo.py outputs/cedar-demo
```

打开 `outputs/cedar-demo/run/35_tables.html`。示例会生成一篇虚构的短文和 PDF，用固定模型回答分别执行规划和抽取，并在两个进程之间恢复。选择样品的 `Growth_Method`，可核对原文写法、规范值和 PDF 中的证据。Linux 和 macOS 使用对应环境的 `.venv/bin/python`。[示例与验收口径](examples/offline_demo/README.md)

## 处理自己的论文

每篇论文使用独立来源目录和运行目录。接入在线模型时，通过环境变量设置供应商凭证，例如 `DEEPSEEK_API_KEY`。在已激活的项目虚拟环境中运行以下命令，将路径替换为实际论文目录。

```powershell
python run.py ./papers/PAPER_ID ./runs/PAPER_ID --engine langgraph --provider deepseek --task-name "红外器件文献挖掘" --pause-after-plan
python run.py ./papers/PAPER_ID ./runs/PAPER_ID --engine langgraph --provider deepseek --resume
python scripts/export_run_trace.py ./runs/PAPER_ID --output ./outputs/trace.json --otlp-output ./outputs/trace.otlp.json
```

LangGraph 将语料准备、篇内规划、专业任务抽取和结果整理写入 SQLite 检查点。运行编号、语料文件摘要、各阶段状态及模型配置用于识别可恢复的运行。已通过校验的任务可复用。省略 `--pause-after-plan` 即可一次完成。默认引擎为项目自有的 Python 工作流，`--vision` 可显式启用视觉模型。每次执行的 `run_report.json` 提供机器可读记录，`35_tables.html` 提供审阅入口。用于展示的新版字典含 **35 张表、538 个字段**，可与运行时原始结果切换，未采集或不兼容的列附有原因。

计量区分远程调用、缓存、回放和缺失数据。Langfuse 接入使用 OTLP/HTTP，配置 `LANGFUSE_BASE_URL`、`LANGFUSE_PUBLIC_KEY` 和 `LANGFUSE_SECRET_KEY` 后，可用 `scripts/export_run_trace.py RUN_DIR --send-to-langfuse` 提交一篇运行。费用估算使用 `--pricing` 指定费率；传输提示与回答全文需显式开启 `--otlp-include-content`。

## 提示词与研究设计

实际运行采用 `research-extraction-1.2` 提示协议。篇内规划确定对象、别名、来源和任务，专业任务返回分派字段的候选与证据。对于同一对象、同一物理量的一项观测，文献只报告双侧有限范围时，程序在统一单位后把区间中点写入相应数值列，并保存上下界与原文。若另有作者报告的代表值，则优先采用原报值。启用视觉任务时，还会逐图辨认图例、坐标轴、单位及可辨读范围。每次运行可查看实际提示词及其对应的契约版本。[提示词目录](configs/prompts/) · [冻结清单](configs/prompts/frozen_contract.json)

两阶段抽取、视觉取证、检查点、追踪和证据审阅已有运行入口。CoGain-IE、文献知识抽取智能体和保持适用条件的 RAG 在研究设计中定义，当前基线尚未执行这些研究模块。

| 资料 | 用途 |
| --- | --- |
| [单篇抽取过程与实际提示词](docs/extraction-workflow.md) | 从篇内规划到专业任务、字段证据、35 表审阅的执行过程，以及可复查的离线样例 |
| [研究设计](docs/research-design.md) · [总体架构与 UML 绘图源码](docs/figures/draw_system.py) | 研究问题、公式、协同架构、检索设计和 UML 类图。绘图使用 Pillow，可指定中文常规和粗体字体。 |
| [35 表字段字典](contracts/review/35_table_dictionary.json) · [抽取规范](docs/35-table-extraction-spec.docx) | 表的粒度、字段定义、单位、归属与出处 |
| [两阶段基线方案](docs/two-stage-baseline.docx) | 规范形成依据、固定基线及拟研究的扩展 |
| [运行时契约](contracts/runtime/) · [业务表契约](contracts/schema/) | 论文规划、任务输入输出、验证与候选表结构 |

## 开发与验证

本仓库以 Git 管理代码、提示词、数据规范、研究设计和测试。修改后可运行以下检查。真实论文、模型密钥、运行日志及本机环境放在 Git 忽略的目录中。公共离线示例可从源码重新生成。

```console
python scripts/verify_contract_lock.py
python scripts/verify_prompt_freeze.py
python -m pytest -q
```
