"""按箱收料专用接口：装箱清单、批量开箱签收、签收回执、补交凭据、原箱补签、回执领用与试验资格。

路由前缀 /api/receiving，与通用资源路由 /api/{module} 共存（路径段数与 int 转换不冲突）。
业务规则失败统一返回 HTTP 200 + {"ok": false, "message": ...}，与既有动作接口约定一致；
仅资源不存在返回 404。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.box_receiving import BoxReceivingService
from app.services.lab_test import LabTestService
from app.store import store

router = APIRouter(prefix="/api/receiving", tags=["按箱收料"])

service = BoxReceivingService()
lab_service = LabTestService()


class SignoffIn(BaseModel):
    request_id: str | None = Field(default=None, description="签收请求幂等号；重投时必须与首次一致")
    actor: str = "实验员"
    remark: str | None = None


class SupplementIn(BaseModel):
    sample_id: str
    evidence_no: str = Field(description="补交凭据编号")
    evidence_kind: str = "标签确认凭据"
    confirmed_depth: str | None = None
    conclusion: str | None = None
    actor: str = "取样员"
    note: str | None = None


class ResignIn(BaseModel):
    sample_ids: list[str] = Field(default_factory=list)
    request_id: str | None = None
    actor: str = "实验员"
    remark: str | None = None


class ClaimIn(BaseModel):
    sample_ids: list[str] | None = None
    actor: str = "实验员"
    remark: str | None = None


class StartTestIn(BaseModel):
    sample_id: str | None = None
    test_id: int | None = None


def _not_found(message: str) -> HTTPException:
    return HTTPException(status_code=404, detail=message)


@router.get("/boxes")
def list_boxes() -> dict[str, Any]:
    items = service.list_boxes()
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/boxes/{box_code}")
def get_box(box_code: str) -> dict[str, Any]:
    box = service.get_box(box_code)
    if box is None:
        raise _not_found(f"装箱清单箱号不存在：{box_code}")
    return {"ok": True, "box": box}


@router.post("/boxes/{box_code}/signoff")
def signoff_box(box_code: str, payload: SignoffIn) -> dict[str, Any]:
    """对装箱清单批量办理开箱签收；同一 request_id 重投幂等返回原回执。"""
    result = service.signoff(
        box_code,
        request_id=payload.request_id,
        actor=payload.actor,
        remark=payload.remark,
    )
    if result.get("not_found"):
        raise _not_found(result["message"])
    return result


@router.post("/boxes/{box_code}/supplements")
def submit_supplement(box_code: str, payload: SupplementIn) -> dict[str, Any]:
    """取样组就标签差异补交标签确认凭据（保留原始 8 米/6 米差异快照）。"""
    result = service.add_supplement(
        box_code,
        sample_id=payload.sample_id,
        evidence_no=payload.evidence_no,
        evidence_kind=payload.evidence_kind,
        confirmed_depth=payload.confirmed_depth,
        conclusion=payload.conclusion,
        actor=payload.actor,
        note=payload.note,
    )
    if result.get("not_found"):
        raise _not_found(result["message"])
    return result


@router.post("/boxes/{box_code}/resign")
def resign_sample(box_code: str, payload: ResignIn) -> dict[str, Any]:
    """补交凭据到达后回到原箱办理待核样品补签（不重新签收已受理样品）。"""
    result = service.resign(
        box_code,
        sample_ids=payload.sample_ids,
        request_id=payload.request_id,
        actor=payload.actor,
        remark=payload.remark,
    )
    if result.get("not_found"):
        raise _not_found(result["message"])
    return result


@router.get("/requests/{request_id}")
def get_request_result(request_id: str) -> dict[str, Any]:
    """连接中断恢复：按签收请求号查询该请求是否已生成回执及实际接收范围。"""
    return service.find_request(request_id)


@router.get("/receipts")
def list_receipts(box_code: str | None = None) -> dict[str, Any]:
    items = service.list_receipts(box_code=box_code)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/receipts/{receipt_no}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    receipt = service.get_receipt(receipt_no)
    if receipt is None:
        raise _not_found(f"签收回执不存在：{receipt_no}")
    return {"ok": True, "receipt": receipt}


@router.post("/receipts/{receipt_no}/claim")
def claim_receipt_samples(receipt_no: str, payload: ClaimIn) -> dict[str, Any]:
    """实验员凭原签收回执按实际接收范围到室内试验领用样品；范围外样品拒绝。"""
    result = service.claim_samples(
        receipt_no,
        sample_ids=payload.sample_ids,
        actor=payload.actor,
        remark=payload.remark,
    )
    if result.get("not_found"):
        raise _not_found(result["message"])
    return result


@router.get("/samples/{sample_id}/state")
def get_sample_state(sample_id: str) -> dict[str, Any]:
    """查询单个样品在收料流程中的核对/等待/补签/试验资格全貌。"""
    return service.sample_state(sample_id)


@router.post("/start-test")
def start_test_for_sample(payload: StartTestIn) -> dict[str, Any]:
    """收料视角的“申请开始试验”：复用室内试验状态机，并强制回执实际接收范围闸门。"""
    test_row: dict[str, Any] | None = None
    if payload.test_id is not None:
        test_row = store.find("lab_test", int(payload.test_id))
    elif payload.sample_id:
        rows = [
            row for row in store.rows("lab_test")
            if str(row.get("样品编号")) == str(payload.sample_id)
        ]
        test_row = next((row for row in rows if row.get("status") == "待试验"), None)
        if test_row is None and rows:
            test_row = rows[0]

    if test_row is None:
        return {
            "ok": False,
            "code": "lab_test_not_found",
            "message": f"未找到样品 {payload.sample_id or payload.test_id} 对应的室内试验记录",
        }

    entry, message = lab_service.run_action(int(test_row["id"]), "开始试验")
    sample_state = service.sample_state(str(test_row.get("样品编号", "")))
    if entry is None:
        return {
            "ok": False,
            "code": "start_test_blocked",
            "message": message,
            "test": test_row,
            "wait_reason": sample_state.get("wait_reason"),
            "test_gate": sample_state.get("test_gate"),
        }
    return {
        "ok": True,
        "code": "test_started",
        "message": message,
        "test": entry,
        "sample": sample_state,
    }


@router.get("/audit")
def receiving_audit(box_code: str) -> dict[str, Any]:
    """按箱返回收料操作时间线（签收、重投冲突、补交、补签、领用）。"""
    box = service.get_box(box_code)
    if box is None:
        raise _not_found(f"装箱清单箱号不存在：{box_code}")
    return {"ok": True, "box_code": box_code, "events": box.get("events", []),
            "conflicts": box.get("conflicts", [])}
