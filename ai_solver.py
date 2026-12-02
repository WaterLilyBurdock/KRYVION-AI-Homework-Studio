import base64
import io
import mimetypes
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile
import requests

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

try:
    from rapidocr_onnxruntime import RapidOCR
    _OCR_ENGINE = RapidOCR()
except Exception:
    _OCR_ENGINE = None


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def is_image_file(path: str | None) -> bool:
    if not path or not os.path.isfile(path):
        return False
    if os.path.splitext(path)[1].lower() in IMAGE_EXTS:
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(16)
        return (
            head.startswith(b"\x89PNG")
            or head.startswith(b"\xff\xd8\xff")
            or head.startswith(b"GIF8")
            or (head.startswith(b"RIFF") and b"WEBP" in head)
        )
    except OSError:
        return False


def _encode_image_data_url(path: str) -> str | None:
    if not is_image_file(path):
        return None
    mime, _ = mimetypes.guess_type(path)
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    try:
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        return f"data:{mime};base64,{b64}"
    except OSError:
        return None


def _clean_math_formatting(text: str) -> str:
    r"""Преобразует LaTeX-разметку (\cdot, \boxed, \text, \[...\]) в чистый текст, не трогая отступы в блоках кода."""
    if not text:
        return text

    parts = re.split(r"(```[\s\S]*?```)", text)
    out_parts: list[str] = []
    for part in parts:
        if part.startswith("```") and part.endswith("```"):
            out_parts.append(part)
            continue
        s = part
        s = s.replace(r"\[", "").replace(r"\]", "")
        s = s.replace(r"\(", "").replace(r"\)", "")
        s = s.replace("$$", "")
        s = s.replace("{,}", ",")
        s = s.replace(r"\cdot", "·").replace(r"\times", "×")
        s = s.replace(r"\leq", "≤").replace(r"\le", "≤").replace(r"\geq", "≥").replace(r"\ge", "≥").replace(r"\neq", "≠")
        s = s.replace(r"\approx", "≈").replace(r"\pm", "±").replace(r"\infty", "∞").replace(r"\to", "→")
        s = s.replace(r"\qquad", "  ").replace(r"\quad", " ").replace(r"\,", " ").replace(r"\;", " ").replace(r"\ ", " ")

        for _ in range(4):
            s = re.sub(r"\\(?:boxed|text|mathrm|textbf|vec|mathbf|overline)\{([^{}]*)\}", r"\1", s)
        s = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", s)
        s = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", s)
        s = s.replace("^2", "²").replace("^3", "³")
        lines = [re.sub(r"[ \t]{2,}", " ", ln).rstrip() for ln in s.splitlines()]
        cleaned = "\n".join(lines)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        out_parts.append(cleaned)

    return "".join(out_parts).strip()


def _ocr_single(args: tuple[int, str]) -> tuple[int, str]:
    idx, p = args
    if not _OCR_ENGINE or not is_image_file(p):
        return idx, ""
    try:
        res, _ = _OCR_ENGINE(p)
        lines = [item[1] for item in (res or []) if len(item) >= 2 and str(item[1]).strip()]
        if lines:
            return idx, f"[Страница/фото {idx}]\n" + "\n".join(lines)
    except Exception:
        pass
    return idx, ""


def _ocr_images(paths: list[str], max_chars: int = 11000) -> str:
    """Последовательно распознаёт текст с изображений (без потоковых блокировок ONNX) с кэшем на диске."""
    if not _OCR_ENGINE or not paths:
        return ""
    valid = [(idx, p) for idx, p in enumerate(paths, start=1) if is_image_file(p)]
    if not valid:
        return ""

    sig = "|".join(f"{os.path.basename(p)}:{os.path.getsize(p)}" for _, p in valid if os.path.isfile(p))
    cache_path = f"{valid[0][1]}.ocr_cache.txt"
    if os.path.isfile(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as cf:
                cached = cf.read()
            if cached.startswith(sig + "\n"):
                return cached[len(sig) + 1 :][:max_chars]
        except OSError:
            pass

    chunks: list[str] = []
    t_start = time.monotonic()
    for idx, p in valid:
        if time.monotonic() - t_start > 12.0:
            break
        _, txt = _ocr_single((idx, p))
        if txt:
            chunks.append(txt)

    full = "\n\n".join(chunks)
    try:
        with open(cache_path, "w", encoding="utf-8") as cf:
            cf.write(sig + "\n" + full)
    except OSError:
        pass

    if len(full) <= max_chars:
        return full
    return full[-max_chars:]


def _prepare_vision_data_urls(paths: list[str], group_size: int = 4, max_width: int = 900, quality: int = 68) -> list[str]:
    """Сжимает и объединяет изображения (например, 10 фото из .docx) в компактные JPEG-листы для AI Vision."""
    valid = [p for p in paths if is_image_file(p)]
    if not valid:
        return []
    if Image is None:
        return [u for p in valid[:4] if (u := _encode_image_data_url(p))]

    urls: list[str] = []
    for i in range(0, len(valid), group_size):
        chunk = valid[i : i + group_size]
        opened: list[Any] = []
        for p in chunk:
            try:
                im = Image.open(p).convert("RGB")
                if im.width > max_width:
                    ratio = max_width / im.width
                    im = im.resize((max_width, max(1, int(im.height * ratio))), Image.Resampling.LANCZOS)
                opened.append(im)
            except Exception:
                continue
        if not opened:
            continue

        if len(opened) == 1:
            canvas = opened[0]
        else:
            max_w = max(im.width for im in opened)
            pad = 12
            total_h = sum(im.height for im in opened) + pad * (len(opened) - 1)
            canvas = Image.new("RGB", (max_w, total_h), (255, 255, 255))
            y = 0
            for im in opened:
                canvas.paste(im, (0, y))
                y += im.height + pad

        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", quality=quality, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        urls.append(f"data:image/jpeg;base64,{b64}")
    return urls


def _natural_sort_key(name: str) -> tuple:
    return tuple(int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name))


def _extract_docx(path: str, max_chars: int = 10000) -> tuple[str, list[str]]:
    """Извлекает текст (с сохранением пробелов, переносов, таблиц и формул m:t) и изображения из .docx."""
    text_parts: list[str] = []
    extracted_images: list[str] = []
    out_dir = os.path.dirname(path) or "."
    base_name = os.path.splitext(os.path.basename(path))[0]

    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    m_ns = "http://schemas.openxmlformats.org/officeDocument/2006/math"

    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" in zf.namelist():
                xml_bytes = zf.read("word/document.xml")
                root = ET.fromstring(xml_bytes)
                for p in root.findall(f".//{{{w_ns}}}p"):
                    buf: list[str] = []
                    for elem in p.iter():
                        tag = elem.tag
                        if tag in (f"{{{w_ns}}}t", f"{{{m_ns}}}t") and elem.text:
                            buf.append(elem.text)
                        elif tag == f"{{{w_ns}}}tab":
                            buf.append(" ")
                        elif tag == f"{{{w_ns}}}br":
                            buf.append("\n")
                    line = "".join(buf).strip()
                    if line:
                        text_parts.append(line)

            media_files = sorted(
                [n for n in zf.namelist() if n.startswith("word/media/") and os.path.splitext(n)[1].lower() in IMAGE_EXTS],
                key=_natural_sort_key,
            )
            for idx, mf in enumerate(media_files[:16]):
                ext = os.path.splitext(mf)[1].lower()
                img_path = os.path.join(out_dir, f"{base_name}_media_{idx}{ext}")
                with open(img_path, "wb") as img_f:
                    img_f.write(zf.read(mf))
                extracted_images.append(img_path)
    except Exception:
        pass

    return "\n".join(text_parts)[:max_chars], extracted_images


def _extract_pdf(path: str, max_chars: int = 10000) -> tuple[str, list[str]]:
    """Извлекает текст (с сохранением пробелов и строк) и встроенные изображения из PDF."""
    if not PdfReader:
        return "", []
    text_pages: list[str] = []
    extracted_images: list[str] = []
    out_dir = os.path.dirname(path) or "."
    base_name = os.path.splitext(os.path.basename(path))[0]

    try:
        reader = PdfReader(path)
        for p_idx, page in enumerate(reader.pages):
            try:
                txt = (page.extract_text(extraction_mode="layout") or "").strip()
            except Exception:
                txt = (page.extract_text() or "").strip()
            if txt:
                clean_lines = [re.sub(r"[ \t]{3,}", "  ", ln).rstrip() for ln in txt.splitlines()]
                text_pages.append("\n".join(ln for ln in clean_lines if ln.strip()))
            if len(extracted_images) < 12:
                try:
                    for img_obj in getattr(page, "images", []):
                        ext = os.path.splitext(getattr(img_obj, "name", "") or ".png")[1].lower()
                        if ext not in IMAGE_EXTS:
                            ext = ".png"
                        img_path = os.path.join(out_dir, f"{base_name}_pdf_{p_idx}_{len(extracted_images)}{ext}")
                        with open(img_path, "wb") as f_out:
                            f_out.write(img_obj.data)
                        extracted_images.append(img_path)
                        if len(extracted_images) >= 12:
                            break
                except Exception:
                    pass
    except Exception:
        return "", []

    full = "\n\n".join(text_pages)
    if len(full) > max_chars:
        # Ищем маркер домашнего задания или берём начало + конец
        m_hw = re.search(r"(?:домашн\w*\s+задан|практическ\w*\s+работ|задания?\s+к\s+выполнению)", full, re.IGNORECASE)
        if m_hw:
            start = max(0, m_hw.start() - 300)
            full = full[start : start + max_chars]
        else:
            full = full[:2500] + "\n...\n" + full[-(max_chars - 2500) :]
    return full, extracted_images


def _extract_doc_legacy(path: str, max_chars: int = 10000) -> tuple[str, list[str]]:
    """Извлекает текст из старого .doc (проверяет, не переименованный ли это .docx/RTF, затем UTF-16LE/CP1251)."""
    if zipfile.is_zipfile(path):
        return _extract_docx(path, max_chars=max_chars)
    try:
        with open(path, "rb") as f:
            raw = f.read()
        if raw.lstrip().startswith(b"{\\rtf"):
            txt = raw.decode("cp1251", errors="ignore")
            txt = re.sub(r"\\[a-zA-Z]+\d* ?", " ", txt)
            txt = re.sub(r"[{}]", "", txt)
            return re.sub(r"\s{2,}", " ", txt).strip()[:max_chars], []
        # Извлекаем длинные читаемые UTF-16LE фрагменты из бинарного Word 97-2003
        utf16 = raw.decode("utf-16-le", errors="ignore")
        chunks = re.findall(r"[А-Яа-яЁёA-Za-z0-9.,:;!?()\"'«»\-+*/= \t\r\n]{12,}", utf16)
        cleaned = "\n".join(c.strip() for c in chunks if any(ch.isalpha() for ch in c))
        if len(cleaned) >= 40:
            return cleaned[:max_chars], []
        cp = raw.decode("cp1251", errors="ignore")
        chunks_cp = re.findall(r"[А-Яа-яЁёA-Za-z0-9.,:;!?()\"'«»\-+*/= ]{15,}", cp)
        return "\n".join(chunks_cp)[:max_chars], []
    except OSError:
        return "", []


def extract_attachment_content(path: str | None, max_chars: int = 10000) -> tuple[str, list[str]]:
    """Извлекает текст и изображения из вложения (.docx, .doc, .pdf, текст, код, фото)."""
    if not path or not os.path.isfile(path):
        return "", []
    if is_image_file(path):
        return f"[Прикреплено изображение: {os.path.basename(path)}]", [path]

    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        text, imgs = _extract_docx(path, max_chars=max_chars)
        return text or f"[Документ {os.path.basename(path)} не содержит текста]", imgs
    if ext == ".doc":
        text, imgs = _extract_doc_legacy(path, max_chars=max_chars)
        return text or f"[Документ {os.path.basename(path)} не содержит читаемого текста]", imgs
    if ext == ".pdf":
        text, imgs = _extract_pdf(path, max_chars=max_chars)
        return text or f"[PDF {os.path.basename(path)} не содержит текстового слоя]", imgs
    if ext in {".txt", ".py", ".md", ".html", ".css", ".js", ".sql", ".json", ".csv"}:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read(max_chars), []
        except OSError:
            return "", []
    return f"[Прикреплён файл: {os.path.basename(path)}]", []


def read_attachment_preview(path: str | None, max_chars: int = 5000) -> str:
    """Читает текстовое содержимое вложения (.docx, .pdf, .txt, .py и др.) для контекста AI."""
    text, _ = extract_attachment_content(path, max_chars=max_chars)
    return text


def solve_homework_with_ai(
    subject: str,
    theme: str,
    description: str,
    attachment_text: str,
    base_url: str,
    model: str,
    api_key: str,
    mode: str = "standard",
    extra_instructions: str = "",
    image_paths: list[str] | None = None,
) -> str:
    """Генерирует решение домашнего задания через OpenAI-совместимый API или Ollama."""
    is_local = "localhost" in base_url or "127.0.0.1" in base_url
    is_keyless = is_local or "pollinations.ai" in base_url
    if not base_url or (not api_key.strip() and not is_keyless):
        # Если ключ для Gemini/OpenAI ещё не введён — автоматически используем бесплатный шлюз Pollinations
        base_url = "https://text.pollinations.ai/openai"
        model = "openai"
        is_local = False
        is_keyless = True

    mode_hints = {
        "standard": "Дай чёткое, готовое к сдаче решение: рабочий код с комментариями или структурированный ответ на русском.",
        "code_only": "Верни только чистый рабочий код, готовый к запуску и сдаче, без пояснений вокруг.",
        "detailed": "Распиши решение заданий шаг за шагом, но без переписывания теории из лекции.",
        "short": "Дай максимально краткий и точный ответ по сути заданий.",
    }
    system_prompt = (
        "Ты выполняешь домашнее задание от лица студента. Строгие правила:\n"
        "1. НЕ пиши вводные, служебные и заключительные ИИ-фразы («Ниже приведено решение», «Вот ответ», "
        "«В распознанном тексте», «Если нужно», «Надеюсь, поможет» и т.п.).\n"
        "2. НЕ переписывай теорию, конспект и определения из документа.\n"
        "3. Найди в материале именно задания/задачи/вопросы к выполнению (часто в конце документа) и выдай ТОЛЬКО их готовое решение.\n"
        "4. НЕ используй LaTeX (запрещены \\(...\\), \\[...\\], \\cdot, \\boxed, \\text, \\frac, {,} и т.п.). "
        "Пиши формулы обычным читаемым текстом с символами ·, ×, ², ³, /, =.\n"
        "5. Перед выдачей ответа перепроверь код на синтаксические ошибки, опечатки, правильность всех скобок, "
        "точек с запятой и точное соответствие ввода и вывода.\n"
        "6. Если заданий по программированию несколько (1, 2, 3...), оформляй КАЖДОЕ задание отдельно: "
        "заголовок `1. Название` и отдельный блок ```cpp ... ``` со своим `#include <iostream>` и `int main()`.\n"
        f"{mode_hints.get(mode, mode_hints['standard'])}"
    )
    user_prompt = (
        f"Предмет: {subject}\n"
        f"Тема: {theme}\n"
        f"Условие задания:\n{description}\n"
    )
    if attachment_text:
        user_prompt += f"\nСодержимое приложенного файла:\n{attachment_text}\n"
    if extra_instructions.strip():
        user_prompt += f"\nДополнительные пожелания студента:\n{extra_instructions.strip()}\n"

    encoded_images = _prepare_vision_data_urls(image_paths or [])
    if encoded_images:
        user_prompt += (
            f"\nК заданию прикреплены изображения из документа/задания ({len(encoded_images)} лист(ов)). "
            "Внимательно распознай все задания, формулы, числа и условия с изображений и напиши полное готовое решение.\n"
        )
        user_content: str | list[dict] = [{"type": "text", "text": user_prompt}]
        for img_url in encoded_images:
            user_content.append({"type": "image_url", "image_url": {"url": img_url}})
    else:
        user_content = user_prompt

    headers = {"Content-Type": "application/json"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    payload = {
        "model": model.strip() or "gpt-4o-mini",
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }

    def _post_chat(url: str, hdrs: dict, mdl: str, msgs: list[dict], req_timeout: tuple[int, int]) -> tuple[str | None, str]:
        last_err = ""
        for attempt in range(2):
            try:
                r = requests.post(
                    url,
                    json={"model": mdl, "temperature": 0.2, "messages": msgs},
                    headers=hdrs,
                    timeout=req_timeout,
                )
                if r.status_code == 200:
                    content = r.json().get("choices", [{}])[0].get("message", {}).get("content", "").strip()
                    if content:
                        return _clean_math_formatting(content), ""
                    last_err = "Пустой ответ от модели"
                else:
                    last_err = f"HTTP {r.status_code}: {r.text[:180]}"
                    if r.status_code in (400, 401, 403, 413):
                        break
            except requests.RequestException as exc:
                last_err = str(exc)
            if attempt == 0:
                time.sleep(0.8)
        return None, last_err

    req_timeout = (2, 45) if is_local else (6, 25)
    mdl_name = model.strip() or "gpt-4o-mini"

    primary_err = ""
    if base_url.strip():
        if "pollinations.ai" in base_url and encoded_images:
            ocr_text = _ocr_images(image_paths or [])
            if ocr_text:
                text_only_prompt = (
                    f"{user_prompt}\n"
                    "Ниже приведён текст, распознанный OCR со страниц/фотографий документа "
                    "(возможны латинские замены кириллицы, восстанови смысл и реши все задания):\n\n"
                    f"{ocr_text}"
                )[:12000]
                ans, primary_err = _post_chat(
                    base_url.strip(),
                    headers,
                    mdl_name,
                    [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": text_only_prompt},
                    ],
                    req_timeout,
                )
                if ans:
                    return ans

        ans, primary_err = _post_chat(base_url.strip(), headers, mdl_name, payload["messages"], req_timeout)
        if ans:
            return ans

        # Если Gemini вернул 404 (модель устарела для новых ключей) — подбираем актуальную модель автоматически
        if "404" in primary_err and "generativelanguage.googleapis.com" in base_url and api_key.strip():
            candidate_models = ["gemini-2.5-flash-lite", "gemini-3-flash-preview", "gemini-2.0-flash"]
            try:
                m_resp = requests.get(
                    f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key.strip()}",
                    timeout=10,
                )
                if m_resp.status_code == 200:
                    live_flash = [
                        m["name"].replace("models/", "")
                        for m in m_resp.json().get("models", [])
                        if "flash" in m.get("name", "").lower()
                        and "generateContent" in m.get("supportedGenerationMethods", [])
                    ]
                    if live_flash:
                        candidate_models = live_flash + candidate_models
            except requests.RequestException:
                pass

            seen_m: set[str] = {mdl_name}
            for alt_m in candidate_models:
                if alt_m in seen_m:
                    continue
                seen_m.add(alt_m)
                ans, alt_err = _post_chat(base_url.strip(), headers, alt_m, payload["messages"], req_timeout)
                if ans:
                    return ans
                primary_err = alt_err

        if "413" in primary_err and encoded_images:
            ocr_text = _ocr_images(image_paths or [])
            if ocr_text:
                text_only_prompt = (
                    f"{user_prompt}\n"
                    "Ниже приведён текст, распознанный OCR со страниц/фотографий документа:\n\n"
                    f"{ocr_text}"
                )[:12000]
                ans, _ = _post_chat(
                    base_url.strip(),
                    headers,
                    mdl_name,
                    [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": text_only_prompt},
                    ],
                    req_timeout,
                )
                if ans:
                    return ans

        # Если запрос слишком большой (413) и картинок несколько — решаем по 1 листу за раз
        if "413" in primary_err and len(encoded_images) > 1:
            parts: list[str] = []
            for idx, img_url in enumerate(encoded_images, start=1):
                part_msgs = [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": f"{user_prompt}\n(Лист {idx} из {len(encoded_images)})"},
                            {"type": "image_url", "image_url": {"url": img_url}},
                        ],
                    },
                ]
                p_ans, _ = _post_chat(base_url.strip(), headers, mdl_name, part_msgs, req_timeout)
                if p_ans:
                    parts.append(f"--- Лист {idx} ---\n{p_ans}")
            if parts:
                return "\n\n".join(parts)

    # Fallback 1: бесплатный облачный OpenAI-совместимый Vision-шлюз
    if is_local or not api_key.strip() or encoded_images:
        fb_url = "https://text.pollinations.ai/openai"
        fb_hdrs = {"Content-Type": "application/json"}
        ans, fb_err = _post_chat(fb_url, fb_hdrs, "openai", payload["messages"], (6, 25))
        if ans:
            return ans
        if "413" in fb_err:
            ocr_text = _ocr_images(image_paths or [])
            if ocr_text:
                text_only_prompt = (
                    f"{user_prompt}\n"
                    "Ниже приведён текст, распознанный OCR со страниц/фотографий документа "
                    "(возможны латинские замены кириллицы, восстанови смысл и реши все задания):\n\n"
                    f"{ocr_text}"
                )[:12000]
                ans, fb_err = _post_chat(
                    fb_url,
                    fb_hdrs,
                    "openai",
                    [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": text_only_prompt},
                    ],
                    (6, 25),
                )
                if ans:
                    return ans
        if "413" in fb_err and len(encoded_images) > 1:
            parts = []
            for idx, img_url in enumerate(encoded_images, start=1):
                part_msgs = [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": f"{user_prompt}\n(Лист {idx} из {len(encoded_images)})"},
                            {"type": "image_url", "image_url": {"url": img_url}},
                        ],
                    },
                ]
                p_ans, _ = _post_chat(fb_url, fb_hdrs, "openai", part_msgs, (6, 25))
                if p_ans:
                    parts.append(f"--- Лист {idx} ---\n{p_ans}")
            if parts:
                return "\n\n".join(parts)

    # Fallback 2: локальный структурированный шаблон, чтобы приложение не падало
    return _build_offline_solution(subject, theme, description, attachment_text, mode, primary_err)


def _build_offline_solution(
    subject: str,
    theme: str,
    description: str,
    attachment_text: str,
    mode: str,
    reason: str,
) -> str:
    """Локальный резервный генератор черновика, если Ollama и внешний AI недоступны."""
    att_note = f"\n# Контекст вложения учтён ({len(attachment_text)} симв.)" if attachment_text else ""
    if mode == "code_only" or any(w in subject.lower() for w in ("python", "алгоритм", "web", "веб", "flask", "sql", "базы")):
        return (
            f"# Предмет: {subject}\n"
            f"# Тема: {theme}\n"
            f"# Локальный черновик (внешний AI недоступен: {reason[:120]}){att_note}\n\n"
            "def solve() -> None:\n"
            f'    """Решение задания: {theme}."""\n'
            "    # TODO: дополните логику по условию задания:\n"
            f"    # {description[:200].replace(chr(10), ' ')}\n"
            '    print("Готово")\n\n\n'
            'if __name__ == "__main__":\n'
            "    solve()\n"
        )
    return (
        f"Предмет: {subject}\n"
        f"Тема: {theme}\n\n"
        "План и заготовка ответа:\n"
        f"1. Суть задания: {description}\n"
        "2. Основные этапы решения:\n"
        "   - Подготовить структуру данных / окружение.\n"
        "   - Реализовать основную часть согласно требованиям.\n"
        "   - Проверить результат на тестовых примерах.\n\n"
        f"[Примечание: локальная модель Ollama не запущена ({reason[:120]}). "
        "Запустите Ollama или укажите API Key в разделе «Настройки AI».]"
    )
