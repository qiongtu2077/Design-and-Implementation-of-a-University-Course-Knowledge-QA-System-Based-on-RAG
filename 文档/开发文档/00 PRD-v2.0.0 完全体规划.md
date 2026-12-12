# PRD：知课（ZHIKE）高校课程知识问答系统「完全体」与毕业答辩定稿规划

> **文档用途**：本 PRD 面向通过 Git 协同在其他机器上接手开发、实验、论文整理与答辩 PPT 制作的 AI Agent（或开发团队）。  
> **工作目录**：当前 Git 仓库根目录（文中所有文件路径均相对于仓库根目录 `./`）  
> **基线版本**：v1.0.0（初版验收状态见 [06 项目验收记录.md](文档/开发文档/06%20项目验收记录.md) 与 [验收摘要.json](reports/验收摘要.json)）  
> **目标版本**：v2.0.0（答辩完全体：工程闭环 + 真实课程实验闭环 + 开题/论文/PPT 交付闭环）

---

## 1. 现状诊断与不可破坏约束（Baseline & Invariants）

### 1.1 当前已实现基线（v1.0.0）
- **技术栈**：Vue 3 + Vite（`frontend/`）、FastAPI（`backend/`）、SQLite WAL（`data/ragqa.db`）、Qdrant Local 1024 维余弦向量库（`data/vectors/`）、本地 Ollama（`bge-m3` 嵌入 + `qwen2.5:3b` 生成，100% GPU 推理）。
- **核心能力**：教师/学生双角色鉴权；课程与多版本资料上传/原子发布/失败回滚；PDF/PPTX/TXT/MD 解析与页眉页脚去重；固定分块 vs 结构感知分块；BM25（jieba）+ BGE-M3 + RRF 融合检索；基于 `AnswerPlan` JSON Schema 的要点引用校验与相似度拒答；证据快照持久化；学生反馈与教师审核；模型热切换与显存释放；四组检索对比实验及 JSON/CSV 导出；`pytest` 10 项测试通过。

### 1.2 核心缺口总览（为什么现在只是“初版”）
1. **交互体验缺口**：仅支持单轮同步阻塞问答（实测生成约 12.3s，无流式输出、无多轮追问）；后台解析/实验仅有 4s 粗粒度轮询，无进度条；原文抽屉仅打开 `page_start`，不支持前后翻页与命中片段高亮。
2. **分块与解析深度不足**：`backend/main.py` 存在 `25 MB` 硬限制且整文件读入内存；`backend/parsing.py` 中 `structure` 分块按单页循环并重置 `current` 导致跨页章节断裂；缺少 `.docx`、`.ppt`、PPT 备注/组合图形与扫描件 OCR 兜底，遇到加密、模糊或纯图页缺乏分级错误与局部告警提示；缺少“固定分块 vs 结构分块”可视化对比调试面板。
3. **教学与练习闭环不完整**：缺少课程编辑/删除、师生班级匹配（`班级-课程-学生` 归属关系）与修改密码；缺少基于课程资料的**学生智能刷题与自动批改解析入口**，以及教师端的**班级作答次数、成绩与知识点正确率学情看板**。
4. **实验与人工评分闭环断裂（最关键学术缺口）**：
   - 仅使用自编 20 页 PDF + 5 页 PPTX + 120 题演示集，测试集 `BM25` 与 `融合检索` Hit@5 均达 100%，区分度不足，不能支撑正式论文结论；
   - 生成链路仅跑过 5 道开发题，缺少完整测试集的四组 RAG + 直接问答基线对比；
   - 系统只能导出空白评分 CSV，无法在系统内在线评分、回导 CSV、按问题类型（`category`）分层统计，也缺少检索增强（如 Cross-Encoder 重排序 Rerank）与消融对比图表。
5. **论文与答辩交付物缺失**：`文档/论文文档/` 目前仅有任务书、文献综述、开题报告，缺少论文正文、论文级统计图表及答辩讲解 PPT 与演示视频。

### 1.3 接手 AI 必须遵守的硬性约束
1. **Git 协同与跨机可移植性约束**：
   - **禁止硬编码本机绝对路径**（如 `C:\...`、`D:\...`）：所有路径必须基于 `backend/config.py` 中的 `ROOT` 或仓库相对路径动态解析；
   - **新机器初始化**：`.conda/`、`.env`、`data/`、`frontend/node_modules/`、`frontend/dist/`、`reports/raw/` 均在 `.gitignore` 中不随 Git 同步；首次在协作者机器拉取仓库后，需先执行 `.\scripts\Setup.ps1`（或复制 `.env.example` 为 `.env` 并安装依赖、拉取 Ollama 模型）；
   - **大文件防污染 Git**：收集的外部大体积课件（`samples/real_corpus/`）必须加入 `.gitignore` 避免误提交到 Git 仓库；结构化标注集（`samples/real_dataset.json`）、汇总报告（如 `reports/正式实验摘要.json`、`reports/charts/*.png`）、UI 截图（`reports/ui/*.png`）和论文/PPT 成果正常纳入 Git 协同；
   - **数据库平滑迁移**：SQLite 架构变更必须在 `backend/db.py` 的 `initialize()` 中通过幂等检查（`PRAGMA table_info(...)` + `ALTER TABLE` / `CREATE TABLE IF NOT EXISTS`）实现，确保协作者或原机已有 `data/ragqa.db` 无需删库即可平滑升级。
2. **环境约束**：所有 Python 命令必须先在仓库根目录执行 `. .\scripts\Activate.ps1`（使用项目内 `.conda/envs/RAGQA`，Python 3.11.18）；保持单 Uvicorn worker（Qdrant Local 进程文件锁限制）。
3. **学术诚信红线**：**严禁伪造、硬编码或预填任何实验指标、正确率、引用支持率、耗时或人工评分结果**；所有指标必须由真实系统运行和人工/可复核规则产出，并明确标注数据来源（`provenance`）与数据集/语料 SHA256。
4. **不变量保护**：
   - 继续保留“资料未 `ready` 不发布、更新失败回滚保护、历史问答保留完整证据快照、反馈审核不直接改写知识库”的数据安全边界；
   - 原有 `文档/论文文档/01 任务书-修改论文进度安排.md`、`03 开题报告.md`、`文献综述..md` 保留作为历史归档只读不改；新增的定稿开题报告与论文正文另行输出为独立文件（见第 5 章）。
   - 每次修改后必须保证 `.\scripts\Test.ps1`（`pytest` + `npm run build`）全部通过。

---

## 2. 总体迭代路线与优先级（Milestones）

| 阶段 | 目标 | 核心交付 | 优先级 |
| --- | --- | --- | --- |
| **M1：核心系统完全体** | 补齐流式多轮问答、500MB 解析与水印/OCR 处理、分块预览、班级匹配、智能刷题与批改、实验在线评分与图表 | 后端 API + SQLite 迁移 + Vue 3 前端 + 单元测试 | **P0** |
| **M2：检索增强与可观测性** | 增加 Rerank 可选增强对比组、BM25 边界防护、教师教学统计看板 | `retrieval.py` / `evaluation.py` / 统计页 | **P1** |
| **M3：真实课程实验闭环** | 接入真实课程资料（100+ 页）与独立标注测试集（100–150 题），完成全量生成+人工评分+消融实验+高清图表 | 真实数据集 + `reports/raw/*` + `reports/charts/*` | **P0** |
| **M4：论文、开题报告与答辩 PPT 定稿包** | 输出定稿版开题报告、毕业论文正文、18 页答辩 PPT、口播讲稿、QA 预案与演示材料 | `文档/论文文档/` + `文档/答辩材料/` + PPTX + 截图 | **P0** |

---

## 3. 系统功能详细需求规格（M1 & M2）

### F1.1 流式问答（SSE）与多轮上下文对话【P0】
- **现状问题**：`POST /api/questions` 阻塞等待约 12s；不支持基于上一轮回答继续追问。
- **需求规格**：
  1. **数据库扩展（`backend/db.py`）**：
     - 新增 `conversations` 表：`id TEXT PRIMARY KEY, user_id TEXT NOT NULL, course_id TEXT NOT NULL, title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL`。
     - `questions` 表向后兼容新增字段：`conversation_id TEXT`（可空，兼容单轮历史/实验）、`turn_index INTEGER DEFAULT 1`。
  2. **多轮上下文处理（`backend/qa.py`）**：
     - 接收可选 `conversation_id`；若提供，读取同一会话最近 `N=3` 轮（`question` + 简洁 `answer`）用于**查询改写（Query Contextualization）**或附带对话历史；
     - **核心约束**：检索仍基于改写后的独立检索问句执行，最终 `AnswerPlan` 的 `claims` 引用校验逻辑**保持严格不变**（所有结论仍必须有本轮检索片段 `[number]` 支撑，不因多轮对话放宽幻觉校验）。
  3. **SSE 流式接口（`backend/main.py` & `backend/models.py`）**：
     - 新增 `POST /api/questions/stream`（`text/event-stream`），分阶段推送事件：
       - `event: status` → `{"stage": "retrieving" | "generating" | "validating"}`
       - `event: evidence` → 检索完成即刻推送 `evidence` 列表（前端可先展示证据卡片，消除用户 12s 白等焦虑）
       - `event: delta` → 流式生成文本增量（在保证 `AnswerPlan` JSON 契约下，可流式读取 Ollama `stream=True` JSON 片段并做安全增量提取，或在校验阶段给出结构化结果；若结构化 JSON 流式解析不稳定，至少实现检索完成即时推证据 + 阶段进度 + 最终完整结果 `event: done`）
       - `event: error` → 明确错误信息
     - 保留原 `POST /api/questions` 同步接口供自动化测试和实验脚本调用。
  4. **前端交互（`frontend/src/`）**：
     - 问答区支持左侧/顶部轻量切换“当前对话”与“新建对话”；支持展示多轮消息流，每条回答各自绑定其证据侧栏并支持点选切换查看。
- **验收标准**：首包响应（进入检索/推送证据）< 1.5s；追问代词（如“它和 UDP 相比呢？”）能正确检索上轮主题；原有 `test_generation.py` 与 `test_workflow.py` 全部通过。

---

### F1.2 文档解析增强（500 MB 流式上传 + 跨页结构分块 + OCR 兜底与错误/告警提示）【P0】
- **现状问题**：`upload_document` 硬编码 `25 MB` 上限并一次性读入内存；不支持 `.docx`、旧版 `.ppt`、PPTX 讲者备注与组合形状；遇到扫描件、加密 PDF、极模糊图片或大文件长时向量化阻塞前台问答，缺少分级错误与可观测提示。
- **需求规格**：
  1. **500 MB 大文件流式上传与并发隔离**：
     - `backend/main.py` 将单文件大小上限从 `25 MB` 提升至 **`500 MB`**（可由配置 `MAX_UPLOAD_MB=500` 控制）；
     - 禁止 `await file.read(...)` 一次性加载进内存，改为按 `1 MB` 分块流式读取并写入临时文件，超限时立即中断、删除临时文件并返回明确提示（HTTP 413/422：“文件大小超过 500 MB 上限，请压缩或拆分后上传”）；
     - **并发防阻塞**：后台解析与向量化（`KnowledgeService.process`）每完成一小批（如 4 个 chunk）即释放短时锁或仅在真正调用 `/api/embed` 时加锁，避免大文件长时建索引期间长时间独占 `inference_lock` 卡死前台学生提问。
  2. **多格式与完整内容解析**：
     - **`.docx`**：引入 `python-docx` 解析段落、标题样式（`Heading 1/2/3`）和表格，按字符预算映射页/节号；
     - **`.ppt`（可选自动转换）**：若本机检测到 LibreOffice（`soffice`），自动无头转换为 `.pptx` 后解析；未安装时返回明确可操作提示（“检测到旧版 .ppt 且系统未安装 LibreOffice，请先在 PowerPoint 中另存为 .pptx 后上传”）；
     - **`.pptx` 深化**：递归遍历嵌套组合形状（`GroupShape`），并提取每页讲者备注（`slide.notes_slide`）纳入正文索引。
  3. **扫描件 OCR 兜底、水印过滤与分级错误/告警提示（核心可观测性）**：
     - **水印识别与过滤（针对网上公开课件常见问题）**：
       - **文本层/页眉页脚高频水印清洗**：在现有“页边重复行过滤”基础上，扩展为**全页跨多页高频重复文本块检测**（如跨 `≥50%` 页面出现且字数较短的机构名/网址/下载来源/斜向文本水印层如“仅供学习”“某文库”“课程中心”等），以及 PDF 注释/斜向旋转文本层（`dir != (1, 0)`）的识别与剔除，防止水印污染知识片段与 BM25/向量检索；
       - **图片/扫描页半透明水印降噪**：在触发 OCR 前对图像做轻量预处理（如灰度化、自适应二值化/亮度阈值抑制浅色半透明水印背景），降低背景水印对 OCR 识别率的干扰；并在版本处理信息中记录已过滤的水印文本摘要以便人工核查。
     - **OCR 兜底**：按**页级**检测文本提取质量，当 PDF 单页可提取有效字符过少且含大图时，自动触发本地 OCR（优先接入轻量 `RapidOCR` / `PaddleOCR`，兼容 CPU/GPU）；
     - **硬失败提示（`status='failed'`，不覆盖旧版本，前端明确展示原因与修复建议）**：
       - 加密 / DRM 保护 PDF → `"文档已加密或禁止文本提取，请解除密码/权限保护后重新上传"`；
       - 文件损坏或格式头不合法 → `"文件已损坏或并非有效的 PDF/PPTX/DOCX 文档，请检查原文件"`；
       - 全篇无有效文本且 OCR 后仍无效 / 图像极度模糊（平均识别置信度低于阈值或有效字符不足） → `"未能从文档中识别出清晰可读文本（第 X–Y 页图像过糊或纯插图），建议使用 300 DPI 以上清晰扫描件或文本版 PDF"`。
     - **局部异常告警（`status='ready'` 但写入 `versions.warnings` JSON 数组，前端在资料列表与版本详情展示黄色告警标签）**：
       - 对部分页面识别失败、过糊跳过的页码、或检测到含未解析复杂公式/大图占比高的页码，明确提示例如：`"共 120 页，已成功索引 117 页；第 15、48、92 页图像模糊或含复杂公式图，文本提取不完整，请核查原文"`。
  4. **跨页结构感知分块（`chunk_pages` in `backend/parsing.py`）**：
     - 遍历多页段落时，若下一页首段**非新标题**且当前缓存 `current` 未超过 `size`（如 600 字符）且语义未结束（上页末句未以句号/问号/感叹号/冒号结束，或属于同一列表/章节），允许将跨页段落合并到同一 chunk，并准确记录 `page_start` 与 `page_end`（例如 `page_start=3, page_end=4`）；
     - 保持 `fixed` 策略作为对照组算法完全不变，确保实验对照公平。
- **验收标准**：
  - 上传模拟超 500 MB 文件流式拒收且内存不飙升；
  - 构造加密 PDF、损坏文件、极模糊/空白扫描图测试，均返回对应中文诊断提示且旧版本不受影响；
  - 构造“9 页正常 + 1 页模糊图”的混合 PDF，状态为 `ready` 且 `warnings` 准确指出异常页码；
  - 单元测试验证跨页同章节合并（`page_start=1, page_end=2`）及 `.docx`/PPTX 备注提取全链路通过。

---

### F1.3 原文核查体验升级 & 分块对比调试面板【P0】
- **现状问题**：点击证据卡片只展示 `page_start` 单页纯文本，无高亮、无翻页；答辩演示时无法直观展示“固定分块 vs 结构感知分块”的切分差异。
- **需求规格**：
  1. **原文抽屉升级**：
     - 后端支持 `GET /api/sources/{version_id}/{page}` 返回当前页总数 `total_pages`，前端原文抽屉增加“上一页 / 下一页”翻页按钮；
     - 从证据卡片点进原文时，前端自动高亮该证据片段在原文页中的对应文本（支持忽略空白模糊匹配并自动滚动到高亮位置）。
  2. **教师端“分块对比与检索诊断”视图（答辩加分利器）**：
     - 后端新增 `GET /api/versions/{version_id}/chunks?strategy=fixed|structure`（仅教师可用），返回该版本所有分块及 `heading, page_start, page_end, char_len, text`。
     - 新增 `POST /api/courses/{course_id}/retrieve-debug`（仅教师可用），输入问题后同时返回 `bm25`、`vector`、`hybrid (RRF)` 三路 Top-5 候选分数明细（`keyword_score`、`semantic_score`、`rrf_score`、`rank`），**不调用生成模型**，毫秒级响应。
     - 前端在“课程资料 → 版本详情”或“对比实验 → 检索诊断” Tab 中增加双栏对比视图（左侧固定分块、右侧结构分块），直观展示结构分块如何保留标题边界。
- **验收标准**：答辩现场打开同一份 PDF，教师端 1 秒内可同屏对比固定分块与结构分块的切分边界及同一问题的三路检索打分明细。

---

### F1.4 课程生命周期、班级管理与师生匹配闭环【P0】
- **现状问题**：课程不可编辑/删除；没有班级与师生归属匹配机制，无法按教学班级统计学生练习作答与知识点掌握情况；用户无法修改密码。
- **需求规格**：
  1. **课程管理**：新增 `PATCH /api/courses/{course_id}`（修改名称/简介）与 `DELETE /api/courses/{course_id}`（级联清理资料文件与 Qdrant 向量，保留带快照的历史问答记录或显式确认）。
  2. **班级管理与师生匹配（`backend/db.py` & `backend/main.py`）**：
     - 新增 `classes` 表：`id TEXT PRIMARY KEY, name TEXT NOT NULL, code TEXT UNIQUE NOT NULL, course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE, teacher_id TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL`（支持同一教师在一门课下管理多个授课班级，如“计科2301班”，并拥有唯一班级加入码 `code`）。
     - 新增 `class_members` 表：`id TEXT PRIMARY KEY, class_id TEXT NOT NULL REFERENCES classes(id) ON DELETE CASCADE, student_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, joined_at TEXT NOT NULL, UNIQUE(class_id, student_id)`（并校验同一学生在同一门 `course_id` 下只能加入一个班级，确保按班汇总不重复计数）。
     - **接口**：
       - 教师端：`GET /api/courses/{course_id}/classes`、`POST /api/courses/{course_id}/classes`（创建班级并生成班号）、`DELETE /api/classes/{class_id}`；
       - 学生端：`POST /api/classes/join`（输入班级代码 `code` 加入班级）、`GET /api/classes/my`（查看本人已加入课程及对应班级）。
     - **演示数据与注册兼容**：初始化脚本/启动引导自动为演示课程创建一个默认演示班级（如“计科2301演示班”，`code="CSNET2301"`），并将演示学生 `student` 自动绑定入班；学生注册页支持选填“班级加入码”，进入工作台后也可随时输入班号入班。
  3. **账号安全**：新增 `POST /api/auth/change-password`；登录页/顶栏用户菜单提供修改密码弹窗。

---

### F1.5 后台任务精细化进度 & 实验列表性能优化【P0】
- **现状问题**：`GET /api/experiments` 全量返回每个实验的 `result` 大 JSON（含上百题完整 `messages`）；实验/解析运行中前端看不到具体进度百分比。
- **需求规格**：
  1. `experiments` 表新增 `progress_current INTEGER DEFAULT 0, progress_total INTEGER DEFAULT 0, progress_stage TEXT DEFAULT ''`；`versions` 表同理增加 `progress_current INTEGER DEFAULT 0, progress_total INTEGER DEFAULT 0, warnings TEXT DEFAULT '[]'`。
  2. `GET /api/experiments` 列表接口仅返回摘要字段与各 `group` 的聚合指标（去掉冗长的 `rows` 与 `messages`），新增 `GET /api/experiments/{experiment_id}` 按需获取单次实验详情及逐题结果。
  3. `run_experiment` 每完成 1 个样本/组别更新一次进度；前端在运行中显示动态进度条（如 `正在评测：结构分块 + 融合检索（45 / 96）`）。

---

### F1.6 实验人工评分闭环、多维统计看板与数据可视化【P0】
- **现状问题**：当前只能导出空白 CSV 离线看，无法把人工评分回写系统，前端没有生成阶段指标、题型分层统计和图表。
- **需求规格**：
  1. **在线逐题评阅与 CSV 回导**：
     - 新增 `PATCH /api/experiments/{experiment_id}/scores`：支持教师在页面内逐题查看【问题 / 参考答案 / 原文标注 / 模型回答 / 检索证据 / 是否拒答】，直接打分 `human_correctness`（0/1/2）、`human_citation_support`（0/1/2）、`direct_refused`（针对直接问答基线）及 `human_notes`；
     - 新增 `POST /api/experiments/{experiment_id}/import-scores`：支持上传离线填写好的评分 CSV（按 `group + sample_id` 校验并回写数据库，自动重算聚合指标）。
  2. **自动重算全量实验指标**：
     - 检索阶段：`Hit@5`、`MRR`、`平均检索耗时`；
     - 生成阶段（当评分存在时）：`平均正确性得分 / 满分率（2分占比）`、`引用支持率`、`资料外问题拒答率`、`端到端平均生成耗时`、`平均 Token 消耗`；
     - **按题型（`category`）分层统计**：术语查询、概念解释、知识比较、综合分析、多跳推理、资料外问题分别汇总 Hit@5 / MRR / 正确率；
     - **失败案例（Bad Case）过滤器**：一键筛选 `hit == false` 或 `human_correctness < 2` 或 `human_citation_support < 2` 或资料外未拒答的样本。
  3. **前端图表可视化（使用 Apache ECharts 或轻量 SVG 图表）**：
     - 四组检索对比分组柱状图（Hit@5 & MRR）；
     - 分题型（Category）表现对比雷达图/分组柱状图；
     - RAG vs 直接问答（Direct Baseline）正确率 & 资料外拒答率对比图；
     - 教师端增加“课程教学概览”小看板（累计问答量、拒答占比、高频提问词/问题、待处理反馈数）。

---

### F1.7 学生智能刷题练习、AI 批改解析与教师班级学情看板【P0】
- **业务目标**：在课程问答之外新增“**智能刷题**”学生入口，实现“薄弱知识点选择 → 基于课件 RAG 出题 → 学生作答 → 自动判分与解析 → 班级学情反哺教师”的教学闭环。
- **数据库扩展（`backend/db.py`）**：
  1. `quizzes` 表：`id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), course_id TEXT NOT NULL, class_id TEXT, topic TEXT NOT NULL, knowledge_points TEXT NOT NULL, question_types TEXT NOT NULL, question_count INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('in_progress','graded')), total_score REAL DEFAULT 0, max_score REAL DEFAULT 0, accuracy REAL DEFAULT 0, created_at TEXT NOT NULL, submitted_at TEXT`
  2. `quiz_items` 表：`id TEXT PRIMARY KEY, quiz_id TEXT NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE, seq INTEGER NOT NULL, question_type TEXT NOT NULL CHECK(question_type IN ('single_choice','multiple_choice','short_answer','essay')), knowledge_point TEXT NOT NULL, prompt TEXT NOT NULL, options TEXT NOT NULL DEFAULT '[]', correct_answer TEXT NOT NULL, explanation TEXT NOT NULL, source_evidence TEXT NOT NULL, student_answer TEXT, score REAL DEFAULT 0, max_score REAL NOT NULL, is_correct INTEGER, ai_feedback TEXT NOT NULL DEFAULT ''`
- **需求规格**：
  1. **薄弱点选择与课程知识点抽取（`GET /api/courses/{course_id}/knowledge-points`）**：
     - 后端自动聚合当前课程已就绪版本的 `chunks.heading` 与文档名称，生成可选知识点/章节树供学生勾选；同时支持学生自由输入薄弱主题关键词（如“TCP 拥塞控制与流量控制的区别”）。
  2. **基于课件 RAG 的自定义出题（`POST /api/quizzes/generate`）**：
     - **请求参数**：`course_id`、`knowledge_points: list[str]`（或自定义薄弱点文本）、`question_types: list[Literal["single_choice", "multiple_choice", "short_answer", "essay"]]`（`min_length=1`，支持学生自由单选某一种题型或任意多选组合）、`count: int`（1–20 题，可自定义数量与各题型配比）。
     - **基于课件检索约束**：后端针对所选知识点调用 `KnowledgeService.retrieve` 拉取真实课件片段（必要时按章节 `heading` 精确过滤），使用 Ollama JSON Schema 结构化生成题目；**每道题必须绑定 `source_evidence`（文档名、版本、页码及原文片段），严禁脱离当前课程课件编造超纲题**；当题量较大（如 >3 题）时，后端采用**分批生成**（每次生成 2–3 题，调高 `num_predict`）避免单次输出超长导致 JSON 截断。
     - 每题默认分值可按题型设定（如单选 5 分、多选 5 分、简答 10 分、综合大题 15 分）。
  3. **作答提交与混合自动批改解析（`POST /api/quizzes/{quiz_id}/submit`）**：
     - **客观题（单选 / 多选）**：后端代码**确定性判分**（单选完全匹配得满分；多选完全匹配得满分，错选 0 分，漏选规则可配置），0 延迟准确无误，并展示标准答案、逐项辨析解析及课件原文跳转入口；
     - **主观题（简答题 / 综合大题）**：后端将【题干 + 对应课件检索原文 + 标准采分点 + 学生答案】传给本地大模型，通过 Pydantic JSON Schema 输出：`score`（0 ~ `max_score`）、`is_correct`（0=错误, 1=部分正确, 2=完全正确）、`hit_points`（答对要点）、`missing_points`（遗漏要点）、`analysis`（详细解析与修正示范）；
     - 批改完成后计算本次 `total_score`、`max_score`、`accuracy`，持久化入库，学生端展示成绩总览、错题标记、解析及“点击核对课件原文”抽屉，并支持查看个人历史刷题记录（`GET /api/quizzes`、`GET /api/quizzes/{quiz_id}`）。
  4. **教师端“班级学情看板”（`GET /api/classes/{class_id}/analytics`）**：
     - 教师选择“课程 + 班级”后展示实时聚合统计（仅限本人名下班级）：
       - **班级汇总卡**：班级学生数、总作答次数（已提交练习数）、班级平均分、整体正确率；
       - **各知识点正确率分布（柱状图/排行表）**：按 `quiz_items.knowledge_point` 聚合全班作答总题数、得分率与错题率，高亮标注薄弱知识点；
       - **学生学情明细表**：列出班级内每位学生的作答次数、最近练习时间、累计平均成绩与整体正确率，支持教师点击下钻查看具体学生的答卷与错题详情。
- **验收标准**：
  - 学生既可只选 1 种题型（如纯单选题），也可自由多选组合题型（如单选 + 简答）与自定义数量生成试卷，所有题目均带有效课件 `source_evidence` 且可在前端打开原文核查；
  - 提交作答后，单选/多选判分 100% 精确，主观题返回得分、采分点缺失分析与解析；
  - 学生在演示班级完成 1 次刷题后，教师端切换到对应班级，能准确看到该生作答次数 +1、成绩以及对应知识点正确率实时更新；跨教师/未授权访问其他教师班级学情接口返回 `403`。

---

### F2.1 检索与过滤策略进阶增强（可选第 5 组实验）【P1】
- **需求规格**：
  1. **Cross-Encoder 重排序（Rerank）**：
     - 在 `backend/retrieval.py` 中支持可选重排器（如本地轻量 `bge-reranker-v2-m3` / `BAAI/bge-reranker-base` 或通过配置开关启用），将候选池 Top-20 重排至 Top-5；
     - 若本地环境显存/依赖受限，在 `config.py` 中以开关控制（`enable_rerank: bool = False`），启用后可在实验页作为第 5 组对照 `结构分块 + 融合检索 + 重排序`。
  2. **BM25 纯关键词模式防误答保护**：
     - 在 `qa.py` 中对 BM25 分数或关键词命中覆盖率设置最小门槛（例如问题分词去停用词后的词项命中比例），避免资料外问题在 `bm25` 模式下强行把低相关片段送给大模型产生幻觉。

---

## 4. 真实课程数据与正式实验闭环规范（M3）

> **目的**：彻底解决当前“自编 20 页资料区分度低、无法作为论文正式效果证明”的致命短板。

### D1. 真实课程知识库准备规范
1. **课程选择**：建议围绕《计算机网络》（与现有演示主题一脉相承，无需推翻现有 UI 示例）或导师指定的任一高校专业课。
2. **资料规模**：
   - 至少包含 **3–5 份真实授权教学文档**（如教材核心章节 PDF 80–150 页 + 配套教学 PPTX 60–120 页 + 实验指导书 PDF/DOCX 20–40 页），总页数 ≥ 150 页，总文本片段 ≥ 300 条；
   - 包含真实教学中的跨页定义、公式说明文本、表格、相似术语混淆点（如 TCP 流量控制 vs 拥塞控制、虚电路 vs 数据报、RIP vs OSPF 等）。
3. **数据集规范（`samples/real_dataset.json`）**：
   - 题目总量：**120–150 题**（dev 25–30 题用于调参，test 95–120 题严格盲测）；
   - 题型分布：术语查询（~25%）、概念解释（~25%）、知识比较（~20%）、综合分析/跨页多跳（~15%）、资料外问题（~15%）；
   - 必须通过 `validate_dataset()` 原文精确校验，并在 `provenance` 字段注明真实教材/课件版本及标注说明。

### D1.5 测试语料获取渠道与异常边界样本策略
1. **真实计算机课程实验语料（直接从网上检索公开资源）**：
   - **主渠道（线上公开计算机课程资源）**：由接手 AI 直接在互联网上检索并下载**公开免登录、可直接获取的计算机专业课程课件与教材**（`.pdf` / `.pptx` / `.ppt` / `.docx`），优先中文高校公开计算机课程（如《计算机网络》《操作系统》《数据结构与算法》等高校教师公开主页课件、GitHub/Gitee 开源计算机课程讲义与《Hello 算法》等开源教材），可辅以 MIT OCW / Stanford CS144 / CC-BY 开源计算机网络教材作为跨文档长文本补充，放入 `samples/real_corpus/`（不入 Git）并在 `dataset.json` 的 `provenance` 字段记录原始来源 URL 与许可信息；
   - **带水印公开课件适配**：网上下载的公开课件常带有页边/斜向/半透明背景水印，恰好用于实测验证 `F1.2` 的水印过滤与 OCR 预处理效果；
   - **合规红线**：仅采集公开可访问页面与开源资源，严禁绕过登录墙、付费墙或验证码（CAPTCHA）。
2. **功能/鲁棒性边界测试样本（由脚本确定性合成，避免网络依赖与版权风险）**：
   - 专门用于验证 `F1.2`（500 MB 上限、OCR、加密/模糊拦截、斜向/半透明水印清洗、PPT 备注）的测试文件，由测试脚本（`tests/` 或 `scripts/gen_edge_samples.py`）使用 `pymupdf` / `Pillow` / `python-pptx` 在临时目录动态合成：
     - 加密/禁止提取 PDF、损坏头文件、带斜向文字与半透明背景水印的 PDF/扫描图、低 DPI 高斯模糊扫描 PDF、“部分清晰 + 部分模糊”混合 PDF、带 `GroupShape` 与 `notes_slide` 的复杂 PPTX、以及流式生成的 >500 MB 边界测试包（仅做接口拦截测试，不持久化落盘）。
   - **严格区分**：合成边界样本**只用于软件功能与错误处理验收**，严禁混入论文效果评价实验集。

### D2. 正式实验矩阵与图表生成脚本（`scripts/generate_charts.py`）
接手 AI 需在系统完成且真实数据集就绪后，编写脚本读取 `reports/raw/*.json` 并自动生成 **300 DPI 高清论文/PPT 图表** 到 `reports/charts/`：
1. `fig1_retrieval_comparison.png`：四组（及可选 Rerank 第五组）方案在真实测试集上的 Hit@5 与 MRR 对比柱状图；
2. `fig2_category_breakdown.png`：不同检索策略在各题型（术语/概念/比较/分析）上的 Hit@5 / MRR 分层柱状图（说明混合检索为何优于单一策略）；
3. `fig3_rag_vs_direct.png`：RAG 方案 vs 直接问答基线在“回答正确率、引用支持率、资料外拒答率”上的对比图（用真实人工评分后的 JSON 数据绘制）；
4. `fig4_latency_breakdown.png`：检索耗时（分词/嵌入/向量检索/融合）与生成耗时对比箱线图/堆叠柱状图；
5. `fig5_chunk_sensitivity.png`：参数消融实验图（如 `chunk_size` = 300 / 600 / 1000 对 Hit@5、MRR 及上下文冗余度的影响）。

---

## 5. 开题报告定稿、毕业论文与答辩讲解 PPT 规划（M4）

### 5.1 定稿版开题报告撰写规范（`文档/论文文档/03 开题报告-定稿版.md`）
保留原有初版 `03 开题报告.md` 作为历史存档不覆盖，另行输出一份与 v2.0.0 完全体功能及实验规划完全对齐的**定稿版开题报告**，**严格采用以下 7 部分一级结构**：
1. **一、选题依据、动机**：结合高校课程资料分散、通用大模型幻觉及缺乏可核查出处的痛点，以及课程“学—练—评—教”闭环需求阐述选题依据。
2. **二、研究目的、意义**：阐述系统构建目标（知识库构建、混合检索与引用溯源、智能刷题与学情反馈、对照实验验证）及教学应用、工程实践与成本意义。
3. **三、研究的主要内容、方法**：
   - 主要内容：总体架构与师生班级管理、500 MB 大文档多格式解析与水印/OCR 处理、跨页结构分块、BM25+BGE-M3+RRF 混合检索与流式引用校验、智能出题/AI 批改与班级学情看板、四组检索与直接问答对比实验；
   - 研究方法：文献研究法、软件工程方法、原型验证法、对比实验与案例分析法。
4. **四、研究的重点、难点**：结构恢复与跨页分块、水印与扫描件 OCR 鲁棒性、多轮流式生成与引用防伪造校验、主观题自动批改信度及实验可控性难点与对应措施。
5. **五、研究计划**：对照 `01 任务书-修改论文进度安排.md` 的时间节点列出各阶段研究任务与阶段成果。
6. **六、特色和创新之处**：面向课程文档结构的跨页组织与水印清洗、混合检索适配与实证对比、证据编号与原文强绑定的溯源机制、以及“问答 + 智能刷题 + 班级学情”教学闭环。
7. **七、已经具备的条件和尚需解决的问题**：结合当前已完成环境（Ollama GPU、Qdrant Local、Vue3+FastAPI 基础框架与 `文献综述..md` 文献积累）及后续需落实的真实课程实验与论文定稿工作如实撰写。

### 5.2 毕业论文正文撰写规范（`文档/论文文档/04 毕业论文正文.md`）
严格对照《01 任务书》与《03 开题报告》章节结构输出完整可排版初稿，要求**文中每一个数字、表格、架构描述均与本仓库实际代码与 `reports/` 实验产物 100% 一致**：
- **第 1 章 绪论**：研究背景、高校课程答疑痛点、国内外 RAG 研究现状（衔接 `文献综述..md` 20 篇文献）、研究内容与论文结构。
- **第 2 章 相关技术与理论基础**：RAG 原理、文本分块策略、BM25 与稠密向量（BGE-M3）、RRF 倒数排名融合、FastAPI/Vue3/Qdrant/Ollama 选型依据。
- **第 3 章 系统需求分析**：教师与学生用例分析、功能需求、非功能需求（本地隐私、GPU 显存驻留控制、可溯源性与拒绝幻觉要求）。
- **第 4 章 系统总体与详细设计**：B/S 前后端分离架构图、SQLite ER 图与核心表设计、Qdrant 向量集合与 Payload 设计、双版本原子发布时序图、`AnswerPlan` 结构化引用校验机制。
- **第 5 章 系统实现**：解析与跨页结构分块核心实现、混合检索与多轮流式生成实现、基于课件的智能刷题/AI 批改与班级学情看板实现、前后端界面实机截图展示、GPU 推理与模型热切换实现。
- **第 6 章 系统测试与对比实验分析**：功能测试用例表（含权限隔离、失败回滚、拒答测试）、真实课程四组检索对比实验、生成质量人工评分对比（RAG vs Direct）、典型失败案例（Bad Case）分析与局限性讨论。
- **第 7 章 总结与展望**：工作总结、系统局限（OCR/复杂公式/单机扩展）、未来展望。

### 5.3 答辩讲解 PPT「最终定稿」逐页 PRD（18 页标准结构）
要求接手 AI 产出两份材料：
1. `文档/答辩材料/答辩PPT大纲与口播讲稿.md`（含逐页排版建议、图表引用路径、每页 60–90 秒口播讲稿、评委 QA 预案）；
2. 使用 `python-pptx` 脚本生成高颜值初版 PPTX（`文档/答辩材料/知课-毕业答辩汇报.pptx`，16:9 宽屏，统一沿用“知课”学术视觉配色：深墨蓝/暖米白/青铜绿高亮，避免大段纯文字堆积）。

#### 18 页答辩 PPT 精确结构定义：
| 页码 | 页面类型 | 核心断言式标题（示例） | 视觉内容与必放素材 | 建议时长 |
| --- | --- | --- | --- | --- |
| **P1** | 封面页 | 基于检索增强生成的高校课程知识问答系统设计与实现 | 论文题目、答辩人、导师、学院、日期、知课 LOGO | 15s |
| **P2** | 痛点与动机 | 通用大模型在课程答疑中存在“幻觉”与“出处缺失”两大难题 | 对比图：教材分散+重复答疑 vs 通用 LLM 无依据编造 | 40s |
| **P3** | 研究目标与思路 | 构建“解析—混合检索—引用校验—对比实验”完整闭环 | 1 张顶层技术路线总图（4 大阶段闭环） | 35s |
| **P4** | 总体技术架构 | 前后端分离 + 本地隐私推理架构（Vue 3 + FastAPI + Qdrant + Ollama） | 高清系统架构图 + 模型/硬件环境指标卡（RTX 4060 / 100% GPU） | 45s |
| **P5** | 核心设计一：文档解析与跨页结构分块 | 保留章节与页面边界的结构感知分块，减少上下文断裂 | 固定分块 vs 结构分块对比示意图（系统“分块对比视图”实机截图） | 50s |
| **P6** | 核心设计二：双策略索引与原子版本发布 | 更新失败自动回滚保护，确保在线检索“零脏读” | 状态流转图（queued → processing → ready/failed + 原子切换） | 40s |
| **P7** | 核心设计三：BM25 + BGE-M3 混合检索 | RRF 倒数排名融合兼顾术语精确匹配与语义泛化 | RRF 公式框 + 检索诊断分数对比截图 | 45s |
| **P8** | 核心设计四：结构化引用校验与安全拒答 | 单一 `AnswerPlan` 契约消除幻觉编号，证据不足明确拒答 | 时序图/数据流图：证据预算 → JSON Schema → 编号校验 → 拒答兜底 | 50s |
| **P9** | 系统界面与核心功能演示 | 知课（ZHIKE）工作台：从资料管理到引用溯源的一站式体验 | 拼图/实机界面：问答溯源页 + 原文高亮抽屉 + 多轮追问 | 45s |
| **P10** | 工程扩展：智能刷题、班级学情与 GPU 控制 | 课件 RAG 驱动“学-练-评-教”闭环 + 显存按需释放 | 界面截图：学生刷题与 AI 解析页 + 教师班级知识点正确率看板 + GPU 监控 | 45s |
| **P11** | **现场/录屏演示页** | 系统完整流程实机演示（视频兜底） | 嵌入 90 秒核心流程高清录屏（上传→问答溯源→拒答→实验） | 90s |
| **P12** | 实验设计与评测体系 | 基于真实课程 150 题与双维度人工评分，控制变量公平对照 | 实验数据集构成饼图/表格 + 评分标准表（0/1/2 分） | 40s |
| **P13** | 实验结果一：检索性能对比 | 结构分块 + RRF 融合在 Hit@5 与 MRR 上全面优于单一基线 | `fig1_retrieval_comparison.png`（放大核心提升百分点） | 50s |
| **P14** | 实验结果二：分题型表现洞察 | BM25 擅长术语直查，语义检索擅长概念泛化，融合实现互补 | `fig2_category_breakdown.png`（4 类题型对照柱状图） | 45s |
| **P15** | 实验结果三：生成质量与直接问答对比 | 接入 RAG 后引用支持率大幅提升，资料外问题拒答准确 | `fig3_rag_vs_direct.png` + 典型正反 Case 对比卡 | 50s |
| **P16** | 消融实验与失败案例剖析 | 分块长度敏感性分析与系统当前典型失败原因 | `fig5_chunk_sensitivity.png` + 1 个真实 Bad Case 剖析 | 45s |
| **P17** | 总结与系统局限性 | 已完成全链路软件与实验验证，明确工程适用边界 | 3 点总结 + 3 点局限（扫描件 OCR、复杂公式、单机锁）及改进方向 | 35s |
| **P18** | 致谢与答辩提问 | 感谢各位老师聆听，请批评指正！ | 简洁致谢页（可附项目仓库结构二维码/关键统计摘要） | 10s |

### 5.4 答辩高频提问（QA）预案要求
在 `文档/答辩材料/答辩QA预案.md` 中至少覆盖以下 8 个必考追问的严谨回答（基于真实代码事实）：
1. 为什么采用 RRF 倒数排名融合，而不是直接把 BM25 分数和余弦相似度加权相加？（量纲不可比、分布差异大、无需调参归一化）
2. 大模型怎么防止“自己编造 `[1][2]` 引用编号”？（`AnswerPlan` 单一数据结构 + 后端强校验子集关系 `declared <= allowed` + `inline <= declared`，且页码由后端映射，不让模型手写页码）
3. 资料更新失败或正在向量化时，学生提问会不会检索到一半数据？（Qdrant 写入后通过 SQLite `documents.current_version` 单事务原子切换发布，旧版不受影响）
4. 为什么不用云端 GPT API 而选择本地 Ollama + 3B 模型？（高校教学资料隐私安全、零边际调用成本、8GB 笔记本显存可 100% GPU 运行，且架构支持无缝切换 7B/其他模型）
5. 学生提交“回答有误”的反馈后，为什么不直接微调模型或自动修改知识库？（防止错误/恶意反馈污染可信教学数据源，坚持“教师审核 → 修订原资料并发布新版本”的治理边界）
6. 为什么需要用持久化向量缓存和单个 Uvicorn worker？（避免重复嵌入算力浪费且严格用 `model_digest + text` 做键防模型变更错乱；Qdrant Local 对目录持有文件锁，扩展多并发可迁移独立 Qdrant 服务）
7. 实验结果是如何避免“自编题目过拟合”和“不同分块算法口径不一致”的？（采用真实授权教材+独立测试集；标注定位到`文档名 + 原始页码 + 原文短语`，跨分块共享同一客观标注口径）
8. 如果现场文档包含大量扫描图片或数学公式怎么办？（当前文本提取明确检测并拒收纯扫描件，避免静默丢信息；后续可扩展 PaddleOCR/MinerU 多模态文档解析管线）

---

## 6. 交付验收清单（Definition of Done）

接手 AI 完成全部工作后，需按以下清单逐项核验并通过：
1. **自动化测试**：`.\scripts\Test.ps1` 全绿（含新增的多轮对话、SSE、500MB/水印/OCR/跨页分块、课程与班级匹配、智能出题与自动批改、班级学情统计、评分回导、权限边界单元测试）。
2. **代码与文档一致性**：`README.md` 与 `文档/开发文档/04 系统设计与实现.md`、`05 测试与实验说明.md` 同步更新至 v2.0.0。
3. **真实实验资产**：`reports/raw/` 下存有真实课程数据集的完整检索+生成实验 JSON 及人工评分后 CSV；`reports/charts/` 下存有 5 张 300 DPI 高清图表。
4. **UI 实机截图**：`reports/ui/` 下更新为 v2.0.0 桌面端与移动端清晰截图（含多轮问答、原文高亮、分块对照、实验图表、运行状态）。
5. **论文与答辩定稿套件**：`文档/论文文档/03 开题报告-定稿版.md`（严格含指定 7 大结构）、`文档/论文文档/04 毕业论文正文.md`、`文档/答辩材料/知课-毕业答辩汇报.pptx`、`文档/答辩材料/答辩PPT大纲与口播讲稿.md`、`文档/答辩材料/答辩QA预案.md` 齐全且数据与实验报告完全一致。
