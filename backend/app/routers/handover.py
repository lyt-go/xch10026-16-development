"""班组交接台专用接口。

所有动作接口沿用系统约定：业务校验失败返回 HTTP 200 + ``{ok:false, code, message}``，
资源不存在返回 404；下载接口返回交接文件原文。
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import Response

from app.services.handover import handover_service

router = APIRouter(prefix="/api/handover", tags=["班组交接台"])


@router.get("/guide")
def handover_guide() -> dict[str, Any]:
    return handover_service.guide()


@router.get("/state")
def handover_state() -> dict[str, Any]:
    return handover_service.state_bundle()


@router.post("/reset")
def handover_reset(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.reset_scenario()


# ---- 交接包 ---------------------------------------------------------------

@router.get("/packages")
def list_packages(
    handover_no: str | None = Query(default=None),
    borehole_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    return {"ok": True, "items": handover_service.list_packages(handover_no, borehole_id, status)}


@router.post("/packages")
def create_package(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.create_package(body)


@router.get("/packages/{handover_no}")
def get_package(handover_no: str) -> dict[str, Any]:
    package = handover_service.get_package(handover_no)
    if package is None:
        raise HTTPException(status_code=404, detail=f"交接号 {handover_no} 不存在")
    return {"ok": True, "package": package}


@router.get("/packages/{handover_no}/download")
def download_package_file(
    handover_no: str,
    round_no: int = Query(default=12),
) -> Response:
    downloaded = handover_service.download_file(handover_no, round_no)
    if downloaded is None:
        raise HTTPException(status_code=404,
                            detail=f"交接包 {handover_no} 第{round_no}回次文件不存在")
    filename = downloaded["file_name"]
    encoded = quote(filename)
    return Response(
        content=downloaded["content"],
        media_type=downloaded.get("media_type", "text/plain; charset=utf-8"),
        headers={
            "Content-Disposition": f"attachment; filename=\"handover-round.txt\"; "
                                   f"filename*=UTF-8''{encoded}",
            "X-Handover-No": handover_no,
            "X-Round-No": str(round_no),
            "X-File-Sha256": downloaded.get("sha256") or "",
        },
    )


# ---- 接班台接件 -----------------------------------------------------------

@router.get("/receipts")
def list_receipts(
    handover_no: str | None = Query(default=None),
    round_no: int | None = Query(default=None),
    handler: str | None = Query(default=None),
) -> dict[str, Any]:
    return {"ok": True, "items": handover_service.list_receipts(handover_no, round_no, handler)}


@router.post("/receipts")
def register_receipt(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.register_receipt(body)


@router.get("/receipts/by-handover/{handover_no}")
def receipt_by_handover(
    handover_no: str,
    round_no: int = Query(default=12),
) -> dict[str, Any]:
    receipt = handover_service.receipt_by_handover(handover_no, round_no)
    if receipt is None:
        raise HTTPException(status_code=404,
                            detail=f"交接号 {handover_no} 第{round_no}回次尚无正式接件回执")
    return {"ok": True, "receipt": receipt}


@router.get("/receipts/{receipt_no}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    receipt = handover_service.get_receipt(receipt_no)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"接件回执 {receipt_no} 不存在")
    return {"ok": True, "receipt": receipt}


@router.post("/receipts/{receipt_no}/suspend")
def suspend_receipt(receipt_no: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.suspend_receipt(receipt_no, body)


@router.post("/receipts/{receipt_no}/confirm")
def confirm_receipt(receipt_no: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.confirm_receipt(receipt_no, body)


@router.get("/eligibility/{handover_no}/{round_no}")
def eligibility(handover_no: str, round_no: int) -> dict[str, Any]:
    result = handover_service.eligibility(handover_no, round_no)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result["message"])
    return result


# ---- 原班补报 -------------------------------------------------------------

@router.get("/supplements")
def list_supplements() -> dict[str, Any]:
    return {"ok": True, "items": handover_service.list_supplements()}


@router.post("/supplements")
def create_supplement(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.create_supplement(body)


@router.get("/supplements/{supplement_no}")
def get_supplement(supplement_no: str) -> dict[str, Any]:
    supplement = handover_service.get_supplement(supplement_no)
    if supplement is None:
        raise HTTPException(status_code=404, detail=f"补报单 {supplement_no} 不存在")
    return {"ok": True, "supplement": supplement}


@router.post("/supplements/{supplement_no}/accept")
def accept_supplement(supplement_no: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.accept_supplement(supplement_no, body)


@router.post("/supplements/{supplement_no}/verify")
def verify_supplement(supplement_no: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.verify_supplement(supplement_no, body)


@router.post("/supplements/{supplement_no}/reject")
def reject_supplement(supplement_no: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.reject_supplement(supplement_no, body)


# ---- 地层复核 -------------------------------------------------------------

@router.get("/reviews")
def list_reviews() -> dict[str, Any]:
    return {"ok": True, "items": handover_service.list_reviews()}


@router.post("/stratum-reviews")
def submit_stratum_review(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return handover_service.submit_stratum_review(body)


# ---- 累计与日志关联 -------------------------------------------------------

@router.get("/cumulative")
def cumulative(borehole_id: str = Query(default="ZK-01")) -> dict[str, Any]:
    return {"ok": True, "cumulative": handover_service.cumulative(borehole_id)}


@router.get("/drilling-logs/{log_id}/links")
def drilling_log_links(log_id: int) -> dict[str, Any]:
    links = handover_service.links_for_log(log_id)
    if links is None:
        raise HTTPException(status_code=404, detail=f"钻探记录 {log_id} 不存在")
    return {"ok": True, "links": links}
