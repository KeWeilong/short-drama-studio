from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env", override=False)


@dataclass
class Settings:
    llm_mode: str = os.getenv("LLM_MODE", "mock").strip().lower()
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").strip().rstrip("/")
    llm_api_key: str = os.getenv("LLM_API_KEY", "").strip()
    llm_model: str = os.getenv("LLM_MODEL", "deepseek-chat").strip()
    llm_timeout_seconds: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "45"))
    llm_price_in_per_1k: float = float(os.getenv("LLM_PRICE_IN_PER_1K", "0.002"))
    llm_price_out_per_1k: float = float(os.getenv("LLM_PRICE_OUT_PER_1K", "0.008"))
    image_unit_cost_cny: float = float(os.getenv("IMAGE_UNIT_COST_CNY", "0.60"))
    video_per_sec_cost_cny: float = float(os.getenv("VIDEO_PER_SEC_COST_CNY", "0.55"))
    port: int = int(os.getenv("PORT", "8001"))

    workspaces_root: Path = Path(
        os.getenv("STUDIO_WORKSPACES_ROOT", str(PROJECT_ROOT / "workspace_demo"))
    )
    data_dir: Path = Path(os.getenv("STUDIO_DATA_DIR", str(PROJECT_ROOT / "data")))
    vendor_skill_root: Path = PROJECT_ROOT / "vendor" / "short_drama"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "studio.db"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"


settings = Settings()


DOC_ORDER: list[tuple[str, str, str, str]] = [
    ("screenplay", "剧本.md", "剧本创作", "short-drama-write"),
    ("assets", "视觉设定.md", "视觉设定与连戏锁", "short-drama-assets"),
    ("storyboard", "分镜.md", "分镜与首尾帧", "short-drama-storyboard"),
    ("image_prompts", "图片提示词.md", "设定图提示词", "short-drama-image-prompts"),
    ("video_prompts", "视频提示词.md", "视频动态提示词", "short-drama-video-prompts"),
]

STAGE_BY_KEY = {
    key: {"key": key, "doc_name": doc, "label": label, "skill": skill}
    for key, doc, label, skill in DOC_ORDER
}
ALLOWED_DOC_NAMES = frozenset({doc for _, doc, _, _ in DOC_ORDER} | {"审稿意见.md"})

PRODUCTION_FORMS = [
    "实拍",
    "国漫二次元",
    "二维动态漫",
    "风格化三维",
    "水墨笔触",
    "Q版表达",
]

ROLE_LABELS = {
    "creator": "编剧 / 导演（无扣费审批权）",
    "producer": "制片人（拥有预算审批与重置权）",
}
