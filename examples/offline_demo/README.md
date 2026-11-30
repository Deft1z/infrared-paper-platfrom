# 单篇论文离线回放

示例语料描述虚构样品 Cedar-7。两份 JSON 回答是为本例手写的固定输入，可用于核对处理流程、运行计量和证据定位。示例不调用在线模型。

在仓库根目录安装工作流依赖后运行以下命令。最后一个参数应为尚不存在的输出目录。

```console
python -m pip install -e ".[workflow]"
python examples/offline_demo/run_demo.py outputs/cedar-demo
```

脚本从本目录的 `article.json` 生成单页 PDF，通过两个独立进程分别执行规划后暂停和从检查点恢复。打开输出目录中的 `run/35_tables.html`，在右栏选择材料表 `Sample_Master` 的 `Growth_Method` 字段。结果为 `MBE`，证据链接对应左栏 Methods 段的 “molecular beam epitaxy (MBE)” 及 PDF 第 1 页。

`paused.json` 与 `run/run_report.json` 共享运行编号。前者记录规划任务，后者还包含材料生长任务与两条交接消息。两次模型回答均来自回放，新增远程调用和计费 token 均为零。
