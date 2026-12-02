#!/usr/bin/env python3
"""C18 按箱收料场景端到端核验脚本（仅用标准库，直连运行中的后端）。

用法：
    python3 scripts/verify_c18_scenario.py [BASE_URL]
默认 BASE_URL=http://127.0.0.1:8011

脚本按任务叙述顺序驱动：
  首次批量签收（断连前已落库）→ 断连恢复查请求 → 查原回执实际范围 →
  按回执领用（S3 被拒）→ 补交凭据前分别申请 S2/S3 试验（S2 放行、S3 拦截）→
  取样组补交 S3 标签确认 → 原签收请求重投与补交冲突（幂等、唯一回执）→
  回原箱补签 S3（差异与凭据可查）→ 重复补签幂等 → 再次使用试验资格（S3 放行）。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8011"

failures: list[str] = []
checks = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global checks
    checks += 1
    flag = "PASS" if condition else "FAIL"
    print(f"[{flag}] {name}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(f"{name}: {detail}")


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    url = f"{BASE_URL}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"ok": False, "message": raw}


def main() -> int:
    status, health = call("GET", "/api/health")
    check("健康检查", status == 200 and health.get("ok") is True, str(health))

    # ---- 初始装箱清单：C18 / S1 / S2 相符，S3 标签 8 米 vs 记录 6 米 ----
    status, boxes_resp = call("GET", "/api/receiving/boxes")
    check("装箱清单列表可访问", status == 200 and boxes_resp.get("ok") is True, str(boxes_resp)[:200])
    box = next((b for b in boxes_resp.get("items", []) if b.get("箱号") == "C18"), None)
    check("种子数据含箱 C18", box is not None)
    if box is None:
        print("缺少 C18 种子数据，终止。")
        return 1
    lines = {l["sample_id"]: l for l in box["lines"]}
    check("C18 含 S1/S2/S3 三件", set(lines) == {"S1", "S2", "S3"}, str(list(lines)))
    check("S1 标签与登记相符", lines["S1"]["match"] is True)
    check("S2 标签与登记相符", lines["S2"]["match"] is True)
    check("S3 标签写 8米", str(lines["S3"]["标签深度"]) == "8米", str(lines["S3"].get("标签深度")))
    check("S3 采样记录为 6米", str(lines["S3"]["采样记录深度"]) == "6米", str(lines["S3"].get("采样记录深度")))
    check("S3 被识别为不符", lines["S3"]["match"] is False)
    check("S3 等待原因归类为自身标签疑问", lines["S3"]["wait_reason"]["kind"] == "own_label",
          str(lines["S3"].get("wait_reason")))
    check("S2 未签收前归类为随箱等待(box_cohort)",
          lines["S2"]["wait_reason"]["kind"] == "box_cohort", str(lines["S2"].get("wait_reason")))

    # ---- 首次批量开箱签收（请求发出后连接中断，服务端已落库）----
    status, sign1 = call("POST", "/api/receiving/boxes/C18/signoff",
                         {"request_id": "REQ-C18-001", "actor": "实验员"})
    check("首次签收返回 200 且 ok", status == 200 and sign1.get("ok") is True, f"{status} {sign1}"[:300])
    check("首次签收非重放", sign1.get("replayed") is False)
    receipt = sign1.get("receipt") or {}
    receipt_no = receipt.get("receipt_no")
    check("生成签收回执号", bool(receipt_no), str(receipt.get("receipt_no")))
    check("原回执实际接收范围恰为 S1、S2",
          receipt.get("accepted_sample_ids") == ["S1", "S2"], str(receipt.get("accepted_sample_ids")))
    check("S3 在待核范围", receipt.get("pending_sample_ids") == ["S3"], str(receipt.get("pending_sample_ids")))
    s3_item = next((i for i in receipt.get("items", []) if i["sample_id"] == "S3"), {})
    check("回执保留 S3 原始差异 8米/6米",
          (s3_item.get("discrepancy") or {}).get("label_depth") == "8米"
          and (s3_item.get("discrepancy") or {}).get("record_depth") == "6米",
          str(s3_item.get("discrepancy")))
    check("回执说明 S3 是本件标签疑问",
          s3_item.get("wait_reason", {}).get("kind") == "own_label", str(s3_item.get("wait_reason")))
    s2_item = next((i for i in receipt.get("items", []) if i["sample_id"] == "S2"), {})
    check("回执中 S2 已接收(accepted)", s2_item.get("decision") == "accepted"
          and s2_item.get("wait_reason", {}).get("kind") == "accepted", str(s2_item.get("wait_reason")))

    # ---- 断连恢复：按原请求号查询，不知道是否有样品被接收时可查到回执范围 ----
    status, req_resp = call("GET", "/api/receiving/requests/REQ-C18-001")
    check("断连后按请求号查到处理结果", status == 200 and req_resp.get("found") is True, str(req_resp)[:200])
    check("请求结果中的范围仍是 S1、S2",
          req_resp.get("receipt", {}).get("accepted_sample_ids") == ["S1", "S2"])

    # ---- 实验员查原签收回执 ----
    status, rcp_resp = call("GET", f"/api/receiving/receipts/{receipt_no}")
    check("查询原签收回执成功", status == 200 and rcp_resp.get("ok") is True, str(rcp_resp)[:200])
    check("原回执范围不变", rcp_resp.get("receipt", {}).get("accepted_sample_ids") == ["S1", "S2"])

    # ---- 按回执实际范围领用：S3 即使与两件合格样品同箱也必须被拒 ----
    status, claim_s3 = call("POST", f"/api/receiving/receipts/{receipt_no}/claim",
                            {"sample_ids": ["S3"], "actor": "实验员"})
    check("领用 S3 被业务拒绝(ok=false)", claim_s3.get("ok") is False, str(claim_s3)[:300])
    check("拒绝码为范围外", claim_s3.get("code") == "claim_out_of_receipt_scope", claim_s3.get("code", ""))
    check("拒绝响应给出实际范围 S1、S2", claim_s3.get("accepted_scope") == ["S1", "S2"],
          str(claim_s3.get("accepted_scope")))

    status, claim_all = call("POST", f"/api/receiving/receipts/{receipt_no}/claim",
                             {"actor": "实验员"})
    check("按回执范围领用全部已接收样品成功", claim_all.get("ok") is True, str(claim_all)[:300])
    check("领用单只含 S1、S2", claim_all.get("claim", {}).get("sample_ids") == ["S1", "S2"],
          str(claim_all.get("claim")))

    # ---- 补交凭据到达以前：分别申请开始 S2、S3 的试验 ----
    status, tests_resp = call("GET", "/api/lab_test?size=200")
    tests = {t["样品编号"]: t for t in tests_resp.get("items", []) if t.get("样品编号") in ("S1", "S2", "S3")}
    check("存在 S2/S3 试验记录", {"S2", "S3"} <= set(tests), str({k: v.get("试验编号") for k, v in tests.items()}))

    status, start_s2 = call("POST", "/api/receiving/start-test", {"sample_id": "S2"})
    check("补交前 S2 申请开始试验成功（已实际接收）", start_s2.get("ok") is True, str(start_s2)[:300])
    check("S2 试验状态变为试验中", (start_s2.get("test") or {}).get("status") == "试验中",
          str((start_s2.get("test") or {}).get("status")))

    status, start_s3 = call("POST", "/api/receiving/start-test", {"sample_id": "S3"})
    check("补交前 S3 申请开始试验被拦截", start_s3.get("ok") is False, str(start_s3)[:300])
    check("S3 拦截码 start_test_blocked", start_s3.get("code") == "start_test_blocked", start_s3.get("code", ""))
    check("S3 拦截原因归类为自身标签疑问",
          (start_s3.get("wait_reason") or {}).get("kind") == "own_label", str(start_s3.get("wait_reason")))
    check("S3 拦截信息同时包含 8米 与 6米 差异",
          "8米" in (start_s3.get("message") or "") and "6米" in (start_s3.get("message") or ""),
          start_s3.get("message", ""))

    # 通用室内试验动作接口同样执行收料闸门
    s3_test_id = tests["S3"]["id"]
    status, generic_s3 = call("POST", f"/api/lab_test/{s3_test_id}/actions", {"action": "开始试验"})
    check("通用试验动作接口也拦截 S3", generic_s3.get("ok") is False
          and "receiving_gate_blocked:S3" in (generic_s3.get("message") or ""), str(generic_s3)[:300])

    # S2 状态查询：回执应说明它是已接收（而非随箱等待）
    status, s2_state = call("GET", "/api/receiving/samples/S2/state")
    check("S2 状态查询显示试验资格放行", s2_state.get("test_gate", {}).get("allowed") is True,
          str(s2_state.get("test_gate")))
    check("S2 等待原因为 accepted", s2_state.get("wait_reason", {}).get("kind") == "accepted",
          str(s2_state.get("wait_reason")))

    # ---- 取样组补交 S3 标签确认凭据 ----
    status, supp = call("POST", "/api/receiving/boxes/C18/supplements", {
        "sample_id": "S3",
        "evidence_no": "EV-20261202-S3-01",
        "evidence_kind": "标签确认凭据",
        "confirmed_depth": "6米",
        "conclusion": "标签 8米 系书写错误，以采样记录 6米 为准",
        "actor": "取样员",
        "note": "取样组补交的标签确认单，与现场采样记录核对一致",
    })
    check("补交凭据登记成功", supp.get("ok") is True, str(supp)[:300])
    supp_no = (supp.get("supplement") or {}).get("supplement_no")
    snap = (supp.get("supplement") or {}).get("discrepancy_snapshot") or {}
    check("补交记录保留最初 8米/6米 差异快照",
          snap.get("label_depth") == "8米" and snap.get("record_depth") == "6米", str(snap))

    status, s3_state_pre = call("GET", "/api/receiving/samples/S3/state")
    check("补交后 S3 原因为凭据已到·待补签(own_label)",
          s3_state_pre.get("wait_reason", {}).get("code") == "evidence_ready_pending_resign",
          str(s3_state_pre.get("wait_reason")))
    check("S3 状态可查到补交凭据编号",
          any(e.get("evidence_no") == "EV-20261202-S3-01" for e in s3_state_pre.get("supplements", [])),
          str(s3_state_pre.get("supplements")))

    # ---- 原请求重投，与补交冲突：幂等返回同一回执，只留一个有效回执 ----
    status, redeliver = call("POST", "/api/receiving/boxes/C18/signoff",
                             {"request_id": "REQ-C18-001", "actor": "实验员"})
    check("原请求重投返回 ok", redeliver.get("ok") is True, str(redeliver)[:300])
    check("重投被识别为幂等重放", redeliver.get("replayed") is True)
    check("重投返回同一回执号", (redeliver.get("receipt") or {}).get("receipt_no") == receipt_no)
    check("重投后签收范围仍为 S1、S2（未被冲突改写）",
          (redeliver.get("receipt") or {}).get("accepted_sample_ids") == ["S1", "S2"])
    conflicts = (redeliver.get("receipt") or {}).get("conflicts", [])
    check("冲突被记录且类型为 补交vs重投",
          any(c.get("kind") == "supplement_vs_redelivery" for c in conflicts), str(conflicts))
    check("冲突处置说明保留补交凭据、不重复建单",
          any("幂等" in c.get("resolution", "") and "补交凭据" in c.get("resolution", "") for c in conflicts))

    status, receipts_list = call("GET", "/api/receiving/receipts?box_code=C18")
    check("C18 有效回执总数仍为 1", receipts_list.get("total") == 1
          and len(receipts_list.get("items", [])) == 1, str(receipts_list.get("total")))

    # 再次重复送达同一签收（模拟网络重试），依然只有一个回执
    status, redeliver2 = call("POST", "/api/receiving/boxes/C18/signoff",
                              {"request_id": "REQ-C18-001"})
    check("第三次送达仍幂等返回原回执", redeliver2.get("replayed") is True
          and (redeliver2.get("receipt") or {}).get("receipt_no") == receipt_no)
    status, receipts_list2 = call("GET", "/api/receiving/receipts?box_code=C18")
    check("多次重投后 C18 仍只有一个有效回执", receipts_list2.get("total") == 1)

    # 不同请求号再次发起整箱批量签收应被引导回原箱流程
    status, second_batch = call("POST", "/api/receiving/boxes/C18/signoff",
                                {"request_id": "REQ-C18-NEW"})
    check("对已签收箱发起新批量签收被拒绝并引导原箱补签",
          second_batch.get("ok") is False and second_batch.get("code") == "box_already_signed",
          str(second_batch)[:200])

    # ---- 补交后回到原箱办理 S3 补签 ----
    status, resign = call("POST", "/api/receiving/boxes/C18/resign", {
        "sample_ids": ["S3"],
        "request_id": "AMD-REQ-C18-S3-001",
        "actor": "实验员",
        "remark": "凭补交标签确认凭据补签 S3",
    })
    check("S3 原箱补签成功", resign.get("ok") is True, str(resign)[:400])
    amendment = resign.get("amendment") or {}
    check("生成补签记录且引用补交凭据",
          amendment.get("amendment_no", "").startswith("AMD-C18-")
          and "EV-C18-001" in amendment.get("evidence_refs", []), str(amendment))
    final_receipt = resign.get("receipt") or {}
    check("补签后原回执实际范围更新为 S1、S2、S3",
          final_receipt.get("accepted_sample_ids") == ["S1", "S2", "S3"],
          str(final_receipt.get("accepted_sample_ids")))
    check("补签后待核范围清空", final_receipt.get("pending_sample_ids") == [])
    final_s3 = next((i for i in final_receipt.get("items", []) if i["sample_id"] == "S3"), {})
    check("补签后 S3 仍可查到最初 8米/6米 差异",
          (final_s3.get("discrepancy") or {}).get("label_depth") == "8米"
          and (final_s3.get("discrepancy") or {}).get("record_depth") == "6米",
          str(final_s3.get("discrepancy")))
    check("补签后 S3 条目仍挂着补交凭据",
          any(e.get("evidence_no") == "EV-20261202-S3-01" for e in final_s3.get("evidence", [])),
          str(final_s3.get("evidence")))
    check("补签后 S3 等待原因为 accepted",
          final_s3.get("wait_reason", {}).get("kind") == "accepted", str(final_s3.get("wait_reason")))
    check("S1/S2 补签前后均未出现在补签对象中（无须重新签收）",
          amendment.get("sample_ids") == ["S3"] and amendment.get("applied_sample_ids") == ["S3"])

    # 补签请求重复送达 → 同一补签记录，不重复
    status, resign_replay = call("POST", "/api/receiving/boxes/C18/resign", {
        "sample_ids": ["S3"], "request_id": "AMD-REQ-C18-S3-001"})
    check("补签重复送达幂等", resign_replay.get("replayed") is True, str(resign_replay)[:200])
    check("回执上补签记录仍只有一条",
          len((resign_replay.get("receipt") or {}).get("amendments", [])) == 1)

    # 无凭据的其他差异样品不能补签（规则防护）
    status, no_ev = call("POST", "/api/receiving/boxes/C18/resign",
                         {"sample_ids": ["S9"], "request_id": "AMD-X"})
    check("不在装箱清单的样品补签被拒", no_ev.get("ok") is False, str(no_ev)[:200])

    # ---- 补交后再分别尝试使用实际接收的试验资格 ----
    status, s3_state_after = call("GET", "/api/receiving/samples/S3/state")
    check("补签后 S3 试验资格放行", s3_state_after.get("test_gate", {}).get("allowed") is True,
          str(s3_state_after.get("test_gate")))

    status, start_s3_after = call("POST", "/api/receiving/start-test", {"sample_id": "S3"})
    check("补签后 S3 申请开始试验成功", start_s3_after.get("ok") is True, str(start_s3_after)[:300])
    check("S3 试验状态变为试验中", (start_s3_after.get("test") or {}).get("status") == "试验中",
          str((start_s3_after.get("test") or {}).get("status")))

    # S2 此前已开始；再次尝试使用资格仍被允许（状态机幂等推进）
    status, start_s2_again = call("POST", "/api/receiving/start-test", {"sample_id": "S2"})
    check("S2 试验资格持续可用", start_s2_again.get("ok") is True, str(start_s2_again)[:200])

    # 终态汇总：唯一回执 + 一条补签 + 完整审计时间线
    status, final_box_resp = call("GET", "/api/receiving/boxes/C18")
    final_box = final_box_resp.get("box") or {}
    check("箱状态终态为已签收", final_box.get("status") == "已签收", final_box.get("status", ""))
    check("箱聚合计数：1 回执 / 1 补交 / 冲突留痕",
          final_box.get("counts", {}).get("receipts") == 1
          and final_box.get("counts", {}).get("supplements") == 1
          and final_box.get("counts", {}).get("conflicts", 0) >= 1,
          str(final_box.get("counts")))
    event_types = {e.get("type") for e in final_box.get("events", [])}
    for expected in ("signoff_created", "supplement_submitted",
                     "signoff_redelivery_conflict_resolved", "resign_completed", "samples_claimed"):
        check(f"审计事件包含 {expected}", expected in event_types, str(sorted(event_types)))

    status, audit = call("GET", "/api/receiving/audit?box_code=C18")
    check("审计时间线接口可访问", audit.get("ok") is True and len(audit.get("events", [])) >= 5)

    # 通用模块接口也能看到新模块
    status, mod_resp = call("GET", "/api/box_receiving?size=20")
    check("通用资源路由可访问 box_receiving 模块", status == 200
          and any(i.get("箱号") == "C18" for i in mod_resp.get("items", [])), str(mod_resp)[:200])

    print(f"\n共 {checks} 项检查，失败 {len(failures)} 项。")
    if failures:
        print("失败项：")
        for item in failures:
            print(" -", item)
        return 1
    print("C18 收料场景全部断言通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
