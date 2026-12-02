# TrajectoryAnalyzer

快速定位 Agent 执行过程中的问题。

输入执行轨迹，输出错误类型、责任方、证据步骤和判定说明。
支持命令行批量分析、本地网页查看结果和 HTML 报告导出。

**以 [English README](README.md) 和 [docs/](docs/README.md) 为主要文档。**

## 安装

需要 Python 3.12+，在仓库根目录执行：

```bash
python -m pip install -e .
```

复制 `.env.example` 为 `.env`，填写 `LLM_API_KEY`、`LLM_MODEL`
和 `LLM_API_BASE`。模型服务需要支持 OpenAI Responses API。

## 快速使用

```bash
trajectory-analyzer examples/minimal-attempt.json \
  --analyzer instruction_following_failure \
  --no-route --sample 0 \
  --output-dir analysis_output/example \
  --yes
```

导出离线报告：

```bash
trajectory-report analysis_output/example/analysis_results.json \
  --output analysis_output/example/report.html
```

在浏览器中打开 HTML；需要 PDF 时，使用“打印 → 保存为 PDF”。

## 网页与 Skill

- [本地网页与报告](docs/web-and-reports.md)
- [Skill 安装与调用](docs/skills.md)
- [输入格式](docs/input-formats.md)
- [结果解释](docs/results.md)

自动诊断不替代人工复核。“未检出”“未执行”“证据不足”和
“分析器运行失败”是不同状态。

分析会将轨迹发送到配置的模型服务，请先移除敏感信息。