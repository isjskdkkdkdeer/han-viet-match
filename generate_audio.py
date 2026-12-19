#!/usr/bin/env python3
"""
《汉越消消乐》批量生成 MP3。

用法：
    pip install edge-tts
    python generate_audio.py

它会直接解析同目录的 index.html，提取游戏里所有会被朗读的文本：
词条（中文/越南语）、整句、句子词块、BOSS 对话、声调陷阱、
小抄例句和填充词块。以后往 index.html 里加词，重新跑一遍即可，
已存在的 MP3 会跳过（断点续传）。

产物：
    audio/vi_<md5前12位>.mp3
    audio/zh_<md5前12位>.mp3
    audio_manifest.json   {"vi:xin chào": "audio/vi_....mp3", ...}

前端 index.html 里的 AUDIO_MAP 与 audio_manifest.json 内容一致；
重新生成后如有新增词条，把 manifest 内容同步进 index.html 的
AUDIO_MAP（两处标记 AUDIO_MAP_START / AUDIO_MAP_END 之间）。
"""

import asyncio
import hashlib
import json
import os
import re
import sys

import edge_tts

# ================= 1. 语音音色配置 =================
# 越南语：vi-VN-HoaiMyNeural（河内女声）/ vi-VN-NamMinhNeural（男声）
VI_VOICE = "vi-VN-HoaiMyNeural"
# 中文：zh-CN-XiaoxiaoNeural（自然女声）/ zh-CN-YunxiNeural（男声）
ZH_VOICE = "zh-CN-XiaoxiaoNeural"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_HTML = os.path.join(BASE_DIR, "index.html")
OUTPUT_DIR = os.path.join(BASE_DIR, "audio")
MANIFEST_PATH = os.path.join(BASE_DIR, "audio_manifest.json")
# 限制同时并发请求数，防止触发微软接口限流
CONCURRENCY = 5


def get_safe_filename(lang: str, text: str) -> str:
    """确定性文件名（MD5 前 12 位），避免声调符号/中文在 URL 中的编码问题。"""
    clean_text = text.strip().lower()
    digest = hashlib.md5(clean_text.encode("utf-8")).hexdigest()[:12]
    return f"{lang}_{digest}.mp3"


# ================= 2. 从 index.html 提取全部朗读文本 =================
def extract_texts(html: str) -> dict:
    """返回 {"vi": {文本...}, "zh": {文本...}}，覆盖游戏所有朗读入口。"""
    texts = {"vi": set(), "zh": set()}

    def add(lang, text):
        text = (text or "").strip()
        if text:
            texts[lang].add(text)

    # 词条：{ id: "w_...", cn: "...", pinyin: "...", vi: "...", ... }
    for cn, vi in re.findall(
        r'\{\s*id:\s*"w_[^"]+",\s*cn:\s*"([^"]+)",\s*pinyin:\s*"[^"]*",\s*vi:\s*"([^"]+)"',
        html,
    ):
        add("zh", cn)
        add("vi", vi)

    # 整句：cnFull / viFull
    for cn in re.findall(r'cnFull:\s*"([^"]+)"', html):
        add("zh", cn)
    for vi in re.findall(r'viFull:\s*"([^"]+)"', html):
        add("vi", vi)

    # 句子词块：cnParts / viParts 数组（点词块时会逐个朗读）
    for lang, field in (("zh", "cnParts"), ("vi", "viParts")):
        for arr in re.findall(field + r":\s*\[([^\]]*)\]", html):
            for part in re.findall(r'"([^"]+)"', arr):
                add(lang, part)

    # BOSS 对话：cnRounds 里是越南语，vnRounds 里是中文；
    # npcSpeak / targetSpeak / parts 都会被朗读
    for field, lang in (("cnRounds", "vi"), ("vnRounds", "zh")):
        for block in re.findall(field + r":\s*\[(.*?)\n\s*\]", html, re.S):
            for text in re.findall(r'(?:npcSpeak|targetSpeak):\s*"([^"]+)"', block):
                add(lang, text)
            for arr in re.findall(r"parts:\s*\[([^\]]*)\]", block):
                for part in re.findall(r'"([^"]+)"', arr):
                    add(lang, part)

    # 声调陷阱：{ text: "...", speak: "...", lang: "vi-VN"/"zh-CN", ... }
    for speak, lang_code in re.findall(
        r'speak:\s*"([^"]+)",\s*lang:\s*"(vi-VN|zh-CN)"', html
    ):
        add("vi" if lang_code.startswith("vi") else "zh", speak)

    # 小抄例句：ex: "ma (幽灵)" / ex: "妈 (mā)"，朗读括号前部分
    guide = html[html.find("function openToneGuideModal"):]
    guide = guide[: guide.find("function openNotebookModal")]
    for ex in re.findall(r'ex:\s*"([^"]+)"', guide):
        head = ex.split(" (")[0].strip()
        # 越南语例句是拉丁字母，中文例句含汉字
        add("zh" if re.search(r"[\u4e00-\u9fff]", head) else "vi", head)

    # 填充词块池（句子关/BOSS 关的干扰词，点到也会朗读）
    for pool in re.findall(r"(?:fillerPool|fillers)\s*=\s*isVn2Cn\s*\?\s*\[([^\]]*)\]\s*:\s*\[([^\]]*)\]", html):
        zh_pool, vi_pool = pool
        for part in re.findall(r'"([^"]+)"', zh_pool):
            add("zh", part)
        for part in re.findall(r'"([^"]+)"', vi_pool):
            add("vi", part)


    # ---- 新版数据结构（单引号）：词条 { zh: '...', py: '...', vi: '...' } ----
    for zh, vi in re.findall(
        r"\{\s*zh:\s*['\"]([^'\"]+)['\"],\s*py:\s*['\"][^'\"]*['\"],\s*vi:\s*['\"]([^'\"]+)['\"]",
        html,
    ):
        add("zh", zh)
        add("vi", vi)

    # 新版整句：zhFull / viFull（单/双引号）
    for zh in re.findall(r"zhFull:\s*['\"]([^'\"]+)['\"]", html):
        add("zh", zh)
    for vi in re.findall(r"viFull:\s*['\"]([^'\"]+)['\"]", html):
        add("vi", vi)

    # 新版成句词块数组：vi: [...] / zh: [...]（zhPy 数组不会误匹配）
    for lang, field in (("vi", "vi"), ("zh", "zh")):
        for arr in re.findall(r"\b" + field + r":\s*\[([^\]]*)\]", html):
            for part in re.findall(r"['\"]([^'\"]+)['\"]", arr):
                add(lang, part)

    # 新版声调陷阱：TONE_TRAPS.zh2vi 的 main 是越南语，vi2zh 的 main 是中文
    trap_m = re.search(
        r"const TONE_TRAPS = \{\s*zh2vi:\s*\[(.*?)\],\s*vi2zh:\s*\[(.*?)\]\s*\};",
        html, re.S,
    )
    if trap_m:
        for main in re.findall(r"main:\s*['\"]([^'\"]+)['\"]", trap_m.group(1)):
            add("vi", main)
        for main in re.findall(r"main:\s*['\"]([^'\"]+)['\"]", trap_m.group(2)):
            add("zh", main)

    # 新版 BOSS：roundsZhToVi 的 prompt/parts/full 是越南语，
    # roundsViToZh 的 prompt/parts/full 是中文（promptZh/promptVi/mean 只显示不朗读）
    for vi_block, zh_block in re.findall(
        r"roundsZhToVi:\s*\[(.*?)\],\s*roundsViToZh:\s*\[(.*?)\]\s*\}",
        html, re.S,
    ):
        for lang, block in (("vi", vi_block), ("zh", zh_block)):
            for text in re.findall(r"\b(?:prompt|full):\s*['\"]([^'\"]+)['\"]", block):
                add(lang, text)
            for arr in re.findall(r"parts:\s*\[([^\]]*)\]", block):
                for part in re.findall(r"['\"]([^'\"]+)['\"]", arr):
                    add(lang, part)


    # 紧凑词条数组：mk([['中文','拼音','越南语','说明',1], ...])
    for zh, vi in re.findall(
        r"\[\s*['\"]([\u4e00-\u9fff][^'\"]*)['\"]\s*,\s*['\"][^'\"]*['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*,",
        html,
    ):
        add("zh", zh)
        add("vi", vi)

    return texts


# ================= 3. 合成 =================
def _apply_env_ssl():
    """部分环境（如带 MITM 代理的云电脑）需要用系统 CA 包校验 TLS，
    edge-tts 默认只认 certifi。这里在 SSL_CERT_FILE 存在时切换过去，
    普通电脑上没有这个变量，不受影响。"""
    cafile = os.environ.get("SSL_CERT_FILE")
    if not cafile or not os.path.exists(cafile):
        return
    try:
        import ssl

        import edge_tts.communicate as _comm
        import edge_tts.network as _net

        ctx = ssl.create_default_context(cafile=cafile)
        _comm.SSL_CTX = ctx
        _net.SSL_CTX = ctx
    except Exception:
        pass


async def synthesize_one(sem, text, voice, filepath, failures):
    if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
        return
    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    async with sem:
        last_err = None
        for attempt in range(3):
            try:
                # rate="-5%" 稍微放慢，学习场景听声调更清晰
                communicate = edge_tts.Communicate(
                    text, voice, rate="-5%", proxy=proxy
                )
                await communicate.save(filepath)
                if os.path.getsize(filepath) == 0:
                    raise RuntimeError("生成的 MP3 为空文件")
                print(f"[OK] {os.path.basename(filepath)} <- {text}")
                return
            except Exception as e:  # noqa: BLE001 - 记录后统一汇报
                last_err = e
                print(f"[重试 {attempt + 1}/3] {text}: {e}")
                await asyncio.sleep(1.5 * (attempt + 1))
        # 失败时删掉可能残留的空文件，避免前端播到坏文件
        if os.path.exists(filepath) and os.path.getsize(filepath) == 0:
            os.remove(filepath)
        failures.append((text, str(last_err)))


async def main():
    _apply_env_ssl()
    with open(INDEX_HTML, encoding="utf-8") as f:
        html = f.read()
    texts = extract_texts(html)
    print(f"提取到朗读文本：越南语 {len(texts['vi'])} 条，中文 {len(texts['zh'])} 条")

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    sem = asyncio.Semaphore(CONCURRENCY)
    tasks, manifest, failures = [], {}, []

    for lang, voice in (("vi", VI_VOICE), ("zh", ZH_VOICE)):
        for text in sorted(texts[lang]):
            filename = get_safe_filename(lang, text)
            manifest[f"{lang}:{text.lower()}"] = f"audio/{filename}"
            tasks.append(
                synthesize_one(
                    sem, text, voice, os.path.join(OUTPUT_DIR, filename), failures
                )
            )

    await asyncio.gather(*tasks)

    # manifest 只收录真实存在的文件，缺的在下面明说
    manifest = {
        k: v
        for k, v in manifest.items()
        if os.path.exists(os.path.join(BASE_DIR, v))
        and os.path.getsize(os.path.join(BASE_DIR, v)) > 0
    }
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2, sort_keys=True)

    print(f"\naudio_manifest.json 已写入 {len(manifest)} 条索引")
    if failures:
        print(f"失败 {len(failures)} 条（重跑本脚本可断点续传）：")
        for text, err in failures:
            print(f"  - {text}: {err}")
        sys.exit(1)
    print("全部完成。")


if __name__ == "__main__":
    asyncio.run(main())
