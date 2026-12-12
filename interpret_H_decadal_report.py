# -*- coding: utf-8 -*-
"""
Phase H: 10년 단위 SSP별 종합 보고서 (CHANGELOG 2026-04-08 계획분 구현)

4개 SSP × 4개 시점(2020s·2030·2040·2050) × 사업장별로
"무엇이 위험한가", "무엇이 필요한가"를 원시값 → 해석 → 데이터 출처까지
Excel 한 파일에 담는다.

입력은 저장소에 포함된 사전계산 데이터만 사용한다(로컬 B: 드라이브 불필요).
  - api/data/etccdi_sites.csv   ETCCDI 지수 앙상블 평균 (14 사업장 × 4 SSP × 5 기간)
  - api/data/cmip6_sites.csv    CMIP6 앙상블 통계 mean/p10/p90 (14 × 4 × 5)
  - api/data/physrisk_sites.csv OS-Climate PhyRisk 지표 (14 × 3 SSP × 2030/2050/2090)
  - api/thresholds.json         동인별 4단계 임계값·근거·사업 영향

CLIMADA HDF5 추출값은 저장소에 없으므로 이 보고서에 수치로 넣지 않는다.

실행:
    python interpret_H_decadal_report.py [--out site_output/H_SSP별_10년_종합보고서.xlsx]
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "api" / "data"
THRESHOLDS = ROOT / "api" / "thresholds.json"
DEFAULT_OUT = ROOT / "site_output" / "H_SSP별_10년_종합보고서.xlsx"

# ── 시나리오·시점 정의 ────────────────────────────────────────────────
SSPS = ["ssp126", "ssp245", "ssp370", "ssp585"]
SSP_LABEL = {"ssp126": "SSP1-2.6", "ssp245": "SSP2-4.5",
             "ssp370": "SSP3-7.0", "ssp585": "SSP5-8.5"}
SSP_SHEET = {"ssp126": "SSP1", "ssp245": "SSP2", "ssp370": "SSP3", "ssp585": "SSP5"}

# 저장소 기간 키(api/cmip6_grid.py PERIOD_LABELS)
#   baseline 2015-2024 / near 2025-2034 / mid 2045-2054
# 2040 은 저장소에 해당 기간이 없어 near(중심 2029.5)와 mid(중심 2049.5)의
# 선형 보간(가중치 0.5/0.5, 중심 2039.5)으로 만든다. 보고서에 '보간'으로 표시한다.
DECADES = ["2020s", "2030", "2040", "2050"]
DECADE_SOURCE = {
    "2020s": ("baseline", None, "2015-2024 기간값"),
    "2030": ("near", None, "2025-2034 기간값"),
    "2040": ("near", "mid", "2025-2034와 2045-2054의 선형 보간(0.5:0.5)"),
    "2050": ("mid", None, "2045-2054 기간값"),
}
DECADE_FRAME = {
    "2020s": ("현재기후 기준. 기준값 대비 초과 여부와 현재 노출 수준을 확인한다.", "즉각 대응·현황 파악"),
    "2030": ("단기 리스크가 드러나는 시점. 설비투자(CAPEX) 계획 창과 겹친다.", "투자계획 반영·조기 경보"),
    "2040": ("기후 신호가 뚜렷해지고 SSP 경로가 갈라지기 시작한다.", "시나리오 분기 대응·보험 재검토"),
    "2050": ("중기 리스크가 커지고 SSP 간 격차가 벌어진다.", "장기 전략 결정(강화·이전·폐쇄 검토)"),
}

# ── 동인 12개 (CHANGELOG Phase H 계획의 '12개 동인') ─────────────────
# cmip6_sites.csv 의 tasmax 는 서울 기준값이 25.7~31.3°C(p10~p90)로 연평균 일최고기온과
# 맞지 않아 집계 정의를 확인하기 전까지 쓰지 않는다(극한 최고기온은 etccdi_txx 로 본다).
# (키, 데이터원, 위험군)
DRIVERS = [
    ("etccdi_txx", "etccdi", "폭염"),
    ("etccdi_su", "etccdi", "폭염"),
    ("etccdi_tr", "etccdi", "폭염"),
    ("etccdi_wsdi", "etccdi", "폭염"),
    ("etccdi_wbgt", "etccdi", "열스트레스"),
    ("etccdi_rx1day", "etccdi", "집중호우"),
    ("etccdi_rx5day", "etccdi", "집중호우"),
    ("etccdi_r95p", "etccdi", "집중호우"),
    ("etccdi_sdii", "etccdi", "집중호우"),
    ("etccdi_cdd", "etccdi", "가뭄"),
    ("etccdi_cwd", "etccdi", "집중호우"),
    ("sfcWind", "cmip6", "강풍"),
]
# 위험군별 검토 부서(제안). 회사 조직에 맞게 바꿔 쓴다.
OWNER_BY_GROUP = {
    "폭염": "EHS·생산",
    "열스트레스": "EHS·인사(근로시간)",
    "집중호우": "시설·리스크관리",
    "가뭄": "공무·용수",
    "강풍": "시설·보험",
}

LEVELS = ["LOW", "MEDIUM", "HIGH", "VERY_HIGH"]
LEVEL_SCORE = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "VERY_HIGH": 4}
LEVEL_KO = {"LOW": "낮음", "MEDIUM": "중간", "HIGH": "높음", "VERY_HIGH": "매우 높음"}

# 사업장 복합 RAG — 이 보고서의 내부 규칙(외부 표준 아님, 해석_방법론 시트에 명시)
RAG_RULE = [(2.5, "RED"), (1.75, "AMBER"), (0.0, "GREEN")]

SITE_KO = {
    "OCI_HQ_Seoul": "서울 본사", "OCI_Dream_Seoul": "서울 드림", "OCI_RnD_Seongnam": "성남 R&D",
    "Pohang_Plant": "포항공장", "Gwangyang_Plant": "광양공장", "Gunsan_Plant": "군산공장",
    "Iksan_Plant": "익산공장", "Saehan_Recycle": "새한(정읍)", "OCI_Shanghai": "상하이",
    "MaSteel_OCI": "마안산", "Shandong_OCI": "산둥", "Jianyang_Carbon": "젠양카본",
    "OCI_Japan_Tokyo": "도쿄", "Philko_Makati": "마카티",
}

# ── 서식 ──────────────────────────────────────────────────────────────
FILL = {
    "LOW": "C6EFCE", "MEDIUM": "FFEB9C", "HIGH": "F8CBAD", "VERY_HIGH": "E06666",
    "GREEN": "C6EFCE", "AMBER": "FFD966", "RED": "E06666",
    "HEAD": "1F3864", "SUB": "D9E1F2", "NOTE": "F2F2F2",
}
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="center")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


# ══════════════════════════════════════════════════════════════════════
# 데이터 적재
# ══════════════════════════════════════════════════════════════════════
def load_inputs():
    thr = json.loads(THRESHOLDS.read_text(encoding="utf-8"))["thresholds"]
    et = pd.read_csv(DATA / "etccdi_sites.csv")
    cm = pd.read_csv(DATA / "cmip6_sites.csv")
    pr = pd.read_csv(DATA / "physrisk_sites.csv")
    missing = [k for k, _, _ in DRIVERS if k not in thr]
    if missing:
        raise SystemExit(f"thresholds.json 에 없는 동인: {missing}")
    sites = list(cm.drop_duplicates("site").sort_values(["country", "site"])["site"])
    country = dict(cm.drop_duplicates("site")[["site", "country"]].values)
    return thr, et, cm, pr, sites, country


def period_value(df, site, ssp, var, period, cols):
    row = df[(df.site == site) & (df[("ssp")] == ssp) & (df.variable == var) & (df.period == period)]
    if row.empty:
        return None
    return {c: float(row.iloc[0][c]) for c in cols}


def decade_value(df, site, ssp, var, decade, cols):
    p1, p2, _ = DECADE_SOURCE[decade]
    a = period_value(df, site, ssp, var, p1, cols)
    if p2 is None or a is None:
        return a
    b = period_value(df, site, ssp, var, p2, cols)
    if b is None:
        return None
    return {c: round((a[c] + b[c]) / 2, 3) for c in cols}


def classify(thr_entry, value):
    if value is None:
        return None
    for lvl in reversed(LEVELS):
        lo = thr_entry["levels"][lvl]["min"]
        if lo is not None and value >= lo:
            return lvl
    return "LOW"


def rag_of(score):
    for cut, name in RAG_RULE:
        if score >= cut:
            return name
    return "GREEN"


def build_table(thr, et, cm, sites):
    """long table: ssp, decade, site, driver, mean, p10, p90, level."""
    recs = []
    for ssp in SSPS:
        for dec in DECADES:
            for site in sites:
                for key, src, group in DRIVERS:
                    if src == "etccdi":
                        v = decade_value(et, site, ssp, key, dec, ["ens_mean"])
                        mean, p10, p90 = (v["ens_mean"] if v else None), None, None
                    else:
                        v = decade_value(cm, site, ssp, key, dec, ["ens_mean", "ens_p10", "ens_p90"])
                        mean = v["ens_mean"] if v else None
                        p10 = v["ens_p10"] if v else None
                        p90 = v["ens_p90"] if v else None
                    recs.append(dict(ssp=ssp, decade=dec, site=site, driver=key, group=group,
                                     source=src, mean=mean, p10=p10, p90=p90,
                                     level=classify(thr[key], mean)))
    df = pd.DataFrame(recs)
    df["score"] = df.level.map(LEVEL_SCORE)
    return df


def site_summary(df):
    g = df.groupby(["ssp", "decade", "site"])
    s = g.agg(score=("score", "mean"), n=("score", "count"),
              high=("score", lambda x: int((x >= 3).sum())),
              vhigh=("score", lambda x: int((x >= 4).sum()))).reset_index()
    s["score"] = s.score.round(2)
    s["rag"] = s.score.map(rag_of)
    return s


# ══════════════════════════════════════════════════════════════════════
# 시트 작성 도우미
# ══════════════════════════════════════════════════════════════════════
def title(ws, row, text, width=10):
    ws.cell(row=row, column=1, value=text).font = Font(bold=True, size=13, color="1F3864")
    return row + 1


def header(ws, row, values, col=1):
    for i, v in enumerate(values):
        c = ws.cell(row=row, column=col + i, value=v)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=FILL["HEAD"])
        c.alignment = CENTER
        c.border = BORDER
    return row + 1


def put(ws, row, col, value, fill=None, bold=False, align=WRAP):
    c = ws.cell(row=row, column=col, value=value)
    c.border = BORDER
    c.alignment = align
    if fill:
        c.fill = PatternFill("solid", fgColor=FILL.get(fill, fill))
    if bold:
        c.font = Font(bold=True)
    return c


def note(ws, row, text, ncols=8):
    c = ws.cell(row=row, column=1, value=text)
    c.alignment = Alignment(wrap_text=True, vertical="top")
    c.fill = PatternFill("solid", fgColor=FILL["NOTE"])
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=ncols)
    ws.row_dimensions[row].height = max(18, 15 * (len(text) // 90 + 1))
    return row + 1


def widths(ws, spec):
    for i, w in enumerate(spec, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def fmt(v, nd=1):
    return None if v is None or pd.isna(v) else round(float(v), nd)


# ══════════════════════════════════════════════════════════════════════
# 시트
# ══════════════════════════════════════════════════════════════════════
def sheet_cover(wb, summ, sites, country):
    ws = wb.active
    ws.title = "표지_요약"
    r = title(ws, 1, "Phase H — SSP별 10년 단위 기후 물리적 리스크 종합 보고서")
    r = note(ws, r, f"작성일 {date.today().isoformat()}. 대상: OCI 레퍼런스 사업장 {len(sites)}곳. "
                    "시나리오 4종(SSP1-2.6·2-4.5·3-7.0·5-8.5) × 시점 4개(2020s·2030·2040·2050). "
                    "동인 12개를 4단계 임계값으로 분류하고, 사업장별 평균 단계 점수로 복합 RAG를 정했다. "
                    "2040은 보간값이다. 상세 규칙은 '해석_방법론', 출처는 '데이터출처' 시트.", 10)
    r += 1
    r = title(ws, r, "[1] 포트폴리오 요약 — RED 사업장 수 / 평균 복합점수")
    r = header(ws, r, ["시나리오"] + DECADES)
    for ssp in SSPS:
        put(ws, r, 1, SSP_LABEL[ssp], bold=True)
        for j, dec in enumerate(DECADES, start=2):
            s = summ[(summ.ssp == ssp) & (summ.decade == dec)]
            nred = int((s.rag == "RED").sum())
            avg = round(s.score.mean(), 2)
            rag = "RED" if nred else rag_of(avg)
            put(ws, r, j, f"RED {nred}곳 / 평균 {avg}", fill=rag, align=CENTER)
        r += 1
    r += 1
    r = title(ws, r, "[2] 사업장 × 시나리오·시점 복합 RAG (괄호: 평균 단계 점수 1~4)")
    cols = [f"{SSP_LABEL[s]} {d}" for s in SSPS for d in DECADES]
    r = header(ws, r, ["국가", "사업장"] + cols)
    for site in sites:
        put(ws, r, 1, country.get(site))
        put(ws, r, 2, f"{SITE_KO.get(site, site)} ({site})")
        j = 3
        for ssp in SSPS:
            for dec in DECADES:
                s = summ[(summ.ssp == ssp) & (summ.decade == dec) & (summ.site == site)].iloc[0]
                put(ws, r, j, f"{s.rag} ({s.score})", fill=s.rag, align=CENTER)
                j += 1
        r += 1
    widths(ws, [8, 26] + [13] * len(cols))
    ws.freeze_panes = "C3"


def sheet_period(wb, thr, df, summ, ssp, dec, sites, country):
    ws = wb.create_sheet(f"{SSP_SHEET[ssp]}_{dec}")
    sub = df[(df.ssp == ssp) & (df.decade == dec)]
    sm = summ[(summ.ssp == ssp) & (summ.decade == dec)].set_index("site")
    focus, action = DECADE_FRAME[dec]
    r = title(ws, 1, f"{SSP_LABEL[ssp]} · {dec} — 무엇이 위험하고 무엇이 필요한가")
    r = note(ws, r, f"해석 초점: {focus} 대응 성격: {action}. 데이터 기간: {DECADE_SOURCE[dec][2]}.", 10)
    r += 1

    # [1] 시점 개요
    r = title(ws, r, "[1] 시점 개요 — 사업장 복합 RAG")
    r = header(ws, r, ["국가", "사업장", "복합점수(1~4)", "RAG", "높음 이상 동인 수", "매우 높음 동인 수", "주요 동인(높음 이상)"])
    for site in sites:
        s = sm.loc[site]
        hot = sub[(sub.site == site) & (sub.score >= 3)].sort_values("score", ascending=False)
        names = ", ".join(f"{thr[k]['label']}({LEVEL_KO[l]})" for k, l in zip(hot.driver, hot.level)) or "—"
        put(ws, r, 1, country.get(site))
        put(ws, r, 2, SITE_KO.get(site, site))
        put(ws, r, 3, s.score, align=CENTER)
        put(ws, r, 4, s.rag, fill=s.rag, align=CENTER)
        put(ws, r, 5, int(s.high), align=CENTER)
        put(ws, r, 6, int(s.vhigh), align=CENTER)
        put(ws, r, 7, names)
        r += 1
    r += 1

    # [2] 원시값 테이블 — 동인 × 사업장
    r = title(ws, r, "[2] 원시값 — 동인 × 사업장 (앙상블 평균; CMIP6 동인은 [p10~p90] 병기, 셀 색 = 단계)")
    r = header(ws, r, ["동인", "단위", "데이터"] + [SITE_KO.get(s, s) for s in sites])
    for key, src, _ in DRIVERS:
        put(ws, r, 1, thr[key]["label"], bold=True)
        put(ws, r, 2, thr[key]["unit"], align=CENTER)
        put(ws, r, 3, "CMIP6" if src == "cmip6" else "ETCCDI", align=CENTER)
        for j, site in enumerate(sites, start=4):
            row = sub[(sub.site == site) & (sub.driver == key)].iloc[0]
            if row["mean"] is None or pd.isna(row["mean"]):
                put(ws, r, j, "자료 없음", align=CENTER)
                continue
            if src == "cmip6" and not pd.isna(row["p10"]):
                val = f"{fmt(row['mean'])}\n[{fmt(row['p10'])}~{fmt(row['p90'])}]"
            else:
                val = fmt(row["mean"])
            put(ws, r, j, val, fill=row["level"], align=CENTER)
        ws.row_dimensions[r].height = 30
        r += 1
    r += 1

    # [3] 동인별 해석
    r = title(ws, r, "[3] 동인별 해석 — 높음 이상인 동인만")
    r = header(ws, r, ["동인", "TCFD 유형", "해당 사업장(단계)", "운영 영향(임계값 DB 근거)", "근거 기관"])
    hot = sub[sub.score >= 3]
    if hot.empty:
        r = note(ws, r, "이 시나리오·시점에서 '높음' 이상인 동인이 없다.", 5)
    for key, grp in hot.groupby("driver", sort=False):
        t = thr[key]
        top = "VERY_HIGH" if (grp.level == "VERY_HIGH").any() else "HIGH"
        impacts = t.get("business_impacts", {}).get(top) or t.get("business_impacts", {}).get("HIGH") or []
        put(ws, r, 1, t["label"], bold=True)
        put(ws, r, 2, "급성" if t.get("tcfd_type") == "acute" else "만성", align=CENTER)
        put(ws, r, 3, ", ".join(f"{SITE_KO.get(s, s)}({LEVEL_KO[l]})" for s, l in zip(grp.site, grp.level)))
        put(ws, r, 4, "\n".join(f"· {x}" for x in impacts) or "—")
        put(ws, r, 5, t["reference"].get("institution", ""))
        ws.row_dimensions[r].height = max(30, 15 * max(1, len(impacts)))
        r += 1
    r += 1

    # [4] 필요 대응조치
    r = title(ws, r, "[4] 필요 대응조치 — 검토 항목(제안)")
    r = header(ws, r, ["대응 구분", "위험군", "대상 사업장", "검토 항목", "검토 부서(제안)", "비용 규모"])
    if hot.empty:
        r = note(ws, r, "높음 이상 동인이 없어 정기 모니터링만 둔다.", 6)
    for group, grp in hot.groupby("group", sort=False):
        targets = sorted(set(grp.site), key=sites.index)
        urgent = (grp.level == "VERY_HIGH").any()
        kind = action if not urgent else f"{action} (매우 높음 포함 — 우선 검토)"
        put(ws, r, 1, kind)
        put(ws, r, 2, group, align=CENTER)
        put(ws, r, 3, ", ".join(SITE_KO.get(s, s) for s in targets))
        put(ws, r, 4, ACTIONS[group])
        put(ws, r, 5, OWNER_BY_GROUP[group], align=CENTER)
        put(ws, r, 6, "자산·매출 입력 후 산정(OUTPUT4 파이프라인)")
        ws.row_dimensions[r].height = 45
        r += 1
    r += 1

    # [5] 데이터 출처
    r = title(ws, r, "[5] 이 시트 수치의 출처")
    r = header(ws, r, ["데이터", "파일", "기간", "불확실성 표시"])
    put(ws, r, 1, "ETCCDI 지수(앙상블 평균)")
    put(ws, r, 2, "api/data/etccdi_sites.csv")
    put(ws, r, 3, DECADE_SOURCE[dec][2])
    put(ws, r, 4, "앙상블 평균만 제공 — 모델 간 범위 없음")
    r += 1
    put(ws, r, 1, "CMIP6 앙상블(sfcWind)")
    put(ws, r, 2, "api/data/cmip6_sites.csv")
    put(ws, r, 3, DECADE_SOURCE[dec][2])
    put(ws, r, 4, "p10~p90 범위 병기")
    widths(ws, [22, 12, 10] + [11] * len(sites))
    ws.column_dimensions["D"].width = 48
    ws.column_dimensions["G"].width = 48
    ws.freeze_panes = "A3"


ACTIONS = {
    "폭염": "냉방·설비 냉각 용량 점검, 폭염 시 작업시간 조정 기준 마련, 전력 피크 비용 반영",
    "열스트레스": "WBGT 측정·작업-휴식 기준(ISO 7933) 적용, 온열질환 예방 절차와 보험 검토",
    "집중호우": "배수·우수 설비 용량 점검, 침수 취약 설비·원료 보관 위치 재검토, 비상대응계획 갱신",
    "가뭄": "용수 확보 경로·재이용 설비 검토, 공정용수 원단위 관리",
    "강풍": "외장·지붕·옥외 설비 내풍 기준 점검, 재산보험 담보 범위 확인",
}


def sheet_raw_cmip6(wb, cm):
    ws = wb.create_sheet("원본데이터_CMIP6")
    keep = cm[cm.period.isin(["baseline", "near", "mid"])].copy()
    ws.append(["CMIP6 앙상블 통계 — 2020s/2030/2040/2050 계산에 쓴 기간(baseline·near·mid)만 수록. 원본: api/data/cmip6_sites.csv"])
    ws.append(list(keep.columns))
    for row in keep.itertuples(index=False):
        ws.append(list(row))
    widths(ws, [18, 8, 8, 10, 10] + [11] * (len(keep.columns) - 5))
    ws.freeze_panes = "A3"


def sheet_raw_etccdi(wb, et):
    ws = wb.create_sheet("원본데이터_ETCCDI")
    keep = et[et.period.isin(["baseline", "near", "mid"])].copy()
    ws.append(["ETCCDI 지수 앙상블 평균 — baseline·near·mid 기간. 원본: api/data/etccdi_sites.csv"])
    ws.append(list(keep.columns))
    for row in keep.itertuples(index=False):
        ws.append(list(row))
    widths(ws, [18, 8, 10, 16, 10])
    ws.freeze_panes = "A3"


def sheet_raw_physrisk(wb, pr):
    ws = wb.create_sheet("원본데이터_PhyRisk")
    keep = pr[pr.year.isin([2030, 2050])].drop(columns=[c for c in ["error"] if c in pr.columns])
    ws.append(["OS-Climate PhyRisk 지표 원본 — 2030·2050년. SSP3-7.0은 원본에 없음(보간하지 않음). "
               "이 보고서의 RAG 계산에는 쓰지 않은 참고 자료. 원본: api/data/physrisk_sites.csv"])
    ws.append(list(keep.columns))
    for row in keep.itertuples(index=False):
        ws.append(list(row))
    widths(ws, [18, 7, 9, 10, 18, 34, 22, 8, 7, 10, 30])
    ws.freeze_panes = "A3"


def sheet_raw_climada(wb):
    ws = wb.create_sheet("원본데이터_CLIMADA")
    ws.append(["CLIMADA HDF5 추출값(TC·홍수 EAL, 풍속, 홍수깊이, 지진 MMI)은 이 저장소에 포함되어 있지 않다."])
    ws.append(["원본은 로컬 데이터 경로(CLAUDE.md: B:/climada/data/hazard/)에 있으며, 용량 문제로 .gitignore 대상이다."])
    ws.append(["따라서 이 보고서는 CLIMADA 수치를 넣지 않았다. 로컬에서 make_excel_climada_physrisk.py 산출물과 함께 보면 된다."])
    ws.column_dimensions["A"].width = 120


def sheet_method(wb, thr):
    ws = wb.create_sheet("해석_방법론")
    r = title(ws, 1, "해석 방법론")
    rules = [
        "1) 시점: 2020s=2015-2024, 2030=2025-2034, 2050=2045-2054 기간값(저장소 기간 정의, api/cmip6_grid.py). "
        "2040은 저장소에 해당 기간이 없어 2025-2034와 2045-2054 값의 산술평균(선형 보간)으로 만들었다.",
        "2) 동인 단계: api/thresholds.json의 4단계(낮음·중간·높음·매우 높음) 하한값과 비교해 분류했다. 하한 이상이면 그 단계다.",
        "3) 복합점수: 동인 12개의 단계 점수(낮음 1~매우 높음 4) 평균. "
        "RAG는 이 보고서의 내부 규칙으로 2.5 이상 RED, 1.75 이상 AMBER, 그 미만 GREEN이다. 외부 표준이 아니다.",
        "4) 불확실성: CMIP6 동인(sfcWind)은 앙상블 p10~p90을 병기했다. ETCCDI 지수는 앙상블 평균만 있어 범위를 표시하지 않았다.",
        "5) 대응조치와 검토 부서는 위험군별 일반 검토 항목을 정리한 제안이다. 비용 규모는 사업장 자산·매출 입력이 필요하므로 이 보고서에서 산정하지 않았다.",
        "6) 한계: cmip6_sites.csv의 tasmax는 서울 기준 25.7~31.3°C(p10~p90)로 연평균 일최고기온 정의와 맞지 않아 "
        "집계 정의를 확인할 때까지 제외했다. 연평균 풍속(sfcWind)은 순간 강풍을 직접 나타내지 않는다. 태풍·하천홍수·해수면 상승은 "
        "CLIMADA·IBTrACS·AR6 SLR 자료가 저장소에 없어 이 보고서 범위 밖이다.",
    ]
    for t in rules:
        r = note(ws, r, t, 7)
    r += 1
    r = header(ws, r, ["동인 키", "동인", "단위", "낮음", "중간", "높음", "매우 높음", "근거", "URL"])
    for key, _, _ in DRIVERS:
        t = thr[key]
        lv = t["levels"]

        def rng(l):
            lo, hi = lv[l]["min"], lv[l]["max"]
            return f"{lo} 이상" if hi is None else f"{lo}~{hi} 미만"

        vals = [key, t["label"], t["unit"]] + [rng(l) for l in LEVELS] + [t["reference"]["source"], t["reference"].get("url", "")]
        for j, v in enumerate(vals, start=1):
            put(ws, r, j, v)
        r += 1
    widths(ws, [14, 20, 10, 13, 13, 13, 13, 60, 50])


def sheet_sources(wb, thr):
    ws = wb.create_sheet("데이터출처")
    r = title(ws, 1, "데이터 출처")
    r = header(ws, r, ["소스", "기관", "저장소 파일", "이 보고서에서의 용도", "라이선스(README 기재)", "비고"])
    rows = [
        ("CMIP6 앙상블", "WCRP CMIP6 / Copernicus CDS", "api/data/cmip6_sites.csv", "sfcWind 원시값과 p10~p90 (tasmax는 정의 확인 전 제외)", "CC BY 4.0", "사업장 최근접 격자 기준"),
        ("ETCCDI 극한기후지수", "CMIP6 일별 자료로 저장소에서 계산(calc_etccdi_4ssp.py)", "api/data/etccdi_sites.csv", "ETCCDI 11개 동인", "원자료 라이선스 따름", "지수 정의: WMO ETCCDI"),
        ("OS-Climate PhyRisk", "OS-Climate", "api/data/physrisk_sites.csv", "참고 원본(RAG 미사용)", "Apache 2.0", "SSP3-7.0 없음"),
        ("임계값 DB", "IPCC·WMO·ISO·ILO 등(동인별)", "api/thresholds.json", "4단계 분류·운영 영향 문구", "—", f"버전 {json.loads(THRESHOLDS.read_text(encoding='utf-8'))['_meta'].get('version')}"),
        ("CLIMADA HDF5", "ETH Zürich", "저장소에 없음", "미사용", "GPL 3.0", "로컬 데이터 필요"),
    ]
    for row in rows:
        for j, v in enumerate(row, start=1):
            put(ws, r, j, v)
        r += 1
    widths(ws, [20, 36, 28, 30, 20, 24])


# ══════════════════════════════════════════════════════════════════════
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    thr, et, cm, pr, sites, country = load_inputs()
    df = build_table(thr, et, cm, sites)
    summ = site_summary(df)

    wb = Workbook()
    sheet_cover(wb, summ, sites, country)
    for ssp in SSPS:
        for dec in DECADES:
            sheet_period(wb, thr, df, summ, ssp, dec, sites, country)
    sheet_raw_cmip6(wb, cm)
    sheet_raw_etccdi(wb, et)
    sheet_raw_physrisk(wb, pr)
    sheet_raw_climada(wb)
    sheet_method(wb, thr)
    sheet_sources(wb, thr)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)
    n_missing = int(df["mean"].isna().sum())
    print(f"saved: {args.out}")
    print(f"sheets: {len(wb.sheetnames)}  rows(long): {len(df)}  missing values: {n_missing}")
    for ssp in SSPS:
        line = []
        for dec in DECADES:
            s = summ[(summ.ssp == ssp) & (summ.decade == dec)]
            line.append(f"{dec}: RED {int((s.rag == 'RED').sum())} / AMBER {int((s.rag == 'AMBER').sum())}")
        print(f"  {SSP_LABEL[ssp]}  " + " | ".join(line))


if __name__ == "__main__":
    main()
