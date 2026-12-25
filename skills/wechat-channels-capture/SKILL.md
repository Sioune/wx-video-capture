---
name: wechat-channels-capture
description: 当用户想从微信视频号取到视频、录屏，或把手机/电脑版微信里的一条视频号变成可供大模型分析的 MP4、关键帧、转写时使用。适用于用户给出视频号链接、标题、截图，或直接说“帮我取这条视频号”“把这条录下来给模型看”“把视频号读出来”。通过本机已启用的「视频号取片器」调用 Android USB 录屏或 Mac 微信窗口录屏。
---

# 微信视频号取片

使用本机已启用的 **取片** 应用。它录制官方微信客户端正在播放的画面与系统声音，再在本机裁切、转码、抽帧、Whisper 转写并打包。它不是视频号下载器。

应用目录：本仓库根目录（克隆后的 `wx-video-capture`）
服务：`http://127.0.0.1:18762`（只监听本机）
详尽说明：仓库根目录的 `README.md`

## 先确认服务

```bash
curl -fsS --max-time 2 http://127.0.0.1:18762/api/health
```

如果连不上，在应用目录执行 `./start-server.sh`，然后查看 `GET /api/status` 的 `adb.ok`、`desktop.windows`、`tools.asr`。

## 规则与边界

- 只处理用户明确要取的内容；这是对用户已有访问权限的公开/可见内容的录屏，不绕过平台访问控制，不调用私有接口。
- 视频号**没有可靠的公开深链**能由 Android Intent 直接打开。实测把 `https://weixin.qq.com/sph/…` 交给 `com.tencent.mm` 的 `VIEW` Intent 会 `unable to resolve Intent`。**不要声称能凭链接自动定位单条视频**，也不要把时间浪费在试私有接口上。
- 当前可靠路线是：先在官方微信里由用户（或你用 CUA）把目标视频打开并播放，取片器录屏。可以在本机 UI 的「开始录屏」后，由人操作手机；电脑版微信可用 computer-use 技能导航，但先加载 `computer-use`。
- 不要读取用户无关的聊天。电脑版微信的主窗口也会显示聊天列表；尽量只操作「发现 → 视频号」区域，录到的是微信窗口画面，里面可能带联系人名，提醒用户分享前检查/裁剪。
- **片库支持删除，但删除是破坏性操作：只有在用户明确说“删除某条收录”时才调用。** 界面可以按卡片/详情的「删除」并在确认框确认；接口是 `DELETE /api/captures/<id>`，会把整条收录移到 macOS 系统废纸篓（可从废纸篓恢复）。录制中或处理中会返回 409，等处理完再删。只是修正区间时不要删除，改用 `/api/captures/<id>/trim`。

## 路线 A：Android 手机（首选）

1. 查 `GET /api/status`。若 `adb.ok` 为真，记住型号和 `desktop` 窗数。未连接时告诉用户需 USB 连接、解锁并在手机上允许 USB 调试；不要问密码或验证码。
2. 用 `POST /api/phone/start`，body 例：
   `{"title":"给这条视频起个短标题","max_seconds":1800,"transcribe":true,"auto_finalize":true,"auto_end":true}`。
   返回的 `capture_id` 要记住。默认最长 1800 秒，服务端最高 7200 秒；别再用旧的 300 秒默认值。
3. 需要时 调用 `POST /api/phone/open`：它**只**唤醒并发起手机微信主界面，不能导航到某条视频。然后让用户在微信中：**发现 → 视频号 → 找到目标 → 从开头完整播放一遍**。如果用户已自己打开视频，直接进入播放即可。不要自己乱点私聊。
4. 保持手机解锁、屏幕常亮、USB 连接。如果 `auto_end` 开启且微信界面右下角显示片尾剩余时长，应用会在约 1.4 秒一次的本机 OCR 确认倒计时到点后自行收尾；`GET /api/status` 的 `active.watch_remaining` 是在线读到的剩余秒数。没有识别到倒计时/没有显示时，不要假定会自动停：播完后调用 `POST /api/stop`（body `{}`）。若此时 status 已不再 recording（自动收尾已经发生），不要重复强停，直接轮询详情即可。
5. 轮询 `GET /api/captures/<id>`，直到 `capture.status` 为 `done` 或 `error`（转写可能几十秒到数分钟，轮询间隔 1–3 秒，设总量上限，别无限等）。若 `error`，把 `capture.error` + `status_message` 告诉用户，检查日志；不要假称成功。`capture.stop_reason` 为 `manual`、`max_seconds` 或 `playback_end`。
6. 成功后按下面「交付与阅读」把成片和交接包交给用户。

如果一条视频没录全或前面录进了搜索页，用 `POST /api/captures/<id>/trim`（`{"start":秒,"end":秒,"transcribe":true}`）从 `raw.mkv` 重新生成。`raw_duration` 是原片总长，`trim.start/end` 是当前成片在 raw 中的范围。

## 删除一条收录

用户明确要求删除时：确认 `cid` 对应标题无误，确认它当前不在录制/处理中，再 `DELETE /api/captures/<cid>`。成功返回 `{ok:true, deleted:true, moved_to_trash:true}`；条目会从 `/api/captures` 消失，整条目录移到 macOS 废纸篓。不要删除用户没有指定的条目，也不要清空废纸篓。若用户只是在修正裁切范围，用 `/trim`。

片库顶部有「回收站」入口（`#trash`）。`GET /api/trash` 只列取片器删除的条目，并返回本机 Finder 的 `auto_empty_enabled` / `retention_days`；若为 true，系统会在约 30 天后自动永久删除这些项目。需要恢复用户明确要找回的条目时用 `POST /api/trash/<cid>/restore`；需要永久删除某一项时用 `DELETE /api/trash/<cid>`；`POST /api/trash/empty` 只清空取片器删除的条目（会永久删除），除非用户清楚要求，否则不要调用。它不会动系统废纸篓中的其他文件。

## 路线 B：Mac 电脑版微信（单个窗口）

1. 查 `GET /api/desktop/windows`（或 `GET /api/status` 的 `desktop.windows`）拿到 window id、标题、宽高。在测试过的微信 4.2.1 上：主窗口标题「微信」的「发现」页可以点「视频号」，推荐流就在主窗口里。
2. 若需要你导航：先加载并遵守 `computer-use` 技能。微信窗口的辅助功能树几乎没有内容，通常要截图后坐标点击；左侧竖栏的「发现」入口点开后，侧栏有「视频号」。点进去是推荐流。**不要用全局搜索框按 Enter**：实测会把焦点切到搜索命中的某个聊天；我们没发任何消息。不要操作聊天输入框。
3. 要开始录时调用 `POST /api/desktop/start`，body 例如：
   `{"window_id":<从 /api/desktop/windows 取到的 id>,"title":"这条视频号好在哪","max_seconds":1800,"transcribe":true,"auto_finalize":true,"auto_end":true}`。
   窗口标题/ID 可能随微信重启改变，必须来自刚才的 `/api/desktop/windows`，不要写死。
4. 确认微信里目标视频从头播放完整的一遍。应用用 `screencapture -l <id> -v -A` 只录该窗口 + 系统音频。录中不要在微信里翻页到别的视频；片尾剩余时长被 OCR 连续读到时会自动收尾，否则播完立刻 `POST /api/stop`。
5. 同样轮询 `GET /api/captures/<id>` 到 `done/error`。电脑端的 `raw.mov` 可以用同样的 `/trim` 重新裁切。
6. 如果没有画面/声音，提醒用户检查 macOS「系统设置 → 隐私与安全性 → 屏幕与系统音频录制」的授权。

## 交付与阅读

状态 `done` 后，文件在 `captures/<id>/`，详情 JSON 已返回可用的 `urls`。最重要的成品：

- `handoff.zip`：给用户下载/上传的完整交接包（视频、关键帧、转写、提示词、metadata）
- `video.mp4`：裁好的 MP4
- `contact-sheet.jpg`：先看这张图（可用 `read_image`）建立内容结构
- `transcript.md` 或详情 JSON 里的 `transcript_segments`：本地 Whisper 转写，可能有同音字/专有名词错误，引用时标注“机器转写”
- `handoff.md`：建议提示词与交接说明

若你要直接分析内容：先 `read_image` 看 `contact-sheet.jpg`，再读 `transcript_segments`；需要核对细节再看对应 `frames/` 单帧。**不要仅凭标题假装看过视频。**

最终回报至少包含：`capture_id`、标题、成片时长、`video.mp4` 与 `handoff.zip` 的绝对路径、是否含音轨/转写、自动裁切是否可能需微调、以及 `stop_reason`（手动/上限/自动片尾）。只在验证 `status=done` 且文件存在后说成功。
