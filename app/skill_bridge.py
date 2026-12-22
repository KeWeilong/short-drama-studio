from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from app.config import ALLOWED_DOC_NAMES, DOC_ORDER, PRODUCTION_FORMS, settings

PROJECT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,48}$")
EPISODE_ID_RE = re.compile(r"^EP\d{3}$")
# Windows device names cannot be used as directory names (mkdir fails / hangs)
WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
HISTORY_KEEP = 20

_LOADED_MODULES: dict[str, ModuleType] = {}


def _safe_load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_vendor_module(name: str, filename: str) -> ModuleType:
    if name in _LOADED_MODULES:
        return _LOADED_MODULES[name]
    script_path = settings.vendor_skill_root / "scripts" / filename
    if not script_path.exists():
        raise FileNotFoundError(f"Missing vendored short-drama script: {script_path}")
    spec = importlib.util.spec_from_file_location(name, script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load module spec from {script_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    _LOADED_MODULES[name] = module
    return module


def get_checker_module() -> ModuleType:
    return _load_vendor_module("vendor_creator_markdown_check", "creator_markdown_check.py")


def get_views_module() -> ModuleType:
    return _load_vendor_module("vendor_creator_views", "creator_views.py")


def validate_project_id(project_id: str) -> str:
    pid = (project_id or "").strip()
    if not PROJECT_ID_RE.match(pid):
        raise ValueError("project_id 仅允许 1-48 位字母、数字、下划线或短横线")
    if pid.lower() in WINDOWS_RESERVED:
        raise ValueError(f"project_id 不能使用系统保留名: {pid}")
    return pid


def validate_episode_id(episode_id: str) -> str:
    eid = (episode_id or "").strip().upper()
    if not EPISODE_ID_RE.match(eid):
        raise ValueError("episode_id 格式须为 EP001、EP002 等三位数编号")
    return eid


def project_dir(project_id: str) -> Path:
    pid = validate_project_id(project_id)
    root = settings.workspaces_root.resolve()
    target = (root / pid).resolve()
    if root not in target.parents:
        raise ValueError("非法项目路径")
    return target


def episode_dir(project_id: str, episode_id: str) -> Path:
    pdir = project_dir(project_id)
    eid = validate_episode_id(episode_id)
    return pdir / "剧集" / eid


def _run_project_tool(args: list[str]) -> tuple[int, str, str]:
    script = settings.vendor_skill_root / "scripts" / "project_tool.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(script), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        return 124, "", "project_tool 执行超时（30s）"
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _extract_project_summary(child: Path, cfg: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    fmt = cfg.get("format") if isinstance(cfg.get("format"), dict) else {}
    ca = cfg.get("creator_authority") if isinstance(cfg.get("creator_authority"), dict) else {}
    rp = ca.get("rhythm_profile") if isinstance(ca.get("rhythm_profile"), dict) else {}
    rp_choices = rp.get("choices") if isinstance(rp.get("choices"), dict) else {}
    ep_root = child / "剧集"
    episodes = (
        sorted([p.name for p in ep_root.iterdir() if p.is_dir() and EPISODE_ID_RE.match(p.name)])
        if ep_root.exists()
        else []
    )
    try:
        target_sec = int(fmt.get("target_seconds_per_episode") or 45)
    except Exception:
        target_sec = 45
    return {
        "project_id": child.name,
        "title": str(cfg.get("title") or child.name),
        "aspect_ratio": str(fmt.get("aspect_ratio") or "9:16"),
        "target_seconds": target_sec,
        "episode_count": int(fmt.get("episode_count") or 1),
        "form": str(rp_choices.get("form") or meta.get("form") or "实拍"),
        "premise": str(meta.get("premise") or ""),
        "episodes": episodes or ["EP001"],
    }


def list_projects() -> list[dict[str, Any]]:
    root = settings.workspaces_root
    root.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for child in sorted(root.iterdir()):
        cfg_file = child / "short-drama.json"
        if not child.is_dir() or not cfg_file.exists():
            continue
        cfg = _safe_load_json(cfg_file)
        meta = _safe_load_json(child / ".studio_meta.json")
        items.append(_extract_project_summary(child, cfg, meta))
    return items


def create_project(
    project_id: str,
    title: str,
    aspect_ratio: str = "9:16",
    form: str = "实拍",
    episode_count: int = 12,
    target_seconds: int = 45,
    premise: str = "",
) -> dict[str, Any]:
    clean_title = " ".join((title or "").split())
    if not clean_title:
        raise ValueError("剧名不能为空")
    clean_form = (form or "").strip()
    if clean_form not in PRODUCTION_FORMS:
        raise ValueError(f"不支持的制作形态: {clean_form}（可选：{', '.join(PRODUCTION_FORMS)}）")

    pdir = project_dir(project_id)
    if pdir.exists() and (pdir / "short-drama.json").exists():
        raise ValueError(f"项目 {project_id} 已存在")
    existed_before = pdir.exists()
    pdir.parent.mkdir(parents=True, exist_ok=True)
    try:
        rc, out, err = _run_project_tool(
            ["init", str(pdir), f"--title={clean_title}", f"--aspect-ratio={aspect_ratio}"]
        )
        if rc != 0:
            raise RuntimeError(f"project_tool init 失败: {err or out}")

        patch = {
            "rhythm_profile": {"form": clean_form, "first_hook_seconds": 3},
            "production_profile": {
                "target_video_model": "seedance-2.0 / kling-2.0",
                "video_prompt_language": "zh-CN",
                "continuation_route": "independent_starts",
            },
        }
        patch_file = pdir / ".short-drama" / "init_patch.json"
        patch_file.parent.mkdir(parents=True, exist_ok=True)
        patch_file.write_text(json.dumps(patch, ensure_ascii=False, indent=2), encoding="utf-8")

        rc2, out2, err2 = _run_project_tool(
            [
                "configure",
                str(pdir),
                "--prompt-language",
                "zh-CN",
                "--aspect-ratio",
                aspect_ratio,
                "--episode-count",
                str(max(1, min(episode_count, 200))),
                "--target-seconds",
                str(max(15, min(target_seconds, 300))),
                "--json-file",
                str(patch_file),
            ]
        )
        if rc2 != 0:
            raise RuntimeError(f"project_tool configure 失败: {err2 or out2}")

        ep1 = episode_dir(project_id, "EP001")
        ep1.mkdir(parents=True, exist_ok=True)
        (pdir / ".studio_meta.json").write_text(
            json.dumps({"premise": premise.strip(), "form": clean_form}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        if not existed_before and pdir.exists():
            shutil.rmtree(pdir, ignore_errors=True)
        raise
    return get_project_detail(project_id)


def get_project_detail(project_id: str) -> dict[str, Any]:
    pdir = project_dir(project_id)
    cfg_file = pdir / "short-drama.json"
    if not cfg_file.exists():
        raise FileNotFoundError(f"项目不存在: {project_id}")
    cfg = _safe_load_json(cfg_file)
    meta = _safe_load_json(pdir / ".studio_meta.json")
    summary = _extract_project_summary(pdir, cfg, meta)
    summary["raw_config"] = cfg
    return summary


def read_episode_documents(project_id: str, episode_id: str) -> dict[str, str | None]:
    ep = episode_dir(project_id, episode_id)
    docs: dict[str, str | None] = {}
    for doc_name in [d for _, d, _, _ in DOC_ORDER] + ["审稿意见.md"]:
        p = ep / doc_name
        if p.exists():
            txt = p.read_text(encoding="utf-8")
            docs[doc_name] = txt if txt.strip() else None
        else:
            docs[doc_name] = None
    return docs


def episode_exists(project_id: str, episode_id: str) -> bool:
    return episode_dir(project_id, episode_id).is_dir()


def assert_episode_in_plan(project_id: str, episode_id: str) -> None:
    """Write paths may only touch episodes inside the project's planned episode_count."""
    eid = validate_episode_id(episode_id)
    cfg = _safe_load_json(project_dir(project_id) / "short-drama.json")
    fmt = cfg.get("format") if isinstance(cfg.get("format"), dict) else {}
    try:
        limit = max(1, int(fmt.get("episode_count") or 1))
    except Exception:
        limit = 1
    n = int(eid[2:])
    if n < 1 or n > limit:
        raise ValueError(f"集号 {eid} 超出项目规划集数（可用 EP001–EP{limit:03d}）")


def _history_dir(project_id: str, episode_id: str) -> Path:
    return project_dir(project_id) / ".short-drama" / "history" / validate_episode_id(episode_id)


def _backup_current(project_id: str, episode_id: str, doc_name: str, new_text: str) -> None:
    cur = episode_dir(project_id, episode_id) / doc_name
    if not cur.exists():
        return
    old = cur.read_text(encoding="utf-8")
    if not old.strip() or old.strip() == new_text.strip():
        return
    hdir = _history_dir(project_id, episode_id)
    hdir.mkdir(parents=True, exist_ok=True)
    stem = Path(doc_name).stem
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    (hdir / f"{stem}.{stamp}.md").write_text(old, encoding="utf-8")
    versions = sorted(hdir.glob(f"{stem}.*.md"))
    for stale in versions[:-HISTORY_KEEP]:
        stale.unlink(missing_ok=True)


def save_episode_document(project_id: str, episode_id: str, doc_name: str, content: str) -> Path:
    if doc_name not in ALLOWED_DOC_NAMES:
        raise ValueError(f"不支持的文档名: {doc_name}")
    stripped = (content or "").replace("\r\n", "\n").strip()
    if not stripped:
        raise ValueError("文档内容不能为空，请填写有效 Markdown 正文后再保存")
    assert_episode_in_plan(project_id, episode_id)
    ep = episode_dir(project_id, episode_id)
    ep.mkdir(parents=True, exist_ok=True)
    _backup_current(project_id, episode_id, doc_name, stripped)
    target = ep / doc_name
    tmp = ep / f".{doc_name}.{uuid.uuid4().hex[:8]}.tmp"
    tmp.write_text(stripped + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return target


def restore_previous_version(project_id: str, episode_id: str, doc_name: str) -> str:
    """Swap back to the newest history snapshot that differs from the current text (toggle-able)."""
    if doc_name not in ALLOWED_DOC_NAMES:
        raise ValueError(f"不支持的文档名: {doc_name}")
    cur_path = episode_dir(project_id, episode_id) / doc_name
    cur = cur_path.read_text(encoding="utf-8") if cur_path.exists() else ""
    hdir = _history_dir(project_id, episode_id)
    stem = Path(doc_name).stem
    candidates = sorted(hdir.glob(f"{stem}.*.md"), reverse=True) if hdir.exists() else []
    for snap in candidates:
        text = snap.read_text(encoding="utf-8")
        if text.strip() and text.strip() != cur.strip():
            save_episode_document(project_id, episode_id, doc_name, text)
            snap.unlink(missing_ok=True)
            return text
    raise FileNotFoundError(f"{doc_name} 没有可恢复的历史版本")


def _classify_diagnostic(message: str) -> dict[str, str]:
    """Map raw checker message to target doc_name, entry_id and friendly hint."""
    doc_name = "分镜.md"
    head = message.split(":", 1)[0]
    if message.startswith("缺少创作文档"):
        for _, dname, _, _ in DOC_ORDER:
            if dname in message:
                doc_name = dname
                break
    elif message.startswith("剧本.md") or ("EP" in head and "-SC" in head):
        doc_name = "剧本.md"
    elif message.startswith("视觉设定.md") or message.startswith("LOCK-"):
        doc_name = "视觉设定.md"
    elif message.startswith("分镜.md") or message.startswith("SHOT-"):
        doc_name = "分镜.md"
    elif message.startswith("图片提示词.md") or message.startswith("IMG-"):
        doc_name = "图片提示词.md"
    elif (
        message.startswith("视频提示词.md")
        or message.startswith("MOTION-")
        or message.startswith("GROUP-")
        or message.startswith("MUSIC-")
    ):
        doc_name = "视频提示词.md"
    else:
        for _, dname, _, _ in DOC_ORDER:
            if dname in message:
                doc_name = dname
                break

    m = re.match(r"^([A-Z]+-[A-Z0-9-]+|EP\d{3}-SC\d{3})", message)
    entry_id = m.group(1) if m else ""

    hint = "点击「定位到文档」直接修复对应字段或标题编号后重新质检。"
    if message.startswith("缺少创作文档"):
        hint = "请依次点击左侧缺失环节的「✨ AI 生成本环节」补齐五份标准文档。"
    elif "不存在" in message or "没有对应镜头" in message:
        hint = "跨文档编号悬空：请确认上下游文档的编号拼写完全一致。"
    elif "时长" in message:
        hint = "检查分镜与视频提示词的 `- 时长：` 算术是否一致。"
    elif "提示词名称" in message:
        hint = "跨语种点名软提醒：若为纯中文提示词可忽略，或补充 `- 提示词名称：`。"
    elif "参考图" in message:
        hint = "检查 `- 输入参考图：` 语法（`无`、`REF-...` 或 `PLAN-...`）及相对路径是否存在。"

    return {"doc_name": doc_name, "entry_id": entry_id, "fix_hint": hint}


def run_quality_gate(project_id: str, episode_id: str, partial: bool = True) -> dict[str, Any]:
    pdir = project_dir(project_id)
    ep = episode_dir(project_id, episode_id)
    if not ep.exists():
        # Read paths must never create directories as a side effect
        return {
            "status": "empty",
            "passed_hard_gate": False,
            "all_five_present": False,
            "present_docs": [],
            "missing_docs": [d for _, d, _, _ in DOC_ORDER],
            "error_count": 0,
            "warning_count": 0,
            "errors": [],
            "warnings": [],
        }
    checker = get_checker_module()

    docs = read_episode_documents(project_id, episode_id)
    present_core = [d for _, d, _, _ in DOC_ORDER if docs.get(d)]
    missing_core = [d for _, d, _, _ in DOC_ORDER if not docs.get(d)]
    effective_partial = partial if missing_core else False

    res = checker.validate_episode_with_warnings(ep, pdir, partial=effective_partial)
    errors = []
    for idx, msg in enumerate(res.errors, 1):
        meta = _classify_diagnostic(msg)
        errors.append({"id": f"ERR-{idx:02d}", "severity": "ERROR", "message": msg, **meta})
    warnings = []
    for idx, msg in enumerate(res.warnings, 1):
        meta = _classify_diagnostic(msg)
        warnings.append({"id": f"WARN-{idx:02d}", "severity": "WARNING", "message": msg, **meta})

    if not present_core:
        status = "empty"
    elif errors:
        status = "blocked"
    elif missing_core:
        status = "partial_pass"
    elif warnings:
        status = "pass_with_warnings"
    else:
        status = "pass"

    return {
        "status": status,
        "passed_hard_gate": len(errors) == 0 and len(present_core) > 0,
        "all_five_present": len(missing_core) == 0,
        "present_docs": present_core,
        "missing_docs": missing_core,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def parse_episode_structured(project_id: str, episode_id: str) -> dict[str, Any]:
    docs = read_episode_documents(project_id, episode_id)
    views = get_views_module()
    core_docs = {doc_name: docs.get(doc_name) for _, doc_name, _, _ in DOC_ORDER}
    parsed = views.read_episode(episode_id, core_docs, docs.get("审稿意见.md"))
    gate = run_quality_gate(project_id, episode_id, partial=True)

    error_docs = {e["doc_name"] for e in gate["errors"]}
    warn_docs = {w["doc_name"] for w in gate["warnings"]}
    stages = []
    for key, doc_name, label, skill in DOC_ORDER:
        content = docs.get(doc_name)
        if not content:
            st = "pending"
        elif doc_name in error_docs:
            st = "error"
        elif doc_name in warn_docs:
            st = "warning"
        else:
            st = "done"
        stages.append(
            {
                "key": key,
                "doc_name": doc_name,
                "label": label,
                "skill": skill,
                "status": st,
                "char_count": len(content or ""),
            }
        )

    return {
        "project_id": project_id,
        "episode_id": episode_id,
        "stages": stages,
        "documents": docs,
        "structured": parsed,
        "quality_gate": gate,
    }


def export_and_verify(project_id: str, episode_id: str) -> dict[str, Any]:
    pdir = project_dir(project_id)
    eid = validate_episode_id(episode_id)
    export_dir = (settings.exports_dir / f"{project_id}_{eid}_delivery").resolve()
    export_dir.parent.mkdir(parents=True, exist_ok=True)
    if export_dir.exists():
        shutil.rmtree(export_dir)

    rc_exp, out_exp, err_exp = _run_project_tool(
        ["export", str(pdir), "--episode", eid, "--out", str(export_dir), "--manifest", "--overwrite"]
    )
    if rc_exp != 0:
        raise RuntimeError(f"导出失败: {err_exp or out_exp}")

    rc_ver, out_ver, err_ver = _run_project_tool(["verify", str(export_dir)])
    manifest = _safe_load_json(export_dir / "manifest.json")
    checksums_file = export_dir / "checksums.sha256"
    checksums = []
    if checksums_file.exists():
        for line in checksums_file.read_text(encoding="utf-8").splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) == 2:
                checksums.append({"sha256": parts[0], "file": parts[1].lstrip("*")})

    return {
        "export_dir": str(export_dir),
        "verified": rc_ver == 0,
        "export_output": out_exp,
        "verify_output": out_ver or err_ver,
        "file_count": len(checksums),
        "checksums": checksums,
        "manifest": manifest,
    }
