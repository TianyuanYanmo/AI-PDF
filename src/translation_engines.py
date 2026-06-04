"""Translation and summarization engines.

The default online engine is OpenAI-compatible, so it can be used with
DeepSeek, OpenAI, or other providers that expose /chat/completions.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time
from typing import Callable, Iterable, Optional

import requests


@dataclass
class APIConfig:
    api_url: str = "https://api.deepseek.com/chat/completions"
    api_key: str = ""
    model: str = "deepseek-v4-flash"
    timeout: int = 60
    retries: int = 2


class TranslationError(RuntimeError):
    """Raised when the translation service fails."""


def chunk_text(text: str, max_chars: int = 2600) -> list[str]:
    """Split long text into paragraph-aware chunks."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []
    paragraphs = re.split(r"\n\s*\n", cleaned)
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        if len(para) > max_chars:
            if buf:
                chunks.append("\n\n".join(buf))
                buf, size = [], 0
            for i in range(0, len(para), max_chars):
                chunks.append(para[i : i + max_chars])
            continue
        if size + len(para) + 2 > max_chars and buf:
            chunks.append("\n\n".join(buf))
            buf, size = [para], len(para)
        else:
            buf.append(para)
            size += len(para) + 2
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks


def call_chat_completion(config: APIConfig, messages: list[dict[str, str]], temperature: float = 0.2) -> str:
    """Call an OpenAI-compatible chat completion endpoint with retry."""
    if not config.api_key.strip():
        raise TranslationError("尚未配置 API Key。请在“设置 > API 设置”中填写。")
    if not config.api_url.strip():
        raise TranslationError("尚未配置 API URL。请在“设置 > API 设置”中填写。")

    headers = {
        "Authorization": f"Bearer {config.api_key.strip()}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": config.model.strip() or "deepseek-v4-flash",
        "messages": messages,
        "temperature": temperature,
    }
    last_error = ""
    for attempt in range(max(1, config.retries + 1)):
        try:
            response = requests.post(
                config.api_url.strip(),
                headers=headers,
                json=payload,
                timeout=max(10, int(config.timeout)),
            )
            if response.status_code == 200:
                data = response.json()
                return data["choices"][0]["message"]["content"].strip()
            last_error = f"HTTP {response.status_code}: {response.text[:500]}"
        except Exception as exc:  # noqa: BLE001 - user-facing error text
            last_error = str(exc)
        if attempt < config.retries:
            time.sleep(1.2 * (attempt + 1))
    raise TranslationError(f"API 调用失败：{last_error}")


def test_connection(config: APIConfig) -> str:
    """Send a tiny request to verify that API URL, key, model and network are usable."""
    message = [
        {"role": "user", "content": "请只回复：连接测试成功。"}
    ]
    return call_chat_completion(config, message, temperature=0.0)


def translate_text(
    text: str,
    target_lang: str,
    source_lang: str,
    config: APIConfig,
    style_instruction: str = "",
) -> str:
    """Translate selected text with an optional user-selected style/agent prompt."""
    src = source_lang or "自动识别"
    tgt = target_lang or "中文"
    style_block = ""
    if style_instruction.strip():
        style_block = (
            "\n【翻译风格/预设 Agent】\n"
            f"{style_instruction.strip()}\n"
        )
    prompt = (
        "你是一个专业、谨慎、忠实于原文的翻译助手。\n"
        f"任务：请将以下文本从{src}翻译为{tgt}。\n"
        "通用要求：只输出译文；保持原文段落结构；术语准确；不要添加解释、标题、总结或原文没有的信息；"
        "若原文存在明显错误，可在不扩展含义的前提下做最小必要修正。\n"
        f"{style_block}\n"
        "【待翻译文本】\n"
        f"{text}"
    )
    return call_chat_completion(config, [{"role": "user", "content": prompt}], temperature=0.2)


def translate_long_text(
    text: str,
    target_lang: str,
    source_lang: str,
    config: APIConfig,
    style_instruction: str = "",
    progress_callback: Optional[Callable[[int, int], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> str:
    """Translate long text by chunks."""
    chunks = chunk_text(text)
    results: list[str] = []
    total = len(chunks)
    for idx, chunk in enumerate(chunks, start=1):
        if should_cancel and should_cancel():
            raise TranslationError("操作已取消。")
        results.append(translate_text(chunk, target_lang, source_lang, config, style_instruction=style_instruction))
        if progress_callback:
            progress_callback(idx, total)
    return "\n\n".join(results)


def summarize_with_api(text: str, config: APIConfig, target_lang: str = "中文") -> str:
    """Generate a quick-reading summary with an online model."""
    chunks = chunk_text(text, max_chars=5000)
    text_for_summary = "\n\n".join(chunks[:4])
    prompt = (
        f"请用{target_lang}为以下文档生成速读总结。\n"
        "输出结构：\n"
        "1. 一句话概览\n"
        "2. 核心要点（5-8条）\n"
        "3. 关键术语/对象\n"
        "4. 适合读者快速关注的结论\n"
        "要求：准确、简洁、不要虚构。\n\n"
        f"{text_for_summary}"
    )
    return call_chat_completion(config, [{"role": "user", "content": prompt}], temperature=0.25)


def local_summary(text: str, max_sentences: int = 8) -> str:
    """A lightweight offline extractive summary fallback."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return "文档内容为空，无法生成摘要。"
    sentences = re.split(r"(?<=[。！？.!?])\s+|\n+", cleaned)
    sentences = [s.strip() for s in sentences if len(s.strip()) > 20]
    if not sentences:
        return cleaned[:1200]

    stopwords = set(
        "the a an and or of to in for on with by is are was were be been as at from that this these those it its into".split()
    )
    words = re.findall(r"[A-Za-z][A-Za-z\-]{2,}|[\u4e00-\u9fff]{2,}", cleaned.lower())
    freq: dict[str, int] = {}
    for word in words:
        if word in stopwords:
            continue
        freq[word] = freq.get(word, 0) + 1

    scored: list[tuple[float, int, str]] = []
    for idx, sent in enumerate(sentences):
        sent_words = re.findall(r"[A-Za-z][A-Za-z\-]{2,}|[\u4e00-\u9fff]{2,}", sent.lower())
        if not sent_words:
            continue
        score = sum(freq.get(w, 0) for w in sent_words) / max(1, len(sent_words))
        if idx < 5:
            score *= 1.25
        scored.append((score, idx, sent))
    selected = sorted(scored, reverse=True)[:max_sentences]
    selected = sorted(selected, key=lambda item: item[1])
    bullets = "\n".join(f"- {sent}" for _, _, sent in selected)
    return "【本地速读摘要】\n" + bullets
