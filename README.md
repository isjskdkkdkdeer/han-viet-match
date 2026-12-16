# 汉越消消乐 · SINO-VIET MATCH

中越双向语音学习游戏：中国人学越南语，越南人学中文。
18 关：新手配对 → 盲听 + 声调陷阱 → 三消成句 → 双 BOSS 交涉战。

## 结构

```
han-viet-match/
├── index.html            # 游戏主网页（单文件，含 AUDIO_MAP 映射表）
├── generate_audio.py     # 批量生成 MP3 的脚本（edge-tts）
├── audio_manifest.json   # 文本 → MP3 路径映射，与 index.html 内 AUDIO_MAP 一致
└── audio/                # 353 个 MP3（越南语 175 + 中文 178，去重后）
```

## 怎么玩

本地起一个静态服务器再打开（直接双击 index.html 时浏览器可能拦本地音频）：

```bash
python -m http.server 8000
# 打开 http://localhost:8000
```

也可以整目录部署到 GitHub Pages 等静态托管。

发音优先播 `audio/` 里的本地 MP3；没命中的文本自动降级为设备系统语音。
盲听词块只播声音，不显示原文。

## 重新生成音频

```bash
pip install edge-tts
python generate_audio.py
```

脚本会解析 `index.html` 提取全部朗读文本（词条、整句、词块、BOSS 对话、
声调陷阱、小抄例句、填充词），用
`vi-VN-HoaiMyNeural` + `zh-CN-XiaoxiaoNeural`、语速 -5% 合成，
已存在的 MP3 跳过，可断点续传。加了新词后重跑，再把
`audio_manifest.json` 内容同步进 `index.html` 的
`AUDIO_MAP_START / AUDIO_MAP_END` 标记之间。

仓库里的 MP3 由 GitHub Actions 云端生成
（`.github/workflows/build-audio.yml`）：推 `index.html` 或
`generate_audio.py` 后自动跑 edge-tts，用 HoaiMy / Xiaoxiao 原版音色
生成并提交回仓库。部分失败时已生成的先提交，在 Actions 页重跑
工作流即可断点续传补齐。本地也可以按上面命令自己生成。

## 已知待办

- 词量：界面写 CEFR A1→B2 / 2,000 词，实际词条 112 词 + 9 句，待扩词库或改文案。
- 新手关每局从 8 词随机抽 4 词，未排除已掌握词。
- 步数到 0 无失败判定，爱心基本不扣。
- 已移除炸弹/闪电清屏道具：工具栏只有提示、慢读 0.7x、洗牌、透视四个学习辅助；连击×3 改为高亮一组未消除生词并慢读提示，不直接消除，所有生词必须亲自听辨配对。
- 版式依赖 Tailwind CDN 和 Google Fonts，断网会塌。
