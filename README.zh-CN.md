# RSIGames-QualityBench

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Benchmark](https://img.shields.io/badge/Spec-GameBenchmark_v3.4-0ea5e9.svg)](docs/RUBRIC_SPEC.md)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](requirements.txt)
[![Hugging Face](https://img.shields.io/badge/Hugging_Face-Gameplay_Feedback_Dataset-ffd21e.svg)](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training)

[English](README.md) | **简体中文** | [系统架构](docs/ARCHITECTURE.md) | [量表规范](docs/RUBRIC_SPEC.md) | [玩法反馈预测器](docs/FEEDBACK_PREDICTOR.md)

**RSIGames-QualityBench** 是一个面向 **AI 生成游戏** 的开源质量评测框架。我们把游戏行业长期积累的制作与策划经验，落到了实机游玩和底层观测里——从工程底座、品类玩法到视听体验，用真实的运行证据来回答一个简单的问题：**这款 AI 生成的游戏，到底好不好玩、靠不靠谱。**

---

## 最新动态

- **[2026-12]** 开源 **RSIGames-QualityBench v3.4** 框架首版（不含实验跑数），提供完整的双轨试玩代码、动态品类量表、Schema 与证据校验工具。
- **[2026-12]** 配套 **玩法反馈数据集** 已上线 Hugging Face：[maggieliu696/gameplay-feedback-training](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training)（持续迭代中）。
- **[即将上线]** 配套评估脚本（`feedback_predictor/`）与完整的实测评测结果报告。

---

## 为什么要做这个基准

随着 AI 多模态与空间理解能力的快速发展，画面精美的 AI 生成游戏正在大批涌现。然而与 3A 级别的视觉表现不匹配的是，这些作品大多在玩法设计、手感打磨、关卡设计以及底层工程稳定性等方面表现欠佳。

面对这种明显的质量落差，行业里一直缺少一套专门针对 **AI 生成游戏** 的全面评测基准：传统基准大多只看“能不能通关”，很难衡量玩法深度与视听体验；而直接让大模型看图打分，又很容易脱离实机运行证据产生幻觉。

为此，我们设计了 **RSIGames-QualityBench**。它把一线游戏制作和策划的经验拆解成可核验的评测标准，并靠三套核心机制让结果既懂游戏、又站得住脚：

1. **黑盒 / 白盒双轨评测**
   有可读源码的游戏，自动接入白盒控制层做深度实玩；只有打包混淆或 WASM 产物的游戏，则在无网隔离环境里纯靠画面和键鼠完成黑盒试玩。两套流程按源码是否可读自动分流，白盒层只读状态、走合法键鼠输入，不改任何游戏数值。
2. **动态多品类 100 分量表**
   不拿同一套死板标准硬套所有游戏。评测拆分为工程底座（20 分）、品类玩法（40 分）和视听体验（40 分），其中玩法部分覆盖 9 大品类及通用兜底，支持跨界混合加权。不设“一票否决”，实测覆盖达标后按固定档位给出可复算的分数。
3. **以实机证据为准的审计**
   每一条评价都必须对应真实的实机截图或底层运行数据，不凭空打分。如果某个后期内容是因为 AI 自身操作受限没打到，会如实记在 `ai_limitations` 里，不会把 AI 的短板算成游戏的设计缺陷。

```mermaid
flowchart TD
    URL["待测游戏链接 / 源码仓库"] --> DET["源码可读性探测 + 首屏初印象抓拍\n(src/detect_track.py)"]

    subgraph L1["底层观测与回放记录 (src/gb_session.py)"]
        PROBE["硬件 GPU · 加载耗时 · 帧率与延迟\n双通道音频 · 报错与多端布局"]
        LOG["操作日志 trace.jsonl + 关键帧连拍"]
    end

    DET -->|"打包混淆 / WASM"| TA["Track A · 黑盒试玩\n无网隔离 + 仅靠截图与键鼠"]
    DET -->|"可读源码"| TB_GEN["Track B · 自动适配工厂\n(src/adapter_factory.py)"]

    TB_GEN --> TB_CHK{"30 秒四项自检\n进局 / 状态 / 操作 / 推进"}
    TB_CHK -->|"通过"| TB_RUN["白盒控制层实玩\n(src/rsi_web_host.py)"]
    TB_CHK -->|"未过（最多自修 2 轮）"| TB_GEN
    TB_CHK -->|"降级"| TA

    TA <--> L1
    TB_RUN <--> L1

    L1 --> REV["独立只读盲评\n绑定实机证据 + 动态匹配品类"]
    REV --> SCORE["确定性算分 (src/scorer.py)\n& 证据校验 (src/audit_v3.py)"]
    SCORE --> OUT["结构化输出\nresult.json · report.html · report.md · report_card.json"]
```

---

## 为什么 AI 能评测“好玩”，我们是怎么做的

很多人第一反应会问：“好玩”这么主观，AI 怎么能评得准？

关键在于，我们并没有让 AI 凭感觉去猜“玩家会不会喜欢”，而是把“好玩”拆成了两层：**底层可验证的设计支撑**，以及**上层主观的偏好口碑**。

决定一款游戏好不好玩的，绝大多数其实并不是玄学，而是大量可观测的基本功——前 30 秒看不看得懂怎么玩、操作跟不跟手、敌人攻击前有没有合理预警、不同策略有没有真实收益、节奏是不是张弛有度、视听反馈到不到位。基本功漏洞百出的游戏几乎不可能好玩，而这些设计支撑，恰恰是可以被拆解、被观测、被复核的。至于更偏主观的玩家口碑倾向，则交由配套的 **玩法反馈预测器**（基于真实玩家评论训练）在设计阶段做互补判断。

具体到实现上，我们分三步把“主观体验”落成了可复现的实机评测：

- **把行业经验拆成具体问题**：不问模型“这游戏好不好玩”，而是把游戏制作与策划 know-how 拆成 9 大品类的具体检查项，每项都有清晰的观察点，避免笼统打分。
- **让 AI 真正下场去玩**：不靠静态看图或读代码“云评测”，而是让 AI 在真实浏览器里操作、试错、重开，同时采集帧率、延迟、音频和报错等底层信号。
- **用实机证据锁死评分**：每一条结论都必须对应真实截图或底层运行数据，校验通过后再按固定公式算分；没打到的后期内容如实记入 `ai_limitations`，不把 AI 的局限算到游戏头上。

---

## 怎么打分

总分 100 分，按三个维度拆开来看：

| 维度 | 分值 | 关注什么 |
|---|---:|---|
| **工程底座（`E`）** | **20 分** | 加载快不快、操作跟不跟手、帧率稳不稳、有没有报错、不同屏幕会不会裁切、重开干不干净（`E1–E5`） |
| **品类玩法（`B`）** | **40 分** | 按游戏实际类型动态匹配 1–3 个品类加权打分（单项占比 ≥ 20%），每类含 4 项基础玩法与 4 项深度设计 |
| **视听体验（`X`）** | **40 分** | 新手 30 秒能不能上手、画面可读性、交互反馈与爽感、音效、预警公平感、节奏张弛、成长正反馈和重玩吸引力（`X1–X8`） |

目前已覆盖 **9 大专项品类 + 通用兜底**：
`射击` · `动作平台与街机` · `肉鸽构筑与生存` · `竞速与物理运动` · `策略与塔防` · `卡牌与回合对战` · `模拟经营与建造` · `益智与逻辑解谜` · `叙事冒险与推理` · `通用实验设计`

完整的逐项标准和算分公式见 [rubrics/rubric_v3.json](rubrics/rubric_v3.json) 与 [docs/RUBRIC_SPEC.md](docs/RUBRIC_SPEC.md)。

---

## 评测产出长什么样

跑完一款游戏后，系统会生成结构化、可复查的 `result.json`（以下为格式示意）：

```json
{
  "slug": "example-web-game",
  "track": "whitebox_rsi",
  "status": "SCORED",
  "total_score": 82,
  "coverage_pct": 96.0,
  "modules": { "engineering": 17.6, "genre_special": 31.3, "experience": 33.1 },
  "genre_routing": [
    { "genre": "action_platformer", "weight": 0.65 },
    { "genre": "racing_sports", "weight": 0.35 }
  ],
  "sample_item": {
    "id": "E3",
    "grade": 4,
    "refs": ["probe:raf_fps", "probe:frame_p95_ms", "04_gameplay_burst.png"],
    "evidence": "已核验硬件 Metal GPU；实玩中位帧率 60+ FPS，P95 帧间隔低于 16ms。"
  },
  "ai_limitations": ["在 65 秒单局时长内未触达后期 Boss 阶段。"],
  "audit": { "refs_missing": 0, "gpu_renderer_verified": true }
}
```

---

## 快速上手

### 1. 安装依赖

```bash
git clone https://github.com/Coolnextai/RSIGames-QualityBench.git
cd RSIGames-QualityBench

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

### 2. 配置模型与环境

- 自动化试玩和盲评使用可配置的 CLI 模型后端（默认读取 `PATH` 中的 `codex`，也可通过 `QUALITYBENCH_PYTHON` 指定 Python 环境）。
- 运行时通过 `--model <model-id>` 即可切换评审模型。
- 如果需要把采集帧压成 MP4 录像，本地安装 `ffmpeg` 即可。

### 3. 本地校验与试跑

```bash
# 离线检查代码语法和量表加载（不需要 API Key 或浏览器）
python3 -m py_compile src/*.py
PYTHONPATH=src python3 -c "import scorer; print('已加载品类数:', len(scorer.RUBRIC['genres']))"

# 复制样例配置，填入你想测的游戏链接
cp examples/games_catalog.example.json games_catalog.json

# 启动统一 v3.4 评测流程
python3 src/run_v34.py --slug example-web-game --model <your-model-id>
```

---

## 配套子模块：玩法反馈预测器

**QualityBench** 测的是已经做出来的可玩版本，而配套子项目 **玩法反馈预测器（Gameplay Feedback Predictor）** 更靠前一步——在真正动手开发或组织真人试玩之前，帮团队提前判断方案的体验取舍。

给它同一款游戏的两张中性「设计卡」（只写局面、目标、操作和限制，不写主观评价），它会在 **10 项玩家体验维度**（5 项乐趣来源 + 5 项体验问题）上分别预测哪一版更容易被玩家提到，而不强行揉成一个单一的“好玩分”。

后续方法文档、Schema、计分脚本与脱敏示例会放在 `feedback_predictor/` 目录中；审核通过的结构化数据集已托管在 Hugging Face：[maggieliu696/gameplay-feedback-training](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training)。详情见 [docs/FEEDBACK_PREDICTOR.md](docs/FEEDBACK_PREDICTOR.md)。

---

## 文档索引

| 文档 | 说明 |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 双轨分流、底层探针、白盒自动适配与证据校验的完整设计 |
| [docs/RUBRIC_SPEC.md](docs/RUBRIC_SPEC.md) | 100 分动态量表、分档曲线、跨界加权公式与覆盖门槛 |
| [docs/FEEDBACK_PREDICTOR.md](docs/FEEDBACK_PREDICTOR.md) | 玩法反馈预测器介绍与 GitHub / Hugging Face 协作方式 |
| [schemas/](schemas/) | 动作、盲评结果与前端评分卡的 JSON Schema |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 参与贡献与白盒适配器合规说明 |

---

## 路线图

- [x] **v3.4 框架首版**：开源双轨试玩、底层探针、动态 `9 + 1` 量表、算分与证据审计。
- [ ] **玩法反馈预测器合入**：上线 `feedback_predictor/` 评测代码并持续迭代 [Hugging Face 数据集](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training)。
- [ ] **实验结果与公开榜单**：发布经审计的多游戏实测报告与校准分析。
- [ ] **工程打包**：补充 `pyproject.toml` 与 Docker 运行环境。

---

## 边界与局限

- **实机可验证质量 ≠ 真人长期留存**：这个基准评估的是工程稳定性、玩法设计与视听反馈，不能替代真实玩家的长期留存测试。
- **把 AI 的短板和游戏分开**：AI 自己操作不好或没打到后期的内容，统一记录在 `ai_limitations` 里，不扣游戏的设计分。
- **硬件环境会影响性能项**：加载速度和帧率受宿主机 GPU 与网络影响，因此每份报告都会记下 `gpu_renderer`，避免无头软渲染带来的假卡顿。

---

## 引用

如果在研究或评测中使用了 **RSIGames-QualityBench**，欢迎引用：

```bibtex
@software{coolnextai2026rsigames_qualitybench,
  title   = {RSIGames-QualityBench: Evidence-Grounded Web Game Quality Evaluation Framework},
  author  = {Coolnextai},
  year    = {2026},
  version = {3.4.0},
  url     = {https://github.com/Coolnextai/RSIGames-QualityBench},
  license = {Apache-2.0}
}
```

---

## 开源协议

本项目基于 **Apache License 2.0** 协议开源，详见 [LICENSE](LICENSE)。
