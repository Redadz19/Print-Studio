#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Print Studio — برنامج التصفيف الطباعي (Imposition)

الأنماط:
  1) أفرخ متداخلة (طيّة واحدة)     2) ملزمة من فرخ واحد (4/8/16/32 صفحة)
  3) تكرار الصفحة على الفرخ (بطاقات ومنشورات)
الخصائص: قياس الصفحة والفرخ، الزيادة (Bleed) وحدود القص (TrimBox)، علامات القص والطي،
علامة الملزمة، معلومات الفرخ، تعويض السماكة (Creep)، هامش التجليد، هامش الماسك،
قلب جانبي/علوي، فصل الغلاف وحساب الكعب، نطاق الصفحات، الحجم الفعلي، تدوير الصفحات،
حاسبة الفرخ والكلفة، معاينة، قوالب محفوظة، معالجة دفعة ملفات، ووحدات ملم/سم/بوصة.

المتطلبات:  pip install pypdf
اختياري (صور الصفحات المصغّرة في المعاينة):  pip install pypdfium2 pillow
التشغيل:    python imposition.py
"""
import argparse
import base64
import datetime
import io
import json
import math
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, fields

from pypdf import PageObject, PdfReader, PdfWriter, Transformation
from pypdf.generic import DecodedStreamObject, DictionaryObject, FloatObject, NameObject

APP_NAME = "Print Studio"
MM = 72 / 25.4  # نقطة لكل ملم
MODE_NESTED, MODE_FOLDED, MODE_REPEAT = "nested", "folded", "repeat"

LANG = "ar"   # لغة الواجهة والرسائل: ar (الافتراضية) أو en
EN = {}       # جدول الترجمة (عربي -> إنجليزي) في آخر الملف


def set_lang(code):
    global LANG
    LANG = "en" if code == "en" else "ar"


def T(text):
    """يترجم النص إلى الإنجليزية عند اختيارها، ويُبقي العربي افتراضيًا."""
    return EN.get(text, text) if LANG == "en" else text


class UserError(ValueError):
    """خطأ موجّه للمستخدم برسالة مفهومة (تُترجم حسب اللغة)."""

# جداول التصفيف لملزمة من فرخ واحد (ربط من اليسار)، مستخرجة بمحاكاة طي الورق وتُفحص آليًا.
# الصفوف من الأعلى للأسفل، والحرف v = الصفحة مقلوبة 180°. الوجه الأول فيه الغلاف.
FOLDED_LAYOUTS = {
    4:  ("4 1", "2 3"),
    8:  ("5v 4v / 8 1", "3v 6v / 2 7"),
    16: ("5v 12v 9v 8v / 4 13 16 1", "7v 10v 11v 6v / 2 15 14 3"),
    32: ("8 25 32 1 / 9v 24v 17v 16v / 12 21 20 13 / 5v 28v 29v 4v",
         "2 31 26 7 / 15v 18v 23v 10v / 14 19 22 11 / 3v 30v 27v 6v"),
}


@dataclass
class Job:
    """كل إعدادات التصفيف. الأطوال بالملم."""
    page_w: float = 148.0
    page_h: float = 210.0
    sheet_w: float = 0.0          # 0 = تلقائي
    sheet_h: float = 0.0
    mode: str = MODE_FOLDED
    per_sig: int = 16
    rtl: bool = True
    tumble: bool = False          # False = قلب جانبي (Turn)، True = قلب علوي (Tumble)
    page_range: str = ""
    scale_mode: str = "fit"       # fit = ملاءمة، actual = الحجم الفعلي
    auto_rotate: bool = False
    crop: bool = True
    fold: bool = True
    collation: bool = False
    info: bool = False
    slug: float = 10.0            # الهامش التلقائي حول الفرخ (يتسع للعلامات)
    auto_margins: bool = True     # هوامش تلقائية (توسيط) أو يدوية بالقيم أدناه
    margin_l: float = 10.0
    margin_r: float = 10.0
    margin_t: float = 10.0
    margin_b: float = 10.0
    bleed: float = 0.0
    use_trimbox: bool = True
    gripper: float = 0.0
    gutter: float = 0.0
    creep: bool = False
    paper_mm: float = 0.1
    cover: str = "none"           # none / outer (صفحتان) / full (4 صفحات)
    cover_mm: float = 0.3
    split_files: bool = False
    rep_cols: int = 0
    rep_rows: int = 0
    auto_gaps: bool = True        # مسافات تلقائية بين النسخ في التكرار
    gap_x: float = 12.0           # بين الأعمدة
    gap_y: float = 12.0           # بين الصفوف
    rep_duplex: bool = False
    copies: int = 1000
    waste: float = 5.0
    price: float = 0.0

    reg_marks: bool = False       # علامات التسجيل
    color_bar: bool = False       # شريط الألوان CMYK
    grind_mm: float = 0.0         # طحن الكعب للتجليد اللاصق
    auto_bleed: bool = False      # توليد الزيادة بتكبير خفيف عند غيابها
    work_turn: bool = False       # لوح واحد للأمام والخلف (Work & Turn)
    folio: bool = False           # ترقيم الصفحات
    folio_size: float = 8.0
    stamp_text: str = ""          # ختم/نص شفاف (لاتيني)
    job_card: bool = False        # بطاقة مهمة PDF مع الناتج

    @classmethod
    def from_dict(cls, d):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    @property
    def marks_on(self):
        return (self.crop or self.fold or self.collation or self.info or self.reg_marks or self.color_bar)

    @property
    def cm_gap(self):
        """بعد علامات القص عن حافة القص (نقطة): 3 ملم أو الزيادة + 1 ملم."""
        return max(3.0, self.bleed + 1.0) * MM

    def min_slug_mm(self):
        return max(3.0, self.bleed + 1.0) + 2.0 + (4.0 if (self.info or self.color_bar or self.reg_marks) else 0.0)

    def eff_margins(self):
        """(يسار، يمين، أعلى، أسفل) بالملم."""
        if self.auto_margins:
            v = self.slug if self.marks_on else 0.0
            return (v, v, v, v)
        return (self.margin_l, self.margin_r, self.margin_t, self.margin_b)

    def min_gap_mm(self):
        if self.mode == MODE_REPEAT and self.crop:
            return 2 * (max(3.0, self.bleed + 1.0) + 3.0)
        return 0.0

    def eff_gaps(self):
        """(بين الأعمدة، بين الصفوف) بالملم، للتكرار فقط."""
        if self.auto_gaps:
            g = max(self.min_gap_mm(), 4.0)
            return (g, g)
        return (self.gap_x, self.gap_y)

    def validate(self):
        # Reject NaN/infinity and non-numeric values before any geometry is calculated.
        numeric_fields = (
            "page_w", "page_h", "sheet_w", "sheet_h", "per_sig",
            "slug", "margin_l", "margin_r", "margin_t", "margin_b",
            "bleed", "gripper", "gutter", "paper_mm", "cover_mm",
            "rep_cols", "rep_rows", "gap_x", "gap_y", "copies",
            "waste", "price", "grind_mm", "folio_size",
        )
        for name in numeric_fields:
            try:
                finite = math.isfinite(float(getattr(self, name)))
            except (TypeError, ValueError, OverflowError):
                finite = False
            if not finite:
                raise UserError(T("القيمة المدخلة في الحقل {name} يجب أن تكون رقمًا محدودًا").format(name=name))

        if self.mode not in (MODE_NESTED, MODE_FOLDED, MODE_REPEAT):
            raise UserError(T("نمط التصفيف غير معروف"))

        if self.copies <= 0:
            raise UserError(T("عدد النسخ يجب أن يكون أكبر من صفر"))

        if self.page_w <= 0 or self.page_h <= 0:
            raise UserError(T("قياس الصفحة يجب أن يكون أكبر من صفر"))
        if self.mode == MODE_FOLDED and self.per_sig != 0 and self.per_sig not in FOLDED_LAYOUTS:
            raise UserError(T("في نمط الفرخ الواحد يجب أن تكون الملزمة 4 أو 8 أو 16 أو 32 صفحة (أو تلقائي)"))
        if self.mode == MODE_NESTED and (self.per_sig < 4 or self.per_sig % 4):
            raise UserError(T("عدد صفحات الملزمة يجب أن يكون من مضاعفات 4"))
        for name in ("bleed", "gripper", "gutter", "paper_mm", "cover_mm", "slug", "grind_mm",
                     "margin_l", "margin_r", "margin_t", "margin_b", "gap_x", "gap_y"):
            if getattr(self, name) < 0:
                raise UserError(T("القيم السالبة غير مسموحة"))
        if self.work_turn and self.mode != MODE_REPEAT and self.tumble:
            raise UserError(T("Work & Turn يعمل مع القلب الجانبي فقط"))
        if self.marks_on:
            need = self.min_slug_mm()
            if min(self.eff_margins()) < need:
                raise UserError(T("هوامش الفرخ يجب ألا تقل عن {need:g} ملم لتتسع العلامات (أو أوقف العلامات)").format(need=need))
        if not self.auto_margins and self.gripper > 0 and self.margin_b < self.gripper:
            raise UserError(T("الهامش السفلي أصغر من هامش الماسك"))
        if self.mode == MODE_REPEAT and self.crop and not self.auto_gaps and min(self.gap_x, self.gap_y) < self.min_gap_mm() - 0.01:
            raise UserError(T("المسافة بين النسخ يجب ألا تقل عن {g:.0f} ملم لتتسع علامات القص").format(g=self.min_gap_mm()))
        if (self.sheet_w > 0) != (self.sheet_h > 0):
            raise UserError(T("أدخل عرض الفرخ وارتفاعه معًا"))


# ---------------------------------------------------------------- جداول الطي
def _parse(text):
    rows = []
    for row in text.split("/"):
        cells = []
        for tok in row.split():
            cells.append((int(tok.rstrip("v")), 180 if tok.endswith("v") else 0))
        rows.append(cells)
    return rows


def check_layouts():
    """فحص ذاتي: كل صفحة مرة واحدة، والوجه الخلفي يطابق الأمامي (2i-1 خلف 2i بنفس الدوران)."""
    for n, (a, b) in FOLDED_LAYOUTS.items():
        front, back = _parse(a), _parse(b)
        pages = [p for side in (front, back) for row in side for p, _ in row]
        assert sorted(pages) == list(range(1, n + 1)), n
        for r, row in enumerate(front):
            C = len(row)
            for c, (p, rot) in enumerate(row):
                q, rot2 = back[r][C - 1 - c]
                assert rot == rot2 and {p, q} in ({2 * i - 1, 2 * i} for i in range(1, n // 2 + 1)), (n, r, c)


# ---------------------------------------------------------------- نطاق الصفحات والغلاف
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def parse_range(text, total):
    """'1-8,b,12' -> قائمة فهارس الصفحات (من 0)، و b = صفحة بيضاء (None)."""
    text = (text or "").translate(_AR_DIGITS).strip()
    if not text:
        return list(range(total))
    out = []
    for tok in re.split(r"[,\u060C;\s]+", text):
        if not tok:
            continue
        if tok.lower() in ("b", "blank", "ف"):
            out.append(None)
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", tok)
        if not m:
            raise UserError(T("نطاق غير صحيح: {tok}").format(tok=tok))
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if a < 1 or b > total or a > b:
            raise UserError(T("النطاق {tok} خارج صفحات الملف (1–{total})").format(tok=tok, total=total))
        out.extend(range(a - 1, b))
    if not out:
        raise UserError(T("نطاق الصفحات فارغ"))
    return out


def split_cover(plist, job):
    """-> (صفحات الغلاف [الأمامي، (الداخلي الأمامي، الداخلي الخلفي)، الخلفي]، صفحات المتن)."""
    if job.mode == MODE_REPEAT or job.cover == "none":
        return [], plist
    k = 1 if job.cover == "outer" else 2
    if len(plist) < 2 * k + 1:
        raise UserError(T("عدد الصفحات أقل من أن يُفصل منه الغلاف"))
    return plist[:k] + plist[-k:], plist[k:-k]


def spine_width_mm(job, n_body):
    """عرض الكعب = أوراق المتن × سماكة الورقة + سماكة الغلاف (للوجهين)."""
    leaves = math.ceil(max(n_body, 1) / 2)
    return leaves * job.paper_mm + 2 * job.cover_mm


# ---------------------------------------------------------------- بناء أوجه الفرخ
AUTO_SIZES = (32, 16, 8, 4)


def optimal_signatures(n):
    """أفضل تركيب للملازم: أقل صفحات بيضاء ثم أقل عدد ملازم (الكبيرة أولًا). 112 صفحة = 32+32+32+16."""
    total, out = math.ceil(max(n, 1) / 4) * 4, []
    for size in AUTO_SIZES:
        k, total = divmod(total, size)
        out += [size] * k
    return out


def signature_sizes(total, per_sig, mode=MODE_NESTED):
    if mode == MODE_FOLDED and per_sig == 0:
        return optimal_signatures(total)
    sizes, remaining = [], total
    while remaining > 0:
        if remaining >= per_sig:
            sizes.append(per_sig)
            remaining -= per_sig
        elif mode == MODE_FOLDED:
            sizes.append(next(s for s in sorted(FOLDED_LAYOUTS) if s >= remaining))
            remaining = 0
        else:
            sizes.append(math.ceil(remaining / 4) * 4)
            remaining = 0
    return sizes


def grid_of(size, mode):
    if mode == MODE_FOLDED:
        rows = _parse(FOLDED_LAYOUTS[size][0])
        return len(rows), len(rows[0])
    return 1, 2


def _tumble(grid):
    """الوجه الخلفي عند القلب العلوي = الخلفي الجانبي مُدارًا 180° بالكامل."""
    return [[(s, (rot + 180) % 360, li) for s, rot, li in row[::-1]] for row in grid[::-1]]


def build_body_sides(body, job):
    """أوجه الفرخ للمتن. الخلية = (فهرس الصفحة في الملف أو None، دوران، موضعها في المتن)."""
    n = len(body)
    sides, base = [], 0
    sizes = signature_sizes(n, job.per_sig, job.mode)
    for si, size in enumerate(sizes):
        def cell(i, rot, base=base):
            p = base + i
            return (body[p], rot, p) if p < n else (None, rot, None)

        faces = []
        if job.mode == MODE_FOLDED:
            for fi, text in enumerate(FOLDED_LAYOUTS[size]):
                grid = _parse(text)
                if job.rtl:
                    grid = [row[::-1] for row in grid]
                faces.append((fi, 0, [[cell(p - 1, rot) for p, rot in row] for row in grid]))
        else:
            for k in range(size // 4):
                for fi, (left, right) in enumerate(((size - 1 - 2 * k, 2 * k), (2 * k + 1, size - 2 - 2 * k))):
                    if job.rtl:
                        left, right = right, left
                    faces.append((fi, k, [[cell(left, 0), cell(right, 0)]]))
        if job.work_turn:   # لوح واحد = [الأمام | الخلف]، يُطبع ثم يُقلب جانبيًا ويُقص نصفين
            merged = []
            for i in range(0, len(faces), 2):
                (_, k, g0), (_, _, g1) = faces[i], faces[i + 1]
                merged.append((0, k, [a + b for a, b in zip(g0, g1)], True))
            faces = merged
        else:
            faces = [(fi, k, grid, False) for fi, k, grid in faces]
        for fi, k, grid, wt in faces:
            if job.tumble and fi == 1:
                grid = _tumble(grid)
            sides.append(dict(kind="body", R=len(grid), C=len(grid[0]), grid=grid, sig=si, sigs=len(sizes),
                              k=k, face=fi, size=size, wt=wt))
        base += size
    return sides


def build_repeat_sides(plist, job, R, C):
    sides, step = [], (2 if job.rep_duplex else 1)
    nunits = math.ceil(len(plist) / step)
    for u in range(nunits):
        for fi in range(step):
            i = u * step + fi
            src = plist[i] if i < len(plist) else None
            rot = 180 if (job.tumble and fi == 1) else 0
            sides.append(dict(kind="repeat", R=R, C=C, grid=[[(src, rot, None)] * C for _ in range(R)],
                              sig=u, sigs=nunits, k=0, face=fi, size=1))
    return sides


def build_cover_sides(cl, job):
    if not cl:
        return []
    if len(cl) == 2:
        front, back = cl
        spreads = [[back, front] if not job.rtl else [front, back]]
    else:
        front, in_front, in_back, back = cl
        spreads = [[back, front] if not job.rtl else [front, back],
                   [in_front, in_back] if not job.rtl else [in_back, in_front]]
    return [dict(kind="cover", R=1, C=2, grid=[[(s, 0, None) for s in sp]],
                 sig=0, sigs=1, k=0, face=i, size=2) for i, sp in enumerate(spreads)]


# ---------------------------------------------------------------- الهندسة
def side_geometry(side, job, W, H, gapx, gapy, spine_pt=0.0):
    R, C, kind = side["R"], side["C"], side["kind"]
    Wc = W + job.grind_mm * MM if (kind == "body" and job.grind_mm > 0) else W   # + سماحية طحن الكعب
    gx = spine_pt if kind == "cover" else (gapx if kind == "repeat" else 0.0)
    gy = gapy if kind == "repeat" else 0.0
    return dict(R=R, C=C, gx=gx, gy=gy, tw=C * Wc + (C - 1) * gx, th=R * H + (R - 1) * gy, W=W, Wc=Wc, H=H)


def _grip_total(job):
    return job.gripper * MM * (2 if job.tumble else 1) if job.auto_margins else 0.0


def repeat_grid(job, W, H):
    """عدد الصفوف والأعمدة: يدويًا أو تلقائيًا بحسب قياس الفرخ."""
    if job.rep_cols > 0 and job.rep_rows > 0:
        return job.rep_rows, job.rep_cols
    if job.sheet_w <= 0:
        raise UserError(T("في نمط التكرار حدّد قياس الفرخ، أو أدخل عدد الأعمدة والصفوف"))
    ml, mr, mt, mb = [v * MM for v in job.eff_margins()]
    gx, gy = [v * MM for v in job.eff_gaps()]
    gt = _grip_total(job)

    def fit(avail, size, gap):
        return int((avail + gap + 0.01) // (size + gap))

    c = fit(job.sheet_w * MM - ml - mr, W, gx)
    r = fit(job.sheet_h * MM - mt - mb - gt, H, gy)
    # الفرخ مُدارًا 90°: يُختار الاتجاه الأفضل، و plan_job يُدير الفرخ تلقائيًا ليتسع
    c2 = fit(job.sheet_h * MM - ml - mr, W, gx)
    r2 = fit(job.sheet_w * MM - mt - mb - gt, H, gy)
    if c2 * r2 > c * r:
        c, r = c2, r2
    if c < 1 or r < 1:
        raise UserError(T("الصفحة لا تتسع في الفرخ المحدد"))
    return r, c


def plan_job(job, plist):
    """يجهز كل شيء قبل الرسم: المتن والغلاف والأوجه وهندسة كل وجه وقياس الفرخ."""
    job.validate()
    W, H = job.page_w * MM, job.page_h * MM
    ml, mr, mt, mb = [v * MM for v in job.eff_margins()]
    gapx, gapy = [v * MM for v in job.eff_gaps()]
    if job.mode == MODE_REPEAT:
        cover_list, body = [], plist
        R, C = repeat_grid(job, W, H)
        sides = build_repeat_sides(plist, job, R, C)
    else:
        cover_list, body = split_cover(plist, job)
        sides = build_body_sides(body, job)
    spine = spine_width_mm(job, len(body)) * MM if cover_list else 0.0
    geos = [side_geometry(s, job, W, H, gapx, gapy) for s in sides]
    gt = _grip_total(job)
    PW = PH = None
    if job.sheet_w > 0:
        PW, PH = job.sheet_w * MM, job.sheet_h * MM
        need_w = max(g["tw"] for g in geos) + ml + mr
        need_h = max(g["th"] for g in geos) + mt + mb + gt
        if need_w > PW + 0.01 or need_h > PH + 0.01:
            if need_w <= PH + 0.01 and need_h <= PW + 0.01:
                PW, PH = PH, PW  # يتسع إذا أُدير الفرخ 90°
            else:
                raise UserError(
                    T("قياس الفرخ ({sw:g}×{sh:g} ملم) أصغر من المساحة المطلوبة ({nw:.0f}×{nh:.0f} ملم). "
                    "كبّر الفرخ أو صغّر الصفحة أو الهوامش.").format(
                        sw=job.sheet_w, sh=job.sheet_h, nw=need_w / MM, nh=need_h / MM))
    for g in geos:
        g.update(ml=ml, mr=mr, mt=mt, mb=mb)
        g["PW"], g["PH"] = (PW, PH) if PW else (g["tw"] + ml + mr, g["th"] + mt + mb + gt)
        if job.auto_margins:      # توسيط الكتلة في الفرخ (فوق الماسك)
            g["x0"] = (g["PW"] - g["tw"]) / 2
            g["y0"] = job.gripper * MM + (g["PH"] - gt - g["th"]) / 2
        else:                     # هوامش يدوية: من الزاوية العليا اليسرى
            g["x0"] = ml
            g["y0"] = g["PH"] - mt - g["th"]
    cover_sides = build_cover_sides(cover_list, job)
    cover_geos = []
    for s in cover_sides:
        g = side_geometry(s, job, W, H, gapx, gapy, spine)
        g.update(ml=ml, mr=mr, mt=mt, mb=mb, PW=g["tw"] + ml + mr, PH=g["th"] + mt + mb, x0=ml, y0=mb)
        cover_geos.append(g)
    return dict(W=W, H=H, body=body, cover=cover_list, spine_pt=spine, sides=sides, geos=geos,
                cover_sides=cover_sides, cover_geos=cover_geos, grip_total=job.gripper * MM * (2 if job.tumble else 1),
                tumble=job.tumble)


# ---------------------------------------------------------------- الرسم
def spine_side(logical_idx, rtl):
    """جهة الكعب في الصفحة (L/R) حسب رقمها: الفردية يسار الكعب في الكتب اليسارية والعكس."""
    odd = logical_idx % 2 == 0
    return ("L" if odd else "R") if not rtl else ("R" if odd else "L")


def _pdf_text(s):
    s = "".join(ch if 32 <= ord(ch) < 127 else "_" for ch in s)
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _circle(cx, cy, r):
    k = 0.5523 * r
    return (f"{cx + r:.2f} {cy:.2f} m "
            f"{cx + r:.2f} {cy + k:.2f} {cx + k:.2f} {cy + r:.2f} {cx:.2f} {cy + r:.2f} c "
            f"{cx - k:.2f} {cy + r:.2f} {cx - r:.2f} {cy + k:.2f} {cx - r:.2f} {cy:.2f} c "
            f"{cx - r:.2f} {cy - k:.2f} {cx - k:.2f} {cy - r:.2f} {cx:.2f} {cy - r:.2f} c "
            f"{cx + k:.2f} {cy - r:.2f} {cx + r:.2f} {cy - k:.2f} {cx + r:.2f} {cy:.2f} c S")


COLOR_PATCHES = [(1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1), (0, 1, 1, 0), (1, 0, 1, 0),
                 (1, 1, 0, 0), (.5, 0, 0, 0), (0, .5, 0, 0), (0, 0, .5, 0), (0, 0, 0, .5)]


def _text_ops(text, size, cx, cy, angle, gray=0.0):
    """نص لاتيني متمركز عند (cx, cy) ومُدار بزاوية angle (درجات)."""
    a = math.radians(angle)
    c, s_ = math.cos(a), math.sin(a)
    w = len(text) * 0.556 * size
    sx = cx - (w / 2) * c + (size * 0.3) * s_
    sy = cy - (w / 2) * s_ - (size * 0.3) * c
    return (f"BT {gray:.2f} g /PSF {size:.1f} Tf {c:.4f} {s_:.4f} {-s_:.4f} {c:.4f} {sx:.2f} {sy:.2f} Tm "
            f"({_pdf_text(text)}) Tj ET")


def _ensure_resources(page):
    """يضيف خطًا (PSF) وحالة شفافية (PSG) إلى موارد الصفحة لرسم الترقيم والختم."""
    res = page.get("/Resources")
    if res is None:
        res = DictionaryObject()
        page[NameObject("/Resources")] = res
    else:
        res = res.get_object()
    for key, name, obj in (
            ("/Font", "/PSF", DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                                NameObject("/Subtype"): NameObject("/Type1"),
                                                NameObject("/BaseFont"): NameObject("/Helvetica")})),
            ("/ExtGState", "/PSG", DictionaryObject({NameObject("/Type"): NameObject("/ExtGState"),
                                                     NameObject("/ca"): FloatObject(0.2),
                                                     NameObject("/CA"): FloatObject(0.2)}))):
        d = res.get(key)
        if d is None:
            d = DictionaryObject()
            res[NameObject(key)] = d
        else:
            d = d.get_object()
        d[NameObject(name)] = obj


def make_marks_page(writer, g, side, job, plan, info_text, collation_step):
    W, Wc, H = g["W"], g["Wc"], g["H"]
    x0, y0, tw, th = g["x0"], g["y0"], g["tw"], g["th"]
    cmg = job.cm_gap
    ex_b = 4 * MM if job.color_bar else 1 * MM
    ex_t = 4 * MM if job.info else 1 * MM
    ln = dict(l=max(g["ml"] - cmg - 1 * MM, 2 * MM), r=max(g["mr"] - cmg - 1 * MM, 2 * MM),
              t=max(g["mt"] - cmg - ex_t, 2 * MM), b=max(g["mb"] - cmg - ex_b, 2 * MM))
    kind = side["kind"]
    ops = ["0 G", "0 g", "0.3 w"]

    def tick(a, b, c, d):
        ops.append(f"{a:.2f} {b:.2f} m {c:.2f} {d:.2f} l S")

    if job.gripper > 0:                       # خط الماسك
        ops += ["0.6 G", "[2 2] 0 d"]
        tick(0, job.gripper * MM, g["PW"], job.gripper * MM)
        if job.tumble:
            tick(0, g["PH"] - job.gripper * MM, g["PW"], g["PH"] - job.gripper * MM)
        ops += ["[] 0 d", "0 G"]

    if job.crop:                              # علامات القص
        if kind == "repeat":
            L = 3 * MM
            for r in range(g["R"]):
                for c in range(g["C"]):
                    cx0 = x0 + c * (W + g["gx"])
                    cy0 = y0 + (g["R"] - 1 - r) * (H + g["gy"])
                    for cx, sx in ((cx0, -1), (cx0 + W, 1)):
                        for cy, sy in ((cy0, -1), (cy0 + H, 1)):
                            tick(cx + sx * cmg, cy, cx + sx * (cmg + L), cy)
                            tick(cx, cy + sy * cmg, cx, cy + sy * (cmg + L))
        else:
            for cx, sx, lh in ((x0, -1, ln["l"]), (x0 + tw, 1, ln["r"])):
                for cy, sy, lv in ((y0, -1, ln["b"]), (y0 + th, 1, ln["t"])):
                    tick(cx + sx * cmg, cy, cx + sx * (cmg + lh), cy)
                    tick(cx, cy + sy * cmg, cx, cy + sy * (cmg + lv))

    fold_x, fold_y, spine_x, cut_x = [], [], [], []
    if kind == "body":
        C, half = g["C"], (g["C"] // 2 if side.get("wt") else 0)
        fold_x = [k * Wc for k in range(1, C) if k != half]
        fold_y = [k * H for k in range(1, g["R"])]
        if half:                              # لوح Work & Turn: القص في المنتصف، والكعب في كل نصف
            cut_x = [half * Wc]
            spine_x = [(h * half + k) * Wc for h in (0, 1) for k in range(1, half, 2)]
        else:
            spine_x = [k * Wc for k in range(1, C, 2)]
    elif kind == "cover":
        fold_x = [W, W + g["gx"]]
    for off in cut_x:                         # خط القص: علامة مصمتة
        tick(x0 + off, y0 - cmg, x0 + off, y0 - cmg - ln["b"])
        tick(x0 + off, y0 + th + cmg, x0 + off, y0 + th + cmg + ln["t"])
    if job.fold and (fold_x or fold_y):
        ops.append("[3 2] 0 d")
        for off in fold_x:
            x = x0 + off
            if not (collation_step is not None and off in spine_x):
                tick(x, y0 - cmg, x, y0 - cmg - ln["b"])
            tick(x, y0 + th + cmg, x, y0 + th + cmg + ln["t"])
        for off in fold_y:
            y = y0 + off
            tick(x0 - cmg, y, x0 - cmg - ln["l"], y)
            tick(x0 + tw + cmg, y, x0 + tw + cmg + ln["r"], y)
        ops.append("[] 0 d")

    if collation_step is not None:            # علامة الملزمة على خط الكعب
        j, steps = collation_step
        hbar = ln["b"] / steps
        for off in spine_x:
            x = x0 + off
            ops.append(f"{x - 1.5 * MM:.2f} {y0 - cmg - (j + 1) * hbar:.2f} {3 * MM:.2f} {hbar:.2f} re f")

    if job.reg_marks:                         # علامات التسجيل (لون التسجيل: كل الألوان 100%)
        def pick(center, avoid):
            for d in (0, 12 * MM, -12 * MM, 24 * MM):
                if all(abs(center + d - a) > 4 * MM for a in avoid):
                    return center + d
            return center

        r_, arm = 1.8 * MM, 3.2 * MM
        xs = [x0, x0 + tw] + [x0 + o for o in fold_x + cut_x]
        ys = [y0, y0 + th] + [y0 + o for o in fold_y]
        xc, yc = pick(x0 + tw / 2, xs), pick(y0 + th / 2, ys)
        targets = [(xc, y0 - g["mb"] + max(g["mb"] * 0.62, 5.5 * MM)), (xc, y0 + th + g["mt"] * 0.5),
                   (x0 - g["ml"] * 0.5, yc), (x0 + tw + g["mr"] * 0.5, yc)]
        ops += ["1 1 1 1 K", "0.4 w"]
        for cx, cy in targets:
            ops.append(_circle(cx, cy, r_))
            tick(cx - arm, cy, cx + arm, cy)
            tick(cx, cy - arm, cx, cy + arm)
        ops += ["0 G", "0.3 w"]

    if job.color_bar:                         # شريط الألوان CMYK في الهامش السفلي
        n = max(int((g["PW"] - x0 - 4 * MM) / (6 * MM)), 0)
        for i, (c, m, y, k) in enumerate(COLOR_PATCHES[:n]):
            ops.append(f"{c} {m} {y} {k} k {x0 + i * 6 * MM:.2f} {y0 - g['mb'] + 0.6 * MM:.2f} "
                       f"{6 * MM:.2f} {2.6 * MM:.2f} re f")
        ops.append("0 g")

    if job.info and info_text:                # معلومات الفرخ في الهامش العلوي
        ops.append(f"BT /F1 5.5 Tf {x0:.2f} {y0 + th + g['mt'] - 3.2 * MM:.2f} Td ({_pdf_text(info_text)}) Tj ET")

    page = PageObject.create_blank_page(None, g["PW"], g["PH"])
    stream = DecodedStreamObject()
    stream.set_data("\n".join(ops).encode("latin-1"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    return page


def place_page(writer, sheet, page, g, r, c, rot, logical, side, job):
    """يضع صفحة في خليتها: ملاءمة، تدوير، تعويض سماكة، هامش تجليد، طحن، قص عند الزيادة، ترقيم وختم."""
    W, Wc, H = g["W"], g["Wc"], g["H"]
    try:
        page.transfer_rotation_to_content()
    except Exception:
        pass
    has_trim = "/TrimBox" in page
    box = page.trimbox if (job.use_trimbox and has_trim) else page.cropbox
    tw, th = float(box.width), float(box.height)
    r90 = job.auto_rotate and abs(tw - th) > 1e-6 and ((tw > th) != (W > H))
    ew, eh = (th, tw) if r90 else (tw, th)
    s = min(W / ew, H / eh) if job.scale_mode == "fit" else 1.0
    kind = side["kind"]
    if job.auto_bleed and job.bleed > 0 and job.scale_mode == "fit" and kind != "cover":
        has_bleed = has_trim and page.trimbox != page.mediabox
        if not has_bleed:                     # لا زيادة في الملف: تكبير خفيف ليمتد المحتوى خارج حدّ القص
            b = job.bleed * MM
            s *= max((W + 2 * b) / W, (H + 2 * b) / H)

    cx0 = g["x0"] + c * (Wc + g["gx"])
    cy0 = g["y0"] + (g["R"] - 1 - r) * (H + g["gy"])
    dx_content = dx_cell = 0.0
    if kind == "body" and logical is not None:
        sgn = 1 if spine_side(logical, job.rtl) == "L" else -1     # + = يمين، في إطار الصفحة
        creep = side["k"] * job.paper_mm * MM if (job.creep and job.mode == MODE_NESTED) else 0.0
        flip = -1 if rot == 180 else 1                              # إلى إطار الفرخ
        dx_content = flip * sgn * (job.gutter * MM - creep + job.grind_mm * MM / 2)
        dx_cell = flip * sgn * (-creep)
    bl = job.bleed * MM
    every = kind == "repeat"
    half = g["C"] // 2 if side.get("wt") else 0
    left = bl if (every or c == 0 or (half and c == half)) else 0
    right = bl if (every or c == g["C"] - 1 or (half and c == half - 1)) else 0
    bottom = bl if (every or kind == "cover" or r == g["R"] - 1) else 0
    top = bl if (every or kind == "cover" or r == 0) else 0
    clip = (cx0 + dx_cell - left, cy0 - bottom, cx0 + Wc + dx_cell + right, cy0 + H + top)
    X, Y = cx0 + Wc / 2 + dx_content, cy0 + H / 2
    ctm = (Transformation().translate(-(float(box.left) + tw / 2), -(float(box.bottom) + th / 2))
           .scale(s, s).rotate(rot + (90 if r90 else 0)).translate(X, Y))

    tmp = PageObject.create_blank_page(None, g["PW"], g["PH"])
    tmp.merge_transformed_page(page, ctm)
    data = tmp.get_contents().get_data()
    extra = []
    if kind == "body" and job.folio and logical is not None:      # ترقيم الصفحة في أسفلها
        fy = cy0 + (7 * MM if rot == 0 else H - 7 * MM)
        extra.append(_text_ops(str(logical + 1), job.folio_size, X, fy, rot))
    if job.stamp_text and kind in ("body", "repeat"):             # ختم قطري شفاف
        extra.append("q /PSG gs " + _text_ops(job.stamp_text, max(min(W, H) / 6, 8), X, Y, 45 + rot, 0.3) + " Q")
    if extra:
        _ensure_resources(tmp)
        data += ("\n".join(extra)).encode("latin-1")
    stream = DecodedStreamObject()
    stream.set_data(f"q {clip[0]:.2f} {clip[1]:.2f} {clip[2] - clip[0]:.2f} {clip[3] - clip[1]:.2f} re W n\n"
                    .encode("ascii") + data + b"\nQ")
    tmp[NameObject("/Contents")] = writer._add_object(stream)
    sheet.merge_page(tmp)


def _render_side(writer, reader, g, side, job, plan, name, total_sides, sheet_no):
    sheet = writer.add_blank_page(width=g["PW"], height=g["PH"])
    for r, row in enumerate(side["grid"]):
        for c, (src, rot, logical) in enumerate(row):
            if src is None:
                continue
            place_page(writer, sheet, reader.pages[src], g, r, c, rot, logical, side, job)
    collation = None
    if job.collation and side["kind"] == "body" and side["face"] == 0 and (job.mode == MODE_FOLDED or side["k"] == 0):
        ln = max(g["mb"] - job.cm_gap - (4 if job.color_bar else 1) * MM, 2 * MM)
        steps = max(2, min(8, int(ln / (1.0 * MM))))
        collation = (side["sig"] % steps, steps)
    tag = {"body": "S", "repeat": "U", "cover": "COVER"}[side["kind"]]
    info = (f"{APP_NAME} | {name} | {tag}{side['sig'] + 1}/{side['sigs']}"
            + (f" sheet {side['k'] + 1}" if job.mode == MODE_NESTED and side["kind"] == "body" else "")
            + (" | W&T" if side.get("wt") else f" | {'FRONT' if side['face'] == 0 else 'BACK'}")
            + f" | {datetime.date.today().isoformat()}")
    if job.marks_on:
        sheet.merge_page(make_marks_page(writer, g, side, job, plan, info, collation))
    return sheet


def impose(job, src, dst, progress=None):
    """ينفذ التصفيف. يعيد قاموسًا بملخص النتيجة والملفات الناتجة."""
    reader = PdfReader(src)
    plist = parse_range(job.page_range, len(reader.pages))
    plan = plan_job(job, plist)
    name = os.path.splitext(os.path.basename(src))[0]
    sides, geos = plan["sides"], plan["geos"]
    total_steps = len(sides) + len(plan["cover_sides"])
    done = 0

    writer = PdfWriter()
    for side, g in zip(sides, geos):
        _render_side(writer, reader, g, side, job, plan, name, len(sides), 0)
        done += 1
        if progress:
            progress(done, total_steps)
    with open(dst, "wb") as f:
        writer.write(f)
    files = [dst]

    if job.split_files and not job.work_turn:
        full = PdfReader(dst)
        base, ext = os.path.splitext(dst)
        for label, start in (("front", 0), ("back", 1)):
            w2 = PdfWriter()
            for i in range(start, len(full.pages), 2):
                w2.add_page(full.pages[i])
            if len(w2.pages):
                path = f"{base}_{label}{ext}"
                with open(path, "wb") as f:
                    w2.write(f)
                files.append(path)

    if plan["cover_sides"]:
        cw = PdfWriter()
        for side, g in zip(plan["cover_sides"], plan["cover_geos"]):
            _render_side(cw, reader, g, side, job, plan, name, 2, 0)
            done += 1
            if progress:
                progress(done, total_steps)
        base, ext = os.path.splitext(dst)
        path = f"{base}_cover{ext}"
        with open(path, "wb") as f:
            cw.write(f)
        files.append(path)

    result = dict(pages=len(plist), body=len(plan["body"]), sides=len(sides),
                  sigs=sides[-1]["sigs"] if sides else 0, spine_mm=plan["spine_pt"] / MM, files=files)
    if job.job_card:
        base, ext = os.path.splitext(dst)
        card = f"{base}_jobcard{ext}"
        make_job_card(job, plan, os.path.basename(src), os.path.basename(dst), summarize(job, len(plist)), card)
        result["files"].append(card)
    return result


def required_area(job, n_total=None):
    """(العرض، الارتفاع، الصفوف، الأعمدة) المطلوبة للفرخ بالملم."""
    W, H = job.page_w, job.page_h
    ml, mr, mt, mb = job.eff_margins()
    gx, gy = job.eff_gaps()
    if job.mode == MODE_REPEAT:
        R, C = repeat_grid(job, W * MM, H * MM)
        tw, th = C * W + (C - 1) * gx, R * H + (R - 1) * gy
    else:
        size = job.per_sig
        if job.mode == MODE_FOLDED and size == 0:
            size = max(optimal_signatures(n_total or 32))
        R, C = grid_of(size, job.mode)
        if job.work_turn:
            C *= 2
        tw, th = C * (W + job.grind_mm), R * H
    gt = job.gripper * (2 if job.tumble else 1) if job.auto_margins else 0.0
    return tw + ml + mr, th + mt + mb + gt, R, C


def info_lines(job, n_total=None):
    """أسطر الحالة: المساحة المطلوبة، ملاءمة الفرخ، الملازم، الأفرخ، الكلفة، الكعب، التعويض."""
    lines = []
    try:
        need_w, need_h, R, C = required_area(job, n_total)
        lines.append(T("المساحة المطلوبة للفرخ: {w:g} × {h:g} ملم — {r} صف × {c} عمود = {n} موضعًا").format(
            w=round(need_w, 2), h=round(need_h, 2), r=R, c=C, n=R * C))
        if job.sheet_w > 0:
            fits = (need_w <= job.sheet_w and need_h <= job.sheet_h) or (need_w <= job.sheet_h and need_h <= job.sheet_w)
            lines.append(T("قياس الفرخ {sw:g} × {sh:g} ملم: {ok}").format(
                sw=job.sheet_w, sh=job.sheet_h,
                ok=T("تتسع الصفحات فيه") if fits else T("تنبيه: الفرخ أصغر من المطلوب")))
        if job.mode == MODE_REPEAT and not (job.rep_cols and job.rep_rows):
            job.rep_rows, job.rep_cols = R, C
    except ValueError as ex:
        lines.append(T("تنبيه: {m}").format(m=ex))
    if n_total:
        try:
            s = summarize(job, n_total)
            part = T("الصفحات: {n} — الملازم: {s}").format(n=n_total, s=s["sigs"])
            if s.get("sizes") and job.per_sig and s["sizes"][-1] != job.per_sig:
                part += T(" (الأخيرة {last})").format(last=s["sizes"][-1])
            lines.append(part)
            if s.get("sizes") and job.mode == MODE_FOLDED and job.per_sig == 0:
                lines.append(T("تركيب الملازم التلقائي: {combo}").format(combo=" + ".join(str(x) for x in s["sizes"])))
            lines.append(T("الأفرخ لكل نسخة: {sc:.2f} — الإجمالي لـ {copies} نسخة مع الهدر: {tot} فرخ").format(
                sc=s["sheets_copy"], copies=job.copies, tot=s["sheets_total"])
                + (T(" — الكلفة {cost:.2f}").format(cost=s["cost"]) if job.price else ""))
            if "spine" in s:
                lines.append(T("عرض الكعب المحسوب: {sp:.2f} ملم").format(sp=s["spine"]))
            if "creep_max" in s:
                lines.append(T("أقصى تعويض سماكة: {cm:.2f} ملم").format(cm=s["creep_max"]))
        except Exception:
            pass
    return lines


# ---------------------------------------------------------------- التقدير
def summarize(job, n_total):
    """أرقام مفيدة قبل التنفيذ: الملازم والأفرخ والكلفة وعرض الكعب."""
    cover_n = 0 if job.mode == MODE_REPEAT or job.cover == "none" else (2 if job.cover == "outer" else 4)
    n_body = max(n_total - cover_n, 0)
    out = dict(n_body=n_body, cover_n=cover_n)
    if job.mode == MODE_REPEAT:
        per_sheet = max(job.rep_cols * job.rep_rows, 1)
        units = math.ceil(n_total / (2 if job.rep_duplex else 1))
        out.update(sigs=units, sheets_copy=units / per_sheet, per_sheet=per_sheet)
        net = math.ceil(job.copies / per_sheet) * units
    else:
        sizes = signature_sizes(n_body, job.per_sig, job.mode)
        sheets = sum(s // 4 if job.mode == MODE_NESTED else 1 for s in sizes)
        if job.work_turn:
            sheets /= 2           # كل لوح يعطي ملزمتين بعد القص
        out.update(sigs=len(sizes), sizes=sizes, sheets_copy=sheets)
        net = sheets * job.copies
        if cover_n:
            out["spine"] = spine_width_mm(job, n_body)
    out["sheets_total"] = math.ceil(net * (1 + job.waste / 100.0))
    out["cost"] = out["sheets_total"] * job.price
    if job.creep and job.mode == MODE_NESTED and out.get("sizes"):
        out["creep_max"] = (max(out["sizes"]) // 4 - 1) * job.paper_mm
    return out


# ---------------------------------------------------------------- قراءة قياس الصفحة من الملف
def detect_page_size(path, use_trimbox=True, limit=200):
    """(العرض بالملم، الارتفاع، عدد المقاسات المختلفة، عدد الصفحات) — القياس الأكثر شيوعًا من TrimBox إن وُجد."""
    reader = PdfReader(path)
    sizes = {}
    for p in reader.pages[:limit]:
        box = p.trimbox if (use_trimbox and "/TrimBox" in p) else p.cropbox
        w, h = float(box.width) / MM, float(box.height) / MM
        if (p.get("/Rotate", 0) or 0) % 180:
            w, h = h, w
        key = (round(w, 1), round(h, 1))
        sizes[key] = sizes.get(key, 0) + 1
    (w, h), _ = max(sizes.items(), key=lambda kv: kv[1])
    return w, h, len(sizes), len(reader.pages)


# ---------------------------------------------------------------- بطاقة المهمة (PDF إنجليزي بخط لاتيني)
def make_job_card(job, plan, src_name, dst_name, summ, path):
    writer = PdfWriter()
    page = writer.add_blank_page(width=595.28, height=841.89)
    ops = []

    def txt(x, y, text, size=9, bold=False):
        ops.append(f"BT /{'F2' if bold else 'F1'} {size} Tf {x:.1f} {y:.1f} Td ({_pdf_text(str(text))}) Tj ET")

    g0 = plan["geos"][0] if plan["geos"] else plan["cover_geos"][0]
    sizes = summ.get("sizes")
    modes = {MODE_NESTED: "Nested sheets (saddle stitch)", MODE_FOLDED: "Single-sheet signatures",
             MODE_REPEAT: "Step & repeat (N-UP)"}
    marks = [n for n, on in (("crop", job.crop), ("fold", job.fold), ("collation", job.collation),
                             ("registration", job.reg_marks), ("color bar", job.color_bar),
                             ("sheet info", job.info)) if on] or ["none"]
    ml, mr, mt, mb = job.eff_margins()
    rows = [
        ("Source file", src_name), ("Output file", dst_name), ("Date", datetime.date.today().isoformat()),
        ("Pages (after range)", f"{summ['n_body'] + summ['cover_n']}  (body {summ['n_body']}, cover {summ['cover_n']})"),
        ("Page size (trim)", f"{job.page_w:g} x {job.page_h:g} mm"),
        ("Sheet size", f"{g0['PW'] / MM:.0f} x {g0['PH'] / MM:.0f} mm" + (" (auto)" if job.sheet_w <= 0 else "")),
        ("Layout", modes[job.mode] + (" + work & turn" if job.work_turn else "")),
        ("Signature", ("auto: " + " + ".join(map(str, sizes))) if (sizes and job.per_sig == 0)
         else (f"{job.per_sig} pages" if job.mode != MODE_REPEAT else "-")),
        ("Signatures / plates", summ["sigs"]),
        ("Binding direction", "Right-to-left (Arabic)" if job.rtl else "Left-to-right"),
        ("Press turn", "Tumble (top-bottom)" if job.tumble else "Turn (left-right)"),
        ("Sheets per copy", f"{summ['sheets_copy']:.2f}"),
        ("Copies / waste", f"{job.copies} / {job.waste:g}%"),
        ("Total sheets to buy", summ["sheets_total"]),
        ("Cost", f"{summ['cost']:.2f}" if job.price else "-"),
        ("Spine width", f"{summ['spine']:.2f} mm" if "spine" in summ else "-"),
        ("Margins L/R/T/B", f"{ml:g} / {mr:g} / {mt:g} / {mb:g} mm"),
        ("Bleed / gripper", f"{job.bleed:g} / {job.gripper:g} mm" + (" (auto-bleed by scaling)" if job.auto_bleed else "")),
        ("Marks", ", ".join(marks)),
        ("Paper / creep", f"{job.paper_mm:g} mm" + (f" / up to {summ['creep_max']:.2f} mm" if "creep_max" in summ else "")),
        ("Gutter / grinding", f"{job.gutter:g} / {job.grind_mm:g} mm"),
        ("Folio / stamp", f"{'on' if job.folio else 'off'} / {job.stamp_text or '-'}"),
    ]
    txt(40, 800, "Print Studio - Job Ticket", 16, True)
    y = 772
    for k, v in rows:
        txt(40, y, k, 9, True)
        txt(190, y, v, 9)
        y -= 14
    # مخطط أول لوح: الأمام والخلف
    sides = plan["sides"][:2] if plan["sides"] else []
    if len(sides) == 2 and sides[1]["face"] != 1:
        sides = sides[:1]
    txt(40, y - 8, "Plate layout (first signature) - upside-down numbers are rotated 180 deg", 9, True)
    top, xo = y - 20, 40
    for side, g in zip(sides, plan["geos"][:2]):
        sc = min(250 / g["PW"], (top - 40) / g["PH"])
        X = lambda v, xo=xo: xo + v * sc
        Y = lambda v, g=g: top - (g["PH"] - v) * sc
        ops.append(f"0.3 G 0.4 w {X(0):.1f} {Y(0):.1f} {g['PW'] * sc:.1f} {g['PH'] * sc:.1f} re S")
        for r, row in enumerate(side["grid"]):
            for c, (src, rot, _) in enumerate(row):
                cx = g["x0"] + c * (g["Wc"] + g["gx"])
                cy = g["y0"] + (g["R"] - 1 - r) * (g["H"] + g["gy"])
                ops.append(f"0.80 0.92 0.98 rg 0.2 G {X(cx):.1f} {Y(cy):.1f} {g['Wc'] * sc:.1f} {g['H'] * sc:.1f} re B")
                label = str(src + 1) if src is not None else "-"
                col = "0.75 0 0" if rot == 180 else "0 0 0"
                ops.append(f"{col} rg " + _text_ops(label, max(min(g["W"], g["H"]) * sc / 3, 6),
                                                    X(cx + g["Wc"] / 2), Y(cy + g["H"] / 2), rot))
        txt(xo, top + 2, "FRONT" if side["face"] == 0 and not side.get("wt") else ("PLATE" if side.get("wt") else "BACK"), 8, True)
        xo += g["PW"] * sc + 30
    stream = DecodedStreamObject()
    stream.set_data("\n".join(ops).encode("latin-1"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    fonts = {}
    for name, base in (("F1", "Helvetica"), ("F2", "Helvetica-Bold"), ("PSF", "Helvetica")):
        fonts[NameObject("/" + name)] = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                                          NameObject("/Subtype"): NameObject("/Type1"),
                                                          NameObject("/BaseFont"): NameObject("/" + base)})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject(fonts)})
    with open(path, "wb") as f:
        writer.write(f)
    return path


# ---------------------------------------------------------------- مجلد مراقبة وسطر الأوامر
def scan_folder_once(job, folder, seen, log=print):
    """يصفّف كل ملف PDF جديد في المجلد إلى مجلد فرعي imposed. يعيد قائمة الملفات الناتجة."""
    out_dir, done = os.path.join(folder, "imposed"), []
    for name in sorted(os.listdir(folder)):
        if not name.lower().endswith(".pdf"):
            continue
        path = os.path.join(folder, name)
        try:
            st = os.stat(path)
            sig = (st.st_size, int(st.st_mtime))
            if seen.get(path) == sig:
                continue
            time.sleep(0.2)
            if os.stat(path).st_size != st.st_size:      # ما زال الملف يُكتب
                continue
        except OSError:
            continue
        seen[path] = sig
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, os.path.splitext(name)[0] + "_imposed.pdf")
        try:
            impose(job, path, out)
            log(T("تم: {n}").format(n=name))
            done.append(out)
        except Exception as ex:
            log(T("فشل {n}: {e}").format(n=name, e=ex))
    return done


def watch_folder(job, folder, log=print, interval=2.0, stop=lambda: False):
    seen = {}
    log(T("مراقبة المجلد: {f}").format(f=folder))
    while not stop():
        scan_folder_once(job, folder, seen, log)
        time.sleep(interval)


def _coerce(ftype, text):
    if ftype is bool:
        return str(text).lower() in ("1", "true", "yes", "y", "on")
    if ftype is int:
        return int(float(text))
    if ftype is float:
        return float(text)
    return str(text)


def cli_main(argv):
    ap = argparse.ArgumentParser(prog="print_studio", description="Print Studio — PDF imposition (command line)")
    ap.add_argument("input", nargs="?", help="source PDF")
    ap.add_argument("output", nargs="?", help="output PDF (default: <input>_imposed.pdf)")
    ap.add_argument("--mode", choices=(MODE_NESTED, MODE_FOLDED, MODE_REPEAT))
    ap.add_argument("--sig", type=int, help="pages per signature (0 = automatic optimal)")
    ap.add_argument("--page", help="page size WxH in mm, e.g. 148x210")
    ap.add_argument("--sheet", help="sheet size WxH in mm, e.g. 700x1000")
    ap.add_argument("--rtl", action="store_true", help="right-to-left binding (Arabic)")
    ap.add_argument("--ltr", action="store_true", help="left-to-right binding")
    ap.add_argument("--config", help="JSON file with job fields")
    ap.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE", help="any job field, repeatable")
    ap.add_argument("--watch", metavar="DIR", help="watch a folder and impose new PDFs into DIR/imposed")
    ap.add_argument("--lang", choices=("ar", "en"), default="en")
    ap.add_argument("--list-fields", action="store_true")
    a = ap.parse_args(argv)
    set_lang(a.lang)
    types = {f.name: f.type for f in fields(Job)}
    if a.list_fields:
        for f in fields(Job):
            print(f"{f.name:14} {getattr(f.type, '__name__', f.type):6} default={getattr(Job(), f.name)!r}")
        return 0
    data = {}
    if a.config:
        with open(a.config, encoding="utf-8") as fh:
            data.update(json.load(fh))
    for item in a.set:
        k, _, v = item.partition("=")
        if k not in types:
            print(f"unknown field: {k}", file=sys.stderr)
            return 2
        data[k] = _coerce(types[k], v)
    job = Job.from_dict(data)
    if a.mode:
        job.mode = a.mode
    if a.sig is not None:
        job.per_sig = a.sig
    if a.page:
        job.page_w, job.page_h = (float(x) for x in a.page.lower().split("x"))
    if a.sheet:
        job.sheet_w, job.sheet_h = (float(x) for x in a.sheet.lower().split("x"))
    if a.rtl:
        job.rtl = True
    if a.ltr:
        job.rtl = False
    try:
        job.validate()
        if a.watch:
            watch_folder(job, a.watch)
            return 0
        if not a.input:
            ap.print_usage()
            return 2
        out = a.output or os.path.splitext(a.input)[0] + "_imposed.pdf"
        r = impose(job, a.input, out)
    except (UserError, OSError) as ex:
        print("error:", ex, file=sys.stderr)
        return 1
    print(f"OK  pages={r['pages']} signatures={r['sigs']} sheet-sides={r['sides']}")
    for f in r["files"]:
        print("   ", f)
    return 0


check_layouts()


# ---------------------------------------------------------------- الترجمة (عربي -> إنجليزي)
EN.update({
    'نطاق الصفحات فارغ': 'The page range is empty',
    'عدد الصفحات أقل من أن يُفصل منه الغلاف': 'Too few pages to separate a cover',
    'في نمط التكرار حدّد قياس الفرخ، أو أدخل عدد الأعمدة والصفوف': 'In repeat mode set the sheet size, or enter the number of columns and rows',
    'الصفحة لا تتسع في الفرخ المحدد': 'The page does not fit on the chosen sheet',
    'قياس الصفحة يجب أن يكون أكبر من صفر': 'Page size must be greater than zero',
    'في نمط الفرخ الواحد يجب أن تكون الملزمة 4 أو 8 أو 16 أو 32 صفحة (أو تلقائي)': 'In single-sheet mode the signature must be 4, 8, 16 or 32 pages (or automatic)',
    'عدد صفحات الملزمة يجب أن يكون من مضاعفات 4': 'Pages per signature must be a multiple of 4',
    'Work & Turn يعمل مع القلب الجانبي فقط': 'Work & Turn works with the side turn only',
    'الهامش السفلي أصغر من هامش الماسك': 'The bottom margin is smaller than the gripper margin',
    'أدخل عرض الفرخ وارتفاعه معًا': 'Enter both the sheet width and height',
    'مراقبة المجلد: {f}': 'Watching folder: {f}',
    'القيم السالبة غير مسموحة': 'Negative values are not allowed',
    'المساحة المطلوبة للفرخ: {w:g} × {h:g} ملم — {r} صف × {c} عمود = {n} موضعًا': 'Required sheet area: {w:g} × {h:g} mm — {r} rows × {c} columns = {n} positions',
    'الصفحات: {n} — الملازم: {s}': 'Pages: {n} — Signatures: {s}',
    'المسافة بين النسخ يجب ألا تقل عن {g:.0f} ملم لتتسع علامات القص': 'The gap between copies must be at least {g:.0f} mm to fit the crop marks',
    'نطاق غير صحيح: {tok}': 'Invalid range: {tok}',
    'النطاق {tok} خارج صفحات الملف (1–{total})': 'Range {tok} is outside the file pages (1–{total})',
    'قياس الفرخ {sw:g} × {sh:g} ملم: {ok}': 'Sheet size {sw:g} × {sh:g} mm: {ok}',
    'تنبيه: {m}': 'Warning: {m}',
    ' (الأخيرة {last})': ' (last: {last})',
    'تم: {n}': 'Done: {n}',
    'هوامش الفرخ يجب ألا تقل عن {need:g} ملم لتتسع العلامات (أو أوقف العلامات)': 'Sheet margins must be at least {need:g} mm to fit the marks (or turn the marks off)',
    'قياس الفرخ ({sw:g}×{sh:g} ملم) أصغر من المساحة المطلوبة ({nw:.0f}×{nh:.0f} ملم). كبّر الفرخ أو صغّر الصفحة أو الهوامش.': 'The sheet ({sw:g}×{sh:g} mm) is smaller than the required area ({nw:.0f}×{nh:.0f} mm). Use a larger sheet or reduce the page size or margins.',
    'تتسع الصفحات فيه': 'the pages fit',
    'تنبيه: الفرخ أصغر من المطلوب': 'Warning: the sheet is smaller than required',
    'تركيب الملازم التلقائي: {combo}': 'Automatic signature mix: {combo}',
    'الأفرخ لكل نسخة: {sc:.2f} — الإجمالي لـ {copies} نسخة مع الهدر: {tot} فرخ': 'Sheets per copy: {sc:.2f} — total for {copies} copies incl. waste: {tot} sheets',
    'عرض الكعب المحسوب: {sp:.2f} ملم': 'Calculated spine width: {sp:.2f} mm',
    'أقصى تعويض سماكة: {cm:.2f} ملم': 'Maximum creep: {cm:.2f} mm',
    'فشل {n}: {e}': 'Failed {n}: {e}',
    ' — الكلفة {cost:.2f}': ' — cost {cost:.2f}',
    'ملم': 'mm',
    'سم': 'cm',
    'بوصة': 'in',
    '17×24 سم': '17×24 cm',
    '14×20 سم': '14×20 cm',
    'بطاقة (90×50)': 'Card (90×50)',
    'مخصص': 'Custom',
    'تلقائي (حسب التصفيف)': 'Automatic (from layout)',
    '35×50 سم': '35×50 cm',
    '50×70 سم': '50×70 cm',
    '70×100 سم': '70×100 cm',
    'الوجه الأمامي': 'Front side',
    'الوجه الخلفي': 'Back side',
    '📂 فتح': '📂 Open',
    '💾 حفظ باسم': '💾 Save as',
    '▶ تنفيذ التصفيف': '▶ Run imposition',
    '⚙ خيارات متقدمة': '⚙ Advanced',
    '⤢ ملاءمة': '⤢ Fit',
    'عرض العمود': 'Column width',
    'ارتفاع الصف': 'Row height',
    'الأعمدة': 'Columns',
    'الصفوف': 'Rows',
    'ملف': 'File',
    'تحرير': 'Edit',
    'التصفيف': 'Imposition',
    'صفحات التصفيف': 'Pages',
    'عرض': 'View',
    'Language / اللغة': 'Language / اللغة',
    'نافذة': 'Window',
    'مساعدة': 'Help',
    'كتيّب بملازم مثلى (تلقائي)': 'Booklet, optimal signatures (auto)',
    'كتيّب 4 صفحات على الفرخ — طيّة واحدة': 'Booklet, 4 pages per sheet — 1 fold',
    'كتيّب 8 صفحات على الفرخ — طيّتان': 'Booklet, 8 pages per sheet — 2 folds',
    'كتيّب 16 صفحة على الفرخ — 3 طيّات': 'Booklet, 16 pages per sheet — 3 folds',
    'كتيّب 32 صفحة على الفرخ — 4 طيّات': 'Booklet, 32 pages per sheet — 4 folds',
    'كتيّب مدبّس (أفرخ متداخلة) — ملزمة 8': 'Saddle-stitched (nested sheets) — signature 8',
    'كتيّب مدبّس (أفرخ متداخلة) — ملزمة 16': 'Saddle-stitched (nested sheets) — signature 16',
    'تكرار وجه واحد (N-UP)': 'Repeat, one side (N-UP)',
    'تكرار وجهين: أمام وخلف (N-UP)': 'Repeat, two sides: front and back (N-UP)',
    'الطباعة على الوجهين:': 'Two-sided printing:',
    '• جانبي (Turn): اقلب الورقة حول المحور الرأسي (يمين ↔ يسار) كما تظهر في الملف.': '• Turn (side): flip the sheet around its vertical axis (left ↔ right), as shown in the file.',
    '• علوي (Tumble): اقلبها حول المحور الأفقي (أعلى ↔ أسفل).': '• Tumble (top): flip it around the horizontal axis (top ↔ bottom).',
    '• Work & Turn: لوح واحد يحمل الأمام والخلف؛ اطبعه ثم اقلب الورقة جانبيًا واطبعه ثانية، ثم اقصّها نصفين.': '• Work & Turn: one plate carries front and back; print it, flip the sheet sideways, print again, then cut in half.',
    '• الماسك (Gripper): الحافة التي تمسكها الماكينة، وتبقى بلا طباعة.': '• Gripper: the edge held by the press; it is left unprinted.',
    '• علامة الملزمة: مستطيل أسود على الكعب يتدرج موضعه، فيكشف أي خطأ في ترتيب الملازم.': '• Collation mark: a black bar on the spine whose position steps down, revealing any signature order error.',
    '• علامات التسجيل وشريط الألوان: للطباعة الأوفست (CMYK).': '• Registration marks and color bar: for offset (CMYK) printing.',
    '• الغلاف يُحفظ في ملف مستقل (_cover) بعرض الكعب المحسوب.': '• The cover is saved as a separate file (_cover) with the calculated spine width.',
    '• بطاقة المهمة (_jobcard) ملف PDF بالإنجليزية يضم الإعدادات والمخطط.': '• The job ticket (_jobcard) is an English PDF with the settings and layout diagram.',
    'الغلاف — ': 'Cover — ',
    'افتح ملف PDF للبدء — المعاينة تعرض التصفيف الحالي': 'Open a PDF to start — the preview shows the current imposition',
    'الهوامش والمسافات': 'Margins and spacing',
    'هوامش التصفيف': 'Imposition margins',
    'يمين': 'Right',
    'أسفل': 'Bottom',
    'يسار': 'Left',
    'أعلى': 'Top',
    'حجم الموضع (الصفحة)': 'Position size (page)',
    'المسافات بين': 'Gaps between',
    'مظهر التصفيف': 'Imposition appearance',
    'أعمدة': 'Columns',
    'صفوف': 'Rows',
    'وجه واحد': 'One-sided',
    'وجهان (معكوس)': 'Two-sided (mirrored)',
    'تكرار على الفرخ (N-UP)': 'Repeat on sheet (N-UP)',
    'كتيّب بملازم (فرخ واحد)': 'Booklet, signatures (single sheet)',
    'كتيّب مدبّس (أفرخ متداخلة)': 'Booklet, saddle-stitched (nested)',
    'من اليمين (عربي)': 'Right-to-left (Arabic)',
    'من اليسار (إنجليزي)': 'Left-to-right (English)',
    'قوالب التصفيف': 'Imposition presets',
    'العلامات': 'Marks',
    'قياس الفرخ': 'Sheet size',
    'ارتفاع': 'Height',
    'نطاق الصفحات': 'Page range',
    'مثال: 1-8,b,12   (b = صفحة بيضاء)': 'Example: 1-8,b,12   (b = blank page)',
    'العلامات والزيادة': 'Marks and bleed',
    'إضافات': 'Extras',
    'للأوفست (CMYK)': 'For offset (CMYK)',
    'حدود القص': 'Trim boxes',
    'الهامش التلقائي حول الفرخ': 'Automatic sheet margin',
    'ملم/وحدة': 'in current unit',
    'الزيادة (Bleed)': 'Bleed',
    'خارج حدّ القص': 'beyond the trim',
    'توليد الزيادة': 'Bleed generation',
    'هامش الماسك (Gripper)': 'Gripper margin',
    'من أسفل الفرخ': 'from the sheet bottom',
    'القلب عند الطباعة': 'Press turn',
    'لوح واحد للوجهين': 'One plate for both sides',
    'التجليد والغلاف': 'Binding and cover',
    'سماكة الورقة (ملم)': 'Paper thickness (mm)',
    'تعويض السماكة': 'Creep compensation',
    'هامش التجليد': 'Binding margin',
    'إزاحة المحتوى بعيدًا عن الكعب': 'shifts content away from the spine',
    'طحن الكعب (تجليد لاصق)': 'Spine grinding (perfect binding)',
    'سماحية عند الكعب': 'allowance at the spine',
    'الغلاف': 'Cover',
    'سماكة الغلاف (ملم)': 'Cover thickness (mm)',
    'الصفحات': 'Pages',
    'مثال: 1-8,b,12': 'Example: 1-8,b,12',
    'الترقيم': 'Numbering',
    'حجم رقم الصفحة (نقطة)': 'Page number size (pt)',
    'ختم/نص شفاف (لاتيني)': 'Transparent stamp/text (Latin)',
    'مثال: DRAFT': 'Example: DRAFT',
    'قياس الصفحة': 'Page size',
    'التقدير والإخراج': 'Estimate and output',
    'عدد النسخ المطلوبة': 'Copies required',
    'نسبة الهدر %': 'Waste %',
    'سعر الفرخ': 'Price per sheet',
    'الإخراج': 'Output',
    'بطاقة المهمة': 'Job ticket',
    'حفظ قالب': 'Save preset',
    'اسم القالب:': 'Preset name:',
    'فتح ملف PDF…': 'Open PDF…',
    'فتح عدة ملفات (دفعة)…': 'Open several files (batch)…',
    'فتح حديثًا': 'Open recent',
    'بطاقة المهمة (PDF)…': 'Job ticket (PDF)…',
    'مجلد مراقبة (تصفيف تلقائي)…': 'Watch folder (automatic imposition)…',
    'حفظ باسم…': 'Save as…',
    'تنفيذ التصفيف': 'Run imposition',
    'خروج': 'Exit',
    'إعادة الإعدادات الافتراضية': 'Reset to defaults',
    'تصفير الهوامش والمسافات': 'Zero margins and spacing',
    'خيارات متقدمة…': 'Advanced options…',
    'حاسبة الفرخ والكلفة…': 'Sheet and cost calculator…',
    'حفظ الإعدادات كقالب…': 'Save settings as preset…',
    'القوالب المحفوظة': 'Saved presets',
    'حذف قالب': 'Delete preset',
    'نطاق الصفحات…': 'Page range…',
    'قراءة قياس الصفحة من الملف': 'Read page size from the file',
    'قراءة القياس تلقائيًا عند الفتح': 'Read the size automatically on open',
    'فصل الغلاف': 'Separate cover',
    'بدون': 'None',
    'صفحتان (خارجي)': '2 pages (outer)',
    '4 صفحات': '4 pages',
    'تدوير الصفحات العريضة تلقائيًا': 'Auto-rotate wide pages',
    'الحجم الفعلي (بدون ملاءمة)': 'Actual size (no fitting)',
    'تكبير': 'Zoom in',
    'تصغير': 'Zoom out',
    'ملاءمة النافذة': 'Fit to window',
    'إظهار أرقام الصفحات': 'Show page numbers',
    'صور مصغّرة للصفحات': 'Page thumbnails',
    'لون المواضع…': 'Position color…',
    'الوضع الداكن': 'Dark mode',
    'العربية': 'Arabic',
    'الخيارات المتقدمة': 'Advanced options',
    'إعادة الرسم': 'Redraw',
    'الطباعة على الوجهين': 'Two-sided printing',
    'عن البرنامج': 'About',
    'حاسبة الفرخ والكلفة': 'Sheet and cost calculator',
    'تم': 'Done',
    'الوجه الخارجي': 'Outside',
    'الوجه الداخلي': 'Inside',
    ' — التصفيف الطباعي': ' — Imposition',
    'تنبيه': 'Notice',
    'في الدفعة تُحفظ النواتج بجانب الملفات الأصلية باللاحقة _imposed': 'In batch mode, outputs are saved next to the source files with the suffix _imposed',
    'خيارات متقدمة — ': 'Advanced options — ',
    'افتح ملف PDF أولًا': 'Open a PDF first',
    'حُفظت بطاقة المهمة': 'The job ticket was saved',
    'أُوقفت مراقبة المجلد': 'Folder watching stopped',
    'عن ': 'About ',
    'معاينة تجريبية — افتح ملف PDF لعرض صفحاتك': 'Sample preview — open a PDF to see your pages',
    'افتح ملفًا أولًا': 'Open a file first',
    'خطأ': 'Error',
    'الوحدة': 'Unit',
    'هوامش تلقائية': 'Automatic margins',
    'مسافات تلقائية': 'Automatic gaps',
    'تلقائي': 'Auto',
    'صفحات الملزمة': 'Pages per signature',
    'ملاءمة الصفحة للموضع تلقائيًا': 'Fit page to position automatically',
    'إظهار العلامات': 'Show marks',
    'خيارات…': 'Options…',
    'تحديد يدويًا': 'Set manually',
    'معاينة': 'Preview',
    'ألوان': 'Colors',
    'علامات الطي': 'Fold marks',
    'علامات القص': 'Crop marks',
    'معلومات الفرخ': 'Sheet info',
    'علامة الملزمة': 'Collation mark',
    'علامات التسجيل': 'Registration marks',
    'شريط الألوان': 'Color bar',
    'استخدام TrimBox من الملف إن وُجد': 'Use the file TrimBox if present',
    'تكبير خفيف عند غياب الزيادة في الملف': 'Slight scale-up when the file has no bleed',
    'جانبي (Turn)': 'Side (Turn)',
    'علوي (Tumble)': 'Top (Tumble)',
    'Work & Turn (يُقص نصفين بعد الطباعة)': 'Work & Turn (cut in half after printing)',
    'تفعيل Creep (للأفرخ المتداخلة)': 'Enable creep (nested sheets)',
    'ترقيم الصفحات (Folio)': 'Page numbering (Folio)',
    'ملفان منفصلان للأمام والخلف': 'Separate files for front and back',
    'إنشاء بطاقة مهمة PDF مع الناتج': 'Create a PDF job ticket with the output',
    'اختلفت مقاسات الصفحات في الملف ({n} مقاسات) — اعتُمد الأكثر شيوعًا': 'Page sizes differ in the file ({n} sizes) — the most common one was used',
    'تجري مراقبة المجلد: {f} — النواتج في المجلد الفرعي imposed': 'Watching folder: {f} — outputs go to the imposed subfolder',
    '(لا توجد ملفات)': '(no files)',
    '(لا توجد قوالب)': '(no presets)',
    'تنبيه: أدخل أرقامًا صحيحة في الخانات': 'Warning: enter valid numbers in the fields',
    'أدخل أرقامًا صحيحة في الخانات': 'Enter valid numbers in the fields',
    'تحقق من الإعدادات والملف': 'Check the settings and the file',
    'الشبكة: {r} صف × {c} عمود': 'Grid: {r} rows × {c} columns',
    'لعرض صور الصفحات المصغّرة ثبّت المكتبة:  pip install pypdfium2': 'To show page thumbnails install:  pip install pypdfium2',
    '\n\nللطباعة على الوجهين اقلب الورقة ': '\n\nFor two-sided printing, flip the sheet ',
    'حول المحور الأفقي (علوي).': 'around the horizontal axis (tumble).',
    'حول المحور الرأسي (جانبي) كما تظهر في الملف.': 'around the vertical axis (turn), as shown in the file.',
    'يُحفظ الغلاف في ملف مستقل (_cover) بعرض كعب محسوب من عدد الصفحات.': 'The cover is saved as a separate file (_cover) with a spine width calculated from the page count.',
    'إغلاق': 'Close',
    'تعذّر التصفيف التلقائي': 'Automatic imposition failed',
    'تنبيه: ': 'Warning: ',
    'أدخل أرقامًا صحيحة': 'Enter valid numbers',
    'تصفيف الملازم وتجهيزها للطباعة': 'Signature imposition and print preparation',
    '\n\nالملفات:': '\n\nFiles:',
    'تم التصفيف بنجاح ({n} ملف)\nالصفحات: {p} — الملازم: {s} — أوجه الفرخ: {f}': 'Imposition completed ({n} file(s))\nPages: {p} — Signatures: {s} — Sheet sides: {f}',
    '\nعرض الكعب: {sp:.2f} ملم': '\nSpine width: {sp:.2f} mm',
})



# ================================================================ الواجهة (على نسق برامج التصفيف الاحترافية)
LOGO_B64 = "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"
ICON_B64 = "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"
PRESET_FILE = os.path.join(os.path.expanduser("~"), ".print_studio_presets.json")
SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".print_studio.json")
UNIT_FIELDS = ("page_w", "page_h", "sheet_w", "sheet_h", "slug", "bleed", "gripper", "gutter", "grind_mm",
               "gap_x", "gap_y", "margin_l", "margin_r", "margin_t", "margin_b")
SIG_CHOICES = ["4", "8", "16", "32", "64"]
UNIT_AR, UNIT_EN, UNIT_MM = (T("ملم"), T("سم"), T("بوصة")), ("mm", "cm", "in"), (1.0, 10.0, 25.4)


def page_presets():
    return {"A6 (105×148)": (105, 148), "A5 (148×210)": (148, 210), "B5 (176×250)": (176, 250),
            "A4 (210×297)": (210, 297), T("17×24 سم"): (170, 240), T("14×20 سم"): (140, 200),
            T("بطاقة (90×50)"): (90, 50), T("مخصص"): None}


def sheet_presets():
    return {T("تلقائي (حسب التصفيف)"): None, "A4 (210×297)": (210, 297), "A3 (297×420)": (297, 420),
            "SRA3 (320×450)": (320, 450), "A2 (420×594)": (420, 594), T("35×50 سم"): (350, 500),
            T("50×70 سم"): (500, 700), T("70×100 سم"): (700, 1000), T("مخصص"): "custom"}


def unit_table():
    return {T(ar): mm for ar, mm in zip(UNIT_AR, UNIT_MM)}


def canon_unit(text):
    """يحوّل اسم الوحدة (بأي لغة) إلى اسمها في اللغة الحالية."""
    for ar, en in zip(UNIT_AR, UNIT_EN):
        if text in (ar, en):
            return T(ar)
    return text


def imposition_presets():
    return [
        (T("كتيّب بملازم مثلى (تلقائي)"), dict(mode=MODE_FOLDED, per_sig=0)),
        (T("كتيّب 4 صفحات على الفرخ — طيّة واحدة"), dict(mode=MODE_FOLDED, per_sig=4)),
        (T("كتيّب 8 صفحات على الفرخ — طيّتان"), dict(mode=MODE_FOLDED, per_sig=8)),
        (T("كتيّب 16 صفحة على الفرخ — 3 طيّات"), dict(mode=MODE_FOLDED, per_sig=16)),
        (T("كتيّب 32 صفحة على الفرخ — 4 طيّات"), dict(mode=MODE_FOLDED, per_sig=32)),
        (T("كتيّب مدبّس (أفرخ متداخلة) — ملزمة 8"), dict(mode=MODE_NESTED, per_sig=8)),
        (T("كتيّب مدبّس (أفرخ متداخلة) — ملزمة 16"), dict(mode=MODE_NESTED, per_sig=16)),
        (T("تكرار وجه واحد (N-UP)"), dict(mode=MODE_REPEAT, rep_duplex=False)),
        (T("تكرار وجهين: أمام وخلف (N-UP)"), dict(mode=MODE_REPEAT, rep_duplex=True)),
    ]


def help_print():
    return "\n".join([
        T("الطباعة على الوجهين:"),
        T("• جانبي (Turn): اقلب الورقة حول المحور الرأسي (يمين ↔ يسار) كما تظهر في الملف."),
        T("• علوي (Tumble): اقلبها حول المحور الأفقي (أعلى ↔ أسفل)."),
        T("• Work & Turn: لوح واحد يحمل الأمام والخلف؛ اطبعه ثم اقلب الورقة جانبيًا واطبعه ثانية، ثم اقصّها نصفين."),
        T("• الماسك (Gripper): الحافة التي تمسكها الماكينة، وتبقى بلا طباعة."),
        T("• علامة الملزمة: مستطيل أسود على الكعب يتدرج موضعه، فيكشف أي خطأ في ترتيب الملازم."),
        T("• علامات التسجيل وشريط الألوان: للطباعة الأوفست (CMYK)."),
        T("• الغلاف يُحفظ في ملف مستقل (_cover) بعرض الكعب المحسوب."),
        T("• بطاقة المهمة (_jobcard) ملف PDF بالإنجليزية يضم الإعدادات والمخطط.")])


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(d):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def _fmt(x):
    return ("%.3f" % x).rstrip("0").rstrip(".") if x else "0"


def make_thumbnailer(path):
    """دالة (فهرس الصفحة، العرض px، الارتفاع px) -> صورة PIL مصغّرة، أو None إن لم تتوفر pypdfium2."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None
    try:
        pdf = pdfium.PdfDocument(path)
    except Exception:
        return None
    cache = {}

    def get(idx, wpx, hpx):
        key = (idx, wpx, hpx)
        if key not in cache:
            try:
                page = pdf[idx]
                pw, ph = page.get_size()
                cache[key] = page.render(scale=max(min(wpx / pw, hpx / ph), 0.02)).to_pil()
            except Exception:
                cache[key] = None
        return cache[key]

    return get


def make_photo_factory(tk):
    def photo(img):
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG")
        return tk.PhotoImage(data=base64.b64encode(buf.getvalue()))
    return photo


def group_sheets(items):
    """يجمع الأوجه في أفرخ: (الأمامي، الخلفي أو None)."""
    out, i = [], 0
    while i < len(items):
        s, _ = items[i]
        nxt = items[i + 1][0] if i + 1 < len(items) else None
        if s["face"] == 0 and nxt and nxt["face"] == 1 and nxt["kind"] == s["kind"] \
                and nxt["sig"] == s["sig"] and nxt["k"] == s["k"]:
            out.append((items[i], items[i + 1]))
            i += 2
        else:
            out.append((items[i], None))
            i += 1
    return out


def side_title(side):
    if side["kind"] == "cover":
        return T("الغلاف — ") + (T("الوجه الخارجي") if side["face"] == 0 else T("الوجه الداخلي"))
    return T("الوجه الأمامي") if side["face"] == 0 else T("الوجه الخلفي")


def draw_message(cv, text, cw, ch):
    cv.delete("all")
    cv.create_rectangle(0, 0, cw, ch, fill="#a6a6a6", outline="")
    cv.create_text(cw / 2, ch / 2, text=text, fill="white", font=("Arial", 12), width=max(cw - 80, 200))


def draw_sheets(cv, job, pair, cw, ch, zoom=1.0, numbers=True, color="#bfe9f5", thumbs=None, photo=None,
                cache=None):
    """يرسم الوجهين الأمامي والخلفي جنبًا إلى جنب مع مساطر بالملم."""
    cv.delete("all")
    cv.create_rectangle(0, 0, cw, ch, fill="#a6a6a6", outline="")
    sheets = [pair[0]] + ([pair[1]] if pair[1] else [])
    left_pad, top_pad, gap_px = 36, 46, 18
    total_w = sum(g["PW"] for _, g in sheets)
    avail_w = cw - left_pad - 12 - gap_px * (len(sheets) - 1)
    avail_h = ch - top_pad - 12
    sc = min(avail_w / total_w, avail_h / max(g["PH"] for _, g in sheets)) * zoom
    if sc <= 0:
        return
    # المساطر
    cv.create_rectangle(0, 0, cw, 18, fill="#e8e8e8", outline="")
    cv.create_rectangle(0, 0, 30, ch, fill="#e8e8e8", outline="")
    pw0, ph0 = sheets[0][1]["PW"], sheets[0][1]["PH"]
    step = next((s for s in (10, 20, 50, 100, 200, 500) if s * MM * sc >= 38), 500)
    mm = 0
    while mm * MM <= pw0 + 0.01:
        x = left_pad + mm * MM * sc
        cv.create_line(x, 10, x, 18, fill="#444")
        cv.create_text(x + 2, 7, text=str(mm), anchor="w", font=("Arial", 7), fill="#222")
        mm += step
    mm = 0
    while mm * MM <= ph0 + 0.01:
        y = top_pad + mm * MM * sc
        cv.create_line(22, y, 30, y, fill="#444")
        cv.create_text(2, y + 2, text=str(mm), anchor="nw", font=("Arial", 7), fill="#222")
        mm += step

    xo = left_pad
    for side, g in sheets:
        PW, PH = g["PW"], g["PH"]
        X = lambda x, xo=xo: xo + x * sc
        Y = lambda y, PH=PH: top_pad + (PH - y) * sc
        cv.create_rectangle(X(0), top_pad - 24, X(PW), top_pad - 4, fill="#7a7a7a", outline="")
        cv.create_text(X(PW / 2), top_pad - 14, text=side_title(side), fill="white", font=("Arial", 10, "bold"))
        cv.create_rectangle(X(0), Y(PH), X(PW), Y(0), fill="white", outline="#555")
        W, H, x0, y0 = g["W"], g["H"], g["x0"], g["y0"]
        # حدّ القص
        cv.create_rectangle(X(x0), Y(y0 + g["th"]), X(x0 + g["tw"]), Y(y0), outline="#888", dash=(3, 3))
        if job.gripper > 0:
            yy = Y(job.gripper * MM)
            cv.create_line(X(0), yy, X(PW), yy, fill="#999", dash=(2, 2))
        # علامات القص
        if job.crop and side["kind"] != "repeat":
            t, gp = 5 * MM, job.cm_gap
            for cx, sx in ((x0, -1), (x0 + g["tw"], 1)):
                for cy, sy in ((y0, -1), (y0 + g["th"], 1)):
                    cv.create_line(X(cx + sx * gp), Y(cy), X(cx + sx * (gp + t)), Y(cy), fill="#222")
                    cv.create_line(X(cx), Y(cy + sy * gp), X(cx), Y(cy + sy * (gp + t)), fill="#222")
        for r, row in enumerate(side["grid"]):
            for c, (src, rot, logical) in enumerate(row):
                cx = x0 + c * (W + g["gx"])
                cy = y0 + (g["R"] - 1 - r) * (H + g["gy"])
                cv.create_rectangle(X(cx), Y(cy + H), X(cx + W), Y(cy),
                                    fill=color if src is not None else "#ececec", outline="#1b3a57")
                if not numbers:
                    continue
                kw = {"angle": 180} if rot == 180 else {}
                ph = None
                if thumbs and photo is not None and src is not None:
                    wpx, hpx = max(int(W * sc) - 2, 4), max(int(H * sc) - 2, 4)
                    key = (src, rot, wpx, hpx)
                    if cache is not None and key in cache:
                        ph = cache[key]
                    else:
                        img = thumbs(src, wpx, hpx)
                        if img is not None:
                            ph = photo(img.rotate(180) if rot == 180 else img)
                        if cache is not None:
                            cache[key] = ph
                if ph is not None:
                    cv.create_image(X(cx + W / 2), Y(cy + H / 2), image=ph)
                    badge = str(src + 1)
                    bx, by = (X(cx + W - 5 * MM), Y(cy + 5 * MM)) if rot == 180 else (X(cx + 5 * MM), Y(cy + H - 5 * MM))
                    cv.create_text(bx, by, text=badge, fill="#c0392b", font=("Arial", 9, "bold"), **kw)
                    continue
                text = str(src + 1) if src is not None else "—"
                size = max(9, min(40, int(min(W, H) * sc / 2.4)))
                cv.create_text(X(cx + W / 2), Y(cy + H / 2), text=text, fill="#0b2e4f",
                               font=("Arial", size, "bold"), **kw)
                cv.create_text(X(cx + W / 2), Y(cy + H - 5 * MM), text="▲", fill="#c0392b", font=("Arial", 7), **kw)
        xo += PW * sc + gap_px


def main():
    """نقطة التشغيل: العربية افتراضية، والإنجليزية اختيارية من قائمة اللغة (تُحفظ بين الجلسات)."""
    settings, carry = load_settings(), {}
    while True:
        set_lang(settings.get("lang", "ar"))
        action, carry = run_app(settings, carry)
        settings = load_settings()
        if action != "restart":
            break


def run_app(settings, carry):
    import tkinter as tk
    from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

    AR = LANG == "ar"
    S, OPP, ANC, JUS, LC = ("right", "left", "e", "right", 2) if AR else ("left", "right", "w", "left", 0)
    PAGE_PRESETS, SHEET_PRESETS, UNITS = page_presets(), sheet_presets(), unit_table()
    SHEET_AUTO = list(SHEET_PRESETS)[0]
    try:                                    # سحب وإفلات الملفات (اختياري: pip install tkinterdnd2)
        from tkinterdnd2 import DND_FILES, TkinterDnD
        root, dnd = TkinterDnD.Tk(), True
    except Exception:
        root, dnd = tk.Tk(), False
    root.title(APP_NAME + (T(" — التصفيف الطباعي") if AR else " — Imposition"))
    root.geometry("1180x800")
    root.minsize(1000, 680)
    try:
        icon_img = tk.PhotoImage(data=ICON_B64)
        logo_img = tk.PhotoImage(data=LOGO_B64)
        root.iconphoto(True, icon_img)
        small_icon = icon_img.subsample(2, 2)
    except tk.TclError:
        logo_img = small_icon = None

    V = {}

    def sv(name, default):
        V[name] = tk.StringVar(value=str(default))

    def bv(name, default):
        V[name] = tk.BooleanVar(value=bool(default))

    D = Job()
    sv("unit", T("ملم")), sv("src", ""), sv("dst", "")
    sv("page_preset", "A5 (148×210)"), sv("page_w", D.page_w), sv("page_h", D.page_h)
    sv("sheet_preset", "SRA3 (320×450)"), sv("sheet_w", ""), sv("sheet_h", "")
    bv("manual_sheet", False), bv("show_marks", True), bv("previews", True), bv("zero", False), bv("thumbs", True)
    bv("reg_marks", D.reg_marks), bv("color_bar", D.color_bar), sv("grind_mm", D.grind_mm), bv("auto_bleed", D.auto_bleed)
    bv("work_turn", D.work_turn), bv("folio", D.folio), sv("folio_size", D.folio_size), sv("stamp_text", "")
    bv("job_card", D.job_card), bv("auto_size", True), bv("dark", bool(settings.get("dark")))
    for k, val in (carry or {}).items():            # استعادة الحالة بعد تبديل اللغة
        if k in V:
            V[k].set(val)
    V["unit"].set(canon_unit(V["unit"].get()))
    if V["page_preset"].get() not in PAGE_PRESETS:
        V["page_preset"].set(list(PAGE_PRESETS)[-1])
    if V["sheet_preset"].get() not in SHEET_PRESETS:
        V["sheet_preset"].set(list(SHEET_PRESETS)[-1])
    sv("cell_color", "#bfe9f5")
    sv("mode", D.mode), sv("per_sig", D.per_sig), bv("rtl", D.rtl), bv("tumble", D.tumble)
    sv("page_range", ""), sv("scale_mode", D.scale_mode), bv("auto_rotate", D.auto_rotate)
    bv("crop", D.crop), bv("fold", D.fold), bv("collation", D.collation), bv("info", D.info)
    bv("use_trimbox", D.use_trimbox)
    sv("slug", D.slug), sv("bleed", D.bleed), sv("gripper", D.gripper), sv("gutter", D.gutter)
    bv("auto_margins", D.auto_margins)
    for n in ("margin_l", "margin_r", "margin_t", "margin_b"):
        sv(n, getattr(D, n))
    bv("auto_gaps", D.auto_gaps), sv("gap_x", D.gap_x), sv("gap_y", D.gap_y)
    bv("creep", D.creep), sv("paper_mm", D.paper_mm)
    sv("cover", D.cover), sv("cover_mm", D.cover_mm), bv("split_files", D.split_files)
    sv("rep_cols", D.rep_cols), sv("rep_rows", D.rep_rows), bv("rep_duplex", D.rep_duplex)
    sv("copies", D.copies), sv("waste", D.waste), sv("price", D.price)
    v_status = tk.StringVar(value=T("افتح ملف PDF للبدء — المعاينة تعرض التصفيف الحالي"))
    v_sheetno = tk.StringVar(value="1 / 1")
    state = {"unit": V["unit"].get(), "size_note": "", "pages": {}, "sheets": [], "idx": 0, "zoom": 1.0, "lock": False,
             "thumb_path": None, "thumbs": None, "tcache": {}}
    photo = make_photo_factory(tk)
    unit_labels, shown = [], {}

    # ================= القوائم
    menubar = tk.Menu(root)
    root.config(menu=menubar)

    def menu(title):
        m = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label=title, menu=m)
        return m

    # ================= شريط الأدوات
    toolbar = ttk.Frame(root, padding=(6, 4))
    toolbar.pack(fill="x")

    def srcs():
        return [p.strip() for p in V["src"].get().split("|") if p.strip()]

    def pick_src(multi=False):
        if multi:
            ps = filedialog.askopenfilenames(filetypes=[("PDF", "*.pdf")])
        else:
            p = filedialog.askopenfilename(filetypes=[("PDF", "*.pdf")])
            ps = (p,) if p else ()
        open_files(list(ps))

    def open_files(ps):
        ps = [p for p in ps if p]
        if not ps:
            return
        V["src"].set("|".join(ps))
        V["dst"].set(os.path.splitext(ps[0])[0] + "_imposed.pdf" if len(ps) == 1 else "")
        settings["recent"] = (list(ps) + [p for p in settings.get("recent", []) if p not in ps])[:8]
        save_settings(settings)
        recent_menu_rebuild()
        if V["auto_size"].get():
            detect_size()
        else:
            refresh()

    def pick_dst():
        if len(srcs()) > 1:
            messagebox.showinfo(T("تنبيه"), T("في الدفعة تُحفظ النواتج بجانب الملفات الأصلية باللاحقة _imposed"))
            return
        p = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF", "*.pdf")])
        if p:
            V["dst"].set(p)

    def tbtn(text, cmd):
        ttk.Button(toolbar, text=text, command=cmd).pack(side="left", padx=2)

    tbtn(T("📂 فتح"), pick_src)
    tbtn(T("💾 حفظ باسم"), pick_dst)
    tbtn(T("▶ تنفيذ التصفيف"), lambda: run())
    tbtn(T("⚙ خيارات متقدمة"), lambda: open_adv())
    tbtn("＋", lambda: zoom(1.25))
    tbtn("－", lambda: zoom(0.8))
    tbtn(T("⤢ ملاءمة"), lambda: zoom(None))
    if small_icon:
        tk.Label(toolbar, image=small_icon).pack(side="right", padx=4)
    ttk.Label(toolbar, text=APP_NAME, font=("Arial", 13, "bold")).pack(side="right", padx=4)
    cb_unit = ttk.Combobox(toolbar, textvariable=V["unit"], values=list(UNITS), state="readonly", width=6,
                           justify=JUS)
    cb_unit.pack(side=S, padx=4)
    ttk.Label(toolbar, text=T("الوحدة")).pack(side="right")

    # ================= لوحة الهوامش والمسافات
    top = ttk.Frame(root, padding=(6, 2))
    top.pack(fill="x")
    margin_w, gap_w, rep_w, book_w, sheet_w_ = [], [], [], [], []

    def spin(parent, text, var, bag=None, width=7):
        f = ttk.Frame(parent)
        f.pack(side="left", padx=4, pady=2)
        ttk.Label(f, text=text).pack(side="top", anchor=ANC)
        w = ttk.Spinbox(f, from_=0, to=5000, increment=0.5, textvariable=var, width=width, justify="center")
        w.pack(side="top")
        if bag is not None:
            bag.append(w)
        return w

    g1 = ttk.LabelFrame(top, text=T("الهوامش والمسافات"))
    g1.pack(side=S, padx=4, fill="y")
    ttk.Checkbutton(g1, text=T("تصفير الهوامش والمسافات"), variable=V["zero"], command=lambda: zero_all()).pack(anchor=ANC)
    ttk.Checkbutton(g1, text=T("هوامش تلقائية"), variable=V["auto_margins"]).pack(anchor=ANC)
    ttk.Checkbutton(g1, text=T("مسافات تلقائية"), variable=V["auto_gaps"]).pack(anchor=ANC)

    g2 = ttk.LabelFrame(top, text=T("هوامش التصفيف"))
    g2.pack(side=S, padx=4, fill="y")
    for text, n in ((T("يمين"), "margin_r"), (T("أسفل"), "margin_b"), (T("يسار"), "margin_l"), (T("أعلى"), "margin_t")):
        spin(g2, text, V[n], margin_w)

    g3 = ttk.LabelFrame(top, text=T("حجم الموضع (الصفحة)"))
    g3.pack(side=S, padx=4, fill="y")

    def on_page_preset(_=None):
        size = PAGE_PRESETS.get(V["page_preset"].get())
        if size:
            set_mm("page_w", size[0])
            set_mm("page_h", size[1])

    cb_page = ttk.Combobox(g3, textvariable=V["page_preset"], values=list(PAGE_PRESETS), state="readonly",
                           width=15, justify=JUS)
    cb_page.pack(side=S, padx=4)
    cb_page.bind("<<ComboboxSelected>>", on_page_preset)
    spin(g3, T("عرض العمود"), V["page_w"])
    spin(g3, T("ارتفاع الصف"), V["page_h"])

    g4 = ttk.LabelFrame(top, text=T("المسافات بين"))
    g4.pack(side=S, padx=4, fill="y")
    spin(g4, T("الأعمدة"), V["gap_x"], gap_w)
    spin(g4, T("الصفوف"), V["gap_y"], gap_w)

    # ================= الجسم: اللوحة اليسرى + المعاينة
    body = ttk.Frame(root)
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    body.rowconfigure(0, weight=1)
    left = ttk.Frame(body, padding=(6, 4), width=270)
    left.grid(row=0, column=0, sticky="ns")
    center = ttk.Frame(body, padding=(0, 4))
    center.grid(row=0, column=1, sticky="nsew")
    center.columnconfigure(0, weight=1)
    center.rowconfigure(1, weight=1)

    # --- مظهر التصفيف
    ap = ttk.LabelFrame(left, text=T("مظهر التصفيف"))
    ap.pack(fill="x")
    r1 = ttk.Frame(ap)
    r1.pack(fill="x", padx=4, pady=3)
    for text, n in ((T("أعمدة"), "rep_cols"), (T("صفوف"), "rep_rows")):
        ttk.Label(r1, text=text).pack(side=S, padx=2)
        w = ttk.Spinbox(r1, from_=0, to=60, textvariable=V[n], width=4, justify="center")
        w.pack(side=S, padx=2)
        rep_w.append(w)
    v_grid = tk.StringVar(value="")
    ttk.Label(ap, textvariable=v_grid, foreground="#555", anchor=ANC).pack(fill="x", padx=6)
    for text, val in ((T("وجه واحد"), False), (T("وجهان (معكوس)"), True)):
        rb = ttk.Radiobutton(ap, text=text, variable=V["rep_duplex"], value=val)
        rb.pack(anchor=ANC, padx=6)
        rep_w.append(rb)
    ttk.Separator(ap).pack(fill="x", pady=3)
    for text, val in ((T("تكرار على الفرخ (N-UP)"), MODE_REPEAT), (T("كتيّب بملازم (فرخ واحد)"), MODE_FOLDED),
                      (T("كتيّب مدبّس (أفرخ متداخلة)"), MODE_NESTED)):
        ttk.Radiobutton(ap, text=text, variable=V["mode"], value=val).pack(anchor=ANC, padx=6)
    r2 = ttk.Frame(ap)
    r2.pack(fill="x", padx=4, pady=3)
    cb_sig = ttk.Combobox(r2, textvariable=V["per_sig"], values=[T("تلقائي")] + SIG_CHOICES, width=6, justify="center")
    cb_sig.pack(side=S, padx=2)
    ttk.Label(r2, text=T("صفحات الملزمة")).pack(side=S, padx=2)
    book_w.append(cb_sig)
    for text, val in ((T("من اليمين (عربي)"), True), (T("من اليسار (إنجليزي)"), False)):
        rb = ttk.Radiobutton(ap, text=text, variable=V["rtl"], value=val)
        rb.pack(anchor=ANC, padx=6)
        book_w.append(rb)
    ttk.Separator(ap).pack(fill="x", pady=3)
    ttk.Checkbutton(ap, text=T("ملاءمة الصفحة للموضع تلقائيًا"), variable=V["scale_mode"],
                    onvalue="fit", offvalue="actual").pack(anchor=ANC, padx=6)
    ttk.Checkbutton(ap, text=T("تدوير الصفحات العريضة تلقائيًا"), variable=V["auto_rotate"]).pack(anchor=ANC, padx=6)

    # --- قوالب التصفيف
    pf = ttk.LabelFrame(left, text=T("قوالب التصفيف"))
    pf.pack(fill="both", expand=True, pady=(6, 0))
    lb = tk.Listbox(pf, height=8, exportselection=False)
    PRESETS = imposition_presets()
    for name, _ in PRESETS:
        lb.insert("end", name)
    lb.pack(fill="both", expand=True, padx=4, pady=4)

    def on_preset_select(_=None):
        sel = lb.curselection()
        if not sel:
            return
        with_lock(lambda: [V[k].set(v) if k != "per_sig" else V[k].set(T("تلقائي") if v == 0 else str(v))
                           for k, v in PRESETS[sel[0]][1].items()])
        refresh()

    lb.bind("<<ListboxSelect>>", on_preset_select)

    # --- شريط قياس الفرخ والعلامات
    strip = ttk.Frame(center)
    strip.grid(row=0, column=0, sticky="ew", pady=(0, 4))
    mk = ttk.LabelFrame(strip, text=T("العلامات"))
    mk.pack(side=S, padx=4)
    ttk.Checkbutton(mk, text=T("إظهار العلامات"), variable=V["show_marks"], command=lambda: on_show_marks()).pack(
        side=S, padx=4)
    ttk.Button(mk, text=T("خيارات…"), command=lambda: open_adv()).pack(side=S, padx=4)
    sf = ttk.LabelFrame(strip, text=T("قياس الفرخ"))
    sf.pack(side=S, padx=4)
    ttk.Checkbutton(sf, text=T("تحديد يدويًا"), variable=V["manual_sheet"], command=lambda: on_manual()).pack(
        side=S, padx=4)
    cb_sheet = ttk.Combobox(sf, textvariable=V["sheet_preset"], values=[k for k in SHEET_PRESETS if k != SHEET_AUTO],
                            state="readonly", width=15, justify=JUS)
    cb_sheet.pack(side=S, padx=4)
    sheet_w_.append(cb_sheet)

    def on_sheet_preset(_=None):
        size = SHEET_PRESETS.get(V["sheet_preset"].get())
        if size and size != "custom":
            set_mm("sheet_w", size[0])
            set_mm("sheet_h", size[1])

    cb_sheet.bind("<<ComboboxSelected>>", on_sheet_preset)
    for text, n in ((T("ارتفاع"), "sheet_h"), (T("عرض"), "sheet_w")):
        ttk.Label(sf, text=text).pack(side=S)
        e = ttk.Entry(sf, textvariable=V[n], width=7, justify="center")
        e.pack(side=S, padx=2)
        sheet_w_.append(e)
    lbl = ttk.Label(sf, text=T("ملم"))
    lbl.pack(side=S)
    unit_labels.append(lbl)

    cv = tk.Canvas(center, bg="#a6a6a6", highlightthickness=0)
    cv.grid(row=1, column=0, sticky="nsew")
    cv.bind("<Configure>", lambda _e: refresh())

    # ================= الشريط السفلي والحالة
    bottom = ttk.Frame(root, padding=(8, 2))
    bottom.pack(fill="x")
    ttk.Checkbutton(bottom, text=T("معاينة"), variable=V["previews"]).pack(side="left", padx=4)

    def pick_color():
        c = colorchooser.askcolor(color=V["cell_color"].get())
        if c and c[1]:
            V["cell_color"].set(c[1])

    ttk.Button(bottom, text=T("ألوان"), command=pick_color).pack(side="left", padx=4)
    nav = ttk.Frame(bottom)
    nav.pack(side="left", padx=30)
    for text, d in (("⏮", "first"), ("◀", -1)):
        ttk.Button(nav, text=text, width=3, command=lambda d=d: go(d)).pack(side="left")
    ttk.Label(nav, textvariable=v_sheetno, width=10, anchor="center").pack(side="left", padx=4)
    for text, d in (("▶", 1), ("⏭", "last")):
        ttk.Button(nav, text=text, width=3, command=lambda d=d: go(d)).pack(side="left")
    ttk.Label(root, textvariable=v_status, anchor=ANC, justify=JUS, foreground="#222", wraplength=1120,
              relief="sunken", padding=4).pack(fill="x", padx=6, pady=(0, 4))
    bar = ttk.Progressbar(root, mode="determinate")
    bar.pack(fill="x", padx=6, pady=(0, 6))

    # ================= الوحدات
    def set_mm(name, mm):
        text = _fmt(mm / UNITS[V["unit"].get()])
        V[name].set(text)
        shown[name] = (text, mm)

    for n in UNIT_FIELDS:
        try:
            shown[n] = (V[n].get(), float(V[n].get()))
        except ValueError:
            pass

    def on_unit(_=None):
        old, new = state["unit"], V["unit"].get()
        if old == new:
            return
        with_lock(lambda: convert_units(old, new))
        state["unit"] = new
        for lb_ in unit_labels:
            lb_.configure(text=new)
        refresh()

    def convert_units(old, new):
        for n in UNIT_FIELDS:
            text = V[n].get().strip()
            if not text:
                continue
            if n in shown and shown[n][0] == text:
                mm = shown[n][1]
            else:
                try:
                    mm = float(text.replace(",", ".")) * UNITS[old]
                except ValueError:
                    continue
            new_text = _fmt(mm / UNITS[new])
            V[n].set(new_text)
            shown[n] = (new_text, mm)

    cb_unit.bind("<<ComboboxSelected>>", on_unit)

    def with_lock(fn):
        state["lock"] = True
        try:
            fn()
        finally:
            state["lock"] = False

    # ================= الإجراءات
    def on_manual():
        if V["manual_sheet"].get() and not V["sheet_w"].get().strip():
            on_sheet_preset()
        refresh()

    def on_show_marks():
        on = V["show_marks"].get()
        with_lock(lambda: (V["crop"].set(on), V["fold"].set(on)))
        refresh()

    def zero_all():
        def apply():
            if V["zero"].get():
                V["auto_margins"].set(False)
                V["auto_gaps"].set(False)
                for n in ("margin_l", "margin_r", "margin_t", "margin_b", "gap_x", "gap_y"):
                    set_mm(n, 0.0)
                for n in ("crop", "fold", "collation", "info", "show_marks"):
                    V[n].set(False)
            else:
                V["auto_margins"].set(True)
                V["auto_gaps"].set(True)
                for n in ("margin_l", "margin_r", "margin_t", "margin_b"):
                    set_mm(n, 10.0)
                for n in ("gap_x", "gap_y"):
                    set_mm(n, 12.0)
                for n in ("crop", "fold", "show_marks"):
                    V[n].set(True)

        with_lock(apply)
        refresh()

    def zoom(f):
        state["zoom"] = 1.0 if f is None else max(0.3, min(4.0, state["zoom"] * f))
        refresh()

    def go(d):
        n = len(state["sheets"])
        if not n:
            return
        state["idx"] = 0 if d == "first" else (n - 1 if d == "last" else max(0, min(n - 1, state["idx"] + d)))
        refresh()

    def reset_defaults():
        def apply():
            for n, var in V.items():
                if n in ("src", "dst", "unit"):
                    continue
                if hasattr(D, n):
                    val = getattr(D, n)
                    var.set(val if isinstance(val, bool) else _fmt(val) if isinstance(val, float) else str(val))
            V["sheet_w"].set("")
            V["sheet_h"].set("")
            V["manual_sheet"].set(False)
            V["zero"].set(False)
            V["show_marks"].set(True)

        with_lock(apply)
        refresh()

    def ask_range():
        v = simpledialog.askstring(T("نطاق الصفحات"), T("مثال: 1-8,b,12   (b = صفحة بيضاء)"), initialvalue=V["page_range"].get())
        if v is not None:
            V["page_range"].set(v)

    # ================= النافذة المتقدمة
    adv = {"win": None}

    def open_adv():
        if adv["win"] is not None:
            adv["win"].deiconify()
            return
        win = tk.Toplevel(root)
        win.title(T("خيارات متقدمة — ") + APP_NAME)
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        adv["win"] = win
        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=8, pady=8)

        def tab(title):
            f = ttk.Frame(nb, padding=10)
            f.columnconfigure(1, weight=1)
            nb.add(f, text=title)
            return f

        def lab(f, r, text):
            ttk.Label(f, text=text, anchor=ANC).grid(row=r, column=LC, sticky=ANC, padx=6, pady=4)

        def ent(f, r, text, var, hint="", width=10):
            lab(f, r, text)
            box = ttk.Frame(f)
            box.grid(row=r, column=1, sticky=ANC)
            if hint:
                ttk.Label(box, text=hint, foreground="#666").pack(side="left", padx=4)
            ttk.Entry(box, textvariable=var, width=width, justify="center").pack(side="left")

        def chk(f, r, text, items):
            lab(f, r, text)
            box = ttk.Frame(f)
            box.grid(row=r, column=1, sticky=ANC)
            for t, var in items:
                ttk.Checkbutton(box, text=t, variable=var).pack(side="left", padx=5)

        def rad(f, r, text, var, options):
            lab(f, r, text)
            box = ttk.Frame(f)
            box.grid(row=r, column=1, sticky=ANC)
            for t, val in options:
                ttk.Radiobutton(box, text=t, variable=var, value=val).pack(side="left", padx=5)

        t1 = tab(T("العلامات والزيادة"))
        chk(t1, 0, T("العلامات"), [(T("علامات الطي"), V["fold"]), (T("علامات القص"), V["crop"])])
        chk(t1, 1, T("إضافات"), [(T("معلومات الفرخ"), V["info"]), (T("علامة الملزمة"), V["collation"])])
        chk(t1, 2, T("للأوفست (CMYK)"), [(T("علامات التسجيل"), V["reg_marks"]), (T("شريط الألوان"), V["color_bar"])])
        chk(t1, 3, T("حدود القص"), [(T("استخدام TrimBox من الملف إن وُجد"), V["use_trimbox"])])
        ent(t1, 4, T("الهامش التلقائي حول الفرخ"), V["slug"], T("ملم/وحدة"))
        ent(t1, 5, T("الزيادة (Bleed)"), V["bleed"], T("خارج حدّ القص"))
        chk(t1, 6, T("توليد الزيادة"), [(T("تكبير خفيف عند غياب الزيادة في الملف"), V["auto_bleed"])])
        ent(t1, 7, T("هامش الماسك (Gripper)"), V["gripper"], T("من أسفل الفرخ"))
        rad(t1, 8, T("القلب عند الطباعة"), V["tumble"], [(T("جانبي (Turn)"), False), (T("علوي (Tumble)"), True)])
        chk(t1, 9, T("لوح واحد للوجهين"), [(T("Work & Turn (يُقص نصفين بعد الطباعة)"), V["work_turn"])])

        t2 = tab(T("التجليد والغلاف"))
        ent(t2, 0, T("سماكة الورقة (ملم)"), V["paper_mm"])
        chk(t2, 1, T("تعويض السماكة"), [(T("تفعيل Creep (للأفرخ المتداخلة)"), V["creep"])])
        ent(t2, 2, T("هامش التجليد"), V["gutter"], T("إزاحة المحتوى بعيدًا عن الكعب"))
        ent(t2, 3, T("طحن الكعب (تجليد لاصق)"), V["grind_mm"], T("سماحية عند الكعب"))
        rad(t2, 4, T("الغلاف"), V["cover"], [(T("بدون"), "none"), (T("صفحتان (خارجي)"), "outer"), (T("4 صفحات"), "full")])
        ent(t2, 5, T("سماكة الغلاف (ملم)"), V["cover_mm"])
        ttk.Label(t2, text=T("يُحفظ الغلاف في ملف مستقل (_cover) بعرض كعب محسوب من عدد الصفحات."),
                  foreground="#666", wraplength=460, anchor=ANC, justify=JUS).grid(
            row=6, column=0, columnspan=3, sticky=ANC, pady=6)

        t3 = tab(T("الصفحات"))
        ent(t3, 0, T("نطاق الصفحات"), V["page_range"], T("مثال: 1-8,b,12"), width=24)
        chk(t3, 1, T("الترقيم"), [(T("ترقيم الصفحات (Folio)"), V["folio"])])
        ent(t3, 2, T("حجم رقم الصفحة (نقطة)"), V["folio_size"])
        ent(t3, 3, T("ختم/نص شفاف (لاتيني)"), V["stamp_text"], T("مثال: DRAFT"), width=24)
        chk(t3, 4, T("قياس الصفحة"), [(T("قراءة القياس تلقائيًا عند الفتح"), V["auto_size"])])

        t4 = tab(T("التقدير والإخراج"))
        ent(t4, 0, T("عدد النسخ المطلوبة"), V["copies"])
        ent(t4, 1, T("نسبة الهدر %"), V["waste"])
        ent(t4, 2, T("سعر الفرخ"), V["price"])
        chk(t4, 3, T("الإخراج"), [(T("ملفان منفصلان للأمام والخلف"), V["split_files"])])
        chk(t4, 4, T("بطاقة المهمة"), [(T("إنشاء بطاقة مهمة PDF مع الناتج"), V["job_card"])])
        ttk.Button(win, text=T("إغلاق"), command=win.withdraw).pack(pady=(0, 8))

    # ================= القوالب المحفوظة
    def tpl_all():
        try:
            with open(PRESET_FILE, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def tpl_save():
        name = simpledialog.askstring(T("حفظ قالب"), T("اسم القالب:"))
        if not name or not name.strip():
            return
        data = tpl_all()
        data[name.strip()] = {k: v.get() for k, v in V.items() if k not in ("src", "dst")}
        try:
            with open(PRESET_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except OSError as ex:
            messagebox.showerror(T("خطأ"), str(ex))
            return
        tpl_menu_rebuild()

    def tpl_apply(name):
        saved = tpl_all().get(name)
        if not saved:
            return

        def apply():
            state["unit"] = canon_unit(saved.get("unit", state["unit"]))
            for k, val in saved.items():
                if k in V:
                    V[k].set(val)
            V["unit"].set(state["unit"])
            for lb_ in unit_labels:
                lb_.configure(text=V["unit"].get())

        with_lock(apply)
        refresh()

    def tpl_delete(name):
        data = tpl_all()
        if name in data:
            del data[name]
            with open(PRESET_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            tpl_menu_rebuild()

    # ================= بناء القوائم
    # ================= قراءة القياس وبطاقة المهمة والمجلد المراقَب والمظهر واللغة
    def detect_size(show=False):
        files = srcs()
        if not files:
            refresh()
            return
        try:
            w, h, n_sizes, _ = detect_page_size(files[0], V["use_trimbox"].get())
        except Exception as ex:
            if show:
                messagebox.showerror(T("خطأ"), str(ex))
            refresh()
            return
        name = list(PAGE_PRESETS)[-1]
        for k, size in PAGE_PRESETS.items():
            if size and abs(size[0] - w) < 1 and abs(size[1] - h) < 1:
                name = k
                break

        def apply():
            set_mm("page_w", round(w, 1))
            set_mm("page_h", round(h, 1))
            V["page_preset"].set(name)

        with_lock(apply)
        state["size_note"] = (T("اختلفت مقاسات الصفحات في الملف ({n} مقاسات) — اعتُمد الأكثر شيوعًا").format(n=n_sizes)
                              if n_sizes > 1 else "")
        refresh()

    def make_card_now():
        files = srcs()
        if not files:
            messagebox.showwarning(T("تنبيه"), T("افتح ملف PDF أولًا"))
            return
        try:
            job = collect_job()
            plist = parse_range(job.page_range, page_count(files[0]))
            plan = plan_job(job, plist)
            summ = summarize(job, len(plist))
        except Exception as ex:
            messagebox.showerror(T("خطأ"), str(ex) if isinstance(ex, UserError) else T("تحقق من الإعدادات والملف"))
            return
        base = os.path.splitext(os.path.basename(files[0]))[0]
        p = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                         initialfile=base + "_jobcard.pdf")
        if p:
            make_job_card(job, plan, os.path.basename(files[0]), os.path.basename(V["dst"].get() or files[0]), summ, p)
            messagebox.showinfo(T("تم"), T("حُفظت بطاقة المهمة"))

    watch = {"on": False, "folder": "", "seen": {}}

    def watch_tick():
        if not watch["on"]:
            return
        try:
            job = collect_job()
            job.validate()
            scan_folder_once(job, watch["folder"], watch["seen"], log=lambda m: v_status.set(m))
        except Exception as ex:
            v_status.set(str(ex) if isinstance(ex, UserError) else T("تعذّر التصفيف التلقائي"))
        root.after(2500, watch_tick)

    def toggle_watch():
        if watch["on"]:
            watch["on"] = False
            v_status.set(T("أُوقفت مراقبة المجلد"))
            return
        d = filedialog.askdirectory()
        if not d:
            return
        watch.update(on=True, folder=d, seen={})
        v_status.set(T("تجري مراقبة المجلد: {f} — النواتج في المجلد الفرعي imposed").format(f=d))
        root.after(500, watch_tick)

    state["theme0"], state["bg0"] = ttk.Style().theme_use(), root.cget("bg")

    def apply_theme(dark):
        st = ttk.Style()
        if dark:
            bg, fg, fld = "#25272b", "#e8e8e8", "#33363b"
            st.theme_use("clam")
            st.configure(".", background=bg, foreground=fg, fieldbackground=fld, bordercolor="#555",
                         lightcolor=bg, darkcolor=bg, troughcolor=fld, insertcolor=fg)
            st.configure("TButton", background="#3a3d42", foreground=fg)
            st.map("TButton", background=[("active", "#4a4d52")])
            for w_ in ("TEntry", "TSpinbox", "TCombobox"):
                st.configure(w_, fieldbackground=fld, foreground=fg)
            st.map("TCombobox", fieldbackground=[("readonly", fld)], foreground=[("readonly", fg)])
            st.configure("TNotebook", background=bg)
            st.configure("TNotebook.Tab", background=fld, foreground=fg)
            st.map("TNotebook.Tab", background=[("selected", bg)])
            root.configure(bg=bg)
            lb.configure(bg=fld, fg=fg, selectbackground="#3d6fb0")
        else:
            st.theme_use(state["theme0"])
            root.configure(bg=state["bg0"])
            lb.configure(bg="white", fg="black", selectbackground="#3399ff")

    def on_dark():
        settings["dark"] = bool(V["dark"].get())
        save_settings(settings)
        apply_theme(settings["dark"])

    def set_language(code):
        if code == LANG:
            return
        settings["lang"] = code
        save_settings(settings)
        state["restart"] = {k: v.get() for k, v in V.items()}
        root.destroy()

    m_file = menu(T("ملف"))
    m_file.add_command(label=T("فتح ملف PDF…"), command=pick_src)
    m_file.add_command(label=T("فتح عدة ملفات (دفعة)…"), command=lambda: pick_src(True))
    m_recent = tk.Menu(m_file, tearoff=0)
    m_file.add_cascade(label=T("فتح حديثًا"), menu=m_recent)

    def recent_menu_rebuild():
        m_recent.delete(0, "end")
        rec = [p for p in settings.get("recent", []) if os.path.exists(p)]
        if not rec:
            m_recent.add_command(label=T("(لا توجد ملفات)"), state="disabled")
        for p in rec:
            m_recent.add_command(label=os.path.basename(p), command=lambda p=p: open_files([p]))

    recent_menu_rebuild()
    m_file.add_command(label=T("بطاقة المهمة (PDF)…"), command=make_card_now)
    m_file.add_command(label=T("مجلد مراقبة (تصفيف تلقائي)…"), command=toggle_watch)
    m_file.add_command(label=T("حفظ باسم…"), command=pick_dst)
    m_file.add_separator()
    m_file.add_command(label=T("تنفيذ التصفيف"), command=lambda: run())
    m_file.add_separator()
    m_file.add_command(label=T("خروج"), command=root.destroy)

    m_edit = menu(T("تحرير"))
    m_edit.add_command(label=T("إعادة الإعدادات الافتراضية"), command=reset_defaults)
    m_edit.add_command(label=T("تصفير الهوامش والمسافات"), command=lambda: (V["zero"].set(True), zero_all()))

    m_imp = menu(T("التصفيف"))
    m_imp.add_command(label=T("خيارات متقدمة…"), command=lambda: open_adv())
    m_imp.add_command(label=T("حاسبة الفرخ والكلفة…"), command=lambda: show_estimate())
    m_imp.add_separator()
    m_imp.add_command(label=T("حفظ الإعدادات كقالب…"), command=tpl_save)
    m_tpl = tk.Menu(m_imp, tearoff=0)
    m_imp.add_cascade(label=T("القوالب المحفوظة"), menu=m_tpl)
    m_tpl_del = tk.Menu(m_imp, tearoff=0)
    m_imp.add_cascade(label=T("حذف قالب"), menu=m_tpl_del)

    def tpl_menu_rebuild():
        m_tpl.delete(0, "end")
        m_tpl_del.delete(0, "end")
        names = sorted(tpl_all())
        if not names:
            m_tpl.add_command(label=T("(لا توجد قوالب)"), state="disabled")
        for n in names:
            m_tpl.add_command(label=n, command=lambda n=n: tpl_apply(n))
            m_tpl_del.add_command(label=n, command=lambda n=n: tpl_delete(n))

    tpl_menu_rebuild()

    m_pages = menu(T("صفحات التصفيف"))
    m_pages.add_command(label=T("نطاق الصفحات…"), command=ask_range)
    m_pages.add_command(label=T("قراءة قياس الصفحة من الملف"), command=lambda: detect_size(True))
    m_pages.add_checkbutton(label=T("قراءة القياس تلقائيًا عند الفتح"), variable=V["auto_size"])
    m_cov = tk.Menu(m_pages, tearoff=0)
    m_pages.add_cascade(label=T("فصل الغلاف"), menu=m_cov)
    for text, val in ((T("بدون"), "none"), (T("صفحتان (خارجي)"), "outer"), (T("4 صفحات"), "full")):
        m_cov.add_radiobutton(label=text, variable=V["cover"], value=val)
    m_pages.add_checkbutton(label=T("تدوير الصفحات العريضة تلقائيًا"), variable=V["auto_rotate"])
    m_pages.add_checkbutton(label=T("الحجم الفعلي (بدون ملاءمة)"), variable=V["scale_mode"], onvalue="actual",
                            offvalue="fit")

    m_view = menu(T("عرض"))
    m_view.add_command(label=T("تكبير"), command=lambda: zoom(1.25))
    m_view.add_command(label=T("تصغير"), command=lambda: zoom(0.8))
    m_view.add_command(label=T("ملاءمة النافذة"), command=lambda: zoom(None))
    m_view.add_checkbutton(label=T("إظهار أرقام الصفحات"), variable=V["previews"])
    m_view.add_checkbutton(label=T("صور مصغّرة للصفحات"), variable=V["thumbs"])
    m_view.add_command(label=T("لون المواضع…"), command=pick_color)
    m_view.add_checkbutton(label=T("الوضع الداكن"), variable=V["dark"], command=on_dark)

    m_lang = menu(T("Language / اللغة"))
    m_lang.add_command(label=T("العربية"), command=lambda: set_language("ar"))
    m_lang.add_command(label="English", command=lambda: set_language("en"))

    m_win = menu(T("نافذة"))
    m_win.add_command(label=T("الخيارات المتقدمة"), command=lambda: open_adv())
    m_win.add_command(label=T("إعادة الرسم"), command=lambda: refresh())

    def about():
        w = tk.Toplevel(root)
        w.title(T("عن ") + APP_NAME)
        if logo_img:
            tk.Label(w, image=logo_img).pack(padx=30, pady=(16, 4))
        ttk.Label(w, text=APP_NAME + "\n" + T("تصفيف الملازم وتجهيزها للطباعة"), justify="center").pack(pady=(0, 16))

    m_help = menu(T("مساعدة"))
    m_help.add_command(label=T("الطباعة على الوجهين"), command=lambda: messagebox.showinfo(T("مساعدة"), help_print()))
    m_help.add_command(label=T("عن البرنامج"), command=about)

    # ================= الاستدعاء والرسم
    def sig_value():
        text = V["per_sig"].get().strip()
        return 0 if (text.lower() in ("auto", "0") or text == T("تلقائي")) else int(float(text or 0))

    def collect_job():
        u = UNITS[V["unit"].get()]

        def L(name):
            s = V[name].get().strip().replace(",", ".")
            return float(s) * u if s else 0.0

        def F(name):
            s = V[name].get().strip().replace(",", ".")
            return float(s) if s else 0.0

        manual = V["manual_sheet"].get()
        return Job(
            page_w=L("page_w"), page_h=L("page_h"),
            sheet_w=L("sheet_w") if manual else 0.0, sheet_h=L("sheet_h") if manual else 0.0,
            mode=V["mode"].get(), per_sig=sig_value(),
            rtl=V["rtl"].get(), tumble=V["tumble"].get(), page_range=V["page_range"].get(),
            scale_mode=V["scale_mode"].get(), auto_rotate=V["auto_rotate"].get(),
            crop=V["crop"].get(), fold=V["fold"].get(), collation=V["collation"].get(), info=V["info"].get(),
            slug=L("slug"), auto_margins=V["auto_margins"].get(),
            margin_l=L("margin_l"), margin_r=L("margin_r"), margin_t=L("margin_t"), margin_b=L("margin_b"),
            bleed=L("bleed"), use_trimbox=V["use_trimbox"].get(),
            gripper=L("gripper"), gutter=L("gutter"), creep=V["creep"].get(),
            paper_mm=F("paper_mm"), cover=V["cover"].get(), cover_mm=F("cover_mm"),
            split_files=V["split_files"].get(),
            rep_cols=int(F("rep_cols")), rep_rows=int(F("rep_rows")),
            auto_gaps=V["auto_gaps"].get(), gap_x=L("gap_x"), gap_y=L("gap_y"),
            rep_duplex=V["rep_duplex"].get(), copies=int(F("copies")), waste=F("waste"), price=F("price"),
            reg_marks=V["reg_marks"].get(), color_bar=V["color_bar"].get(), grind_mm=L("grind_mm"),
            auto_bleed=V["auto_bleed"].get(), work_turn=V["work_turn"].get(), folio=V["folio"].get(),
            folio_size=F("folio_size") or 8.0, stamp_text=V["stamp_text"].get(), job_card=V["job_card"].get())

    def page_count(path):
        if path not in state["pages"]:
            state["pages"][path] = len(PdfReader(path).pages)
        return state["pages"][path]

    def sync_state():
        rep = V["mode"].get() == MODE_REPEAT

        def en(ws, on):
            for w in ws:
                w.state(["!disabled"] if on else ["disabled"])

        en(rep_w, rep)
        en(book_w, not rep)
        en(margin_w, not V["auto_margins"].get())
        en(gap_w, rep and not V["auto_gaps"].get())
        en(sheet_w_, V["manual_sheet"].get())

    def current_pages(job):
        """(قائمة الصفحات للمعاينة، العدد الفعلي أو None)."""
        files = srcs()
        if files:
            plist = parse_range(job.page_range, page_count(files[0]))
            return plist, len(plist)
        if job.mode == MODE_REPEAT:
            return ([0, 1] if job.rep_duplex else [0]), None
        extra = 0 if job.cover == "none" else (2 if job.cover == "outer" else 4)
        return list(range(max(job.per_sig, 4) + extra)), None

    def refresh(*_):
        if state["lock"]:
            return
        sync_state()
        cw = cv.winfo_width() if cv.winfo_width() > 100 else 760
        ch = cv.winfo_height() if cv.winfo_height() > 100 else 440
        try:
            job = collect_job()
        except ValueError:
            v_status.set(T("تنبيه: أدخل أرقامًا صحيحة في الخانات"))
            draw_message(cv, T("أدخل أرقامًا صحيحة في الخانات"), cw, ch)
            return
        marks = job.crop or job.fold
        if V["show_marks"].get() != marks:
            with_lock(lambda: V["show_marks"].set(marks))
        try:
            plist, n_total = current_pages(job)
            plan = plan_job(job, plist)
        except Exception as ex:
            msg = str(ex) if isinstance(ex, UserError) else T("تحقق من الإعدادات والملف")
            v_status.set(T("تنبيه: ") + msg)
            state["sheets"] = []
            v_sheetno.set("0 / 0")
            draw_message(cv, msg, cw, ch)
            return
        items = (list(zip(plan["sides"], plan["geos"])) + list(zip(plan["cover_sides"], plan["cover_geos"])))
        state["sheets"] = group_sheets(items)
        n = len(state["sheets"])
        state["idx"] = max(0, min(state["idx"], n - 1))
        v_sheetno.set(f"{state['idx'] + 1} / {n}")
        thumbs = None
        files = srcs()
        if files and V["thumbs"].get():
            if state["thumb_path"] != files[0]:
                state["thumb_path"], state["tcache"] = files[0], {}
                state["thumbs"] = make_thumbnailer(files[0])
            thumbs = state["thumbs"]
        draw_sheets(cv, job, state["sheets"][state["idx"]], cw, ch, state["zoom"], V["previews"].get(),
                    V["cell_color"].get(), thumbs, photo, state["tcache"])
        R, C = plan["sides"][0]["R"], plan["sides"][0]["C"]
        v_grid.set(T("الشبكة: {r} صف × {c} عمود").format(r=R, c=C))
        lines = info_lines(job, n_total)
        if state.get("size_note") and srcs():
            lines.insert(0, state["size_note"])
        if not srcs():
            lines.insert(0, T("معاينة تجريبية — افتح ملف PDF لعرض صفحاتك"))
        elif V["thumbs"].get() and state["thumbs"] is None:
            lines.insert(0, T("لعرض صور الصفحات المصغّرة ثبّت المكتبة:  pip install pypdfium2"))
        v_status.set("   |   ".join(lines))
        state["lines"] = lines

    def show_estimate():
        messagebox.showinfo(T("حاسبة الفرخ والكلفة"), "\n".join(state.get("lines", [])) or T("افتح ملفًا أولًا"))

    for name, var in V.items():
        if name not in ("dst", "unit", "show_marks", "zero"):   # هذان يعالجهما أمرهما مباشرة
            var.trace_add("write", lambda *_: refresh())

    # ================= التنفيذ
    def run():
        files = srcs()
        if not files:
            messagebox.showwarning(T("تنبيه"), T("افتح ملف PDF أولًا"))
            return
        if len(files) == 1 and not V["dst"].get().strip():
            pick_dst()
            if not V["dst"].get().strip():
                return
        try:
            job = collect_job()
            job.validate()
        except ValueError as ex:
            messagebox.showerror(T("خطأ"), str(ex) if isinstance(ex, UserError) else T("أدخل أرقامًا صحيحة"))
            return
        results, errors = [], []
        for n, path in enumerate(files):
            out = V["dst"].get() if len(files) == 1 else os.path.splitext(path)[0] + "_imposed.pdf"

            def prog(i, total, n=n):
                bar["maximum"], bar["value"] = total * len(files), n * total + i
                root.update_idletasks()

            try:
                results.append(impose(job, path, out, prog))
            except Exception as ex:
                errors.append(f"{os.path.basename(path)}: {ex}")
        if errors:
            messagebox.showerror(T("خطأ"), "\n".join(errors))
            if not results:
                return
        r = results[-1]
        extra = "".join(f"\n• {os.path.basename(f)}" for res in results for f in res["files"])
        messagebox.showinfo(
            T("تم"),
            T("تم التصفيف بنجاح ({n} ملف)\nالصفحات: {p} — الملازم: {s} — أوجه الفرخ: {f}").format(
                n=len(results), p=r["pages"], s=r["sigs"], f=r["sides"])
            + (T("\nعرض الكعب: {sp:.2f} ملم").format(sp=r["spine_mm"]) if r["spine_mm"] else "")
            + T("\n\nالملفات:") + extra
            + T("\n\nللطباعة على الوجهين اقلب الورقة ") + (T("حول المحور الأفقي (علوي).") if job.tumble
                                                       else T("حول المحور الرأسي (جانبي) كما تظهر في الملف.")))

    if dnd:
        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", lambda e: open_files([p for p in root.tk.splitlist(e.data)
                                                         if p.lower().endswith(".pdf")]))
    if V["dark"].get():
        apply_theme(True)
    refresh()
    root.mainloop()
    return ("restart", state["restart"]) if state.get("restart") else ("quit", {})


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(cli_main(sys.argv[1:]))
    main()
