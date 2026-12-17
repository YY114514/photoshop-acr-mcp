# photoshop-acr-mcp

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%2F11-blue.svg)](#环境要求)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](pyproject.toml)
[![MCP: Stdio](https://img.shields.io/badge/MCP-16%20Tools-orange.svg)](#mcp-工具一览16-个核心安全原语)

[English](README.md) | [简体中文](README_zh-CN.md)

**轻量、纯粹的 Windows 原生 Photoshop + Camera Raw (ACR) MCP Server 与通用 Agent 修图 Skill**，打通**全厂商 RAW 感知**、**无损 ACR XMP 调色**与**Photoshop 非破坏性单张精修（裁切/内容识别去杂物/全套进阶局部蒙版/前后对比自检）**核心闭环。

> 让任意多模态 AI Agent（Antigravity、Claude Code、Claude Desktop、Cursor、Codex）化身审美克制、拒绝过度 HDR 与塑料感的非破坏性修图助手：先看片诊断、构图做减法、无损写 XMP 定调、在 Photoshop 中主动运用进阶蒙版局部塑光，并完成 Before/After 视觉自检。

---

## 核心特性

- **100% 非破坏性红线**：
  - 专有 RAW（`.CR3` 含 C-RAW、`.CR2`、`.ARW`、`.NEF`、`.RAF`、`.ORF`、`.RW2`、`.PEF` 等）永不修改原文件，仅写入同名 `.xmp` 侧车；
  - `.DNG` 写入内嵌 XMP 并自动留存首次 `.dng.orig.bak` 备份；
  - Photoshop 端全流程使用智能对象、保留被裁像素（`delete_cropped_pixels=False`）、羽化调整图层与独立局部蒙版修补层。
- **全厂商 3 级容错 RAW 感知**：
  - `raw_inspect` 按「ExifTool 嵌图预览 → LibRaw/rawpy → Photoshop/ACR 兜底」提取完整 EXIF、1024px sRGB 预览与 RGB/亮度直方图及溢出诊断。
- **完整无损 ACR / XMP 调色**：
  - 原生支持相机配置文件/Look、白平衡、基础影调、8 通道 HSL、RGB 与分通道点曲线（`tone_curve`）、三色轮色彩分级（`color_grading`）、相机校准（`camera_calibration`）、颗粒、带高光保护的暗角、光学校正与无损裁剪。
- **Photoshop 非破坏单张精修与进阶蒙版**：
  - `crop_and_straighten`：比例裁切、精确 `bbox` / 中心裁切与防露白自动水平拉直。
  - `cleanup_distractions`：独立顶部局部蒙版层 + 多区域羽化 Content-Aware Fill 去杂物/脏点。
  - `apply_local_adjustment`：支持 AI「选择主体 / 选择天空」（含反选）、**真 16-bit 线性与径向渐变蒙版**、**零光晕亮度蒙版**（`lights`/`lights_2`/`lights_3`/`darks`/`darks_2`/`midtones`）、**原生 Color Range 色域蒙版**，以及 **`combine_with` 任意蒙版布尔组合**（交/减/并）。
- **精炼安全的 16 个强类型工具**：
  - 不暴露任意脚本执行入口，全部 Photoshop 自动化均为强类型、边界受控的非破坏性原语。
- **配套通用跨客户端修图 Skill（`skill/`）**：
  - 精炼单张 5 步专业修图 SOP（含主动蒙版原则、人像肤色保护、4 项 Anti-AI 自检与回退机制）+ 可自定义 `taste_profile.example.json`。

---

## 环境要求

- **操作系统**：Windows 10 / 11
- **Adobe 软件**：本机安装 Adobe Photoshop（CC 2022–2026 / Beta）与 Camera Raw 插件
- **Python**：3.10+（依赖 `mcp`、`pywin32`、`pillow`、`numpy`、`lxml`；可选 `rawpy`）
- **ExifTool**（强烈推荐，用于全厂商 RAW 高速 EXIF 与嵌图预览）：
  ```powershell
  winget install OliverBetz.ExifTool
  ```
  或通过环境变量 `PS_ACR_EXIFTOOL_PATH` 指定本机 `exiftool.exe`。

---

## 快速安装

```powershell
git clone https://github.com/YY114514/photoshop-acr-mcp.git
cd photoshop-acr-mcp

python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -e .
# 如需 LibRaw/rawpy 备用解码：
# pip install -e ".[raw]"
```

---

## 客户端接入配置

参考 [examples/mcp_config.example.json](examples/mcp_config.example.json)，将配置写入你的 MCP 客户端（将 `command` 指向 `.venv\Scripts\python.exe`）：

```json
{
  "mcpServers": {
    "photoshop-acr": {
      "command": "C:\\path\\to\\photoshop-acr-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-u", "-B", "-m", "photoshop_acr_mcp.server"],
      "env": {
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

### 安装修图 Skill

将 `skill/` 目录复制到你的 Agent 技能目录，并初始化个人审美档案：

```powershell
Copy-Item skill/taste_profile.example.json skill/taste_profile.json
```

---

## MCP 工具一览（16 个核心安全原语）

| 分类 | 工具名 | 核心职责 |
| :--- | :--- | :--- |
| **感知与环境** | `ps_env_check` | 探测本机 Photoshop、Camera Raw、ExifTool 及无窗口僵尸进程 |
| | `raw_inspect` | 3 级容错多厂商 RAW 解析：完整 EXIF、1024px 预览与 RGB/亮度直方图 |
| **无损 ACR/XMP** | `acr_list_profiles` | 列出本机可用 Adobe Camera Raw 配置文件与 Look |
| | `acr_read_xmp` | 读取 `.xmp` 侧车或 `.dng` 内嵌 `crs:` 参数 |
| | `acr_write_xmp` | 写入平铺键或结构化块（曲线、色彩分级、相机校准、颗粒、暗角、无损裁剪） |
| | `acr_render_raw` | 静默通过 Photoshop + ACR 渲染 RAW 为 8-bit sRGB JPG/PNG/TIF/PSD |
| **PS 非破坏精修** | `crop_and_straighten` | 非破坏比例/`bbox`/中心裁切与防露白水平拉直 |
| | `cleanup_distractions` | 独立顶部局部蒙版层 + 羽化 Content-Aware Fill 去杂物/脏点 |
| | `apply_local_adjustment` | AI 主体/天空、16-bit 线性/径向渐变、零光晕亮度蒙版、Color Range 与 `combine_with` 布尔组合 |
| | `ps_open_document` | 静默在 Photoshop 中打开 RAW（加载 XMP）或栅格图 |
| | `ps_apply_acr_smart_filter` | 路线 B：栅格图转智能对象后应用 Camera Raw 滤镜 |
| | `ps_add_adjustment_layer` | 创建带可选径向羽化蒙版的调整图层 |
| **导出与自检** | `ps_export_preview` | 导出当前活动文档为 8-bit sRGB 预览或全分辨率成片 |
| | `ps_compare_before_after` | 生成左右分屏原图/成片对比图及前后直方图统计 |
| | `ps_get_document_info` | 查看活动文档尺寸、位深、色彩配置与图层栈 |
| | `ps_close_document` | 干净关闭文档而不改动原 RAW |

---

## 运行测试

```powershell
# 1. 离线单元测试 + MCP Stdio 16 工具握手验证（无需启动 Photoshop）
python tests/test_offline_suite.py

# 2. 可选：实机 Photoshop 非破坏性 JSX 动作验证
python tests/test_live_photoshop.py
```

---

## 开源协议

[MIT License](LICENSE)
