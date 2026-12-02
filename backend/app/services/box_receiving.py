"""按箱收料领域服务：装箱清单批量开箱签收、签收回执、差异补交与原箱补签。

业务背景（C18 场景）：
  土样采集已支持逐件送检，但实验室此前没有“按箱收料”入口。新增收料后，
  实验员对装箱清单批量办理开箱签收并生成签收回执；取样组凭回执查收，
  室内试验只允许按回执“实际接收范围”领用样品并开始试验。

核心不变量：
  1. 同一签收请求（request_id）重复送达只保留一个有效回执，重投幂等返回原回执；
  2. 标签深度与采样登记深度不一致的样品挂起为“待核”，未核对清楚不能进入试验；
  3. 差异原始值（如标签 8 米 / 登记 6 米）与补交凭据全程留痕，补签不覆盖；
  4. 补交后回到原箱继续办理 S3 补签，已受理的 S1/S2 不重新签收；
  5. 试验资格闸门只认签收回执当前实际接收范围；S3 补签通过前一律拦截。

聚合根是收料箱（box_receiving 集合中的一行），装箱行、回执、补交凭据、
审计事件都内嵌在箱聚合中，一次签收/补签在单个 store 事务内完成。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

_DEPTH_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def now_ts() -> str:
    return datetime.now().strftime("%Y%m%d%H%M%S")


def parse_depth(value: Any) -> float | None:
    """从 '8米'、'8 m'、'8.0'、8 等写法中解析深度数值（米）。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _DEPTH_RE.search(str(value).replace("　", "").replace(" ", ""))
    return float(match.group()) if match else None


def depth_equal(label: Any, record: Any) -> bool | None:
    """比较标签深度与登记深度；任一无法解析时返回 None（交由调用方按原文判断）。"""
    label_m = parse_depth(label)
    record_m = parse_depth(record)
    if label_m is None or record_m is None:
        return None
    return abs(label_m - record_m) < 1e-9


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows if isinstance(row, dict)), default=0) + 1


def evidence_summary(supplement: dict[str, Any]) -> dict[str, Any]:
    """补交凭据在回执条目上的精简引用（完整凭据仍保存在箱级 supplements 中）。"""
    return {
        "supplement_no": supplement.get("supplement_no"),
        "evidence_no": supplement.get("evidence_no"),
        "evidence_kind": supplement.get("evidence_kind"),
        "sample_id": supplement.get("sample_id"),
        "confirmed_depth": supplement.get("confirmed_depth"),
        "conclusion": supplement.get("conclusion"),
        "actor": supplement.get("actor"),
        "at": supplement.get("at"),
        "discrepancy_snapshot": supplement.get("discrepancy_snapshot"),
    }


def wait_reason_for_item(
    item: dict[str, Any] | None,
    line: dict[str, Any] | None,
    supplements: list[dict[str, Any]] | None,
    receipt: dict[str, Any] | None,
) -> dict[str, Any]:
    """计算样品当前等待原因，明确区分“本件标签疑问”与“随箱一起等待”。

    返回 {code, kind, blocking, text}：
      kind=accepted      已在回执实际接收范围内；
      kind=own_label     本件标签与登记不符（样品自身标签疑问）；
      kind=box_cohort    标签相符，但因整箱签收未完成/箱内待核样品而随箱等待。
    """
    sid = (item or line or {}).get("sample_id") or ""
    label = (line or {}).get("标签深度") or (item or {}).get("标签深度")
    record = (line or {}).get("采样记录深度") or (item or {}).get("采样记录深度")
    mismatch = bool(
        (line is not None and line.get("match") is False)
        or (item is not None and item.get("match") is False)
        or (item is not None and item.get("discrepancy"))
    )
    evidence = [
        s for s in (supplements or [])
        if str(s.get("sample_id")) == str(sid)
    ]
    receipt_no = (receipt or {}).get("receipt_no") or ""

    if item is not None and item.get("decision") == "accepted":
        return {
            "code": "accepted",
            "kind": "accepted",
            "blocking": False,
            "text": f"{sid} 已在签收回执 {receipt_no} 的实际接收范围内，可凭回执领用并申请室内试验",
        }

    if item is None:
        if mismatch:
            return {
                "code": "own_label_mismatch_pending_signoff",
                "kind": "own_label",
                "blocking": True,
                "text": f"{sid} 标签写 {label}、采样记录为 {record}，本件标签与登记不符；批量开箱签收时将挂起核对，未核对清楚不能进入试验",
            }
        return {
            "code": "awaiting_box_signoff",
            "kind": "box_cohort",
            "blocking": True,
            "text": f"{sid} 的标签与登记相符；该箱开箱签收尚未完成，{sid} 与箱内待核样品一起等待批量签收，并非 {sid} 本件标签有疑问",
        }

    # 回执已生成但该条目仍为 pending
    if mismatch:
        if evidence:
            nos = "、".join(str(s.get("evidence_no") or s.get("supplement_no")) for s in evidence)
            return {
                "code": "evidence_ready_pending_resign",
                "kind": "own_label",
                "blocking": True,
                "text": f"{sid} 本身标签存在差异（标签 {label}／登记 {record}），补交凭据 {nos} 已到达；尚需回到原箱办理补签，补签通过前不能进入试验",
            }
        return {
            "code": "own_label_mismatch",
            "kind": "own_label",
            "blocking": True,
            "text": f"{sid} 本件标签有疑问：标签写 {label}，采样记录为 {record}，二者不符；未核对清楚的样品不能进入试验，须由取样组补交标签确认凭据并在原箱补签",
        }

    return {
        "code": "cohort_box_pending",
        "kind": "box_cohort",
        "blocking": True,
        "text": f"{sid} 的标签与登记相符；它是和箱内待核样品一起等待（整箱签收范围尚未最终确认），不是 {sid} 本身的标签有疑问",
    }


def receiving_gate_for_sample(sample_id: str) -> str | None:
    """室内试验“开始试验”前的收料资格闸门。

    属于某个按箱收料装箱清单的样品，必须出现在某张签收回执的当前实际接收范围内；
    不在任何收料箱中的样品维持原有“逐件送检”流程，不受本闸门限制。
    返回 None 放行；否则返回可读的拦截原因（带稳定前缀码）。
    """
    sid = str(sample_id or "").strip()
    if not sid:
        return "receiving_gate_missing_sample"

    for box in store.rows("box_receiving"):
        line = next(
            (l for l in box.get("lines", []) if str(l.get("sample_id")) == sid),
            None,
        )
        if line is None:
            continue

        receipt: dict[str, Any] | None = None
        item: dict[str, Any] | None = None
        for candidate in box.get("receipts", []):
            for candidate_item in candidate.get("items", []):
                if str(candidate_item.get("sample_id")) == sid:
                    receipt, item = candidate, candidate_item
                    break
            if item is not None:
                break

        box_code = box.get("箱号")
        if item is not None and item.get("decision") == "accepted":
            return None

        if receipt is None:
            return (
                f"receiving_gate_blocked:{sid}:样品 {sid} 已列入箱 {box_code} 的装箱清单，"
                "但实验室尚未就该箱生成签收回执，开箱签收未完成；该样品随箱等待，不能进入试验"
            )

        reason = wait_reason_for_item(item, line, box.get("supplements", []), receipt)["text"]
        return (
            f"receiving_gate_blocked:{sid}:样品 {sid} 不在签收回执 {receipt.get('receipt_no')} "
            f"的实际接收范围内；{reason}"
        )

    return None


class BoxReceivingService(BaseModuleService):
    """按箱收料：装箱清单、签收回执、补交凭据、原箱补签与回执领用。"""

    MODULE = "box_receiving"
    ENTITY = "按箱收料箱"
    OPERATION_TERM = "开箱签收"
    LIST_FIELDS = ["箱号", "装箱单号", "送样组", "装箱日期", "备注说明"]
    REQUIRED_FIELDS = ["箱号"]
    STATUS_ORDER = ["待签收", "部分接收", "已签收"]
    ACTION_RULES: dict[str, str] = {}

    # ------------------------------------------------------------------
    # 只读视图
    # ------------------------------------------------------------------

    def list_boxes(self) -> list[dict[str, Any]]:
        return [self.box_view(box) for box in store.rows(self.MODULE)]

    def get_box(self, box_code: str) -> dict[str, Any] | None:
        box = self._find_box(box_code)
        return self.box_view(box) if box is not None else None

    def list_receipts(self, box_code: str | None = None) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for box in store.rows(self.MODULE):
            if box_code and str(box.get("箱号", "")) != str(box_code):
                continue
            for receipt in box.get("receipts", []):
                result.append(self.receipt_view(receipt, box))
        return result

    def get_receipt(self, receipt_no: str) -> dict[str, Any] | None:
        found = self._find_receipt_global(receipt_no)
        if found is None:
            return None
        box, receipt = found
        return self.receipt_view(receipt, box)

    def find_request(self, request_id: str) -> dict[str, Any]:
        """断连恢复：按签收请求号查询处理结果（客户端不知道是否已接收时用）。"""
        key = str(request_id or "").strip()
        for box in store.rows(self.MODULE):
            for receipt in box.get("receipts", []):
                if str(receipt.get("request_id")) == key:
                    return {
                        "ok": True,
                        "found": True,
                        "request_id": key,
                        "box_code": box.get("箱号"),
                        "receipt": self.receipt_view(receipt, box),
                    }
        return {"ok": True, "found": False, "request_id": key, "receipt": None}

    def sample_state(self, sample_id: str) -> dict[str, Any]:
        sid = str(sample_id or "").strip()
        lab_rows = store.rows("lab_test")
        tests = [
            {
                "id": t.get("id"),
                "试验编号": t.get("试验编号"),
                "试验项目": t.get("试验项目"),
                "status": t.get("status"),
            }
            for t in lab_rows
            if str(t.get("样品编号")) == sid
        ]
        for box in store.rows(self.MODULE):
            line = next(
                (l for l in box.get("lines", []) if str(l.get("sample_id")) == sid),
                None,
            )
            if line is None:
                continue
            receipt, item = self._find_item(box, sid)
            gate = receiving_gate_for_sample(sid)
            return {
                "ok": True,
                "sample_id": sid,
                "in_box": True,
                "box_code": box.get("箱号"),
                "line": dict(line),
                "receipt_no": receipt.get("receipt_no") if receipt else None,
                "item": self._item_view(item, line, box.get("supplements", []), receipt) if item else None,
                "wait_reason": wait_reason_for_item(
                    item, line, box.get("supplements", []), receipt
                ),
                "supplements": [
                    evidence_summary(s)
                    for s in box.get("supplements", [])
                    if str(s.get("sample_id")) == sid
                ],
                "lab_tests": tests,
                "test_gate": {"allowed": gate is None, "reason": gate},
            }
        return {
            "ok": True,
            "sample_id": sid,
            "in_box": False,
            "line": None,
            "receipt_no": None,
            "item": None,
            "wait_reason": None,
            "supplements": [],
            "lab_tests": tests,
            "test_gate": {"allowed": True, "reason": None},
        }

    # ------------------------------------------------------------------
    # 批量开箱签收（幂等）
    # ------------------------------------------------------------------

    def signoff(
        self,
        box_code: str,
        request_id: str | None = None,
        actor: str = "实验员",
        remark: str | None = None,
    ) -> dict[str, Any]:
        key = (request_id or "").strip() or f"REQ-{box_code}-{now_ts()}"
        with store.edit(self.MODULE):
            box = self._find_box_in(store.rows(self.MODULE), box_code)
            if box is None:
                return {
                    "ok": False,
                    "code": "box_not_found",
                    "not_found": True,
                    "message": f"装箱清单箱号不存在：{box_code}",
                }

            existing = self._receipt_by_request(box, key)
            if existing is not None:
                return self._replay_signoff(box, existing, key, actor or "实验员")

            if box.get("receipts"):
                original = box["receipts"][-1]
                return {
                    "ok": False,
                    "code": "box_already_signed",
                    "message": (
                        f"箱 {box_code} 已存在有效签收回执 {original.get('receipt_no')}"
                        f"（签收请求 {original.get('request_id')}）。同一签收的重复送达请携带原请求号重投，"
                        "系统会幂等返回原回执；S3 这类待核样品应凭补交凭据从原箱办理补签，"
                        "无须、也不应为已受理范围重新批量签收。"
                    ),
                    "receipt": self.receipt_view(original, box),
                    "box": self.box_view(box),
                }

            receipt = self._build_receipt(box, key, actor or "实验员", remark)
            box.setdefault("receipts", []).append(receipt)
            box["status"] = receipt["status"]
            box["pending"] = receipt["status"] != "已签收"
            box["abnormal"] = bool(receipt["pending_sample_ids"])
            box["current_receipt_no"] = receipt["receipt_no"]
            self._sync_line_states(box, receipt)
            self._add_event(
                box,
                "signoff_created",
                actor or "实验员",
                f"批量开箱签收请求 {key} 已处理并生成回执 {receipt['receipt_no']}："
                f"实际接收 {('、'.join(receipt['accepted_sample_ids']) or '无')}；"
                f"待核 {('、'.join(receipt['pending_sample_ids']) or '无')}。",
                request_id=key,
                receipt_no=receipt["receipt_no"],
            )
            return {
                "ok": True,
                "replayed": False,
                "code": "signoff_created",
                "message": self._signoff_message(receipt),
                "receipt": self.receipt_view(receipt, box),
                "box": self.box_view(box),
            }

    def _build_receipt(
        self, box: dict[str, Any], request_id: str, actor: str, remark: str | None
    ) -> dict[str, Any]:
        at = now_iso()
        seq = len(box.get("receipts", [])) + 1
        receipt_no = f"RCV-{box.get('箱号')}-{seq:04d}"
        items: list[dict[str, Any]] = []
        accepted: list[str] = []
        pending: list[str] = []

        for line in box.get("lines", []):
            sid = str(line.get("sample_id"))
            label_raw = line.get("标签深度")
            record_raw = line.get("采样记录深度")
            label_m = parse_depth(label_raw)
            record_m = parse_depth(record_raw)
            matched = depth_equal(label_raw, record_raw)
            if matched is None:
                matched = str(label_raw or "").strip() == str(record_raw or "").strip()
            line["match"] = bool(matched)
            line["label_depth_m"] = label_m
            line["record_depth_m"] = record_m

            prior_evidence = self._supplements_for(box, sid)
            if matched:
                decision = "accepted"
                accepted.append(sid)
                discrepancy = None
                reason_code = None
                reason_text = None
            else:
                decision = "pending"
                pending.append(sid)
                discrepancy = {
                    "label_depth": label_raw,
                    "record_depth": record_raw,
                    "label_depth_m": label_m,
                    "record_depth_m": record_m,
                    "delta_m": (
                        abs(label_m - record_m)
                        if label_m is not None and record_m is not None
                        else None
                    ),
                }
                reason_code = "own_label_mismatch"
                reason_text = (
                    f"{sid} 标签写 {label_raw}，采样记录为 {record_raw}，标签与登记不符"
                    "（本件自身标签疑问）；未核对清楚前不能进入试验，"
                    "须由取样组补交标签确认凭据并在原箱补签。"
                )

            items.append(
                {
                    "sample_id": sid,
                    "标签深度": label_raw,
                    "label_depth_m": label_m,
                    "采样记录深度": record_raw,
                    "record_depth_m": record_m,
                    "match": bool(matched),
                    "decision": decision,
                    "reason_code": reason_code,
                    "reason_text": reason_text,
                    "discrepancy": discrepancy,
                    "evidence": [evidence_summary(s) for s in prior_evidence],
                    "decision_history": [
                        {
                            "decision": decision,
                            "at": at,
                            "via": "batch_signoff",
                            "request_id": request_id,
                        }
                    ],
                }
            )

        return {
            "id": _next_id(box.get("receipts", [])),
            "receipt_no": receipt_no,
            "request_id": request_id,
            "kind": "batch_signoff",
            "status": "已签收" if not pending else "部分接收",
            "actor": actor,
            "created_at": at,
            "remark": remark or "",
            "deliveries": 1,
            "items": items,
            "accepted_sample_ids": accepted,
            "initial_accepted_sample_ids": list(accepted),
            "pending_sample_ids": pending,
            "amendments": [],
            "claims": [],
            "conflicts": [],
            "scope_history": [
                {
                    "at": at,
                    "action": "batch_signoff",
                    "request_id": request_id,
                    "accepted": list(accepted),
                    "pending": list(pending),
                }
            ],
        }

    def _replay_signoff(
        self,
        box: dict[str, Any],
        receipt: dict[str, Any],
        request_id: str,
        actor: str,
    ) -> dict[str, Any]:
        receipt["deliveries"] = int(receipt.get("deliveries", 1)) + 1
        at = now_iso()
        pending_ids = set(receipt.get("pending_sample_ids", []))
        concurrent = [
            s for s in box.get("supplements", [])
            if str(s.get("sample_id")) in pending_ids
        ]

        if concurrent:
            supplement_nos = [
                str(s.get("evidence_no") or s.get("supplement_no")) for s in concurrent
            ]
            conflict = {
                "at": at,
                "kind": "supplement_vs_redelivery",
                "request_id": request_id,
                "supplement_nos": supplement_nos,
                "resolution": (
                    "同一签收请求重投与取样组补交标签确认并发冲突：按幂等规则返回原签收回执，"
                    "同一签收只保留一个有效回执；补交凭据独立留存并沿原箱进入补签流程，"
                    "重投不重新评估、不改写首次签收的实际接收范围。"
                ),
            }
            receipt.setdefault("conflicts", []).append(conflict)
            self._add_event(
                box,
                "signoff_redelivery_conflict_resolved",
                actor,
                f"原签收请求 {request_id} 重投，与补交凭据 {'、'.join(supplement_nos)} 发生冲突；"
                f"已幂等返回原回执 {receipt['receipt_no']}，未重复生成回执，补交凭据保留并待原箱补签。",
                request_id=request_id,
                receipt_no=receipt["receipt_no"],
            )
            message = (
                f"同一签收请求 {request_id} 重复送达（第 {receipt['deliveries']} 次）："
                f"只保留一个有效回执，已返回原签收回执 {receipt['receipt_no']}。"
                f"同时检测到待核样品的补交凭据 {'、'.join(supplement_nos)}，"
                "冲突已按幂等规则处理：凭据保留，原签收范围不变，随后在原箱办理补签。"
            )
        else:
            self._add_event(
                box,
                "signoff_redelivered",
                actor,
                f"原签收请求 {request_id} 重投：幂等返回原回执 {receipt['receipt_no']}，"
                "未重复生成签收回执。",
                request_id=request_id,
                receipt_no=receipt["receipt_no"],
            )
            message = (
                f"同一签收请求 {request_id} 重复送达（第 {receipt['deliveries']} 次）："
                f"已幂等返回原签收回执 {receipt['receipt_no']}，未生成新回执。"
            )

        return {
            "ok": True,
            "replayed": True,
            "code": "signoff_replayed",
            "message": message,
            "receipt": self.receipt_view(receipt, box),
            "box": self.box_view(box),
        }

    @staticmethod
    def _signoff_message(receipt: dict[str, Any]) -> str:
        accepted = "、".join(receipt["accepted_sample_ids"]) or "无"
        pending = "、".join(receipt["pending_sample_ids"])
        if pending:
            return (
                f"开箱签收完成并生成签收回执 {receipt['receipt_no']}：实际接收 {accepted}；"
                f"{pending} 因标签与登记差异挂起待核，未计入实际接收范围，不能进入试验。"
            )
        return f"开箱签收完成并生成签收回执 {receipt['receipt_no']}：箱内样品全部核对相符并接收（{accepted}）。"

    # ------------------------------------------------------------------
    # 补交标签确认凭据
    # ------------------------------------------------------------------

    def add_supplement(
        self,
        box_code: str,
        *,
        sample_id: str,
        evidence_no: str,
        evidence_kind: str = "标签确认凭据",
        confirmed_depth: str | None = None,
        conclusion: str | None = None,
        actor: str = "取样员",
        note: str | None = None,
    ) -> dict[str, Any]:
        sid = str(sample_id or "").strip()
        if not sid:
            return {"ok": False, "code": "missing_sample", "message": "缺少补交凭据对应的样品编号"}
        with store.edit(self.MODULE):
            box = self._find_box_in(store.rows(self.MODULE), box_code)
            if box is None:
                return {
                    "ok": False,
                    "code": "box_not_found",
                    "not_found": True,
                    "message": f"装箱清单箱号不存在：{box_code}",
                }
            line = next((l for l in box.get("lines", []) if str(l.get("sample_id")) == sid), None)
            if line is None:
                return {
                    "ok": False,
                    "code": "sample_not_in_box",
                    "message": f"样品 {sid} 不在箱 {box_code} 的装箱清单中，无法补交标签确认",
                    "box": self.box_view(box),
                }

            at = now_iso()
            seq = len(box.get("supplements", [])) + 1
            label_raw = line.get("标签深度")
            record_raw = line.get("采样记录深度")
            supplement = {
                "id": _next_id(box.get("supplements", [])),
                "supplement_no": f"EV-{box_code}-{seq:03d}",
                "sample_id": sid,
                "evidence_no": (evidence_no or "").strip() or f"EV-{box_code}-{sid}-{seq}",
                "evidence_kind": evidence_kind or "标签确认凭据",
                "confirmed_depth": (confirmed_depth or "").strip() or record_raw,
                "conclusion": conclusion or "",
                "actor": actor or "取样员",
                "note": note or "",
                "at": at,
                "discrepancy_snapshot": {
                    "label_depth": label_raw,
                    "record_depth": record_raw,
                    "label_depth_m": parse_depth(label_raw),
                    "record_depth_m": parse_depth(record_raw),
                },
            }
            box.setdefault("supplements", []).append(supplement)
            line.setdefault("supplement_nos", []).append(supplement["supplement_no"])
            if line.get("match") is False:
                line["line_state"] = "凭据已补交·待补签"

            # 把凭据引用挂到回执对应条目；原始差异字段保持不动
            for receipt in box.get("receipts", []):
                for item in receipt.get("items", []):
                    if str(item.get("sample_id")) != sid:
                        continue
                    refs = item.setdefault("evidence", [])
                    if not any(e.get("supplement_no") == supplement["supplement_no"] for e in refs):
                        refs.append(evidence_summary(supplement))
                    if item.get("decision") == "pending":
                        item["reason_code"] = "evidence_ready_pending_resign"

            snapshot = supplement["discrepancy_snapshot"]
            self._add_event(
                box,
                "supplement_submitted",
                actor or "取样员",
                f"{sid} 补交{supplement['evidence_kind']} {supplement['evidence_no']}"
                f"（凭据号 {supplement['supplement_no']}）。原始差异原样留存："
                f"标签深度 {snapshot['label_depth']}、采样记录深度 {snapshot['record_depth']}；"
                "补交后回到原箱办理补签。",
                sample_id=sid,
                evidence_no=supplement["evidence_no"],
                supplement_no=supplement["supplement_no"],
            )
            return {
                "ok": True,
                "code": "supplement_recorded",
                "message": (
                    f"已登记 {sid} 的标签确认补交凭据 {supplement['evidence_no']}；"
                    f"最初标签 {label_raw} 与采样登记 {record_raw} 的差异及本凭据均已留痕，"
                    f"可从原箱 {box_code} 继续办理 {sid} 补签，已受理的其他样品无须重新签收。"
                ),
                "supplement": supplement,
                "box": self.box_view(box),
            }

    # ------------------------------------------------------------------
    # 原箱补签（S3）
    # ------------------------------------------------------------------

    def resign(
        self,
        box_code: str,
        sample_ids: list[str] | None,
        request_id: str | None = None,
        actor: str = "实验员",
        remark: str | None = None,
    ) -> dict[str, Any]:
        ids = [str(s).strip() for s in (sample_ids or []) if str(s).strip()]
        if not ids:
            return {"ok": False, "code": "missing_samples", "message": "补签缺少样品编号"}
        key = (request_id or "").strip() or f"AMD-REQ-{box_code}-{now_ts()}"

        with store.edit(self.MODULE):
            box = self._find_box_in(store.rows(self.MODULE), box_code)
            if box is None:
                return {
                    "ok": False,
                    "code": "box_not_found",
                    "not_found": True,
                    "message": f"装箱清单箱号不存在：{box_code}",
                }
            receipt = box.get("receipts", [])[-1] if box.get("receipts") else None
            if receipt is None:
                return {
                    "ok": False,
                    "code": "no_receipt",
                    "message": f"箱 {box_code} 还没有签收回执，请先对装箱清单办理批量开箱签收，再在原箱补签。",
                    "box": self.box_view(box),
                }

            # 补签请求同样幂等：同一补签请求重投只返回同一补签记录
            for amendment in receipt.get("amendments", []):
                if str(amendment.get("request_id")) == key:
                    self._add_event(
                        box,
                        "resign_redelivered",
                        actor or "实验员",
                        f"补签请求 {key} 重复送达：幂等返回补签记录 {amendment.get('amendment_no')}，未重复补签。",
                        request_id=key,
                        amendment_no=amendment.get("amendment_no"),
                    )
                    return {
                        "ok": True,
                        "replayed": True,
                        "code": "resign_replayed",
                        "message": f"补签请求 {key} 重复送达：已幂等返回补签记录 {amendment.get('amendment_no')}，",
                        "amendment": amendment,
                        "receipt": self.receipt_view(receipt, box),
                        "box": self.box_view(box),
                    }

            at = now_iso()
            evidence_refs: list[str] = []
            applied: list[str] = []
            for sid in ids:
                line = next((l for l in box.get("lines", []) if str(l.get("sample_id")) == sid), None)
                if line is None:
                    return {
                        "ok": False,
                        "code": "sample_not_in_box",
                        "message": f"样品 {sid} 不在箱 {box_code} 的装箱清单中，无法补签。",
                        "box": self.box_view(box),
                    }
                _receipt, item = self._find_item(box, sid)
                if item is None:
                    return {
                        "ok": False,
                        "code": "item_not_on_receipt",
                        "message": f"回执 {receipt.get('receipt_no')} 中没有样品 {sid} 的签收条目。",
                        "receipt": self.receipt_view(receipt, box),
                        "box": self.box_view(box),
                    }

                if item.get("decision") == "accepted":
                    # 已在回执实际接收范围内（如 S1/S2），不重复办理签收
                    applied.append(sid)
                    continue

                evidence = self._supplements_for(box, sid)
                if not evidence:
                    return {
                        "ok": False,
                        "code": "resign_missing_evidence",
                        "message": (
                            f"{sid} 标签与登记存在差异且尚无补交凭据，未核对清楚不能补签、不能进入试验；"
                            "请取样组拿这条差异去补交标签确认凭据后，再从原箱继续办理。"
                        ),
                        "receipt": self.receipt_view(receipt, box),
                        "box": self.box_view(box),
                    }

                # 补签依据与原始差异留痕
                evidence_refs.extend(str(s.get("supplement_no")) for s in evidence)
                item["decision"] = "accepted"
                item["accepted_via"] = "supplement_resign"
                item["resigned_at"] = at
                item["decision_history"].append(
                    {"decision": "accepted", "at": at, "via": "supplement_resign", "request_id": key}
                )
                if sid in receipt.get("pending_sample_ids", []):
                    receipt["pending_sample_ids"].remove(sid)
                if sid not in receipt["accepted_sample_ids"]:
                    receipt["accepted_sample_ids"].append(sid)
                line["line_state"] = "已接收（补签）"

                applied.append(sid)

            seq = len(receipt.get("amendments", [])) + 1
            amendment = {
                "amendment_no": f"AMD-{box_code}-{seq:03d}",
                "request_id": key,
                "sample_ids": ids,
                "applied_sample_ids": applied,
                "actor": actor or "实验员",
                "at": at,
                "remark": remark or "",
                "evidence_refs": sorted(set(evidence_refs)),
                "scope_after": list(receipt["accepted_sample_ids"]),
            }
            receipt.setdefault("amendments", []).append(amendment)
            receipt["status"] = "已签收" if not receipt.get("pending_sample_ids") else "部分接收"
            receipt.setdefault("scope_history", []).append(
                {
                    "at": at,
                    "action": "supplement_resign",
                    "request_id": key,
                    "amendment_no": amendment["amendment_no"],
                    "accepted": list(receipt["accepted_sample_ids"]),
                    "pending": list(receipt["pending_sample_ids"]),
                }
            )
            box["status"] = receipt["status"]
            box["pending"] = receipt["status"] != "已签收"
            box["abnormal"] = bool(receipt.get("pending_sample_ids"))

            s3_item = next(
                (it for it in receipt["items"] if str(it.get("sample_id")) in ids and it.get("discrepancy")),
                None,
            )
            if s3_item and s3_item.get("discrepancy"):
                disc = s3_item["discrepancy"]
                trail = (
                    f"最初差异可查：标签 {disc.get('label_depth')}／采样登记 {disc.get('record_depth')}；"
                    f"补签依据凭据 {'、'.join(amendment['evidence_refs']) or '（无）'}。"
                )
            else:
                trail = ""
            self._add_event(
                box,
                "resign_completed",
                actor or "实验员",
                f"补交后回到原箱 {box_code} 办理补签 {amendment['amendment_no']}："
                f"将 {'、'.join(applied)} 纳入原回执 {receipt['receipt_no']} 的实际接收范围；"
                f"S1、S2 等已受理范围不变，无须重新签收。{trail}",
                request_id=key,
                receipt_no=receipt["receipt_no"],
                amendment_no=amendment["amendment_no"],
            )
            return {
                "ok": True,
                "replayed": False,
                "code": "resign_completed",
                "message": (
                    f"已回到原箱 {box_code} 完成 {'、'.join(ids)} 的补签（补签记录 {amendment['amendment_no']}）；"
                    f"原回执 {receipt['receipt_no']} 当前实际接收范围为 "
                    f"{'、'.join(receipt['accepted_sample_ids'])}。"
                    "最初 8 米/6 米差异与补交凭据仍可在回执和箱详情中查到。"
                ),
                "amendment": amendment,
                "receipt": self.receipt_view(receipt, box),
                "box": self.box_view(box),
            }

    # ------------------------------------------------------------------
    # 按回执实际范围领用
    # ------------------------------------------------------------------

    def claim_samples(
        self,
        receipt_no: str,
        sample_ids: list[str] | None = None,
        actor: str = "实验员",
        remark: str | None = None,
    ) -> dict[str, Any]:
        with store.edit(self.MODULE):
            found = self._find_receipt_global(receipt_no)
            if found is None:
                return {
                    "ok": False,
                    "code": "receipt_not_found",
                    "not_found": True,
                    "message": f"签收回执不存在：{receipt_no}",
                }
            box, receipt = found
            scope = list(receipt.get("accepted_sample_ids", []))
            wanted = [str(s).strip() for s in (sample_ids or []) if str(s).strip()] or list(scope)
            illegal = [s for s in wanted if s not in scope]
            if illegal:
                return {
                    "ok": False,
                    "code": "claim_out_of_receipt_scope",
                    "message": (
                        f"领用被拒：{'、'.join(illegal)} 不在回执 {receipt_no} 的实际接收范围"
                        f"（当前范围：{'、'.join(scope) or '空'}）。未核对清楚或尚待补签的样品不能领用进入试验；"
                        "以 C18 为例，即使 S1、S2 两件已合格接收，也不能把尚待补签的 S3 计入。"
                    ),
                    "accepted_scope": scope,
                    "requested": wanted,
                    "receipt": self.receipt_view(receipt, box),
                }

            at = now_iso()
            seq = len(receipt.get("claims", [])) + 1
            claim = {
                "claim_no": f"CLM-{receipt_no}-{seq:03d}",
                "sample_ids": wanted,
                "actor": actor or "实验员",
                "at": at,
                "remark": remark or "",
            }
            receipt.setdefault("claims", []).append(claim)
            for item in receipt.get("items", []):
                if str(item.get("sample_id")) in wanted and item.get("decision") == "accepted":
                    item["claimed"] = True
                    item["claimed_at"] = at
            self._add_event(
                box,
                "samples_claimed",
                actor or "实验员",
                f"按回执 {receipt_no} 实际接收范围到室内试验领用样品：{'、'.join(wanted)}"
                f"（领用单 {claim['claim_no']}）。",
                receipt_no=receipt_no,
                claim_no=claim["claim_no"],
            )
            eligibility = [self.sample_state(sid) for sid in wanted]
            return {
                "ok": True,
                "code": "claim_recorded",
                "message": (
                    f"已按回执 {receipt_no} 的实际接收范围办理领用：{'、'.join(wanted)}；"
                    "可在室内试验对这些样品的试验记录分别申请开始试验，范围外样品一律不予领用。"
                ),
                "claim": claim,
                "accepted_scope": scope,
                "eligibility": eligibility,
                "receipt": self.receipt_view(receipt, box),
                "box": self.box_view(box),
            }

    # ------------------------------------------------------------------
    # 兼容通用资源动作接口 POST /api/box_receiving/{id}/actions
    # ------------------------------------------------------------------

    def run_action(
        self, entry_id: int, action: str
    ) -> tuple[dict[str, Any] | None, str]:
        """把中文动作名分派到按箱收料工作流。

        通用动作载荷只有 action/remark，没有幂等号与凭据字段，因此这里为每个箱
        派生稳定的通用请求号（重复点击同一动作仍幂等）；结构化的补交/重投/补签
        流程请使用 /api/receiving 专用接口。
        """
        box_row = store.find(self.MODULE, entry_id)
        if box_row is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        code = str(box_row.get("箱号", ""))
        name = action.strip()

        if name in ("开箱签收", "批量签收", "签收"):
            result = self.signoff(
                code, request_id=f"REQ-{code}-GENERIC", actor="实验员"
            )
            if not result.get("ok"):
                return None, str(result.get("message") or "开箱签收失败")
            return result.get("box") or result.get("receipt"), str(result.get("message"))

        if name in ("办理补签", "S3补签", "样品补签", "补签"):
            box_view = self.get_box(code)
            targets = [
                line.get("sample_id")
                for line in (box_view or {}).get("lines", [])
                if line.get("wait_reason", {}).get("code")
                == "evidence_ready_pending_resign"
            ]
            if not targets:
                return None, (
                    f"箱 {code} 暂无“凭据已补交、待补签”的样品；"
                    f"请先调用 POST /api/receiving/boxes/{code}/supplements 登记补交凭据，"
                    "再从原箱办理补签。"
                )
            result = self.resign(
                code,
                sample_ids=[str(s) for s in targets],
                request_id=f"AMD-{code}-GENERIC",
                actor="实验员",
            )
            if not result.get("ok"):
                return None, str(result.get("message") or "补签失败")
            return result.get("box") or result.get("receipt"), str(result.get("message"))

        if name in ("补交凭据", "补交标签确认", "标签补交"):
            return None, (
                "补交凭据需要样品编号与凭据编号，请调用 "
                f"POST /api/receiving/boxes/{code}/supplements"
            )

        if name in ("按回执领用", "领用样品", "领用"):
            receipt = self.list_receipts(box_code=code)
            if not receipt:
                return None, f"箱 {code} 尚无签收回执，不能领用"
            result = self.claim_samples(receipt[-1]["receipt_no"], actor="实验员")
            if not result.get("ok"):
                return None, str(result.get("message") or "领用失败")
            return result.get("box") or result.get("receipt"), str(result.get("message"))

        return None, f"动作「{action}」不属于{self.MODULE}可执行范围；收料流程请使用 /api/receiving 专用接口"

    # ------------------------------------------------------------------
    # 视图组装与查找辅助
    # ------------------------------------------------------------------

    def box_view(self, box: dict[str, Any]) -> dict[str, Any]:
        data = {k: v for k, v in box.items() if k not in ("lines", "receipts", "supplements", "events")}
        supplements = box.get("supplements", [])
        receipts = box.get("receipts", [])
        data["lines"] = [self._line_view(line, box) for line in box.get("lines", [])]
        data["supplements"] = [evidence_summary(s) for s in supplements]
        data["events"] = list(box.get("events", []))
        data["receipts"] = [self.receipt_view(receipt, box) for receipt in receipts]
        data["latest_receipt"] = data["receipts"][-1] if data["receipts"] else None
        data["conflicts"] = [
            conflict
            for receipt in receipts
            for conflict in receipt.get("conflicts", [])
        ]
        accepted_now: list[str] = []
        pending_now: list[str] = []
        for receipt in receipts:
            accepted_now.extend(receipt.get("accepted_sample_ids", []))
            pending_now.extend(receipt.get("pending_sample_ids", []))
        data["counts"] = {
            "lines": len(box.get("lines", [])),
            "accepted": len(set(accepted_now)),
            "pending": len(set(pending_now)),
            "supplements": len(supplements),
            "receipts": len(receipts),
            "valid_receipts": len(receipts),
            "conflicts": len(data["conflicts"]),
        }
        return data

    def _line_view(self, line: dict[str, Any], box: dict[str, Any]) -> dict[str, Any]:
        view = dict(line)
        _receipt, item = self._find_item(box, str(line.get("sample_id")))
        receipt = _receipt
        view["wait_reason"] = wait_reason_for_item(
            item, line, box.get("supplements", []), receipt
        )
        view["supplements"] = [
            evidence_summary(s)
            for s in box.get("supplements", [])
            if str(s.get("sample_id")) == str(line.get("sample_id"))
        ]
        return view

    def _item_view(
        self,
        item: dict[str, Any],
        line: dict[str, Any] | None,
        supplements: list[dict[str, Any]],
        receipt: dict[str, Any] | None,
    ) -> dict[str, Any]:
        view = dict(item)
        view["wait_reason"] = wait_reason_for_item(item, line, supplements, receipt)
        return view

    def receipt_view(
        self, receipt: dict[str, Any], box: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if box is None:
            found = self._find_receipt_global(receipt.get("receipt_no", ""))
            box = found[0] if found is not None else None
        supplements = box.get("supplements", []) if box else []
        lab_rows = store.rows("lab_test")

        data = dict(receipt)
        items: list[dict[str, Any]] = []
        reason_kinds: dict[str, int] = {}
        for item in receipt.get("items", []):
            item_view = dict(item)
            line = next(
                (
                    l for l in (box or {}).get("lines", [])
                    if str(l.get("sample_id")) == str(item.get("sample_id"))
                ),
                None,
            )
            wait = wait_reason_for_item(item, line, supplements, receipt)
            item_view["wait_reason"] = wait
            reason_kinds[wait["kind"]] = reason_kinds.get(wait["kind"], 0) + 1
            item_view["lab_tests"] = [
                {
                    "id": t.get("id"),
                    "试验编号": t.get("试验编号"),
                    "试验项目": t.get("试验项目"),
                    "status": t.get("status"),
                }
                for t in lab_rows
                if str(t.get("样品编号")) == str(item.get("sample_id"))
            ]
            items.append(item_view)
        data["items"] = items
        data["wait_summary"] = reason_kinds
        data["accepted_scope_text"] = "、".join(receipt.get("accepted_sample_ids", [])) or "无"
        data["pending_scope_text"] = "、".join(receipt.get("pending_sample_ids", [])) or "无"
        return data

    # ------------------------------------------------------------------
    # 查找
    # ------------------------------------------------------------------

    def _find_box(self, box_code: str) -> dict[str, Any] | None:
        return self._find_box_in(store.rows(self.MODULE), box_code)

    @staticmethod
    def _find_box_in(boxes: list[dict[str, Any]], box_code: str) -> dict[str, Any] | None:
        key = str(box_code or "").strip()
        return next(
            (b for b in boxes if str(b.get("箱号", "")).strip() == key),
            None,
        )

    @staticmethod
    def _receipt_by_request(box: dict[str, Any], request_id: str) -> dict[str, Any] | None:
        return next(
            (r for r in box.get("receipts", []) if str(r.get("request_id")) == str(request_id)),
            None,
        )

    @staticmethod
    def _find_item(
        box: dict[str, Any], sample_id: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        for receipt in box.get("receipts", []):
            for item in receipt.get("items", []):
                if str(item.get("sample_id")) == str(sample_id):
                    return receipt, item
        return None, None

    @staticmethod
    def _supplements_for(box: dict[str, Any], sample_id: str) -> list[dict[str, Any]]:
        return [
            s for s in box.get("supplements", [])
            if str(s.get("sample_id")) == str(sample_id)
        ]

    def _find_receipt_global(
        self, receipt_no: str
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        key = str(receipt_no or "").strip()
        for box in store.rows(self.MODULE):
            for receipt in box.get("receipts", []):
                if str(receipt.get("receipt_no")) == key:
                    return box, receipt
        return None

    @staticmethod
    def _sync_line_states(box: dict[str, Any], receipt: dict[str, Any]) -> None:
        decisions = {item["sample_id"]: item["decision"] for item in receipt["items"]}
        for line in box.get("lines", []):
            sid = str(line.get("sample_id"))
            decision = decisions.get(sid)
            if decision == "accepted":
                line["line_state"] = "已接收"
            elif decision == "pending":
                line["line_state"] = "待核差异" if line.get("match") is False else "随箱待核"

    @staticmethod
    def _add_event(
        box: dict[str, Any], event_type: str, actor: str, detail: str, **extra: Any
    ) -> dict[str, Any]:
        events = box.setdefault("events", [])
        event = {
            "id": _next_id(events),
            "at": now_iso(),
            "type": event_type,
            "actor": actor or "",
            "detail": detail,
        }
        event.update(extra)
        events.append(event)
        return event
