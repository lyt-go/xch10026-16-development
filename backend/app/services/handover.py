"""班组交接领域服务。

一条主线、五条不变量：

1. 原班导出交接包（含每个回次的交接文件），文件按原交接号可重复取回，
   下载/查看只记事件，永远不等于正式签收。
2. 接班台按「原交接号 + 回次」登记实收（接件簿回执），
   同一回次只有一笔有效接件；重复提交（同幂等键或同自然键）返回原回执，
   累计进尺绝不二次推进。
3. 原班补报更正（14.0 -> 13.5）附异常说明，受理后待核清；
   核准只改补报与交接包状态，不覆盖第 1~11 回次等已归档数据。
4. 地层复核提交时必须从关联回执或已核补报取实际进尺，
   并写明采用的是旧 14 米（回执）还是已核 13.5 米（补报）；
   只有下载记录而无实收回执时，已核 13.5 米才能成为首次采用。
5. 所有跨模块写入在同一个 sqlite 事务内完成；累计由接件/复核记录派生，
   接件台账每笔回执至多一条有效计数。
"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from app.handover_seed import (
    ARCHIVED_TOTAL,
    BOREHOLE_NO,
    CORRECTED_DEPTH,
    FILE_ID,
    HANDOVER_NO,
    IN_HANDLER_DEFAULT,
    LOG_ROUND12_ID,
    OLD_DEPTH,
    OUT_HANDLER,
    PROJECT_NO,
    RECORDER,
    ROUND_LABEL,
    ROUND_NO,
    SUPPLEMENT_NO,
    build_scenario_rows,
    build_related_seed_rows,
)
from app.services.base import BaseModuleService
from app.store import store

# 交接专用模块
M_PACKAGE = "handover_package"
M_RECEIPT = "handover_receipt"
M_SUPPLEMENT = "crew_supplement"
M_REVIEW = "handover_review"
M_LEDGER = "handover_ledger"

HANDOVER_MODULES = [M_PACKAGE, M_RECEIPT, M_SUPPLEMENT, M_REVIEW, M_LEDGER]


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def compact_now() -> str:
    return datetime.now().strftime("%Y%m%d%H%M%S")


def parse_depth(value: Any) -> float:
    """把 '14m'、'14.0 米'、14 等统一成 float（保留两位）。"""
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    text = str(value).replace("米", "m").replace("Ｍ", "m").strip()
    num = ""
    for ch in text:
        if ch.isdigit() or ch in ".-":
            num += ch
        elif num:
            break
    try:
        return round(float(num), 2)
    except ValueError:
        return 0.0


def parse_round_no(value: Any) -> int | None:
    """接受 12 / '12' / '第12回次' / 'R12'。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    return int(digits) if digits else None


def pick(payload: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in payload and payload[key] not in (None, ""):
            return payload[key]
    return default


@contextmanager
def db_tx() -> Iterator[Any]:
    """单连接、单事务地跨模块读写整份 JSON 仓库。"""
    conn = store.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def load_rows(db: Any, module: str) -> list[dict[str, Any]]:
    row = db.execute("SELECT records FROM modules WHERE name=?", (module,)).fetchone()
    return json.loads(row[0]) if row else []


def save_rows(db: Any, module: str, rows: list[dict[str, Any]]) -> None:
    db.execute(
        "INSERT INTO modules(name, records) VALUES (?, ?) "
        "ON CONFLICT(name) DO UPDATE SET records = excluded.records",
        (module, json.dumps(rows, ensure_ascii=False)),
    )


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(r.get("id", 0) or 0) for r in rows), default=0) + 1


def ok(message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": True, "message": message, **extra}


def fail(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


# ---------------------------------------------------------------------------
# 领域服务
# ---------------------------------------------------------------------------

class HandoverService:
    """交接台全部用例；方法返回可直接序列化的结果字典。"""

    # ---- 聚合查找（原交接号 + 回次 自然键） --------------------------------

    @staticmethod
    def _find_package(packages: list[dict[str, Any]], handover_no: str) -> dict[str, Any] | None:
        return next((p for p in packages if str(p.get("交接号")) == str(handover_no)), None)

    @staticmethod
    def _find_item(pkg: dict[str, Any], round_no: int) -> dict[str, Any] | None:
        return next((it for it in pkg.get("items", []) if int(it.get("round_no", -1)) == int(round_no)), None)

    @staticmethod
    def _find_supplement(supplements: list[dict[str, Any]], handover_no: str,
                         round_no: int) -> dict[str, Any] | None:
        return next((s for s in supplements
                     if str(s.get("原交接号")) == str(handover_no)
                     and int(s.get("回次序号", -1)) == int(round_no)), None)

    # ---- 读取 / 汇总 -------------------------------------------------------

    def all_data(self) -> dict[str, list[dict[str, Any]]]:
        return {m: list(store.rows(m)) for m in HANDOVER_MODULES}

    def state_bundle(self) -> dict[str, Any]:
        data = self.all_data()
        logs = store.rows("drilling_log")
        strata = store.rows("stratum_layer")
        boreholes = store.rows("borehole_record")
        cumulative = self.build_cumulative(
            data[M_PACKAGE], data[M_RECEIPT], data[M_SUPPLEMENT],
            data[M_REVIEW], data[M_LEDGER], logs, BOREHOLE_NO,
        )
        return {
            "scenario": {
                "borehole_no": BOREHOLE_NO,
                "handover_no": HANDOVER_NO,
                "round_no": ROUND_NO,
                "round_label": ROUND_LABEL,
                "old_depth_m": OLD_DEPTH,
                "corrected_depth_m": CORRECTED_DEPTH,
                "archived_total_m": ARCHIVED_TOTAL,
                "supplement_no": SUPPLEMENT_NO,
                "file_id": FILE_ID,
                "out_handler": OUT_HANDLER,
                "in_handler_default": IN_HANDLER_DEFAULT,
                "recorder": RECORDER,
            },
            "packages": data[M_PACKAGE],
            "receipts": data[M_RECEIPT],
            "supplements": data[M_SUPPLEMENT],
            "reviews": data[M_REVIEW],
            "ledger": data[M_LEDGER],
            "drilling_logs": [r for r in logs if r.get("钻孔编号") == BOREHOLE_NO],
            "strata": [r for r in strata if r.get("所属钻孔") == BOREHOLE_NO],
            "boreholes": boreholes,
            "cumulative": cumulative,
            "guide": self.guide(),
        }

    def guide(self) -> dict[str, Any]:
        return {
            "title": "班组交接接口指南（按原交接号恢复，接件幂等只计一次）",
            "endpoints": [
                {"method": "GET", "path": "/api/handover/state", "desc": "交接台全量状态与累计对照"},
                {"method": "GET", "path": "/api/handover/packages", "desc": "交接包列表"},
                {"method": "POST", "path": "/api/handover/packages", "desc": "原班导出新交接包（新文件编号，禁止借用已收件文件）"},
                {"method": "GET", "path": "/api/handover/packages/{handover_no}", "desc": "按原交接号取回交接包（下载响应丢失后的恢复入口）"},
                {"method": "GET", "path": "/api/handover/packages/{handover_no}/download?round_no=12", "desc": "下载回次交接文件；只记下载事件，不作签收"},
                {"method": "GET", "path": "/api/handover/receipts", "desc": "接件簿/实收单列表，可按 handover_no、round_no 过滤"},
                {"method": "POST", "path": "/api/handover/receipts", "desc": "按原交接号登记回次实收（幂等；重复提交返回原回执）"},
                {"method": "GET", "path": "/api/handover/receipts/{receipt_no}", "desc": "查看单笔实收单（14米、签收时间、实际经办人）"},
                {"method": "GET", "path": "/api/handover/receipts/by-handover/{handover_no}?round_no=12", "desc": "按原交接号找回接件回执"},
                {"method": "GET", "path": "/api/handover/eligibility/{handover_no}/{round_no}", "desc": "登记时核对该回次能否领用"},
                {"method": "POST", "path": "/api/handover/receipts/{receipt_no}/suspend", "desc": "挂起该回次，等待13.5米核清"},
                {"method": "POST", "path": "/api/handover/receipts/{receipt_no}/confirm", "desc": "13.5核清后确认/更正接件用量（同一回执，仍只计一次）"},
                {"method": "GET", "path": "/api/handover/supplements", "desc": "原班补报列表"},
                {"method": "POST", "path": "/api/handover/supplements", "desc": "原班补报进尺更正并附异常说明"},
                {"method": "POST", "path": "/api/handover/supplements/{supplement_no}/accept", "desc": "受理补报"},
                {"method": "POST", "path": "/api/handover/supplements/{supplement_no}/verify", "desc": "原班核准更正（13.5米核清）"},
                {"method": "POST", "path": "/api/handover/supplements/{supplement_no}/reject", "desc": "驳回补报"},
                {"method": "GET", "path": "/api/handover/reviews", "desc": "地层复核提交记录"},
                {"method": "POST", "path": "/api/handover/stratum-reviews", "desc": "地层复核提交：source=receipt 取关联回执实际进尺；source=supplement 取已核补报；auto 自动选择"},
                {"method": "GET", "path": "/api/handover/cumulative", "desc": "接件簿、台账与该次累计对照"},
                {"method": "GET", "path": "/api/handover/drilling-logs/{log_id}/links", "desc": "钻探日志详情关联补报/交接包/本次接件/复核"},
                {"method": "POST", "path": "/api/handover/reset", "desc": "恢复内置第12回次场景初始状态"},
            ],
            "canonical": {
                "handover_no": HANDOVER_NO,
                "round_no": ROUND_NO,
                "old_depth_m": OLD_DEPTH,
                "corrected_depth_m": CORRECTED_DEPTH,
                "supplement_no": SUPPLEMENT_NO,
                "borehole_no": BOREHOLE_NO,
            },
        }

    def list_packages(self, handover_no: str | None = None,
                      borehole_id: str | None = None,
                      status: str | None = None) -> list[dict[str, Any]]:
        rows = list(store.rows(M_PACKAGE))
        if handover_no:
            rows = [r for r in rows if str(r.get("交接号")) == str(handover_no)]
        if borehole_id:
            rows = [r for r in rows if str(r.get("钻孔编号")) == str(borehole_id)]
        if status:
            rows = [r for r in rows if r.get("status") == status or r.get("交接状态") == status]
        return rows

    def get_package(self, handover_no: str) -> dict[str, Any] | None:
        return next(
            (p for p in store.rows(M_PACKAGE) if str(p.get("交接号")) == str(handover_no)),
            None,
        )

    def list_receipts(self, handover_no: str | None = None,
                      round_no: int | None = None,
                      handler: str | None = None) -> list[dict[str, Any]]:
        rows = list(store.rows(M_RECEIPT))
        if handover_no:
            rows = [r for r in rows if str(r.get("原交接号")) == str(handover_no)]
        if round_no is not None:
            rows = [r for r in rows if int(r.get("回次序号", -1)) == int(round_no)]
        if handler:
            rows = [r for r in rows if handler in str(r.get("实际经办人", ""))]
        return rows

    def get_receipt(self, receipt_no: str) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows(M_RECEIPT)
             if str(r.get("回执号")) == str(receipt_no) or str(r.get("id")) == str(receipt_no)),
            None,
        )

    def receipt_by_handover(self, handover_no: str, round_no: int) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows(M_RECEIPT)
             if str(r.get("原交接号")) == str(handover_no)
             and int(r.get("回次序号", -1)) == int(round_no)),
            None,
        )

    def list_supplements(self) -> list[dict[str, Any]]:
        return list(store.rows(M_SUPPLEMENT))

    def get_supplement(self, supplement_no: str) -> dict[str, Any] | None:
        return next(
            (s for s in store.rows(M_SUPPLEMENT)
             if str(s.get("补报号")) == str(supplement_no) or str(s.get("id")) == str(supplement_no)),
            None,
        )

    def list_reviews(self) -> list[dict[str, Any]]:
        return list(store.rows(M_REVIEW))

    # ---- 累计对照 -----------------------------------------------------------

    def build_cumulative(
        self,
        packages: list[dict[str, Any]],
        receipts: list[dict[str, Any]],
        supplements: list[dict[str, Any]],
        reviews: list[dict[str, Any]],
        ledger: list[dict[str, Any]],
        logs: list[dict[str, Any]],
        borehole_id: str = BOREHOLE_NO,
    ) -> dict[str, Any]:
        bh_logs = [r for r in logs if str(r.get("钻孔编号")) == str(borehole_id)]
        archived = [r for r in bh_logs if r.get("locked") or r.get("归档状态") == "已归档"]
        archived_total = round(sum(
            parse_depth(r.get("进尺数值_m", r.get("进尺深度"))) for r in archived
        ), 2)
        log_original_total = round(sum(
            parse_depth(r.get("进尺数值_m", r.get("进尺深度"))) for r in bh_logs
        ), 2)

        round_rows: list[dict[str, Any]] = []
        receipt_book_total = 0.0
        adoption_total = 0.0
        authoritative_extra = 0.0

        for pkg in packages:
            hno = pkg.get("交接号")
            for item in pkg.get("items", []):
                rn = int(item["round_no"])
                rcpts = [r for r in receipts
                         if str(r.get("原交接号")) == str(hno)
                         and int(r.get("回次序号", -1)) == rn]
                counted = [r for r in rcpts if r.get("counted") and r.get("接件状态") != "挂起待核"]
                receipt_total = round(sum(float(r.get("实际采用量_m") or 0) for r in counted), 2)
                active_ledger = [l for l in ledger
                                 if str(l.get("原交接号")) == str(hno)
                                 and int(l.get("回次序号", -1)) == rn
                                 and l.get("active", True)]
                ledger_total = round(sum(float(l.get("金额_m") or 0) for l in active_ledger), 2)
                sup = next((s for s in supplements
                            if str(s.get("原交接号")) == str(hno)
                            and int(s.get("回次序号", -1)) == rn), None)
                rvs = [v for v in reviews
                       if str(v.get("原交接号")) == str(hno)
                       and int(v.get("回次序号", -1)) == rn]
                effective = rvs[-1] if rvs else None

                if counted:
                    authoritative = float(counted[-1].get("实际采用量_m") or 0)
                    authority_basis = f"接件回执 {counted[-1].get('回执号')} 实收"
                elif sup and sup.get("verified"):
                    authoritative = float(sup.get("verified_depth_m") or sup.get("更正进尺_m") or 0)
                    authority_basis = f"已核补报 {sup.get('补报号')} 更正"
                else:
                    authoritative = float(item.get("depth_m") or 0)
                    authority_basis = "交接文件原报（尚未正式实收/采用）"

                receipt_book_total = round(receipt_book_total + receipt_total, 2)
                if effective:
                    adoption_total = round(adoption_total + float(effective.get("实际采用进尺_m") or 0), 2)
                authoritative_extra = round(authoritative_extra + authoritative, 2)

                round_rows.append({
                    "handover_no": hno,
                    "round_no": rn,
                    "round_label": item.get("round_label", f"第{rn}回次"),
                    "file_depth_m": item.get("depth_m"),
                    "file_status": item.get("file_status"),
                    "download_events": sum(
                        1 for e in pkg.get("events", [])
                        if e.get("round_no") == rn and e.get("kind") in ("download", "view")
                    ),
                    "receipts": [
                        {
                            "回执号": r.get("回执号"),
                            "接件状态": r.get("接件状态"),
                            "实收进尺_m": r.get("实收进尺_m"),
                            "实际采用量_m": r.get("实际采用量_m"),
                            "是否包含迟到异常": r.get("是否包含迟到异常"),
                            "签收时间": r.get("签收时间"),
                            "实际经办人": r.get("实际经办人"),
                            "counted": bool(r.get("counted")),
                        } for r in rcpts
                    ],
                    "receipt_total_m": receipt_total,
                    "ledger_total_m": ledger_total,
                    "ledger_count": len(active_ledger),
                    "supplement": None if not sup else {
                        "补报号": sup.get("补报号"),
                        "原报进尺_m": sup.get("原报进尺_m"),
                        "更正进尺_m": sup.get("更正进尺_m"),
                        "status": sup.get("status"),
                        "核清状态": sup.get("核清状态"),
                        "verified": bool(sup.get("verified")),
                        "verified_depth_m": sup.get("verified_depth_m"),
                    },
                    "effective_review": None if not effective else {
                        "复核号": effective.get("复核号"),
                        "采用来源": effective.get("采用来源"),
                        "采用来源说明": effective.get("采用来源说明"),
                        "实际采用进尺_m": effective.get("实际采用进尺_m"),
                        "复核人": effective.get("复核人"),
                        "复核时间": effective.get("复核时间"),
                    },
                    "authoritative_depth_m": authoritative,
                    "authority_basis": authority_basis,
                })

        return {
            "borehole_no": borehole_id,
            "archived_rounds": [
                {"id": r.get("id"), "round": r.get("回次序号"),
                 "钻进回次": r.get("钻进回次"), "进尺深度": r.get("进尺深度"),
                 "归档状态": r.get("归档状态")}
                for r in archived
            ],
            "archived_round_count": len(archived),
            "archived_total_m": archived_total,
            "drilling_log_original_total_m": log_original_total,
            "receipt_book_total_m": receipt_book_total,
            "review_adoption_total_m": adoption_total,
            "authoritative_total_m": round(archived_total + authoritative_extra, 2),
            "rounds": round_rows,
            "rule": "每笔接件按(原交接号,回次)唯一；台账每回执至多一条有效计数；"
                    "下载/查看事件不计入接件累计；已归档回次冻结不被补报覆盖。",
        }

    def cumulative(self, borehole_id: str = BOREHOLE_NO) -> dict[str, Any]:
        data = self.all_data()
        logs = store.rows("drilling_log")
        return self.build_cumulative(
            data[M_PACKAGE], data[M_RECEIPT], data[M_SUPPLEMENT],
            data[M_REVIEW], data[M_LEDGER], logs, borehole_id,
        )

    # ---- 交接包：导出 / 取回 / 下载 ----------------------------------------

    def create_package(self, payload: dict[str, Any]) -> dict[str, Any]:
        borehole_no = str(pick(payload, "钻孔编号", "borehole_id", "borehole_no", default="")).strip()
        shift = str(pick(payload, "班次", "shift", default="")).strip()
        out_handler = str(pick(payload, "原班经办人", "out_handler", default="")).strip()
        if not borehole_no:
            return fail("missing_borehole", "缺少必填字段：钻孔编号")
        if not shift:
            return fail("missing_shift", "缺少必填字段：班次")
        if not out_handler:
            return fail("missing_out_handler", "缺少必填字段：原班经办人")

        borehole = next((b for b in store.rows("borehole_record")
                         if str(b.get("钻孔编号")) == borehole_no), None)
        if borehole is None:
            return fail("borehole_not_found", f"钻孔 {borehole_no} 不存在，无法导出交接包")
        project_name = borehole.get("所属项目", "")

        key = str(pick(payload, "idempotency_key", "幂等键", default="") or "").strip()
        with db_tx() as db:
            packages = load_rows(db, M_PACKAGE)
            if key:
                dup = next((p for p in packages if p.get("idempotency_key") == key), None)
                if dup:
                    return ok("交接包重复提交，按幂等键返回原交接包", duplicated=True, package=dup)

            handover_no = str(pick(payload, "handover_no", "交接号", default="") or "").strip()
            if not handover_no:
                same_day = [p for p in packages
                            if str(p.get("钻孔编号")) == borehole_no
                            and str(p.get("发出时间", "")).startswith(datetime.now().strftime("%Y-%m-%d"))]
                handover_no = f"HJ-{borehole_no.replace('-', '')}-{datetime.now():%Y%m%d}-{len(same_day) + 1:02d}"
            if self._find_package(packages, handover_no) is not None:
                return fail("handover_no_exists", f"原交接号 {handover_no} 已存在，请按原号查询或恢复")

            raw_rounds = payload.get("rounds")
            if not isinstance(raw_rounds, list) or not raw_rounds:
                rn = parse_round_no(pick(payload, "round_no", "钻进回次", default=ROUND_NO)) or ROUND_NO
                depth = parse_depth(pick(payload, "depth_m", "进尺深度", "进尺", default=OLD_DEPTH))
                raw_rounds = [{
                    "round_no": rn,
                    "depth_m": depth,
                    "core_recovery": pick(payload, "岩芯采取率", default=""),
                    "note": pick(payload, "备注", "note", default=""),
                }]

            # 借用防护：新包不得复用已送达/已收件的旧文件
            reuse_id = str(pick(payload, "reuse_file_id", "source_file_id", "借用文件编号", default="") or "").strip()
            reuse_hno = str(pick(payload, "reuse_handover_no", "source_handover_no", default="") or "").strip()
            if reuse_id or reuse_hno:
                for old_pkg in packages:
                    for old_item in old_pkg.get("items", []):
                        if (reuse_id and old_item.get("file_id") == reuse_id) or (
                            reuse_hno and old_pkg.get("交接号") == reuse_hno
                            and (not reuse_id or old_item.get("file_id") == reuse_id)
                        ):
                            return fail(
                                "file_already_received",
                                f"文件 {old_item.get('file_id')} 已属于交接包 {old_pkg.get('交接号')} "
                                f"第{old_item.get('round_no')}回次且已完整收进接班台，"
                                "新开的交接不能借用这份文件，请为新回次重新导出交接材料",
                                reused_file_id=old_item.get("file_id"),
                                original_handover_no=old_pkg.get("交接号"),
                            )

            items: list[dict[str, Any]] = []
            for idx, rr in enumerate(raw_rounds, start=1):
                rn = parse_round_no(rr.get("round_no", rr.get("钻进回次"))) or (ROUND_NO + idx - 1)
                depth = parse_depth(rr.get("depth_m", rr.get("进尺深度", rr.get("进尺"))))
                # 同一回次已有在途交接包时禁止重复开包
                for old_pkg in packages:
                    if any(int(it.get("round_no", -1)) == rn for it in old_pkg.get("items", [])):
                        return fail(
                            "round_already_in_handover",
                            f"第{rn}回次已在交接包 {old_pkg.get('交接号')} 中交接，"
                            "不能为同一回次重复开交接；请按原交接号接件或复核",
                            existing_handover_no=old_pkg.get("交接号"),
                        )
                file_id = f"F-{borehole_no.replace('-', '')}-R{rn}-{compact_now()}-{idx}"
                file_name = f"{borehole_no}_第{rn}回次_钻进交接件_{depth:.1f}m.txt"
                content = self._build_file_text(
                    handover_no, borehole_no, project_name, shift, out_handler,
                    str(pick(payload, "接班经办人", "in_handler", default=IN_HANDLER_DEFAULT)),
                    file_id, rn, depth, str(rr.get("core_recovery") or rr.get("岩芯采取率") or ""),
                )
                items.append({
                    "round_no": rn,
                    "round_label": f"第{rn}回次",
                    "depth_m": depth,
                    "core_recovery": rr.get("core_recovery", ""),
                    "file_id": file_id,
                    "file_name": file_name,
                    "media_type": "text/plain; charset=utf-8",
                    "content": content,
                    "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                    "file_status": "已发出",
                    "desk_received": False,
                    "desk_received_at": None,
                    "receipt_no": None,
                    "receipt_status": "未实收",
                    "supplement_no": None,
                    "supplement_status": None,
                    "review_no": None,
                    "adoption_source": None,
                    "adopted_depth_m": None,
                    "note": rr.get("note", ""),
                })

            new_id = next_id(packages)
            ts = now_text()
            package = {
                "id": new_id,
                "status": "已发出",
                "pending": True,
                "abnormal": False,
                "idempotency_key": key or None,
                "交接号": handover_no,
                "钻孔编号": borehole_no,
                "班次": shift,
                "原班经办人": out_handler,
                "接班经办人": str(pick(payload, "接班经办人", "in_handler", default=IN_HANDLER_DEFAULT)),
                "回次数": len(items),
                "交接状态": "已发出",
                "发出时间": ts,
                "备注说明": str(pick(payload, "备注说明", "remark", default="原班导出本班钻进交接包")),
                "工程名称": project_name,
                "原班班组": str(pick(payload, "原班班组", default="原班班组")),
                "接班班组": str(pick(payload, "接班班组", default="接班班组")),
                "导出时间": ts,
                "文件总数": len(items),
                "已接件回次": 0,
                "items": items,
                "events": [{
                    "event_no": f"EV-{new_id}-0",
                    "at": ts,
                    "kind": "export",
                    "actor": out_handler,
                    "round_no": items[0]["round_no"],
                    "file_id": items[0]["file_id"],
                    "message": f"原班导出交接包，含 {len(items)} 个回次交接文件",
                }],
            }
            packages.append(package)
            save_rows(db, M_PACKAGE, packages)
            return ok(f"交接包 {handover_no} 已导出并发出", package=package)

    @staticmethod
    def _build_file_text(handover_no, borehole_no, project_name, shift, out_handler,
                         in_handler, file_id, round_no, depth, recovery) -> str:
        return (
            "============================================================\n"
            "岩土勘察班组钻进交接文件（回次交接单）\n"
            "============================================================\n"
            f"交接号：{handover_no}\n"
            f"钻孔编号：{borehole_no}\n"
            f"工程名称：{project_name}\n"
            f"班次：{shift}\n"
            f"原班经办人：{out_handler}\n"
            f"接班经办人：{in_handler}\n"
            f"文件编号：{file_id}\n"
            f"回次：第{round_no}回次\n"
            f"交接进尺：{depth:.1f} m\n"
            f"岩芯采取率：{recovery or '—'}\n"
            f"生成时间：{now_text()}\n"
            "说明：下载/查看仅表示文件送达，不构成接班人正式签收；\n"
            "      正式接件以接件簿回执（按原交接号登记）为准。\n"
            "============================================================\n"
        )

    def download_file(self, handover_no: str, round_no: int) -> dict[str, Any] | None:
        """取文件并登记下载/查看事件（不产生接件、不推进累计）。"""
        with db_tx() as db:
            packages = load_rows(db, M_PACKAGE)
            pkg = self._find_package(packages, handover_no)
            if pkg is None:
                return None
            item = self._find_item(pkg, round_no)
            if item is None:
                return None
            ts = now_text()
            pkg.setdefault("events", []).append({
                "event_no": f"EV-DL-{compact_now()}-{len(pkg['events']) + 1}",
                "at": ts,
                "kind": "download",
                "actor": "接班台",
                "round_no": round_no,
                "file_id": item["file_id"],
                "message": f"按原交接号下载 {item['file_name']}（下载事件，不等于签收）",
            })
            item["file_status"] = "已送达" if item.get("file_status") == "已发出" else item.get("file_status")
            item["desk_received"] = True
            item["desk_received_at"] = item.get("desk_received_at") or ts
            save_rows(db, M_PACKAGE, packages)
            return {
                "file_name": item["file_name"],
                "content": item["content"],
                "media_type": item.get("media_type", "text/plain; charset=utf-8"),
                "sha256": item.get("sha256"),
                "handover_no": handover_no,
                "round_no": round_no,
            }

    # ---- 接班台：领用核对 / 登记接件 / 挂起 / 确认 -------------------------

    def eligibility(self, handover_no: str, round_no: int) -> dict[str, Any]:
        pkg = self.get_package(handover_no)
        if pkg is None:
            return fail("handover_not_found", f"交接号 {handover_no} 不存在")
        item = self._find_item(pkg, round_no)
        if item is None:
            return fail("round_not_in_package", f"交接包 {handover_no} 不含第{round_no}回次")
        sup = self._find_supplement(self.list_supplements(), handover_no, round_no)
        receipt = self.receipt_by_handover(handover_no, round_no)

        blockers: list[str] = []
        warnings: list[str] = []
        can_register = True
        can_use_now = False
        verdict = ""

        if receipt:
            can_use_now = bool(receipt.get("counted")) and receipt.get("接件状态") != "挂起待核"
            verdict = (
                f"该回次已有正式回执 {receipt.get('回执号')}（{receipt.get('接件状态')}），"
                f"实际采用 {receipt.get('实际采用量_m')}m；重复登记不会再次计数"
            )
        elif sup and not sup.get("verified"):
            warnings.append(
                f"原班补报 {sup.get('补报号')} 已受理但尚未核清：更正 {sup.get('更正进尺_m')}m "
                f"与旧文件 {item.get('depth_m')}m 存在差异，异常说明：{sup.get('异常说明', '')[:40]}…"
            )
            can_use_now = True  # 现场已确认旧文件可用时，可按14米当场受理（须注明迟到异常未计入）
            verdict = ("可按旧文件 14.0m 当场受理并注明迟到异常尚未计入；"
                       "也可挂起第12回次，待13.5m核清后再接件")
        elif sup and sup.get("verified"):
            can_use_now = True
            verdict = f"13.5m 更正已核清，且尚无正式接件：可由地层复核以已核补报作为首次采用"
        else:
            can_use_now = True
            verdict = f"交接文件 {item.get('depth_m')}m 已送达，可按实际收到回次登记接件"

        return ok(
            "领用核对完成",
            handover_no=handover_no,
            round_no=round_no,
            round_label=item.get("round_label"),
            file_available=bool(item.get("content")),
            file_depth_m=item.get("depth_m"),
            file_status=item.get("file_status"),
            desk_received=bool(item.get("desk_received")),
            receipt=receipt,
            supplement=sup,
            can_register=can_register,
            can_use_now=can_use_now,
            blockers=blockers,
            warnings=warnings,
            verdict=verdict,
        )

    def register_receipt(self, payload: dict[str, Any]) -> dict[str, Any]:
        handover_no = str(pick(payload, "handover_no", "原交接号", default="") or "").strip()
        round_no = parse_round_no(pick(payload, "round_no", "钻进回次", "回次", default=ROUND_NO))
        if not handover_no:
            return fail("missing_handover_no", "缺少原交接号 handover_no")
        if round_no is None:
            return fail("missing_round", "缺少回次 round_no")

        key = str(pick(payload, "idempotency_key", "幂等键", default="") or "").strip()
        mode = str(pick(payload, "mode", "接件方式", default="sign") or "sign").strip()
        if mode not in ("sign", "suspend"):
            mode = "sign"

        with db_tx() as db:
            packages = load_rows(db, M_PACKAGE)
            receipts = load_rows(db, M_RECEIPT)
            supplements = load_rows(db, M_SUPPLEMENT)
            ledger = load_rows(db, M_LEDGER)

            pkg = self._find_package(packages, handover_no)
            if pkg is None:
                return fail("handover_not_found", f"原交接号 {handover_no} 不存在，无法登记接件")
            item = self._find_item(pkg, round_no)
            if item is None:
                return fail("round_not_in_package",
                            f"交接包 {handover_no} 中找不到第{round_no}回次，不能登记接件")
            sup = self._find_supplement(supplements, handover_no, round_no)

            # ---- 幂等：先按幂等键，再按自然键（原交接号+回次） ----
            existing = None
            if key:
                existing = next((r for r in receipts if r.get("idempotency_key") == key), None)
            natural = next((r for r in receipts
                            if str(r.get("原交接号")) == handover_no
                            and int(r.get("回次序号", -1)) == round_no), None)
            if existing is None:
                existing = natural
            if existing is not None:
                cumulative = self.build_cumulative(
                    packages, receipts, supplements, load_rows(db, M_REVIEW), ledger,
                    load_rows(db, "drilling_log"), pkg.get("钻孔编号", BOREHOLE_NO),
                )
                return ok(
                    "接件重复提交：已按原交接号恢复原接件回执，同一回次进尺只计一次，累计未重复推进",
                    duplicated=True,
                    idempotent=True,
                    receipt=existing,
                    cumulative=cumulative,
                )

            received = parse_depth(pick(payload, "received_depth_m", "实收进尺", "实收进尺_m",
                                        default=item.get("depth_m")))
            used = parse_depth(pick(payload, "used_depth_m", "actual_used_depth_m",
                                   "实际采用量", "实际用到的量", "采用进尺", default=received))
            if received <= 0 or used <= 0:
                return fail("bad_depth", "实收进尺与实际采用量必须大于 0")
            includes_late = bool(pick(payload, "includes_late_anomaly", "是否包含迟到异常",
                                      "包含迟到异常", default=False))
            handler = str(pick(payload, "handler", "实际经办人", "经办人",
                               default=pkg.get("接班经办人") or IN_HANDLER_DEFAULT) or "").strip()
            if not handler:
                return fail("missing_handler", "缺少实际经办人")
            signed_at = str(pick(payload, "signed_at", "签收时间", default="") or "").strip() or now_text()
            note = str(pick(payload, "note", "备注", "备注说明", default="") or "").strip()

            pending_correction = bool(sup and not sup.get("verified"))
            if mode == "sign" and pending_correction and not includes_late:
                ack = bool(pick(payload, "acknowledge_late_anomaly", "确认迟到异常未计入",
                                 default=False)) or ("迟到异常" in note and "未计入" in note)
                if not ack:
                    note = (note + "；" if note else "") + \
                           "现场确认原14米文件可用于本次交接，按14米受理；迟到异常（13.5米更正）尚未核清，未计入本笔接件"
                else:
                    note = note or "按原14米文件受理，迟到异常尚未计入"

            is_suspend = mode == "suspend"
            receipt_no = f"JS-{datetime.now():%Y%m%d}-{next_id(receipts):03d}"
            receipt = {
                "id": next_id(receipts),
                "status": "挂起待核" if is_suspend else "已登记",
                "pending": is_suspend,
                "abnormal": pending_correction,
                "回执号": receipt_no,
                "idempotency_key": key or f"NAT-{handover_no}-R{round_no}",
                "原交接号": handover_no,
                "交接包id": pkg.get("id"),
                "钻孔编号": pkg.get("钻孔编号"),
                "班次": pkg.get("班次"),
                "原班经办人": pkg.get("原班经办人"),
                "钻进回次": item.get("round_label", ROUND_LABEL),
                "回次序号": round_no,
                "文件编号": item.get("file_id"),
                "实收进尺_m": received,
                "实收进尺": f"{received:.1f}m",
                "实际采用量_m": used,
                "实际采用量": f"{used:.1f}m",
                "是否包含迟到异常": includes_late,
                "迟到异常说明": (sup.get("异常说明") if sup else None),
                "签收时间": signed_at,
                "实际经办人": handler,
                "登记时间": now_text(),
                "接件状态": "挂起待核" if is_suspend else "已登记",
                "mode": mode,
                "counted": not is_suspend,
                "can_use": not is_suspend,
                "propagated_to_log": False,
                "propagated_to_stratum": False,
                "review_no": None,
                "history": [{
                    "at": now_text(),
                    "action": "挂起接件" if is_suspend else "正式签收",
                    "actor": handler,
                    "detail": ("接班人挂起第%d回次，等待原班核清13.5米更正后再接件" % round_no)
                              if is_suspend
                              else f"按原交接号登记实收 {received:.1f}m，实际采用 {used:.1f}m，"
                                   f"包含迟到异常={includes_late}",
                }],
                "备注说明": note,
            }
            receipts.append(receipt)

            if not is_suspend:
                ledger.append({
                    "id": next_id(ledger),
                    "status": "有效",
                    "台账号": f"LZ-{datetime.now():%Y%m%d}-{next_id(ledger):03d}",
                    "回执号": receipt_no,
                    "原交接号": handover_no,
                    "钻孔编号": pkg.get("钻孔编号"),
                    "回次序号": round_no,
                    "钻进回次": receipt["钻进回次"],
                    "金额_m": used,
                    "计数次数": 1,
                    "来源": "接件回执",
                    "active": True,
                    "登记时间": now_text(),
                })

            # 回写交接包回次项（仅状态关联，不自动向钻探日志/地层复核推进确认）
            item["receipt_no"] = receipt_no
            item["receipt_status"] = receipt["接件状态"]
            pkg["接班经办人"] = handler
            pkg["events"].append({
                "event_no": f"EV-RC-{compact_now()}-{receipt['id']}",
                "at": now_text(),
                "kind": "receipt_suspend" if is_suspend else "receipt_sign",
                "actor": handler,
                "round_no": round_no,
                "file_id": item.get("file_id"),
                "receipt_no": receipt_no,
                "message": ("接班台挂起第%d回次正式接件，等待13.5米核清" % round_no)
                           if is_suspend
                           else f"接班台按原交接号登记第{round_no}回次正式签收：实收{received:.1f}m/"
                                f"采用{used:.1f}m，经办人{handler}；确认传播暂停，待地层复核取用",
            })
            received_rounds = [it for it in pkg["items"] if it.get("receipt_no")
                               and it.get("receipt_status") != "挂起待核"]
            pkg["已接件回次"] = len(received_rounds)
            if len(received_rounds) == len(pkg["items"]):
                pkg["status"] = "已接件"
                pkg["交接状态"] = "已接件"
                pkg["pending"] = False
            save_rows(db, M_RECEIPT, receipts)
            save_rows(db, M_LEDGER, ledger)
            save_rows(db, M_PACKAGE, packages)

            cumulative = self.build_cumulative(
                packages, receipts, supplements, load_rows(db, M_REVIEW), ledger,
                load_rows(db, "drilling_log"), pkg.get("钻孔编号", BOREHOLE_NO),
            )
            message = (
                f"第{round_no}回次正式签收已记入接件簿（回执 {receipt_no}）："
                f"实收 {received:.1f}m、实际采用 {used:.1f}m、签收时间 {signed_at}、经办人 {handler}。"
                "已暂停向钻探日志与地层复核传播确认，可在地层划分凭该回执提交复核。"
                if not is_suspend else
                f"第{round_no}回次已在接班台挂起（回执 {receipt_no}），暂不计入累计、不可领用；"
                "待原班核准13.5米更正后，按同一回执确认即可继续。"
            )
            return ok(message, receipt=receipt, duplicated=False, cumulative=cumulative,
                      eligibility=self._eligibility_from_tx(pkg, item, sup, receipt))

    @staticmethod
    def _eligibility_from_tx(pkg: dict, item: dict, sup: dict | None,
                             receipt: dict | None) -> dict[str, Any]:
        return {
            "handover_no": pkg.get("交接号"),
            "round_no": item.get("round_no"),
            "can_use_now": bool(receipt and receipt.get("counted")),
            "receipt_status": receipt.get("接件状态") if receipt else None,
            "supplement_verified": bool(sup and sup.get("verified")),
            "supplement_pending": bool(sup and not sup.get("verified")),
        }

    def suspend_receipt(self, receipt_no: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        with db_tx() as db:
            receipts = load_rows(db, M_RECEIPT)
            ledger = load_rows(db, M_LEDGER)
            packages = load_rows(db, M_PACKAGE)
            receipt = next((r for r in receipts if str(r.get("回执号")) == str(receipt_no)), None)
            if receipt is None:
                return fail("receipt_not_found", f"回执 {receipt_no} 不存在")
            if receipt.get("review_no") or receipt.get("接件状态") == "已采用":
                return fail(
                    "receipt_already_adopted",
                    f"回执 {receipt_no} 已被复核 {receipt.get('review_no') or ''} 采用，"
                    "采用量以该复核记录的快照为准，不能再改写；如需改用 13.5 米口径，"
                    "请在重置后的「仅下载+已核补报」状态由补报首次采用，或走挂起→核清→确认路线",
                    receipt=receipt,
                )
            if receipt.get("接件状态") == "挂起待核":
                return ok("该回执已处于挂起状态，按原号返回", duplicated=True, receipt=receipt)
            receipt["接件状态"] = "挂起待核"
            receipt["status"] = "挂起待核"
            receipt["pending"] = True
            receipt["counted"] = False
            receipt["can_use"] = False
            receipt.setdefault("history", []).append({
                "at": now_text(), "action": "挂起",
                "actor": pick(payload, "handler", "实际经办人", default=receipt.get("实际经办人")),
                "detail": str(pick(payload, "note", "备注", default="等待原班核清13.5米更正")),
            })
            for l in ledger:
                if l.get("回执号") == receipt["回执号"]:
                    l["active"] = False
                    l["status"] = "挂起不计"
            for pkg in packages:
                if pkg.get("交接号") == receipt.get("原交接号"):
                    item = self._find_item(pkg, int(receipt["回次序号"]))
                    if item:
                        item["receipt_status"] = "挂起待核"
                    pkg["events"].append({"event_no": f"EV-SP-{compact_now()}", "at": now_text(),
                                          "kind": "receipt_suspend", "actor": receipt.get("实际经办人"),
                                          "round_no": receipt.get("回次序号"),
                                          "message": f"回执 {receipt['回执号']} 挂起"})
            save_rows(db, M_RECEIPT, receipts)
            save_rows(db, M_LEDGER, ledger)
            save_rows(db, M_PACKAGE, packages)
            return ok(f"回执 {receipt_no} 已挂起，该回次累计暂不计入", receipt=receipt)

    def confirm_receipt(self, receipt_no: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """13.5 核清后重投确认：同一回执、同一台账行更新金额，绝不新增接件。"""
        payload = payload or {}
        with db_tx() as db:
            receipts = load_rows(db, M_RECEIPT)
            ledger = load_rows(db, M_LEDGER)
            packages = load_rows(db, M_PACKAGE)
            supplements = load_rows(db, M_SUPPLEMENT)
            receipt = next((r for r in receipts if str(r.get("回执号")) == str(receipt_no)), None)
            if receipt is None:
                return fail("receipt_not_found", f"回执 {receipt_no} 不存在")
            if receipt.get("review_no") or receipt.get("接件状态") == "已采用":
                return fail(
                    "receipt_already_adopted",
                    f"回执 {receipt_no} 已被复核采用（{receipt.get('review_no') or '已有复核记录'}），"
                    "不能再更改用量；复核写明的采用口径保持不变",
                    receipt=receipt,
                )
            sup = self._find_supplement(supplements, receipt.get("原交接号"), int(receipt["回次序号"]))
            new_used = parse_depth(pick(payload, "used_depth_m", "实际采用量", "采用进尺", default=None))
            if new_used <= 0:
                if sup and sup.get("verified"):
                    new_used = float(sup.get("verified_depth_m") or sup.get("更正进尺_m"))
                else:
                    return fail("missing_used_depth",
                                "请提供核清后的实际采用量，或先核准13.5米补报")
            includes = bool(pick(payload, "includes_late_anomaly", "是否包含迟到异常",
                                 default=receipt.get("是否包含迟到异常", False)))
            old_used = receipt.get("实际采用量_m")
            receipt["实收进尺_m"] = receipt.get("实收进尺_m", old_used)
            receipt["实际采用量_m"] = new_used
            receipt["实际采用量"] = f"{new_used:.1f}m"
            receipt["是否包含迟到异常"] = includes
            receipt["接件状态"] = "已登记"
            receipt["status"] = "已登记"
            receipt["pending"] = False
            receipt["abnormal"] = False
            receipt["counted"] = True
            receipt["can_use"] = True
            receipt.setdefault("history", []).append({
                "at": now_text(), "action": "核清后确认",
                "actor": pick(payload, "handler", "实际经办人", default=receipt.get("实际经办人")),
                "detail": f"实际采用量由 {old_used}m 确认为 {new_used:.1f}m"
                          f"（补报 {sup.get('补报号') if sup else '—'} 已核清）；同一回执只计一次",
            })
            ledger_row = next((l for l in ledger if l.get("回执号") == receipt["回执号"]), None)
            if ledger_row is None:
                ledger.append({
                    "id": next_id(ledger), "status": "有效",
                    "台账号": f"LZ-{datetime.now():%Y%m%d}-{next_id(ledger):03d}",
                    "回执号": receipt["回执号"], "原交接号": receipt["原交接号"],
                    "钻孔编号": receipt.get("钻孔编号"), "回次序号": receipt["回次序号"],
                    "钻进回次": receipt.get("钻进回次"), "金额_m": new_used, "计数次数": 1,
                    "来源": "接件回执（核清确认）", "active": True, "登记时间": now_text(),
                })
            else:
                ledger_row["金额_m"] = new_used
                ledger_row["active"] = True
                ledger_row["status"] = "有效"
                ledger_row["来源"] = "接件回执（核清确认）"
            for pkg in packages:
                if pkg.get("交接号") == receipt.get("原交接号"):
                    item = self._find_item(pkg, int(receipt["回次序号"]))
                    if item:
                        item["receipt_status"] = "已登记"
                    pkg["events"].append({"event_no": f"EV-CF-{compact_now()}", "at": now_text(),
                                          "kind": "receipt_confirm", "actor": receipt.get("实际经办人"),
                                          "round_no": receipt.get("回次序号"),
                                          "message": f"回执 {receipt['回执号']} 核清后确认采用 {new_used:.1f}m（不新增接件）"})
            save_rows(db, M_RECEIPT, receipts)
            save_rows(db, M_LEDGER, ledger)
            save_rows(db, M_PACKAGE, packages)
            return ok(f"回执 {receipt_no} 已按核清结果确认采用 {new_used:.1f}m；"
                      "接件仍只有一笔，累计只计一次", receipt=receipt)

    # ---- 原班补报 -----------------------------------------------------------

    def create_supplement(self, payload: dict[str, Any]) -> dict[str, Any]:
        handover_no = str(pick(payload, "handover_no", "原交接号", default="") or "").strip()
        round_no = parse_round_no(pick(payload, "round_no", "钻进回次", default=ROUND_NO))
        corrected = parse_depth(pick(payload, "corrected_depth_m", "更正进尺", "更正进尺_m",
                                      default=None))
        anomaly = str(pick(payload, "anomaly", "异常说明", "note", default="") or "").strip()
        if not handover_no or round_no is None:
            return fail("missing_ref", "缺少原交接号与回次")
        if corrected <= 0:
            return fail("bad_corrected", "缺少有效的更正进尺")
        if not anomaly:
            return fail("missing_anomaly", "补报更正必须附异常说明")
        with db_tx() as db:
            packages = load_rows(db, M_PACKAGE)
            sups = load_rows(db, M_SUPPLEMENT)
            pkg = self._find_package(packages, handover_no)
            if pkg is None:
                return fail("handover_not_found", f"原交接号 {handover_no} 不存在")
            item = self._find_item(pkg, round_no)
            if item is None:
                return fail("round_not_in_package", f"交接包 {handover_no} 不含第{round_no}回次")
            if self._find_supplement(sups, handover_no, round_no):
                return fail("supplement_exists", "该回次已有补报单，请在原补报上受理/核准")
            no = str(pick(payload, "supplement_no", "补报号",
                          default=f"SUP-{pkg.get('钻孔编号')}-R{round_no}-{next_id(sups) + 1:02d}"))
            sup = {
                "id": next_id(sups), "status": "已补报", "pending": True, "abnormal": True,
                "补报号": no, "原交接号": handover_no, "交接包id": pkg.get("id"),
                "钻孔编号": pkg.get("钻孔编号"), "班次": pkg.get("班次"),
                "钻进回次": item.get("round_label"), "回次序号": round_no,
                "原报进尺_m": item.get("depth_m"),
                "原报进尺": f"{float(item.get('depth_m') or 0):.1f}m",
                "更正进尺_m": corrected, "更正进尺": f"{corrected:.1f}m",
                "差异_m": round(float(item.get("depth_m") or 0) - corrected, 2),
                "异常说明": anomaly,
                "异常类型": str(pick(payload, "anomaly_type", "异常类型", default="进尺更正")),
                "补报人": str(pick(payload, "reporter", "补报人", default=pkg.get("原班经办人") or OUT_HANDLER)),
                "补报时间": now_text(),
                "受理状态": "待受理", "受理人": None, "受理时间": None,
                "核清状态": "待核清", "verified": False, "verified_depth_m": None,
                "核清人": None, "核清时间": None, "核清意见": None,
                "备注说明": str(pick(payload, "备注说明", "remark", default="")),
            }
            sups.append(sup)
            item["supplement_no"] = no
            item["supplement_status"] = "已补报待受理"
            pkg["events"].append({"event_no": f"EV-SUP-{compact_now()}", "at": now_text(),
                                  "kind": "supplement_create", "actor": sup["补报人"],
                                  "round_no": round_no, "supplement_no": no,
                                  "message": f"原班补报：{item.get('depth_m')}m 更正为 {corrected}m，附异常说明"})
            save_rows(db, M_SUPPLEMENT, sups)
            save_rows(db, M_PACKAGE, packages)
            return ok(f"补报 {no} 已提交，等待接班台受理", supplement=sup)

    def accept_supplement(self, supplement_no: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        with db_tx() as db:
            sups = load_rows(db, M_SUPPLEMENT)
            packages = load_rows(db, M_PACKAGE)
            sup = next((s for s in sups if str(s.get("补报号")) == str(supplement_no)), None)
            if sup is None:
                return fail("supplement_not_found", f"补报单 {supplement_no} 不存在")
            if sup.get("status") in ("已受理", "已核清"):
                return ok("补报已受理，按原单返回", duplicated=True, supplement=sup)
            sup["status"] = "已受理"
            sup["受理状态"] = "已受理"
            sup["受理人"] = str(pick(payload, "acceptor", "受理人", default=IN_HANDLER_DEFAULT))
            sup["受理时间"] = now_text()
            sup["备注说明"] = (sup.get("备注说明") or "") + "；补报已经受理，仍待原班核清"
            for pkg in packages:
                if pkg.get("交接号") == sup.get("原交接号"):
                    item = self._find_item(pkg, int(sup["回次序号"]))
                    if item:
                        item["supplement_status"] = "已受理待核清"
                    pkg["events"].append({"event_no": f"EV-AC-{compact_now()}", "at": now_text(),
                                          "kind": "supplement_accept", "actor": sup["受理人"],
                                          "round_no": sup["回次序号"], "supplement_no": sup["补报号"],
                                          "message": f"补报 {sup['补报号']} 已受理，待原班核清"})
            save_rows(db, M_SUPPLEMENT, sups)
            save_rows(db, M_PACKAGE, packages)
            return ok(f"补报 {supplement_no} 已受理；第{sup['回次序号']}回次仍待原班核清", supplement=sup)

    def verify_supplement(self, supplement_no: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """原班核准 13.5 米更正。幂等：已核清则原样返回。"""
        payload = payload or {}
        with db_tx() as db:
            sups = load_rows(db, M_SUPPLEMENT)
            packages = load_rows(db, M_PACKAGE)
            logs = load_rows(db, "drilling_log")
            sup = next((s for s in sups if str(s.get("补报号")) == str(supplement_no)), None)
            if sup is None:
                return fail("supplement_not_found", f"补报单 {supplement_no} 不存在")
            if sup.get("verified") or sup.get("status") == "已核清":
                return ok("13.5 米更正此前已核清，按原核准结果返回（不重复变更）",
                         duplicated=True, supplement=sup)
            verifier = str(pick(payload, "verifier", "核清人", "核准人",
                                default=sup.get("补报人") or OUT_HANDLER))
            opinion = str(pick(payload, "opinion", "核清意见", "核准意见", "note",
                               default="经原班复核异常说明与现场量测记录，同意按13.5m核清"))
            verified_depth = parse_depth(pick(payload, "verified_depth_m", "核准进尺",
                                              default=sup.get("更正进尺_m")))
            sup["status"] = "已核清"
            sup["pending"] = False
            sup["abnormal"] = False
            sup["核清状态"] = "已核清"
            sup["verified"] = True
            sup["verified_depth_m"] = verified_depth
            sup["核清人"] = verifier
            sup["核清时间"] = now_text()
            sup["核清意见"] = opinion
            # 只在第12回次日志上挂核准关联，绝不改写/覆盖任何回次的原始进尺，
            # 更不动第1~11回次等已归档行。
            for log in logs:
                if str(log.get("钻孔编号")) == sup.get("钻孔编号") and int(log.get("回次序号", -1)) == int(sup["回次序号"]):
                    log["关联补报号"] = sup["补报号"]
                    log["核准进尺_m"] = verified_depth
                    log["核清状态"] = "已核清"
                    break
            for pkg in packages:
                if pkg.get("交接号") == sup.get("原交接号"):
                    item = self._find_item(pkg, int(sup["回次序号"]))
                    if item:
                        item["supplement_status"] = "已核清"
                    pkg["abnormal"] = False
                    pkg["events"].append({"event_no": f"EV-VF-{compact_now()}", "at": now_text(),
                                          "kind": "supplement_verify", "actor": verifier,
                                          "round_no": sup["回次序号"], "supplement_no": sup["补报号"],
                                          "message": f"原班核准第{sup['回次序号']}回次更正进尺 {verified_depth:.1f}m"})
            save_rows(db, M_SUPPLEMENT, sups)
            save_rows(db, M_PACKAGE, packages)
            save_rows(db, "drilling_log", logs)
            return ok(f"原班已核准 {supplement_no}：第{sup['回次序号']}回次更正进尺 {verified_depth:.1f}m；"
                      "已归档的其他回次保持不动", supplement=sup)

    def reject_supplement(self, supplement_no: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        with db_tx() as db:
            sups = load_rows(db, M_SUPPLEMENT)
            sup = next((s for s in sups if str(s.get("补报号")) == str(supplement_no)), None)
            if sup is None:
                return fail("supplement_not_found", f"补报单 {supplement_no} 不存在")
            sup["status"] = "已驳回"
            sup["pending"] = False
            sup["核清状态"] = "已驳回"
            sup["核清人"] = str(pick(payload, "verifier", "核清人", default=OUT_HANDLER))
            sup["核清时间"] = now_text()
            sup["核清意见"] = str(pick(payload, "opinion", "note", default="更正依据不足，驳回"))
            save_rows(db, M_SUPPLEMENT, sups)
            return ok(f"补报 {supplement_no} 已驳回", supplement=sup)

    # ---- 地层复核提交 -------------------------------------------------------

    def submit_stratum_review(self, payload: dict[str, Any]) -> dict[str, Any]:
        handover_no = str(pick(payload, "handover_no", "原交接号", default=HANDOVER_NO) or "").strip()
        round_no = parse_round_no(pick(payload, "round_no", "钻进回次", default=ROUND_NO)) or ROUND_NO
        source = str(pick(payload, "source", "采用来源", default="auto") or "auto").strip()
        reviewer = str(pick(payload, "reviewer", "复核人", "记录人", default=RECORDER)).strip()
        note = str(pick(payload, "note", "备注", "复核说明", default="") or "").strip()
        idem_key = str(pick(payload, "idempotency_key", "幂等键", default="") or "").strip()
        stratum_ref = pick(payload, "stratum_id", "层序id", default=None)
        stratum_no = str(pick(payload, "stratum_no", "层序编号", default="") or "").strip()

        with db_tx() as db:
            packages = load_rows(db, M_PACKAGE)
            receipts = load_rows(db, M_RECEIPT)
            supplements = load_rows(db, M_SUPPLEMENT)
            reviews = load_rows(db, M_REVIEW)
            strata = load_rows(db, "stratum_layer")
            logs = load_rows(db, "drilling_log")

            if idem_key:
                dup = next((v for v in reviews if v.get("idempotency_key") == idem_key), None)
                if dup:
                    return ok("地层复核重复提交，按幂等键返回原复核记录", duplicated=True, review=dup)

            pkg = self._find_package(packages, handover_no)
            if pkg is None:
                return fail("handover_not_found", f"原交接号 {handover_no} 不存在；复核必须关联原交接请求")
            item = self._find_item(pkg, round_no)
            if item is None:
                return fail("round_not_in_package", f"交接包 {handover_no} 不含第{round_no}回次")
            receipt = next((r for r in receipts
                             if str(r.get("原交接号")) == handover_no
                             and int(r.get("回次序号", -1)) == round_no), None)
            sup = self._find_supplement(supplements, handover_no, round_no)

            # 定位地层记录
            stratum = None
            if stratum_ref is not None:
                stratum = next((s for s in strata if int(s.get("id", -1)) == int(stratum_ref)), None)
            if stratum is None and stratum_no:
                stratum = next((s for s in strata if str(s.get("层序编号")) == stratum_no), None)
            if stratum is None:
                stratum = next((s for s in strata
                                if str(s.get("所属钻孔")) == pkg.get("钻孔编号")
                                and int(s.get("回次序号", -1) or -1) == round_no), None)
            if stratum is None:
                stratum = next((s for s in strata if str(s.get("所属钻孔")) == pkg.get("钻孔编号")), None)
            if stratum is None:
                return fail("stratum_not_found", f"钻孔 {pkg.get('钻孔编号')} 下没有可提交复核的地层记录")

            # ---- 按来源取实际进尺（核心不变量） ----
            adopted: float
            source_label: str
            used_receipt = None
            used_supplement = None

            if source == "receipt":
                if receipt is None:
                    return fail(
                        "review_requires_receipt",
                        "接件簿中没有该回次的正式实收回执（只有查看/下载事件不能当作已签）；"
                        "请先在接班台按原交接号登记接件，或在13.5米核清后改用补报来源提交",
                    )
                if receipt.get("接件状态") == "挂起待核" or not receipt.get("counted"):
                    return fail("receipt_suspended",
                                f"回执 {receipt.get('回执号')} 处于挂起待核状态，第{round_no}回次暂不能领用复核；"
                                "请待13.5米核清后确认回执再提交")
                adopted = float(receipt.get("实际采用量_m") or 0)
                used_receipt = receipt
                anomaly_flag = "已包含" if receipt.get("是否包含迟到异常") else "未包含（迟到异常尚未计入）"
                source_label = (
                    f"按原接件 {receipt.get('回执号')} 找回接班已收：实际采用旧 {item.get('depth_m'):.1f}m "
                    f"交接文件口径 {adopted:.1f}m；迟到异常{anomaly_flag}；"
                    f"签收时间 {receipt.get('签收时间')}，经办人 {receipt.get('实际经办人')}"
                )
            elif source == "supplement":
                if sup is None or not sup.get("verified"):
                    return fail("supplement_not_verified",
                                "采用补报更正前，13.5米必须已经原班核准核清；当前补报仅受理待核清")
                if receipt is not None and receipt.get("counted"):
                    r_amount = float(receipt.get("实际采用量_m") or 0)
                    s_amount = float(sup.get("verified_depth_m") or sup.get("更正进尺_m") or 0)
                    if abs(r_amount - s_amount) > 0.001:
                        return fail(
                            "receipt_conflicts_supplement",
                            f"接件回执 {receipt.get('回执号')} 已按 {r_amount:.1f}m 实收，"
                            f"与已核补报 {s_amount:.1f}m 不一致；请先用回执确认接口按核清量更正"
                            "（同一回执只计一次），再按回执提交复核",
                            receipt_no=receipt.get("回执号"),
                            receipt_amount=r_amount,
                            supplement_amount=s_amount,
                        )
                adopted = float(sup.get("verified_depth_m") or sup.get("更正进尺_m") or 0)
                used_supplement = sup
                first_adoption = receipt is None
                source_label = (
                    f"接件簿无正式实收记录（查看/下载不作签收），以原班已核补报 {sup.get('补报号')} "
                    f"的更正 {adopted:.1f}m 作为{'首次采用' if first_adoption else '采用'}；"
                    f"核清人 {sup.get('核清人')}，异常：{sup.get('异常说明', '')[:60]}"
                )
            elif source == "auto":
                if receipt is not None and receipt.get("counted") and receipt.get("接件状态") != "挂起待核":
                    source = "receipt"
                    adopted = float(receipt.get("实际采用量_m") or 0)
                    used_receipt = receipt
                    source_label = (f"自动选择关联回执 {receipt.get('回执号')}：采用接班实收 {adopted:.1f}m"
                                    f"（旧{item.get('depth_m'):.1f}m文件口径）")
                elif sup is not None and sup.get("verified"):
                    source = "supplement"
                    adopted = float(sup.get("verified_depth_m") or sup.get("更正进尺_m") or 0)
                    used_supplement = sup
                    source_label = (f"无有效实收回执，自动采用已核补报 {sup.get('补报号')} 的 {adopted:.1f}m 作为首次采用")
                else:
                    return fail("no_adoptable_material",
                                "当前既无正式实收回执，也无已核清补报，地层复核没有可实际采用的进尺")
            else:
                return fail("bad_source", f"未知采用来源：{source}（支持 receipt / supplement / auto）")

            review_no = f"FH-{datetime.now():%Y%m%d}-{next_id(reviews):03d}"
            review = {
                "id": next_id(reviews),
                "status": "已复核",
                "pending": False,
                "abnormal": False,
                "复核号": review_no,
                "idempotency_key": idem_key or f"NAT-REVIEW-{stratum.get('id')}-{handover_no}-R{round_no}-{source}",
                "原交接号": handover_no,
                "回执号": used_receipt.get("回执号") if used_receipt else None,
                "补报号": used_supplement.get("补报号") if used_supplement else (sup.get("补报号") if sup else None),
                "钻孔编号": pkg.get("钻孔编号"),
                "回次序号": round_no,
                "钻进回次": item.get("round_label"),
                "stratum_id": stratum.get("id"),
                "层序编号": stratum.get("层序编号"),
                "采用来源": source,
                "采用来源说明": source_label,
                "旧文件进尺_m": float(item.get("depth_m") or 0),
                "核更正进尺_m": float(sup.get("更正进尺_m") or 0) if sup else None,
                "实际采用进尺_m": adopted,
                "实际采用进尺": f"{adopted:.1f}m",
                "是否包含迟到异常": bool(used_receipt and used_receipt.get("是否包含迟到异常"))
                                 or bool(used_supplement),
                "复核人": reviewer,
                "复核时间": now_text(),
                "复核说明": note or f"地层复核按{('接件回执' if source == 'receipt' else '已核补报')}实际采用 {adopted:.1f}m",
                "备注说明": note,
            }
            reviews.append(review)

            # 回写地层记录
            stratum["status"] = "已复核"
            stratum["pending"] = False
            stratum["abnormal"] = False
            stratum["交接号"] = handover_no
            stratum["关联回执号"] = review["回执号"]
            stratum["关联补报号"] = review["补报号"]
            stratum["最近复核号"] = review_no
            stratum["复核采用进尺_m"] = adopted
            stratum["复核采用来源"] = "回执-旧14米" if source == "receipt" else "补报-已核13.5米"
            stratum["复核人"] = reviewer
            stratum["复核时间"] = review["复核时间"]
            stratum["复核结论"] = review["复核说明"]

            # 回写钻探日志第12回次关联（不改原始进尺字段）
            for log in logs:
                if int(log.get("id", -1)) == int(LOG_ROUND12_ID) or (
                    str(log.get("钻孔编号")) == pkg.get("钻孔编号")
                    and int(log.get("回次序号", -1) or -1) == round_no
                ):
                    log["交接号"] = handover_no
                    log["关联回执号"] = review["回执号"]
                    log["关联补报号"] = review["补报号"]
                    log["关联复核号"] = review_no
                    log["复核采用进尺_m"] = adopted
                    log["复核采用来源"] = stratum["复核采用来源"]
                    break

            # 回写回执/交接包
            if used_receipt is not None:
                used_receipt["接件状态"] = "已采用"
                used_receipt["status"] = "已采用"
                used_receipt["propagated_to_stratum"] = True
                used_receipt["review_no"] = review_no
                used_receipt.setdefault("history", []).append({
                    "at": now_text(), "action": "地层复核采用",
                    "actor": reviewer, "detail": f"复核 {review_no} 按本回执采用 {adopted:.1f}m",
                })
            item["review_no"] = review_no
            item["adoption_source"] = source
            item["adopted_depth_m"] = adopted
            if used_receipt is not None:
                item["receipt_status"] = "已采用"
            pkg["events"].append({
                "event_no": f"EV-RV-{compact_now()}-{review['id']}", "at": now_text(),
                "kind": "stratum_review", "actor": reviewer, "round_no": round_no,
                "review_no": review_no, "receipt_no": review["回执号"], "supplement_no": review["补报号"],
                "message": f"地层复核提交 {review_no}：采用{source}口径 {adopted:.1f}m",
            })

            save_rows(db, M_REVIEW, reviews)
            save_rows(db, "stratum_layer", strata)
            save_rows(db, "drilling_log", logs)
            save_rows(db, M_RECEIPT, receipts)
            save_rows(db, M_PACKAGE, packages)

            cumulative = self.build_cumulative(
                packages, receipts, supplements, reviews, load_rows(db, M_LEDGER), logs,
                pkg.get("钻孔编号", BOREHOLE_NO),
            )
            return ok(
                f"地层复核 {review_no} 已提交：实际采用 {adopted:.1f}m"
                f"（来源：{'接班回执旧14米' if source == 'receipt' else '已核补报13.5米'}），"
                "已从关联回执/补报取数并回写地层记录与钻探日志关联",
                review=review, duplicated=False, cumulative=cumulative,
            )

    # ---- 钻探日志详情关联 ---------------------------------------------------

    def links_for_log(self, log_id: int) -> dict[str, Any] | None:
        log = store.find("drilling_log", int(log_id)) if str(log_id).isdigit() else None
        if log is None:
            log = next((r for r in store.rows("drilling_log") if str(r.get("id")) == str(log_id)), None)
        if log is None:
            return None
        borehole_no = str(log.get("钻孔编号", "") or "")
        round_no = log.get("回次序号") or parse_round_no(log.get("钻进回次")) or ROUND_NO
        hno = log.get("交接号")
        pkg = self.get_package(str(hno)) if hno else None
        if pkg is None and borehole_no == BOREHOLE_NO:
            # 场景钻孔的回次日志可回溯到本孔交接包
            pkg = next((p for p in store.rows(M_PACKAGE)
                        if str(p.get("钻孔编号")) == BOREHOLE_NO), None)
            hno = pkg.get("交接号") if pkg else None
        receipt = self.receipt_by_handover(str(hno), int(round_no)) if pkg and hno else None
        sup = self._find_supplement(self.list_supplements(), str(hno), int(round_no)) if pkg and hno else None
        review = next((v for v in self.list_reviews()
                       if v.get("原交接号") == hno and int(v.get("回次序号", -1)) == int(round_no)), None)
        return {
            "log": log,
            "package": pkg,
            "supplement": sup,
            "receipt": receipt,
            "review": review,
            "linked": bool(pkg or sup or receipt or review),
        }

    # ---- 场景重置 -----------------------------------------------------------

    def reset_scenario(self) -> dict[str, Any]:
        scenario = build_scenario_rows()
        related = build_related_seed_rows()
        with db_tx() as db:
            for module, rows in scenario.items():
                save_rows(db, module, rows)
            for module, new_rows in related.items():
                existing = load_rows(db, module)
                new_ids = {r["id"] for r in new_rows}
                natural_key = {
                    "project_register": ("项目编号", PROJECT_NO),
                    "borehole_record": ("钻孔编号", BOREHOLE_NO),
                    "drilling_log": ("钻孔编号", BOREHOLE_NO),
                    "stratum_layer": ("所属钻孔", BOREHOLE_NO),
                }[module]
                field, value = natural_key
                kept = [r for r in existing
                        if r.get("id") not in new_ids and str(r.get(field, "")) != str(value)]
                kept.extend(new_rows)
                kept.sort(key=lambda r: int(r.get("id", 0) or 0))
                save_rows(db, module, kept)
        return ok("第12回次交接场景已重置为初始状态：14米文件已送达、无正式接件、13.5补报已受理待核清",
                  state=self.state_bundle())

    # ---- 通用模块动作分派（供 /api/{module}/{id}/actions 复用） --------------

    def generic_action(self, module: str, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        rows = store.rows(module)
        entry = next((r for r in rows if int(r.get("id", -1)) == int(entry_id)), None)
        if entry is None:
            return None, f"记录 {entry_id} 不存在或已归档"

        if module == M_SUPPLEMENT:
            no = str(entry.get("补报号"))
            if action == "受理补报":
                res = self.accept_supplement(no)
            elif action == "核准更正":
                res = self.verify_supplement(no)
            elif action == "驳回补报":
                res = self.reject_supplement(no)
            else:
                return None, f"动作「{action}」不属于 crew_supplement 可执行范围"
            return (res.get("supplement") if res.get("ok") else None), res["message"]

        if module == M_RECEIPT:
            no = str(entry.get("回执号"))
            if action == "核对接件":
                with db_tx() as db:
                    rs = load_rows(db, M_RECEIPT)
                    r = next(x for x in rs if x.get("回执号") == no)
                    r["status"] = "已核对"
                    r["接件状态"] = "已核对"
                    r["pending"] = False
                    save_rows(db, M_RECEIPT, rs)
                return self.get_receipt(no), f"接件 {no} 已核对"
            if action == "标记已采用":
                res = self.confirm_receipt(no, {}) if entry.get("接件状态") == "挂起待核" else None
                with db_tx() as db:
                    rs = load_rows(db, M_RECEIPT)
                    r = next(x for x in rs if x.get("回执号") == no)
                    r["status"] = "已采用"
                    r["接件状态"] = "已采用"
                    save_rows(db, M_RECEIPT, rs)
                return self.get_receipt(no), f"接件 {no} 已标记采用"
            return None, f"动作「{action}」不属于 handover_receipt 可执行范围"

        if module == M_PACKAGE:
            hno = str(entry.get("交接号"))
            target = "已发出" if action == "发出交接包" else "已关闭" if action == "关闭交接包" else None
            if target is None:
                return None, f"动作「{action}」不属于 handover_package 可执行范围"
            with db_tx() as db:
                ps = load_rows(db, M_PACKAGE)
                p = next(x for x in ps if x.get("交接号") == hno)
                p["status"] = target
                p["交接状态"] = target
                p["pending"] = target != "已关闭"
                p.setdefault("events", []).append({"event_no": f"EV-GA-{compact_now()}",
                                                   "at": now_text(), "kind": "generic_action",
                                                   "actor": "工作台", "message": f"通用动作：{action}"})
                save_rows(db, M_PACKAGE, ps)
            return self.get_package(hno), f"交接包 {hno} 已{action}"

        if module == M_REVIEW:
            no = str(entry.get("复核号"))
            if action != "归档复核":
                return None, f"动作「{action}」不属于 handover_review 可执行范围"
            with db_tx() as db:
                vs = load_rows(db, M_REVIEW)
                v = next(x for x in vs if x.get("复核号") == no)
                v["status"] = "已归档"
                v["pending"] = False
                save_rows(db, M_REVIEW, vs)
            saved = next((x for x in self.list_reviews() if x.get("复核号") == no), None)
            return saved, f"复核 {no} 已归档"

        return None, f"动作「{action}」不属于 {module} 可执行范围"


handover_service = HandoverService()


# ---------------------------------------------------------------------------
# 通用资源模块服务：让 /api/handover_package 等标准路由同样可用
# ---------------------------------------------------------------------------

class HandoverPackageModuleService(BaseModuleService):
    MODULE = M_PACKAGE
    ENTITY = "交接包"
    LIST_FIELDS = ["交接号", "钻孔编号", "班次", "原班经办人", "接班经办人",
                   "回次数", "交接状态", "发出时间", "备注说明"]
    REQUIRED_FIELDS = ["交接号"]
    STATUS_ORDER = ["已导出", "已发出", "已接件", "已关闭"]
    ACTION_RULES = {"发出交接包": "已发出", "关闭交接包": "已关闭"}
    NEGATIVE_ACTIONS: list[str] = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """标准 POST /api/handover_package 也走完整导出规则（含借用防护/幂等）。"""
        res = handover_service.create_package(values or {})
        if not res.get("ok"):
            return None, [res.get("message", "交接包导出失败")]
        return res.get("package"), []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        return handover_service.generic_action(self.MODULE, entry_id, action)


class HandoverReceiptModuleService(BaseModuleService):
    MODULE = M_RECEIPT
    ENTITY = "接件回执"
    LIST_FIELDS = ["回执号", "原交接号", "钻孔编号", "钻进回次", "实收进尺",
                   "实际采用量", "是否包含迟到异常", "签收时间", "实际经办人", "接件状态"]
    REQUIRED_FIELDS = ["回执号", "原交接号"]
    STATUS_ORDER = ["已登记", "挂起待核", "已核对", "已采用"]
    ACTION_RULES = {"核对接件": "已核对", "标记已采用": "已采用"}
    NEGATIVE_ACTIONS: list[str] = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """标准 POST /api/handover_receipt 等价于按原交接号登记实收（幂等）。"""
        res = handover_service.register_receipt(values or {})
        if not res.get("ok"):
            return None, [res.get("message", "接件登记失败")]
        return res.get("receipt"), []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        return handover_service.generic_action(self.MODULE, entry_id, action)


class CrewSupplementModuleService(BaseModuleService):
    MODULE = M_SUPPLEMENT
    ENTITY = "原班补报"
    LIST_FIELDS = ["补报号", "原交接号", "钻孔编号", "钻进回次", "原报进尺",
                   "更正进尺", "异常说明", "补报人", "受理状态", "核清状态", "补报时间"]
    REQUIRED_FIELDS = ["补报号", "原交接号", "更正进尺"]
    STATUS_ORDER = ["已补报", "已受理", "已核清", "已驳回"]
    ACTION_RULES = {"受理补报": "已受理", "核准更正": "已核清", "驳回补报": "已驳回"}
    NEGATIVE_ACTIONS = ["驳回补报"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """标准 POST /api/crew_supplement 走补报规则（必须附异常说明）。"""
        res = handover_service.create_supplement(values or {})
        if not res.get("ok"):
            return None, [res.get("message", "补报提交失败")]
        return res.get("supplement"), []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        return handover_service.generic_action(self.MODULE, entry_id, action)


class HandoverReviewModuleService(BaseModuleService):
    MODULE = M_REVIEW
    ENTITY = "地层复核记录"
    LIST_FIELDS = ["复核号", "原交接号", "回执号", "补报号", "钻孔编号", "钻进回次",
                   "采用来源", "实际采用进尺", "复核人", "复核时间"]
    REQUIRED_FIELDS = ["复核号", "原交接号", "实际采用进尺"]
    STATUS_ORDER = ["已提交", "已复核", "已归档"]
    ACTION_RULES = {"归档复核": "已归档"}
    NEGATIVE_ACTIONS: list[str] = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        return handover_service.generic_action(self.MODULE, entry_id, action)


class HandoverHubService(BaseModuleService):
    """GET /api/handover 直达交接台全量状态（与专用路由前缀共用）。"""
    MODULE = "handover"
    ENTITY = "班组交接台"
    LIST_FIELDS = ["交接号", "钻孔编号", "班次", "交接状态", "发出时间"]
    STATUS_ORDER = ["已发出", "已接件", "已关闭"]

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        bundle = handover_service.state_bundle()
        rows = bundle["packages"]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total
