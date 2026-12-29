import os
import tempfile
import pytest
from fastapi.testclient import TestClient

_TEST_DB_FILE = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_TEST_DB_PATH = _TEST_DB_FILE.name
_TEST_DB_FILE.close()

os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH}"
os.environ["JWT_SECRET_KEY"] = "test-only-ephemeral-signing-key-32-chars"
os.environ["SIM_MIN_SECONDS"] = "0"
os.environ["SIM_MAX_SECONDS"] = "0"
os.environ["JOB_MAX_RETRIES"] = "2"
os.environ["ENABLE_TEST_FAILURE_SIMULATION"] = "true"
os.environ["ENVIRONMENT"] = "test"

from app.core.config import get_settings  # noqa: E402
from app.core.rate_limit import reset_in_memory_rate_limits  # noqa: E402
from app.db.session import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.worker.celery_app import celery_app  # noqa: E402


@pytest.fixture(autouse=True)
def reset_database():
    """Create fresh schema before each test and configure eager Celery execution."""
    get_settings.cache_clear()
    reset_in_memory_rate_limits()
    celery_app.conf.task_always_eager = True
    celery_app.conf.task_eager_propagates = False

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db_session():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
