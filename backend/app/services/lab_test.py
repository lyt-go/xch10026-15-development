"""室内试验领域服务：跨模块约束 — 试验必须以已送检样品为前提，设备状态须有效。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class LabTestService(BaseModuleService):
    MODULE = "lab_test"
    ENTITY = "试验记录"
    OPERATION_TERM = "开始试验"
    ACTION_HOLD = None
    LIST_FIELDS = ["试验编号", "样品编号", "试验项目", "试验方法", "试验结果", "试验人", "试验日期", "备注说明"]
    REQUIRED_FIELDS = ["试验编号", "样品编号", "试验项目"]
    STATUS_ORDER = ["待试验", "试验中", "已报告", "需重做"]
    ACTION_RULES = {"开始试验": "试验中", "提交报告": "已报告", "申请重做": "需重做"}
    NEGATIVE_ACTIONS = []

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """开始试验前：样品必须已送检；属于按箱收料箱的样品还必须在签收回执实际接收范围内；
           设备标定须有效。"""
        if action == "开始试验":
            sample_id = entry.get("样品编号", "")
            soil_rows = store.rows("soil_sample")
            soil = next((r for r in soil_rows if r.get("样品编号") == sample_id), None)
            if not soil:
                return f"cross_constraint_lab_test_{sample_id}_sample_not_found"
            if soil.get("status") not in ("已送检", "检测完成"):
                return f"cross_constraint_lab_test_{sample_id}_sample_not_sent"
            # 按箱收料闸门：箱内样品以签收回执实际接收范围为准，未核对清楚/待补签不得试验。
            # 延迟导入避免服务注册表循环依赖。
            from app.services.box_receiving import receiving_gate_for_sample

            receiving_error = receiving_gate_for_sample(sample_id)
            if receiving_error:
                return receiving_error
            equip_rows = store.rows("equipment_calib")
            valid_equip = any(
                r.get("status") == "已标定" and not r.get("abnormal")
                for r in equip_rows
            )
            if not valid_equip and equip_rows:
                return f"cross_constraint_lab_test_no_valid_equipment"
        if action == "提交报告":
            if not str(entry.get("试验结果", "")).strip():
                return "cross_constraint_lab_test_no_result"
        return None

    def _propagate_status_change(
        self, entry: dict[str, Any], action: str, target: str
    ) -> None:
        """提交报告后联动更新土样状态为检测完成。"""
        if action == "提交报告":
            sample_id = entry.get("样品编号", "")
            with store.edit("soil_sample"):
                soil_rows = store.rows("soil_sample")
                for soil in soil_rows:
                    if soil.get("样品编号") == sample_id:
                        soil["status"] = "检测完成"
                        soil["pending"] = False
                        soil["abnormal"] = False
                        break

    def get_tests_by_sample(self, sample_id: str) -> list[dict[str, Any]]:
        """获取某样品的所有试验记录。"""
        rows = store.rows(self.MODULE)
        return [r for r in rows if r.get("样品编号") == sample_id]

    def compute_test_summary(self, sample_id: str) -> dict[str, Any]:
        """对一个样品所有试验进行汇总统计。"""
        tests = self.get_tests_by_sample(sample_id)
        completed = sum(1 for t in tests if t.get("status") == "已报告")
        return {
            "sample_id": sample_id,
            "total_tests": len(tests),
            "completed": completed,
            "pending_tests": len(tests) - completed,
            "all_done": all(t.get("status") == "已报告" for t in tests),
        }