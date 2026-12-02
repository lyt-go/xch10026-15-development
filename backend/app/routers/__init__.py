"""业务路由汇总：专用收料路由在前，通用资源路由在后。

通用资源路由的详情/动作路径使用 ``{entry_id:int}`` 转换器，只匹配数字主键，
因此 /api/receiving/... 这类两段以上的专用路径不会被 /api/{module}/{entry_id} 吞掉。
"""
from __future__ import annotations

from app.routers import receiving, resource

ROUTERS = [receiving, resource]
