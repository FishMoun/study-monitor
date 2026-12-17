# study-monitor

用一只 USB 摄像头监测学习/工作状态的本地原型：识别你是否在座、是否低头、是否转头、是否困倦，把状态变化写成时间线，并在长时间偏离时提醒。

全部计算在本机完成，默认不保存任何画面，数据只写进本地 SQLite。

## 它能判断什么

| 状态 | 含义 |
|---|---|
| 坐正专注 | 在座，头姿接近校准基线 |
| 低头 | 在座，头明显低下去（写字、看书、看手机都算） |
| 转头 | 在座，头转向一侧 |
| 困倦 | 在座，头姿端正但眼睛长时间闭合 |
| 离座 | 连续 5 秒检测不到人脸 |

它**不判断你是否真的在专心**。低头可能是在写笔记，也可能是在刷手机，当前版本分不开这两者，所以低头单独统计，既不计入也不扣除专注时长。

## 判定规则

启动时先校准 5 秒（请正对屏幕坐好），之后的判定都相对这份基线：

| 状态 | 条件 | 进入 / 退出时间窗 |
|---|---|---|
| 低头 | pitch 高出基线 12° 以上 | 连续 2 秒 / 1.5 秒 |
| 转头 | yaw 偏离基线 30° 以上 | 连续 2 秒 / 1.5 秒 |
| 困倦 | 头姿偏离基线 10° 以内，且 EAR 低于基线的 60% | 连续 5 秒 / 3 秒 |
| 离座 | 检测不到人脸 | 连续 5 秒 / 1 秒恢复 |

另有两条针对实测现象的修正：

- **丢脸后 3 秒内沿用最后一次头姿。** 转头时人脸会时有时无，不这样做转头状态永远进不去。
- **困倦只在头姿端正时判定。** 低头时眼睛本来就会眯起来，否则低头看书会被误报成打瞌睡。

提醒：转头超过 20 秒、困倦超过 10 秒、久坐超过 45 分钟时响一声系统提示音，带冷却时间。

## 环境要求

- Windows 10/11，Python 3.12
- 一只 UVC 免驱摄像头（在海康威视 MF5681，USB ID `2bdf:02b1` 上测过；其它 UVC 摄像头应可用，但阈值需要重新实测）
- 摄像头请直插主机 USB 口，不要接扩展坞或 Hub

## 安装

```powershell
python -m venv .venv-mp
.\.venv-mp\Scripts\python.exe -m pip install -r requirements.txt
```

人脸关键点模型 `models/face_landmarker.task` 已随仓库提供（MediaPipe 官方模型，Apache-2.0）。如果丢失，可从这里下载：

https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task

国内网络直连 PyPI 不通时，可以加镜像：

```powershell
.\.venv-mp\Scripts\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
```

## 使用

```powershell
run_monitor.bat                              # 带预览窗口（q 退出，c 重新校准）
run_monitor.bat --no-preview                 # 后台运行
run_monitor.bat --width 640 --height 480     # 低 CPU 模式
run_monitor.bat --save-keyframes             # 状态切换时存一张画面（默认关闭）

python -m study_monitor.report               # 今日日报
python -m study_monitor.report --days 7
python -m study_monitor.report --export out.csv
```

判定阈值与时间窗都在 `study_monitor/config.py` 里；命令行参数只覆盖采集、输出和校准时长。

## 测试

```powershell
python tests/test_states.py
```

17 项检查，不需要摄像头。其中五项是用实测采集的约 1200 帧数据回放状态机（数据在 `tests/data/guided.csv`），用来确认阈值没被改坏。

## 数据与隐私

- 画面只在本机内存里处理，默认**不落盘**；加了 `--save-keyframes` 才会在状态切换时存一张到 `data/keyframes/`。
- 状态区间写进 `data/study_monitor.db`（已加入 .gitignore）。
- 摄像头只在程序运行期间启用，退出即释放。

## 目录结构

```
study_monitor/     正式实现
  app.py           主循环：取流、状态记录、提醒、预览
  states.py        状态机：校准、去抖、判定
  metrics.py       MediaPipe 人脸指标（头姿、EAR、视线）
  camera.py        取流
  config.py        全部阈值与时间窗
  alerts.py        提醒触发与冷却
  storage.py       SQLite 存储
  notify.py        提示音
  ui.py            预览窗口绘制
  report.py        日报与导出
tests/             离线测试与实测数据
models/            人脸关键点模型
probe/             实测阶段用的脚本（自带一份当时的取流与指标代码，与 study_monitor/ 中的正式实现重复）
```

## 阈值是怎么定的

在 MF5681 上做过一轮五状态实测，每个状态 8 秒：

| 状态 | 人脸检出率 | pitch | yaw | EAR | face_w |
|---|---|---|---|---|---|
| 正常坐姿 | 100% | 9.1±0.5 | -0.6±0.2 | 0.29 | 0.17 |
| 低头写字 | 90% | 31.7±4.1 | 1.9 | 0.16 | 0.24 |
| 转头看别处 | 69% | 15.7 | 55.6±1.9 | 0.46 | 0.20 |
| 看手机 | 100% | 28.1±5.4 | 0.7 | 0.11 | 0.17 |
| 离座 | 15% | — | — | — | — |

由此得出：低头与坐正差约 22°，转头约 55°，离座 2 秒后检出率归零；同时发现转头会伴随间歇性丢脸、低头时 EAR 天然偏低。

想在自己机位上重测，可以运行 `probe/guided_test.py`（会弹出预览窗口，按提示依次做五个动作），再用 `probe/analyze_guided.py` 看结果。

## 已知局限

- 低头写字与看手机无法区分，需要另加手机目标检测。
- 校准质量取决于那 5 秒的坐姿；EAR 偏低或头部乱动会给出告警，但"低头且睁着眼"的情况检测不出来。
- 提示音走的是 Windows `winsound`，未在其它系统上适配。
- 长时间运行（数小时）的稳定性尚未验证。

## 许可

本仓库尚未指定开源许可。
