from datetime import datetime

import pytest

from clinic import DUBAI, InMemorySchedule

NOW = datetime(2030, 1, 7, 8, 0, tzinfo=DUBAI)  # a Monday
SLOT = "dermatology-20300108-0900"


@pytest.fixture
def schedule() -> InMemorySchedule:
    return InMemorySchedule(now=lambda: NOW)
