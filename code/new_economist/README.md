# new_economist — 经济学人高亮导入 Anki

从 KoodoReader 导出的 CSV 高亮，自动提取例句音频并导入 Anki 卡片。

## 目录结构

```
code/new_economist/
├── pipeline.py           # 主流程编排（入口）
├── csv_loader.py         # CSV 解析，按 bookName 分组
├── epub_parser.py        # EPUB 解析，提取文章正文
├── state.py              # 导入状态管理（已导入记录 + 去重）
├── book_track_cache.py   # 书籍级别文章-MP3 匹配缓存
├── article_track_finder.py  # 单篇文章的多轮 MP3 匹配
├── track_matcher.py      # 批量 DP 对齐 + 缓存构建
├── audio_extractor.py    # WhisperX 转写 + 句子定位 + ffmpeg 剪切
├── tts_fallback.py       # CosyVoice3 TTS 兜底（找不到音频时合成）
└── anki_exporter.py      # Anki 卡片生成与写入
```

## 前置条件

- **Python**：推荐在 **WSL2** 中使用 Conda 环境 **`reader`**（Python 3.10），同时安装 CosyVoice 与 `code/requirements-reader.txt`，替代 Windows 上的 `.venv`；步骤见 `code/ref/README.md`。
- **Anki** 已启动，且安装了 [AnkiConnect](https://ankiweb.net/shared/info/2055492159) 插件
- **ffmpeg** 已安装并在 PATH 中（用于音频剪切）
- **CosyVoice3**（启用 TTS 兜底时）：将官方仓库置于 `code/ref/CosyVoice`，安装依赖并下载含 `cosyvoice3.yaml` 的模型；详见 `code/ref/README.md`
- 书籍 EPUB + MP3 放在 `G:\Book\Economist\{issue_code}.epub\` 目录下，例如：
  ```
  G:\Book\Economist\
  └── 20260321.epub\
      ├── 20260321.epub.epub
      └── 20260321音频\
          ├── 001 Cover.mp3
          ├── 002 The world this week - Politics this week.mp3
          └── ...
  ```
- （可选）WhisperX：用于更精确的句子定位。安装后运行一次转写，结果自动缓存为 `{mp3}.whisperx.json`

## 快速开始

### 1. 完整导入流程

```bash
cd code

# 使用默认 CSV（data/new_economist/csv/ 下最新的文件）
python -m new_economist

# 指定 CSV 文件
python -m new_economist --csv "../data/new_economist/csv/KoodoReader-Highlight-2026-05-27.csv"

# 限制导入数量（调试用）
python -m new_economist --limit 5 --verbose

# 禁用 TTS 兜底（不安装 CosyVoice 时使用）
python -m new_economist --no-tts

# 指定 CosyVoice3 模型目录（须含 cosyvoice3.yaml）
python -m new_economist --tts-model-dir "G:/path/to/Fun-CosyVoice3-0.5B"

# 指定 Anki 牌组
python -m new_economist --deck "MY_DECK"
```

### 2. 查看 CSV 中的书籍列表

```bash
python -m new_economist.csv_loader "../data/new_economist/csv/KoodoReader-Highlight-2026-05-27.csv"
```

输出示例：
```
Loaded 1863 highlights from 10 books:

  [ 43] The Economist [Mar 21st 2026]
  [ 41] The Economist [Mar 14th 2026]
  [412] The Economist [Sep 20th 2025]
  ...
```

### 3. 文章-MP3 匹配（单本书）

为一期杂志构建文章到 MP3 的映射并缓存，无需 Anki：

```bash
python -m new_economist.track_matcher \
    --epub "G:\Book\Economist\20260321.epub\20260321.epub.epub"

# 强制重新匹配（忽略已有缓存）
python -m new_economist.track_matcher \
    --epub "G:\Book\Economist\20260321.epub\20260321.epub.epub" \
    --force

# 详细输出每轮匹配得分
python -m new_economist.track_matcher \
    --epub "G:\Book\Economist\20260321.epub\20260321.epub.epub" \
    --verbose
```

### 4. 查找单篇文章对应的 MP3

```bash
# 匹配指定标题
python -m new_economist.article_track_finder \
    --epub "G:\Book\Economist\20260321.epub\20260321.epub.epub" \
    --title "Why China's fight on air pollution has slowed"

# 匹配所有文章并显示结果
python -m new_economist.article_track_finder \
    --epub "G:\Book\Economist\20260321.epub\20260321.epub.epub" \
    --verbose
```

### 5. 从 MP3 提取句子片段

```bash
python -m new_economist.audio_extractor \
    "G:\Book\Economist\20260321.epub\20260321音频\033 China - Fighting pollution.mp3" \
    "This emphasises cities like Shanghai and ignores places like the Taklamakan Desert" \
    --output "output.mp3"

# 指定必须包含的关键词（提升精确度）
python -m new_economist.audio_extractor \
    "path/to/track.mp3" "sentence text" \
    --output "clip.mp3" \
    --must-contain "key phrase"

# 使用 faster-whisper 而非 WhisperX（更轻量）
python -m new_economist.audio_extractor \
    "path/to/track.mp3" "sentence text" \
    --output "clip.mp3" \
    --no-whisperx --model base
```

### 6. TTS 合成（CosyVoice3）

```bash
# Zero-shot 克隆参考音频的音色
python -m new_economist.tts_fallback \
    "Air quality was poor and smog blanketed cities." \
    --output "tts_output.mp3" \
    --prompt-wav "data/new_economist/economist_speaker_prompt.wav"

# 使用预设音色（不提供参考音频）
python -m new_economist.tts_fallback \
    "Some sentence here." \
    --output "tts_output.wav" \
    --no-zero-shot
```

### 7. 查看导入状态

```bash
python -m new_economist.state
```

输出示例：
```
State Statistics:
  Version: 1
  Imported highlights: 595
  Cached track mappings: 148
  Cached word info: 0
```

### 8. 查看书籍匹配缓存

```bash
# 列出所有已缓存的书籍
python -m new_economist.book_track_cache

# 查看指定期刊的匹配详情
python -m new_economist.book_track_cache 20260321
```

---

## 流程说明

```
CSV 文件
  │
  ▼  csv_loader.py
按 bookName 分组高亮
  │
  ▼  pipeline.py → epub_parser.py
解析 EPUB，定位高亮所在文章和句子
  │
  ▼  track_matcher.py → article_track_finder.py
文章-MP3 对齐（DP + 多轮搜索）→ book_track_cache.py 缓存
  │
  ▼  audio_extractor.py
WhisperX 转写 + 句子定位 + ffmpeg 剪切
  │  （找不到？）
  ▼  tts_fallback.py
CosyVoice3 TTS 合成兜底
  │
  ▼  anki_exporter.py
写入 Anki 卡片（含音频）+ state.py 记录已导入
```

### 文章-MP3 匹配策略（5 轮）

1. **文件名匹配** — 用文章 kicker/title 直接匹配 MP3 文件名（最快）
2. **转写开头匹配** — 在 MP3 转写文本的前几句里找文章标题
3. **文章末段匹配** — 用文章最后 1-3 段去匹配转写全文（最可靠）
4. **关键词密度匹配** — 统计文章关键词在转写文本中的命中率
5. **模糊匹配兜底** — 用文章正文片段做 fuzzy 全文匹配

> 无转写缓存时仅启用第 1 轮（文件名）+ DP 顺序对齐。先运行 WhisperX 转写一次后，后续匹配质量大幅提升。

---

## 数据目录

```
data/new_economist/
├── csv/                         # KoodoReader 导出的 CSV
├── imported_words.json          # 导入记录 + 去重状态（自动维护）
├── book_track_mappings/         # 书籍文章-MP3 匹配缓存
│   ├── 20260321.json
│   └── 20260314.json
└── audio/                       # 剪切/合成的音频片段缓存
    ├── econ_3dcb3fa9d0.mp3
    └── tts_abc123.mp3
```

---

## 去重机制

每条高亮通过两个维度判断是否已导入：

1. **fingerprint**（SHA1）— 基于 `source_key + chapter_href + range + text` 计算。同一高亮在不同时间从 KoodoReader 重新导出后，`source_key` 会变，fingerprint 也会变。
2. **内容索引**（`chapter_href + text`）— 只要同一章节下同样的文字已经导入过，无论 fingerprint 是否变化，都会跳过。

这保证了重新导出 CSV 后不会重复导入已有的高亮。
