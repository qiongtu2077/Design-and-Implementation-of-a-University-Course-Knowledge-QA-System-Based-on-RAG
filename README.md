# 知课 · 高校课程知识问答系统（v2.0.0）

基于检索增强生成（RAG）的本地课程知识问答系统。Vue 3 前端、FastAPI 后端、SQLite 业务库、Qdrant Local 向量库；通过本机 Ollama 中的 BGE-M3 完成嵌入、Qwen2.5:3b 完成回答生成、出题与批改。所有资料、问答与模型推理都在本机完成。

## 试用逐项回答与原文定位

系统保留原有默认问答。要在独立资料库中验证新功能，可在本机 Ollama 已就绪、项目依赖已安装的情况下，在仓库根目录打开 PowerShell。下面的配置只影响当前终端，新建的资料库需要先上传资料。

```powershell
. .\scripts\ActivateEvidence.ps1
$env:RAGQA_DATA_DIR = 'reports/raw/course-evidence/local-preview/data'
$env:RAGQA_ENABLE_EVIDENCE_STUDY = 'true'
$env:RAGQA_TABLE_INDEX = 'true'
npm.cmd --prefix frontend run build
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8010
```

1. 在教师端创建课程并上传课件，等待资料就绪。旧分块没有页内位置，历史证据仍能查看，新版精确定位需要重新入库。
2. 在「检索诊断」中选择结构分块，勾选「同时预览证据筛选过程」。观察同题的原排名、被合并的片段和新增覆盖方面。
3. 在「课程问答」里点开「融合检索」，把「证据组织」切到增强问答。点击答案旁的页码核对引文。校验能确认来源和部分字面约束，结论的语义仍需核对。
4. 在「对比实验」中选择「逐项对照」，导入与当前课程原文匹配的标注文件。对照原始检索、去重、互补选取、完整单元、分项生成和原句引用。选择单题可以对比模型实际收到的材料。

详见[原文映射与接口](文档/开发文档/04%20系统设计与实现.md)和[实验、盲评及恢复规程](文档/开发文档/05%20测试与实验说明.md)。默认实验入口关闭，关闭试用终端不会改写日常配置。

## 快速运行

前置条件：Windows 10/11、[uv](https://docs.astral.sh/uv/getting-started/installation/)、Node.js 20.19+、已运行的本机 Ollama（已在 0.40 系列上验证），建议使用 NVIDIA 显卡（已在 RTX 4060 Laptop 8 GB 上验证嵌入与生成均为 100% GPU 推理）。两个模型约占 3.1 GB 磁盘空间。

在项目根目录打开 PowerShell：

```powershell
# 首次安装：uv 按 uv.lock 创建 .venv（Python 3.11）、安装前端依赖并构建、拉取模型、建立演示课程
.\scripts\Setup.ps1

# 日常运行：激活 .venv，在 8010 端口同时提供前端与 API，Ctrl+C 停止
.\scripts\Start.ps1
```

浏览器打开 [知课工作台](http://127.0.0.1:8010)，接口文档见 [Swagger UI](http://127.0.0.1:8010/docs)。系统直接连接已运行的 Ollama（`127.0.0.1:11434`），不另外启动模型服务；GPU 环境问题的定位过程见 `文档/开发文档/07 GPU运行问题定位与修复.md`。

| 身份 | 用户名 | 密码 | 说明 |
| --- | --- | --- | --- |
| 演示教师 | teacher | teacher123 | 管理本人课程、资料、班级、实验与反馈 |
| 演示学生 | student | student123 | 已自动加入“计科2301演示班”（加入码 `CSNET2301`） |

以上演示账号仅供本机使用。学生可以在登录页注册，注册时可选填班级加入码，也可以在“我的班级”中输入加入码。

### 在新电脑上恢复项目

只想体验系统时，克隆仓库后按上面的步骤安装即可。`Setup.ps1` 会初始化演示课程并重新生成样例 PDF 和 PPTX，因此 Git 可能显示这两个文件有变化。

如果需要保留已有课程、问答和评分，请在安装前完成数据迁移。

1. 在原电脑停止服务，把项目根目录的 `.env` 和完整的 `data/` 复制到新电脑的项目根目录。`data/` 中的 `ragqa.db`、`uploads/` 和 `vectors/` 分别保存业务记录、资料原件和向量索引，需要一起迁移。可选的重排序模型位于 `data/models/bge-reranker-base/`。
2. 在新电脑启动 Ollama，运行 `.\scripts\Setup.ps1`。脚本按 `uv.lock` 和 `frontend/package-lock.json` 重建依赖并拉取模型，无需复制旧的 `.venv` 或 `frontend/node_modules/`。
3. 运行 `.\scripts\Test.ps1`，确认后端测试和前端构建通过，再运行 `.\scripts\Start.ps1`。登录后检查原课程和资料是否齐全。

## 功能概览

左侧导航按角色显示：所有用户都有“课程问答、智能刷题、课程资料、问答记录、学习反馈”；课程所属教师另有“班级学情、教学概览、检索诊断、对比实验”；学生另有“我的班级”。侧栏底部是“运行状态”（模型与显存情况）和个人信息，钥匙图标用于修改密码。

- **资料处理**：支持 PDF、PPTX、DOCX、Markdown、TXT（UTF-8/GBK），旧版 `.ppt` 在检测到 LibreOffice 时自动转换。单文件上限 500 MB，流式写盘并在超限时立即中断。PPTX 递归读取组合形状、表格与讲者备注；DOCX 读取标题样式、表格与分页。处理过程显示阶段与进度条。
- **清洗与 OCR**：过滤页眉页脚、页码、跨页高频重复文本、带来源/版权特征的水印行，以及 PDF 中的斜向与大号浅色文字层。文本层过少且含大图的页面自动调用本地 RapidOCR（先抑制浅色半透明背景），按字数与置信度门槛决定是否采用。加密、损坏或全篇不可读的资料直接失败并给出中文原因，旧版本不受影响；部分页面模糊、纯插图或含公式字体时资料仍可发布，并以黄色告警标出页码。
- **双策略分块**：固定窗口分块（600 字、重叠 100 字，作为实验对照，算法保持 v1 不变）与结构感知分块（在章节标题处切分、同一章节跨页续接、标题并入正文）。教师可在“检索诊断”中同屏对比两种分块的边界。
- **混合检索**：BM25（jieba 分词、Lucene 非负 IDF）、BGE-M3 向量检索与 RRF 倒数排名融合（k=60，各通道取前 20，最终取前 5）。可选 Cross-Encoder 重排序作为第五组实验（需自备 ONNX 模型，见“配置与开发”）。“检索诊断”给出三路前 5 名的分数与名次，不调用生成模型。
- **流式多轮问答**：回答通过 SSE 推送阶段、证据、要点增量与最终结果；同一对话读取最近 3 轮，把带指代的追问改写为独立检索问句。模型按“要点 + 证据编号”的单一结构输出，编号通过校验后才显示对应要点；依据不足时明确拒答（向量/融合看最高语义相似度 0.54，纯 BM25 看问题内容词覆盖率 0.5）。原文抽屉支持翻页并高亮命中片段，可下载对应版本原文件。
- **智能刷题**：从已发布资料的章节标题生成知识点树，也可自由输入薄弱主题；单选、多选、简答、综合题任意组合，每次 1–20 题。每道题绑定课件原文证据并经过防超纲校验。客观题由代码确定性判分（多选漏选得分比例可配置）；主观题由模型列出学生答出的采分点并摘录原话佐证（原话须出自学生答案才计分），得分按答出比例计算，界面注明“AI 批改，仅供学习参考”。
- **班级与学情**：课程可编辑与删除；教师在课程下建班并生成唯一加入码，学生凭码入班（同一课程限一个班）；班级学情展示汇总卡、知识点正确率、题型表现与学生明细，可下钻查看学生答卷。跨教师访问返回 403。修改密码后，该账号的其他登录会话随即失效。
- **教学概览**：累计问答量、拒答占比、近 14 日趋势、高频提问词与问题、待处理反馈与练习概况。
- **问答治理**：保存问题、答案、证据快照、资料 SHA256、提示内容、模型参数、用量与耗时，资料删除后历史证据仍可核查。学生反馈由教师审核回复，审核结果不会自动改写知识库。
- **对比实验**：四组检索方案（启用重排序时为五组）、开发/测试划分、原文位置标注校验、Hit@5、MRR、分阶段检索耗时（查询嵌入、BM25、向量查询、融合、重排）；可选回答生成与直接问答基线。支持进度条、逐题结果、失败案例筛选、按题型分层统计、页面内逐题评分与评分 CSV 回导（UTF-8/GBK），并记录评分来源。
- **运行状态**：切换回答模型、设置空闲驻留时间（30 秒至 10 分钟）、手动释放显存，显示实际 GPU 占用。配置写入项目 `.env`，切换回答模型无需重建知识库。

## 演示资料与正式实验

`samples/course.json` 是自编资料源文件，初始化脚本据此生成 20 页 PDF 讲义、5 张 PPTX 实验课件及 120 题标注（24 道开发题、96 道测试题）。**演示材料与问题由项目自编，只用于功能演示与实验流程验证，不能作为论文效果结论。** 系统不预填任何正确率、引用支持率或评分。

手动测试时，用教师账号选择“计算机网络”。在“课程问答”中试问“TCP 三次握手是如何建立连接的？”，可对照[课程讲义第 13 页](samples/计算机网络·课程讲义.pdf#page=13)。也可问“VLAN 的主要作用是什么？”，对照[实验指导第 2 张幻灯片](samples/计算机网络·实验指导.pptx)。如需测试首次上传，先创建一门空课程，再从“课程资料”选择“上传资料”。同一课程已有同名文件时，请使用该行的“上传新版本”。

正式实验使用 [10 份课程资料](samples/real_corpus/)与[独立标注的数据集](samples/real_dataset.json)，格式见《05 测试与实验说明》。[来源清单](samples/real_corpus_sources.json)记录原作者、网址、许可说明、下载日期和 SHA-256。6 份 Markdown 笔记来自 [CyC2018 的 CS-Notes](https://github.com/CyC2018/CS-Notes)，保留原文，采用 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)。另 4 份 PDF 来自上海交通大学和南京邮电大学的教师主页，来源页面未标明许可。

### 查看和复用正式实验结果

正式实验 `66c80207-000b-4fc6-a16e-69e0035ac9b7` 已完成。查看[实验摘要](reports/正式实验摘要.json)，或使用[评分后的导出](reports/raw/66c80207-000b-4fc6-a16e-69e0035ac9b7-scored.json)、[分块消融结果](reports/raw/chunk_ablation_20261209_030040.json)和[评分一致性记录](reports/raw/scoring/66c80207-000b-4fc6-a16e-69e0035ac9b7/agreement.json)重新生成图表、答辩 PPT 和摘要，无需重跑测试集。实验摘要记录了模型的完整摘要值，换机后可据此核对模型版本。

以下命令按需选用。通过接口运行新实验时，请先启动服务并另开终端。

```powershell
. .\scripts\Activate.ps1
# 标注前：按系统解析结果导出逐页文本到 reports/raw/corpus_pages/（查页码、摘原文用）
python -m scripts.dataset_tools dump --corpus samples/real_corpus
# 标注后：离线校验文件名、页码与原文，检查原文是否被分块切断，并输出题型分布
python -m scripts.dataset_tools check --dataset samples/real_dataset.json
# 全部组别的检索 + 回答生成 + 直接问答基线，导出完整 JSON 与评分 CSV 到 reports/raw/
python -m scripts.experiment --course-code <课程代码> --dataset samples/real_dataset.json --split test --generate
# 分块长度消融（300/600/1000，重叠 100），先校验当前参数下重新分块与知识库一致
python -m scripts.chunk_ablation --course-code <课程代码> --dataset samples/real_dataset.json --split test
# 评分回导后（见《05 测试与实验说明》第 5 节），从评分后的导出生成 5 张 300 DPI 图表与 charts_manifest.json（记录输入文件 SHA256）
python -m scripts.generate_charts --experiment reports/raw/<实验ID>-scored.json --ablation reports/raw/chunk_ablation_<时间>.json
# 生成答辩 PPT：结果页的原生图表与数字只读取上述导出文件，讲者备注取自《答辩PPT大纲与口播讲稿.md》
python -m scripts.build_defense_deck --experiment reports/raw/<实验ID>-scored.json --ablation reports/raw/chunk_ablation_<时间>.json
# 汇总 reports/正式实验摘要.json：指标从导出文件复制，记录输入文件 SHA256 与实测运行环境
python -m scripts.experiment_summary --experiment reports/raw/<实验ID>-scored.json --ablation reports/raw/chunk_ablation_<时间>.json --agreement reports/raw/scoring/<实验ID>/agreement.json
# 主观题批改复核：用当前批改逻辑重批已提交练习的主观题，并以交错配对的答案作负对照（只读数据库）
python -m scripts.quiz_grading_check <练习ID或前缀>
```

回答正确性与引用支持在“对比实验”页逐题评分，或导出 CSV 离线填写后回导。每条评分都记录评分人；评分由 AI 辅助完成时必须在评分人中如实注明，并保留人工复核入口。未评分时图表脚本不会绘制回答质量图。

## 配置与开发

复制 `.env.example` 为 `.env` 后按需修改（`Setup.ps1` 会自动复制）。所有路径均相对仓库根目录解析。常用配置：

| 配置项 | 默认值 | 作用 |
| --- | --- | --- |
| `RAGQA_CHAT_MODEL` / `RAGQA_EMBED_MODEL` | qwen2.5:3b / bge-m3 | 回答模型与嵌入模型 |
| `RAGQA_CHUNK_SIZE` / `RAGQA_CHUNK_OVERLAP` | 600 / 100 | 两种分块共用的长度与重叠 |
| `RAGQA_MIN_SIMILARITY` / `RAGQA_BM25_MIN_COVERAGE` | 0.54 / 0.5 | 向量/融合与纯 BM25 模式的拒答门槛；0.54 在真实语料开发集上标定（论文第6.2.3节） |
| `RAGQA_MAX_UPLOAD_MB` | 500 | 单文件上传上限 |
| `RAGQA_OCR_ENABLED` / `RAGQA_OCR_THREADS` | true / 4 | 扫描页 OCR 兜底及其 CPU 线程数 |
| `RAGQA_HISTORY_TURNS` | 3 | 多轮查询改写读取的轮数 |
| `RAGQA_ENABLE_RERANK` / `RAGQA_RERANK_MODEL_DIR` | false / data/models/bge-reranker-base | 可选重排序；目录内需有 ONNX 权重与 tokenizer.json |
| `RAGQA_RERANK_THREADS` | 8 | 重排序 ONNX 推理线程数；混合架构 CPU 上不宜超过性能核数，用满全部逻辑核反而更慢 |
| `RAGQA_QUIZ_BATCH_SIZE` / `RAGQA_QUIZ_MULTI_PARTIAL` | 3 / 0.5 | 每批出题数、多选漏选得分比例 |

更换嵌入模型时必须保持向量维度一致并重新处理资料；已发布索引与当前嵌入模型不一致时，服务会明确报错。

```powershell
# 后端开发服务（单个 worker）
. .\scripts\Activate.ps1
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8010 --reload

# 另一终端：前端开发服务器 http://127.0.0.1:5173，API 代理到 8010
npm --prefix frontend run dev

# 全部后端测试与前端生产构建
.\scripts\Test.ps1
```

依赖由 `pyproject.toml` + `uv.lock` 与 `frontend/package-lock.json` 锁定。`.venv`、`.env`、`data/` 与前端构建产物仅保留在本机。`reports/raw/` 和 `samples/real_corpus/` 已收录本次实验文件，Git 默认忽略这两个目录中后续新增的文件。数据集与原始导出中的来源说明保留实验当时的原文，以便校验哈希值。

## 支持范围与边界

- OCR 只用于文本层缺失的扫描页与纯图片幻灯片，在 CPU 上运行；不理解图表、复杂公式与图片语义，含公式字体或大图的页面会以告警提示人工核查。
- 旧版 `.ppt` 需要本机安装 LibreOffice，否则提示先另存为 `.pptx`。
- 结构分块依据可识别的标题样式、章节编号与页面边界，不承诺恢复任意版式。
- 主观题 AI 批改和实验中的 AI 辅助评分都可能出错，前者仅供学习参考，后者必须标注来源并接受人工复核。
- 部署使用单个 Uvicorn worker，因为 Qdrant Local 对存储目录持有进程文件锁。资料处理、出题批改与实验使用进程内后台任务，服务中断后会被标记为失败或中断，可在页面重试。课程规模扩大后可改用独立的 Qdrant 服务与任务队列。

配套文档：`文档/开发文档/04 系统设计与实现.md`、`05 测试与实验说明.md`、`06 项目验收记录.md`；需求规划见 `00 PRD-v2.0.0 完全体规划.md`。
