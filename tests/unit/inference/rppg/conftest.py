"""为 RPPG 边界回归创建真实磁盘四文件，不替换解析器或执行器。"""

import csv
import io
import json
from itertools import count

import pytest
from health_inference.types import InferenceInput

from tests.rppg_inputs import rppg_input_bytes


@pytest.fixture
def input_factory(tmp_path):
    """每次创建独立任务目录，便于验证失败后跨调用状态不泄漏。"""
    sequence = count()

    def create(blobs=None, **kwargs):
        """写入当前调用专属四文件，不生成任何成功输出目录。"""
        data = rppg_input_bytes(**kwargs) if blobs is None else blobs
        root = tmp_path / str(next(sequence))
        root.mkdir()
        files = {}
        for name, content in data.items():
            path = root / f"{name}.{'json' if name == 'session' else 'csv'}"
            path.write_bytes(content)
            files[name] = path
        return InferenceInput(files=files, artifacts={}, params={}, profile={}, output_dir=root / "output")

    return create


@pytest.fixture
def session_mutation():
    """只修改指定 JSON 路径，其他原生字段保留。"""
    def mutate(blobs, path, value):
        """复制样例并替换一个嵌套 JSON 值。"""
        updated = dict(blobs)
        session = json.loads(updated["session"])
        current = session
        for key in path[:-1]:
            current = current[key]
        current[path[-1]] = value
        updated["session"] = json.dumps(session).encode()
        return updated

    return mutate


@pytest.fixture
def csv_mutation():
    """按标准 CSV 修改真实记录，避免破坏原因文本转义。"""
    def mutate(blobs, name, change):
        """标准解析后重新编码，保留合法多行字段。"""
        updated = dict(blobs)
        rows = list(csv.reader(io.StringIO(updated[name].decode(), newline="")))
        change(rows)
        stream = io.StringIO(newline="")
        csv.writer(stream, lineterminator="\n").writerows(rows)
        updated[name] = stream.getvalue().encode()
        return updated

    return mutate
