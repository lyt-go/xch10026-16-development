"""班组交接场景的权威初始数据。

场景（与任务说明一一对应）：
  钻孔 ZK-01 已完成第 1~11 回次并归档冻结（累计 18.4m）；
  原班（白班 周建国）导出本班交接包 HJ-ZK01-20261202-01，
  包内第 12 回次交接文件记载进尺 14.0m，文件已完整送达接班台
  （存在查看/下载事件），但接班人尚未登记正式接件；
  原班随后补报第 12 回次进尺更正 13.5m 并附迟到异常说明，
  补报已受理（SUP-ZK01-R12-01），仍待原班核清。

这些数据同时写入通用模块（drilling_log / stratum_layer / ...）
和交接专用模块（handover_package / handover_receipt /
crew_supplement / handover_review / handover_ledger）。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any

# ---- 场景主键（测试与前端按这些原号恢复） ---------------------------------
PROJECT_ID = 4
PROJECT_NO = "PROJ-2026-018"
PROJECT_NAME = "滨江大道沿线岩土勘察项目"

BOREHOLE_ID = 4
BOREHOLE_NO = "ZK-01"

HANDOVER_NO = "HJ-ZK01-20261202-01"
PACKAGE_ID = 1
SHIFT_NAME = "白班（08:00-16:00）"
OUT_CREW = "白班班组"
OUT_HANDLER = "周建国"          # 原班经办人 / 班长
IN_CREW = "夜班班组"
IN_HANDLER_DEFAULT = "李海峰"   # 接班人 / 实际经办人默认值
RECORDER = "陈录"               # 编录员（地层复核提交人）
REVIEWER = "陈录"

ROUND_NO = 12
ROUND_LABEL = "第12回次"
OLD_DEPTH = 14.0                # 旧 14 米交接文件
CORRECTED_DEPTH = 13.5          # 原班核准更正
ARCHIVED_DEPTHS = [1.5, 1.6, 1.7, 1.8, 1.5, 1.9, 1.6, 1.7, 1.8, 1.6, 1.7]
ARCHIVED_TOTAL = round(sum(ARCHIVED_DEPTHS), 2)  # 18.4

FILE_ID = "F-ZK01-R12-140"
FILE_NAME = "ZK01_第12回次_钻进交接件_14.0m.txt"

SUPPLEMENT_NO = "SUP-ZK01-R12-01"
SUPPLEMENT_ID = 1
STRATUM_ID = 4
STRATUM_NO = "STRA-ZK01-R12"
LOG_ROUND12_ID = 15

SCENARIO_MODULES = [
    "handover_package",
    "handover_receipt",
    "crew_supplement",
    "handover_review",
    "handover_ledger",
]


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def build_round_file_content() -> str:
    """第 12 回次 14 米交接文件的固定文本（下载内容与包内留存一致）。"""
    return (
        "============================================================\n"
        "岩土勘察班组钻进交接文件（回次交接单）\n"
        "============================================================\n"
        f"交接号：{HANDOVER_NO}\n"
        f"钻孔编号：{BOREHOLE_NO}\n"
        f"工程名称：{PROJECT_NAME}\n"
        f"班次：{SHIFT_NAME}\n"
        f"原班班组：{OUT_CREW}（经办人：{OUT_HANDLER}）\n"
        f"接班班组：{IN_CREW}\n"
        f"文件编号：{FILE_ID}\n"
        f"回次：{ROUND_LABEL}\n"
        f"交接进尺：{OLD_DEPTH:.1f} m\n"
        "岩芯采取率：88%\n"
        "岩芯编号：ZK01-R12-01 ~ ZK01-R12-06\n"
        "生成时间：2026-12-02 15:42:00\n"
        "说明：本文件为原班导出的本班钻进交接包组成部分，\n"
        "      完整送达接班台后可供复查；下载/查看仅表示文件送达，\n"
        "      不构成接班人正式签收，正式接件以接件簿回执为准。\n"
        "============================================================\n"
    )


def file_sha256(content: str | None = None) -> str:
    return hashlib.sha256((content or build_round_file_content()).encode("utf-8")).hexdigest()


def build_scenario_rows() -> dict[str, list[dict[str, Any]]]:
    """返回交接专用模块的初始行（全新数据库直接落库）。"""
    content = build_round_file_content()
    digest = file_sha256(content)

    package = {
        "id": PACKAGE_ID,
        # ---- 通用模块表字段（列表展示） ----
        "status": "已发出",
        "pending": True,
        "abnormal": True,  # 第12回次更正尚未核清
        "交接号": HANDOVER_NO,
        "钻孔编号": BOREHOLE_NO,
        "班次": SHIFT_NAME,
        "原班经办人": OUT_HANDLER,
        "接班经办人": "",
        "回次数": 1,
        "交接状态": "已发出",
        "发出时间": "2026-12-02 15:40:00",
        "备注说明": "原班导出本班钻进交接包；第12回次14米文件已完整送达接班台，待正式接件",
        # ---- 领域聚合 ----
        "工程名称": PROJECT_NAME,
        "原班班组": OUT_CREW,
        "接班班组": IN_CREW,
        "导出时间": "2026-12-02 15:40:00",
        "发出时间_iso": "2026-12-02 15:40:00",
        "文件总数": 1,
        "已接件回次": 0,
        "items": [
            {
                "round_no": ROUND_NO,
                "round_label": ROUND_LABEL,
                "depth_m": OLD_DEPTH,
                "core_recovery": "88%",
                "file_id": FILE_ID,
                "file_name": FILE_NAME,
                "media_type": "text/plain; charset=utf-8",
                "content": content,
                "sha256": digest,
                "file_status": "已送达",          # 已生成 -> 已发出 -> 已送达(完整收进接班台)
                "desk_received": True,
                "desk_received_at": "2026-12-02 16:02:00",
                "receipt_no": None,
                "receipt_status": "未实收",        # 未实收 / 已登记 / 挂起待核 / 已采用
                "supplement_no": SUPPLEMENT_NO,
                "supplement_status": "已受理待核清",
                "review_no": None,
                "adoption_source": None,
                "adopted_depth_m": None,
            }
        ],
        "events": [
            {
                "event_no": "EV-SEED-01",
                "at": "2026-12-02 16:02:00",
                "kind": "deliver",
                "actor": "交接系统",
                "round_no": ROUND_NO,
                "file_id": FILE_ID,
                "message": "第12回次交接文件完整收进接班台（投递成功）",
            },
            {
                "event_no": "EV-SEED-02",
                "at": "2026-12-02 16:05:00",
                "kind": "view",
                "actor": IN_HANDLER_DEFAULT,
                "round_no": ROUND_NO,
                "file_id": FILE_ID,
                "message": "接班人在线查看第12回次14米交接文件（仅查看，未签收）",
            },
            {
                "event_no": "EV-SEED-03",
                "at": "2026-12-02 16:08:00",
                "kind": "download",
                "actor": IN_HANDLER_DEFAULT,
                "round_no": ROUND_NO,
                "file_id": FILE_ID,
                "message": "接班人下载第12回次交接文件到本机（下载事件，不等于正式接件）",
            },
        ],
    }

    supplement = {
        "id": SUPPLEMENT_ID,
        "status": "已受理",            # 通用状态：已补报 / 已受理 / 已核清 / 已驳回
        "pending": True,
        "abnormal": True,
        "补报号": SUPPLEMENT_NO,
        "原交接号": HANDOVER_NO,
        "交接包id": PACKAGE_ID,
        "钻孔编号": BOREHOLE_NO,
        "班次": SHIFT_NAME,
        "钻进回次": ROUND_LABEL,
        "回次序号": ROUND_NO,
        "原报进尺_m": OLD_DEPTH,
        "原报进尺": f"{OLD_DEPTH:.1f}m",
        "更正进尺_m": CORRECTED_DEPTH,
        "更正进尺": f"{CORRECTED_DEPTH:.1f}m",
        "差异_m": round(OLD_DEPTH - CORRECTED_DEPTH, 2),
        "异常说明": (
            "第12回次末段约0.5m为孔壁掉块回填，经原班现场量测复核不计入有效进尺，"
            "进尺由14.0m更正为13.5m；岩芯牌填写滞后属迟到异常，已在交班会口头说明，"
            "附《第12回次迟到异常说明单》。"
        ),
        "异常类型": "进尺更正+迟到异常",
        "补报人": OUT_HANDLER,
        "补报时间": "2026-12-02 17:20:00",
        "受理状态": "已受理",
        "受理人": IN_HANDLER_DEFAULT,
        "受理时间": "2026-12-02 17:35:00",
        "核清状态": "待核清",          # 待核清 / 已核清 / 已驳回
        "verified": False,
        "verified_depth_m": None,
        "核清人": None,
        "核清时间": None,
        "核清意见": None,
        "备注说明": "补报已经受理，仍待原班核清；不得覆盖第1~11回次等已归档数据",
    }

    return {
        "handover_package": [package],
        "handover_receipt": [],
        "crew_supplement": [supplement],
        "handover_review": [],
        "handover_ledger": [],
    }


def build_related_seed_rows() -> dict[str, list[dict[str, Any]]]:
    """需要追加到既有通用模块的场景行（项目/钻孔/钻探日志/地层记录）。"""
    project = {
        "id": PROJECT_ID,
        "status": "勘察中",
        "pending": False,
        "abnormal": False,
        "项目编号": PROJECT_NO,
        "项目名称": PROJECT_NAME,
        "工程地点": "滨江大道K3+200 ~ K5+800",
        "勘察阶段": "详细勘察",
        "建设单位": "滨江大道建设指挥部",
        "项目负责人": "赵勘察",
        "登记日期": "2026-11-10",
        "备注说明": "班组交接场景专用项目",
    }

    borehole = {
        "id": BOREHOLE_ID,
        "status": "钻进中",
        "pending": True,
        "abnormal": True,  # 第12回次更正待核
        "钻孔编号": BOREHOLE_NO,
        "所属项目": PROJECT_NAME,
        "钻孔深度": "32.4m（第12回次原报累计）",
        "孔口标高": "4.85m",
        "地下水水位": "2.30m",
        "钻探日期": "2026-11-20",
        "钻机型号": "XY-150",
        "备注说明": "班组交接场景钻孔；第1~11回次已归档，第12回次交接中",
    }

    logs: list[dict[str, Any]] = []
    base_date = datetime(2026, 11, 20)
    for idx, depth in enumerate(ARCHIVED_DEPTHS, start=1):
        day = base_date + timedelta(days=idx - 1)
        logs.append({
            "id": 3 + idx,  # 4..14
            "status": "已审阅",
            "pending": False,
            "abnormal": False,
            "钻孔编号": BOREHOLE_NO,
            "钻进回次": f"第{idx}回次",
            "回次序号": idx,
            "进尺深度": f"{depth:.1f}m",
            "进尺数值_m": depth,
            "岩芯采取率": f"{90 + (idx % 8)}%",
            "钻进异常": "无",
            "记录人": "周建国",
            "记录时间": day.strftime("%Y-%m-%d %H:%M:%S"),
            "备注说明": "已审阅归档，进尺冻结，后续补报不得覆盖",
            "归档状态": "已归档",
            "locked": True,
            "archived": True,
        })

    logs.append({
        "id": LOG_ROUND12_ID,
        "status": "已填写",
        "pending": True,
        "abnormal": False,
        "钻孔编号": BOREHOLE_NO,
        "钻进回次": ROUND_LABEL,
        "回次序号": ROUND_NO,
        "进尺深度": f"{OLD_DEPTH:.1f}m",
        "进尺数值_m": OLD_DEPTH,
        "岩芯采取率": "88%",
        "钻进异常": "",
        "记录人": OUT_HANDLER,
        "记录时间": "2026-12-02 15:30:00",
        "备注说明": "原班按14.0m填写；13.5m更正见补报 SUP-ZK01-R12-01",
        "归档状态": "未归档",
        "locked": False,
        "archived": False,
        "交接号": HANDOVER_NO,
        "关联补报号": SUPPLEMENT_NO,
        "关联回执号": None,
        "关联复核号": None,
        "复核采用进尺_m": None,
        "复核采用来源": None,
    })

    stratum = {
        "id": STRATUM_ID,
        "status": "已划分",
        "pending": True,
        "abnormal": True,
        "所属钻孔": BOREHOLE_NO,
        "层序编号": STRATUM_NO,
        "层底深度": "32.4m",
        "层底深度数值_m": 32.4,
        "岩土名称": "粉质粘土（第12回次揭露段）",
        "颜色描述": "褐黄~灰黄，可塑",
        "包含物": "含铁锰质结核，末段见掉块",
        "记录人": RECORDER,
        "备注说明": "对应第12回次；待凭交接回执/核准补报提交地层复核",
        "关联回次": ROUND_LABEL,
        "回次序号": ROUND_NO,
        "交接号": HANDOVER_NO,
        "关联回执号": None,
        "关联补报号": SUPPLEMENT_NO,
        "最近复核号": None,
        "复核采用进尺_m": None,
        "复核采用来源": None,
    }

    return {
        "project_register": [project],
        "borehole_record": [borehole],
        "drilling_log": logs,
        "stratum_layer": [stratum],
    }
