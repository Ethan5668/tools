import asyncio
import base64
import ctypes
import os
import re
import shutil
import subprocess
import sys
import winsound
from xml.sax.saxutils import escape, quoteattr

import edge_tts

# 数值枚举：用编号选音色
VOICES = (
    "en-US-AriaNeural",     # 0 美式女声（默认）
    "en-US-JennyNeural",    # 1 美式女声
    "en-US-GuyNeural",      # 2 美式男声
    "en-US-ChristopherNeural",  # 3 美式男声
    "en-GB-SoniaNeural",    # 4 英式女声
    "zh-CN-XiaoxiaoNeural", # 5 中文女声
    "zh-CN-YunxiNeural",    # 6 中文男声
)


def resolve_voice(value: str) -> str:
    """接受音色编号（推荐）或完整音色名，返回 edge-tts 音色名。"""
    try:
        index = int(value)
    except ValueError:
        return value
    if not 0 <= index < len(VOICES):
        table = "\n".join(f"  {i}: {name}" for i, name in enumerate(VOICES))
        raise SystemExit(f"音色编号 {index} 超出范围\n可选音色:\n{table}")
    return VOICES[index]


def parse_count(value: str) -> int:
    """解析朗读次数，必须是 >= 1 的整数。"""
    try:
        count = int(value)
    except ValueError:
        raise SystemExit(f"朗读次数必须为整数，收到 {value!r}")
    if count < 1:
        raise SystemExit(f"朗读次数必须 >= 1，收到 {count}")
    return count


def read_file(path: str) -> str:
    """读取文本文件，优先 UTF-8（含 BOM），失败时回退 GBK。"""
    for encoding in ("utf-8-sig", "gbk"):
        try:
            with open(path, "r", encoding=encoding) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"无法解码文件（不是 UTF-8 或 GBK）: {path}")


def normalize(text: str) -> str:
    """合并段落内的折行，保留段落分隔，去掉多余空白。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = []
    for block in re.split(r"\n\s*\n", text):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if lines:
            paragraphs.append(" ".join(lines))
    return "\n".join(paragraphs)


# ---------- 音标（IPA）输入 ----------
# edge-tts 不支持 SSML <phoneme>，改用 Windows SAPI (System.Speech) 按 IPA 发音

IPA_MARKERS = set("ˈˌːəɪʊæɑɒɔʌɜɝɚɐɛθðʃʒŋɹɡɫɾʔᵻɨ")

# 判定整段输入是否为音标：允许音标字符、ASCII 字母和常见分隔符
IPA_ALLOWED = (
    set("abcdefghijklmnopqrstuvwxyz")
    | IPA_MARKERS
    | set(" .,;:|/[]()'-‿ˑ·•=-")
)

# SAPI 不认识的音标符号，统一换成它支持的写法
SAPI_REPLACE = {
    "ɡ": "g",
    "ɫ": "l",
    "ɹ": "r",
    "ɚ": "ər",
    "ɝ": "ɜːr",
    "ᵻ": "ɪ",
    "ɨ": "ɪ",
    "ʉ": "uː",
    "ɵ": "əʊ",
    "ø": "ɜː",
    "œ": "ɜː",
    "ɘ": "ə",
    "ʔ": "",
    "‿": "",
    "ˑ": "ː",
    "=": "",
    "-": "",
    ".": "",
    "·": "",
    "•": "",
}

SAPI_OK = set("abcdefghijklmnopqrstuvwxyzˈˌːɪʊæɑɒɔʌɜəɐɛθðʃʒŋɾ")


def looks_like_ipa(text: str) -> bool:
    """判断输入是否是音标：/.../、[...] 包裹，或 IPA 符号密度较高的短文本。"""
    t = text.strip().lower()
    if not t or not all(ch in IPA_ALLOWED for ch in t):
        return False
    delimited = len(t) >= 2 and (
        (t[0] == "/" and t[-1] == "/") or (t[0] == "[" and t[-1] == "]")
    )
    if delimited:
        return True
    chars = [ch for ch in t if not ch.isspace()]
    markers = sum(ch in IPA_MARKERS for ch in chars)
    # 避免普通句子中偶尔出现一个 ə 就被误判为音标
    return markers > 0 and markers / len(chars) >= 0.1


def split_ipa(text: str) -> list[str]:
    """去掉首尾 / 或 []，并按空格和标点切成一个个音标单词。"""
    t = text.strip()
    if len(t) >= 2 and ((t[0] == "/" and t[-1] == "/") or (t[0] == "[" and t[-1] == "]")):
        t = t[1:-1]
    for sep in ".,;:|/()[]":
        t = t.replace(sep, " ")
    return t.split()


def to_sapi_word(word: str) -> str:
    """把单个音标词转换为 SAPI 可接受的 IPA 字符串。"""
    word = word.lower()
    for src, dst in SAPI_REPLACE.items():
        word = word.replace(src, dst)
    kept, dropped = [], set()
    for ch in word:
        if ch in SAPI_OK:
            kept.append(ch)
        else:
            dropped.add(ch)
    if dropped:
        print(
            "warning: 忽略无法识别的音标符号: " + " ".join(sorted(dropped)),
            file=sys.stderr,
            flush=True,
        )
    return "".join(kept)


def parse_rate(value: str) -> int | None:
    """把 edge-tts 的 '+10%' 语速转成 SAPI 的百分比，无法解析时返回 None。"""
    m = re.fullmatch(r"\s*([+-]?\d+)\s*%\s*", value)
    if not m:
        return None
    return max(50, min(300, 100 + int(m.group(1))))


def build_ipa_ssml(text: str, rate_pct: int) -> str:
    """生成逐词 <phoneme alphabet="ipa"> 的 SSML。"""
    parts = []
    for word in split_ipa(text):
        ph = to_sapi_word(word)
        if ph:
            parts.append(f'<phoneme alphabet="ipa" ph={quoteattr(ph)}>{escape(ph)}</phoneme>')
    if not parts:
        raise SystemExit(f"没有可朗读的音标: {text!r}")
    inner = " ".join(parts)
    if rate_pct != 100:
        inner = f'<prosody rate="{rate_pct}%">{inner}</prosody>'
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        'xml:lang="en-US">' + inner + "</speak>"
    )


def synthesize_ipa(ssml: str, out_wav: str) -> None:
    """调用 Windows PowerShell + System.Speech 把 SSML 合成成 WAV。"""
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        raise SystemExit("音标朗读需要 Windows PowerShell (System.Speech)，但没有找到 powershell")
    payload = base64.b64encode(ssml.encode("utf-8")).decode("ascii")
    wav = out_wav.replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Speech; "
        f"$ssml = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}')); "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$en = @($s.GetInstalledVoices() | Where-Object { $_.Enabled -and "
        "$_.VoiceInfo.Culture.Name -like 'en-*' }); "
        "if ($en.Count -gt 0) { $s.SelectVoice($en[0].VoiceInfo.Name) }; "
        f"$s.SetOutputToWaveFile('{wav}'); "
        "$s.SpeakSsml($ssml); "
        "Write-Output ('SPEAKER=' + $s.Voice.Name); "
        "$s.Dispose()"
    )
    proc = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise SystemExit("音标合成失败:\n" + (proc.stderr.strip() or proc.stdout.strip()))
    for line in proc.stdout.splitlines():
        if line.startswith("SPEAKER="):
            print("voice:", line[len("SPEAKER="):], flush=True)


USAGE = (
    '用法: python say.py "文本或文件路径" [音色编号=0] [语速=+0%] [朗读次数=1]\n'
    '      python say.py -f 文件路径 [音色编号=0] [语速=+0%] [朗读次数=1]\n'
    '      python say.py "/həˈloʊ/" [音色编号=0] [语速=+0%] [朗读次数=1]  # 音标（SAPI 合成）\n'
    '      python say.py -i "həloʊ" [...]  # 强制按音标读取'
)

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tts_output")

args = sys.argv[1:]
force_ipa = False
if args and args[0] in ("-i", "--ipa"):
    force_ipa = True
    args = args[1:]
if not args:
    raise SystemExit(USAGE)

# -f/--file 显式指定文件；否则参数是存在的文件路径时按文件读取
if args[0] in ("-f", "--file"):
    if len(args) < 2:
        raise SystemExit(USAGE)
    source, rest = args[1], args[2:]
elif os.path.isfile(args[0]):
    source, rest = args[0], args[1:]
else:
    source, rest = None, args

if source is None:
    TEXT = normalize(args[0])
    rest = args[1:]
else:
    TEXT = normalize(read_file(source))
    print(f"read {len(TEXT)} chars from {source}", flush=True)

if not TEXT:
    raise SystemExit(f"没有可朗读的文本: {source or args[0]!r}")

VOICE = resolve_voice(rest[0] if len(rest) > 0 else "0")
RATE = rest[1] if len(rest) > 1 else "+0%"
COUNT = parse_count(rest[2] if len(rest) > 2 else "1")

# 音标输入：走 Windows SAPI，按 IPA 精确发音（edge-tts 不支持 <phoneme>）
if force_ipa or looks_like_ipa(TEXT):
    rate_pct = parse_rate(RATE)
    if rate_pct is None:
        print(f"warning: 无法识别语速 {RATE!r}，使用默认语速", file=sys.stderr, flush=True)
        rate_pct = 100
    ssml = build_ipa_ssml(TEXT, rate_pct)
    OUT = os.path.join(OUT_DIR, "ipa.wav")
    os.makedirs(OUT_DIR, exist_ok=True)
    synthesize_ipa(ssml, OUT)
    print("synthesized:", OUT, flush=True)
    for i in range(1, COUNT + 1):
        print(f"playing {i}/{COUNT} ...", flush=True)
        winsound.PlaySound(OUT, winsound.SND_FILENAME)
    print("played")
    raise SystemExit(0)

# 输出文件名 = 音色名 + .mp3，统一放到 tts_output 目录
OUT = os.path.join(OUT_DIR, f"{VOICE}.mp3")
os.makedirs(OUT_DIR, exist_ok=True)


async def synth() -> None:
    await edge_tts.Communicate(TEXT, VOICE, rate=RATE).save(OUT)


asyncio.run(synth())
print("synthesized:", OUT, flush=True)

winmm = ctypes.windll.winmm
buf = ctypes.create_unicode_buffer(512)


def mci(cmd: str) -> None:
    rc = winmm.mciSendStringW(cmd, buf, 512, 0)
    if rc != 0:
        err = ctypes.create_unicode_buffer(512)
        winmm.mciGetErrorStringW(rc, err, 512)
        raise RuntimeError(f"MCI error {rc}: {err.value} :: {cmd}")


mci(f'open "{OUT}" type mpegvideo alias tts')
try:
    for i in range(1, COUNT + 1):
        print(f"playing {i}/{COUNT} ...", flush=True)
        mci("play tts from 0 wait")
finally:
    mci("close tts")
print("played")
