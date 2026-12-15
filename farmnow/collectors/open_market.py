"""국제 시세 어댑터 — 이용 조건이 열린 공개 자료만 쓴다.

- wb_cmo: 세계은행 원자재 가격(Pink Sheet) 월평균. CC BY 4.0(출처 표시). 하루에 한 번 엑셀을 받아 고른 품목만 읽는다.
- ecb_fx: 유럽중앙은행(ECB) 유로 기준환율. 원/유로 ÷ 달러/유로로 원/달러를 계산한다(계산값임을 화면에 밝힌다).

둘 다 stocks.json의 같은 모양(sections.commodities·usdkrw)을 채운다. 품목 상세 쪽용 기록은 data/market/<코드>.json.
"""
from __future__ import annotations

import io
import json
import re
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

import requests

UA = {"User-Agent": "farmnow.tech (public data reader)"}
DETAIL_DIR = Path(__file__).resolve().parents[2] / "data" / "market"
WB_PAGE = "https://www.worldbank.org/en/research/commodity-markets"
WB_FALLBACK = ("https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/"
               "CMO-Historical-Data-Monthly.xlsx")
WB_TTL = timedelta(hours=20)
ECB_URL = "https://data-api.ecb.europa.eu/service/data/EXR/D.KRW+USD.EUR.SP00.A"
UNITS = {"($/mt)": "달러/톤", "($/kg)": "달러/kg"}
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def safe(code: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in code)


def _norm(s) -> str:
    return re.sub(r"[\s*]+", " ", str(s or "")).strip().lower()


# ── 세계은행 엑셀(xlsx) 읽기: 표준 라이브러리만(zip + xml) ──
def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_sheet(xlsx: bytes, name: str) -> list[list]:
    z = zipfile.ZipFile(io.BytesIO(xlsx))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rid = next(s.get(RNS) for s in wb.find("m:sheets", NS) if s.get("name") == name)
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = next(r.get("Target") for r in rels if r.get("Id") == rid)
    path = target.lstrip("/") if target.startswith("/") else "xl/" + target
    rows = []
    for row in ET.fromstring(z.read(path)).find("m:sheetData", NS):
        out: list = []
        for c in row:
            v = c.find("m:v", NS)
            if v is None:
                is_ = c.find("m:is", NS)
                val = "".join(t.text or "" for t in is_.iter(f"{{{NS['m']}}}t")) if is_ is not None else None
            elif c.get("t") == "s":
                val = shared[int(v.text)]
            elif c.get("t") in ("str", "inlineStr"):
                val = v.text
            else:
                try:
                    val = float(v.text)
                except (TypeError, ValueError):
                    val = v.text
            i = _col(c.get("r"))
            out += [None] * (i - len(out) + 1)
            out[i] = val
        rows.append(out)
    return rows


def parse_cmo(xlsx: bytes, items: list[dict]) -> dict:
    """{code: {"unit": ..., "hist": [{"d": "YYYY-MM-01", "c": 값}, ...]}} — 품목 이름은 공백·별표를 무시하고 맞춘다."""
    rows = read_sheet(xlsx, "Monthly Prices")
    head = next(i for i, r in enumerate(rows) if any(_norm(c) == "maize" for c in r))
    names, units = rows[head], rows[head + 1]
    out = {}
    for it in items:
        want = _norm(it["wb"])
        j = next((k for k, c in enumerate(names) if _norm(c) == want), None)
        if j is None:
            continue
        hist = []
        for r in rows[head + 2:]:
            m = re.fullmatch(r"(\d{4})M(\d{2})", str(r[0] if r else "") or "")
            v = r[j] if m and j < len(r) else None
            if m and isinstance(v, float):
                hist.append({"d": f"{m.group(1)}-{m.group(2)}-01", "c": round(v, 4)})
        if hist:
            out[it["code"]] = {"unit": UNITS.get(str(units[j] or "").strip(), str(units[j] or "").strip("()")), "hist": hist}
    return out


def _wb_url() -> str:
    try:
        r = requests.get(WB_PAGE, headers=UA, timeout=30)
        m = re.search(r"https://thedocs\.worldbank\.org/[^\"']+CMO-Historical-Data-Monthly\.xlsx", r.text)
        if m:
            return m.group(0)
    except requests.RequestException:
        pass
    return WB_FALLBACK


def _pct(a, b):
    return round((a - b) / b * 100, 2) if a is not None and b else None


def commodity_row(it: dict, unit: str, hist: list[dict]) -> dict:
    last, prev = hist[-1], hist[-2] if len(hist) > 1 else None
    def back(n):
        return hist[-1 - n]["c"] if len(hist) > n else None
    tail = hist[-12:]
    return {"code": it["code"], "name": it["name"], "group": it.get("group", ""), "cur": "USD", "unit": unit,
            "price": last["c"], "chg": round(last["c"] - prev["c"], 4) if prev else 0.0, "pct": _pct(last["c"], prev and prev["c"]) or 0.0,
            "day": last["d"][:7], "monthly": True, "r1m": _pct(last["c"], back(1)), "r3m": _pct(last["c"], back(3)),
            "r1y": _pct(last["c"], back(12)), "spark": [h["c"] for h in tail], "sdays": [h["d"][2:7].replace("-", ".") for h in tail]}


def collect_wb(src: dict, now: datetime) -> dict:
    """세계은행 월평균 가격. 엑셀은 20시간마다 한 번만 새로 받고, 그 사이에는 저장해 둔 기록으로 목록을 만든다."""
    DETAIL_DIR.mkdir(parents=True, exist_ok=True)
    cache = DETAIL_DIR / "wb_cmo.json"
    data = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    at = datetime.fromisoformat(data["at"]) if data.get("at") else None
    if at is None or now - at >= WB_TTL:
        url = _wb_url()
        r = requests.get(url, headers=UA, timeout=90)
        if r.status_code != 200 or not r.content.startswith(b"PK"):
            raise RuntimeError(f"세계은행 엑셀 HTTP {r.status_code}")
        parsed = parse_cmo(r.content, src["commodities"])
        if not parsed:
            raise RuntimeError("세계은행 엑셀에서 품목을 하나도 찾지 못함")
        data = {"at": now.isoformat(), "url": url, "series": parsed}
        cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    rows, missing = [], []
    for it in src["commodities"]:
        s = (data.get("series") or {}).get(it["code"])
        if s and s["hist"][-1]["d"] < (now - timedelta(days=200)).strftime("%Y-%m-01"):
            s = None                                  # 세계은행이 더는 내지 않는 품목(보리는 2020년에 멈춤)
        if not s:
            missing.append(it["code"])
            continue
        rows.append(commodity_row(it, s["unit"], s["hist"]))
        det = {"code": it["code"], "name": it["name"], "group": it.get("group", ""), "sec": "commodities", "src": "wb",
               "at": data["at"], "unit": s["unit"], "market": "세계은행 월평균", "monthly": True,
               "url": src.get("home_url"), "src_name": "세계은행 원자재 가격(Pink Sheet)",
               "hist": [dict(h, o=None, h=None, l=None, v=None) for h in s["hist"][-61:]]}
        (DETAIL_DIR / f"{safe(it['code'])}.json").write_text(json.dumps(det, ensure_ascii=False), encoding="utf-8")
    if not rows:
        raise RuntimeError("세계은행 품목 0건")
    return {"sections": {"commodities": rows}, "groups": src.get("groups", {}), "missing": missing,
            "cm_month": rows[0]["day"]}


def collect_fx(src: dict, now: datetime) -> dict:
    """원/달러 = (원/유로) ÷ (달러/유로), 유럽중앙은행 기준환율로 계산. 최근 10영업일."""
    start = (now - timedelta(days=30)).strftime("%Y-%m-%d")
    r = requests.get(ECB_URL, params={"format": "jsondata", "startPeriod": start, "detail": "dataonly"}, headers=UA, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"ECB HTTP {r.status_code}")
    j = r.json()
    st = j["structure"]["dimensions"]
    cur = [v["id"] for v in st["series"][1]["values"]]
    days = [v["id"] for v in st["observation"][0]["values"]]
    by: dict[str, dict] = {}
    for key, ser in j["dataSets"][0]["series"].items():
        c = cur[int(key.split(":")[1])]
        for k, v in ser["observations"].items():
            if v and v[0] is not None:
                by.setdefault(days[int(k)], {})[c] = float(v[0])
    pts = [(d, round(x["KRW"] / x["USD"], 2)) for d, x in sorted(by.items()) if "KRW" in x and x.get("USD")]
    if len(pts) < 2:
        raise RuntimeError("ECB 환율 자료 부족")
    pts = pts[-10:]
    (d1, p1), (_, p0) = pts[-1], pts[-2]
    return {"usdkrw": {"code": "USDKRW", "name": "원/달러 환율", "group": "환율", "cur": "KRW", "unit": "원",
                       "price": p1, "chg": round(p1 - p0, 2), "pct": _pct(p1, p0) or 0.0, "day": d1,
                       "spark": [p for _, p in pts], "sdays": [d[5:].replace("-", ".") for d, _ in pts],
                       "src_name": "유럽중앙은행 기준환율로 계산"}}


def cleanup_old(now: datetime) -> int:
    """예전 시세 자료(출처 표시 'src'가 없는 상세 캐시)를 지운다 — 더는 쓰지 않는 자료를 남기지 않는다."""
    n = 0
    if DETAIL_DIR.exists():
        for p in DETAIL_DIR.glob("*.json"):
            if p.name == "wb_cmo.json":
                continue
            try:
                keep = json.loads(p.read_text(encoding="utf-8")).get("src") == "wb"
            except (ValueError, OSError):
                keep = False
            if not keep:
                p.unlink()
                n += 1
    return n


def collect(src: dict, now: datetime, prev: dict) -> tuple[list, dict]:
    """src['adapter']에 따라 한 부분만 새로 받고, 나머지는 이전 stocks.json(같은 출처로 만든 것)에서 이어 쓴다."""
    base = prev if prev.get("src") == "open" else {}
    out = {"src": "open", "sections": dict(base.get("sections") or {}), "groups": base.get("groups") or {}}
    for k in ("usdkrw", "cm_month", "missing"):
        if base.get(k) is not None:
            out[k] = base[k]
    if src["adapter"] == "wb_cmo":
        cleanup_old(now)
        part = collect_wb(src, now)
        out["sections"].update(part["sections"])
        out.update(groups=part["groups"], missing=part["missing"], cm_month=part["cm_month"])
    else:
        out.update(collect_fx(src, now))
    out["day"] = (out.get("usdkrw") or {}).get("day") or out.get("cm_month") or now.date().isoformat()
    time.sleep(0.1)
    return [], out
