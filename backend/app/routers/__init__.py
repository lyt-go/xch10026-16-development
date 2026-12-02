"""业务路由汇总：交接台专用路由在前，通用资源路由按模块 key 分派。"""
from app.routers import handover, resource

# handover 路由包含 /api/handover/receipts 等两段式路径，
# 必须先于 resource 的 /api/{module}/{entry_id} 注册，避免被 int 路径参数抢先匹配。
ROUTERS = [handover, resource]
