import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

load_dotenv(ROOT / ".env")
if keys_file := os.getenv("AI_KEYS_FILE"):
    load_dotenv(keys_file)

OPENAI_MODEL = os.getenv("OPENAI_MODEL") or "gpt-6.1-terra"
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL") or "claude-opus-5-6"
EMBED_MODEL = "text-embedding-3-small"
EMBED_DIM = 512
MAX_ATTEMPTS = 3
TOP_K = 4
DAILY_LIMIT_USD = float(os.getenv("DAILY_LIMIT_USD") or 2)  # 서울 시간 하루 동안 쓸 수 있는 모델 비용
