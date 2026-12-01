"""A parameter larger than the operating system's argument limit still reaches psql (Linux caps one argument at 128 KB;
a semantic model file in hex is larger)."""
import os
from pathlib import Path

import pytest

from semantic_pipeline_v2._pilot_postgres import PilotPostgres

pytestmark = pytest.mark.skipif(not os.environ.get("V2_PG_BIN"), reason="set V2_PG_BIN to run PostgreSQL tests")


def test_a_large_parameter_reaches_psql():
    with PilotPostgres.start(Path(os.environ["V2_PG_BIN"])) as db:
        assert db.sql("select length(:'big'), :'small'", big="ab'c\\" * 400_000, small="x'y") == "2000000|x'y"
