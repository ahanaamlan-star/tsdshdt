import os, sys, random
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from tsdshdt.config import load_config


@pytest.fixture
def cfg():
    return load_config()


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: starts real processes (worker, MQTT broker); run with -m integration")
