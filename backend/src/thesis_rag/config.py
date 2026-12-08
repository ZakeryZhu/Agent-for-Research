from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class RAGConfig:
    data_dir: Path
    chroma_path: Path
    sqlite_path: Path
    processed_dir: Path
    collection_name: str
    embedding_model: str
    api_base: str
    api_key: str | None
    max_cosine_distance: float = 0.42

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "RAGConfig":
        if env_file is None:
            env_file = Path.cwd() / ".env"
        load_dotenv(env_file, override=False)
        data_dir = Path(
            os.getenv(
                "ZRA_DEBUG_RAG_DATA_DIR",
                str(
                    Path(os.getenv("LOCALAPPDATA", Path.home()))
                    / "ZoteroResearchAgent"
                    / "debug"
                    / "corpus"
                ),
            )
        )
        return cls(
            data_dir=data_dir,
            chroma_path=Path(
                os.getenv("PHD_RAG_CHROMA_PATH", str(data_dir / "chroma"))
            ),
            sqlite_path=Path(
                os.getenv("PHD_RAG_SQLITE_PATH", str(data_dir / "metadata.sqlite3"))
            ),
            processed_dir=Path(
                os.getenv("PHD_RAG_PROCESSED_DIR", str(data_dir / "processed"))
            ),
            collection_name=os.getenv("PHD_RAG_COLLECTION", "phd_literature_chunks"),
            embedding_model=os.getenv("PHD_RAG_EMBED_MODEL", "BAAI/bge-m3"),
            api_base=os.getenv(
                "SILICONFLOW_API_BASE", "https://api.siliconflow.cn/v1"
            ).rstrip("/"),
            api_key=os.getenv("SILICONFLOW_API_KEY") or None,
            max_cosine_distance=float(os.getenv("PHD_RAG_MAX_COSINE_DISTANCE", "0.42")),
        )

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.chroma_path.mkdir(parents=True, exist_ok=True)
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        self.processed_dir.mkdir(parents=True, exist_ok=True)
