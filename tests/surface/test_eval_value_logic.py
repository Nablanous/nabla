"""Eval 비교값 폼의 타입 보존과 미완성 입력 거절을 실제 Node 모듈로 확인한다."""
import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT


def run_node(script, data=None):
    node = shutil.which('node')
    if not node:
        if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS"):
            pytest.fail('Node is required')
        pytest.skip('Node is required')
    module = (REPO_ROOT / 'frontend/src/lib/evalValue.js').as_uri()
    result = subprocess.run(
        [node, '--input-type=module', '-e', script, module],
        input=json.dumps(data), text=True, encoding='utf-8', capture_output=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_all_json_types_round_trip_without_changing_comparison_values():
    values = [None, False, True, 0, -12.5, 1e100, '', ' ', '\n', '안녕',
              [1, False, None, {'nested': 'value'}],
              {'toString': None, '__proto__': {'safe': True}, '': [' ', 0]}]
    output = run_node("""
      import { readFileSync } from 'node:fs'
      import assert from 'node:assert/strict'
      const { valueField, fieldValue } = await import(process.argv[1])
      const values = JSON.parse(readFileSync(0, 'utf8'))
      const actual = values.map(value => fieldValue(valueField(value)))
      assert.deepStrictEqual(actual, values)
      process.stdout.write(JSON.stringify(actual))
    """, values)
    assert json.loads(output) == values


def test_incomplete_numbers_and_duplicate_object_fields_cannot_be_saved():
    run_node("""
      import assert from 'node:assert/strict'
      const { valueField, fieldValue } = await import(process.argv[1])
      for (const value of ['', ' ', '-', 'NaN', 'Infinity', '1e999']) {
        assert.throws(() => fieldValue({type: 'number', value}), /valid number/)
      }
      assert.equal(fieldValue({type: 'number', value: '-0.25'}), -0.25)
      const object = valueField({answer: 42})
      object.items.push({name: 'answer', field: valueField(false)})
      assert.throws(() => fieldValue(object), /unique/)
      assert.throws(() => fieldValue({type: 'array', items: [{type: 'number', value: ''}]}), /valid number/)
    """)


def test_value_display_distinguishes_types_and_handles_object_method_names():
    run_node("""
      import assert from 'node:assert/strict'
      const { expectedValueText } = await import(process.argv[1])
      assert.equal(expectedValueText('7'), '"7"')
      assert.equal(expectedValueText(7), '7')
      assert.equal(expectedValueText(false), 'false')
      assert.equal(expectedValueText(null), 'no value')
      assert.equal(expectedValueText({toString: null, values: [7, '7']}), 'Fields (toString: no value, values: List (7, "7"))')
    """)
