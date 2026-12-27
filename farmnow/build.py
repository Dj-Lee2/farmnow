"""정적 사이트 빌드: site/*.html(목록 7쪽 + 항목별 상세), feed.xml, brief.md, data/*.json"""
from __future__ import annotations

import json
import os
import re
import shutil
from collections import Counter
from datetime import datetime, timedelta
from itertools import groupby
from pathlib import Path

from markupsafe import Markup, escape

from . import homeviews, statviews
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .model import NewsItem, NONCOMMERCIAL, title_only
from .util import clean_urls, hangul_only
from .rules import top5, tag_trend, overnight_summary, warning_kinds

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
DATA = ROOT / "data"
WEEKDAY = "월화수목금토일"
NAV = [("index.html", "홈"), ("news.html", "소식"), ("market.html", "시세"), ("stocks.html", "국제 시세"),
       ("stats.html", "통계"), ("about.html", "정보")]
CATEGORIES = [("all", "전체"), ("weather", "특보"), ("price", "가격"), ("legislation", "정책·법령"),
              ("subsidy_notice", "공고"), ("org_release", "보도·설명"), ("pest", "병해충"), ("tech_research", "기술")]
TAB_OF = {"stats": "org_release"}          # 탭이 따로 없는 카테고리가 속할 탭
RELEASE_CATS = ("org_release", "stats", "legislation", "subsidy_notice", "tech_research")
LICENSE_LABEL = {"kogl1": "공공누리 1유형", "kogl2": "공공누리 2유형 · 상업 이용 금지", "kogl3": "공공누리 3유형",
                 "kogl4": "공공누리 4유형 · 상업 이용 금지", "cc_by": "CC BY 4.0(출처 표시)", "cite": "출처 표시", "no_limit": "제한 없음", "quote": "시세 인용", "unknown": "확인 중"}
TICKER_DEFAULT = {"day": None, "fixed": [], "surges": [], "surge_count": 0, "threshold": 10, "top10": [],
                  "top10_retail": [], "top10_whole": [], "rows_count": 0, "default_idx": 0, "all": []}


def f_spark(vals, w: int = 84, h: int = 26) -> str:
    """종가 목록 → SVG polyline 좌표."""
    v = [x for x in (vals or []) if x is not None]
    if len(v) < 2:
        return ""
    lo, hi = min(v), max(v)
    span = (hi - lo) or 1
    return " ".join(f"{i * (w - 2) / (len(v) - 1) + 1:.1f},{h - 2 - (x - lo) / span * (h - 4):.1f}" for i, x in enumerate(v))


def f_sparkc(vals) -> str:
    """10일 흐름 색: 처음보다 오르면 빨강, 내리면 파랑."""
    v = [x for x in (vals or []) if x is not None]
    d = (v[-1] - v[0]) if len(v) > 1 else 0
    return "#d23a32" if d > 0 else "#2458d6" if d < 0 else "#8a90a0"


def f_num(v) -> str:
    return "–" if v is None else f"{v:,.0f}"


def f_px(r) -> str:
    """원화는 정수, 달러는 소수 둘째 자리."""
    v = r.get("price")
    if v is None:
        return "–"
    return f"{v:,.0f}" if r.get("cur") in ("KRW", "JPY") else f"{v:,.2f}"


def f_chg(r) -> str:
    v = r.get("chg") or 0
    arrow = "▲" if v > 0 else "▼" if v < 0 else ""
    return arrow + (f"{abs(v):,.0f}" if r.get("cur") in ("KRW", "JPY") else f"{abs(v):,.2f}")


def f_eok(v) -> str:
    """원 → 억 원 단위(1조 이상은 조)."""
    if not v:
        return "–"
    eok = v / 1e8
    return f"{eok / 1e4:,.1f}조" if eok >= 1e4 else f"{eok:,.0f}억"


def f_pct(v) -> str:
    if v is None:
        return "–"
    v = round(float(v), 1) + 0.0
    return f"{v:+.1f}%" if v else "0.0%"


def f_won(v) -> str:
    return f"{v:,.0f}" if v is not None else "–"


def f_prd(p) -> str:
    """KOSIS 기간 표기: '2025' → '2025년', '202602'(분기) → '26년 2분기', '2026.07'(월) → '26년 7월'."""
    p = str(p or "")
    if len(p) == 7 and p[4] == ".":
        return f"{p[2:4]}년 {int(p[5:])}월"
    return f"{p[2:4]}년 {int(p[4:])}분기" if len(p) == 6 else f"{p}년"


def f_ratio(a, b, mult: float = 100.0) -> dict | None:
    """두 KOSIS 계열에서 같은 기간끼리 a ÷ b × mult. 막대 카드(hcard)에 바로 넣을 수 있는 계열 모양으로 돌려준다."""
    if not a or not b:
        return None
    bv = dict(zip(b["years"], b["vals"]))
    pairs = [(y, v / bv[y] * mult) for y, v in zip(a["years"], a["vals"]) if bv.get(y)]
    if not pairs:
        return None
    return {**a, "years": [y for y, _ in pairs], "vals": [v for _, v in pairs], "unit": "%"}


def f_big(v) -> str:
    """큰 수를 억·만 단위로: 201,271,652 → '2.01억', 3,153,897 → '315.4만'."""
    if v is None:
        return "–"
    if abs(v) >= 1e8:
        return f"{v / 1e8:,.2f}억"
    if abs(v) < 10 and v != int(v):
        return f"{v:,.1f}"  # 평균 건수 등 10 미만 소수는 반올림하면 1.31→1, 2.7→3으로 틀어짐
    return f"{v / 1e4:,.1f}만" if abs(v) >= 1e5 else f"{v:,.0f}"


def f_man(v) -> str:
    """큰 통계값은 만 단위: 974,000 → '97.4만'."""
    if v is None:
        return "–"
    return f"{v / 1e4:,.1f}만" if abs(v) >= 1e5 else f"{v:,.0f}"


def f_time(it: NewsItem) -> str:
    return it.event_time.strftime("%m.%d %H:%M") if it.time_precision == "minute" else it.event_time.strftime("%m.%d")


def f_dt(iso: str | None) -> str:
    return datetime.fromisoformat(iso).strftime("%m.%d %H:%M") if iso else "–"


def f_hp(url) -> str:
    """http(s) 주소에서 스킴을 뗀 host+path. 다른 스킴이면 빈 문자열(템플릿은 앞에 https:// 를 고정으로 붙인다)."""
    m = re.match(r"https?://(.+)$", str(url or "").strip(), re.I)
    return m.group(1) if m else ""


def cat_tab(it: NewsItem) -> str:
    return TAB_OF.get(it.category, it.category)


def make_env() -> Environment:
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html", "xml"]))
    env.filters.update(big=f_big, prd=f_prd, mini=f_mini, line=f_line, lite=f_lite, sparkc=f_sparkc, px=f_px, chg=f_chg, spark=f_spark, num=f_num, eok=f_eok, pct=f_pct, won=f_won, man=f_man, ftime=f_time, fdt=f_dt, tab=cat_tab, hp=f_hp, ratio=f_ratio)
    env.policies["json.dumps_kwargs"] = {"ensure_ascii": False, "separators": (",", ":")}
    return env


def _current(docs: list[NewsItem], now: datetime) -> NewsItem | None:
    """적용 기간이 오늘을 포함하는 호, 없으면 가장 최근 호."""
    for it in docs:
        start = it.extra.get("start")
        if start and it.expires_at and datetime.fromisoformat(start) <= now <= it.expires_at:
            return it
    return docs[0] if docs else None


def _related(it: NewsItem, items: list[NewsItem], n: int = 5) -> list[NewsItem]:
    tags = set(it.tags_items) | set(it.tags_events) | set(it.tags_regions)
    same_tag = [o for o in items if o.id != it.id and tags & (set(o.tags_items) | set(o.tags_events) | set(o.tags_regions))]
    same_src = [o for o in items if o.id != it.id and o.source_id == it.source_id and o not in same_tag]
    return (same_tag + same_src)[:n]


def f_mini(vals, uid: str, col: str, labels=None, unit: str = "", w: int = 240, h: int = 64) -> str:
    """KPI 카드용 작은 빗금 막대(마지막 막대만 진하게). 가격 비교 차트와 같은 모양."""
    pairs = [(x, (labels or [None] * len(vals))[i]) for i, x in enumerate(vals or []) if x]
    v = [x for x, _ in pairs]
    if len(v) < 2:
        return ""
    lo, hi = min(v), max(v)
    neg = lo < 0                    # 음수가 있으면 0 기준선 위아래로 그린다(예: 한우 순수익 적자)
    if neg:
        span = (max(hi, 0) - lo) or abs(lo)
        lo, hi = lo - span * 0.05, max(hi, 0) + span * 0.05
    else:
        span = (hi - lo) or hi * 0.05
        lo, hi = max(0, lo - span * 1.2), hi + span * 0.1
    zy = h - (0 - lo) / (hi - lo) * h if neg else h
    n, gap = len(v), 6
    bw = (w - gap * (n - 1)) / n
    out = [f'<svg class="msv" viewBox="0 0 {w} {h}" preserveAspectRatio="none" aria-hidden="true"><defs>'
           f'<pattern id="mh{uid}" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
           f'<rect width="5" height="5" fill="{col}" fill-opacity=".07"/><line x1="0" y1="0" x2="0" y2="5" stroke="{col}" stroke-opacity=".25" stroke-width="1.2"/></pattern>'
           f'<linearGradient id="mg{uid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{col}"/><stop offset="1" stop-color="{col}" stop-opacity=".2"/></linearGradient></defs>']
    for i, x in enumerate(v):
        if neg:
            y1 = h - (x - lo) / (hi - lo) * h
            top, bh = min(y1, zy), max(2, abs(zy - y1))
        else:
            bh = max(3, (x - lo) / (hi - lo) * h)
            top = h - bh
        fill = f"url(#mg{uid})" if i == n - 1 else f"url(#mh{uid})"
        lab = pairs[i][1]
        num = f"{x:,.0f}" if abs(x) >= 1000 else f"{x:,.2f}"
        tip = f"{lab} · {num}{unit}" if lab else f"{num}{unit}"
        out.append(f'<rect class="b" data-t="{tip}" x="{i * (bw + gap):.1f}" y="{top:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="3" fill="{fill}"/>')
    if neg:
        out.append(f'<line x1="0" x2="{w}" y1="{zy:.1f}" y2="{zy:.1f}" stroke="#999" stroke-width="1" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>')
    return Markup("".join(out) + "</svg>")


def f_line(vals, uid: str, col: str, labels=None, unit: str = "", w: int = 240, h: int = 64) -> str:
    """통계 카드용 추이선(스파크라인): 옅은 면 + 선 + 마지막 점. 칸마다 보이지 않는 막대(rect.b)를 깔아 값 말풍선을 띄운다."""
    pairs = [(x, (labels or [None] * len(vals))[i]) for i, x in enumerate(vals or []) if x is not None]
    v = [x for x, _ in pairs]
    if len(v) < 2:
        return ""
    lo, hi = min(v), max(v)
    span = (hi - lo) or (abs(hi) * 0.1) or 1
    lo, hi = lo - span * 0.12, hi + span * 0.12
    n = len(v)
    X = lambda i: 4 + i * (w - 8) / (n - 1)
    Y = lambda x: 4 + (hi - x) * (h - 8) / (hi - lo)
    pts = " ".join(f"{X(i):.1f},{Y(x):.1f}" for i, x in enumerate(v))
    out = [f'<svg class="msv sline" viewBox="0 0 {w} {h}" preserveAspectRatio="none" aria-hidden="true">']
    if lo < 0 < hi:                 # 0을 지나면 기준선(예: 한우 순수익 적자)
        out.append(f'<line x1="0" x2="{w}" y1="{Y(0):.1f}" y2="{Y(0):.1f}" stroke="#999" stroke-width="1" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>')
    out.append(f'<polygon points="{X(0):.1f},{h} {pts} {X(n - 1):.1f},{h}" fill="{col}" fill-opacity=".09"/>'
               f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>'
               f'<line x1="{X(n - 1):.1f}" y1="{Y(v[-1]):.1f}" x2="{X(n - 1):.1f}" y2="{Y(v[-1]):.1f}" stroke="{col}" stroke-width="7" stroke-linecap="round" vector-effect="non-scaling-stroke"/>')
    # 값 말풍선 글은 점마다 rect를 까는 대신 svg 속성 하나에 '|'로 묶는다(통계 묶음 쪽 하나에 카드 1,700장 — 쪽 무게의 큰 몫이었다)
    tips = []
    for i, x in enumerate(v):
        lab = pairs[i][1]
        num = f"{x:,.0f}" if abs(x) >= 1000 else f"{x:,.2f}"
        tips.append((f"{lab} · {num}{unit}" if lab else f"{num}{unit}").replace("|", "/"))
    out[0] = out[0][:-1] + f' data-tips="{escape("|".join(tips))}">'
    out.append(f'<line class="hl" x1="0" x2="0" y1="0" y2="{h}" stroke="#14171a" stroke-opacity="0" stroke-width="1" vector-effect="non-scaling-stroke"/>')
    return Markup("".join(out) + "</svg>")


def f_lite(rows) -> list:
    """홈처럼 평년 범위를 쓰지 않는 쪽에 넣을 시세 행(season 뺌)."""
    return [{k: v for k, v in r.items() if k != "season"} for r in rows or []]


CUR_UNIT = {"KRW": "원", "USD": "달러", "JPY": "엔"}


def _numtxt(v):
    """'1,189억' '9.17배' '2.12%' 같은 표시값에서 숫자만."""
    m = re.search(r"-?[\d,]+(?:\.\d+)?", str(v or ""))
    return float(m.group(0).replace(",", "")) if m else None


def enrich_market(stocks: dict, now: datetime) -> dict:
    """목록 시세에 상세 캐시(data/market/*.json)를 붙이고, 상세 페이지용 파생값을 계산한다.
    월평균 자료(세계은행)는 5년 기록을 그리고, 범위·등락은 달 단위(12개월 범위, 전월·3개월·1년 전 대비)로."""
    from .collectors.open_market import safe
    det_dir = DATA / "market"
    for sec, rows in (stocks.get("sections") or {}).items():
        for r in rows:
            r["sec"] = sec
            r["slug"] = "s-" + safe(r["code"]) + ".html"
            p = det_dir / f"{safe(r['code'])}.json"
            d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            if d.get("src") != "wb":           # 예전 출처로 만든 캐시는 쓰지 않는다
                d = {}
            monthly = bool(r.get("monthly") or d.get("monthly"))
            cut = (now - timedelta(days=(5 * 366 + 31) if monthly else 366)).date().isoformat()
            hist = [h for h in d.get("hist") or [] if h["d"] >= cut and h.get("c")]
            rng = hist[-12:] if monthly else hist
            closes = [h["c"] for h in rng]
            hi, lo = (max(closes), min(closes)) if closes else (None, None)
            def ago(days):
                c = (now - timedelta(days=days)).date().isoformat()
                old = [h for h in hist if h["d"] <= c]
                return round((r["price"] - old[-1]["c"]) / old[-1]["c"] * 100, 2) if old and old[-1]["c"] else None
            r.update(info={}, hist=hist, hi52=hi, lo52=lo, monthly=monthly,
                     pos52=(round((r["price"] - lo) / (hi - lo) * 100) if hi and lo and hi > lo else None),
                     cap=None, per=None, vol_txt=None,
                     r1m=r["r1m"] if "r1m" in r else ago(30), r3m=r["r3m"] if "r3m" in r else ago(91),
                     r1y=r["r1y"] if "r1y" in r else ago(365),
                     market=d.get("market"), month=None, url=d.get("url"), src_name=d.get("src_name"), trend=[],
                     news=[], summary=None, target=None,
                     unit=r.get("unit") or d.get("unit") or CUR_UNIT.get(r.get("cur"), ""))
    return stocks


PSTAT_CATS = ["식량작물", "채소류", "특용작물", "과일류", "축산물"]


def price_stats(tickers: dict) -> dict:
    """KAMIS 소매가 조사값으로 1년 전·1개월 전 대비 통계(부류별 품목 평균, 오른·내린 품목 수, 많이 움직인 품목)."""
    rows = [r for r in tickers.get("all") or [] if r.get("cls") == "소매" and r.get("year_ago")]
    if not rows:
        return {}
    for r in rows:
        r["yoy"] = round((r["price"] - r["year_ago"]) / r["year_ago"] * 100, 1) + 0.0
    cats = []
    for c in PSTAT_CATS + sorted({r["category"] for r in rows} - set(PSTAT_CATS)):
        g = [r["yoy"] for r in rows if r["category"] == c]
        if g:
            cats.append({"name": c, "n": len(g), "pct": round(sum(g) / len(g), 1) + 0.0})
    best: dict[str, dict] = {}                 # 같은 품목은 변동이 가장 큰 규격 1건
    for r in rows:
        if r["base"] not in best or abs(r["yoy"]) > abs(best[r["base"]]["yoy"]):
            best[r["base"]] = r
    one = sorted(best.values(), key=lambda r: -r["yoy"])
    return {"day": tickers.get("day"), "n": len(rows), "cats": cats,
            "up": sum(r["yoy"] > 0 for r in rows), "down": sum(r["yoy"] < 0 for r in rows),
            "risers": [r for r in one if r["yoy"] > 0][:5], "fallers": [r for r in reversed(one) if r["yoy"] < 0][:5]}


# 통계 홈 묶음 카드: 아이콘·대표 지표·색
SG_META = {"g-farm": ("🏡", "farm_income", "#e8f3ec"), "g-people": ("👩‍🌾", "farm_pop", "#fdf0e3"), "g-value": ("💰", "pv_total", "#fff6d9"),
           "g-eco": ("🌱", "eco_area", "#e6f4e1"), "g-climate": ("🌡️", "ghg_agri", "#e6eefb"), "g-price": ("📈", "sell_idx", "#fbe9ea"),
           "g-land": ("🌾", "area", "#f3efe0"), "g-live": ("🐄", "hanwoo", "#eef0f3")}
SG_GROUPS = [("g-farm", "농가 살림"), ("g-people", "농업인·일손"), ("g-value", "생산액·소득"), ("g-eco", "친환경·비료·농약"),
             ("g-climate", "기후·토양·온실가스"), ("g-price", "농산물 가격"), ("g-land", "농지·작물·소비"), ("g-live", "축산")]
_TAG = re.compile(r"<[^>]+>")


def _plain(h: str) -> str:
    return re.sub(r"\s+", " ", _TAG.sub(" ", h)).strip()


SG_KEEP = 4   # 큰 소제목에서 묶음 쪽에 남기는 대표 카드 수
SG_DIR_MIN = 12   # 소제목이 이만큼 이상이면 묶음 쪽을 소제목 목록으로


_SG_CLUSTERS = (("세계와 비교", r"^세계|세계 속|주요국|OECD|FAO|북한|북녘"), ("숲·임업", r"숲|산림|임가|임산|임업|목재|버섯|임야|휴양림"))


def _sg_cluster(name: str):
    """안내판에서 따로 묶을 소제목 갈래(없으면 None = 우리 농업)."""
    return next((k for k, p in _SG_CLUSTERS if re.search(p, name)), None)


def _sg_segments(html: str) -> list:
    """묶음 쪽의 소제목 덩어리: (소제목 id, 시작, 끝, 카드 id들). 모양이 예상과 다르면 빈 목록(나누지 않음)."""
    hs = list(re.finditer(r'<h2 class="sg-sub" id="([^"]+)"', html))
    out = []
    for k, h in enumerate(hs):
        stop = hs[k + 1].start() if k + 1 < len(hs) else len(html)
        cs = list(re.finditer(r'<section id="(c-[^"]+)".*?</section>', html[h.start():stop], re.S))
        if not cs:
            return []
        end = html.index("</div>", h.start() + cs[-1].end()) + len("</div>")
        rest = re.sub(r'<section id="c-[^"]+".*?</section>', "", html[h.start():end], flags=re.S)
        if not re.fullmatch(r'<h2 class="sg-sub"[^>]*>.*?</h2>(?:\s*<div class="sg-g"[^>]*>\s*</div>)+', rest, re.S):
            return []
        if k + 1 < len(hs) and not re.fullmatch(r"(?:\s*</div>)*\s*", html[end:stop]):   # 사이에 다른 내용이 있으면 나누지 않음
            return []
        out.append((h.group(1), h.start(), end, [c.group(1) for c in cs]))
    return out


def stats_pages(env, ctx: dict) -> dict:
    """통계 묶음마다 한 쪽(stats-g-*.html)을 만들고, 왼쪽 목차와 통계 찾기 색인을 붙인다."""
    tpl = env.get_template("stats.html")
    cards, heads = [], []          # 색인: 소제목 [묶음, 소제목, 쪽] · 카드 [제목, 소제목 번호, id]
    for gid, title in SG_GROUPS:
        page = f"stats-{gid}.html"
        html = clean_urls(hangul_only(tpl.render(page="stats.html", only=gid, sg_title=title, **ctx)))
        subs, n = [], [0, 0]

        def sub(m):
            n[0] += 1
            sid = f"{gid[2:]}-{n[0]}"
            subs.append((sid, _plain(re.sub(r"<small>.*?</small>", "", m.group(2)))))
            return f'<h2 class="sg-sub" id="{sid}"{m.group(1)}>{m.group(2)}</h2>'

        def card(m):
            n[1] += 1
            return f'<section id="c-{gid[2:]}-{n[1]}" ' + m.group(0)[len("<section "):]

        def walk(m):  # 소제목과 카드에 문서 순서대로 id를 붙인다
            return sub(re.match(r'<h2 class="sg-sub"([^>]*)>(.*?)</h2>', m.group(0), re.S)) if m.group(0).startswith("<h2") else card(m)
        html = re.sub(r'<h2 class="sg-sub"[^>]*>.*?</h2>|<section class="kp4 sg-c[^"]*"', walk, html, flags=re.S)
        label = dict(subs)
        # 카드가 많은 소제목은 대표 SG_KEEP장만 묶음 쪽에 두고, 전체는 소제목 쪽(stats-g-land-3)으로 나눈다
        segs = _sg_segments(html)
        dir_mode = len(segs) >= SG_DIR_MIN   # 소제목이 많으면 묶음 쪽은 소제목 목록(안내판)만, 카드는 소제목 쪽에
        split = {sid: f"{page[:-5]}-{sid.rsplit('-', 1)[1]}" for sid, a, b, cs in segs if dir_mode or len(cs) > SG_KEEP + 1}
        heads.append([title, title, page[:-5]])
        for m in re.finditer(r'<h2 class="sg-sub" id="([^"]+)"|<section id="(c-[^"]+)"[^>]*>\s*(?:<a class="sg-go"[^>]*></a>)?<div class="t">(.*?)<a ', html, re.S):
            if m.group(1):
                heads.append([title, label.get(m.group(1), title), split.get(m.group(1), page[:-5])])
            else:
                cards.append([_plain(m.group(3)), len(heads) - 1, m.group(2)])
        def side(cur=None):  # cur: 소제목 쪽이면 그 소제목 id — 다른 소제목은 묶음 쪽으로
            def ref(i):
                if i == cur:
                    return "#" + i
                if dir_mode:
                    return "./" + split[i]
                return "#" + i if cur is None else f"./{page[:-5]}#{i}"
            s = '<nav class="sgp-nav" aria-label="통계 묶음">' + "".join(
                f'<a href="./stats-{g}" class="sgp-g{" on" if g == gid else ""}"{" aria-current=page" if g == gid and cur is None else ""}>{t}</a>'
                + ('<div class="sgp-sub">' + "".join(f'<a href="{ref(i)}"{" class=on aria-current=page" if i == cur else ""}>{l}</a>' for i, l in subs) + "</div>" if g == gid else "")
                for g, t in SG_GROUPS) + "</nav>"
            s += ('<label class="sgp-jump"><span>바로 가기</span><select id="sgpJump"><option value="">소제목 고르기</option>'
                  + "".join(f'<option value="{ref(i)}"{" selected" if i == cur else ""}>{l}</option>' for i, l in subs) + "</select></label>")
            if cur is None and split:   # 옛 공유 주소(#c-land-17)가 소제목 쪽으로 가도록 카드 번호 범위
                rng = [[split[sid], int(cs[0].rsplit("-", 1)[1]), int(cs[-1].rsplit("-", 1)[1])] for sid, a, b, cs in segs if sid in split]
                s += f'<div hidden id="sgSplit" data-r="{escape(json.dumps(rng))}"></div>'
            return s
        whole = html
        if dir_mode:
            seen = Counter(label[sid] for sid, *_ in segs)
            nth: Counter = Counter()
            groups: dict = {}
            for sid, a, b, cs in segs:
                names = [_plain(t) for t in re.findall(r'<div class="t">(.*?)<a ', whole[a:b], re.S)]
                nm = label[sid]
                if seen[nm] > 1:                    # 이름이 같은 소제목은 (1/2)처럼 구분
                    nth[nm] += 1
                    nm = f"{nm} ({nth[nm]}/{seen[nm]})"
                tile = (f'<a class="sg-dt" id="{sid}" href="./{split[sid]}" data-k="{escape(" ".join(names))}"><b>{escape(nm)}</b>'
                        f'<small>카드 {len(cs)}장 · {escape(", ".join(names[:3]))}{" 외" if len(names) > 3 else ""}</small></a>')
                groups.setdefault(_sg_cluster(label[sid]), []).append(tile)
            main = [t for k, v in groups.items() if k is None or len(v) < 3 for t in v]
            rest = [(k, v) for k, v in groups.items() if k is not None and len(v) >= 3]
            body = '<div class="sg-dir">' + "".join(main) + "</div>"
            if rest:   # 세계 비교·숲·임업처럼 결이 다른 소제목은 따로 묶는다
                body = (f'<h2 class="sg-dh">우리 농업 <small>{len(main)}</small></h2>' + body
                        + "".join(f'<h2 class="sg-dh">{k} <small>{len(v)}</small></h2><div class="sg-dir">' + "".join(v) + "</div>" for k, v in rest))
            html = (whole[:segs[0][1]] + '<p class="sg-dir-h">소제목을 고르면 그 카드를 모두 볼 수 있습니다. 지표 이름을 알면 <a href="./stats">통계 찾기</a>가 빠릅니다.</p>'
                    '<label class="sg-df"><span>소제목 거르기</span><input id="sgDf" type="search" autocomplete="off" placeholder="예: 쌀, 사과, 소득"></label>'
                    '<p class="sg-dfn" id="sgDfN" aria-live="polite" hidden></p>' + body + whole[segs[-1][2]:])
        for sid, a, b, cs in reversed(segs if not dir_mode else []):   # 묶음 쪽: 큰 소제목은 앞 카드만 + 전체 보기
            if sid in split:
                seg = whole[a:b]
                cut = seg.index(f'<section id="{cs[SG_KEEP]}"')
                more = (f'<a class="sg-allsub" href="./{split[sid]}">{escape(label[sid])} 카드 {len(cs)}장 모두 보기 '
                        '<span aria-hidden="true">→</span></a></div>')
                html = html[:a] + seg[:cut] + more + html[b:]
        (SITE / page).write_text(html.replace("<!--SG-SIDE-->", side(), 1), encoding="utf-8")
        for sid, a, b, cs in segs:              # 소제목 쪽: 그 소제목 카드 전부
            if sid not in split:
                continue
            nm = escape(label[sid])
            one = (whole[:segs[0][1]] + f'<p class="sg-back"><a href="./{page[:-5]}">← {escape(title)} 한눈에 보기</a></p>'
                   + whole[a:b] + whole[segs[-1][2]:])
            one = one.replace(f'<div class="sgp-crumb"><a href="./stats">통계</a> › {escape(title)}</div>',
                              f'<div class="sgp-crumb"><a href="./stats">통계</a> › <a href="./{page[:-5]}">{escape(title)}</a> › {nm}</div>', 1)
            one = one.replace(f"<title>{escape(title)} — ", f"<title>{nm} · {escape(title)} — ", 1)
            one = one.replace(f"<h1>{escape(title)}</h1>", f"<h1>{nm} <small class=\"sg-of\">{escape(title)}</small></h1>", 1)
            (SITE / f"{split[sid]}.html").write_text(one.replace("<!--SG-SIDE-->", side(sid), 1), encoding="utf-8")
    # 통계 홈을 묶음별 카드 수·소제목을 넣어 다시 그린다(묶음 카드 시안)
    if ctx.get("stats_layout"):
        info = {}
        for h in heads:
            g = "g-" + re.sub(r"-\d+$", "", h[2].split("stats-g-")[1]) if "stats-g-" in h[2] else None
            if g:
                info.setdefault(g, {"subs": [], "n": 0})
                if h[1] != h[0]:
                    info[g]["subs"].append(h[1])
        for c in cards:
            g = "g-" + re.sub(r"-\d+$", "", heads[c[1]][2].split("stats-g-")[1])
            info[g]["n"] += 1
        meta = [(g, t, SG_META[g][0], ctx["kstat"].get(SG_META[g][1]), SG_META[g][2], info.get(g, {"subs": [], "n": 0})) for g, t in SG_GROUPS]
        (SITE / "stats.html").write_text(clean_urls(hangul_only(tpl.render(page="stats.html", sg_cards=meta, **ctx))), encoding="utf-8")
    # 지표 상세(한 쪽이 ?k=로 자료를 읽음)
    series_export(ctx["kstat"])
    (SITE / "stats-x.html").write_text(clean_urls(hangul_only(env.get_template("stats_x.html").render(page="stats.html", **ctx))), encoding="utf-8")
    # 농관원 연간 품목 통계는 KOSIS 인증 농지 면적과 별도로 제공한다.
    eco = json.loads((ROOT / "config" / "eco.json").read_text(encoding="utf-8"))
    crops = eco["crops"]
    (SITE / "stats-eco.html").write_text(clean_urls(hangul_only(
        env.get_template("stats_eco.html").render(page="stats.html", eco=eco, **ctx)
    )), encoding="utf-8")
    # 통계 찾기의 결과에도 품목을 지정해 연결한다.
    for name in crops:
        cards.append([f"친환경 {name} 재배계획면적", len(heads), "eco"])
        heads.append(["농관원", "유기·무농약 품목별 재배면적", f"stats-eco?crop={name}"])
    # 품목별·지역별 쪽
    titem = env.get_template("stats_item.html")
    rows = [r for r in (ctx.get("tickers") or {}).get("all") or [] if r.get("cls") == "소매"]
    for it in statviews.ITEMS:
        v = statviews.item_view(ctx["kstat"], it)
        price = next((r for r in rows if r["name"].startswith(it[4])), None)
        eco_name = "파" if it[0] == "greenonion" else it[1]
        item_page = titem.render(page="stats.html", v=v, price=price,
                                 eco_crop=eco_name if eco_name in crops else None, **ctx)
        (SITE / f"stats-i-{it[0]}.html").write_text(clean_urls(hangul_only(item_page)), encoding="utf-8")
    (SITE / "stats-region.html").write_text(
        clean_urls(hangul_only(env.get_template("stats_region.html").render(page="stats.html", sv_region=statviews.region_view(ctx["kstat"]), **ctx))),
        encoding="utf-8")
    (SITE / "stats-index.json").write_text(json.dumps({"heads": heads, "cards": cards}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {"pages": len(SG_GROUPS), "cards": len(cards)}


FAM_RE = re.compile(r"^(.+)_(gg|gw|cb|cn|jb|jn|gb|gn|jj)$")
TODAY_KEYS = ["farm_income", "agri_income", "farms", "farm_pop", "fp_65", "debt", "area", "rice", "rice_cons", "hanwoo", "returnee",
              "me_total", "me_feed", "agri_ratio", "nonagri_income", "transfer_income", "fz_kr_n", "ci_garlic_inc", "rice_inc", "dairy_net", "hw_net"]


def series_export(kstat: dict) -> None:
    """지표 상세 쪽이 읽는 계열별 작은 JSON(site/stats-data/<key>.json): 값·출처·같은 통계표의 관련 지표·도별 값."""
    final = SITE / "stats-data"
    out = SITE / "stats-data.new"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    by_tbl: dict[str, list] = {}
    fams: dict[str, dict] = {}
    for k, s in kstat.items():
        by_tbl.setdefault(s.get("tbl") or "", []).append(k)
        m = FAM_RE.match(k)
        if m:
            fams.setdefault(m.group(1), {})[m.group(2)] = k
    for k, s in kstat.items():
        rel = [[r, kstat[r]["title"]] for r in sorted(by_tbl.get(s.get("tbl") or "", []), key=lambda r: kstat[r]["title"]) if r != k][:14]
        d = {"k": k, "t": s.get("title"), "u": s.get("unit"), "y": s.get("years"), "v": s.get("vals"), "sv": s.get("survey"),
             "tb": s.get("tbl"), "tn": s.get("tbl_nm"), "org": s.get("org") or ("114" if str(s.get("tbl", "")).startswith("DT_114") else "101"), "se": s.get("se"), "rel": rel}
        m = FAM_RE.match(k)
        if m and len(fams.get(m.group(1), {})) >= 8:
            reg = {}
            for c, rk in fams[m.group(1)].items():
                r = kstat[rk]
                if r.get("vals"):
                    reg[c] = [rk, r["vals"][-1], r["years"][-1]]
            d["reg"] = reg
        (out / f"{k}.json").write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    old = SITE / "stats-data.old"
    shutil.rmtree(old, ignore_errors=True)
    if final.exists():
        final.rename(old)
    out.rename(final)
    shutil.rmtree(old, ignore_errors=True)


def stats_today(kstat: dict) -> dict | None:
    """'오늘의 그래프': 핵심 지표 중 최근 1년 변화가 가장 큰 것 하나와 해설 세 문장."""
    best = None
    for k in TODAY_KEYS:
        s = kstat.get(k)
        if not s or s.get("se") != "Y" or len(s.get("vals") or []) < 5 or min(s["vals"][0], s["vals"][-2], s["vals"][-1]) <= 0:
            continue    # 순수익처럼 0 아래로 내려가는 값은 증감률이 뜻이 없다(-99만 원이 '+38% 늘었다', '-201% 낮다')
        p = (s["vals"][-1] - s["vals"][-2]) / abs(s["vals"][-2]) * 100
        if best is None or abs(p) > abs(best[1]):
            best = (k, p)
    if not best:
        return None
    k, p = best
    s = kstat[k]
    v = s["vals"]
    hi, lo = max(v), min(v)
    rank = "최근 %d년 중 가장 높은 값" % len(v) if v[-1] == hi else "최근 %d년 중 가장 낮은 값" % len(v) if v[-1] == lo else ""
    long_p = (v[-1] - v[0]) / abs(v[0]) * 100 if v[0] else None
    return {"key": k, "s": s, "p": p, "rank": rank, "long": long_p}


def write_seo_files(site: Path, base_url: str) -> int:
    """검색엔진용 robots.txt·sitemap.xml. 사이트에 있는 쪽 중 검색 제외(noindex·옛 주소 넘김)와 404를 뺀 것만.
    주소는 Caddy와 같은 .html 없는 모양(index → /). 돌려주는 값은 사이트맵 주소 수."""
    if not base_url:
        return 0
    urls = []
    for p in sorted(site.glob("*.html")):
        if p.name == "404.html":
            continue
        head = p.read_text(encoding="utf-8", errors="replace")[:6000]
        if re.search(r'<meta name="robots" content="[^"]*noindex', head) or 'http-equiv="refresh"' in head:
            continue
        urls.append(base_url + "/" + ("" if p.stem == "index" else p.stem))
    urls.sort(key=lambda u: (u.count("-"), u))   # 메뉴 쪽 먼저
    body = "".join(f"<url><loc>{escape(u)}</loc></url>" for u in urls)
    (site / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + body + "</urlset>\n", encoding="utf-8")
    (site / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {base_url}/sitemap.xml\n", encoding="utf-8")
    return len(urls)


def build_site(cfg: dict, records: list[dict], status: dict, now: datetime, warn: dict | None = None) -> None:
    known_ids = {s["id"] for s in cfg["sources"]}
    items = [NewsItem.from_dict(title_only(dict(d))) for d in records if d.get("source_id") in known_ids]   # 설정에서 빠진 신호원의 옛 항목은 제외
    if warn and warn.get("stale"):       # 현황을 갱신하지 못했으면 옛 발효 목록을 현재 상태처럼 보여 주지 않는다
        warn = None
    # 같은 날 안에서는 분 단위 시각이 있는 항목을 먼저, 날짜만 있는 문서를 뒤에
    items.sort(key=lambda it: (it.event_time.date(), it.time_precision == "minute", it.event_time), reverse=True)

    tickers = dict(TICKER_DEFAULT)
    tp = DATA / "tickers.json"
    if tp.exists():
        tickers.update(json.loads(tp.read_text(encoding="utf-8")))
    tickers["stale"] = not status.get("kamis_daily", {"ok": True}).get("ok", True)
    stocks = {}
    spth = DATA / "stocks.json"
    if spth.exists():
        stocks = json.loads(spth.read_text(encoding="utf-8"))
        if stocks.get("src") != "open":          # 예전 출처(네이버 증권)로 만든 파일은 쓰지 않는다
            stocks = {}
    if stocks:
        stocks = enrich_market(stocks, now)
        stocks["stale"] = not status.get("wb_cmo", {"ok": True}).get("ok", True)
        stocks["fx_stale"] = not status.get("ecb_fx", {"ok": True}).get("ok", True)
    pstat = price_stats(tickers)
    stp = DATA / "stats.json"
    kraw = json.loads(stp.read_text(encoding="utf-8")) if stp.exists() else {}
    kstat = kraw.get("series", {})
    for k, ser in kstat.items():      # 템플릿에서 지표 상세 쪽(stats-x?k=…) 링크를 만들 때 쓴다
        ser["key"] = k
    kstat_at = kraw.get("fetched_at", "")[5:10].replace("-", ".") if kraw.get("fetched_at") else ""
    # 시세·통계를 한 번도 받지 못했으면 그 메뉴는 뺀다
    nav = [n for n in NAV if (n[0] != "stocks.html" or stocks) and (n[0] != "stats.html" or kstat)]

    active = warn["active"] if warn else []
    active_kinds = None if warn is None else set().union(*[warning_kinds(a["kind"]) for a in active]) if active else set()
    t5 = top5(items, now, active_kinds)
    trend, trend_hours = tag_trend(items, now)
    overnight = overnight_summary(items, now, tickers)

    days = []
    for day, grp in groupby(items, key=lambda it: it.event_time.date()):
        days.append({"date": day.isoformat(), "label": f"{day.month}월 {day.day}일 ({WEEKDAY[day.weekday()]})",
                     "items": list(grp)})
    home_days, left = [], 20
    for d in days:
        if left <= 0:
            break
        home_days.append({**d, "items": d["items"][:left]})
        left -= len(d["items"])

    pests = [it for it in items if it.category == "pest"]
    weeklies = [it for it in items if it.source_id == "nongsaro_weekly"]
    latest_by_board = []
    for it in items:
        if it.category in RELEASE_CATS and it.source_id not in {x.source_id for x in latest_by_board}:
            latest_by_board.append(it)
    tab_counts = Counter(cat_tab(it) for it in items)
    tab_counts["all"] = len(items)
    failed = [s["name"] for s in status.values() if not s.get("ok") and not s.get("skipped")]
    # 키가 없어 한 번도 받지 못한 신호원은 화면(출처 표·기관 목록)에 올리지 않는다
    shown = [s for s in cfg["sources"] if not (status.get(s["id"], {}).get("skipped") and not status.get(s["id"], {}).get("last_ok"))]
    orgs = list(dict.fromkeys(s["org"] for s in shown))
    base_url = (os.environ.get("SITE_BASE_URL") or os.environ.get("CI_PAGES_URL") or cfg["site"].get("base_url") or "").rstrip("/")

    env = make_env()
    # 시세 품목 → 품목별 통계 쪽(긴 추이). KAMIS 품목명(base)·통계 별칭 모두로 찾는다
    stat_si = {}
    for it in statviews.ITEMS:
        for nm in [it[1], *it[3], it[4].split("/")[0]]:
            stat_si.setdefault(nm, [it[0], it[1]])
    ctx = dict(
        stat_si=stat_si,
        # 시세 품목 → 소비자물가 품목 지수(월별, 긴 가격 추이). KAMIS 이름과 다른 것은 별칭
        stat_cpi={**{(s.get("title") or "").replace("소비자물가 ", ""): k for k, s in (kstat or {}).items() if k.startswith("cfx_") and k != "cfx_xfr"},
                  **{a: b for a, b in (("감귤", "cfx_tang"), ("대파", "cfx_wel"), ("깐마늘(국산)", "cfx_gar"), ("단감", "cfx_pers"), ("방울토마토", "cfx_tom"), ("풋고추", "cfx_gpep")) if (kstat or {}).get(b)}},
        site=cfg["site"], now=now, built=now.strftime("%Y.%m.%d %H:%M"), built_iso=now.isoformat(),
        nav=nav, stocks=stocks, categories=CATEGORIES, tab_counts=tab_counts, license_label=LICENSE_LABEL,
        items=items, days=days, home_days=home_days, top5=t5, trend=trend, trend_hours=trend_hours,
        overnight=overnight, tickers=tickers, warn=warn, active=active,
        pest=_current(pests, now), weekly=_current(weeklies, now), pests=pests,
        latest_by_board=latest_by_board, status=status, failed=failed, orgs=orgs,
        sources_cfg={s["id"]: s for s in cfg["sources"]}, shown_ids={s["id"] for s in shown}, base_url=base_url,
        release_cats=RELEASE_CATS, pstat=pstat, kstat=kstat, kstat_at=kstat_at,
        sv_items=statviews.ITEMS,
        top5_js=[{"h": it.headline, "u": f"n-{it.id}.html"} for it in t5],
    )
    ctx.update(stats_layout="a", stats_today=stats_today(kstat) if kstat else None)
    ctx.update(home=homeviews.build(tickers, items, stocks, warn))
    SITE.mkdir(exist_ok=True)
    brief_md = env.get_template("brief.md").render(**ctx)
    brief_md = hangul_only(brief_md)
    (SITE / "brief.md").write_text(brief_md, encoding="utf-8")
    (SITE / "brief.txt").write_text(brief_md, encoding="utf-8")
    ctx["brief_text"] = brief_md
    (SITE / "feed.xml").write_text(hangul_only(env.get_template("feed.xml").render(**ctx)), encoding="utf-8")
    for page, _ in NAV:
        (SITE / page).write_text(clean_urls(hangul_only(env.get_template(page).render(page=page, **ctx))), encoding="utf-8")
    for old in list(SITE.glob("stats-g-*.html")) + list(SITE.glob("stats-i-*.html")):
        old.unlink()
    if kstat:
        stats_pages(env, ctx)
    # 기관발표·발령·브리핑은 소식에 합쳤다 — 옛 주소는 소식의 해당 자리로 넘긴다
    for old, to, label in (("releases.html", "./news?type=release", "소식 · 정부 발표"), ("alerts.html", "./news?type=alert", "소식 · 특보"),
                           ("brief.html", "./news#brief", "소식 · 오늘의 핵심")):
        (SITE / old).write_text(
            '<!doctype html><meta charset="utf-8"><meta name="robots" content="noindex"><title>소식으로 옮겼습니다</title>'
            f'<meta http-equiv="refresh" content="0;url={to}"><a href="{to}">{label}로 이동</a>', encoding="utf-8")
    (SITE / "404.html").write_text(clean_urls(hangul_only(env.get_template("404.html").render(page="404.html", **ctx))), encoding="utf-8")
    for old in list(SITE.glob("n-*.html")) + list(SITE.glob("s-*.html")):
        old.unlink()
    if stocks:
        stpl = env.get_template("stock_item.html")
        for sec, rows in stocks.get("sections", {}).items():
            for r in rows:
                peers = [o for o in rows if o["group"] == r["group"] and o["code"] != r["code"]]
                (SITE / r["slug"]).write_text(clean_urls(hangul_only(stpl.render(page="stocks.html", r=r, peers=peers, **ctx))), encoding="utf-8")
    tpl = env.get_template("item.html")
    for it in items:
        (SITE / f"n-{it.id}.html").write_text(
            clean_urls(hangul_only(tpl.render(page="news.html", it=it, related=_related(it, items), **ctx))), encoding="utf-8")
    # 보관 기간이 지난 소식: 원문으로 가는 얇은 쪽만(검색엔진 제외)
    live_ids = {it.id for it in items}
    ap = DATA / "archive.json"
    try:
        arch = json.loads(ap.read_text(encoding="utf-8")) if ap.exists() else []
    except ValueError:
        arch = []
    gtpl = env.get_template("item_gone.html")
    for a in arch:
        aid = str(a.get("id") or "")
        if re.fullmatch(r"[0-9a-f]{6,40}", aid) and aid not in live_ids and a.get("headline"):
            (SITE / f"n-{aid}.html").write_text(
                clean_urls(hangul_only(gtpl.render(page="news.html", a=a, **ctx))), encoding="utf-8")
    st = ROOT / "static"                  # 로고·아이콘 같은 고정 파일
    if st.exists():
        shutil.copytree(st, SITE / "static", dirs_exist_ok=True)
    (SITE / "data").mkdir(exist_ok=True)
    for name in ("items.json", "status.json", "tickers.json", "stocks.json", "stats.json"):
        p = DATA / name
        if p.exists() and name == "items.json":     # 공개 사본에도 상업 이용 금지 글은 제목·링크만
            recs = json.loads(p.read_text(encoding="utf-8"))
            (SITE / "data" / name).write_text(json.dumps([title_only(dict(d)) for d in recs] if isinstance(recs, list) else recs,
                                                         ensure_ascii=False), encoding="utf-8")
        elif p.exists():
            shutil.copy(p, SITE / "data" / name)
    hp, hk = DATA / "price_hist.json", set(tickers.get("hist_keys") or [])   # 가격 흐름: 품목별 주 평균(최근 3년)
    if hp.exists() and hk:
        from .collectors.price_hist import weekly
        series = json.loads(hp.read_text(encoding="utf-8")).get("series") or {}
        hd = SITE / "data" / "hist"
        hd.mkdir(parents=True, exist_ok=True)
        since = (now - timedelta(days=3 * 365 + 7)).strftime("%Y%m%d")
        for k in hk:
            if k in series and re.fullmatch(r"[0-9a-f]{8}", k):
                (hd / f"{k}.json").write_text(json.dumps({"w": weekly(series[k]["d"], since)}, separators=(",", ":")), encoding="utf-8")
    n_sm = write_seo_files(SITE, base_url)
    print(f"built {len(NAV)} pages + {len(items)} item pages · sitemap {n_sm}")
