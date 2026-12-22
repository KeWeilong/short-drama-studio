from __future__ import annotations

import shutil
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from app.config import DOC_ORDER, PRODUCTION_FORMS, PROJECT_ROOT, ROLE_LABELS, settings
from app.hitl_cost_gate import (
    clear_project_records,
    decide_batch,
    execute_batch,
    get_cost_summary,
    init_db,
    list_audit_logs,
    list_batches,
    log_audit,
    prepare_batch,
)
from app.llm_stage_runner import generate_stage
from app.skill_bridge import (
    create_project,
    episode_dir,
    episode_exists,
    export_and_verify,
    get_project_detail,
    list_projects,
    parse_episode_structured,
    restore_previous_version,
    run_quality_gate,
    save_episode_document,
)

DEMO_PROJECT_ID = "chaoxi_pawnshop"
DEMO_EPISODE_ID = "EP001"


def ensure_demo_project(force_reset: bool = False) -> None:
    init_db()
    settings.workspaces_root.mkdir(parents=True, exist_ok=True)
    pdir = settings.workspaces_root / DEMO_PROJECT_ID
    if force_reset and pdir.exists():
        shutil.rmtree(pdir)
    if not (pdir / "short-drama.json").exists():
        create_project(
            project_id=DEMO_PROJECT_ID,
            title="潮汐当铺",
            aspect_ratio="9:16",
            form="实拍",
            episode_count=12,
            target_seconds=45,
            premise="闽南老港深夜的神秘当铺只收记忆不收金银，少女林晚典当三年前暴雨夜的恐惧，只为追查失踪哥哥的最后行踪。",
        )
        for stage_key, _, _, _ in DOC_ORDER:
            generate_stage(DEMO_PROJECT_ID, DEMO_EPISODE_ID, stage_key, force_mode="mock")
        generate_stage(DEMO_PROJECT_ID, DEMO_EPISODE_ID, "review", force_mode="mock")
        log_audit(
            DEMO_PROJECT_ID,
            DEMO_EPISODE_ID,
            "system",
            "seed_demo",
            "初始化演示短剧《潮汐当铺》EP001（45s/6镜，五文档+审稿齐全，0 ERROR）",
        )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_demo_project(force_reset=False)
    yield


app = FastAPI(
    title="剧坊 Studio — ShortDrama Visual Production Pipeline",
    version="1.0.0",
    lifespan=lifespan,
)

# NOTE: deliberately NO CORS middleware. The console is served same-origin, and a wildcard CORS
# policy would let any website the user visits call this local API (role is a plain header).


def _require_episode(project_id: str, episode_id: str) -> None:
    get_project_detail(project_id)
    if not episode_exists(project_id, episode_id):
        raise FileNotFoundError(f"剧集不存在: {episode_id}")


class CreateProjectRequest(BaseModel):
    project_id: str = Field(..., min_length=1, max_length=48)
    title: str = Field(..., min_length=1, max_length=80)
    aspect_ratio: Literal["9:16", "16:9", "3:4", "1:1"] = "9:16"
    form: Literal["实拍", "国漫二次元", "二维动态漫", "风格化三维", "水墨笔触", "Q版表达"] = "实拍"
    episode_count: int = Field(12, ge=1, le=200)
    target_seconds: int = Field(45, ge=15, le=300)
    premise: str = Field("", max_length=1000)


class SaveDocRequest(BaseModel):
    content: str = Field(..., max_length=200_000)


class GenerateStageRequest(BaseModel):
    instruction: str = Field("", max_length=1000)
    mode: Literal["auto", "mock", "live"] = "auto"


class PrepareBatchRequest(BaseModel):
    include_images: bool = True
    include_keyframes: bool = True
    include_videos: bool = True
    provider: str = Field("dreamina-adapter-sim", max_length=64)


class BatchDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    approver: str = Field("林制片", max_length=48)
    note: str = Field("", max_length=300)


def _norm_role(x_user_role: str | None) -> str:
    role = (x_user_role or "creator").strip().lower()
    return role if role in ROLE_LABELS else "creator"


@app.get("/", response_class=HTMLResponse)
def serve_index():
    html_file = PROJECT_ROOT / "web" / "index.html"
    return HTMLResponse(html_file.read_text(encoding="utf-8"))


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "service": "short-drama-studio",
        "llm_mode": settings.llm_mode,
        "llm_model": settings.llm_model,
    }


@app.get("/api/config")
def get_config():
    return {
        "llm_mode": settings.llm_mode,
        "llm_model": settings.llm_model,
        "production_forms": PRODUCTION_FORMS,
        "roles": ROLE_LABELS,
        "pricing": {
            "image_unit_cost_cny": settings.image_unit_cost_cny,
            "video_per_sec_cost_cny": settings.video_per_sec_cost_cny,
        },
        "stages": [
            {"key": k, "doc_name": d, "label": l, "skill": s} for k, d, l, s in DOC_ORDER
        ],
    }


@app.get("/api/projects")
def api_list_projects():
    return {"projects": list_projects()}


@app.post("/api/projects")
def api_create_project(
    req: CreateProjectRequest,
    x_user_role: str | None = Header(default="creator"),
):
    role = _norm_role(x_user_role)
    try:
        detail = create_project(
            project_id=req.project_id,
            title=req.title,
            aspect_ratio=req.aspect_ratio,
            form=req.form,
            episode_count=req.episode_count,
            target_seconds=req.target_seconds,
            premise=req.premise,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    log_audit(detail["project_id"], "EP001", role, "create_project", f"新建短剧项目《{detail['title']}》({detail['form']} / {detail['aspect_ratio']})")
    return detail


@app.get("/api/projects/{project_id}/episodes/{episode_id}")
def api_get_episode(project_id: str, episode_id: str):
    try:
        _require_episode(project_id, episode_id)
        detail = get_project_detail(project_id)
        data = parse_episode_structured(project_id, episode_id)
        data["project"] = detail
        return data
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.put("/api/projects/{project_id}/episodes/{episode_id}/docs/{doc_name}")
def api_save_doc(
    project_id: str,
    episode_id: str,
    doc_name: str,
    req: SaveDocRequest,
    x_user_role: str | None = Header(default="creator"),
):
    role = _norm_role(x_user_role)
    try:
        get_project_detail(project_id)
        save_episode_document(project_id, episode_id, doc_name, req.content)
        gate = run_quality_gate(project_id, episode_id, partial=True)
        log_audit(project_id, episode_id, role, "edit_doc", f"人工保存 {doc_name}（当前 ERROR={gate['error_count']}，WARNING={gate['warning_count']}）")
        return {"saved": True, "doc_name": doc_name, "quality_gate": gate}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/episodes/{episode_id}/docs/{doc_name}/restore")
def api_restore_doc(
    project_id: str,
    episode_id: str,
    doc_name: str,
    x_user_role: str | None = Header(default="creator"),
):
    role = _norm_role(x_user_role)
    try:
        _require_episode(project_id, episode_id)
        restore_previous_version(project_id, episode_id, doc_name)
        gate = run_quality_gate(project_id, episode_id, partial=True)
        log_audit(project_id, episode_id, role, "restore_doc", f"恢复 {doc_name} 至上一版（ERROR={gate['error_count']}）")
        return {"restored": True, "doc_name": doc_name, "quality_gate": gate}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/episodes/{episode_id}/generate/{stage_key}")
def api_generate_stage(
    project_id: str,
    episode_id: str,
    stage_key: str,
    req: GenerateStageRequest,
    x_user_role: str | None = Header(default="creator"),
):
    role = _norm_role(x_user_role)
    try:
        force_mode = None if req.mode == "auto" else req.mode
        result = generate_stage(
            project_id,
            episode_id,
            stage_key,
            instruction=req.instruction,
            force_mode=force_mode,
        )
        log_audit(
            project_id,
            episode_id,
            role,
            f"generate_{stage_key}",
            f"生成 {result['doc_name']}（模式={result['used_mode']}，模型={result['model_used']}，耗时={result['latency_ms']}ms，ERROR={result['quality_gate']['error_count']}）",
            cost_cny=result["cost_cny"],
        )
        return result
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/episodes/{episode_id}/check")
def api_check_episode(
    project_id: str,
    episode_id: str,
    partial: bool = Query(default=False),
):
    try:
        _require_episode(project_id, episode_id)
        return run_quality_gate(project_id, episode_id, partial=partial)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/batches")
def api_list_batches(
    project_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    return {"batches": list_batches(project_id=project_id, limit=limit)}


@app.post("/api/projects/{project_id}/episodes/{episode_id}/batches/prepare")
def api_prepare_batch(
    project_id: str,
    episode_id: str,
    req: PrepareBatchRequest,
    x_user_role: str | None = Header(default="creator"),
):
    role = _norm_role(x_user_role)
    try:
        get_project_detail(project_id)
        return prepare_batch(
            project_id,
            episode_id,
            include_images=req.include_images,
            include_keyframes=req.include_keyframes,
            include_videos=req.include_videos,
            provider=req.provider,
            created_by=role,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/batches/{batch_id}/decision")
def api_decide_batch(
    batch_id: str,
    req: BatchDecisionRequest,
    x_user_role: str | None = Header(default="creator"),
):
    role = _norm_role(x_user_role)
    try:
        return decide_batch(
            batch_id,
            decision=req.decision,
            actor_role=role,
            approver=req.approver,
            note=req.note,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/batches/{batch_id}/execute")
def api_execute_batch(
    batch_id: str,
    x_user_role: str | None = Header(default="creator"),
):
    role = _norm_role(x_user_role)
    try:
        return execute_batch(batch_id, actor_role=role)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/projects/{project_id}/episodes/{episode_id}/export")
def api_export_episode(
    project_id: str,
    episode_id: str,
    x_user_role: str | None = Header(default="creator"),
):
    role = _norm_role(x_user_role)
    try:
        _require_episode(project_id, episode_id)
        result = export_and_verify(project_id, episode_id)
        log_audit(
            project_id,
            episode_id,
            role,
            "export_verify",
            f"一键导出交付包并验包：verified={result['verified']}，文件数={result['file_count']}",
        )
        return result
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/projects/{project_id}/episodes/{episode_id}/media/{rel_path:path}")
def api_serve_media(project_id: str, episode_id: str, rel_path: str):
    try:
        ep = episode_dir(project_id, episode_id).resolve()
        media_root = (ep / "制作成果").resolve()
        target = (ep / rel_path).resolve()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if media_root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="媒体产物不存在或路径越界")
    media_type = "image/svg+xml" if target.suffix.lower() == ".svg" else None
    headers = {
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
    }
    return FileResponse(target, media_type=media_type, headers=headers)


@app.get("/api/audit")
def api_audit(
    project_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
):
    return {
        "summary": get_cost_summary(project_id=project_id),
        "logs": list_audit_logs(project_id=project_id, limit=limit),
    }


@app.post("/api/demo/reset")
def api_reset_demo(x_user_role: str | None = Header(default="creator")):
    role = _norm_role(x_user_role)
    if role != "producer":
        raise HTTPException(status_code=403, detail="仅制片人（producer）可执行演示数据重置")
    clear_project_records(DEMO_PROJECT_ID)
    if settings.exports_dir.exists():
        for exp in settings.exports_dir.glob(f"{DEMO_PROJECT_ID}_*"):
            if exp.is_dir():
                shutil.rmtree(exp, ignore_errors=True)
    ensure_demo_project(force_reset=True)
    return {"reset": True, "project_id": DEMO_PROJECT_ID, "episode_id": DEMO_EPISODE_ID}
