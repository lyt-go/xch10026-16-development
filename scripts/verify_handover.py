#!/usr/bin/env python3
"""班组交接场景端到端核验（仅用标准库 urllib）。

用法：
  python3 scripts/verify_handover.py [BASE_URL]
默认 BASE_URL=http://127.0.0.1:8011

覆盖任务中的全部不变量：
  A. 正式签收14米(传播暂停) -> 重复接件幂等 -> 按原号找回 ->
     地层复核按回执采用14 -> 核准13.5 -> 归档回次不动 -> 下载/接件响应丢失恢复
  B. 仅下载查看无实收 -> 核准13.5 -> 地层复核以补报首次采用13.5 -> 对照累计
  C. 挂起第12回次 -> 核清13.5 -> 同一回执确认 -> 复核采用13.5 -> 仍只计一次
  D. 新开交接不得借用已收件文件；同回次不得重复开包
  E. 钻探日志详情关联补报/交接包/接件/复核
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8011"
HNO = "HJ-ZK01-20261202-01"
SUP = "SUP-ZK01-R12-01"
PASS = 0
FAIL = 0


def call(method: str, path: str, body=None, raw=False):
    url = BASE + path
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    resp_headers = {}
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            content = resp.read()
            status = resp.status
            ctype = resp.headers.get("Content-Type", "")
            resp_headers = dict(resp.headers)
    except urllib.error.HTTPError as exc:
        content = exc.read()
        status = exc.code
        ctype = exc.headers.get("Content-Type", "") if exc.headers else ""
        if exc.headers:
            resp_headers = dict(exc.headers)
    if raw or "text/plain" in ctype:
        return status, content.decode("utf-8", errors="replace"), resp_headers
    try:
        return status, json.loads(content.decode("utf-8")), resp_headers
    except Exception:
        return status, content.decode("utf-8", errors="replace"), resp_headers


def check(name: str, cond: bool, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def reset():
    st, res, _ = call("POST", "/api/handover/reset", {})
    assert st == 200 and res.get("ok"), f"reset failed: {st} {res}"


def initial_asserts(label: str):
    st, state, _ = call("GET", "/api/handover/state")
    check(f"[{label}] health/state 200", st == 200 and state.get("ok", True) is not None, str(st))
    cum = state["cumulative"]
    check(f"[{label}] 归档11回次合计18.4", abs(cum["archived_total_m"] - 18.4) < 1e-9, str(cum["archived_total_m"]))
    check(f"[{label}] 初始权威累计32.4(18.4+14)", abs(cum["authoritative_total_m"] - 32.4) < 1e-9,
          str(cum["authoritative_total_m"]))
    pkg = state["packages"][0]
    item = pkg["items"][0]
    check(f"[{label}] 交接号正确", pkg["交接号"] == HNO)
    check(f"[{label}] 14米文件完整送达", item["depth_m"] == 14.0 and item["desk_received"] is True and bool(item["content"]))
    check(f"[{label}] 初始无正式接件", state["receipts"] == [])
    sup = state["supplements"][0]
    check(f"[{label}] 补报13.5已受理待核清", sup["补报号"] == SUP and sup["status"] == "已受理" and sup["verified"] is False)
    dl_kinds = [e["kind"] for e in pkg["events"] if e["round_no"] == 12]
    check(f"[{label}] 存在查看/下载事件但非签收", "download" in dl_kinds and "view" in dl_kinds, str(dl_kinds))
    # 归档行快照
    _, logs, _ = call("GET", "/api/drilling_log?size=200")
    arch = [r for r in logs["items"] if r.get("钻孔编号") == "ZK-01" and r.get("locked")]
    check(f"[{label}] 11条归档日志", len(arch) == 11, str(len(arch)))
    return {r["id"]: (r["进尺深度"], r["status"]) for r in arch}


def archived_unchanged(snapshot, label):
    _, logs, _ = call("GET", "/api/drilling_log?size=200")
    now = {r["id"]: (r["进尺深度"], r["status"]) for r in logs["items"] if r.get("id") in snapshot}
    check(f"[{label}] 已归档其他回次未被补报覆盖", now == snapshot, f"before={snapshot} after={now}")


# ---------------------------------------------------------------------------
print("== 场景 A：正式签收14米 + 幂等 + 按回执复核采用14 + 核准13.5 ==")
reset()
snap = initial_asserts("A初始")

# 下载响应丢失恢复：按原交接号取回包 + 重复下载同一文件
st, pkg_resp, _ = call("GET", f"/api/handover/packages/{HNO}")
check("A 按原号取回交接包(下载丢失恢复)", st == 200 and pkg_resp["package"]["交接号"] == HNO)
st, file1, hdr1 = call("GET", f"/api/handover/packages/{HNO}/download?round_no=12", raw=True)
check("A 下载文件200且含14米/原交接号/第12回次", st == 200 and "14.0 m" in file1 and HNO in file1 and "第12回次" in file1,
      f"status={st}")
st, file2, _ = call("GET", f"/api/handover/packages/{HNO}/download?round_no=12", raw=True)
check("A 重复下载内容一致(同一次交接)", file1 == file2)
st, state, _ = call("GET", "/api/handover/state")
dl_count = sum(1 for p in state["packages"] for e in p["events"] if e["kind"] == "download")
check("A 下载事件只记账不产生接件", dl_count >= 2 and len(state["receipts"]) == 0, f"dl={dl_count}")

# 领用核对（补报待核清状态）
st, elig, _ = call("GET", f"/api/handover/eligibility/{HNO}/12")
check("A 领用核对返回可按14受理且有补报警告", st == 200 and elig["ok"] and elig["can_use_now"] is True
      and any("13.5" in w for w in elig["warnings"]), json.dumps(elig, ensure_ascii=False)[:300])

# 正式签收
receipt_body = {
    "handover_no": HNO, "round_no": 12,
    "received_depth_m": 14.0, "used_depth_m": 14.0,
    "includes_late_anomaly": False,
    "handler": "李海峰", "signed_at": "2026-12-02 18:02:00",
    "idempotency_key": "KV-RECEIPT-A-001",
    "note": "现场确认原14米文件可用于本次交接，据此受理；迟到异常尚未计入",
}
st, r1, _ = call("POST", "/api/handover/receipts", receipt_body)
check("A 首次接件 ok", st == 200 and r1["ok"] and not r1.get("duplicated"), r1.get("message", ""))
rcpt = r1.get("receipt", {})
check("A 实收单记录14米", rcpt.get("实际采用量_m") == 14.0 and rcpt.get("实收进尺_m") == 14.0)
check("A 签收时间/实际经办人", rcpt.get("签收时间") == "2026-12-02 18:02:00" and rcpt.get("实际经办人") == "李海峰")
check("A 注明迟到异常未计入", rcpt.get("是否包含迟到异常") is False and "迟到异常" in rcpt.get("备注说明", ""))
receipt_no = rcpt.get("回执号")

# 接件响应丢失：同幂等键重提
st, r2, _ = call("POST", "/api/handover/receipts", receipt_body)
check("A 同幂等键重提返回原回执", r2["ok"] and r2.get("duplicated") and r2["receipt"]["回执号"] == receipt_no)
# 不同幂等键但同自然键重提
body2 = dict(receipt_body, idempotency_key="KV-RECEIPT-A-DUP")
st, r3, _ = call("POST", "/api/handover/receipts", body2)
check("A 同交接号同回次换键重提仍返回原回执", r3.get("duplicated") and r3["receipt"]["回执号"] == receipt_no)
st, state, _ = call("GET", "/api/handover/state")
check("A 接件簿只有一笔", len(state["receipts"]) == 1, str(len(state["receipts"])))
check("A 接件累计=14且台账1条", state["cumulative"]["receipt_book_total_m"] == 14.0
      and state["cumulative"]["rounds"][0]["ledger_count"] == 1,
      json.dumps(state["cumulative"]["rounds"][0], ensure_ascii=False)[:300])
# 按原交接号找回
st, rb, _ = call("GET", f"/api/handover/receipts/by-handover/{HNO}?round_no=12")
check("A 按原接件号找回接班已收14米", st == 200 and rb["receipt"]["回执号"] == receipt_no
      and rb["receipt"]["实际采用量_m"] == 14.0)
st, rsheet, _ = call("GET", f"/api/handover/receipts/{receipt_no}")
check("A 实收单可打开", st == 200 and rsheet["receipt"]["实际经办人"] == "李海峰")

# 地层复核按回执提交（补报仍待核清 —— 当场采用14）
rev_body = {"handover_no": HNO, "round_no": 12, "source": "receipt",
            "reviewer": "陈录", "idempotency_key": "KV-REVIEW-A-001",
            "note": "凭接班回执复核，采用旧14米交接文件口径，迟到异常未计入"}
st, rv, _ = call("POST", "/api/handover/stratum-reviews", rev_body)
check("A 地层复核按回执提交成功", rv["ok"], rv.get("message", ""))
review = rv.get("review", {})
check("A 复核实际采用14且来源回执", review.get("实际采用进尺_m") == 14.0
      and review.get("采用来源") == "receipt" and review.get("回执号") == receipt_no)
check("A 复核写明旧14米口径", "14" in review.get("采用来源说明", "") and receipt_no in review.get("采用来源说明", ""))
# 重复复核幂等
st, rv2, _ = call("POST", "/api/handover/stratum-reviews", rev_body)
check("A 复核重复提交幂等", rv2.get("duplicated") and rv2["review"]["复核号"] == review.get("复核号"))
st, state, _ = call("GET", "/api/handover/state")
stratum = next(s for s in state["strata"] if s["id"] == 4)
check("A 地层记录已复核并回写采用14", stratum["status"] == "已复核" and stratum["复核采用进尺_m"] == 14.0
      and stratum["关联回执号"] == receipt_no)
r_now = next(r for r in state["receipts"] if r["回执号"] == receipt_no)
check("A 回执状态=已采用且传播标记", r_now["接件状态"] == "已采用" and r_now["propagated_to_stratum"] is True)
check("A 复核采用累计=14", state["cumulative"]["review_adoption_total_m"] == 14.0)
# 没有新增交接包
check("A 未重新给同班交接这一回次", len(state["packages"]) == 1, str(len(state["packages"])))

# 钻探日志详情关联
st, links, _ = call("GET", "/api/handover/drilling-logs/15/links")
lk = links.get("links", {})
check("A 日志详情关联包/补报/回执/复核", lk.get("package") and lk.get("supplement")
      and lk.get("receipt") and lk.get("review"), json.dumps({k: bool(v) for k, v in lk.items()}, ensure_ascii=False))
st, logdetail, _ = call("GET", "/api/drilling_log/15")
check("A 通用日志详情带handover_links", logdetail.get("handover_links") is not None
      and logdetail["handover_links"].get("receipt") is not None)

# 原班随后核准 13.5
st, vf, _ = call("POST", f"/api/handover/supplements/{SUP}/verify",
                 {"verifier": "周建国", "opinion": "现场量测复核属实，同意13.5m"})
check("A 核准13.5成功", vf["ok"] and vf["supplement"]["verified"] is True
      and vf["supplement"]["verified_depth_m"] == 13.5, vf.get("message", ""))
st, vf2, _ = call("POST", f"/api/handover/supplements/{SUP}/verify", {})
check("A 核准重复调用幂等", vf2.get("duplicated") is True)
archived_unchanged(snap, "A核准后")
st, state, _ = call("GET", "/api/handover/state")
log12 = next(r for r in state["drilling_logs"] if r["id"] == 15)
check("A 第12回次日志原始14未被补报覆盖(保留原报)", log12["进尺深度"] == "14.0m"
      and log12.get("核准进尺_m") == 13.5, str(log12.get("进尺深度")))
check("A 权威累计仍按已收回执14(18.4+14=32.4)", abs(state["cumulative"]["authoritative_total_m"] - 32.4) < 1e-9)
print("  -- 场景A完成 --")

# ---------------------------------------------------------------------------
print("== 场景 B：只有下载查看、尚未实收；13.5核清后补报首次采用 ==")
reset()
snap_b = initial_asserts("B初始")
# 再制造几次下载/查看（模拟接件簿只有查看下载）
call("GET", f"/api/handover/packages/{HNO}/download?round_no=12", raw=True)
call("GET", f"/api/handover/packages/{HNO}/download?round_no=12", raw=True)
st, state, _ = call("GET", "/api/handover/state")
check("B 接件簿为空(只有下载)", state["receipts"] == [] and state["cumulative"]["receipt_book_total_m"] == 0.0)

# 未核清时用补报来源提交必须被拒
st, bad, _ = call("POST", "/api/handover/stratum-reviews",
                  {"handover_no": HNO, "round_no": 12, "source": "supplement", "reviewer": "陈录"})
check("B 补报未核清时禁止采用", bad["ok"] is False and bad.get("code") == "supplement_not_verified",
      json.dumps(bad, ensure_ascii=False)[:200])
# 无回执时用回执来源提交必须被拒（下载不能当签）
st, bad2, _ = call("POST", "/api/handover/stratum-reviews",
                   {"handover_no": HNO, "round_no": 12, "source": "receipt", "reviewer": "陈录"})
check("B 只有下载无实收时回执来源被拒", bad2["ok"] is False and bad2.get("code") == "review_requires_receipt",
      json.dumps(bad2, ensure_ascii=False)[:200])

# 核准 13.5
st, vf, _ = call("POST", f"/api/handover/supplements/{SUP}/verify", {"verifier": "周建国"})
check("B 核准13.5", vf["ok"] and vf["supplement"]["verified_depth_m"] == 13.5)
# 地层复核以补报首次采用
st, rv, _ = call("POST", "/api/handover/stratum-reviews",
                 {"handover_no": HNO, "round_no": 12, "source": "supplement", "reviewer": "陈录",
                  "idempotency_key": "KV-REVIEW-B-001"})
check("B 复核以已核13.5首次采用", rv["ok"] and rv["review"]["实际采用进尺_m"] == 13.5
      and rv["review"]["采用来源"] == "supplement" and rv["review"]["回执号"] is None
      and rv["review"]["补报号"] == SUP, rv.get("message", ""))
check("B 说明中写明首次采用且旧下载不算签", "首次采用" in rv["review"]["采用来源说明"]
      and "下载" in rv["review"]["采用来源说明"])
st, state, _ = call("GET", "/api/handover/state")
check("B 接件簿仍为空(下载未变签收)", len(state["receipts"]) == 0)
cum = state["cumulative"]
check("B 接件累计0、复核采用累计13.5、权威累计31.9",
      cum["receipt_book_total_m"] == 0.0 and abs(cum["review_adoption_total_m"] - 13.5) < 1e-9
      and abs(cum["authoritative_total_m"] - 31.9) < 1e-9, json.dumps(cum, ensure_ascii=False)[:400])
stratum = next(s for s in state["strata"] if s["id"] == 4)
check("B 地层回写采用13.5补报来源", stratum["status"] == "已复核" and stratum["复核采用进尺_m"] == 13.5
      and "13.5" in stratum["复核采用来源"])
archived_unchanged(snap_b, "B复核后")
print("  -- 场景B完成 --")

# ---------------------------------------------------------------------------
print("== 场景 C：补报待核清时挂起 -> 核清 -> 同一回执确认13.5 -> 复核 ==")
reset()
snap_c = initial_asserts("C初始")
# 挂起登记
st, sp, _ = call("POST", "/api/handover/receipts",
                 {"handover_no": HNO, "round_no": 12, "mode": "suspend",
                  "handler": "李海峰", "idempotency_key": "KV-RC-C-SUSP",
                  "note": "第12回次挂起，等原班核清13.5"})
check("C 挂起接件成功", sp["ok"] and sp["receipt"]["接件状态"] == "挂起待核"
      and sp["receipt"]["counted"] is False, sp.get("message", ""))
susp_no = sp["receipt"]["回执号"]
st, state, _ = call("GET", "/api/handover/state")
check("C 挂起不计入接件累计/台账有效计数0", state["cumulative"]["receipt_book_total_m"] == 0.0
      and state["cumulative"]["rounds"][0]["ledger_count"] == 0)
# 挂起状态下复核被拒
st, bad, _ = call("POST", "/api/handover/stratum-reviews",
                  {"handover_no": HNO, "round_no": 12, "source": "receipt"})
check("C 挂起回执不能提交复核", bad["ok"] is False and bad.get("code") == "receipt_suspended")
# 核清
call("POST", f"/api/handover/supplements/{SUP}/verify", {"verifier": "周建国"})
# 同一回执确认13.5（重投）
st, cf, _ = call("POST", f"/api/handover/receipts/{susp_no}/confirm",
                 {"used_depth_m": 13.5, "includes_late_anomaly": True, "handler": "李海峰"})
check("C 同一回执确认13.5", cf["ok"] and cf["receipt"]["回执号"] == susp_no
      and cf["receipt"]["实际采用量_m"] == 13.5 and cf["receipt"]["counted"] is True, cf.get("message", ""))
# 再次重提接件（原自然键）仍只返回这一笔
st, dup, _ = call("POST", "/api/handover/receipts",
                  {"handover_no": HNO, "round_no": 12, "received_depth_m": 14.0,
                   "used_depth_m": 14.0, "handler": "李海峰", "idempotency_key": "KV-RC-C-REPOST"})
check("C 核清后重投接件仍返回同一回执", dup.get("duplicated") and dup["receipt"]["回执号"] == susp_no
      and dup["receipt"]["实际采用量_m"] == 13.5)
st, state, _ = call("GET", "/api/handover/state")
check("C 接件簿仍只有一笔且累计13.5、台账一条", len(state["receipts"]) == 1
      and state["cumulative"]["receipt_book_total_m"] == 13.5
      and state["cumulative"]["rounds"][0]["ledger_count"] == 1,
      json.dumps(state["cumulative"]["rounds"][0], ensure_ascii=False)[:300])
# 自动复核 -> 应走回执13.5
st, rv, _ = call("POST", "/api/handover/stratum-reviews",
                 {"handover_no": HNO, "round_no": 12, "source": "auto", "reviewer": "陈录"})
check("C 自动复核采用回执13.5", rv["ok"] and rv["review"]["实际采用进尺_m"] == 13.5
      and rv["review"]["采用来源"] == "receipt" and rv["review"]["回执号"] == susp_no, rv.get("message", ""))
st, state, _ = call("GET", "/api/handover/state")
check("C 权威累计31.9且复核累计13.5", abs(state["cumulative"]["authoritative_total_m"] - 31.9) < 1e-9
      and abs(state["cumulative"]["review_adoption_total_m"] - 13.5) < 1e-9)
archived_unchanged(snap_c, "C全流程后")
print("  -- 场景C完成 --")

# ---------------------------------------------------------------------------
print("== 场景 D：新开交接不得借用已收件文件；同回次不得重复开包 ==")
reset()
st, newpkg, _ = call("POST", "/api/handover/packages", {
    "钻孔编号": "ZK-01", "班次": "深夜班（00:00-08:00）", "原班经办人": "赵三班",
    "接班经办人": "孙四", "rounds": [{"round_no": 13, "depth_m": 2.2, "core_recovery": "96%"}]})
check("D 为新回次第13回次导出新交接包", newpkg["ok"] and newpkg["package"]["items"][0]["round_no"] == 13
      and newpkg["package"]["items"][0]["file_id"] != "F-ZK01-R12-140", newpkg.get("message", ""))
new_hno = newpkg["package"]["交接号"]
check("D 新包有独立文件内容与编号", "第13回次" in newpkg["package"]["items"][0]["content"]
      and "2.2 m" in newpkg["package"]["items"][0]["content"])
# 借用第12回次已送达文件
st, borrow, _ = call("POST", "/api/handover/packages", {
    "钻孔编号": "ZK-01", "班次": "试开班", "原班经办人": "试",
    "reuse_file_id": "F-ZK01-R12-140"})
check("D 借用已收件14米文件被拒", borrow["ok"] is False and borrow.get("code") == "file_already_received",
      json.dumps(borrow, ensure_ascii=False)[:250])
# 同回次重复开包（第12回次已有包）
st, dupround, _ = call("POST", "/api/handover/packages", {
    "钻孔编号": "ZK-01", "班次": "重复班", "原班经办人": "试",
    "rounds": [{"round_no": 12, "depth_m": 14.0}]})
check("D 第12回次重复开包被拒", dupround["ok"] is False and dupround.get("code") == "round_already_in_handover",
      json.dumps(dupround, ensure_ascii=False)[:250])
# 幂等开包：同一幂等键的两次提交（模拟开包响应丢失后重投）返回同一包
pkg_body = {"钻孔编号": "ZK-01", "班次": "凌晨班（02:00-10:00）", "原班经办人": "钱五",
            "接班经办人": "孙四", "rounds": [{"round_no": 14, "depth_m": 2.0}],
            "idempotency_key": "KV-PKG-D-1"}
st, np2, _ = call("POST", "/api/handover/packages", pkg_body)
st, np3, _ = call("POST", "/api/handover/packages", pkg_body)
check("D 开包幂等返回同一包", np2["ok"] and np3.get("duplicated")
      and np3["package"]["交接号"] == np2["package"]["交接号"]
      and len(np3["package"]["items"]) == 1,
      json.dumps({"np2": np2.get("code") or np2.get("message"), "np3": np3.get("code") or np3.get("message")}, ensure_ascii=False))
print("  -- 场景D完成 --")

# ---------------------------------------------------------------------------
print("== 场景 E：通用资源路由与动作分派 ==")
reset()
st, lst, _ = call("GET", "/api/handover_receipt?size=20")
check("E 通用路由列出接件模块(空)", st == 200 and lst["total"] == 0)
st, lst2, _ = call("GET", "/api/crew_supplement?size=20")
check("E 通用路由列出补报模块", st == 200 and lst2["total"] == 1 and lst2["items"][0]["补报号"] == SUP)
st, act, _ = call("POST", f"/api/crew_supplement/{SUP and 1}/actions", {"action": "核准更正"})
check("E 通用动作核准补报生效", act["ok"] and act["entry"]["verified"] is True, act.get("message", ""))
st, hp, _ = call("GET", "/api/handover")
check("E GET /api/handover 枢纽可用", st == 200 and hp["total"] >= 1)
st, docs, _ = call("GET", "/openapi.json")
if not isinstance(docs, dict):
    # 经 Vite 代理时只转发 /api；改用 /api/handover/guide 验证端点登记
    st, guide, _ = call("GET", "/api/handover/guide")
    paths = [e["path"] for e in guide.get("endpoints", [])] if isinstance(guide, dict) else []
    check("E 交接端点已登记(guide)", st == 200 and any(p == "/api/handover/receipts" for p in paths)
          and any(p == "/api/handover/stratum-reviews" for p in paths), str(paths)[:200])
else:
    check("E OpenAPI 已注册交接端点", st == 200 and "/api/handover/receipts" in docs.get("paths", {})
          and "/api/handover/stratum-reviews" in docs.get("paths", {}))
print("  -- 场景E完成 --")

print(f"\n==== 结果：{PASS} 通过 / {FAIL} 失败 ====")
sys.exit(1 if FAIL else 0)
