# 取片 · 微信视频号 → 大模型可读

把在微信视频号里看到的好内容，变成可以交给大模型的本地文件。

取片在 **官方微信客户端正常播放** 时录制画面和系统声音，随后自动裁切、转码、抽关键帧、本地 Whisper 转写，并打成一个「大模型交接包」。它支持 **Android 手机（USB / ADB）** 和 **macOS 电脑版微信窗口**。

![取片界面](docs/screenshot.png)

[**下载最新打包版（GitHub Releases）**](https://github.com/Sioune/wx-video-capture/releases/latest) · [在线看仓库](https://github.com/Sioune/wx-video-capture)

> 它录的是客户端里正在播放的内容，**不是视频号下载器**：不调用微信私有接口、不抓取原生媒体地址、不绕过访问控制。录屏里会保留微信视频号界面。

## 功能

- **两种采集来源**：Android 真机录屏（含系统内录音频）；macOS 上只录所选电脑版微信窗口
- **清楚的录制保护**：默认最长 30 分钟（最多 2 小时）；能识别微信右下角的片尾剩余时长，到片尾自动收尾
- **自动去头尾**：按声音活动 + 场景切换给出裁切初稿；详情页可手动改开始/结束秒数
- **完整交付包**：MP4、AAC/M4A 音轨、关键帧总览、逐帧图片、本地转写（MD / SRT / JSON）、建议提示词、ZIP
- **片库与回收站**：删除会先进入 macOS 系统废纸篓；应用内有回收站，可恢复、永久删除或清空取片条目（不碰系统废纸篓里的其他文件）
- **纯本地**：服务只监听 `127.0.0.1:18762`，不上传视频、转写或设备数据

主要界面：

- 手机 / 电脑来源切换、`开始录屏`、`停止并生成交付包`
- 片库：打开交付包、下载 ZIP、删除
- 回收站：恢复、永久删除、清空取片回收站
- 详情页：视频、转写、关键帧、裁切范围、元数据

## 环境

在下方环境实测：

- macOS 27（Apple Silicon）
- 微信 Mac 4.2.1
- Android 12 真机，USB 调试
- Homebrew `ffmpeg` 9.1、`scrcpy` 5.1
- Python 3.12（3.10+ 应该可用），Node.js 22+ 仅用于界面测试脚本

需要安装：

```bash
brew install ffmpeg scrcpy
python3 -m pip install -r requirements.txt
```

`requirements.txt`：Flask、Pillow、numpy、faster-whisper、send2trash。首次启用本地转写时，faster-whisper 需要下载 Whisper `medium` 模型。

仓库带了几个运行所需二进制：

- `bin/adb`：Android platform-tools，universal（arm64 + x86_64），许可见 `bin/ADB-NOTICE.txt`
- `bin/scrcpy-server`：scrcpy 5.1 server，许可见 `bin/scrcpy-LICENSE.txt`
- `bin/ocr`、`bin/windowlist`：本项目的 macOS Swift 小工具；这里预编译的是 **arm64**。Intel Mac 请运行：

  ```bash
  swiftc -O tools/ocr.swift -o bin/ocr
  swiftc -O tools/windowlist.swift -o bin/windowlist
  ```

## 运行

```bash
git clone https://github.com/Sioune/wx-video-capture.git
cd wx-video-capture
python3 -m pip install -r requirements.txt
./start-server.sh
```

然后打开 **<http://127.0.0.1:18762>**。

也可以：

- `./run.command`：启动服务并打开浏览器
- 双击 `视频号取片器.app`（或 GitHub Release 里的打包版）：启动服务并打开页面
- `./stop-server.sh`：停止服务

第一次录屏时，macOS 可能会要求给终端 / Python / DeepSeek Harness **屏幕与系统音频录制** 权限；到「系统设置 → 隐私与安全性 → 屏幕与系统音频录制」里授权。没有这项权限时录出来可能是无画面/无声音。

## 怎么用

### Android 手机（首选）

1. 解锁手机，USB 连接 Mac，并允许 USB 调试授权。
2. 在取片器的「Android 手机」页确认「已连接」。可填视频标题，也可以不填。
3. 点「开始录屏」。需要的话，先点「先在手机上打开微信」。
4. 在手机微信里进入 **发现 → 视频号**，找到目标视频，从头完整播放一遍。
5. 播完回到取片器，点「停止并生成交付包」。如果微信显示了片尾剩余时长，应用一般会自动收尾；也可以随时手动停止。
6. 在详情页检查成片、关键帧与转写，下载 `handoff.zip`。如果自动裁切首尾不准，填开始/结束秒数后点「按此时间重新生成」。

声音使用 `scrcpy --audio-source=output` 直接从系统输出捕获，不需要打开扬声器或使用麦克风。

### macOS 电脑版微信

1. 在电脑版微信里打开目标视频（「发现 → 视频号」就可以在主窗口右侧打开）。
2. 取片器切到「电脑版微信」，点「刷新」，选正在显示视频的那个微信窗口。
3. 点「开始录屏」，切回该窗口，让视频完整播放一遍。
4. 回取片器停止。应用使用 `screencapture -l <windowid> -v -A`，**只录所选窗口**并带系统音频，不录整个桌面，也不在后台控制微信。

### 关于视频号链接

分享链接形如 `https://weixin.qq.com/sph/…`。目前这条路线必须 **先在微信里打开视频再录屏**：在 Android 上把这类 HTTPS 链接通过 `VIEW` Intent 交给 `com.tencent.mm` 会 `unable to resolve Intent`，也没有可直接启动的公开视频页 Activity。应用不通过私有接口解析链接。

## 录制上限与片尾自动收尾

- `max_seconds` 默认 **1800（30 分钟）**，最高 **7200（2 小时）**；UI 有 3、5、10、30、60、120 分钟档位。到点仍会自动停止，作为忘停保护。
- 默认开启 `auto_end`。录制时约每 1.4 秒对当前屏幕/微信窗口截一张小图，用 macOS Vision 本地 OCR **只读右下角的 `mm:ss` 剩余时长**。同一个位置连续至少两次递减后，剩余降到 2 秒以内会调用停止；可信倒计时突然重置时也会判断为播完。
- 它不做点击、不操作微信，也不使用“静音多久”来猜结尾。没有显示剩余时长的视频（很多短视频都没有）仍需手动点停止；自动收尾属于 best-effort。
- 停止原因会记到 `metadata.json` 的 `stop_reason`：`manual`、`max_seconds` 或 `playback_end`。
- OCR 识别可能受界面改版影响；识别不到时不会误停，只会回退到手动或最长上限。

## 片库、删除与回收站

- 每条收录卡片和详情页右上角都有「删除」。会先弹确认框显示标题；确认后整条收录移到 **macOS 系统废纸篓**，包括成片、原始录屏、关键帧、转写和 metadata。
- 顶部导航的 **回收站**（`/#trash`）会列出取片器删除的条目，可以「恢复」回片库或「永久删除」；「清空取片回收站」只删除这些条目，**不会动系统废纸篓里的其他文件**。
- 应用不自行设置到期时间。macOS Finder 有自己的清理设置：本机实测 Finder → 设置 → 高级里的「30 天后从废纸篓移除项目」为开启状态，所以这些条目约 30 天后会被系统永久删除；关闭该设置后会一直保留，直到手动清空。该设置影响整个系统废纸篓（[Apple 支持说明](https://support.apple.com/en-hk/guide/mac-help/mchlp1093/mac)）。
- 正在录制或仍在转码/转写的条目不能删除，等处理完成再删。
- `/api/trash` 会用 Finder 核对实际废纸篓条目，所以从系统里手动清空后，应用回收站也会同步消失。

## 数据在哪里

- 每条收录：`captures/<id>/`
- 服务日志/删除日志/回收站索引：`runtime/`
- 全部在项目目录内，已由 `.gitignore` 排除；不会随仓库提交

每条收录目录里包括：

```text
video.mp4             最终成片（H.264 + AAC）
audio.m4a             单独音轨
contact-sheet.jpg     带时间码的关键帧总览
frames/               逐帧 JPG（8 或 12 张）
transcript.md/.srt/.json
handoff.md            给大模型的交接说明 + 建议提示词
metadata.json         采集信息、裁切与收尾方式
handoff.zip           自包含交接包（不含 raw）
raw.mkv / raw.mov     原始录屏，用于重新裁切
recording.log         scrcpy / screencapture 日志
autostop/watch.log    片尾倒计时 OCR 记录（启用时）
```

### 自动裁切

`core.suggest_trim()` 用 ffmpeg 的 `silencedetect` 找第一段连续的说话/声音活动，再用场景切换检测向附近画面切换点吸附。它只给初稿（有 `confidence` 和 `reason`），不保证适合每条视频；详情页可手动调整 `trim.start` / `trim.end`，从原片重新生成。不会删除原片或条目。

## HTTP API

服务只监听 `http://127.0.0.1:18762`。

| 接口 | 用途 |
|---|---|
| `GET /api/status` | 手机连接、微信窗口、正在录/处理中状态、工具与上限 |
| `GET /api/captures` | 片库列表 |
| `GET /api/captures/<id>` | 详情、转写、文件 URL、提示词 |
| `GET /api/desktop/windows` | 列出电脑版微信窗口 |
| `POST /api/phone/start` | `{title,max_seconds,transcribe,auto_finalize,auto_end}` 开始手机录屏 |
| `POST /api/desktop/start` | 同上，另加 `window_id` |
| `POST /api/stop` | 停止当前录屏并生成交付包（`stop_reason` 会返回） |
| `POST /api/captures/<id>/trim` | `{start,end,transcribe}` 从 raw 重新裁切 |
| `DELETE /api/captures/<id>` | 整条移到 macOS 系统废纸篓；处理中/录制中返回 409 |
| `GET /api/trash` | 回收站：条目、`auto_empty_enabled`、`retention_days` |
| `POST /api/trash/<id>/restore` | 从系统废纸篓恢复到片库 |
| `DELETE /api/trash/<id>` | 永久删除一条取片收录 |
| `POST /api/trash/empty` | 永久删除全部取片回收站条目（不含其他废纸篓文件） |
| `POST /api/phone/open` | 仅唤起手机微信主界面 |
| `GET /media/<id>/<文件>` | 读取交付文件（支持视频 Range） |

典型流程：

```bash
curl -s http://127.0.0.1:18762/api/status | python3 -m json.tool

curl -s -X POST http://127.0.0.1:18762/api/phone/start \
  -H 'Content-Type: application/json' \
  -d '{"title":"这条视频号好在哪","max_seconds":1800,"transcribe":true,"auto_end":true}'

# 在手机上完整播放目标视频后：
curl -s -X POST http://127.0.0.1:18762/api/stop \
  -H 'Content-Type: application/json' -d '{}'

curl -s http://127.0.0.1:18762/api/captures/<id> | python3 -m json.tool
```

`GET /api/status` 的 `active.watch_remaining` 会显示在线读到的片尾剩余秒数；`limits.default_max_seconds` 为 1800，`limits.max_seconds` 为 7200。

## 给 DSH 用的技能

`skills/wechat-channels-capture/SKILL.md` 是给 DeepSeek Harness（DSH）的调用说明。需要时把它复制或链接到 DSH 的用户技能目录：

```bash
mkdir -p ~/.dsh/skills
ln -s "$(pwd)/skills/wechat-channels-capture" ~/.dsh/skills/wechat-channels-capture
```

## 目录

```text
app.py                  Flask 路由 / 静态页面
core.py                 采集、转码、转写、裁切、自动收尾、片库与回收站
static/                 本地 Web UI（原生 CSS/JS，无前端构建）
bin/                    运行时二进制与第三方许可
tools/                  Swift 源：窗口枚举、Vision OCR
scripts/                无头 Chrome 界面验收脚本（Node.js）
skills/                 DSH 技能
docs/screenshot.png     展示截图
```

## 已知边界

- 录屏清晰度取决于当前手机屏幕/电脑微信窗口，不是平台原始媒体文件。
- 转写是本地机器识别，专有名词、数字和同音字可能有误；界面和转写文件都有提示，请结合原音与画面核对。
- 微信客户端更新可能改变窗口标题或片尾倒计时布局；不保证自动收尾总触发。
- 只处理你有权保存的内容，遵守微信/视频号平台规则和当地法律。
- 测试环境没有覆盖：链接直达单条视频号、私聊读取、自动互动、Intel Mac 的预编译 OCR 二进制。

## 第三方

`bin/adb`、`bin/scrcpy-server` 来自 Android platform-tools / scrcpy，许可与 NOTICE 保留在 `bin/`。其他 Python 依赖按各自的开源许可分发。
