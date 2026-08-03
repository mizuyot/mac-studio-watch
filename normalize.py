#!/usr/bin/env python3
"""
スペック正規化: タイトル → spec_key。

キー形式: chip / cpu_gpu_cores / ram_gb / ssd_gb
例: M3Ultra/28C60G/96/2048

第一段: 正規表現
第二段: LiteLLM(qwen3) — 正規表現で確定できないときのみ
辞書: spec_dictionary.json（資産・再抽出しない）
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent
DICT_PATH = ROOT / "spec_dictionary.json"

CHIP_PATTERNS = [
    (re.compile(r"M4\s*Ultra", re.I), "M4Ultra"),
    (re.compile(r"M3\s*Ultra", re.I), "M3Ultra"),
    (re.compile(r"M4\s*Max", re.I), "M4Max"),
    (re.compile(r"M2\s*Ultra", re.I), "M2Ultra"),
    (re.compile(r"M2\s*Max", re.I), "M2Max"),
    (re.compile(r"M1\s*Ultra", re.I), "M1Ultra"),
    (re.compile(r"M1\s*Max", re.I), "M1Max"),
    (re.compile(r"\bM4\b", re.I), "M4"),
    (re.compile(r"\bM3\b", re.I), "M3"),
    (re.compile(r"\bM2\b", re.I), "M2"),
    (re.compile(r"\bM1\b", re.I), "M1"),
]

# 28コアCPUと60コアGPU / 28コアCPU 60コアGPU / 28C60G
CORES_PATTERNS = [
    re.compile(
        r"(\d+)\s*コア\s*CPU\s*(?:と|,|、|\s+)\s*(\d+)\s*コア\s*GPU",
        re.I,
    ),
    re.compile(r"(\d+)\s*C(?:PU)?\s*[/\s]*(\d+)\s*G(?:PU)?\b", re.I),
    re.compile(r"\b(\d+)C(\d+)G\b", re.I),
]

RAM_PATTERNS = [
    re.compile(r"(\d+)\s*GB\s*(?:統合|統一|ユニファイド|メモリ|RAM|メモリー)", re.I),
    re.compile(r"(?:メモリ|RAM|メモリー|Unified|統一メモリ|統合メモリ)\s*[:=：]?\s*(\d+)\s*GB", re.I),
    re.compile(r"\b(32|36|48|64|96|128|192|256|512)\s*GB\b", re.I),
]

SSD_PATTERNS = [
    re.compile(r"(\d+)\s*TB\s*(?:SSD|ストレージ|Storage)", re.I),
    re.compile(r"(\d+)\s*GB\s*(?:SSD|ストレージ|Storage)", re.I),
    re.compile(r"(?:SSD|ストレージ|Storage)\s*[:=：]?\s*(\d+)\s*(TB|GB)", re.I),
    re.compile(r"\b(512|1024|2048|4096|8192)\s*GB\b", re.I),
    re.compile(r"\b(1|2|4|8)\s*TB\b", re.I),
]

JUNK_PATTERNS = [
    re.compile(r"ジャンク", re.I),
    re.compile(r"部品取", re.I),
    re.compile(r"付属品のみ"),
    re.compile(r"箱のみ"),
    re.compile(r"スタンドのみ"),
    re.compile(r"Studio\s*Display", re.I),
    re.compile(r"ケース|カバー|ロック|マウント|ドック"),
]

# Apple 型番 → ベース構成ヒント（タイトルにスペックが無いとき・価格は触らない）
PART_HINTS = {
    "MU963J/A": "Mac Studio M4 Max 14コアCPU 32コアGPU 36GB 512GB SSD",
    "MU973J/A": "Mac Studio M4 Max 16コアCPU 40コアGPU 36GB 512GB SSD",
    "MU983J/A": "Mac Studio M3 Ultra 28コアCPU 60コアGPU 96GB 1TB SSD",
    "MU993J/A": "Mac Studio M3 Ultra 32コアCPU 80コアGPU 96GB 1TB SSD",
    "MJMV3J/A": "Mac Studio M1 Max 10コアCPU 24コアGPU 32GB 512GB SSD",
    "MJMW3J/A": "Mac Studio M1 Ultra 20コアCPU 48コアGPU 64GB 1TB SSD",
    "MQH63J/A": "Mac Studio M2 Max 12コアCPU 30コアGPU 32GB 512GB SSD",
    "MQH73J/A": "Mac Studio M2 Ultra 24コアCPU 60コアGPU 64GB 1TB SSD",
}


def enrich_title(title: str) -> str:
    """型番があればスペックヒントをタイトルに足す。"""
    for part, hint in PART_HINTS.items():
        if part.upper() in title.upper() or part.replace("/", "").upper() in title.upper().replace("/", ""):
            chip_token = hint.split()[2]  # M4 / M3 / M1 / M2
            if chip_token in title:
                return title
            return f"{title} / {hint}"
    return title


def _load_dict() -> dict[str, str]:
    if not DICT_PATH.exists():
        return {}
    try:
        data = json.loads(DICT_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_dict(d: dict[str, str]) -> None:
    DICT_PATH.write_text(
        json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _to_gb_ram(n: int) -> Optional[int]:
    if n in (32, 36, 48, 64, 96, 128, 192, 256, 512):
        return n
    return None


def _to_gb_ssd(n: int, unit: str = "GB") -> Optional[int]:
    u = unit.upper()
    if u == "TB":
        return n * 1024
    if n in (512, 1024, 2048, 4096, 8192):
        return n
    if n in (1, 2, 4, 8) and u == "TB":
        return n * 1024
    # bare TB-looking numbers sometimes appear without unit in "2TB"
    return n if n >= 512 else None


def extract_regex(title: str) -> dict[str, Any]:
    """正規表現抽出。不明は null。"""
    out: dict[str, Any] = {
        "chip": None,
        "cpu_cores": None,
        "gpu_cores": None,
        "ram_gb": None,
        "ssd_gb": None,
        "junk": False,
    }
    if not title or not title.strip():
        return out

    for pat in JUNK_PATTERNS:
        if pat.search(title):
            # Studio Display / 付属品はジャンク扱い（本体ではない）
            if re.search(r"Studio\s*Display|付属品のみ|箱のみ|スタンドのみ|ケース|カバー|ロック", title, re.I):
                out["junk"] = True
                return out
            if re.search(r"ジャンク|部品取", title, re.I):
                out["junk"] = True
                return out

    for pat, chip in CHIP_PATTERNS:
        if pat.search(title):
            out["chip"] = chip
            break

    for pat in CORES_PATTERNS:
        m = pat.search(title)
        if m:
            out["cpu_cores"] = int(m.group(1))
            out["gpu_cores"] = int(m.group(2))
            break

    for pat in RAM_PATTERNS:
        m = pat.search(title)
        if m:
            gb = _to_gb_ram(int(m.group(1)))
            if gb:
                out["ram_gb"] = gb
                break

    for pat in SSD_PATTERNS:
        m = pat.search(title)
        if m:
            if m.lastindex and m.lastindex >= 2 and m.group(2):
                unit = m.group(2)
                n = int(m.group(1))
            else:
                n = int(m.group(1))
                # 1/2/4/8 は TB の可能性が高い（単独パターン）
                if n in (1, 2, 4, 8) and re.search(rf"\b{n}\s*TB\b", title, re.I):
                    unit = "TB"
                elif n in (1, 2, 4, 8) and not re.search(rf"\b{n}\s*GB\b", title, re.I):
                    # "2TB" already matched TB pattern; bare small ints from TB pattern
                    unit = "TB" if "TB" in m.group(0).upper() else "GB"
                else:
                    unit = "TB" if "TB" in m.group(0).upper() else "GB"
            gb = _to_gb_ssd(n, unit)
            if gb:
                out["ssd_gb"] = gb
                break

    return out


def make_spec_key(parts: dict[str, Any]) -> str:
    if parts.get("junk"):
        return "UNKNOWN"
    chip = parts.get("chip")
    if not chip:
        return "UNKNOWN"
    cpu = parts.get("cpu_cores")
    gpu = parts.get("gpu_cores")
    if cpu and gpu:
        cores = f"{cpu}C{gpu}G"
    else:
        cores = "NA"
    ram = parts.get("ram_gb")
    ssd = parts.get("ssd_gb")
    ram_s = str(ram) if ram else "NA"
    ssd_s = str(ssd) if ssd else "NA"
    # chip だけで最低限のキーは作る（RAM/SSD 不明でも UNKNOWN にはしない）
    # ただし注文仕様の例は4フィールド。NA で埋める。
    return f"{chip}/{cores}/{ram_s}/{ssd_s}"


def _regex_confident(parts: dict[str, Any]) -> bool:
    """チップ + RAM が取れていれば第一段で十分（SSDは任意）。"""
    if parts.get("junk"):
        return True
    if not parts.get("chip"):
        return False
    return bool(parts.get("ram_gb"))


def _litellm_extract(title: str) -> Optional[dict[str, Any]]:
    base = (
        os.environ.get("MACSTUDIO_LITELLM_BASE")
        or os.environ.get("RP_LITELLM_BASE")
        or "http://127.0.0.1:4000"
    ).rstrip("/")
    key = (
        os.environ.get("MACSTUDIO_LITELLM_KEY")
        or os.environ.get("RP_LITELLM_KEY")
        or os.environ.get("LITELLM_MASTER_KEY")
        or ""
    ).strip()
    model = os.environ.get("MACSTUDIO_LITELLM_MODEL") or "qwen3:30b-a3b"

    system = (
        "タイトルから Mac Studio の chip/cpu_cores/gpu_cores/ram_gb/ssd_gb を抽出。"
        "不明な項目は null。JSONのみ返答。"
        '形式: {"chip":"M3Ultra","cpu_cores":28,"gpu_cores":60,"ram_gb":96,"ssd_gb":2048}'
        "chipは M3Ultra/M4Max/M4Ultra/M2Ultra/M1Max 等。ssd_gbはGB単位(2TB=2048)。"
        "本体でなければ {\"junk\": true}"
    )
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": title},
        ],
        "temperature": 0,
    }
    data = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "macstudio-watch/1.0"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(
        f"{base}/v1/chat/completions", data=data, headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        text = payload["choices"][0]["message"]["content"]
        text = re.sub(r"<think>[\s\S]*?</think>", "", text).strip()
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            return None
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception as e:
        print(f"[normalize] litellm fail: {e}")
        return None


def _ollama_extract(title: str) -> Optional[dict[str, Any]]:
    """LiteLLM 経由できないときのローカル Ollama 直呼び（同一モデル）。"""
    model = os.environ.get("MACSTUDIO_LITELLM_MODEL") or "qwen3:30b-a3b"
    base = (os.environ.get("MACSTUDIO_OLLAMA_BASE") or "http://127.0.0.1:11434").rstrip("/")
    system = (
        "タイトルから Mac Studio の chip/cpu_cores/gpu_cores/ram_gb/ssd_gb を抽出。"
        "不明な項目は null。JSONのみ返答。"
        '形式: {"chip":"M3Ultra","cpu_cores":28,"gpu_cores":60,"ram_gb":96,"ssd_gb":2048}'
        "chipは M3Ultra/M4Max/M4Ultra/M2Ultra/M1Max 等。ssd_gbはGB単位(2TB=2048)。"
        "本体でなければ {\"junk\": true}"
    )
    body = {
        "model": model,
        "stream": False,
        "format": "json",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": title},
        ],
        "options": {"temperature": 0},
    }
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/api/chat",
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "macstudio-watch/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        text = (payload.get("message") or {}).get("content") or ""
        text = re.sub(r"<think>[\s\S]*?</think>", "", text).strip()
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            return None
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception as e:
        print(f"[normalize] ollama fail: {e}")
        return None


def _ai_extract(title: str) -> Optional[dict[str, Any]]:
    """LiteLLM(localhost:4000) → 失敗時 Ollama 直。価格は推定しない。"""
    got = _litellm_extract(title)
    if got is not None:
        return got
    return _ollama_extract(title)


def normalize_title(title: str, *, use_ai: bool = True, dict_key: Optional[str] = None) -> str:
    """タイトル → spec_key。辞書ヒット優先。dict_key で辞書キーを指定可。"""
    title = (title or "").strip()
    if not title:
        return "UNKNOWN"
    store_key = (dict_key or title).strip()

    d = _load_dict()
    if store_key in d and dict_key is None:
        old = d[store_key]
        if old != "UNKNOWN" and "/NA/" not in old and not old.endswith("/NA"):
            return old

    enriched = enrich_title(title)
    parts = extract_regex(enriched)
    if parts.get("junk"):
        key = "UNKNOWN"
        d[store_key] = key
        _save_dict(d)
        return key

    if _regex_confident(parts):
        key = make_spec_key(parts)
        d[store_key] = key
        _save_dict(d)
        return key

    if use_ai:
        print(f"[normalize] AI fallback for: {enriched[:100]}")
        ai = _ai_extract(enriched)
        if ai:
            if ai.get("junk"):
                key = "UNKNOWN"
            else:
                merged = {
                    "chip": ai.get("chip") or parts.get("chip"),
                    "cpu_cores": ai.get("cpu_cores") or parts.get("cpu_cores"),
                    "gpu_cores": ai.get("gpu_cores") or parts.get("gpu_cores"),
                    "ram_gb": ai.get("ram_gb") or parts.get("ram_gb"),
                    "ssd_gb": ai.get("ssd_gb") or parts.get("ssd_gb"),
                }
                chip = merged.get("chip")
                if isinstance(chip, str):
                    chip_c = re.sub(r"\s+", "", chip)
                    for pat, name in CHIP_PATTERNS:
                        if pat.search(chip) or pat.search(chip_c):
                            merged["chip"] = name
                            break
                    else:
                        merged["chip"] = chip_c
                key = make_spec_key(merged)
            d[store_key] = key
            _save_dict(d)
            return key

    key = make_spec_key(parts)
    d[store_key] = key
    _save_dict(d)
    return key


def parse_ram_from_key(spec_key: str) -> Optional[int]:
    if not spec_key or spec_key == "UNKNOWN":
        return None
    parts = spec_key.split("/")
    if len(parts) < 3:
        return None
    try:
        return int(parts[2]) if parts[2] != "NA" else None
    except ValueError:
        return None


def parse_ssd_from_key(spec_key: str) -> Optional[int]:
    if not spec_key or spec_key == "UNKNOWN":
        return None
    parts = spec_key.split("/")
    if len(parts) < 4:
        return None
    try:
        return int(parts[3]) if parts[3] != "NA" else None
    except ValueError:
        return None


def is_ultra(spec_key: str) -> bool:
    if not spec_key or spec_key == "UNKNOWN":
        return False
    chip = spec_key.split("/")[0]
    return chip in ("M1Ultra", "M2Ultra", "M3Ultra", "M4Ultra")


def is_alert_target(spec_key: str) -> bool:
    """整備済アラート: Ultra世代(M1〜M4)なら RAM を問わず通知。"""
    return is_ultra(spec_key)


def format_ram(spec_key: str) -> str:
    ram = parse_ram_from_key(spec_key)
    return f"{ram}GB" if ram else "RAM不明"


def format_ssd(spec_key: str) -> str:
    ssd = parse_ssd_from_key(spec_key)
    if ssd is None:
        return "—"
    if ssd >= 1024 and ssd % 1024 == 0:
        return f"{ssd // 1024}TB"
    return f"{ssd}GB"


def format_spec_human(spec_key: str) -> str:
    """内部キーはそのまま、表示だけ人間可読に。"""
    if not spec_key or spec_key == "UNKNOWN":
        return "不明"
    parts = spec_key.split("/")
    chip = parts[0] if parts else "—"
    # M3Ultra → M3 Ultra
    chip_h = re.sub(r"(M[1-4])(Ultra|Max|Pro)?", lambda m: f"{m.group(1)} {m.group(2) or ''}".strip(), chip)
    cores = parts[1] if len(parts) > 1 else "NA"
    if cores != "NA" and re.match(r"^\d+C\d+G$", cores):
        m = re.match(r"^(\d+)C(\d+)G$", cores)
        cores_h = f"{m.group(1)}C/{m.group(2)}G"
    else:
        cores_h = cores
    ram_h = format_ram(spec_key) if format_ram(spec_key) != "RAM不明" else "RAM不明"
    ssd_h = format_ssd(spec_key)
    return f"{chip_h} · {cores_h} · {ram_h} · {ssd_h}"


def normalize_text(text: str, *, use_ai: bool = True, dict_key: Optional[str] = None) -> str:
    """
    タイトル+詳細テキストから spec_key を作る。
    dict_key: 辞書に残すキー（通常は元タイトル）。省略時は text。
    """
    text = (text or "").strip()
    if not text:
        return "UNKNOWN"
    key_for_dict = (dict_key or text).strip()

    d = _load_dict()
    if key_for_dict in d:
        old = d[key_for_dict]
        has_detail = text.strip() != key_for_dict and len(text) > len(key_for_dict) + 10
        # フルキーは再利用
        if old != "UNKNOWN" and "/NA/" not in old and not old.endswith("/NA"):
            return old
        # UNKNOWN で詳細も増えていない → 再AIしない
        if old == "UNKNOWN" and not has_detail:
            return old
        # NA で詳細なし → 再利用（詳細があるときだけ再抽出）
        if "/NA/" in old or old.endswith("/NA"):
            if not has_detail:
                return old

    return normalize_title(text, use_ai=use_ai, dict_key=key_for_dict)
