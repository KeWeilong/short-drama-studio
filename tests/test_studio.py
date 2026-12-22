from __future__ import annotations

import concurrent.futures
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.hitl_cost_gate import _render_preview_svg, _safe_slug, decide_batch, execute_batch, get_cost_summary, prepare_batch
from app.llm_stage_runner import _extract_markdown_body
from app.main import DEMO_EPISODE_ID, DEMO_PROJECT_ID, app, ensure_demo_project
from app.skill_bridge import run_quality_gate, save_episode_document


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "workspaces_root", tmp_path / "workspaces")
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "llm_mode", "mock")
    ensure_demo_project(force_reset=True)
    with TestClient(app) as c:
        yield c


def test_demo_seed_passes_real_checker_zero_errors_and_warnings(client: TestClient):
    res = client.get(f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}")
    assert res.status_code == 200
    data = res.json()
    gate = data["quality_gate"]
    assert gate["error_count"] == 0, gate["errors"]
    assert gate["warning_count"] == 0, gate["warnings"]
    assert gate["all_five_present"] is True
    assert data["structured"]["metrics"]["shots"] == 6
    assert data["structured"]["metrics"]["seconds"] == 45.0
    assert data["structured"]["metrics"]["unsized"] == 0


def test_create_new_project_and_run_full_five_stage_pipeline(client: TestClient):
    r = client.post(
        "/api/projects",
        json={
            "project_id": "anxi_tea",
            "title": "安溪茶楼迷局",
            "aspect_ratio": "9:16",
            "form": "国漫二次元",
            "episode_count": 10,
            "target_seconds": 45,
            "premise": "雨夜百年老茶楼，一盏冷茶牵出十年前失踪案。",
        },
    )
    assert r.status_code == 200
    assert r.json()["project_id"] == "anxi_tea"

    for stage in ("screenplay", "assets", "storyboard", "image_prompts", "video_prompts", "review"):
        g = client.post(
            f"/api/projects/anxi_tea/episodes/EP001/generate/{stage}",
            json={"instruction": "", "mode": "mock"},
        )
        assert g.status_code == 200, g.text

    chk = client.post("/api/projects/anxi_tea/episodes/EP001/check?partial=false")
    assert chk.status_code == 200
    assert chk.json()["error_count"] == 0


def test_hard_gate_blocks_paid_batch_when_cross_doc_id_broken(client: TestClient):
    ep = client.get(f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}").json()
    broken_sb = ep["documents"]["分镜.md"].replace("IMG-LINWAN-SHEET", "IMG-NONEXISTENT-999")
    sv = client.put(
        f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/docs/分镜.md",
        json={"content": broken_sb},
    )
    assert sv.status_code == 200
    assert sv.json()["quality_gate"]["error_count"] >= 1

    # Attempt to prepare paid batch MUST fail with 400
    prep = client.post(
        f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/batches/prepare",
        json={"include_images": True, "include_keyframes": True, "include_videos": True},
    )
    assert prep.status_code == 400
    assert "硬门禁未通过" in prep.json()["detail"]


def test_hitl_cost_gate_rbac_403_and_duplicate_409(client: TestClient):
    prep = client.post(
        f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/batches/prepare",
        json={"include_images": True, "include_keyframes": True, "include_videos": True},
    )
    assert prep.status_code == 200
    batch = prep.json()
    # 3 image sheets (1.80) + 6 start keyframes (3.60) + 45s videos (24.75) = 30.15
    assert batch["item_count"] == 15
    assert batch["estimated_cost_cny"] == 30.15
    bid = batch["batch_id"]

    # Creator trying to approve MUST get 403
    r_forbid = client.post(
        f"/api/batches/{bid}/decision",
        headers={"X-User-Role": "creator"},
        json={"decision": "approved", "approver": "编剧"},
    )
    assert r_forbid.status_code == 403

    # Unapproved batch cannot execute -> 409
    r_unapproved = client.post(f"/api/batches/{bid}/execute", headers={"X-User-Role": "producer"})
    assert r_unapproved.status_code == 409

    # Producer approves -> 200
    r_ok = client.post(
        f"/api/batches/{bid}/decision",
        headers={"X-User-Role": "producer"},
        json={"decision": "approved", "approver": "林制片"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "approved"

    # Duplicate decision -> 409
    r_dup = client.post(
        f"/api/batches/{bid}/decision",
        headers={"X-User-Role": "producer"},
        json={"decision": "rejected", "approver": "林制片"},
    )
    assert r_dup.status_code == 409


def test_hitl_tamper_detection_invalidates_approval_after_prompt_edit(client: TestClient):
    prep = client.post(
        f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/batches/prepare",
        json={"include_images": True, "include_keyframes": True, "include_videos": True},
    ).json()
    bid = prep["batch_id"]

    assert (
        client.post(
            f"/api/batches/{bid}/decision",
            headers={"X-User-Role": "producer"},
            json={"decision": "approved", "approver": "林制片"},
        ).status_code
        == 200
    )

    # Writer edits a video prompt AFTER producer approved!
    ep = client.get(f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}").json()
    edited_vid = ep["documents"]["视频提示词.md"].replace("骤然切入黑场留白", "骤然切入黑场并响起钟声")
    assert (
        client.put(
            f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/docs/视频提示词.md",
            json={"content": edited_vid},
        ).status_code
        == 200
    )

    # Executing MUST be blocked with 409 stale hash protection
    r_exec = client.post(f"/api/batches/{bid}/execute", headers={"X-User-Role": "producer"})
    assert r_exec.status_code == 409
    assert "SHA-256" in r_exec.json()["detail"]

    batches = client.get(f"/api/batches?project_id={DEMO_PROJECT_ID}").json()["batches"]
    assert batches[0]["status"] == "invalidated_stale"


def test_hitl_execute_produces_assets_and_export_verify_passes(client: TestClient):
    prep = client.post(
        f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/batches/prepare",
        json={"include_images": True, "include_keyframes": True, "include_videos": True},
    ).json()
    bid = prep["batch_id"]
    client.post(
        f"/api/batches/{bid}/decision",
        headers={"X-User-Role": "producer"},
        json={"decision": "approved", "approver": "林制片"},
    )
    ex = client.post(f"/api/batches/{bid}/execute", headers={"X-User-Role": "producer"})
    assert ex.status_code == 200
    body = ex.json()
    assert body["status"] == "executed"
    assert body["actual_cost_cny"] == 30.15

    # Verify generated media preview URL is served safely
    first_url = body["items"][0]["preview_url"]
    img_res = client.get(first_url)
    assert img_res.status_code == 200
    assert "<svg" in img_res.text

    # Real project_tool.py export --manifest + verify
    exp = client.post(f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/export")
    assert exp.status_code == 200
    exp_data = exp.json()
    assert exp_data["verified"] is True
    assert exp_data["file_count"] >= 20  # 5 docs + 15 generated assets + manifest/config
    exported_files = [c["file"] for c in exp_data["checksums"]]
    assert not any(".short-drama" in f for f in exported_files)


def test_security_path_traversal_and_invalid_inputs_rejected(client: TestClient):
    # Invalid project_id traversal
    assert (
        client.post(
            "/api/projects",
            json={"project_id": "../escape", "title": "bad"},
        ).status_code
        == 400
    )
    # Invalid episode id
    assert client.get(f"/api/projects/{DEMO_PROJECT_ID}/episodes/..%2Fbad").status_code in (400, 404)
    # Invalid doc name
    assert (
        client.put(
            f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/docs/secret.env",
            json={"content": "hack"},
        ).status_code
        == 400
    )
    # Media path escape attempt (raw & URL-encoded)
    assert (
        client.get(
            f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/media/../../short-drama.json"
        ).status_code
        in (400, 404)
    )
    assert (
        client.get(
            f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/media/images/..%2F..%2Fshort-drama.json"
        ).status_code
        in (400, 404)
    )


def test_live_mode_network_failure_safely_falls_back(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "llm_base_url", "http://127.0.0.1:19999/v1")
    monkeypatch.setattr(settings, "llm_timeout_seconds", 1.5)
    r = client.post(
        f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/generate/screenplay",
        json={"instruction": "test fallback", "mode": "live"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["used_mode"] == "mock"
    assert "安全降级" in data["fallback_reason"]


def test_demo_reset_requires_producer_role(client: TestClient):
    assert client.post("/api/demo/reset", headers={"X-User-Role": "creator"}).status_code == 403
    assert client.post("/api/demo/reset", headers={"X-User-Role": "producer"}).status_code == 200


def test_batch_rejection_blocks_execution_and_audit_summary_accurate(client: TestClient):
    prep = client.post(
        f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/batches/prepare",
        json={"include_images": True, "include_keyframes": False, "include_videos": False},
    ).json()
    bid = prep["batch_id"]
    assert prep["item_count"] == 3
    assert prep["estimated_cost_cny"] == 1.80

    rej = client.post(
        f"/api/batches/{bid}/decision",
        headers={"X-User-Role": "producer"},
        json={"decision": "rejected", "approver": "林制片", "note": "先调亮风衣质感再出图"},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"

    # Rejected batch cannot be executed
    assert client.post(f"/api/batches/{bid}/execute", headers={"X-User-Role": "producer"}).status_code == 409

    audit = client.get(f"/api/audit?project_id={DEMO_PROJECT_ID}").json()
    assert audit["summary"]["total_batches"] == 1
    assert audit["summary"]["media_cost_cny"] == 0.0
    assert len(audit["logs"]) >= 2


# ===========================================================================
# Red-Team Audit Regression Tests (Bugs #1 - #13)
# ===========================================================================


def test_svg_preview_escapes_xss_and_serves_csp_sandbox(client: TestClient):
    svg = _render_preview_svg(
        {
            "entry_id": 'IMG-1"/><script>alert(1)</script>',
            "title": 'bad"><img src=x onerror=alert(2)>',
            "kind": "image_sheet",
            "kind_label": "设定图",
            "duration_s": 0,
            "unit_cost_cny": 0.6,
            "prompt": '<script>evil()</script>"&',
        },
        "EP001",
        "BATCH-1",
    )
    assert "<script>" not in svg
    assert "&lt;script&gt;" in svg

    # Verify media endpoint sends sandbox CSP + nosniff
    prep = client.post(
        f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/batches/prepare",
        json={"include_images": True, "include_keyframes": False, "include_videos": False},
    ).json()
    bid = prep["batch_id"]
    client.post(f"/api/batches/{bid}/decision", headers={"X-User-Role": "producer"}, json={"decision": "approved"})
    ex = client.post(f"/api/batches/{bid}/execute", headers={"X-User-Role": "producer"}).json()
    resp = client.get(ex["items"][0]["preview_url"])
    assert resp.status_code == 200
    assert "sandbox" in resp.headers.get("content-security-policy", "")
    assert resp.headers.get("x-content-type-options") == "nosniff"


def test_safe_slug_blocks_filename_traversal():
    assert ".." not in _safe_slug("IMG-../../evil")
    assert "/" not in _safe_slug("a/b/c")
    assert "\\" not in _safe_slug(r"a\b\c")


def test_concurrent_execute_batch_only_runs_once_no_double_spend(client: TestClient):
    b = prepare_batch(DEMO_PROJECT_ID, DEMO_EPISODE_ID)
    decide_batch(b["batch_id"], decision="approved", actor_role="producer")

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(execute_batch, b["batch_id"], "producer") for _ in range(6)]
        succeeded = 0
        blocked = 0
        for f in futs:
            try:
                f.result()
                succeeded += 1
            except RuntimeError:
                blocked += 1

    assert succeeded == 1
    assert blocked == 5
    summary = get_cost_summary(DEMO_PROJECT_ID)
    assert summary["executed_batches"] == 1
    assert summary["media_cost_cny"] == 30.15


def test_execute_blocked_when_visual_doc_broken_post_approval(client: TestClient):
    b = prepare_batch(DEMO_PROJECT_ID, DEMO_EPISODE_ID)
    decide_batch(b["batch_id"], decision="approved", actor_role="producer")

    # Break 视觉设定.md WITHOUT touching prompt files (IMG/SHOT/MOTION unchanged!)
    save_episode_document(DEMO_PROJECT_ID, DEMO_EPISODE_ID, "视觉设定.md", "# EP001 视觉设定\n- 制作形态：实拍\n")
    r = client.post(f"/api/batches/{b['batch_id']}/execute", headers={"X-User-Role": "producer"})
    assert r.status_code == 409
    assert "硬门禁 ERROR" in r.json()["detail"]

    batches = client.get(f"/api/batches?project_id={DEMO_PROJECT_ID}").json()["batches"]
    assert batches[0]["status"] == "invalidated_stale"


def test_decide_approve_blocked_when_visual_doc_broken_post_prepare(client: TestClient):
    b = prepare_batch(DEMO_PROJECT_ID, DEMO_EPISODE_ID)
    save_episode_document(DEMO_PROJECT_ID, DEMO_EPISODE_ID, "视觉设定.md", "# EP001 视觉设定\n- 制作形态：实拍\n")
    r = client.post(
        f"/api/batches/{b['batch_id']}/decision",
        headers={"X-User-Role": "producer"},
        json={"decision": "approved"},
    )
    assert r.status_code == 409
    assert "硬门禁 ERROR" in r.json()["detail"]


def test_demo_reset_preserves_custom_projects_and_no_winerror32(client: TestClient):
    assert (
        client.post(
            "/api/projects",
            json={"project_id": "custom_keep", "title": "保留测试剧", "form": "国漫二次元"},
        ).status_code
        == 200
    )
    for st in ("screenplay", "assets", "storyboard", "image_prompts", "video_prompts"):
        assert (
            client.post(f"/api/projects/custom_keep/episodes/EP001/generate/{st}", json={"mode": "mock"}).status_code
            == 200
        )
    cb = client.post("/api/projects/custom_keep/episodes/EP001/batches/prepare", json={}).json()
    assert cb["batch_id"]

    # Reset demo MUST succeed cleanly on Windows AND keep custom_keep's batches intact!
    rst = client.post("/api/demo/reset", headers={"X-User-Role": "producer"})
    assert rst.status_code == 200

    kept = client.get("/api/batches?project_id=custom_keep").json()["batches"]
    assert len(kept) == 1
    assert kept[0]["batch_id"] == cb["batch_id"]


def test_corrupt_meta_json_does_not_crash_project_list(client: TestClient):
    (settings.workspaces_root / DEMO_PROJECT_ID / ".studio_meta.json").write_text("{broken json", encoding="utf-8")
    r = client.get("/api/projects")
    assert r.status_code == 200
    assert any(p["project_id"] == DEMO_PROJECT_ID for p in r.json()["projects"])


def test_invalid_form_and_blank_title_rejected_without_orphan_dir(client: TestClient):
    r_form = client.post(
        "/api/projects",
        json={"project_id": "bad_form_proj", "title": "测试", "form": "不存在形态"},
    )
    assert r_form.status_code == 422
    assert not (settings.workspaces_root / "bad_form_proj").exists()

    r_title = client.post(
        "/api/projects",
        json={"project_id": "blank_title_proj", "title": "   ", "form": "实拍"},
    )
    assert r_title.status_code == 400
    assert not (settings.workspaces_root / "blank_title_proj").exists()


def test_blank_document_save_rejected_400(client: TestClient):
    r = client.put(
        f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/docs/剧本.md",
        json={"content": "   \n\t  "},
    )
    assert r.status_code == 400
    assert "不能为空" in r.json()["detail"]


def test_missing_doc_diagnostic_routes_to_missing_doc_not_default_storyboard(client: TestClient):
    client.post("/api/projects", json={"project_id": "miss_diag", "title": "缺文档测试"})
    client.post("/api/projects/miss_diag/episodes/EP001/generate/screenplay", json={"mode": "mock"})
    gate = run_quality_gate("miss_diag", "EP001", partial=False)
    miss_errs = [e for e in gate["errors"] if e["message"].startswith("缺少创作文档")]
    assert miss_errs
    assert miss_errs[0]["doc_name"] == "视觉设定.md"


def test_markdown_fence_extraction_and_executed_batch_keeps_historical_validity(client: TestClient):
    wrapped = "好的，这是为您生成的剧本：\n```markdown\n# EP001 测试\n正文\n```\n希望满意！"
    assert _extract_markdown_body(wrapped) == "# EP001 测试\n正文"

    # Executed historical batch should NOT flash false stale warning after later prompt edit
    b = prepare_batch(DEMO_PROJECT_ID, DEMO_EPISODE_ID, include_images=True, include_keyframes=False, include_videos=False)
    decide_batch(b["batch_id"], decision="approved", actor_role="producer")
    execute_batch(b["batch_id"], actor_role="producer")

    ep = client.get(f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}").json()
    edited = ep["documents"]["图片提示词.md"].replace("无文字水印", "无文字水印，4K超清")
    client.put(f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}/docs/图片提示词.md", json={"content": edited})

    batches = client.get(f"/api/batches?project_id={DEMO_PROJECT_ID}").json()["batches"]
    assert batches[0]["status"] == "executed"
    assert batches[0]["fingerprint_valid"] is True


# ===========================================================================
# Second-pass audit regression tests (Bugs #14 - #24)
# ===========================================================================


def test_no_cors_for_foreign_origin(client: TestClient):
    r = client.options(
        "/api/batches/BATCH-X/decision",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-user-role,content-type",
        },
    )
    assert "access-control-allow-origin" not in r.headers
    g = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in g.headers


def test_failed_and_executing_batches_do_not_raise_false_drift_alarm(client: TestClient):
    from app.hitl_cost_gate import _conn, get_batch

    b = prepare_batch(DEMO_PROJECT_ID, DEMO_EPISODE_ID)
    for status in ("executing", "failed", "rejected"):
        with _conn() as con:
            con.execute("UPDATE production_batches SET status=? WHERE batch_id=?", (status, b["batch_id"]))
        assert get_batch(b["batch_id"])["fingerprint_valid"] is True
    with _conn() as con:
        con.execute("UPDATE production_batches SET status='invalidated_stale' WHERE batch_id=?", (b["batch_id"],))
    assert get_batch(b["batch_id"])["fingerprint_valid"] is False


def test_dash_leading_title_ok_and_windows_reserved_ids_rejected(client: TestClient):
    r = client.post("/api/projects", json={"project_id": "dash_ok", "title": "-热血短剧", "form": "实拍"})
    assert r.status_code == 200
    assert r.json()["title"] == "-热血短剧"
    for name in ("nul", "CON", "aux", "com1"):
        rr = client.post("/api/projects", json={"project_id": name, "title": "保留名", "form": "实拍"})
        assert rr.status_code == 400, name
        # NOTE: on Windows Path('...\\nul').exists() is always True (device), so list the directory instead
        assert name.lower() not in {p.name.lower() for p in settings.workspaces_root.iterdir()}


def test_embedded_fence_never_truncates_document_but_wrapping_fence_is_unwrapped():
    body = "# EP001 审稿\n\n" + "前文。" * 80 + "\n\n```\n示例代码\n```\n\n" + "结论。" * 80
    assert _extract_markdown_body(body) == body.strip()
    assert _extract_markdown_body("```markdown\n# EP001 x\n正文\n```") == "# EP001 x\n正文"
    assert _extract_markdown_body("```markdown\n# EP001 x\n正文(被截断)") == "# EP001 x\n正文(被截断)"


def test_multiline_premise_cannot_inject_scenes_into_mock_script(client: TestClient):
    r = client.post(
        "/api/projects",
        json={
            "project_id": "inject_p",
            "title": "注入测试",
            "form": "实拍",
            "premise": "x\n## EP001-SC009 内 · 假场 · 夜\n沈砚：注入",
        },
    )
    assert r.status_code == 200
    client.post("/api/projects/inject_p/episodes/EP001/generate/screenplay", json={"mode": "mock"})
    ep = client.get("/api/projects/inject_p/episodes/EP001").json()
    assert [s["id"] for s in ep["structured"]["script"]["scenes"]] == ["EP001-SC001", "EP001-SC002"]


def test_offline_review_is_derived_from_real_parsed_data(client: TestClient):
    base = f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}"
    sb = client.get(base).json()["documents"]["分镜.md"]
    head, rest = sb.split("## SHOT-EP001-005", 1)
    tail = "## SHOT-EP001-006" + rest.split("## SHOT-EP001-006", 1)[1]
    assert client.put(f"{base}/docs/分镜.md", json={"content": head + tail}).status_code == 200

    client.post(f"{base}/generate/review", json={"mode": "mock"})
    review = client.get(base).json()["documents"]["审稿意见.md"]
    assert "共 5 镜" in review and "合计 39 秒" in review
    assert "全集 6 镜合计 45 秒" not in review
    assert "引用了不存在的镜头 SHOT-EP001-005" in review
    assert "离线规则" in review and "未做" in review


def test_batches_listed_newest_first_even_within_same_second(client: TestClient):
    ids = [prepare_batch(DEMO_PROJECT_ID, DEMO_EPISODE_ID)["batch_id"] for _ in range(3)]
    listed = [b["batch_id"] for b in client.get(f"/api/batches?project_id={DEMO_PROJECT_ID}").json()["batches"]]
    assert listed == list(reversed(ids))


def test_read_paths_never_create_episode_dirs_and_writes_stay_in_plan(client: TestClient):
    eps_root = settings.workspaces_root / DEMO_PROJECT_ID / "剧集"
    assert client.get(f"/api/projects/{DEMO_PROJECT_ID}/episodes/EP777").status_code == 404
    assert client.post(f"/api/projects/{DEMO_PROJECT_ID}/episodes/EP777/check").status_code == 404
    assert not (eps_root / "EP777").exists()

    # EP777 / EP000 are outside the 12-episode plan -> writes and AI generation rejected before any spend
    base = f"/api/projects/{DEMO_PROJECT_ID}/episodes"
    for eid in ("EP777", "EP000", "EP013"):
        assert client.put(f"{base}/{eid}/docs/剧本.md", json={"content": "# x"}).status_code == 400
        assert client.post(f"{base}/{eid}/generate/screenplay", json={"mode": "mock"}).status_code == 400
        assert not (eps_root / eid).exists()

    # EP002 is inside the plan -> creation allowed
    assert client.put(f"{base}/EP002/docs/剧本.md", json={"content": "# EP002 新集"}).status_code == 200
    assert (eps_root / "EP002").is_dir()


def test_restore_previous_version_roundtrip_and_no_history_404(client: TestClient):
    base = f"/api/projects/{DEMO_PROJECT_ID}/episodes/{DEMO_EPISODE_ID}"
    original = client.get(base).json()["documents"]["剧本.md"]
    temp = "# EP001 临时改稿\n\n## EP001-SC001 外 · 地点 · 夜\n\n[SFX] 临时。"
    assert client.put(f"{base}/docs/剧本.md", json={"content": temp}).status_code == 200

    r1 = client.post(f"{base}/docs/剧本.md/restore")
    assert r1.status_code == 200
    assert client.get(base).json()["documents"]["剧本.md"].strip() == original.strip()

    # Restoring again toggles back to the temporary draft (nothing is ever lost)
    assert client.post(f"{base}/docs/剧本.md/restore").status_code == 200
    assert "临时改稿" in client.get(base).json()["documents"]["剧本.md"]

    # A document that was never overwritten has no history
    assert client.post(f"{base}/docs/视觉设定.md/restore").status_code == 404
    # History snapshots live under .short-drama and are never exported
    exp = client.post(f"{base}/export").json()
    assert not any("history" in c["file"] for c in exp["checksums"])
