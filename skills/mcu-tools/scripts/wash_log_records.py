#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read HMI operation evidence without changing logs or contacting a device.

This module intentionally has no AI dependency. Addresses are exact logical
addresses from generated_screens.c, not fuzzy matches on names containing Start.
It uses only the standard library and supports Python 3.5.
"""

import datetime
import json
import os
import re


OPERATION_LABELS = {
    "start": "启动",
    "pause": "暂停",
    "reset": "复位",
    "factory_reset": "恢复出厂参数",
    "language_change": "切换语言",
}

# Source: src/ui/generated_screens.c, home buttons and Factory reset button.
OPERATION_TARGETS = {
    "start": "0X7",
    "pause": "0X8",
    "reset": "0X9",
    "factory_reset": "0X19",
}

_PHASE_LABELS = {
    "submit": "提交",
    "write": "写入",
    "press": "按下",
    "release": "松开",
    "pulse": "脉冲",
    "pulse_on": "脉冲置位",
    "pulse_off": "脉冲复位",
    "save": "保存",
}


def _reject_constant(value):
    raise ValueError("invalid JSON constant: " + value)


def load_records(path, include_rotated=True):
    """Return (events, warnings), keeping source locations on every event.

    Existing .2 and .1 files are read before the current file. Invalid UTF-8,
    invalid JSON and non-object lines are skipped individually. File access
    failures propagate so callers cannot mistake an unreadable file for an
    empty log. The requested current file must exist.
    """
    path = os.path.abspath(str(path))
    paths = []
    if include_rotated:
        paths.extend(candidate for candidate in (path + ".2", path + ".1")
                     if os.path.exists(candidate))
    paths.append(path)
    records, warnings = [], []
    for candidate in paths:
        with open(candidate, "rb") as stream:
            for line_number, raw in enumerate(stream, 1):
                if not raw.strip():
                    continue
                try:
                    record = json.loads(raw.decode("utf-8"),
                                        parse_constant=_reject_constant)
                    if not isinstance(record, dict):
                        raise ValueError("record is not an object")
                except (UnicodeError, ValueError):
                    warnings.append("{}:{}：已跳过损坏的日志行。".format(
                        candidate, line_number))
                    continue
                record["_file"] = candidate
                record["_line"] = line_number
                records.append(record)
                if (record.get("category") == "logger" and
                        record.get("phase") == "gap" and
                        record.get("result") == "dropped"):
                    count = record.get("value")
                    count_text = str(count) if _integer(count) and count >= 0 else "数量未知的"
                    warnings.append("{}:{}：记录器报告丢失 {} 条记录；这份日志不完整。".format(
                        candidate, line_number, count_text))
    return records, warnings


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def event_time_ms(event):
    """Return UTC Unix milliseconds, or None when no usable time is recorded."""
    value = event.get("unix_ms")
    if _integer(value):
        return value
    text = event.get("time")
    if not isinstance(text, str):
        return None
    # The current C logger writes UTC with Z. Also accept an explicit offset
    # when reading a supplied fixture; never guess a timezone for bare dates.
    match = re.match(r"^(.*?)(Z|[+-]\d\d:\d\d)$", text)
    if not match:
        return None
    body, offset = match.groups()
    try:
        dt = None
        for pattern in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
            try:
                dt = datetime.datetime.strptime(body, pattern)
                break
            except ValueError:
                pass
        if dt is None:
            return None
        shift = 0
        if offset != "Z":
            hours, minutes = int(offset[1:3]), int(offset[4:6])
            if hours > 23 or minutes > 59:
                return None
            shift = (hours * 60 + minutes) * (1 if offset[0] == "+" else -1)
        dt = dt.replace(tzinfo=datetime.timezone(datetime.timedelta(minutes=shift)))
        epoch = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
        difference = dt - epoch
        return (difference.days * 86400000 + difference.seconds * 1000 +
                difference.microseconds // 1000)
    except (ValueError, OverflowError):
        return None


def _event_order(event):
    milliseconds = event_time_ms(event)
    sequence = event.get("sequence")
    return (milliseconds is not None, milliseconds if milliseconds is not None else 0,
            sequence if _integer(sequence) else 0)


def group_operations(records):
    """Group only positive operation IDs within the same known session.

    Events without a session or a positive integer ID remain separate. Keep
    every event: a successful release must not hide a failed press.
    """
    groups, by_identity = [], {}
    for event in records:
        operation_id, session = event.get("operation_id"), event.get("session")
        if (_integer(operation_id) and operation_id > 0 and
                isinstance(session, str) and session):
            key = (session, operation_id)
            if key not in by_identity:
                by_identity[key] = []
                groups.append(by_identity[key])
            by_identity[key].append(event)
        else:
            groups.append([event])
    for group in groups:
        group.sort(key=_event_order)
    return groups


def _matches(event, operation):
    if operation == "language_change":
        return (event.get("category") == "local_setting" and
                event.get("name") == "语言切换")
    return (event.get("category") == "modbus" and
            event.get("target") == OPERATION_TARGETS[operation])


def matching_operations(groups, operation):
    """Select whole operations by exact target; newest recorded event first."""
    if operation not in OPERATION_LABELS:
        raise ValueError("不支持的操作：{}".format(operation))
    selected = [group for group in groups
                if any(_matches(event, operation) for event in group)]
    return sorted(selected, key=lambda group: max(_event_order(event) for event in group),
                  reverse=True)


def _text(value, missing="未记录"):
    if value is None or value == "":
        return missing
    # Escape line breaks and terminal controls from supplied log content.
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)[1:-1]
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _time_text(event):
    milliseconds = event_time_ms(event)
    if milliseconds is not None:
        try:
            seconds, remainder = divmod(milliseconds, 1000)
            instant = datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc)
            return "{}.{:03d} UTC".format(instant.strftime("%Y-%m-%d %H:%M:%S"), remainder)
        except (ValueError, OverflowError, OSError):
            pass
    return "时间无法确认（原值：{}）".format(_text(event.get("time")))


# Modbus exception codes retain their protocol meaning; no code proves that a
# mechanical action completed. Unknown codes remain visible in the raw reason.
_EXCEPTION_LABELS = {
    0x01: "不支持的功能码",
    0x02: "无效的数据地址",
    0x03: "无效的数据值",
    0x04: "设备处理故障",
    0x05: "请求已接收，尚未完成",
    0x06: "设备忙",
    0x07: "设备拒绝确认请求",
    0x08: "存储器校验错误",
    0x0A: "网关路径不可用",
    0x0B: "网关目标未响应",
}


def _reason_markers(reason, name):
    if not isinstance(reason, str):
        return []
    # Match complete fields, not substrings in a descriptive reason or a pair
    # marker. Accept spaces or semicolons without rewriting the original text.
    return re.findall(r"(?:^|[;\s])" + name + r"=([^;\s]*)", reason)


def _write_outcome_text(event):
    if event.get("category") not in ("modbus", "shutdown"):
        return None
    reason = event.get("reason")
    outcomes = _reason_markers(reason, "outcome")
    if not outcomes:
        return None
    if len(set(outcomes)) != 1:
        return "写入结果标记冲突；设备执行情况不确定"
    outcome = outcomes[0]
    if outcome == "not_attempted":
        return "日志明确记为这一步写入未尝试"
    if outcome == "confirmed":
        return "这一步写入已确认；不代表机械动作完成"
    if outcome == "unconfirmed":
        return "这一步写入结果未确认；设备执行情况不确定"
    if outcome == "rejected":
        exceptions = _reason_markers(reason, "exception")
        if (exceptions and len(set(exceptions)) == 1 and
                re.match(r"^0[xX][0-9A-Fa-f]{2}$", exceptions[0])):
            code = int(exceptions[0], 16)
            detail = _EXCEPTION_LABELS.get(code, "未识别的拒绝原因")
            return "主板拒绝这一步写入：{}（异常码 0x{:02X}）".format(detail, code)
        return "主板拒绝这一步写入；拒绝原因未明确记录"
    return "写入结果标记无法识别；设备执行情况不确定"


def _result_text(event):
    outcome = _write_outcome_text(event)
    if outcome is not None:
        return outcome
    result = event.get("result")
    if result == "failed" and event.get("category") == "modbus":
        return "记录为这一步写入失败；设备执行情况不确定"
    if result == "write_ack":
        return "主板已正常回复这一步写入；不代表机械动作完成"
    labels = {
        "failed": "这一步失败",
        "not_sent": "日志明确记为这一步未发送",
        "rejected": "这一步被拒绝",
        "cancelled": "这一步已取消",
        "saved": "这一步本地设置已保存",
        "unchanged": "本地设置未改变",
        "started": "这一步已开始，尚不能据此确认完成",
    }
    if result == "completed":
        return ("这一步本地操作已完成" if event.get("category") == "local_setting"
                else "这一步记录为 completed")
    if isinstance(result, str) and result in labels:
        return labels[result]
    return "结果：{}".format(_text(result))


def format_operation(group):
    """Render each recorded stage with source evidence, without causal guesses."""
    if not group:
        return "没有操作记录。"
    ordered = sorted(group, key=_event_order)
    titles = [OPERATION_LABELS[operation] for operation in
              ("start", "pause", "reset", "factory_reset", "language_change")
              if any(_matches(event, operation) for event in ordered)]
    first = ordered[0]
    lines = ["{}｜{}".format("、".join(titles) or "操作记录", _time_text(first)),
             "  会话 {}；操作编号 {}".format(_text(first.get("session")),
                                         _text(first.get("operation_id")))]
    for event in ordered:
        phase = event.get("phase")
        phase_label = _PHASE_LABELS.get(phase, "阶段") if isinstance(phase, str) else "阶段"
        lines.append("  {}｜{}（{}）｜目标 {}".format(
            _time_text(event), phase_label, _text(phase),
            _text(event.get("target"))))
        lines.append("    {} [{}]".format(_result_text(event), _text(event.get("result"))))
        if event.get("has_value") == 1 and event.get("value") is not None:
            lines.append("    记录值：{}".format(_text(event["value"])))
        lines.append("    原因：{}；错误码：{}".format(
            _text(event.get("reason")), _text(event.get("error"))))
        if event.get("has_operation_result") == 1:
            error = event.get("operation_error")
            if _integer(error) and error == 0:
                detail = "本次按下/松开或脉冲组合通信未记录错误；不代表机械动作完成"
            elif _integer(error):
                detail = "本次按下/松开或脉冲组合通信有错误，不能按单步回复判为成功"
            else:
                detail = "组合通信结果不完整，无法确认"
            lines.append("    {}（operation_error={}）".format(detail, _text(error)))
        lines.append("    证据：{}:{}".format(_text(event.get("_file")),
                                          _text(event.get("_line"))))
    return "\n".join(lines)
