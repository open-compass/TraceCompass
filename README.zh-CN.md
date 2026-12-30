<div align="center">

<!-- Logo：存放在仓库的 assets/logo.png，或使用外部链接 -->
<img src="docs/images/logo.png" alt="Project Logo" width="320"/>

<!-- 项目名称 -->
<!-- <h1>TraceCompass</h1> -->

<!-- 一句话简介 -->
<!-- <p><em>面向 AI 智能体执行轨迹的循证诊断工具。</em></p> -->

<!-- 徽章：arXiv / License / Python 等 -->
<p>
  <!-- arXiv 徽章 -->
  <a href="https://arxiv.org/abs/XXXX.XXXXX">
    <img src="https://img.shields.io/badge/arXiv-XXXX.XXXXX-b31b1b.svg" alt="Report"/>
  </a>
  <!-- License 徽章 -->
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-Apache%20License%202.0-blue" alt="License"/>
  </a>
  <!-- Python 版本 -->
  <img src="https://img.shields.io/badge/python-3.12%2B-blue.svg" alt="Python"/>
  <!-- GitHub Stars（可选，替换 owner/repo） -->
  <!-- <a href="https://github.com/OWNER/REPO">
    <img src="https://img.shields.io/github/stars/OWNER/REPO?style=social" alt="Stars"/>
  </a> -->
</p>

</div>

<!-- [快速开始](docs/quickstart.md) · -->
<!-- [文档](docs/README.md) · -->
<!-- [English](README.md) -->

<p align="center">
  <a href="https://github.com/JiaQiSJTU/TraceCompass/blob/master/docs/quickstart.md">快速开始</a> ·
  <a href="docs/input-formats.md">输入格式</a> ·
  <a href="https://github.com/JiaQiSJTU/TraceCompass/blob/master/docs/README.md">文档</a> ·
  <a href="https://github.com/JiaQiSJTU/TraceCompass/blob/master/README.md">English</a>
</p>

当前的大语言模型（LLM）智能体基准测试仍高度以结果为导向，将多轮执行轨迹压缩为单一标量分数，这不仅掩盖了失败运行的崩溃原因，也隐藏了成功轨迹中潜藏的错误行为。与此同时，现有的错误分类方法大多局限于狭窄场景，且定义零散、缺乏统一标准。TraceCompass 提出了一个开源的、面向生命周期的结构化分类体系，包含跨越 **5 个执行阶段**、**23 个操作维度**的 **66 种行为错误类型**，并配备涵盖 **模型（model）、执行框架（harness）、工具（tool）、环境（environment）、评分器（grader）和所有者（owner）** 的六维故障归因机制。每种错误类型均以结构化规范的形式组织，明确界定了其正向证据、排除条件、最相近替代项及所需输入，为跨成功与失败轨迹表征智能体错误行为提供了统一参考。

你可以使用命令行工具（CLI）进行批量分析、在本地浏览分析结果，并导出独立的 HTML 报告。

> [!NOTE]
> 本仓库仍在持续建设中。


## 核心功能

- 支持分析单条轨迹，或批量分析 JSON / JSONL 文件。
- 查看带有步骤引用与支撑证据的分析结论。
- 无需重新运行分析，即可在本地 Web 界面中审阅已保存的结果。
- 导出 HTML 报告，并可通过浏览器将其保存为 PDF。
- 通过轻量级 Skill 在智能体中直接调用同一套分析器。

## 支持的轨迹格式

| 格式 | 支持的输入 | 分析方式 |
| --- | --- | --- |
| [`ACTF`](docs/input-formats.md#actf) | [AgentCompass](https://github.com/open-compass/AgentCompass) 中包含 `trajectory.steps` 的任务记录或单次尝试记录 | 直接用 `trajectory-analyzer` 分析。 |
| [`ATIF`](docs/input-formats.md#atif) | [Harbor](https://github.com/harbor-framework/harbor) 的 `ATIF-v1.0` 至 `ATIF-v1.8` 轨迹 | 先用 `trajectory-convert-atif` 转换。 |
| [`AgentDiagnose`](docs/input-formats.md#agentdiagnose) | 包含 `objective` 和 `actions` 的[标准化 JSON](https://github.com/oootttyyy/AgentDiagnose) | 先用 `trajectory-convert-agentdiagnose` 转换。 |
| [`messages`](docs/input-formats.md#messages) | `JSON` 或 `JSONL` 中的 [OpenAI 风格对话](src/converter/messages.py) | 先用 `trajectory-convert-messages` 转换。 |

三个转换器都生成独立的 `ACTF` 轨迹。请先[将每条轨迹放入单次尝试记录](docs/input-formats.md#wrap-a-standalone-trajectory)，
再运行 `trajectory-analyzer`。批量分析支持 [`JSON`、`JSONL` 和目录](docs/input-formats.md#batch-input)。

## 安装

请使用 Python 3.12+，并在仓库根目录执行以下命令：

```bash
python -m venv .venv
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

python -m pip install -e . anthropic
```

将 `.env.example` 复制为 `.env`，并配置用于分析的模型：

```dotenv
LLM_API_KEY=your-api-key
LLM_MODEL=your-model
LLM_API_BASE=https://api.openai.com/v1
```

默认使用 OpenAI Responses。如需使用 Chat Completions 或 Anthropic Messages，请参阅[模型配置](docs/configuration.md)。

## 分析轨迹

```bash
trajectory-analyzer examples/frontierscience--naive_search_agent--gpt-5.6-sol/details/frontierscience_olympiad_0000_olympiad.json \
  --analyzer instruction_following_failure \
  --no-route \
  --sample 0 \
  --output-dir analysis_output/example \
  --yes
```

分析结果将输出至：

```text
analysis_output/example/
├── analysis_results.json
├── analysis_summary.json
└── analysis_summary.md
```

如需批量分析，传入包含轨迹文件的目录即可：

```bash
trajectory-analyzer data/traces \
  --sample 0 \
  --max-concurrent 4 \
  --output-dir analysis_output/batch \
  --yes
```

`--sample 0` 表示分析全部尝试（attempts）。默认开启路由（routing）功能。

<!-- ## 浏览结果

安装可选的 Web 依赖并构建一次前端：

```bash
python -m pip install -e ".[web]"
npm --prefix webapp/frontend install
npm --prefix webapp/frontend run build
trajectory-web
```

在浏览器中打开 `http://127.0.0.1:8765`。

你可以上传轨迹发起新的分析，也可以直接导入已有的 `analysis_results.json`，无需 API Key 即可查看已保存的分析结果。 -->

## 导出报告

```bash
trajectory-report -d results/
```

在浏览器中打开生成的 HTML 文件。如需导出为 PDF，请选择 **打印 → 另存为 PDF**。

生成报告可选是否调用模型；基于现有草稿生成报告不会调用模型。

## 作为智能体 Skill 使用

在智能体环境中安装本 CLI 工具，并将 [`skills/trajectory-analyzer`](skills/trajectory-analyzer) 注册到支持 Skill 的智能体宿主中。

安装与调用示例请参阅 [Skill 配置指南](docs/skills.md)。

## 使用限制与注意事项

- **需要人工复核**：自动化分析结论仅供参考，应经过人工审阅，不应直接作为真实标注（ground-truth）。
- **非判定状态**：缺少证据、跳过检查或分析器执行失败并不代表轨迹执行过程无错误。
- **数据隐私**：轨迹数据会发送至你所配置的模型服务。请在分析前移除密钥与敏感信息。
- **本地 Web 界面**：Web 界面仅面向本地使用场景，不建议用于公网部署。

更多关于配置、结果解读及扩展开发的说明，请参阅 [文档目录](docs/README.md)。

## 🖊️ 引用

如果 TraceCompass 对你的研究或项目有所帮助，欢迎引用：

```bibtex
@techreport{zhang2026tracecompass,
  title       = {{TraceCompass}: A Taxonomy-Guided Framework for Diagnosing and Improving {LLM} Agents},
  author      = {Yihan Zhang and Dun Pei and Qi Jia and Yuchen Sun and Ye Shen and Yijin Guo and Xiaorong Zhu and Zerun Ma and Dongsheng Zhu and Shufan Jiang and Yiheng Wang and Chi Zhang and Wenlong Zhang and Dingbo Yuan and Guangtao Zhai},
  institution = {Shanghai Artificial Intelligence Laboratory},
  year        = {2026},
  url         = {https://github.com/open-compass/TraceCompass}
}
```

## 后续计划

支持轨迹上传的前端界面目前正在开发中，将尽快上线。

<!-- **注意**：该网站已在内网部署，可使用；如需了解更多详情，请联系代码仓库所有者。 -->
