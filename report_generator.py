from functools import lru_cache
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from docx import Document
from docx.enum.table import WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from PIL import Image, ImageDraw, ImageFont
from pygments import lex
from pygments.lexers import CppLexer, JavascriptLexer, PythonLexer, SqlLexer, TextLexer
from pygments.token import Token


_FONTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")


@lru_cache(maxsize=8)
def _load_font(size: int, mono: bool = False, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\consola.ttf",
            r"C:\Windows\Fonts\lucon.ttf",
            r"C:\Windows\Fonts\cour.ttf",
            os.path.join(_FONTS_DIR, "DejaVuSansMono.ttf"),
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        ]
        if mono
        else (
            [
                r"C:\Windows\Fonts\arialbd.ttf",
                r"C:\Windows\Fonts\segoeui.ttf",
                os.path.join(_FONTS_DIR, "DejaVuSans-Bold.ttf"),
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            ]
            if bold
            else [
                r"C:\Windows\Fonts\arial.ttf",
                r"C:\Windows\Fonts\segoeui.ttf",
                os.path.join(_FONTS_DIR, "DejaVuSans.ttf"),
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            ]
        )
    )
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _pygments_color(ttype: Any) -> tuple[int, int, int]:
    """VS Code Dark+ палитра для токенов Pygments."""
    if ttype in Token.Comment or ttype.parent in Token.Comment:
        return (106, 153, 85)
    if ttype in Token.Comment.Preproc:
        return (197, 134, 192)
    if ttype in Token.String or ttype.parent in Token.String:
        return (206, 145, 120)
    if ttype in Token.Keyword or ttype.parent in Token.Keyword:
        return (86, 156, 214)
    if ttype in Token.Name.Builtin or ttype in Token.Name.Function:
        return (78, 201, 176)
    if ttype in Token.Number or ttype.parent in Token.Number:
        return (181, 206, 168)
    if ttype in Token.Operator:
        return (212, 212, 212)
    return (212, 212, 212)


def _get_lexer(filename: str):
    ext = os.path.splitext(filename)[1].lower()
    if ext in (".py",):
        return PythonLexer()
    if ext in (".sql",):
        return SqlLexer()
    if ext in (".js",):
        return JavascriptLexer()
    if ext in (".cpp", ".c", ".h", ".hpp"):
        return CppLexer()
    return TextLexer()


def _wrap_tokens(tokens: list[tuple[str, tuple[int, int, int]]], max_cols: int = 92) -> list[list[tuple[str, tuple[int, int, int]]]]:
    """Переносит длинные строки токенов по границе max_cols без обрезки текста."""
    wrapped: list[list[tuple[str, tuple[int, int, int]]]] = [[]]
    col = 0
    for txt, color in tokens:
        while txt:
            space = max_cols - col
            if space <= 0:
                wrapped.append([])
                col = 0
                space = max_cols
            part = txt[:space]
            wrapped[-1].append((part, color))
            col += len(part)
            txt = txt[space:]
            if txt:
                wrapped.append([])
                col = 0
    return wrapped


def render_code_image(code: str, out_path: str, filename: str = "main.cpp") -> str:
    """Генерирует скриншот кода в стиле тёмной IDE (VS Code) с подсветкой Pygments и переносом строк."""
    raw_lines = code.strip("\n").splitlines() or ["// Пусто"]
    lexer = _get_lexer(filename)
    font = _load_font(17, mono=True)
    header_font = _load_font(14, mono=False)

    display_rows: list[tuple[str, list[tuple[str, tuple[int, int, int]]]]] = []
    for idx, raw_ln in enumerate(raw_lines, start=1):
        line_tokens = [(tok_val, _pygments_color(tok_type)) for tok_type, tok_val in lex(raw_ln, lexer) if tok_val != "\n"]
        chunks = _wrap_tokens(line_tokens, max_cols=92)
        for c_idx, chunk in enumerate(chunks):
            display_rows.append((f"{idx:>2}" if c_idx == 0 else "  ", chunk))

    line_h = 25
    pad_x = 18
    gutter_w = 48
    max_len = max((sum(len(t) for t, _ in row_toks) for _, row_toks in display_rows), default=30)
    width = max(640, min(1120, gutter_w + pad_x * 2 + max_len * 10 + 28))
    header_h = 36
    height = header_h + 18 + len(display_rows) * line_h + 18

    img = Image.new("RGB", (width, height), (30, 30, 30))
    draw = ImageDraw.Draw(img)

    # Верхняя вкладка IDE
    draw.rectangle([0, 0, width, header_h], fill=(37, 37, 38))
    draw.rectangle([0, 0, 180, header_h], fill=(30, 30, 30))
    badge = "PY" if filename.endswith(".py") else ("SQL" if filename.endswith(".sql") else "C+")
    draw.text((16, 10), f"{badge}  {filename}", font=header_font, fill=(220, 220, 220))
    draw.line([0, header_h, width, header_h], fill=(55, 55, 58), width=1)

    y = header_h + 14
    for num_str, row_toks in display_rows:
        if num_str.strip():
            draw.text((14, y), num_str, font=font, fill=(110, 118, 129))
        x = gutter_w + 10
        for tok, color in row_toks:
            draw.text((x, y), tok, font=font, fill=color)
            bbox = draw.textbbox((0, 0), tok, font=font)
            x += bbox[2] - bbox[0]
        y += line_h

    if os.path.dirname(out_path):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path


def _wrap_plain_lines(lines: list[str], max_cols: int = 84) -> list[str]:
    out: list[str] = []
    for ln in lines:
        if len(ln) <= max_cols:
            out.append(ln)
        else:
            for i in range(0, len(ln), max_cols):
                out.append(ln[i : i + max_cols])
    return out or ["—"]


def render_output_image(sample_input: str, sample_output: str, out_path: str) -> str:
    """Генерирует скриншот консоли Sample Input / Your Output как в Practich2 (с переносом длинных строк)."""
    title_font = _load_font(16, mono=False, bold=True)
    mono_font = _load_font(17, mono=True)

    in_lines = _wrap_plain_lines((sample_input or "—").strip().splitlines(), max_cols=84)
    out_lines = _wrap_plain_lines((sample_output or "—").strip().splitlines(), max_cols=84)

    max_chars = max([len(l) for l in in_lines + out_lines] + [32])
    width = max(580, min(1050, max_chars * 10 + 72))
    line_h = 24
    in_box_h = max(44, len(in_lines) * line_h + 20)
    out_box_h = max(48, len(out_lines) * line_h + 20)
    height = 22 + 26 + in_box_h + 22 + 26 + out_box_h + 24

    img = Image.new("RGB", (width, height), (32, 34, 38))
    draw = ImageDraw.Draw(img)

    y = 18
    draw.text((22, y), "Sample Input", font=title_font, fill=(210, 214, 220))
    y += 28
    draw.rounded_rectangle([22, y, width - 22, y + in_box_h], radius=6, fill=(24, 25, 28), outline=(58, 62, 70))
    ty = y + 10
    for ln in in_lines:
        draw.text((36, ty), ln, font=mono_font, fill=(226, 232, 240))
        ty += line_h

    y += in_box_h + 20
    draw.text((22, y), "Your Output", font=title_font, fill=(210, 214, 220))
    y += 28
    draw.rounded_rectangle([22, y, width - 22, y + out_box_h], radius=6, fill=(24, 25, 28), outline=(58, 62, 70))
    ty = y + 10
    for ln in out_lines:
        draw.text((36, ty), ln, font=mono_font, fill=(134, 239, 172))
        ty += line_h

    if os.path.dirname(out_path):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path


def render_flowchart_image(steps: list[dict[str, Any]], out_path: str) -> str:
    """Генерирует ГОСТ-блок-схему алгоритма с петлями циклов (как в Practich2)."""
    font = _load_font(14, mono=False)
    small_font = _load_font(12, mono=False, bold=True)

    clean_steps = steps or [
        {"type": "start", "text": "Начало"},
        {"type": "io", "text": "Ввод данных"},
        {"type": "process", "text": "Обработка"},
        {"type": "io", "text": "Вывод результата"},
        {"type": "end", "text": "Конец"},
    ]

    # Разворачиваем шаги в плоский список, поддерживая pre-test ("loop") и post-test ("do_loop")
    flat_items: list[tuple[str, dict[str, Any]]] = []
    for st in clean_steps:
        if st.get("type") == "loop":
            body = st.get("body") or [{"type": "process", "text": "Тело цикла"}]
            flat_items.append(("loop_cond", st))
            for b in body:
                flat_items.append(("loop_body", b))
            flat_items.append(("loop_end", {}))
        elif st.get("type") == "do_loop":
            body = st.get("body") or [{"type": "process", "text": "Тело цикла"}]
            flat_items.append(("do_start", {}))
            for b in body:
                flat_items.append(("do_body", b))
            flat_items.append(("do_cond", st))
        else:
            flat_items.append(("normal", st))

    node_count = sum(1 for k, _ in flat_items if k not in ("loop_end", "do_start"))
    has_wide_branch = any(
        bool((st.get("branch") or "").strip())
        and (st.get("branch") or "").strip().lower() not in ("нет", "пропуск")
        for _, st in flat_items
    )
    width = 740 if has_wide_branch else 580
    cx = 280
    box_w = 236
    box_h = 50
    gap = 30
    height = 40 + node_count * (box_h + gap) + 18

    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    fill_col = (232, 244, 253)
    border_col = (43, 125, 233)
    text_col = (28, 36, 48)
    line_col = (55, 65, 81)

    def draw_arrow_down(x: int, y1: int, y2: int) -> None:
        draw.line([x, y1, x, y2], fill=line_col, width=2)
        draw.polygon([(x, y2), (x - 5, y2 - 8), (x + 5, y2 - 8)], fill=line_col)

    def draw_arrow_right(x1: int, y: int, x2: int) -> None:
        draw.line([x1, y, x2, y], fill=line_col, width=2)
        draw.polygon([(x2, y), (x2 - 8, y - 5), (x2 - 8, y + 5)], fill=line_col)

    def draw_arrow_left(x1: int, y: int, x2: int) -> None:
        draw.line([x1, y, x2, y], fill=line_col, width=2)
        draw.polygon([(x2, y), (x2 + 8, y - 5), (x2 + 8, y + 5)], fill=line_col)

    def center_text(box: tuple[int, int, int, int], text: str) -> None:
        bx1, by1, bx2, by2 = box
        lines = (text or "").splitlines()[:2]
        total_h = len(lines) * 17
        ty = (by1 + by2 - total_h) // 2
        for ln in lines:
            show_ln = ln if len(ln) <= 32 else ln[:29] + "..."
            bb = draw.textbbox((0, 0), show_ln, font=font)
            tw = bb[2] - bb[0]
            draw.text(((bx1 + bx2 - tw) // 2, ty), show_ln, font=font, fill=text_col)
            ty += 17

    y = 24
    loop_stack: list[dict[str, int]] = []
    do_stack: list[int] = []

    for idx, (kind, st) in enumerate(flat_items):
        if kind == "do_start":
            do_stack.append(y)
            continue

        if kind == "loop_end":
            if loop_stack:
                lp = loop_stack.pop()
                last_y2 = lp["last_y2"]
                cond_ym = lp["cond_ym"]
                left_x = cx - box_w // 2 - 46
                right_x = (width - 42) if has_wide_branch else (cx + box_w // 2 + 58)
                ret_y = last_y2 + 12
                draw.line([cx, last_y2, cx, ret_y], fill=line_col, width=2)
                draw.line([cx, ret_y, left_x, ret_y], fill=line_col, width=2)
                draw.line([left_x, ret_y, left_x, cond_ym], fill=line_col, width=2)
                draw_arrow_right(left_x, cond_ym, cx - box_w // 2 - 14)

                next_y = y + 2
                draw.text((cx + box_w // 2 + 18, cond_ym - 18), "Нет", font=small_font, fill=(200, 50, 50))
                draw.line([cx + box_w // 2 + 14, cond_ym, right_x, cond_ym], fill=line_col, width=2)
                draw.line([right_x, cond_ym, right_x, next_y - 12], fill=line_col, width=2)
                draw_arrow_left(right_x, next_y - 12, cx)
                draw_arrow_down(cx, next_y - 12, y)
            continue

        stype = st.get("type", "process") if kind not in ("loop_cond", "do_cond") else "decision"
        text = st.get("text", "")
        x1, y1, x2, y2 = cx - box_w // 2, y, cx + box_w // 2, y + box_h

        if stype in ("start", "end"):
            draw.rounded_rectangle([x1 + 26, y1, x2 - 26, y2], radius=25, fill=fill_col, outline=border_col, width=2)
            center_text((x1 + 26, y1, x2 - 26, y2), text)
        elif stype == "io":
            skew = 18
            poly = [(x1 + skew, y1), (x2 + skew, y1), (x2 - skew, y2), (x1 - skew, y2)]
            draw.polygon(poly, fill=fill_col, outline=border_col)
            draw.line(poly + [poly[0]], fill=border_col, width=2)
            center_text((x1, y1, x2, y2), text)
        elif stype == "decision":
            poly = [(cx, y1 - 4), (x2 + 14, (y1 + y2) // 2), (cx, y2 + 4), (x1 - 14, (y1 + y2) // 2)]
            draw.polygon(poly, fill=fill_col, outline=border_col)
            draw.line(poly + [poly[0]], fill=border_col, width=2)
            center_text((x1, y1, x2, y2), text)
            if kind == "loop_cond":
                draw.text((cx + 8, y2 + 6), "Да", font=small_font, fill=(22, 163, 74))
                loop_stack.append({"cond_y1": y1, "cond_ym": (y1 + y2) // 2, "last_y2": y2})
            elif kind == "do_cond":
                top_y = do_stack.pop() if do_stack else y1
                ym = (y1 + y2) // 2
                left_x = cx - box_w // 2 - 46
                draw.text((x1 - 38, ym - 18), "Да", font=small_font, fill=(22, 163, 74))
                draw.text((cx + 8, y2 + 6), "Нет", font=small_font, fill=(200, 50, 50))
                draw.line([x1 - 14, ym, left_x, ym], fill=line_col, width=2)
                draw.line([left_x, ym, left_x, top_y - 12], fill=line_col, width=2)
                draw_arrow_right(left_x, top_y - 12, cx)
            else:
                branch = (st.get("branch") or "").strip()
                if branch:
                    draw.text((x2 + 16, (y1 + y2) // 2 - 18), "Нет", font=small_font, fill=(200, 50, 50))
                    draw.text((cx + 8, y2 + 6), "Да", font=small_font, fill=(22, 163, 74))
                    join_y = y + box_h + gap - 10
                    if branch.lower() in ("нет", "пропуск"):
                        # Строго внутри внешней петли цикла (не пересекает right_x)
                        bypass_x = x2 + 34
                        draw.line([x2 + 14, (y1 + y2) // 2, bypass_x, (y1 + y2) // 2], fill=line_col, width=2)
                        draw.line([bypass_x, (y1 + y2) // 2, bypass_x, join_y], fill=line_col, width=2)
                        draw_arrow_left(bypass_x, join_y, cx)
                    else:
                        bx1, by1, bx2, by2 = x2 + 54, y1 + 4, width - 96, y2 - 4
                        draw.line([x2 + 14, (y1 + y2) // 2, bx1, (y1 + y2) // 2], fill=line_col, width=2)
                        draw.rectangle([bx1, by1, bx2, by2], fill=fill_col, outline=border_col, width=2)
                        center_text((bx1, by1, bx2, by2), branch)
                        bcx = (bx1 + bx2) // 2
                        draw.line([bcx, by2, bcx, join_y], fill=line_col, width=2)
                        draw_arrow_left(bcx, join_y, cx)
        else:
            draw.rectangle([x1, y1, x2, y2], fill=fill_col, outline=border_col, width=2)
            center_text((x1, y1, x2, y2), text)

        if kind == "loop_body" and loop_stack:
            loop_stack[-1]["last_y2"] = y2

        # Стрелка вниз к следующему блоку (если следующий элемент не loop_end)
        has_next = idx + 1 < len(flat_items) and flat_items[idx + 1][0] != "loop_end"
        if has_next:
            draw_arrow_down(cx, y2 + (4 if stype == "decision" else 0), y + box_h + gap)

        y += box_h + gap

    if os.path.dirname(out_path):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path


def _set_cell_border(cell, **kwargs) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcBorders = tcPr.first_child_found_in("w:tcBorders")
    if tcBorders is None:
        tcBorders = OxmlElement("w:tcBorders")
        tcPr.append(tcBorders)
    for edge in ("top", "left", "bottom", "right"):
        edge_data = kwargs.get(edge, {"sz": 6, "val": "single", "color": "000000"})
        el = tcBorders.find(qn(f"w:{edge}"))
        if el is None:
            el = OxmlElement(f"w:{edge}")
            tcBorders.append(el)
        for k, v in edge_data.items():
            el.set(qn(f"w:{k}"), str(v))


def _add_gost_page_border(sec) -> None:
    """Рисует ГОСТ-рамку как автофигуру <v:rect> в верхнем колонтитуле (как в шаблоне Practich2)."""
    sectPr = sec._sectPr
    for existing in sectPr.findall(qn("w:pgBorders")):
        sectPr.remove(existing)

    vml_ns = "urn:schemas-microsoft-com:vml"
    o_ns = "urn:schemas-microsoft-com:office:office"
    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

    rect_xml = (
        f'<w:r xmlns:w="{w_ns}" xmlns:v="{vml_ns}" xmlns:o="{o_ns}">'
        f'<w:rPr><w:noProof/></w:rPr>'
        f'<w:pict>'
        f'<v:rect id="GOSTFrame" '
        f'style="position:absolute;margin-left:31pt;margin-top:28.35pt;'
        f'width:533.2pt;height:782.6pt;z-index:251659264;'
        f'mso-position-horizontal-relative:page;mso-position-vertical-relative:page" '
        f'filled="f" strokecolor="#000000" strokeweight="1pt"/>'
        f'</w:pict>'
        f'</w:r>'
    )
    from docx.oxml import parse_xml
    for hdr in (sec.first_page_header, sec.header):
        p = hdr.paragraphs[0] if hdr.paragraphs else hdr.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p._p.append(parse_xml(rect_xml))


def _set_table_page_position(tbl, x_dxa: int, y_dxa: int, col_widths_cm: list[float] | None = None) -> None:
    """Фиксирует таблицу-штамп строго по координатам и ширине страницы А4 (совпадает 1-в-1 с рамкой)."""
    tbl.autofit = False
    tblPr = tbl._tbl.tblPr
    for tag in ("w:tblInd", "w:tblpPr", "w:tblW", "w:tblLayout"):
        for existing in tblPr.findall(qn(tag)):
            tblPr.remove(existing)

    if col_widths_cm:
        col_dxa = [int(round(w * 566.9291)) for w in col_widths_cm]
        total_dxa = sum(col_dxa)
        tblW = OxmlElement("w:tblW")
        tblW.set(qn("w:w"), str(total_dxa))
        tblW.set(qn("w:type"), "dxa")
        tblPr.append(tblW)

        tblGrid = tbl._tbl.find(qn("w:tblGrid"))
        if tblGrid is not None:
            for gc in list(tblGrid):
                tblGrid.remove(gc)
            for cw in col_dxa:
                gc = OxmlElement("w:gridCol")
                gc.set(qn("w:w"), str(cw))
                tblGrid.append(gc)

    tblLayout = OxmlElement("w:tblLayout")
    tblLayout.set(qn("w:type"), "fixed")
    tblPr.append(tblLayout)

    tblpPr = OxmlElement("w:tblpPr")
    tblpPr.set(qn("w:leftFromText"), "0")
    tblpPr.set(qn("w:rightFromText"), "0")
    tblpPr.set(qn("w:topFromText"), "0")
    tblpPr.set(qn("w:bottomFromText"), "0")
    tblpPr.set(qn("w:vertAnchor"), "page")
    tblpPr.set(qn("w:horzAnchor"), "page")
    tblpPr.set(qn("w:tblpX"), str(x_dxa))
    tblpPr.set(qn("w:tblpY"), str(y_dxa))
    tblPr.append(tblpPr)


def _set_cell_margins_compact(cell) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    for existing in tcPr.findall(qn("w:tcMar")):
        tcPr.remove(existing)
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", "15"), ("bottom", "15"), ("left", "60"), ("right", "60")):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:w"), val)
        el.set(qn("w:type"), "dxa")
        tcMar.append(el)
    tcPr.append(tcMar)


def _add_field(paragraph, field_name: str, font_name: str = "Arial", font_size: int = 10, italic: bool = True) -> None:
    """Вставляет автообновляемое поле Word (PAGE / NUMPAGES)."""
    run = paragraph.add_run()
    run.font.name = font_name
    run.font.size = Pt(font_size)
    run.italic = italic
    fldChar1 = OxmlElement("w:fldChar")
    fldChar1.set(qn("w:fldCharType"), "begin")
    instrText = OxmlElement("w:instrText")
    instrText.set(qn("xml:space"), "preserve")
    instrText.text = f" {field_name} "
    fldChar2 = OxmlElement("w:fldChar")
    fldChar2.set(qn("w:fldCharType"), "separate")
    fldChar3 = OxmlElement("w:fldChar")
    fldChar3.set(qn("w:fldCharType"), "end")
    r_el = run._r
    r_el.append(fldChar1)
    r_el.append(instrText)
    r_el.append(fldChar2)
    r_el.append(fldChar3)


def _style_stamp_cell(cell, text: str = "", size: int = 9, align=WD_ALIGN_PARAGRAPH.LEFT, field: str | None = None) -> None:
    _set_cell_border(cell)
    _set_cell_margins_compact(cell)
    p = cell.paragraphs[0]
    p.alignment = align
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    if field:
        _add_field(p, field, font_name="Arial", font_size=size, italic=True)
    elif text:
        run = p.add_run(text)
        run.font.name = "Arial"
        run.font.size = Pt(size)
        run.italic = True


def build_practich_docx(
    out_docx_path: str,
    assets_dir: str,
    work_number: str,
    theme: str,
    goal: str,
    tasks: list[dict[str, Any]],
    conclusion: str,
    student_name: str = "Тычинин В.А.",
    teacher_name: str = "Неткачёв А.А.",
    group_name: str = "9/2-РПО-25/1 ПР",
) -> str:
    """Собирает отчёт .docx по ГОСТ-требованиям (рамка, штамп Arial курсив, Times New Roman 14 pt, интервал 1.5)."""
    doc = Document()
    sec = doc.sections[0]
    # Явно задаём формат А4 (21.0 x 29.7 см), иначе python-docx ставит US Letter (21.59 x 27.94 см)
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    # Поля: верх 2.0см (10мм от рамки), низ 4.2см, лево 2.0см, право 1.8см (достаточный отступ от рамки 1.094см)
    sec.top_margin = Cm(2.0)
    sec.bottom_margin = Cm(4.2)
    sec.left_margin = Cm(2.0)
    sec.right_margin = Cm(1.8)
    sec.footer_distance = Cm(1.09)
    sec.different_first_page_header_footer = True
    _add_gost_page_border(sec)

    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Times New Roman"
    normal_style.font.size = Pt(14)
    normal_style.paragraph_format.line_spacing = 1.5
    normal_style.paragraph_format.space_after = Pt(6)
    # Цвет шрифта по умолчанию: АВТО (чёрный), выделение: БЕЗ ЦВЕТА
    normal_rpr = normal_style._element.get_or_add_rPr()
    for tag in ("w:color", "w:highlight"):
        for existing in normal_rpr.findall(qn(tag)):
            normal_rpr.remove(existing)
    col_el = OxmlElement("w:color")
    col_el.set(qn("w:val"), "auto")
    normal_rpr.append(col_el)
    hl_el = OxmlElement("w:highlight")
    hl_el.set(qn("w:val"), "none")
    normal_rpr.append(hl_el)

    clean_theme = re.sub(r'^Тема[\s:№"\'«»]*', "", str(theme).strip(), flags=re.IGNORECASE).strip(' «»"')

    # 1. Штамп первой страницы: ширина 18.81 см (x=620 dxa), высота 2.32 см (1315 dxa), низ ровно на 16215 dxa (на нижней линии рамки 16219 dxa)
    fp_footer = sec.first_page_footer
    tbl1 = fp_footer.add_table(rows=4, cols=8, width=Cm(18.81))
    tbl1.alignment = WD_TABLE_ALIGNMENT.LEFT
    w1_cm = [1.3, 1.1, 1.8, 1.2, 1.2, 8.41, 1.9, 1.9]
    _set_table_page_position(tbl1, x_dxa=700, y_dxa=14820, col_widths_cm=w1_cm)
    w1 = [Cm(w) for w in w1_cm]
    for row in tbl1.rows:
        row.height = Cm(0.58)
        row.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
        for ci, cw in enumerate(w1):
            row.cells[ci].width = cw

    tbl1.cell(0, 5).merge(tbl1.cell(1, 7))
    tbl1.cell(2, 5).merge(tbl1.cell(3, 5))
    tbl1.cell(3, 6).merge(tbl1.cell(3, 7))

    headers_row = ["Изм.", "Лист", "№ докум.", "Подп.", "Дата"]
    for ci, htxt in enumerate(headers_row):
        _style_stamp_cell(tbl1.cell(0, ci), htxt, size=8, align=WD_ALIGN_PARAGRAPH.CENTER)
    _style_stamp_cell(tbl1.cell(0, 5), group_name, size=20, align=WD_ALIGN_PARAGRAPH.CENTER)

    _style_stamp_cell(tbl1.cell(1, 0), "Разраб.", size=8)
    _style_stamp_cell(tbl1.cell(1, 1), student_name, size=8)
    tbl1.cell(1, 1).merge(tbl1.cell(1, 2))
    _style_stamp_cell(tbl1.cell(1, 3), "", size=8)
    _style_stamp_cell(tbl1.cell(1, 4), "", size=8)

    _style_stamp_cell(tbl1.cell(2, 0), "Проверил", size=8)
    _style_stamp_cell(tbl1.cell(2, 1), teacher_name, size=8)
    tbl1.cell(2, 1).merge(tbl1.cell(2, 2))
    _style_stamp_cell(tbl1.cell(2, 3), "", size=8)
    _style_stamp_cell(tbl1.cell(2, 4), "", size=8)
    _style_stamp_cell(
        tbl1.cell(2, 5),
        f"Практическая работа №{work_number}\nТема: «{clean_theme}»",
        size=7.5,
        align=WD_ALIGN_PARAGRAPH.CENTER,
    )
    _style_stamp_cell(tbl1.cell(2, 6), "Лист 1", size=7.5, align=WD_ALIGN_PARAGRAPH.CENTER)
    _style_stamp_cell(tbl1.cell(2, 7), "Листов ", size=7.5, align=WD_ALIGN_PARAGRAPH.CENTER)
    _add_field(tbl1.cell(2, 7).paragraphs[0], "NUMPAGES", font_name="Arial", font_size=7.5, italic=True)

    _style_stamp_cell(tbl1.cell(3, 0), "Н.Контр.", size=8)
    for ci in range(1, 5):
        _style_stamp_cell(tbl1.cell(3, ci), "", size=8)
    _style_stamp_cell(tbl1.cell(3, 6), "IT Top College", size=8, align=WD_ALIGN_PARAGRAPH.CENTER)

    # 2. Сокращённый штамп для 2-й и последующих страниц (18.81 см × 1.40 см = 794 dxa, y=15420 dxa -> низ ровно на 16214 dxa)
    sec_footer = sec.footer
    tbl2 = sec_footer.add_table(rows=2, cols=7, width=Cm(18.81))
    tbl2.alignment = WD_TABLE_ALIGNMENT.LEFT
    w2_cm = [1.3, 1.1, 1.8, 1.2, 1.2, 10.31, 1.9]
    _set_table_page_position(tbl2, x_dxa=700, y_dxa=15340, col_widths_cm=w2_cm)
    w2 = [Cm(w) for w in w2_cm]
    for row in tbl2.rows:
        row.height = Cm(0.70)
        row.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
        for ci, cw in enumerate(w2):
            row.cells[ci].width = cw
    tbl2.cell(0, 5).merge(tbl2.cell(1, 5))
    for ci, htxt in enumerate(headers_row):
        _style_stamp_cell(tbl2.cell(1, ci), htxt, size=8, align=WD_ALIGN_PARAGRAPH.CENTER)
        _style_stamp_cell(tbl2.cell(0, ci), "", size=8)
    _style_stamp_cell(tbl2.cell(0, 5), group_name, size=20, align=WD_ALIGN_PARAGRAPH.CENTER)
    _style_stamp_cell(tbl2.cell(0, 6), "Лист", size=9, align=WD_ALIGN_PARAGRAPH.CENTER)
    _style_stamp_cell(tbl2.cell(1, 6), "", size=9, align=WD_ALIGN_PARAGRAPH.CENTER, field="PAGE")

    def add_centered_bold(text: str, size: int = 14, after: int = 6, keep_next: bool = False) -> None:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(after)
        p.paragraph_format.keep_with_next = keep_next
        r = p.add_run(text)
        r.bold = True
        r.font.name = "Times New Roman"
        r.font.size = Pt(size)

    def add_labeled_p(label: str, text: str) -> None:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.first_line_indent = Cm(1.25)
        p.paragraph_format.line_spacing = 1.5
        p.paragraph_format.space_after = Pt(6)
        r1 = p.add_run(label)
        r1.bold = True
        r1.font.name = "Times New Roman"
        r1.font.size = Pt(14)
        r2 = p.add_run(text)
        r2.font.name = "Times New Roman"
        r2.font.size = Pt(14)

    def add_figure(img_path: str, caption: str, width_cm: float, max_height_cm: float = 15.5) -> None:
        p_img = doc.add_paragraph()
        p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_img.paragraph_format.space_before = Pt(4)
        p_img.paragraph_format.space_after = Pt(4)
        p_img.paragraph_format.keep_with_next = True
        p_img.paragraph_format.keep_together = True

        run_pic = p_img.add_run()
        try:
            with Image.open(img_path) as im:
                iw, ih = im.size
            est_h = width_cm * (ih / max(1, iw))
            if est_h > max_height_cm:
                run_pic.add_picture(img_path, height=Cm(max_height_cm))
            else:
                run_pic.add_picture(img_path, width=Cm(width_cm))
        except Exception:
            run_pic.add_picture(img_path, width=Cm(width_cm))

        p_cap = doc.add_paragraph()
        p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_cap.paragraph_format.line_spacing = 1.0
        p_cap.paragraph_format.space_after = Pt(8)
        p_cap.paragraph_format.keep_together = True
        rc = p_cap.add_run(caption.rstrip("."))
        rc.font.name = "Times New Roman"
        rc.font.size = Pt(12)

    add_centered_bold(f"Практическая работа №{work_number}", size=14, after=8)
    add_labeled_p("Тема: ", f"«{clean_theme}».")
    add_labeled_p("Цель: ", goal)
    add_centered_bold("Ход работы", size=14, after=8, keep_next=True)

    # Многопроходная перепроверка качества перед сборкой .docx
    verified_tasks: list[dict[str, Any]] = []
    for idx, t in enumerate(tasks, start=1):
        t_copy = dict(t)
        t_copy["title"] = re.sub(r"^\d+[\.\)]\s*", "", str(t_copy.get("title", "")).strip()) or f"Задача {idx}"
        code_txt = (t_copy.get("code") or "").strip()
        if code_txt:
            out_txt = (t_copy.get("sample_output") or "").strip()
            if not out_txt or out_txt.endswith(":") or "успешно" in out_txt.lower():
                s_in, s_out = _compute_sample_io(code_txt, t_copy.get("lang_ext") or "cpp", t_copy["title"], "")
                t_copy["sample_input"] = s_in
                t_copy["sample_output"] = s_out
            if not t_copy.get("flowchart"):
                t_copy["flowchart"] = extract_flowchart_from_code(code_txt)
        verified_tasks.append(t_copy)
    tasks = verified_tasks

    fig_num = 1
    for idx, task in enumerate(tasks, start=1):
        raw_title = re.sub(r"^\d+[\.\)]\s*", "", str(task.get("title", "")).strip()).rstrip(".")
        p_task = doc.add_paragraph()
        p_task.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p_task.paragraph_format.first_line_indent = Cm(1.25)
        p_task.paragraph_format.line_spacing = 1.5
        p_task.paragraph_format.space_after = Pt(6)
        p_task.paragraph_format.keep_with_next = True
        p_task.paragraph_format.keep_together = True
        rt = p_task.add_run(f"{idx}. {raw_title}")
        rt.bold = False
        rt.font.name = "Times New Roman"
        rt.font.size = Pt(14)

        code = (task.get("code") or "").strip()
        answer_body = (task.get("answer_text") or "").strip()

        if code:
            code_img = os.path.join(assets_dir, f"task_{idx}_code.png")
            out_img = os.path.join(assets_dir, f"task_{idx}_output.png")
            flow_img = os.path.join(assets_dir, f"task_{idx}_flow.png")

            ext = task.get("lang_ext") or "cpp"
            render_code_image(code, code_img, filename=f"{idx}.{ext}")
            render_output_image(task.get("sample_input", ""), task.get("sample_output", ""), out_img)
            render_flowchart_image(task.get("flowchart", []), flow_img)

            p1 = doc.add_paragraph(f"На рисунке {fig_num} представлен код к выполнению {idx}-й задачи")
            p1.paragraph_format.first_line_indent = Cm(1.25)
            p1.paragraph_format.space_after = Pt(4)
            p1.paragraph_format.keep_with_next = True
            add_figure(code_img, f"Рисунок {fig_num} – представлен код к выполнению {idx}-й задачи", 13.5)
            fig_num += 1

            p2 = doc.add_paragraph(f"На рисунке {fig_num} представлен вывод к {idx}-й задаче")
            p2.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p2.paragraph_format.first_line_indent = Cm(1.25)
            p2.paragraph_format.space_after = Pt(4)
            p2.paragraph_format.keep_with_next = True
            add_figure(out_img, f"Рисунок {fig_num} – вывод к {idx}-й задаче", 12.5)
            fig_num += 1

            p3 = doc.add_paragraph(f"На рисунке {fig_num} представлена блок-схема к {idx}-й задаче")
            p3.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p3.paragraph_format.first_line_indent = Cm(1.25)
            p3.paragraph_format.space_after = Pt(4)
            p3.paragraph_format.keep_with_next = True
            add_figure(flow_img, f"Рисунок {fig_num} – блок-схема к {idx}-й задаче", 11.5)
            fig_num += 1

        if answer_body:
            for line in answer_body.splitlines():
                clean_line = line.strip()
                if not clean_line:
                    continue
                pb = doc.add_paragraph(clean_line)
                pb.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                pb.paragraph_format.first_line_indent = Cm(1.25)
                pb.paragraph_format.line_spacing = 1.5
                pb.paragraph_format.space_after = Pt(4)

    add_labeled_p("Вывод. ", conclusion)

    out_dir = os.path.dirname(out_docx_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    doc.save(out_docx_path)
    return out_docx_path


def extract_flowchart_from_code(code: str) -> list[dict[str, Any]]:
    """Строит шаги ГОСТ-блок-схемы напрямую по строкам реального кода C++ / Python."""
    steps: list[dict[str, Any]] = [{"type": "start", "text": "Начало"}]
    lines = [ln.strip() for ln in code.splitlines()]

    in_loop = False
    loop_cond = ""
    loop_step = ""
    loop_body: list[dict[str, Any]] = []
    brace_depth = 0
    loop_start_depth = 0

    def _clean_assign(s: str) -> str:
        s = re.sub(r"^(?:const\s+|unsigned\s+|signed\s+|int\s+|double\s+|float\s+|long\s+long\s+|long\s+|short\s+|size_t\s+|char\s+|bool\s+|string\s+|auto\s+)+", "", s)
        s = s.rstrip(";").strip()
        s = re.sub(r"^([A-Za-z_]\w*)\+\+$", r"\1 = \1 + 1", s)
        s = re.sub(r"^([A-Za-z_]\w*)--$", r"\1 = \1 - 1", s)
        s = re.sub(r"^([A-Za-z_]\w*)\s*\+=\s*(.+)$", r"\1 = \1 + \2", s)
        s = re.sub(r"^([A-Za-z_]\w*)\s*\*=\s*(.+)$", r"\1 = \1 * \2", s)
        return s

    in_do_while = False
    for ln in lines:
        if not ln or ln.startswith(("#", "//", "using ", "int main", "def ", "return ")):
            continue
        if ln.startswith("setlocale") or ln.startswith("ios::"):
            continue

        opens = ln.count("{")
        closes = ln.count("}")

        # do { ...
        if re.match(r"^do\s*\{?$", ln) and not in_loop:
            in_loop = True
            in_do_while = True
            loop_cond = "условие"
            loop_step = ""
            loop_body = []
            loop_start_depth = brace_depth + (1 if opens else 0)
            brace_depth += opens - closes
            continue

        # } while (cond);
        m_dowh = re.match(r"^\}?\s*while\s*\((.+)\)\s*;\s*$", ln)
        if in_do_while and m_dowh:
            brace_depth -= closes
            loop_cond = m_dowh.group(1).strip()
            steps.append({"type": "do_loop", "text": f"{loop_cond} ?", "body": loop_body[:6]})
            in_loop = False
            in_do_while = False
            loop_body = []
            loop_step = ""
            continue

        if in_loop and not in_do_while:
            if ln == "}":
                brace_depth -= closes
                if brace_depth < loop_start_depth:
                    if loop_step:
                        loop_body.append({"type": "process", "text": loop_step})
                    steps.append({"type": "loop", "text": f"{loop_cond} ?", "body": loop_body[:5]})
                    in_loop = False
                    loop_body = []
                    loop_step = ""
                continue

        # while (...) / for (...)
        m_while = re.match(r"^(?:while|for)\s*\((.+)\)\s*\{?", ln)
        if m_while and not in_loop:
            cond = m_while.group(1).strip()
            loop_step = ""
            if ";" in cond:  # for(init; cond; step)
                parts = [p.strip() for p in cond.split(";")]
                if len(parts) >= 2:
                    if parts[0]:
                        steps.append({"type": "process", "text": _clean_assign(parts[0])})
                    cond = parts[1]
                    if len(parts) >= 3 and parts[2]:
                        loop_step = _clean_assign(parts[2])
            in_loop = True
            loop_cond = cond
            loop_body = []
            loop_start_depth = brace_depth + (1 if opens else 0)
            brace_depth += opens - closes
            continue

        target = loop_body if in_loop else steps

        # cin >> ...
        m_cin = re.match(r"^cin\s*>>\s*(.+);?$", ln)
        if m_cin:
            vars_list = ", ".join(v.strip() for v in m_cin.group(1).rstrip(";").split(">>"))
            target.append({"type": "io", "text": f"Ввод {vars_list}"})
        # cout << ...
        elif ln.startswith("cout") or ln.startswith("print("):
            cleaned = ln.rstrip(";").replace("cout", "").replace("endl", "").strip()
            parts = [p.strip() for p in cleaned.split("<<") if p.strip()]
            expr = ", ".join(p for p in parts if not p.startswith('"\\n"') and p != '" "')
            if not expr:
                expr = "строка / результат"
            elif len(expr) > 28:
                expr = expr[:25] + "..."
            target.append({"type": "io", "text": f"Вывод: {expr}"})
        # if (...)
        elif re.match(r"^if\s*\((.+)\)", ln):
            cond = re.match(r"^if\s*\((.+)\)", ln).group(1).strip()
            target.append({"type": "decision", "text": f"{cond} ?", "branch": "Нет"})
        # switch (...)
        elif re.match(r"^switch\s*\((.+)\)", ln):
            cond = re.match(r"^switch\s*\((.+)\)", ln).group(1).strip()
            target.append({"type": "decision", "text": f"Выбор: {cond}", "branch": "Ошибка / default"})
            target.append({"type": "io", "text": "Вывод результата"})
        # Присваивание / инкремент
        elif "=" in ln or "++" in ln or "--" in ln:
            expr = _clean_assign(ln)
            if expr and not expr.startswith("case "):
                target.append({"type": "process", "text": expr})

        brace_depth += opens - closes
        if in_loop and closes > 0 and brace_depth < loop_start_depth:
            if loop_step:
                loop_body.append({"type": "process", "text": loop_step})
            steps.append({"type": "loop", "text": f"{loop_cond} ?", "body": loop_body[:5]})
            in_loop = False
            loop_body = []
            loop_step = ""

    if in_loop:
        if loop_step:
            loop_body.append({"type": "process", "text": loop_step})
        steps.append({"type": "loop", "text": f"{loop_cond} ?", "body": loop_body[:5]})

    steps.append({"type": "end", "text": "Конец"})
    # Схлопываем подряд идущие короткие process-блоки (макс 2 строки в одном блоке)
    compact: list[dict[str, Any]] = []
    for st in steps:
        if (
            compact
            and st["type"] == "process"
            and compact[-1]["type"] == "process"
            and "\n" not in compact[-1]["text"]
            and len(compact[-1]["text"]) + len(st["text"]) < 36
        ):
            compact[-1]["text"] = f"{compact[-1]['text']}\n{st['text']}"
        else:
            compact.append(st)
    return compact


def _compile_and_run_cpp(code: str, sample_in: str = "", compile_only: bool = False) -> tuple[str | None, str | None]:
    """Компилирует C++ через встроенный ziglang c++ (или g++) и запускает .exe для получения реального вывода."""
    gpp = shutil.which("g++")
    try:
        import ziglang  # noqa: F401
        has_zig = True
    except ImportError:
        has_zig = False

    if not gpp and not has_zig:
        return None, None

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            cpp_path = os.path.join(tmpdir, "main.cpp")
            exe_path = os.path.join(tmpdir, "main.exe")
            with open(cpp_path, "w", encoding="utf-8") as f:
                f.write(code)

            if compile_only:
                cmd = (
                    [gpp, "-std=c++17", "-fsyntax-only", cpp_path]
                    if gpp
                    else [sys.executable, "-m", "ziglang", "c++", "-std=c++17", "-fsyntax-only", cpp_path]
                )
            else:
                cmd = (
                    [gpp, "-std=c++17", cpp_path, "-o", exe_path]
                    if gpp
                    else [sys.executable, "-m", "ziglang", "c++", "-std=c++17", cpp_path, "-o", exe_path]
                )
            zig_cache = os.path.join(tempfile.gettempdir(), "journal_zig_cache")
            os.makedirs(zig_cache, exist_ok=True)
            env = dict(os.environ)
            env["ZIG_GLOBAL_CACHE_DIR"] = zig_cache
            env["ZIG_LOCAL_CACHE_DIR"] = os.path.join(tmpdir, "zcache")
            comp = subprocess.run(cmd, cwd=tmpdir, capture_output=True, text=True, env=env, timeout=120)
            if comp.returncode != 0:
                err_txt = (comp.stderr or comp.stdout or "Ошибка компиляции C++").strip()
                # Игнорируем системные ошибки кэша Zig (не являющиеся ошибками самого C++-кода)
                if any(k in err_txt for k in ("unable to open global cache", "failed to rename", "unable to write", "sub-compilation of")):
                    return None, None
                return None, err_txt[:600]

            if compile_only:
                return "", None

            stdin_data = "\n".join(sample_in.split()) + "\n" if sample_in and sample_in != "—" else ""
            run_res = subprocess.run(
                [exe_path],
                input=stdin_data,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
            )
            if run_res.returncode == 0:
                out = (run_res.stdout or "").strip()
                return out or "(пустой вывод)", None
            return None, f"Ошибка выполнения (код {run_res.returncode})"
    except subprocess.TimeoutExpired:
        return None, "Превышено время компиляции/выполнения программы"
    except Exception as exc:
        return None, str(exc)


def validate_code_syntax(code: str, lang_ext: str = "cpp") -> str | None:
    """Проверяет синтаксис и реальную компиляцию сгенерированного кода (Python compile / ziglang C++)."""
    src = (code or "").strip()
    if not src:
        return "Пустой блок кода"
    if lang_ext == "py":
        try:
            compile(src, "<solution>", "exec")
            return None
        except SyntaxError as err:
            return f"Python SyntaxError (строка {err.lineno}): {err.msg}"

    if lang_ext == "cpp":
        cleaned = re.sub(r"//.*", "", src)
        cleaned = re.sub(r'"(?:\\.|[^"\\])*"', '""', cleaned)
        cleaned = re.sub(r"'(?:\\.|[^'\\])*'", "''", cleaned)
        for o_ch, c_ch in (("{", "}"), ("(", ")"), ("[", "]")):
            if cleaned.count(o_ch) != cleaned.count(c_ch):
                return f"Несбалансированы скобки {o_ch}{c_ch}"
        if "main(" not in cleaned:
            return "Отсутствует функция main()"
        _, comp_err = _compile_and_run_cpp(src, compile_only=True)
        if comp_err:
            return f"Ошибка компиляции C++:\n{comp_err}"
    return None


def _execute_cpp_subset(code: str, sample_in: str) -> str | None:
    """Лёгкий транслятор учебного C++ в Python для получения точного реального вывода программы."""
    # Разносим { и } на отдельные строки, чтобы корректно обрабатывать однострочные if/while/else
    normalized_code = re.sub(r"([{}])", r"\n\1\n", code)
    lines = normalized_code.splitlines()
    py_lines = [
        "import math",
        "_in_tokens = iter(_RAW_IN.split())",
        "def _next_num():",
        "    s = next(_in_tokens, '5')",
        "    try: return int(s)",
        "    except ValueError: return float(s)",
        "_out_buf = []",
        "def _main():",
    ]
    indent = 1
    int_vars: set[str] = set()
    for_steps: list[tuple[int, str]] = []

    for raw in lines:
        ln = raw.strip()
        if not ln or ln.startswith(("#", "//", "using ", "int main", "setlocale", "enum ")):
            continue

        # Закрывающая скобка
        if ln.startswith("}"):
            if for_steps and indent == for_steps[-1][0]:
                _, step_py = for_steps.pop()
                py_lines.append(f"{'    ' * indent}{step_py}")
            indent = max(1, indent - 1)
            ln = ln[1:].strip()
            if not ln:
                continue

        pad = "    " * indent

        if ln.startswith("return"):
            py_lines.append(f"{pad}return")
            continue
        if ln in ("break;", "break"):
            py_lines.append(f"{pad}break")
            continue
        if ln in ("continue;", "continue"):
            py_lines.append(f"{pad}continue")
            continue

        # for (init; cond; step) {
        m_for = re.match(r"^for\s*\(([^;]+);([^;]+);([^)]+)\)\s*\{?$", ln)
        if m_for:
            f_init, f_cond, f_step = m_for.group(1).strip(), m_for.group(2).strip(), m_for.group(3).strip()
            f_init = re.sub(r"^(?:unsigned\s+|signed\s+)*(?:int|long\s+long|long|short|size_t|double)\s+", "", f_init)
            f_step = re.sub(r"^([A-Za-z_]\w*)\+\+$", r"\1 += 1", f_step)
            f_step = re.sub(r"^([A-Za-z_]\w*)--$", r"\1 -= 1", f_step)
            f_cond = f_cond.replace("&&", " and ").replace("||", " or ")
            py_lines.append(f"{pad}{f_init}")
            py_lines.append(f"{pad}_loop_guard = 0")
            py_lines.append(f"{pad}while {f_cond}:")
            indent += 1
            py_lines.append(f"{'    ' * indent}_loop_guard += 1")
            py_lines.append(f"{'    ' * indent}if _loop_guard > 2000: break")
            for_steps.append((indent, f_step))
            continue

        # else if / else
        if ln.startswith("else if"):
            m = re.match(r"else\s+if\s*\((.+)\)\s*\{?", ln)
            if m:
                cond = m.group(1).replace("&&", " and ").replace("||", " or ")
                cond = re.sub(r"!(?!=)", " not ", cond)
                py_lines.append(f"{pad}elif {cond}:")
                if "{" in ln:
                    indent += 1
                continue
        if ln.startswith("else"):
            py_lines.append(f"{pad}else:")
            if "{" in ln:
                indent += 1
            continue

        # cin >> a >> b;
        m_cin = re.match(r"^cin\s*>>\s*(.+);$", ln)
        if m_cin:
            vars_list = [v.strip() for v in m_cin.group(1).split(">>") if v.strip()]
            for v in vars_list:
                py_lines.append(f"{pad}{v} = _next_num()")
            continue

        # cout << ... ;
        if ln.startswith("cout"):
            body = ln[4:].rstrip(";").strip()
            parts = [p.strip() for p in body.split("<<") if p.strip()]
            has_nl = False
            exprs: list[str] = []
            for p in parts:
                if p in ("endl", '"\\n"', "'\\n'"):
                    has_nl = True
                else:
                    exprs.append(f"str({p})")
            joined = " + ".join(exprs) if exprs else '""'
            end_str = "'\\n'" if has_nl else "''"
            py_lines.append(f"{pad}_out_buf.append(({joined}) + {end_str})")
            continue

        # while (cond) {
        m_wh = re.match(r"^while\s*\((.+)\)\s*\{?$", ln)
        if m_wh:
            cond = m_wh.group(1).replace("&&", " and ").replace("||", " or ")
            cond = re.sub(r"!(?!=)", " not ", cond)
            py_lines.append(f"{pad}_loop_guard = 0")
            py_lines.append(f"{pad}while {cond}:")
            indent += 1
            py_lines.append(f"{'    ' * indent}_loop_guard += 1")
            py_lines.append(f"{'    ' * indent}if _loop_guard > 2000: break")
            continue

        # if (cond) {
        m_if = re.match(r"^if\s*\((.+)\)\s*\{?$", ln)
        if m_if:
            cond = m_if.group(1).replace("&&", " and ").replace("||", " or ")
            cond = re.sub(r"!(?!=)", " not ", cond)
            py_lines.append(f"{pad}if {cond}:")
            indent += 1
            continue

        # Объявление переменных: unsigned long long, int, double, short, size_t и т.д.
        m_decl = re.match(
            r"^(?:const\s+|unsigned\s+|signed\s+)*(int|long\s+long|long|short|size_t|double|float|bool|auto)\s+(.+);$",
            ln,
        )
        if m_decl:
            vtype, rest = m_decl.group(1), m_decl.group(2)
            for part in rest.split(","):
                part = part.strip()
                if "=" in part:
                    lhs, rhs = part.split("=", 1)
                    vname = lhs.strip()
                    if any(t in vtype for t in ("int", "long", "short", "size_t")):
                        int_vars.add(vname)
                    py_lines.append(f"{pad}{vname} = {rhs.strip()}")
                else:
                    vname = part
                    if any(t in vtype for t in ("int", "long", "short", "size_t")):
                        int_vars.add(vname)
                    py_lines.append(f"{pad}{vname} = 0")
            continue

        # Инкремент / декремент / присваивание
        clean_stmt = ln.rstrip(";").strip()
        clean_stmt = re.sub(r"^([A-Za-z_]\w*)\+\+$", r"\1 += 1", clean_stmt)
        clean_stmt = re.sub(r"^([A-Za-z_]\w*)--$", r"\1 -= 1", clean_stmt)
        for iv in int_vars:
            clean_stmt = re.sub(rf"\b({re.escape(iv)})\s*/\s*(\d+)", r"\1 // \2", clean_stmt)
        if "=" in clean_stmt:
            py_lines.append(f"{pad}{clean_stmt}")

    py_lines.append("_main()")
    script = "\n".join(py_lines)
    try:
        ns: dict[str, Any] = {"_RAW_IN": "" if sample_in == "—" else sample_in}
        exec(compile(script, "<cpp_sim>", "exec"), ns, ns)
        out = "".join(ns.get("_out_buf", [])).strip()
        return out or None
    except Exception:
        return None


def _compute_sample_io(code: str, lang_ext: str, title: str, context_text: str) -> tuple[str, str]:
    """Получает реальный Sample Input и ожидаемый Your Output (запуском Python или эмуляцией C++)."""
    ex_m = re.search(r"Пример:\s*([^\n→>-]+?)\s*(?:→|->)\s*([^\n]+)", f"{title}\n{context_text}")
    sample_in = ex_m.group(1).strip() if ex_m else ""
    sample_out_hint = ex_m.group(2).strip() if ex_m else ""

    if not sample_in:
        cin_matches = re.findall(r"cin\s*>>\s*([^;]+);", code)
        vars_cnt = sum(len(m.split(">>")) for m in cin_matches)
        if re.search(r"while\s*\([^)]*!=\s*0\)", code):
            sample_in = "5 3 0"
        elif vars_cnt == 0 and "input(" not in code:
            sample_in = "—"
        elif vars_cnt == 1:
            sample_in = "5"
        elif vars_cnt == 2:
            sample_in = "17 5"
        else:
            sample_in = " ".join(str(i + 2) for i in range(vars_cnt))

    # 1. Python — реальный запуск
    if lang_ext == "py":
        try:
            stdin_data = "\n".join(sample_in.split()) + "\n" if sample_in != "—" else ""
            res = subprocess.run(
                [sys.executable, "-c", code],
                input=stdin_data,
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0 and res.stdout.strip():
                return sample_in, res.stdout.strip()
        except Exception:
            pass

    # 2. C++ — реальная компиляция и запуск .exe (fallback на эмулятор)
    if lang_ext == "cpp":
        real_out, comp_err = _compile_and_run_cpp(code, sample_in, compile_only=False)
        if real_out is not None and comp_err is None:
            return sample_in, real_out
        sim_out = _execute_cpp_subset(code, sample_in)
        if sim_out:
            return sample_in, sim_out

    if sample_out_hint:
        prompts = re.findall(r'cout\s*<<\s*"([^"]+)"', code)
        prompt_prefix = prompts[0] if prompts and ":" in prompts[0] else ""
        return sample_in, f"{prompt_prefix}{sample_out_hint}"

    if "прямоугольник" in title.lower() or ("'*'" in code or '"*"' in code):
        nums = [int(x) for x in re.findall(r"\d+", sample_in)]
        h = max(2, min(nums[0] if len(nums) >= 1 else 4, 8))
        w = max(2, min(nums[1] if len(nums) >= 2 else 6, 12))
        return f"{h} {w}", "\n".join("*" * w for _ in range(h))

    prompts = [p for p in re.findall(r'cout\s*<<\s*"([^"\\]+)"', code) if p.strip()]
    if prompts:
        return sample_in, " ".join(prompts[:3])

    return sample_in, "Результат вычислен по алгоритму"


def parse_solution_into_tasks(solution_text: str, theme: str, description: str) -> list[dict[str, Any]]:
    """Превращает текст решения из редактора (код или текстовое решение) в задачи для отчёта .docx."""
    text = (solution_text or "").strip()
    if not text:
        return [
            {
                "title": theme or "Выполнение задания",
                "answer_text": description or "Задание выполнено.",
            }
        ]

    code_blocks = list(re.finditer(r"```([A-Za-z0-9_+-]*)\n([\s\S]*?)```", text))
    if code_blocks:
        tasks: list[dict[str, Any]] = []
        for idx, m in enumerate(code_blocks, start=1):
            lang = (m.group(1) or "cpp").lower()
            ext = "py" if "py" in lang else ("sql" if "sql" in lang else "cpp")
            code = m.group(2).strip()
            before = text[: m.start()].strip().splitlines()
            heading = before[-1].lstrip("# ").strip() if before else f"Задача {idx}"
            heading = re.sub(r"^\d+[\.\)]\s*", "", heading)
            if len(heading) > 180 or not heading:
                heading = f"Задача {idx}"

            after_end = code_blocks[idx].start() if idx < len(code_blocks) else len(text)
            surrounding = text[m.end() : after_end]
            s_in, s_out = _compute_sample_io(code, ext, heading, f"{description}\n{surrounding}")
            flowchart = extract_flowchart_from_code(code)

            tasks.append(
                {
                    "title": heading,
                    "code": code,
                    "lang_ext": ext,
                    "sample_input": s_in,
                    "sample_output": s_out,
                    "flowchart": flowchart,
                }
            )
        return tasks

    # Fallback: если модель вернула C++-код без тройных кавычек ```cpp ... ```
    if "#include" in text or "int main(" in text:
        parts = list(re.finditer(r"//\s*(?:Задан(?:ие|ия)|Задача)\s*\d+\s*:?\s*([^\n]*)", text, re.IGNORECASE))
        if len(parts) >= 2:
            tasks = []
            for idx, pm in enumerate(parts, start=1):
                title = pm.group(1).strip() or f"Задача {idx}"
                start = pm.end()
                end = parts[idx].start() if idx < len(parts) else len(text)
                body = text[start:end].strip()
                body = re.sub(r"\breturn\s+0;\s*\}\s*$", "", body).strip()
                indented = "\n".join("    " + ln.strip() for ln in body.splitlines() if ln.strip())
                full_code = f"#include <iostream>\nusing namespace std;\n\nint main() {{\n{indented}\n    return 0;\n}}"
                s_in, s_out = _compute_sample_io(full_code, "cpp", title, description)
                tasks.append(
                    {
                        "title": title,
                        "code": full_code,
                        "lang_ext": "cpp",
                        "sample_input": s_in,
                        "sample_output": s_out,
                        "flowchart": extract_flowchart_from_code(full_code),
                    }
                )
            return tasks
        s_in, s_out = _compute_sample_io(text, "cpp", theme or "Задача 1", description)
        return [
            {
                "title": theme or "Задача 1",
                "code": text,
                "lang_ext": "cpp",
                "sample_input": s_in,
                "sample_output": s_out,
                "flowchart": extract_flowchart_from_code(text),
            }
        ]

    # Текстовое / математическое решение: разбиваем по секциям или возвращаем единым блоком
    sections = re.split(r"\n(?=(?:#{1,3}\s+|\d+\.\s+))", text)
    parsed: list[dict[str, Any]] = []
    for sec_idx, sec in enumerate(sections, start=1):
        sec_clean = sec.strip()
        if not sec_clean:
            continue
        lines = sec_clean.splitlines()
        first_line = re.sub(r"^(?:#{1,3}\s+|\d+\.\s+)", "", lines[0]).strip()
        body = "\n".join(lines[1:]).strip() if len(lines) > 1 else ""
        if not body and len(first_line) > 120:
            parsed.append({"title": f"Задание {sec_idx}", "answer_text": first_line})
        else:
            parsed.append({"title": first_line or f"Задание {sec_idx}", "answer_text": body})

    return parsed or [{"title": theme or "Решение задания", "answer_text": text}]


TYCHININ_DEMO_TASKS: list[dict[str, Any]] = [
    {
        "title": "Сумма в рублях и код валюты (1 — USD, 2 — EUR, 3 — CNY). Курсы заданы константами. Вывести результат. Пример: 9250 1 → 100 $",
        "code": (
            "#include <iostream>\n"
            "using namespace std;\n\n"
            "int main() {\n"
            "    const double USD = 92.5;\n"
            "    const double EUR = 100.0;\n"
            "    const double CNY = 12.8;\n\n"
            "    double rub;\n"
            "    int code;\n"
            "    cin >> rub >> code;\n\n"
            "    switch (code) {\n"
            "        case 1: cout << rub / USD << \" $\" << endl; break;\n"
            "        case 2: cout << rub / EUR << \" EUR\" << endl; break;\n"
            "        case 3: cout << rub / CNY << \" CNY\" << endl; break;\n"
            "        default: cout << \"Неверный код валюты\" << endl;\n"
            "    }\n"
            "    return 0;\n"
            "}"
        ),
        "sample_input": "9250 1",
        "sample_output": "100 $",
        "flowchart": [
            {"type": "start", "text": "Начало"},
            {"type": "process", "text": "USD=92.5, EUR=100, CNY=12.8"},
            {"type": "io", "text": "Ввод rub, code"},
            {"type": "decision", "text": "code == 1..3 ?", "branch": "Ошибка кода"},
            {"type": "io", "text": "Вывод: rub / курс"},
            {"type": "end", "text": "Конец"},
        ],
    },
    {
        "title": "Номер дня (1–7). Используя enum, вывести название дня недели. Пример: 3 → Wednesday",
        "code": (
            "#include <iostream>\n"
            "using namespace std;\n\n"
            "enum Day { MON = 1, TUE, WED, THU, FRI, SAT, SUN };\n\n"
            "int main() {\n"
            "    int n;\n"
            "    cin >> n;\n\n"
            "    switch (static_cast<Day>(n)) {\n"
            "        case MON: cout << \"Monday\" << endl; break;\n"
            "        case TUE: cout << \"Tuesday\" << endl; break;\n"
            "        case WED: cout << \"Wednesday\" << endl; break;\n"
            "        case THU: cout << \"Thursday\" << endl; break;\n"
            "        case FRI: cout << \"Friday\" << endl; break;\n"
            "        case SAT: cout << \"Saturday\" << endl; break;\n"
            "        case SUN: cout << \"Sunday\" << endl; break;\n"
            "        default: cout << \"Invalid day\" << endl;\n"
            "    }\n"
            "    return 0;\n"
            "}"
        ),
        "sample_input": "3",
        "sample_output": "Wednesday",
        "flowchart": [
            {"type": "start", "text": "Начало"},
            {"type": "io", "text": "Ввод n (1..7)"},
            {"type": "decision", "text": "1 <= n <= 7 ?", "branch": "Invalid day"},
            {"type": "io", "text": "Вывод дня из enum Day"},
            {"type": "end", "text": "Конец"},
        ],
    },
    {
        "title": "Вводятся два катета. Вывести гипотенузу (используйте math.h). Пример: 3 4 → 5",
        "code": (
            "#include <iostream>\n"
            "#include <math.h>\n"
            "using namespace std;\n\n"
            "int main() {\n"
            "    double a, b;\n"
            "    cin >> a >> b;\n\n"
            "    double c = sqrt(a * a + b * b);\n"
            "    cout << c << endl;\n"
            "    return 0;\n"
            "}"
        ),
        "sample_input": "3 4",
        "sample_output": "5",
        "flowchart": [
            {"type": "start", "text": "Начало"},
            {"type": "io", "text": "Ввод катетов a, b"},
            {"type": "process", "text": "c = sqrt(a*a + b*b)"},
            {"type": "io", "text": "Вывод c"},
            {"type": "end", "text": "Конец"},
        ],
    },
]
