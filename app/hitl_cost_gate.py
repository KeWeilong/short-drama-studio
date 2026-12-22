from __future__ import annotations

import contextlib
import hashlib
import html
import json
import re
import sqlite3
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.skill_bridge import (
    episode_dir,
    get_views_module,
    read_episode_documents,
    run_quality_gate,
)

SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _safe_slug(raw: str) -> str:
    slug = SAFE_SLUG_RE.sub("_", (raw or "").strip()).strip("_")
    return slug or f"asset_{uuid.uuid4().hex[:6]}"


@contextlib.contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    """Always commit/rollback AND explicitly close SQLite connection (prevents Windows WinError 32 leaks)."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(settings.db_path), timeout=10.0)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init_db() -> None:
    with _conn() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS production_batches (
                batch_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                episode_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                status TEXT NOT NULL,
                confirmation_code TEXT NOT NULL,
                prompt_fingerprint TEXT NOT NULL,
                item_count INTEGER NOT NULL,
                estimated_cost_cny REAL NOT NULL,
                actual_cost_cny REAL NOT NULL DEFAULT 0.0,
                include_images INTEGER NOT NULL DEFAULT 1,
                include_keyframes INTEGER NOT NULL DEFAULT 1,
                include_videos INTEGER NOT NULL DEFAULT 1,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                decided_by TEXT,
                decided_at TEXT,
                decision_note TEXT,
                executed_at TEXT,
                items_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                project_id TEXT NOT NULL,
                episode_id TEXT NOT NULL,
                actor_role TEXT NOT NULL,
                action TEXT NOT NULL,
                detail TEXT NOT NULL,
                cost_cny REAL NOT NULL DEFAULT 0.0
            );
            """
        )


def clear_project_records(project_id: str) -> None:
    """Reset only one project's DB rows without disturbing other projects or locking the DB file."""
    init_db()
    with _conn() as con:
        con.execute("DELETE FROM production_batches WHERE project_id = ?", (project_id,))
        con.execute("DELETE FROM audit_logs WHERE project_id = ?", (project_id,))


def log_audit(
    project_id: str,
    episode_id: str,
    actor_role: str,
    action: str,
    detail: str,
    cost_cny: float = 0.0,
) -> None:
    init_db()
    with _conn() as con:
        con.execute(
            """
            INSERT INTO audit_logs (created_at, project_id, episode_id, actor_role, action, detail, cost_cny)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (_now_iso(), project_id, episode_id, actor_role, action, detail[:500], round(cost_cny, 5)),
        )


def _extract_batch_items(
    project_id: str,
    episode_id: str,
    *,
    include_images: bool,
    include_keyframes: bool,
    include_videos: bool,
) -> tuple[list[dict[str, Any]], str]:
    """Parse real IMG / SHOT / MOTION entries and compute tamper-evident SHA-256 fingerprint."""
    docs = read_episode_documents(project_id, episode_id)
    views = get_views_module()
    items: list[dict[str, Any]] = []

    if include_images and docs.get("图片提示词.md"):
        for img in views.parse_image_prompts(docs["图片提示词.md"] or ""):
            prompt_txt = (img.get("prompt") or "").strip()
            slug = _safe_slug(img["id"])
            items.append(
                {
                    "entry_id": img["id"],
                    "title": img.get("title") or img["id"],
                    "kind": "image_sheet",
                    "kind_label": "设定图",
                    "duration_s": 0,
                    "unit_cost_cny": round(settings.image_unit_cost_cny, 2),
                    "prompt": prompt_txt,
                    "output_rel": f"剧集/{episode_id}/制作成果/images/{slug}.svg",
                }
            )

    if include_keyframes and docs.get("分镜.md"):
        board = views.parse_storyboard(docs["分镜.md"] or "")
        for shot in board.get("shots", []):
            sf = (shot.get("keyframe") or "").strip()
            if not sf:
                continue
            slug = _safe_slug(shot["id"])
            items.append(
                {
                    "entry_id": shot["id"],
                    "title": shot.get("title") or shot["id"],
                    "kind": "keyframe",
                    "kind_label": "分镜首帧",
                    "duration_s": 0,
                    "unit_cost_cny": round(settings.image_unit_cost_cny, 2),
                    "prompt": sf,
                    "output_rel": f"剧集/{episode_id}/制作成果/images/{slug}_start.svg",
                }
            )

    if include_videos and docs.get("视频提示词.md"):
        for mot in views.parse_video_prompts(docs["视频提示词.md"] or ""):
            dur = float(mot.get("sec") or mot.get("duration") or 5.0)
            cost = round(dur * settings.video_per_sec_cost_cny, 2)
            slug = _safe_slug(mot["id"])
            items.append(
                {
                    "entry_id": mot["id"],
                    "title": mot.get("title") or mot["id"],
                    "kind": "video_clip",
                    "kind_label": f"视频({int(dur)}s)",
                    "duration_s": dur,
                    "unit_cost_cny": cost,
                    "prompt": (mot.get("prompt") or "").strip(),
                    "output_rel": f"剧集/{episode_id}/制作成果/videos/{slug}_preview.svg",
                }
            )

    canonical = json.dumps(
        [
            {
                "entry_id": it["entry_id"],
                "kind": it["kind"],
                "duration_s": it["duration_s"],
                "prompt": it["prompt"],
            }
            for it in items
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
    fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return items, fingerprint


def prepare_batch(
    project_id: str,
    episode_id: str,
    *,
    include_images: bool = True,
    include_keyframes: bool = True,
    include_videos: bool = True,
    provider: str = "dreamina-adapter-sim",
    created_by: str = "creator",
) -> dict[str, Any]:
    init_db()
    gate = run_quality_gate(project_id, episode_id, partial=False)
    if gate["error_count"] > 0 or not gate["all_five_present"]:
        missing = "、".join(gate["missing_docs"])
        raise ValueError(
            f"硬门禁未通过（存在 {gate['error_count']} 项 ERROR"
            + (f"，缺失文档：{missing}" if missing else "")
            + "），严禁创建付费出片批次，请先补齐并修复质量门禁报错。"
        )

    items, fingerprint = _extract_batch_items(
        project_id,
        episode_id,
        include_images=include_images,
        include_keyframes=include_keyframes,
        include_videos=include_videos,
    )
    if not items:
        raise ValueError("当前剧集没有可提交生成的提示词条目（请至少勾选一种资产类型并确保提示词非空）。")

    total_cost = round(sum(it["unit_cost_cny"] for it in items), 2)
    batch_id = f"BATCH-{uuid.uuid4().hex[:8].upper()}"
    confirm_code = f"CONFIRM {batch_id} {fingerprint[:6].upper()}"
    now = _now_iso()

    with _conn() as con:
        con.execute(
            """
            INSERT INTO production_batches (
                batch_id, project_id, episode_id, provider, status, confirmation_code,
                prompt_fingerprint, item_count, estimated_cost_cny, actual_cost_cny,
                include_images, include_keyframes, include_videos,
                created_by, created_at, items_json
            ) VALUES (?, ?, ?, ?, 'pending_approval', ?, ?, ?, ?, 0.0, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                project_id,
                episode_id,
                provider,
                confirm_code,
                fingerprint,
                len(items),
                total_cost,
                int(include_images),
                int(include_keyframes),
                int(include_videos),
                created_by,
                now,
                json.dumps(items, ensure_ascii=False),
            ),
        )

    log_audit(
        project_id,
        episode_id,
        created_by,
        "prepare_batch",
        f"创建扣费审批预览单 {batch_id}（{len(items)} 项，预估 ¥{total_cost:.2f}，指纹 {fingerprint[:10]}）",
    )
    return get_batch(batch_id)


def _row_to_batch(
    row: sqlite3.Row,
    fp_cache: dict[tuple[str, str, bool, bool, bool], str] | None = None,
) -> dict[str, Any]:
    d = dict(row)
    d["items"] = json.loads(d.pop("items_json"))
    status = d["status"]
    if status in ("pending_approval", "approved"):
        key = (
            d["project_id"],
            d["episode_id"],
            bool(d["include_images"]),
            bool(d["include_keyframes"]),
            bool(d["include_videos"]),
        )
        if fp_cache is not None and key in fp_cache:
            live_fp = fp_cache[key]
        else:
            _, live_fp = _extract_batch_items(
                d["project_id"],
                d["episode_id"],
                include_images=key[2],
                include_keyframes=key[3],
                include_videos=key[4],
            )
            if fp_cache is not None:
                fp_cache[key] = live_fp
        d["fingerprint_valid"] = live_fp == d["prompt_fingerprint"]
        d["live_fingerprint"] = live_fp
    else:
        # Non-live states (executing/executed/failed/rejected) never raise a false live-drift alarm;
        # only a batch that was invalidated because of drift reports False.
        d["fingerprint_valid"] = status != "invalidated_stale"
        d["live_fingerprint"] = d["prompt_fingerprint"]
    return d


def get_batch(batch_id: str) -> dict[str, Any]:
    init_db()
    with _conn() as con:
        row = con.execute("SELECT * FROM production_batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if row is None:
        raise FileNotFoundError(f"未找到批次: {batch_id}")
    return _row_to_batch(row)


def list_batches(project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    init_db()
    limit = max(1, min(limit, 200))
    with _conn() as con:
        if project_id:
            rows = con.execute(
                "SELECT * FROM production_batches WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM production_batches ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
    fp_cache: dict[tuple[str, str, bool, bool, bool], str] = {}
    return [_row_to_batch(r, fp_cache=fp_cache) for r in rows]


def _invalidate_batch(batch_id: str, project_id: str, episode_id: str, actor_role: str, action: str, note: str) -> None:
    with _conn() as con:
        con.execute(
            """
            UPDATE production_batches
            SET status = 'invalidated_stale', decision_note = ?
            WHERE batch_id = ? AND status IN ('pending_approval', 'approved', 'executing')
            """,
            (note, batch_id),
        )
    log_audit(project_id, episode_id, actor_role, action, note)


def decide_batch(
    batch_id: str,
    *,
    decision: str,
    actor_role: str,
    approver: str = "制片人",
    note: str = "",
) -> dict[str, Any]:
    if actor_role != "producer":
        raise PermissionError("仅制片人（producer）有权批准或驳回扣费预算单（HTTP 403）")
    if decision not in ("approved", "rejected"):
        raise ValueError("decision 仅支持 approved 或 rejected")

    batch = get_batch(batch_id)
    if batch["status"] != "pending_approval":
        raise RuntimeError(f"批次 {batch_id} 当前状态为 {batch['status']}，不可重复审批（HTTP 409）")

    if decision == "approved":
        if not batch["fingerprint_valid"]:
            _invalidate_batch(
                batch_id,
                batch["project_id"],
                batch["episode_id"],
                actor_role,
                "approval_blocked_stale",
                f"批次 {batch_id} 上游提示词在预览后已被改动，原确认码自动作废，请重新生成预览单。",
            )
            raise RuntimeError("上游提示词在创建预览后已发生修改，原确认码自动作废，请重新建单预览（HTTP 409）")
        gate = run_quality_gate(batch["project_id"], batch["episode_id"], partial=False)
        if gate["error_count"] > 0 or not gate["all_five_present"]:
            _invalidate_batch(
                batch_id,
                batch["project_id"],
                batch["episode_id"],
                actor_role,
                "approval_blocked_quality",
                f"批次 {batch_id} 审批时复检发现 {gate['error_count']} 项硬门禁 ERROR，已拦截批准并作废。",
            )
            raise RuntimeError(
                f"审批前复检发现剧集存在 {gate['error_count']} 项硬门禁 ERROR，严禁放行扣费（HTTP 409）"
            )

    now = _now_iso()
    with _conn() as con:
        cur = con.execute(
            """
            UPDATE production_batches
            SET status = ?, decided_by = ?, decided_at = ?, decision_note = ?
            WHERE batch_id = ? AND status = 'pending_approval'
            """,
            (decision, approver, now, note.strip(), batch_id),
        )
        if cur.rowcount != 1:
            raise RuntimeError(f"批次 {batch_id} 已被其他并发请求处理，不可重复审批（HTTP 409）")
    log_audit(
        batch["project_id"],
        batch["episode_id"],
        actor_role,
        f"batch_{decision}",
        f"{approver} {decision} 批次 {batch_id}（预估 ¥{batch['estimated_cost_cny']:.2f}）{note}",
    )
    return get_batch(batch_id)


def _render_preview_svg(item: dict[str, Any], episode_id: str, batch_id: str) -> str:
    """Render a strictly XML-escaped storyboard / asset preview card (SVG)."""
    is_video = item["kind"] == "video_clip"
    bg1 = "#111827" if is_video else "#1e293b"
    bg2 = "#1e3a5f" if is_video else "#334155"
    accent = "#0ea5e9" if is_video else "#38bdf8"
    badge = html.escape(
        f"VIDEO · {int(item['duration_s'])}s" if is_video else str(item["kind_label"]).upper(),
        quote=True,
    )
    entry_id = html.escape(str(item["entry_id"]), quote=True)
    title = html.escape(str(item["title"] or item["entry_id"]), quote=True)
    ep_safe = html.escape(str(episode_id), quote=True)
    batch_safe = html.escape(str(batch_id), quote=True)
    raw_prompt = str(item["prompt"] or "")
    lines = [html.escape(raw_prompt[i : i + 26], quote=True) for i in range(0, min(len(raw_prompt), 130), 26)]
    text_svg = "".join(
        f'<text x="36" y="{285 + idx * 28}" fill="#e2e8f0" font-size="16" font-family="Microsoft YaHei, sans-serif">{line}</text>'
        for idx, line in enumerate(lines)
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="540" height="540" viewBox="0 0 540 540">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{bg1}"/>
      <stop offset="100%" stop-color="{bg2}"/>
    </linearGradient>
  </defs>
  <rect width="540" height="540" rx="28" fill="url(#g)"/>
  <rect x="28" y="28" width="150" height="34" rx="17" fill="{accent}" opacity="0.22"/>
  <text x="44" y="51" fill="#7dd3fc" font-size="14" font-weight="700" font-family="Segoe UI, sans-serif">{badge}</text>
  <text x="36" y="116" fill="#ffffff" font-size="28" font-weight="700" font-family="Microsoft YaHei, sans-serif">{entry_id}</text>
  <text x="36" y="156" fill="#cbd5e1" font-size="22" font-family="Microsoft YaHei, sans-serif">{title}</text>
  <line x1="36" y1="190" x2="504" y2="190" stroke="#475569" stroke-width="1"/>
  <text x="36" y="232" fill="#94a3b8" font-size="13" font-family="Segoe UI, sans-serif">VERIFIED PROMPT SNAPSHOT · {ep_safe} · {batch_safe}</text>
  {text_svg}
  <rect x="36" y="458" width="468" height="48" rx="12" fill="#0f172a" opacity="0.65"/>
  <text x="54" y="487" fill="#34d399" font-size="14" font-weight="600" font-family="Segoe UI, sans-serif">HITL APPROVED · COST ¥{float(item['unit_cost_cny']):.2f} · SIMULATOR ADAPTER</text>
</svg>
"""


def execute_batch(batch_id: str, actor_role: str) -> dict[str, Any]:
    batch = get_batch(batch_id)
    if batch["status"] != "approved":
        raise RuntimeError(
            f"批次 {batch_id} 尚未获制片人批准（当前状态：{batch['status']}），严禁触发扣费出片（HTTP 409）"
        )

    # CRITICAL 1: Tamper check right before claiming execution lock!
    if not batch["fingerprint_valid"]:
        _invalidate_batch(
            batch_id,
            batch["project_id"],
            batch["episode_id"],
            actor_role,
            "execute_blocked_stale_hash",
            f"安全拦截：批次 {batch_id} 在批准后提示词 SHA-256 发生变化，拒绝扣费执行并作废！",
        )
        raise RuntimeError(
            "防误扣费门禁触发：批准后提示词内容已被修改（SHA-256 指纹不一致），原审批自动作废，请重新建单审批！（HTTP 409）"
        )

    # CRITICAL 2: Re-check full cross-doc quality gate (catches edits to 剧本.md / 视觉设定.md post-approval!)
    gate = run_quality_gate(batch["project_id"], batch["episode_id"], partial=False)
    if gate["error_count"] > 0 or not gate["all_five_present"]:
        _invalidate_batch(
            batch_id,
            batch["project_id"],
            batch["episode_id"],
            actor_role,
            "execute_blocked_quality_gate",
            f"安全拦截：批次 {batch_id} 执行前复检发现 {gate['error_count']} 项跨文档硬门禁 ERROR，拒绝扣费执行！",
        )
        raise RuntimeError(
            f"防误扣费门禁触发：上游剧本或视觉设定已被破坏（{gate['error_count']} 项硬门禁 ERROR），原审批已自动作废！（HTTP 409）"
        )

    # CRITICAL 3: Atomic compare-and-swap prevents concurrent double-spend!
    with _conn() as con:
        cur = con.execute(
            "UPDATE production_batches SET status = 'executing' WHERE batch_id = ? AND status = 'approved'",
            (batch_id,),
        )
        if cur.rowcount != 1:
            raise RuntimeError(f"批次 {batch_id} 正在执行或已被并发完成，禁止重复扣费（HTTP 409）")

    ep = episode_dir(batch["project_id"], batch["episode_id"]).resolve()
    media_root = (ep / "制作成果").resolve()
    updated_items = []
    try:
        for it in batch["items"]:
            rel_inside_ep = it["output_rel"].split(f"剧集/{batch['episode_id']}/", 1)[-1]
            out_path = (ep / rel_inside_ep).resolve()
            if media_root not in out_path.parents:
                raise RuntimeError(f"安全拦截：非法输出路径越界 {rel_inside_ep}")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            svg = _render_preview_svg(it, batch["episode_id"], batch_id)
            out_path.write_text(svg, encoding="utf-8")
            it_copy = dict(it)
            it_copy["status"] = "completed"
            it_copy["preview_url"] = (
                f"/api/projects/{batch['project_id']}/episodes/{batch['episode_id']}/media/{rel_inside_ep}"
            )
            updated_items.append(it_copy)
    except Exception as exc:
        with _conn() as con:
            con.execute(
                "UPDATE production_batches SET status = 'failed', decision_note = ? WHERE batch_id = ?",
                (f"执行异常中止: {exc}", batch_id),
            )
        raise

    now = _now_iso()
    actual_cost = batch["estimated_cost_cny"]
    with _conn() as con:
        con.execute(
            """
            UPDATE production_batches
            SET status = 'executed', actual_cost_cny = ?, executed_at = ?, items_json = ?
            WHERE batch_id = ? AND status = 'executing'
            """,
            (actual_cost, now, json.dumps(updated_items, ensure_ascii=False), batch_id),
        )
    log_audit(
        batch["project_id"],
        batch["episode_id"],
        actor_role,
        "execute_batch",
        f"批次 {batch_id} 通过指纹与门禁双重校验并执行完成（产出 {len(updated_items)} 份预览资产，核算 ¥{actual_cost:.2f}）",
        cost_cny=actual_cost,
    )
    return get_batch(batch_id)


def list_audit_logs(project_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    init_db()
    limit = max(1, min(limit, 300))
    with _conn() as con:
        if project_id:
            rows = con.execute(
                "SELECT * FROM audit_logs WHERE project_id = ? ORDER BY id DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [dict(r) for r in rows]


def get_cost_summary(project_id: str | None = None) -> dict[str, Any]:
    """Direct SQL aggregates: never truncated by list limits and zero disk N+1 reads."""
    init_db()
    where_clause = "WHERE project_id = ?" if project_id else ""
    params: tuple[Any, ...] = (project_id,) if project_id else ()
    with _conn() as con:
        llm_row = con.execute(
            f"SELECT COALESCE(SUM(cost_cny), 0.0) AS s FROM audit_logs {where_clause}"
            + (" AND action LIKE 'generate_%'" if project_id else " WHERE action LIKE 'generate_%'"),
            params,
        ).fetchone()
        batch_row = con.execute(
            f"""
            SELECT
                COUNT(*) AS total_batches,
                COALESCE(SUM(CASE WHEN status = 'executed' THEN actual_cost_cny ELSE 0.0 END), 0.0) AS media_cost,
                COALESCE(SUM(CASE WHEN status = 'pending_approval' THEN estimated_cost_cny ELSE 0.0 END), 0.0) AS pending_budget,
                SUM(CASE WHEN status = 'executed' THEN 1 ELSE 0 END) AS executed_batches,
                SUM(CASE WHEN status = 'invalidated_stale' THEN 1 ELSE 0 END) AS blocked_stale
            FROM production_batches {where_clause}
            """,
            params,
        ).fetchone()

    llm_cost = round(float(llm_row["s"] or 0.0), 5)
    media_cost = round(float(batch_row["media_cost"] or 0.0), 2)
    return {
        "llm_cost_cny": llm_cost,
        "media_cost_cny": media_cost,
        "total_spend_cny": round(llm_cost + media_cost, 4),
        "pending_budget_cny": round(float(batch_row["pending_budget"] or 0.0), 2),
        "total_batches": int(batch_row["total_batches"] or 0),
        "executed_batches": int(batch_row["executed_batches"] or 0),
        "blocked_stale_batches": int(batch_row["blocked_stale"] or 0),
    }
