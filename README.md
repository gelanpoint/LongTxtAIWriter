# LongTxtAIWriter · NovelWriter V1 Reborn Studio

从早期单轮循环续写工具全面进化而来的**长篇网文/小说 AI 协作工作室**。基于 FastAPI + 原生 Web Studio（支持桌面端与手机端阅读/写作），内置**分镜细纲规划、逐段续写 KV 缓存复用、上下文感知长尾随机词库、段间自动微创手术、多轮 Prose-as-Code 精修 Agent** 以及**可排序上下文积木块系统**。

---

## 核心特性

### 1. 分镜细纲 → 逐段续写 + Prompt Cache 复用
- **结构化分镜细纲**：先生成分段大纲（标题、情节、出场角色、目标字数、关键细节），支持实时流式查看思考与撰写状态，也可手动编辑后开写。
- **逐段自动续写 & 断点续写**：按分镜逐段写作，自动带入前文上下文（可配置带入字数或全章带入），采用仅追加（append-only）多轮会话结构最大化复用模型端 KV Prompt Cache；支持随时**秒级停止**及中途失败后的**断点续写**。
- **后台独立任务**：写作与精修任务在服务端后台线程运行，浏览器刷新或手机切后台不会中断。

### 2. 上下文感知长尾词库 & 随机种子系统
- **细纲阶段 / 正文阶段独立开关**：支持「提前预造预览」与「逐段实时现造（推荐：结合当前最新前文现造词库 → 跳过头部高频俗词 → 按随机种子抽签 → 注入写作）」。
- **打破套路与趋同**：内置多种焦距预设（生活细节、剧情变数、感官张力等），并支持自定义词库提示词、独立词库模型与独立思考强度。

### 3. 静态 ProseLinter + 段间自动手术 + Prose-as-Code 深度精修 Agent
- **0 Token 静态体检（`core/prose_linter.py`）**：自动扫描多余破折号、AI 否定转折套句（`不是…而是` / `与其说…不如说` / `看似…实则` 等）、停顿读秒（`沉默了两秒`）、高频 AI 生理/情绪烂梗、重复密度、砖头段与未闭合引号。
- **段间自动手术（`off` / `fast` / `deep`）**：每段写完、写入下一段前文上下文之前原地清洗当前段，不回改旧段，兼顾**切断 AI 味跨段传染**与 **KV 缓存复用**：
  - `off`：关闭段间手术
  - `fast`：段间极速微创洗稿（低耗时快速清零静态 Lint）
  - `deep`：段间深度 Code Harness 精修（结合全部启用的积木块做语义级润色）
- **完整 Prose-as-Code 手术 Agent（`core/code_harness.py`）**：将正文（`manuscript.md` 稳定段落槽位 `P0..Pn`）、积木块（`blocks/*.md`）、细纲、用户输入、人工批注与实时体检报告挂载为虚拟工作区，Agent 可自主 `grep_search` / `read_paragraphs` / `edit_manuscript` / `split_paragraph` / `revert_paragraph` / `view_diff` / `submit_surgery`；支持**流式进度汇报、可折叠 Diff 卡片、逐条接受/拒绝、以及手术完成后多轮追问续聊**。

### 4. 可排序上下文积木块（Context Blocks）
- 内置 6 份打磨好的通用中文小说写作规范模板（位于 `workspace/blocks/`）：
  - `04_anti_ai_rules.md`：自然文笔、去八股、去声述标签与一米外可见动作判准
  - `05_qidian_rubric.md`：长篇网文节奏、钩子与情绪兑现标准
  - `06_natural_dialogue.md`：去电报体与生活化自然对白规范
  - `07_style_register.md`：现代白话与去翻译腔语体校准
  - `08_anti_overlord.md`：防霸总与角色自主边界约束
  - `09_narrative_craft.md`：动笔前内部核对清单（局势底账、信息黑箱、活人反事实校验、镜头推进）
- 支持界面开关、实时编辑、新建自定义积木块以及**拖拽 / 上下移调整注入顺序**。

### 5. 全槽位独立模型配置 & 多端阅读体验
- **四槽位独立路由**：`正文写作`、`细纲/诊断`、`手术精修`、`长尾词库` 均支持全量模型列表搜索、独立模型选择、独立思考强度（`auto / none / low / medium / high`）以及独立流式/非流式开关。
- **桌面端 + 手机端深度适配**：支持编辑模式、精读批注模式、纯享模式与**沉浸阅读模式**（防误触、横向翻页/点击/滑动/音量键翻页、明暗主题与字体字号调节）。
- **局域网 / Tailscale 远程访问与多租户口令隔离**：可通过环境变量启用主口令与管理员二级密码，并支持在管理面板分发独立子口令（历史章节、积木块与额度相互隔离）。

---

## 快速开始

### 1. 环境准备
需要 **Python 3.10+**。安装依赖：

```bash
pip install -r requirements.txt
```

### 2. 配置 `.env`
复制示例配置并填入你的 OpenAI 兼容接口地址与 API Key：

```bash
cp .env.example .env
```

编辑 `.env`：
```env
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_API_KEY=sk-your-api-key-here
OPENAI_MODEL=deepseek-v4-pro-0813
```

### 3. 启动 Web Studio

```bash
python web_server.py --host 0.0.0.0 --port 10086
```

启动后浏览器访问 `http://127.0.0.1:10086` 即可使用（或运行 `launch_ui.bat` / `python launch_ui.py`）。

---

## 项目结构

```text
.
├── web_server.py              # FastAPI 后端服务、后台写作/手术任务、多租户认证与静态托管
├── launch_ui.py / .bat        # 一键启动器（支持桌面窗口或浏览器打开）
├── run_v1.py                  # CLI 管线入口
├── core/
│   ├── llm_client.py          # OpenAI 兼容流式/非流式客户端、推理参数与工具调用封装
│   ├── planner.py             # 结构化分镜细纲规划器
│   ├── pipeline.py            # 逐段续写与 KV Cache 复用核心管线
│   ├── keyword_bank.py        # 上下文感知长尾词库生成与随机种子采样器
│   ├── prose_linter.py        # 0 Token 静态文风体检器
│   ├── prose_harness.py       # 并行极速微创洗稿器
│   ├── code_harness.py        # 状态化多轮 Prose-as-Code 深度精修 Agent
│   └── context_blocks.py      # 可排序上下文积木块管理器
├── web/
│   ├── index.html             # 单页 Studio 与移动端阅读器界面
│   ├── app.js                 # 前端交互、SSE/轮询同步、批注与 Diff 审阅
│   └── style.css              # 桌面/移动端与明暗主题样式
├── workspace/blocks/          # 默认内置写作规范积木块模板
├── config/                    # 默认配置模板
├── tests/                     # 单元与回归测试 (`pytest -q`)
├── api/ function/ ui/ utils/  # 保留的早期 PyQt5 桌面版兼容模块 (`main.py`)
├── .env.example               # 环境变量配置示例
└── requirements.txt           # Python 依赖清单
```

---

## 运行测试

```bash
pytest -q tests/test_v1_harness.py
```

## 许可证

MIT License
