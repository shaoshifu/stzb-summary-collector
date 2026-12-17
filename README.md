# 率土纯网络概要战报采集器（源码精简版）

## 1. 功能定位
- **仅网络旁路概要采集**：通过 Windows `Npcap` (`wpcap.dll`) 抓包并解码 `0x005c` 概要战报流。
- **不含内存注入**：不包含 Frida、`b4`、`libmono_resolve_reports` 或任何进程内存读取代码。
- **不含详细战报采集**：不在解码器与采集器中处理 `0x1857`（`report` / `brief_report`）详细战报帧，不执行卡片点击、弹窗 OCR 识别或详情流水线。
- **支持两种模式**：
  - `模式1 · 自动极速概要`：Npcap 旁路嗅探 + `FastTouchChannel` / `ScrollEngine` 自动下翻同盟战报列表。
  - `模式2 · 手动极速概要`：零 ADB 触控介入，手动滑屏即实时解包并批量入库概要。
- **三种停止条件**：追平 100 封已收录概要后自动停止、手动输入分钟定时停止（默认 300 分钟）、无限采集手动停止。
- **数据兼容**：写入 `%LOCALAPPDATA%\STZBReportAnalyzer\analysis.sqlite`（可通过 `STZB_ANALYZER_DATA_DIR` 覆盖），兼容主库表结构并保护既有详情字段。

## 2. 目录结构
- `summary_collector_main.py`：GUI 启动入口与 `--self-test-output` 自检入口
- `src/stzb_analyzer/`：概要采集、网络解包、存储策略、设备/Npcap 工具与 PySide6 界面
- `assets/`：图标、基础英雄/战法/宝物配置映射表、封存 ID 清单
- `tests/`：单元测试与源码隔离校验

## 3. 运行与测试
```powershell
# 启动图形界面（Windows 需已安装 Npcap 驱动）
python summary_collector_main.py

# 运行纯网络概要自检
python summary_collector_main.py --self-test-output .\selftest.json

# 运行单元测试
$env:QT_QPA_PLATFORM='offscreen'
$env:PYTHONPATH='.\src;.\tests'
python -m pytest tests -q
```
