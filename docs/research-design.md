# 科学文献多智能体协同抽取与检索增强问答方法研究

## 摘要

科学文献通常将实验对象、方法、条件与结果分散在正文、表格和图像中。同一对象可能有多个名称，同一数值也可能对应不同对象。研究人员既要从全文恢复可查询的实验记录，也要查明一种方法的适用条件及作者对观测结果的解释。

拟研究面向数据规范的多智能体协同抽取方法。篇内规划智能体统一实体名称和证据位置，专业抽取智能体与视觉取证智能体据此重建记录。针对对象归属或条件匹配存在分歧的记录，拟采用基于记录级协作收益估计的方法（CoGain-IE），选择定向核验、独立补读或整合现有证据。

拟研究保持适用条件的检索增强问答方法。文献知识抽取智能体识别概念定义、方法、比较结论、作者解释与研究局限，保存陈述的来源和适用范围。检索器联合使用结构化记录、知识条目与原文，在保持对象和条件一致的前提下补充回答所缺的证据。

研究以红外材料与器件文献的 35 表数据规范为应用实例，结合公开文档任务考察方法的可迁移性。拟建立支持单篇运行追踪、任务恢复与原文核验的软件系统，评价记录归属、引文支持、问答质量及协作成本。

## 选题依据

## 选题的研究意义

### 科学意义

科学文献挖掘需要确定每次观测中对象、条件与结果的对应关系。当多个样品共用一种工艺，或测试条件只出现在图注中时，正确识别单个字段仍不足以确定一条记录的归属。问答还需要区分作者报告的观测事实和作者对现象的解释。本研究考察共享证据与补充阅读何时能改善记录质量，以及如何利用这些成果为专业问题组织充分、适用的证据。

### 实践意义

本研究面向红外领域的研究生、科研人员和工程技术人员。初学者可查询基本概念和测量方法，科研与工程人员可追溯样品数据、比较技术路线并核实适用条件。系统给出相应的表格、段落或手册版本，便于使用者核对结果，减少重复检索。

## 国内外研究现状及分析

### 2.1 国内外研究现状概述

文档信息抽取研究已从生成单个字段扩展到构建结构化记录。Map&Make 将原子事实映射到目标数据规范并生成表格。在 Rotowire 球员表实验中，部分配置提高了完整率，但降低了正确率[1]。DocRE Refiner 以实体对为单位，用分类器筛选难例，交由语言模型复核，并融合两者的预测概率[2]。这些研究为选择结构化抽取基线和设计定向核验方法提供了依据。

SMADE-IE 根据尚待抽取的类型选择性地分配任务，并通过基于证据的辩论核验结果，主要在命名实体与关系抽取等任务上进行了验证[3]。CARL 通过随机审计估计采用协作协议的因果收益[4]。AgentAsk 研究何时向其他智能体请求澄清[5]，动态上下文分配方法研究如何为并行运行的智能体分配上下文[6]。这些工作为分析协作的触发条件和通信成本提供了依据。

集合检索研究考察了多个片段共同作为上下文时的作用[7]。GRAIL 通过向量相减表示待补充的信息，并结合向量相加的表示方式[8]。在多模态问答实验中，两种方式在组合型和交集型问题上的表现存在差异。这提示后续检索需要区分已有证据中的重复信息与仍须保留的适用条件。

长上下文问答的结果受文档顺序影响[9]，面向科学文献的重排模型在不同材料和任务中的表现也有差异[10]。已有研究分别考察了实体的显式恢复[11]、条件的构造与核验[12]以及如何呈现科学研究结论之间的分歧[13]。CompSelect 研究最小充分证据的选择与自适应截断[14]。REVEAL+ 利用列标注结果学习上下文的有效性，先检索再筛选相关内容[15]。本研究拟将这类局部上下文选择策略纳入整条记录抽取的协作实验，作为对照。

MatInform 先统一材料名称与实验方法，再由专业智能体按任务抽取数据[17]。nanoMINER 由协调智能体组织实体识别与视觉分析，并在图像与文本之间建立关联[18]。本研究借鉴篇内规划和多模态分工，把核验单位细化为带有对象、条件及原文出处的记录。例如，同一器件在不同偏压下测得的响应率应形成分别可查询的观测。

### 2.2 拟研究问题与现有方法的关系

第一个研究问题是在多表数据规范约束下，如何确定值得进一步核验的记录及协作方式。目标表给出每行表示的对象或观测，篇内索引揭示不同智能体已读的原文。拟利用两类信息定位分歧，在相同证据与预算条件下检验定向核验对记录归属、条件匹配和引文支持的影响。

第二个研究问题是，多步检索如何在保持适用条件的同时补充缺失信息。仅强调实体一致性，可能重复检索内容相同的片段，而过于强调信息的新颖性，则可能检索到其他样品或版本的材料。拟根据条件相容性和内容互补性设置对照，并检验该方法对仅需一条证据即可回答的问题有何影响。

## 参考文献

1. Naman Ahuja, Fenil Bardoliya, Chitta Baral, et al. Map&Make: Schema Guided Text to Table Generation. ACL, 2025. DOI 10.18653/v1/2025.acl-long.1460.

2. Fu Zhang, Xinlong Jin, Jingwei Cheng, et al. Rethinking the Role of LLMs for Document-level Relation Extraction: a Refiner with Task Distribution and Probability Fusion. NAACL, 2025. DOI 10.18653/v1/2025.naacl-long.319.

3. Kenfeng Huang, Yi Cai, Xin Wu, et al. SMADE-IE: Sparse Multi-Agent Framework with Evidence-Driven Debate for Zero-Shot Information Extraction. EMNLP, 2026. DOI 10.18653/v1/2026.emnlp-main.1381.

4. Lei Wei, Ruiyang Huang, Zhaolu Kang, et al. Causal Abstention for Cost-Aware Language-Agent Collaboration. EMNLP, 2026. DOI 10.18653/v1/2026.emnlp-main.2214.

5. Bohan Lin, Kuo Yang, Zelin Tan, et al. AgentAsk: Multi-Agent Systems Need to Ask. ACL, 2026. DOI 10.18653/v1/2026.acl-long.1294.

6. Junho Na, Daiki E. Matsunaga, Nam Ho Koh, et al. Dynamic Context Allocation for Concurrent Multi-Agent LLMs. EMNLP, 2026. DOI 10.18653/v1/2026.emnlp-main.1785.

7. Dahyun Lee, Yongrae Jo, Haeju Park, et al. Shifting from Ranking to Set Selection for Retrieval Augmented Generation. ACL, 2025. DOI 10.18653/v1/2025.acl-long.861.

8. Sunah O, Jay-Yoon Lee. Subtraction Gets You More: Gap-Aware Retrieval for Multimodal Multi-Hop QA. EMNLP, 2026. DOI 10.18653/v1/2026.emnlp-main.2132.

9. Alex Laitenberger, Christopher D. Manning, Nelson F. Liu. Stronger Baselines for Retrieval-Augmented Generation with Long-Context Language Models. EMNLP, 2025. DOI 10.18653/v1/2025.emnlp-main.1656.

10. Haotian Chen, Qingqing Long, Meng Xiao, et al. SciRerankBench: Benchmarking Rerankers Towards Scientific Retrieval-Augmented Generation with LLMs. EMNLP, 2026. DOI 10.18653/v1/2026.emnlp-main.2613.

11. Heechang Lee, Dongyoung Lim. Don’t Lose Entities from Retrieval to Generation: Dual Entity Recovery RAG for multi-hop QA. Findings of EMNLP, 2026. DOI 10.18653/v1/2026.findings-emnlp.1068.

12. Jiuheng Lin, Yuxuan Lai, Yansong Feng. Chain of Condition: Construct, Verify and Solve Conditions for Conditional Question Answering. Findings of EMNLP, 2024. DOI 10.18653/v1/2024.findings-emnlp.968.

13. Animesh Mishra, Krishang Sharma, Sonia Khetarpaul. Beyond Epistemic Collapse: Disagreement-Aware Scientific Retrieval-Augmented Generation. EMNLP, 2026. DOI 10.18653/v1/2026.emnlp-main.2421.

14. Qianchi Zhang, Hainan Zhang, Liang Pang, et al. Less is More: Compact Clue Selection for Efficient Retrieval-Augmented Generation Reasoning. The Web Conference, 2026. DOI 10.1145/3774904.3792158.

15. Zhihao Ding, Yongkang Sun, Jieming Shi. Retrieve-and-Verify: A Table Context Selection Framework for Accurate Column Annotations. Proceedings of the ACM on Management of Data, 2025 (SIGMOD 2026). DOI 10.1145/3769823.

16. Sarthak Jain, Madeleine van Zuylen, Hannaneh Hajishirzi, Iz Beltagy. SciREX: A Challenge Dataset for Document-Level Information Extraction. ACL, 2020. DOI 10.18653/v1/2020.acl-main.670.

17. Jiaojiao Su, Nian Ran, Bowen Zheng, et al. MatInform: A Two-Stage Multi-Agent Framework for Consistent and Interpretable Extraction of Biomaterial Literatures. Materials Genome Engineering Advances, 2026, 4(3), e70089. DOI 10.1002/mgea.70089.

18. R. Odobesku, K. Romanova, S. Mirzaeva, et al. Agent-based multimodal information extraction for nanomaterials. npj Computational Materials, 2025, 11, 194. DOI 10.1038/s41524-025-01674-7.

19. A. Asai, J. He, R. Shao, et al. Synthesizing scientific literature with retrieval-augmented language models. Nature, 2026, 650, 857–863. DOI 10.1038/s41586-025-10072-4.

## 三、研究的创新之处

1. 面向多表规范的记录级协作决策。以共享实体索引连接专业抽取、视觉取证及关系核验，显式表示尚未解决的对象归属和测试条件。CoGain-IE 在同一中间状态估计不同动作对整份记录集及证据质量的影响，据此选择补证方式。研究将检验在同等资源条件下，定向核验对跨段、跨图表记录有何增益。

2. 保持适用条件的证据补全检索。将可查询的观测记录、注明知识类型的文献陈述及其原文作为互补的检索对象。根据问题区分必须保持的条件和允许变化的比较维度，在候选证据中估计条件相容性与信息互补性，研究来源、陈述类型和适用范围对引文支持的影响。

3. 支持证据追溯的系统实现。以文献、运行、任务和证据标识关联抽取结果、智能体通信及调用成本，使记录的生成过程与问答所用引文均可复核。通过比较不同来源组合，分析记录抽取错误或作者主张误归属如何影响下游回答。

## 四、研究方法与技术路线

### 拟采用的设计方法

### 面向文献数据挖掘的多智能体协作决策方法

抽取任务由文档与目标数据规范共同定义。第一阶段建立篇内实体与证据索引，识别样品、器件、工艺和测试之间的关系，统一原文别名并标出相关章节与图表。第二阶段按材料生长与表征、器件结构与工艺、性能测量等任务分派证据，各专业智能体依据目标表的行定义生成记录。以响应率为例，一个测量值需与所属器件、偏压、温度、波长及出处关联，才能同其他测量进行比较。

视觉取证智能体定位表头、图例、坐标轴及其对应图像区域，并向专业智能体返回与对象有关的证据。关系核验环节检验候选记录间的归属、条件与重复关系。对相互矛盾的记录，协调智能体可发出附有对象标识和证据位置的请求，由已读相关材料的智能体应答，或由另一智能体独立查阅原文。无法据此消除的分歧保留其竞争解释和出处。

设 s 为协调器当时可用的状态，包含候选记录、证据位置、已有分歧与剩余预算。动作 a 可取定向核验、独立补读或整合现有证据并结束抽取。用经过同一组装过程得到的记录集评价动作收益，形式如式（1）。

`U(s, a) = L₀(s) − Lₐ(s) − λ C(s, a)     （1）`

式中，L₀ 表示在状态 s 直接结束时的记录损失，Lₐ 表示执行动作 a 后的损失，综合误提、漏提及引文支持不足。C 表示相对直接结束所增加的资源消耗，λ 为成本权重。训练时在同一状态比较可行动作，部署时用训练所得评分器估计收益，在剩余预算内选择动作。以固定两阶段抽取流程和相同资源条件下的单智能体流程为参照，观察记录级精确率、召回率、证据充分性及调用成本。

### 面向专业问答的条件保持与证据补全检索方法

文献知识抽取智能体拟从引言、方法、结果与讨论等章节提取可独立核验的陈述。每个条目标明知识类型、陈述内容、所指对象、适用条件及原文位置。其范围包括概念定义、方法原理、观测现象、比较结论、作者对机理的解释和所述局限。正文若将性能变化归因于某种工艺，系统同时标明这是作者的解释，并保留相应观测的独立出处。

专业问答可分别检索结构化记录、上述知识条目及原文。设 q 为问题，E 为当前证据集，e 为候选证据。评分函数同时考虑候选与问题指定条件的相容性 K、相对于已有证据的信息增益 G，以及重复程度 D，如式（2）所示。

`S(e | q, E) = α K(e, q) + β G(e, q, E) − γ D(e, E)     （2）`

α、β 和 γ 为非负权重。K 衡量对象、测量条件或方法范围是否满足问题约束。G 衡量候选是否补足待回答内容。D 衡量与当前证据的重合程度。对于条件缺失的候选保留不确定标记。例如，比较两种工艺时可允许工艺类型不同，但仍需核对器件和测量温度是否可比。回答按主张引用原文，保留作者归属、适用条件与证据不足之处。对来源之间的分歧，回答分别列出各方依据，并说明可从文献确认的比较范围。

## 拟采用技术路线

### 2.1 研究架构与协作机制

图1.1 给出拟研究的总体架构。两阶段分工借鉴 MatInform[17]，图文协同取证借鉴 nanoMINER[18]。OpenScholar 将检索、带引文生成与反馈核查相结合[19]。本研究据此将检索对象扩展至可查询的观测记录和具有明确作者归属的知识条目，两类结果均以证据标识连接原文。

![图1.1　面向科学文献的多智能体抽取与检索增强问答架构](figures/architecture.png)

图1.1　面向科学文献的多智能体抽取与检索增强问答架构

2.2 记录核验与证据补全

图1.2 所示的动作比较以记录及其出处为评价对象。使用独立标注的文献记录考察整行错配、遗漏与引文支持，并以 SciREX 多元关系任务[16]考察更换领域后方法对对象关系的识别能力。

![图1.2　CoGain-IE 的定向核验与动作收益学习](figures/cooperation.png)

图1.2　CoGain-IE 的定向核验与动作收益学习

![图1.3　保持适用条件的证据补全与对照训练](figures/retrieval.png)

图1.3　保持适用条件的证据补全与对照训练

图1.3 展示检索器如何区分信息重复与条件冲突。评价关注支持证据是否完整、回答是否满足给定条件，以及引文能否支持对应的结论。对概念定义、方法解释和定量比较分别分析错误来源。

### 2.3 单篇运行与软件系统设计

同一篇文献可以有多次独立运行。每次运行绑定语料清单、文件内容指纹及任务配置。图1.4 给出运行对象的 UML 类图。一次运行包含多个智能体任务，每个任务可发起模型调用、收发协作消息，并将产出的记录或知识条目关联到相应证据。

![图1.4　单篇文献运行与证据追溯的 UML 类图](figures/run-uml.png)

图1.4　单篇文献运行与证据追溯的 UML 类图

单篇运行记录包含任务名称、语料来源、起止时间和状态。模型调用分别保存提示词、输入、输出、耗时及输入和输出词元数，按智能体和本次运行汇总。整篇历时按运行起止时刻计算，并行调用的累计时长另行统计。对费用标明服务商返回值或按费率估算值，缺失数据保留其状态。

系统按已完成阶段保存检查点，续跑时核对输入语料和配置，复用有效产物并继续处理未完成任务。审阅界面在左栏展示题名、摘要及按章节组织的正文与图表，在右栏展示执行流程、任务详情及 35 表记录。选择字段或任务引用后，左栏定位至对应段落、单元格或原图区域。具备可靠坐标时可进一步高亮原版页面。

## 可行性分析

### 技术可行性

现有原型已能按篇建立证据索引，向领域任务分派材料，并把候选结果组织为 35 表供审阅。字段可对应多个出处。原文坐标可靠时可核查 PDF 文字或图像区域，其余情况保留解析原文。上述功能为研究记录归属、跨模态证据核验及检索补全提供了可复用的基础。

### 资源和成本可行性

现有原型保留 Python 工作流，同时提供基于 LangGraph 的阶段编排入口，依次处理语料准备、篇内规划、任务抽取及结果整理。阶段状态可持久化至 SQLite 检查点，供进程中断后恢复。运行追踪保存在本地，已有面向 Langfuse 的标准追踪数据发送接口。后续拟在部署环境中核验服务端接收、费用归集与监测效果。

### 应用可行性

红外材料与器件文献提供跨表关联、图文互证和条件比较的实际需求。选取可独立核对的文献记录和领域问题评价应用效果，同时利用公开抽取与检索任务考察跨领域适用性。对分歧尚存、图像难以读数或来源条件不完整的实例，分别分析抽取、检索与证据定位的影响。

论文拟设六章。第一章为绪论，第二章为相关理论与关键技术，第三、四章分别研究上述协作决策与条件保持检索，第五章为红外领域文献智能体系统设计与实现，第六章为总结与展望。

第一章　绪论。介绍科研与工程用户的任务需求、国内外研究进展、两项研究问题及论文结构。

第二章　相关理论与关键技术。介绍数据规范驱动的信息抽取、文档级评测、部分可观测条件下的协作决策、集合检索和基于证据的生成方法。

第三章　面向文献数据挖掘的多智能体协作决策方法。讨论规范驱动的任务分解、实体与证据共享、视觉取证和争议记录核验，研究基于记录级协作收益的动作选择方法 CoGain-IE。

第四章　面向专业问答的条件保持与证据补全检索方法。研究结构化记录、文献知识条目及原文的联合检索，分析候选证据的条件相容性、信息互补性与引文支持。

第五章　红外领域文献智能体系统设计与实现。介绍系统需求、领域模型、任务编排、检查点恢复、运行追踪与双栏审阅界面，分析文献挖掘结果对检索增强问答的作用。

第六章　总结与展望。归纳结论、成本与适用范围，讨论跨领域部署和持续更新。

## 五、预期成果

预期形成面向规范的多智能体协同抽取方法和保持适用条件的证据补全方法，给出记录归属、引文支持及资源消耗的分析结果。软件成果为支持按篇抽取、运行追踪、断点续跑、原文定位及专业问答的原型系统。

拟整理抽取与问答的评价材料、研究论文和学位论文，说明方法在不同数据规范、证据类型和应用领域下的适用范围。具备可重复验证的技术效果后，开展相应的知识产权查新工作。

## 六、已取得的与学位申请成果研究内容相关的成果

前期已建立红外材料与器件文献的 35 表数据规范与单篇抽取原型，贯通篇内规划、领域抽取、记录整理和证据审阅。已有运行资料可按字段查看原文依据，按任务核查提示词、输出和通信回执，并导出结构化追踪信息。上述基础将用于开展动态协作决策与检索增强问答研究。
