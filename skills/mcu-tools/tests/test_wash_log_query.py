#!/usr/bin/env python3
"""Offline regression tests for the read-only host operation-log query tool."""
from __future__ import print_function

import contextlib
import hashlib
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock


from project_test_paths import ROOT


def record(session="fixture-a", operation_id=1, target="0X7", **changes):
    value = {
        "session": session, "sequence": 1, "operation_id": operation_id,
        "request_id": 10, "parent_request_id": 0,
        "unix_ms": 1789905600000, "time": "2026-09-20T12:00:00.000Z",
        "monotonic_ms": 1000, "category": "modbus", "name": "MB_COIL_7",
        "target": target, "phase": "write", "result": "write_ack",
        "reason": "normal_write_response", "source": "ui", "has_value": 1,
        "value": 1, "error": 0, "has_operation_result": 0,
        "operation_error": None,
    }
    value.update(changes)
    return value


class JsonResponse(object):
    def __init__(self, value):
        self.data = json.dumps(value).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, unused_type, unused_value, unused_traceback):
        return False

    def read(self, unused_limit=None):
        return self.data


class LogQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.query = importlib.import_module("wash_log_query")

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="wash-log-query-test-")
        self.addCleanup(self.directory.cleanup)
        self.path = os.path.join(self.directory.name, "operations.jsonl")
        self.write_records([])

    def write_records(self, records, tail=b""):
        with open(self.path, "wb") as stream:
            for item in records:
                stream.write((json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8"))
            stream.write(tail)

    def run_cli(self, arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                result = self.query.main(arguments)
        return result, stdout.getvalue(), stderr.getvalue()

    def answer(self, operation="start", probability=0.94, scope="recent",
               scope_probability=0.94):
        def choice(options, selected, strength):
            remaining = (1.0 - strength) / (len(options) - 1)
            return {"type": "choice", "choice": selected, "confidence": 0.9,
                    "probabilities": {key: strength if key == selected else remaining
                                      for key in options}}
        return {"model": "jev-latest", "answers": {
            "operation": choice(self.query.OPERATION_CRITERIA, operation, probability),
            "time_scope": choice(self.query.TIME_CRITERIA, scope, scope_probability),
        }}

    def write_key(self):
        path = os.path.join(self.directory.name, "api-key.txt")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write("fixture-secret-not-for-reports\n")
        return path

    def test_manual_query_is_offline_and_does_not_modify_logs(self):
        self.write_records([record()])
        before = self.digest()
        with mock.patch.object(self.query, "classify_query",
                               side_effect=AssertionError("manual selection called AI")):
            code, output, unused_error = self.run_cli([
                "--operation", "start", "--log", self.path, "--json"])
        self.assertEqual(code, 0)
        self.assertIn("0X7", output)
        self.assertEqual(self.digest(), before)

    def digest(self):
        with open(self.path, "rb") as stream:
            return hashlib.sha256(stream.read()).hexdigest()

    def test_missing_key_does_not_fall_back_to_keyword_guessing(self):
        self.write_records([record()])
        with mock.patch.object(self.query.urllib.request, "build_opener",
                               side_effect=AssertionError("opened network without a key")):
            code, output, error = self.run_cli([
                "点了开始没反应", "--log", self.path])
        self.assertEqual(code, 2)
        self.assertNotIn("write_ack", output)
        self.assertIn("key", (output + error).lower())

    def test_no_matching_records_is_a_valid_search_result(self):
        self.write_records([record(target="0X8", name="MB_COIL_8")])
        code, output, unused_error = self.run_cli([
            "--operation", "start", "--log", self.path, "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["operations"], [])
        code, output, unused_error = self.run_cli([
            "--operation", "start", "--log", self.path])
        self.assertEqual(code, 0)
        self.assertIn("不能据此认定", output)

    def test_session_and_operation_both_identify_a_group(self):
        self.write_records([
            record(session="fixture-a", operation_id=19),
            record(session="fixture-b", operation_id=19, sequence=2),
        ])
        code, output, unused_error = self.run_cli([
            "--operation", "start", "--log", self.path, "--json"])
        self.assertEqual(code, 0)
        groups = json.loads(output)["operations"]
        self.assertEqual(len(groups), 2)
        self.assertEqual(set(group[0]["session"] for group in groups),
                         set(["fixture-a", "fixture-b"]))

    def test_related_press_and_release_keep_the_operation_error(self):
        self.write_records([
            record(target="0X9", name="MB_COIL_9", phase="press",
                   result="failed", error=-3),
            record(target="0X9", name="MB_COIL_9", phase="release",
                   sequence=2, request_id=11, parent_request_id=10,
                   value=0, has_operation_result=1, operation_error=-3),
        ])
        code, output, unused_error = self.run_cli([
            "--operation", "reset", "--log", self.path, "--json"])
        self.assertEqual(code, 0)
        groups = json.loads(output)["operations"]
        self.assertEqual(len(groups), 1)
        records = groups[0]
        self.assertEqual([item["phase"] for item in records], ["press", "release"])
        self.assertEqual(records[1]["error"], 0)
        self.assertEqual(records[1]["operation_error"], -3)

    def test_explicit_write_outcomes_override_legacy_result_without_changing_json(self):
        cases = [
            ("not_attempted", "日志明确记为这一步写入未尝试"),
            ("confirmed", "这一步写入已确认；不代表机械动作完成"),
            ("rejected", "主板拒绝这一步写入"),
            ("unconfirmed", "这一步写入结果未确认；设备执行情况不确定"),
        ]
        for outcome, expected in cases:
            with self.subTest(outcome=outcome):
                item = record(result="failed", error=-3,
                              reason="write_failed outcome=" + outcome)
                self.write_records([item])
                before = self.digest()
                code, output, unused_error = self.run_cli([
                    "--operation", "start", "--log", self.path])
                self.assertEqual(code, 0)
                self.assertIn(expected, output)
                self.assertIn(item["reason"], output)
                self.assertIn("错误码：-3", output)
                self.assertNotIn("设备执行失败", output)
                code, output, unused_error = self.run_cli([
                    "--operation", "start", "--log", self.path, "--json"])
                self.assertEqual(code, 0)
                found = json.loads(output)["operations"][0][0]
                self.assertEqual({key: value for key, value in found.items()
                                  if not key.startswith("_")}, item)
                self.assertEqual(self.digest(), before)

    def test_rejected_write_explains_exception_and_preserves_original_evidence(self):
        cases = [("0x01", "不支持的功能码"), ("0x02", "无效的数据地址"),
                 ("0x03", "无效的数据值"), ("0x06", "设备忙"),
                 ("0x0A", "网关路径不可用"),
                 ("0x7f", "未识别的拒绝原因"),
                 ("0x02bad", "拒绝原因未明确记录")]
        for exception, expected in cases:
            with self.subTest(exception=exception):
                reason = "write_failed outcome=rejected exception=" + exception
                self.write_records([record(result="failed", error=-11, reason=reason)])
                code, output, unused_error = self.run_cli([
                    "--operation", "start", "--log", self.path])
                self.assertEqual(code, 0)
                self.assertIn(expected, output)
                self.assertIn(reason, output)
                self.assertIn("错误码：-11", output)

    def test_pair_error_survives_confirmed_release_and_unconfirmed_press(self):
        self.write_records([
            record(target="0X9", name="MB_COIL_9", phase="press", result="failed",
                   error=-3, reason="write_failed outcome=unconfirmed"),
            record(target="0X9", name="MB_COIL_9", phase="release", sequence=2,
                   request_id=11, parent_request_id=10, value=0, error=0,
                   reason="pair:timeout outcome=confirmed",
                   has_operation_result=1, operation_error=-3),
        ])
        code, output, unused_error = self.run_cli([
            "--operation", "reset", "--log", self.path])
        self.assertEqual(code, 0)
        self.assertIn("写入结果未确认", output)
        self.assertIn("写入已确认；不代表机械动作完成", output)
        self.assertIn("pair:timeout outcome=confirmed", output)
        self.assertIn("组合通信有错误，不能按单步回复判为成功", output)
        self.assertIn("operation_error=-3", output)

    def test_shutdown_release_check_uses_outcome_and_keeps_request_evidence(self):
        cases = [
            ("unconfirmed", "0x00", -3,
             "这一步写入结果未确认；设备执行情况不确定"),
            ("rejected", "0x02", -5,
             "主板拒绝这一步写入：无效的数据地址（异常码 0x02）"),
            ("not_attempted", "0x00", -2,
             "日志明确记为这一步写入未尝试"),
        ]
        for outcome, exception, error, expected in cases:
            with self.subTest(outcome=outcome):
                press = record(target="0X9", name="MB_COIL_9", phase="press")
                check = record(
                    category="shutdown", name="Release acknowledgement check",
                    target="0X9", phase="release_check", sequence=2,
                    request_id=11, parent_request_id=10, value=0, result="failed",
                    error=error, reason="outcome={} exception={}".format(outcome, exception))
                self.write_records([press, check])
                before = self.digest()
                code, output, unused_error = self.run_cli([
                    "--operation", "reset", "--log", self.path])
                self.assertEqual(code, 0)
                self.assertIn(expected, output)
                self.assertIn("release_check", output)
                self.assertIn(check["reason"], output)
                self.assertIn("错误码：{}".format(error), output)
                self.assertNotIn("这一步失败 [failed]", output)
                self.assertNotIn("设备执行失败", output)
                code, output, unused_error = self.run_cli([
                    "--operation", "reset", "--log", self.path, "--json"])
                self.assertEqual(code, 0)
                groups = json.loads(output)["operations"]
                self.assertEqual(len(groups), 1)
                self.assertEqual([item["phase"] for item in groups[0]],
                                 ["press", "release_check"])
                self.assertEqual({key: value for key, value in groups[0][1].items()
                                  if not key.startswith("_")}, check)
                self.assertEqual(self.digest(), before)

    def test_legacy_failed_write_does_not_infer_whether_device_executed(self):
        for reason in ("write_failed", "timeout", "bad_crc", "exception=0x02", None, {}):
            with self.subTest(reason=reason):
                self.write_records([record(result="failed", error=-3, reason=reason)])
                code, output, unused_error = self.run_cli([
                    "--operation", "start", "--log", self.path])
                self.assertEqual(code, 0)
                self.assertIn("记录为这一步写入失败；设备执行情况不确定", output)
                self.assertIn("错误码：-3", output)
                self.assertNotIn("主板拒绝", output)
                self.assertNotIn("未尝试", output)
        self.write_records([record()])
        code, output, unused_error = self.run_cli([
            "--operation", "start", "--log", self.path])
        self.assertEqual(code, 0)
        self.assertIn("主板已正常回复这一步写入；不代表机械动作完成", output)

    def test_write_markers_require_complete_unambiguous_fields(self):
        for reason in ("outcome=", "outcome=confirmed_extra",
                       "outcome=confirmed outcome=unconfirmed"):
            with self.subTest(reason=reason):
                self.write_records([record(reason=reason)])
                code, output, unused_error = self.run_cli([
                    "--operation", "start", "--log", self.path])
                self.assertEqual(code, 0)
                self.assertIn("设备执行情况不确定", output)
                self.assertNotIn("写入已确认", output)
                self.assertNotIn("主板已正常回复", output)
        for reason in ("pair_outcome=confirmed", "note=outcome=confirmed"):
            self.write_records([record(result="failed", reason=reason)])
            code, output, unused_error = self.run_cli([
                "--operation", "start", "--log", self.path])
            self.assertEqual(code, 0)
            self.assertIn("记录为这一步写入失败；设备执行情况不确定", output)
        self.write_records([record(result="failed", reason="write_failed;outcome=unconfirmed")])
        code, output, unused_error = self.run_cli([
            "--operation", "start", "--log", self.path])
        self.assertEqual(code, 0)
        self.assertIn("写入结果未确认", output)

    def test_write_markers_do_not_reinterpret_local_save_records(self):
        self.write_records([record(category="local_setting", name="语言切换",
                                   result="saved", reason="outcome=unconfirmed")])
        code, output, unused_error = self.run_cli([
            "--operation", "language_change", "--log", self.path])
        self.assertEqual(code, 0)
        self.assertIn("本地设置已保存", output)
        self.assertNotIn("写入结果未确认", output)

    def test_damaged_tail_is_reported_and_preserved(self):
        self.write_records([record()], tail=b'{"session":"interrupted')
        before = self.digest()
        code, output, error = self.run_cli([
            "--operation", "start", "--log", self.path, "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(len(payload["operations"]), 1)
        self.assertTrue(payload.get("warnings") or error)
        self.assertEqual(self.digest(), before)

    def test_time_filter_respects_explicit_timezone(self):
        self.write_records([
            record(operation_id=1, unix_ms=1789905600000,
                   time="2026-09-20T12:00:00.000Z"),
            record(operation_id=2, sequence=2, unix_ms=1789909200000,
                   time="2026-09-20T13:00:00.000Z"),
        ])
        code, output, unused_error = self.run_cli([
            "--operation", "start", "--log", self.path, "--json",
            "--since", "2026-09-20T05:30:00-07:00",
            "--until", "2026-09-20T06:30:00-07:00"])
        self.assertEqual(code, 0)
        groups = json.loads(output)["operations"]
        self.assertEqual([group[0]["operation_id"] for group in groups], [2])

    def test_unusable_timestamp_is_warned_about_during_time_filtering(self):
        self.write_records([
            record(operation_id=1, unix_ms=None, time="not-a-time"),
            record(operation_id=2, sequence=2),
        ])
        code, output, unused_error = self.run_cli([
            "--operation", "start", "--log", self.path, "--json",
            "--since", "2026-09-20T00:00:00Z"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual([group[0]["operation_id"] for group in payload["operations"]], [2])
        self.assertTrue(payload["warnings"])

    def test_dry_run_never_reads_log_contents_or_calls_the_service(self):
        self.write_records([record(reason="PRIVATE_LOG_SENTINEL_5c917")])
        with mock.patch.object(self.query, "classify_query",
                               side_effect=AssertionError("dry run called AI")):
            code, output, unused_error = self.run_cli([
                "点了开始没反应", "--log", self.path + ".does-not-exist", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("点了开始没反应", output)
        self.assertNotIn("PRIVATE_LOG_SENTINEL_5c917", output)

    def test_http_request_is_bearer_post_with_query_but_no_log_data(self):
        query_text = "点了开始没反应"
        self.write_records([record(reason="PRIVATE_LOG_SENTINEL_5c917")])
        opener = mock.Mock()
        opener.open.return_value = JsonResponse(self.answer())
        with mock.patch.object(self.query.urllib.request, "build_opener", return_value=opener):
            code, output, unused_error = self.run_cli([
                query_text, "--log", self.path, "--api-key-file", self.write_key(), "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(opener.open.call_count, 1)
        request = opener.open.call_args[0][0]
        self.assertEqual(request.full_url, "https://api.typesafe.ai/v1/systemone")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"),
                         "Bearer fixture-secret-not-for-reports")
        body = request.data.decode("utf-8")
        payload = json.loads(body)
        self.assertEqual(payload["model"], "jev-latest")
        self.assertEqual(payload["state"]["query"], query_text)
        self.assertEqual(set(payload["questions"]), set(["operation", "time_scope"]))
        for secret in ("PRIVATE_LOG_SENTINEL_5c917", "fixture-secret-not-for-reports", self.path):
            self.assertNotIn(secret, body)
        self.assertNotIn("fixture-secret-not-for-reports", output)

    def test_unknown_ambiguous_and_low_probability_answers_do_not_guess(self):
        examples = [self.answer(operation="other"), self.answer(operation="ambiguous"),
                    self.answer(probability=0.55), self.answer(scope_probability=0.55)]
        for response in examples:
            with self.subTest(response=response):
                with mock.patch.object(self.query, "request_typesafe", return_value=response):
                    result = self.query.classify_query("查看记录", "fake-key")
                self.assertEqual(result["status"], "needs_selection")
        with mock.patch.object(self.query, "request_typesafe",
                               return_value=self.answer(operation="ambiguous")):
            code, output, unused_error = self.run_cli([
                "启动还是暂停", "--log", self.path, "--api-key-file", self.write_key(), "--json"])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(output)["status"], "needs_selection")

    def test_malformed_or_inconsistent_answers_are_rejected(self):
        examples = [{}, {"answers": []}]
        bad = self.answer()
        bad["answers"]["operation"]["choice"] = "erase_logs"
        examples.append(bad)
        bad = self.answer()
        bad["answers"]["operation"]["probabilities"]["pause"] = float("nan")
        examples.append(bad)
        bad = self.answer()
        bad["answers"]["operation"]["probabilities"]["pause"] = 0.5
        examples.append(bad)
        bad = self.answer()
        bad["answers"]["operation"]["choice"] = "pause"
        examples.append(bad)
        for response in examples:
            with self.subTest(response=response):
                with mock.patch.object(self.query, "request_typesafe", return_value=response):
                    with self.assertRaises(self.query.QueryError):
                        self.query.classify_query("启动", "fake-key")

    def test_explicit_natural_language_time_requires_manual_bounds(self):
        self.write_records([record()])
        with mock.patch.object(self.query, "request_typesafe",
                               return_value=self.answer(scope="explicit")):
            arguments = ["今天启动的记录", "--log", self.path,
                         "--api-key-file", self.write_key(), "--json"]
            code, output, unused_error = self.run_cli(arguments)
            self.assertEqual(code, 3)
            self.assertEqual(json.loads(output)["status"], "needs_selection")
            code, output, unused_error = self.run_cli(arguments + [
                "--since", "2026-09-20T00:00:00Z", "--until", "2026-09-20T23:59:59Z"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["matched_count"], 1)

    def test_service_failure_is_reported_without_leaking_the_key(self):
        opener = mock.Mock()
        opener.open.side_effect = urllib.error.HTTPError(
            "https://api.typesafe.ai/v1/systemone", 401,
            "fixture-secret-not-for-reports", {}, io.BytesIO(b"sensitive server body"))
        with mock.patch.object(self.query.urllib.request, "build_opener", return_value=opener):
            code, output, error = self.run_cli([
                "查启动", "--log", self.path, "--api-key-file", self.write_key(), "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output)["status"], "error")
        self.assertNotIn("fixture-secret-not-for-reports", output + error)
        self.assertNotIn("sensitive server body", output + error)

    def test_manual_time_bounds_ignore_unused_time_uncertainty(self):
        self.write_records([record()])
        with mock.patch.object(self.query, "request_typesafe",
                               return_value=self.answer(scope_probability=0.55)):
            code, output, unused_error = self.run_cli([
                "查启动", "--log", self.path, "--api-key-file", self.write_key(),
                "--since", "2026-09-20T00:00:00Z", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["matched_count"], 1)

    def test_gap_warning_and_malformed_result_fields_do_not_hide_records(self):
        self.write_records([
            record(operation_id=1, phase=[], result={}),
            record(operation_id=0, category="logger", name="records_dropped",
                   phase="gap", result="dropped", value=12),
        ])
        code, output, unused_error = self.run_cli([
            "--operation", "start", "--log", self.path])
        self.assertEqual(code, 0)
        self.assertIn("12", output)
        self.assertIn("日志不完整", output)
        self.assertIn("找到 1 次", output)

    def test_non_json_service_response_is_not_accepted(self):
        response = JsonResponse({})
        response.data = b"<html>service unavailable</html>"
        opener = mock.Mock()
        opener.open.return_value = response
        with mock.patch.object(self.query.urllib.request, "build_opener", return_value=opener):
            with self.assertRaises(self.query.QueryError):
                self.query.classify_query("启动", "fake-key")

    def test_rotated_files_keep_stages_together_without_rewriting_either_file(self):
        self.write_records([record(phase="press", target="0X9", name="MB_COIL_9")])
        rotated = self.path + ".1"
        os.rename(self.path, rotated)
        self.write_records([record(phase="release", target="0X9", name="MB_COIL_9",
                                   sequence=2, request_id=11, parent_request_id=10, value=0)])
        with open(rotated, "rb") as stream:
            old_contents = stream.read()
        before = self.digest()
        code, output, unused_error = self.run_cli([
            "--operation", "reset", "--log", self.path, "--json"])
        self.assertEqual(code, 0)
        operations = json.loads(output)["operations"]
        self.assertEqual(len(operations), 1)
        self.assertEqual([event["phase"] for event in operations[0]], ["press", "release"])
        self.assertEqual(self.digest(), before)
        with open(rotated, "rb") as stream:
            self.assertEqual(stream.read(), old_contents)

    def test_limit_keeps_a_whole_operation_including_its_other_targets(self):
        self.write_records([
            record(operation_id=1),
            record(operation_id=2, sequence=2),
            record(operation_id=2, sequence=3, target="0X8", name="MB_COIL_8"),
        ])
        code, output, unused_error = self.run_cli([
            "--operation", "start", "--log", self.path, "--limit", "1", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(payload["matched_count"], 2)
        self.assertEqual(payload["shown_count"], 1)
        self.assertEqual([event["target"] for event in payload["operations"][0]], ["0X7", "0X8"])


if __name__ == "__main__":
    unittest.main()
