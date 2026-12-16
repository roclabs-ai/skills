#!/usr/bin/env python3
"""Generate a page-oriented Modbus command/readback/display matrix.

The reviewed Markdown table remains the semantic source of truth.  This script
pairs command rows with their feedback rows, then adds the original FStudio
page references that have not yet been folded into that reviewed table.

Keep this script compatible with the Python 3.5 runtime used by the target
project tooling.
"""

from __future__ import print_function

import csv
import io
import json
import os
import re
import sys


from product_profile import ROOT
# Read the existing roc-workspace-mcu archive; never write generated files there.
DOCS_ROOT = os.environ.get(
    "WASH_DOCS_DIR", os.path.join(os.path.dirname(ROOT), "memory", "mcu")
)
REVIEW_TABLE = os.path.join(DOCS_ROOT, "project-function-review", "功能与点位总表.md")
MODBUS_MAP = os.path.join(ROOT, "config", "modbus-map.csv")
FSTUDIO_MODEL = os.path.join(
    ROOT, "outputs", "fstudio-screen-model", "screens.json"
)
MODBUS_DETAIL = os.path.join(
    ROOT,
    "outputs",
    "modbus-points-20251212",
    "2代主控-20251212-Modbus点位明细.json",
)
CONTROL_REVIEW = os.path.join(
    ROOT, "outputs", "modbus-write-review", "controls.csv"
)
OUTPUT_DIR = os.path.join(ROOT, "outputs", "page-point-matrix")
OUTPUT_CSV = os.path.join(OUTPUT_DIR, "页面功能点位对照表.csv")
OUTPUT_MD = os.path.join(
    OUTPUT_DIR, "页面功能点位对照表.md"
)
OUTPUT_FAULT_MD = os.path.join(
    OUTPUT_DIR, "故障点位表.md"
)


FIELDS = [
    "页面",
    "功能",
    "下发点",
    "下发值或动作",
    "实际读取点",
    "原始值到页面显示",
    "页面条件",
    "证据边界",
]


PAGE_ORDER = [
    "初始界面",
    "初始界面 / 主页",
    "出厂设置",
    "初始界面 / 出厂设置",
    "主界面",
    "车型选择",
    "养护设定",
    "刷组选择340",
    "水路选择",
    "风机选择340",
    "洗车统计",
    "取消选项",
    "参数设定",
    "排水设置",
    "小刷设置",
    "侧刷设置",
    "恢复出厂",
    "扰民设置",
    "洗车程式（参数设定内）",
    "启动设置",
    "高级设置",
    "其他设置",
    "顶刷参数设置",
    "报警系统",
    "多页面共用",
]


SCREEN_ALIASES = {
    "洗车程式（参数设定内）": ["默认模式"],
    "洗车统计": ["洗车台数"],
    "初始界面 / 主页": ["初始界面", "主界面"],
    "初始界面 / 出厂设置": ["出厂设置", "初始界面"],
}


LOCAL_POINT_PREFIXES = {
    "65789": "RW",
    "65792": "SRW",
}


LOCAL_DEVICE_ID = "664f2a70-3718-47b7-9601-542c4d48d4cb"


NON_340_POINTS = {
    "0X13", "0X213",
    "0X14", "0X214",
    "0X17", "0X217",
    "0X34", "0X234",
    "0X52", "0X252",
    "0X58", "0X258",
    "0X59", "0X259",
    "0X60", "0X260",
    "0X71",
    "0X82", "0X282",
    "0X91", "0X291",
    "0X92", "0X292",
    "0X40", "0X240",
    "0X107", "0X307",
    "0X115", "0X315",
    "4X3", "4X203",
    "4X18", "4X218",
    "4X44", "4X244",
    "4X166", "4X214", "4X227", "4X231", "4X366",
    "4X213", "4X215", "4X216",
}


def clean(value):
    return value.strip().replace("`", "")


def parse_review_rows():
    rows = []
    with io.open(REVIEW_TABLE, "r", encoding="utf-8") as handle:
        for line in handle:
            if not line.startswith("| "):
                continue
            cells = [part.strip() for part in line.rstrip().split("|")[1:-1]]
            if not cells or not cells[0].isdigit() or len(cells) < 12:
                continue
            rows.append(
                {
                    "number": cells[0],
                    "page": cells[1],
                    "function": cells[2],
                    "point": clean(cells[3]),
                    "category": cells[4],
                    "behavior": cells[5],
                    "related": clean(cells[6]),
                    "condition": cells[7],
                    "display": cells[8],
                    "implementation": cells[9],
                    "dev": cells[10],
                    "evidence": cells[11],
                }
            )
    return rows


def is_external_point(value):
    return re.match(r"^[04]X[0-9]+$", value or "") is not None


def is_write_row(row):
    category = row["category"]
    return "命令点" in category or "设置写入点" in category


def is_feedback_row(row):
    category = row["category"]
    return "反馈点" in category


def compact_function(name):
    suffixes = [
        "设置值输入",
        "切换请求",
        "启动请求",
        "请求",
        "输入",
    ]
    result = name
    for suffix in suffixes:
        if result.endswith(suffix):
            result = result[: -len(suffix)]
            break
    return result or name


def send_action(row):
    text = row["behavior"]
    point = row["point"]
    if "Reset" in text or "按下写 ON" in text:
        return "FC05：按下写 1，松开/滑出/切页前写 0"
    if point.startswith("0X"):
        if "OFF" in text and "ON" not in text:
            return "FC05：写 0"
        return "FC05：点击写 1；默认 ON 不自动补写 0"
    if point.startswith("4X"):
        if point in ("4X38", "4X39"):
            return (
                "FC06：页面输入 0.7～1.5；原工程底层范围为 7～15；"
                "输入 1.0 是否实际写 10 尚待抓包"
            )
        if "99,999,999" in text:
            return "FC16：写 32 位输入值，低字在前；范围 0～99,999,999"
        return "FC06：{0}".format(text)
    return text


def feedback_display(feedback):
    behavior = feedback["behavior"]
    display = feedback["display"]
    evidence = feedback["evidence"]
    parts = []
    if behavior and not behavior.startswith("读取"):
        parts.append(behavior)
    if display:
        point = feedback["point"]
        if point in ("4X238", "4X239"):
            parts.append("原始整数 ÷ 10 后显示一位小数；{0}".format(display))
        elif point in ("4X240", "4X241"):
            parts.append(
                "原始整数 N → 数值框显示 N；页面说明每格 25 mm；{0}".format(
                    display
                )
            )
        elif point in ("4X257", "4X258"):
            parts.append(
                "原始有符号整数 N → 数值框显示 N；页面说明每格 25 mm；{0}".format(
                    display
                )
            )
        elif point.startswith("4X") and not parts:
            parts.append("原始整数 N → {0}".format(display))
        else:
            parts.append(display)
    if "Windows 已验证" in evidence:
        parts.append(evidence.split("；")[0])
    return "；".join(parts)


def evidence_summary(command, feedback):
    parts = []
    for row in [command, feedback]:
        if not row:
            continue
        text = row["evidence"]
        if text and text not in parts:
            parts.append(text)
    return " / ".join(parts)


def point_refs(text):
    value = text or ""
    refs = set(re.findall(r"(?:0X|4X)[0-9]+", value))
    for area, start, end in re.findall(
        r"((?:0X|4X))([0-9]+)～(?:(?:0X|4X))?([0-9]+)", value
    ):
        refs.update(
            "{0}{1}".format(area, number)
            for number in range(int(start), int(end) + 1)
        )
    return refs


_SCREEN_POSITION_INDEX = None


def screen_position_index():
    global _SCREEN_POSITION_INDEX
    if _SCREEN_POSITION_INDEX is not None:
        return _SCREEN_POSITION_INDEX

    with io.open(FSTUDIO_MODEL, "r", encoding="utf-8") as handle:
        screens = json.load(handle)["screens"]
    with io.open(MODBUS_DETAIL, "r", encoding="utf-8") as handle:
        occurrences = json.load(handle)["occurrences"]

    component_positions = {}
    for screen in screens:
        for widget in screen["widgets"]:
            position = widget["position"]
            key = (screen["name"], str(widget["component_id"]))
            component_positions.setdefault(key, []).append(
                (
                    widget["type"],
                    (
                        float(position["y"]),
                        float(position["x"]),
                        float(position["height"]),
                        float(position["width"]),
                    ),
                )
            )

    type_names = {
        "开关/指示灯": "SwitchInfo",
        "数值/字符": "NumericCharInfo",
    }
    result = {}
    for occurrence in occurrences:
        if not occurrence.get("active"):
            continue
        screen_name = occurrence.get("screen", "")
        address = occurrence.get("address", "")
        if not screen_name or not address:
            continue
        candidates = component_positions.get(
            (screen_name, str(occurrence.get("component_id", ""))), []
        )
        expected_type = type_names.get(occurrence.get("component_type", ""))
        if expected_type:
            typed = [
                position
                for widget_type, position in candidates
                if widget_type == expected_type
            ]
            if typed:
                candidates = [(expected_type, position) for position in typed]
        for unused_type, position in candidates:
            result.setdefault((screen_name, address), []).append(position)

    for screen in screens:
        for widget in screen["widgets"]:
            position_data = widget["position"]
            position = (
                float(position_data["y"]),
                float(position_data["x"]),
                float(position_data["height"]),
                float(position_data["width"]),
            )
            input_data = widget.get("input", {})
            if input_data.get("device_id") == LOCAL_DEVICE_ID:
                prefix = LOCAL_POINT_PREFIXES.get(
                    str(input_data.get("register_id", ""))
                )
                address = input_data.get("address", "")
                if prefix and address:
                    result.setdefault(
                        (screen["name"], prefix + str(address)), []
                    ).append(position)
            for action in widget.get("actions", []):
                for node in action.get("address_nodes", []):
                    if node.get("device_id") != LOCAL_DEVICE_ID:
                        continue
                    prefix = LOCAL_POINT_PREFIXES.get(
                        str(node.get("register_id", ""))
                    )
                    address = node.get("main_address", "")
                    if prefix and address:
                        result.setdefault(
                            (screen["name"], prefix + str(address)), []
                        ).append(position)

    _SCREEN_POSITION_INDEX = result
    return result


def row_point_candidates(row, field):
    value = row[field] or ""
    points = sorted(
        point_refs(value),
        key=lambda point: (point[:2], int(point[2:])),
    )
    local_point = re.sub(r"（.*$", "", value)
    if local_point.startswith(("RW", "SRW")):
        points.append(local_point)
    return points


def row_layout_position(row):
    index = screen_position_index()
    screens = SCREEN_ALIASES.get(row["页面"], [row["页面"]])
    for screen_name in screens:
        for field in ("下发点", "实际读取点"):
            positions = []
            for point in row_point_candidates(row, field):
                positions.extend(index.get((screen_name, point), []))
            if positions:
                position = sorted(positions, key=lambda item: (item[0], item[1]))[
                    0
                ]
                return position + (screen_name,)
    return None


def fallback_point_key(row):
    points = point_refs(row["下发点"] + " " + row["实际读取点"])
    if points:
        point = sorted(
            points, key=lambda value: (value[:2], int(value[2:]))
        )[0]
        return (point[:2], int(point[2:]))
    return ("ZZ", 999999)


def sort_rows_by_layout(rows):
    missing = []
    for page in set(row["页面"] for row in rows):
        page_rows = [row for row in rows if row["页面"] == page]
        positioned = []
        unpositioned = []
        for row in page_rows:
            position = row_layout_position(row)
            if position is None:
                unpositioned.append(row)
                if not is_fault_row(row):
                    missing.append("{0}:{1}".format(page, row["功能"]))
            else:
                positioned.append((position, row))

        positioned.sort(
            key=lambda item: (
                item[0][0],
                item[0][1],
                fallback_point_key(item[1]),
                item[1]["功能"],
            )
        )
        bands = []
        for position, row in positioned:
            if not bands or position[0] - bands[-1][0] > 24:
                bands.append([position[0], []])
            bands[-1][1].append((position, row))

        ordered = []
        for unused_y, band in bands:
            band.sort(
                key=lambda item: (
                    item[0][1],
                    item[0][0],
                    fallback_point_key(item[1]),
                    item[1]["功能"],
                )
            )
            ordered.extend(band)
        unpositioned.sort(
            key=lambda row: (fallback_point_key(row), row["功能"])
        )

        for order, item in enumerate(ordered):
            position, row = item
            row["_layout_order"] = order
            row["_layout_y"] = position[0]
            row["_layout_x"] = position[1]
        for offset, row in enumerate(unpositioned):
            row["_layout_order"] = len(ordered) + offset

    if missing:
        raise RuntimeError(
            "screen positions missing from matrix rows: {0}".format(
                ",".join(sorted(missing))
            )
        )
    rows.sort(key=row_sort_key)
    return rows


def paired_review_rows(review_rows):
    results = []
    used_feedback = set()
    for index, row in enumerate(review_rows):
        if not is_write_row(row):
            continue
        if row["point"] in ("0X10", "0X19"):
            # These addresses have page-specific ON/OFF/Reset semantics and are
            # expanded explicitly in extra_rows().
            continue
        feedback = None
        if is_external_point(row["related"]):
            for candidate_index, candidate in enumerate(review_rows):
                if candidate["point"] != row["related"]:
                    continue
                if candidate["related"] != row["point"]:
                    continue
                if not is_feedback_row(candidate):
                    continue
                feedback = candidate
                used_feedback.add(candidate_index)
                break
        results.append(
            {
                "页面": row["page"],
                "功能": compact_function(row["function"]),
                "下发点": row["point"],
                "下发值或动作": send_action(row),
                "实际读取点": feedback["point"] if feedback else "无",
                "原始值到页面显示": (
                    feedback_display(feedback)
                    if feedback
                    else "没有独立反馈；写成功不能当作设备执行完成"
                ),
                "页面条件": row["condition"],
                "证据边界": evidence_summary(row, feedback),
            }
        )

    for index, row in enumerate(review_rows):
        if index in used_feedback or is_write_row(row):
            continue
        if is_feedback_row(row):
            # A feedback row with no command pair is still retained as read-only.
            pass
        results.append(
            {
                "页面": row["page"],
                "功能": row["function"],
                "下发点": "—",
                "下发值或动作": "只读"
                if is_external_point(row["point"])
                else row["behavior"],
                "实际读取点": row["point"],
                "原始值到页面显示": "{0}；{1}".format(
                    row["behavior"], row["display"]
                ).strip("；"),
                "页面条件": row["condition"],
                "证据边界": row["evidence"],
            }
        )
    return results


def extra_rows():
    rows = []

    def add(page, function, send, action, read, display, condition, evidence):
        rows.append(
            {
                "页面": page,
                "功能": function,
                "下发点": send,
                "下发值或动作": action,
                "实际读取点": read,
                "原始值到页面显示": display,
                "页面条件": condition,
                "证据边界": evidence,
            }
        )

    add(
        "主界面",
        "前进",
        "0X5",
        "FC05：按下写 1，松开/滑出写 0（Reset）",
        "0X205",
        "0/1 更新按钮两状态图；1 的准确机械含义未确认",
        "无",
        "原工程静态确认；尚未做 0X5 专项抓包和 MCU 台架验证",
    )
    add(
        "主界面",
        "排水",
        "0X6",
        "FC05：按下写 1，松开/滑出写 0（Reset）",
        "0X206",
        "0/1 更新按钮两状态图；1 的准确排水状态未确认",
        "无",
        "原工程静态确认；尚未做 0X6 专项抓包和 MCU 台架验证",
    )
    add(
        "主界面",
        "走行脉冲",
        "—",
        "只读",
        "4X201",
        "原始整数 N → 页面显示 N；单位和传感器来源未确认",
        "无",
        "Windows 已验证原始值 12 显示 12",
    )
    add(
        "主界面",
        "进入养护设定通知",
        "0X10",
        "FC05：进入养护页前写 1",
        "无",
        "无直接显示反馈",
        "无",
        "原工程动作引用确认；0X10 的 MCU 业务含义未确认",
    )
    add(
        "养护设定",
        "返回主页通知",
        "0X10",
        "FC05：返回主页前写 0",
        "无",
        "无直接显示反馈",
        "无",
        "原工程动作引用确认；0X10 的 MCU 业务含义未确认",
    )
    add(
        "参数设定",
        "进入顶刷参数通知",
        "0X10",
        "FC05：打开顶刷参数页前写 1",
        "无",
        "无直接显示反馈",
        "入口要求 RW100=1、3、4",
        "原工程动作引用确认；0X10 的 MCU 业务含义未确认",
    )
    add(
        "顶刷参数设置",
        "关闭页面通知",
        "0X10",
        "FC05：关闭顶刷参数页前写 0",
        "无",
        "无直接显示反馈",
        "无",
        "原工程动作引用确认；0X10 的 MCU 业务含义未确认",
    )

    optional = [
        ("顶刷启用", "0X31", "0X231", "顶刷 ON/OFF"),
        ("侧刷启用", "0X32", "0X232", "侧刷 ON/OFF"),
        ("底喷启用", "0X33", "0X233", "底喷启用/关闭"),
        ("轮刷启用", "0X34", "0X234", "轮刷启用/关闭"),
        ("顶风启用", "0X35", "0X235", "顶风 ON/OFF"),
        ("RO 水启用", "0X36", "0X236", "RO ON/OFF"),
        ("泡沫启用", "0X37", "0X237", "泡沫 ON/OFF"),
        ("高光蜡启用", "0X38", "0X238", "高光蜡 ON/OFF"),
        ("后视镜躲避", "0X39", "0X239", "后视镜躲避"),
    ]
    for function, send, read, label in optional:
        condition = "仅 RW100=1；340（RW100=3）隐藏" if send == "0X34" else "无"
        display = "反馈 0：蓝色；反馈 1：橙色；文字按 {0} 两状态切换".format(label)
        if send == "0X39":
            display = "反馈 0：蓝色；反馈 1：橙色；两状态文字均为后视镜躲避"
        add(
            "取消选项（可选功能）",
            function,
            send,
            "FC05：点击写 1；抓包未见自动写 0",
            read,
            display,
            condition,
            "Windows 已验证 340 页面按钮的写 1 和反馈显示",
        )

    add(
        "顶刷退出距离",
        "顶刷车尾提前收回距离",
        "4X166",
        "FC06：输入 15～40 的整数；默认说明为 30",
        "4X366",
        "原始整数 N → 页面显示 N；数值越大，页面说明为顶刷收回越早",
        "页面入口/说明使用 RW100 条件；准确可用范围仍按原工程条件",
        "原工程静态确认；未做 Windows 输入抓包或 MCU 验证",
    )
    add(
        "顶刷退出距离",
        "SUV 车尾清洗",
        "0X40",
        "FC05：点击写 1；默认 ON 不自动补写 0",
        "0X240",
        "原工程文字顺序推定 0：SUV 车尾清洗，1：SUV 车尾不洗",
        "RW100=3 或 4",
        "地址和文字来自原工程；0/1 文字对应尚未做 Windows 动态验证",
    )
    add(
        "顶刷退出距离",
        "返回主页通知",
        "0X10",
        "FC05：关闭页面时写 0",
        "无",
        "无直接显示反馈",
        "无",
        "原工程动作引用确认；0X10 的 MCU 业务含义未确认",
    )

    add(
        "恢复出厂",
        "恢复出厂参数",
        "0X19",
        "FC05：按下写 1，松开/滑出写 0（Reset）",
        "无",
        "没有完成反馈；不能显示“恢复成功”",
        "需先进入等级 2 的参数设置",
        "原工程静态确认；0X19 专项报文、恢复范围和 MCU 结果未验证",
    )
    add(
        "高级设置",
        "排水",
        "0X19",
        "FC05：点击写 1；默认 ON 不自动补写 0",
        "无",
        "没有状态反馈；不能与恢复出厂的结果混用",
        "340 不支持；当前 LVGL 等级 4 页面仍显示，项目实现与文档不一致",
        "原工程静态残留；当前 RW100=3 模拟器实测仍可见",
    )

    add(
        "联网设置",
        "上网方式（4G/WiFi）",
        "0X107",
        "FC05：点击写 1；默认 ON 不自动补写 0",
        "0X307",
        "原工程文字顺序推定 0：4G，1：WiFi",
        "页面入口要求本机权限等级 3",
        "原工程静态确认；当前 TinaLinux Profile 未执行联网功能",
    )
    add(
        "联网设置",
        "网络状态/开机请求",
        "0X18",
        "FC05：点击写 1；与默认模式页面同址复用",
        "4X227",
        "0～9 依次显示：网络开机中、初始化、SIM 异常、无网络、无服务器、服务器已连接、下载中、下载中、升级失败、下载完成等待重启",
        "页面入口要求本机权限等级 3",
        "状态文字来自原工程；同址复用和 MCU 状态枚举未动态验证",
    )
    add(
        "联网设置",
        "心跳",
        "4X18",
        "FC06：输入整数 8～30",
        "4X218",
        "原始整数 N → 页面显示 N；单位未标明",
        "页面入口要求本机权限等级 3",
        "原工程静态确认；当前 TinaLinux Profile 未执行联网功能",
    )
    add(
        "联网设置",
        "WiFi 名称",
        "4X3",
        "文本写入未开放：最长 16 字符，寄存器打包/跨度未知",
        "4X203",
        "读取后显示文本；字符编码、字节序和结束符均未确认",
        "页面入口要求本机权限等级 3",
        "原工程有控件；当前实现明确标记 unsupported",
    )
    add(
        "联网设置",
        "WiFi 密码",
        "4X44",
        "文本写入未开放：最长 16 字符，寄存器打包/跨度未知",
        "4X244",
        "读取后显示密码字段；不得记录或导出密码内容",
        "页面入口要求本机权限等级 3",
        "原工程有控件；当前实现明确标记 unsupported",
    )
    add(
        "联网设置",
        "SIM 卡号后 10 位",
        "—",
        "只读",
        "4X231",
        "页面按最多 10 位字符显示；当前点表仍标为单个 UInt16，跨度不可信",
        "页面入口要求本机权限等级 3",
        "原工程控件确认；数据打包和跨度未确认",
    )
    add(
        "联网设置",
        "信号检测",
        "0X115",
        "FC05：点击写 1；默认 ON 不自动补写 0",
        "0X315",
        "0/1 更新检测按钮状态；准确业务含义未确认",
        "页面入口要求本机权限等级 3",
        "原工程静态确认；当前 TinaLinux Profile 未执行联网功能",
    )
    add(
        "联网设置",
        "信号检测数值",
        "—",
        "只读",
        "4X214",
        "原始整数 N → 页面显示 N；页面说明 16 以上正常、99 表示检测不到",
        "页面入口要求本机权限等级 3",
        "原工程静态确认；阈值和来源未动态验证",
    )

    add(
        "无入口的“台数显示”页",
        "洗车总台数",
        "—",
        "只读",
        "4X211",
        "32 位低字在前：显示值 = 4X211 + 下一字 × 65536",
        "当前页面跳转关系中未找到入口",
        "原工程控件确认；该页用途和统计语义未确认",
    )
    return rows


def merge_rows(rows):
    seen = set()
    merged = []
    for row in rows:
        key = (
            row["页面"],
            row["功能"],
            row["下发点"],
            row["实际读取点"],
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(row)
    return merged


def filter_340_rows(rows):
    filtered = []
    for source in rows:
        if source["页面"] == "无入口的“台数显示”页":
            continue
        if source["页面"] == "联网设置":
            continue
        if source["页面"] == "顶刷退出距离":
            continue
        if source["下发点"] in NON_340_POINTS:
            continue
        if source["页面"] == "高级设置" and source["下发点"] == "0X19":
            continue

        row = dict(source)
        page = row["页面"]
        if page in ("刷组控制 340、360、370", "刷组控制 340、360"):
            row["页面"] = "刷组选择340"
            row["页面条件"] = "无"
        elif page == "风机控制 340、360/370":
            row["页面"] = "风机选择340"
            row["页面条件"] = "无"
        elif page == "水路控制":
            row["页面"] = "水路选择"
        elif page == "取消选项（可选功能）":
            row["页面"] = "取消选项"
        elif page == "默认模式":
            row["页面"] = "洗车程式（参数设定内）"
            row["页面条件"] = "需先进入等级 2 的参数设定"
        elif page == "顶刷参数设置 / 刷组控制 340、360、370":
            parameter_row = dict(row)
            parameter_row["页面"] = "顶刷参数设置"
            parameter_row["页面条件"] = "入口要求等级 2，RW100=3"
            filtered.append(parameter_row)
            row["页面"] = "刷组选择340"
            row["页面条件"] = "无"

        if row["页面"] == "洗车程式（参数设定内）" and row["下发点"] == "0X18":
            row["证据边界"] = row["证据边界"].replace(
                "；还被联网设置复用，实际切换时序和点位复用待验证",
                "；实际切换时序待验证",
            )

        condition = row["页面条件"]
        condition = condition.replace("RW100=1、3、4", "RW100=3")
        condition = condition.replace("RW100=3 或 4", "RW100=3")
        if row["页面"] == "顶刷退出距离" and "RW100" in condition:
            condition = "RW100=3"
        row["页面条件"] = condition
        filtered.append(row)
    return merge_rows(filtered)


def map_points():
    with io.open(MODBUS_MAP, "r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def validate_coverage(rows):
    expected = set(
        row["logical_addr"]
        for row in map_points()
        if row["logical_addr"] not in NON_340_POINTS
    )
    actual = set()
    for row in rows:
        actual.update(point_refs(row["下发点"]))
        actual.update(point_refs(row["实际读取点"]))
    missing = sorted(
        expected - actual,
        key=lambda value: (value[:2], int(value[2:])),
    )
    extra = sorted(
        actual - expected,
        key=lambda value: (value[:2], int(value[2:])),
    )
    if missing or extra:
        raise RuntimeError(
            "point coverage mismatch: missing={0}, extra={1}".format(
                ",".join(missing), ",".join(extra)
            )
        )
    return len(expected)


def modbus_point_count(rows):
    points = set()
    for row in rows:
        points.update(point_refs(row["下发点"]))
        points.update(point_refs(row["实际读取点"]))
    return len(points)


def is_fault_row(row):
    return (
        row["页面"] == "报警系统"
        or row["功能"] == "CPU 时钟电池故障"
    )


def read_function_code(row):
    points = point_refs(row["实际读取点"])
    if any(point.startswith("0X") for point in points):
        return "FC01"
    if any(point.startswith("4X") for point in points):
        return "FC03"
    return "—"


def validate_340_project():
    with io.open(CONTROL_REVIEW, "r", encoding="utf-8-sig", newline="") as handle:
        controls = list(csv.DictReader(handle))

    expected_pages = {
        "刷组选择340": {
            "0X51": ("MB_COIL_251", "on"),
            "0X53": ("MB_COIL_253", "on"),
            "0X54": ("MB_COIL_254", "on"),
            "0X55": ("MB_COIL_255", "on"),
            "0X56": ("MB_COIL_256", "on"),
            "0X57": ("MB_COIL_257", "on"),
            "0X64": ("MB_COIL_264", "on"),
            "0X65": ("MB_COIL_265", "reset"),
        },
        "风机选择340": {
            "0X93": ("MB_COIL_293", "on"),
            "0X94": ("MB_COIL_294", "on"),
            "0X95": ("MB_COIL_295", "on"),
            "0X96": ("MB_COIL_296", "on"),
        },
    }
    for page, expected in expected_pages.items():
        actual = {}
        for row in controls:
            if row["screen_zh"] != page:
                continue
            actual[row["logical_addr"]] = (
                row["read_point"],
                row["source_operation"],
            )
        if actual != expected:
            raise RuntimeError(
                "340 control mismatch on {0}: {1}".format(page, actual)
            )

    with io.open(FSTUDIO_MODEL, "r", encoding="utf-8") as handle:
        screens = json.load(handle)["screens"]
    by_name = dict((screen["name"], screen) for screen in screens)

    condition_checks = [
        ("主界面", "34", [1, 2]),
        ("主界面", "18", [1, 2]),
        ("主界面", "19", [1]),
        ("养护设定", "7", [3, 4]),
        ("养护设定", "8", [3]),
        ("取消选项", "10", [1]),
        ("水路选择", "2", [1]),
    ]
    for page, component_id, expected_values in condition_checks:
        widget = next(
            item
            for item in by_name[page]["widgets"]
            if str(item["component_id"]) == component_id
            and item["type"] == "SwitchInfo"
        )
        values = [
            int(condition["expected_a"])
            for condition in widget["conditions"]
            if int(condition["register_id"]) == 65789
            and int(condition["address"]) == 100
        ]
        if values != expected_values:
            raise RuntimeError(
                "340 RW100 condition mismatch on {0}:{1}: {2}".format(
                    page, component_id, values
                )
            )

    advanced_drain = [
        row
        for row in controls
        if row["screen_zh"] == "高级设置" and row["logical_addr"] == "0X19"
    ]
    if len(advanced_drain) != 1 or advanced_drain[0]["source_operation"] != "on":
        raise RuntimeError("advanced 0X19 source residue changed")
    return True


def validate_project_control_pairs(rows):
    point_by_id = dict(
        (row["point_id"], row["logical_addr"]) for row in map_points()
    )
    pairs = set(
        (row["下发点"], row["实际读取点"])
        for row in rows
    )
    with io.open(CONTROL_REVIEW, "r", encoding="utf-8-sig", newline="") as handle:
        controls = list(csv.DictReader(handle))
    missing = []
    excluded_screens = {
        "刷组选择360",
        "刷组选择370",
        "风机选择360  370",
        "台数显示",
        "联网设置",
        "顶刷退出距离",
    }
    checked = 0
    for control in controls:
        if control["screen_zh"] in excluded_screens:
            continue
        if control["logical_addr"] in NON_340_POINTS:
            continue
        if control["screen_zh"] == "高级设置" and control["logical_addr"] == "0X19":
            continue
        checked += 1
        read_point = control["read_point"]
        if read_point == "UI_POINT_NONE":
            read_point = "无"
        else:
            read_point = point_by_id.get(read_point, read_point)
        pair = (control["logical_addr"], read_point)
        if pair not in pairs:
            missing.append(
                "{0}:{1}->{2}".format(
                    control["screen_zh"], pair[0], pair[1]
                )
            )
    if missing:
        raise RuntimeError(
            "project control pairs missing from matrix: {0}".format(
                ",".join(missing)
            )
        )
    return checked


def page_sort_key(page):
    try:
        return (PAGE_ORDER.index(page), page)
    except ValueError:
        if " / " in page:
            return (PAGE_ORDER.index("多页面共用"), page)
        return (len(PAGE_ORDER) + 1, page)


def row_sort_key(row):
    return (
        page_sort_key(row["页面"])
        + (row.get("_layout_order", 999999),)
        + fallback_point_key(row)
        + (row["功能"],)
    )


def write_csv(rows):
    if not os.path.isdir(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)
    with io.open(OUTPUT_CSV, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=FIELDS, extrasaction="ignore"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def md_escape(value):
    return value.replace("|", "\\|").replace("\n", " ")


def concise_action(value):
    replacements = [
        (
            "FC05：按下写 1，松开/滑出/切页前写 0",
            "FC05：按下写 `1`，松开写 `0`",
        ),
        (
            "FC05：按下写 1，松开/滑出写 0（Reset）",
            "FC05：按下写 `1`，松开写 `0`",
        ),
        (
            "FC05：点击写 1；默认 ON 不自动补写 0",
            "FC05：写 `1`",
        ),
        (
            "FC05：点击写 1；抓包未见自动写 0",
            "FC05：写 `1`",
        ),
        ("FC05：进入养护页前写 1", "FC05：进入前写 `1`"),
        ("FC05：返回主页前写 0", "FC05：返回前写 `0`"),
        ("FC05：打开顶刷参数页前写 1", "FC05：打开前写 `1`"),
        ("FC05：关闭顶刷参数页前写 0", "FC05：关闭前写 `0`"),
        ("FC05：关闭页面时写 0", "FC05：关闭前写 `0`"),
        (
            "FC05：点击写 1；与默认模式页面同址复用",
            "FC05：写 `1`（与默认模式同址）",
        ),
    ]
    result = value
    for old, new in replacements:
        result = result.replace(old, new)
    return result


def concise_display(value, row):
    local_display = {
        "RW100": "`1～10`：机器类别；控制相关功能入口和按钮",
        "RW101": "`0`：进入出厂设置；`1`：进入主页",
        "SRW10050": "`0/1/2`：中文/英文/西班牙语",
        "SRW10110（占 4 字）": "锁屏密码",
    }
    read_point = row["实际读取点"]
    if read_point in local_display:
        return local_display[read_point]
    result = value
    result = re.sub(r"；Windows 已验证.*$", "", result)
    result = re.sub(r"；Windows 已确认.*$", "", result)
    result = result.replace("；`BAD/STALE`：未知", "")
    result = result.replace("原工程状态顺序：", "")
    result = result.replace("原工程蓝色", "蓝色")
    result = result.replace("原工程黄色", "黄色")
    result = result.replace("；无可信反馈时应显示未知", "")
    result = result.replace("；无可信返回时应显示未知", "")
    result = result.replace("；无可信返回时不能把 `0` 当作真实参数", "")
    result = result.replace("；无可信返回时不能把 `0` 当作真实配置", "")
    result = result.replace(
        "读取字值；等于 `1` 时产生报警；源字段 `Duration=10` 不是触发延时；"
        "当前报警条显示活动数量、发生时刻和文字；历史页记录发生/恢复时间",
        "`1`：报警；`0`：恢复/无报警；历史记录发生和恢复时间",
    )
    result = result.replace(
        "读取字值；等于 `1` 时产生报警；源字段 `Duration=5` 不是触发延时；"
        "当前报警条显示活动数量、发生时刻和文字；历史页记录发生/恢复时间",
        "`1`：报警；`0`：恢复/无报警；历史记录发生和恢复时间",
    )
    result = result.replace(
        "没有独立反馈；写成功不能当作设备执行完成",
        "无独立反馈",
    )
    return result


def concise_condition(value, row):
    result = value
    if result == "无":
        return "—"
    if result.startswith("无；"):
        return result[2:]
    return result


def heading_with_codes(label, codes):
    if not codes:
        return label
    return "{0}（{1}）".format(label, " / ".join(codes))


def page_function_codes(page_rows):
    action_codes = []
    read_codes = []

    for row in page_rows:
        for code in re.findall(r"\bFC\d+\b", row["下发值或动作"]):
            if code not in action_codes:
                action_codes.append(code)

        read_points = point_refs(row["实际读取点"])
        if any(point.startswith("0X") for point in read_points):
            if "FC01" not in read_codes:
                read_codes.append("FC01")
        if any(point.startswith("4X") for point in read_points):
            if "FC03" not in read_codes:
                read_codes.append("FC03")

    action_codes.sort(key=lambda code: int(code[2:]))
    read_codes.sort(key=lambda code: int(code[2:]))
    return action_codes, read_codes


def row_protocol_group_key(row):
    action_codes, read_codes = page_function_codes([row])

    # A command without feedback stays with the same point type when the rest
    # of the page is split into protocol-homogeneous tables.
    group_read_codes = list(read_codes)
    if not group_read_codes and action_codes == ["FC05"]:
        group_read_codes = ["FC01"]
    elif not group_read_codes and action_codes in (["FC06"], ["FC16"]):
        group_read_codes = ["FC03"]

    return tuple(action_codes), tuple(group_read_codes)


def split_protocol_groups(page_rows):
    keys = [row_protocol_group_key(row) for row in page_rows]

    # A read-only row can share the table for the same register type when that
    # read type has exactly one write function on the page.  For example, the
    # top-brush live value stays in the FC06/FC03 numeric table.
    action_keys_by_read = {}
    for action_key, read_key in keys:
        if not action_key:
            continue
        action_keys_by_read.setdefault(read_key, [])
        if action_key not in action_keys_by_read[read_key]:
            action_keys_by_read[read_key].append(action_key)

    groups = []
    by_key = {}
    for row, key in zip(page_rows, keys):
        action_key, read_key = key
        candidates = action_keys_by_read.get(read_key, [])
        if not action_key and len(candidates) == 1:
            key = (candidates[0], read_key)
        if key not in by_key:
            by_key[key] = []
            groups.append(by_key[key])
        by_key[key].append(row)
    return groups


def protocol_group_title(group_rows):
    action_codes, read_codes = page_function_codes(group_rows)
    pair = (tuple(action_codes), tuple(read_codes))
    titles = {
        (("FC05",), ("FC01",)): "开关点",
        (("FC05",), ("FC03",)): "开关下发、数值读取",
        (("FC05",), ()): "开关下发",
        (("FC06",), ("FC03",)): "数值点",
        (("FC16",), ("FC03",)): "32 位数值点",
        ((), ("FC01",)): "只读开关点",
        ((), ("FC03",)): "只读数值点",
        ((), ()): "触摸屏本地点",
    }
    return titles.get(pair, "其他点位")


def write_markdown(rows, point_count):
    pages = []
    for row in rows:
        if row["页面"] not in pages:
            pages.append(row["页面"])

    lines = [
        "# 340 机型页面功能点位表",
        "",
        "更新时间：2026-07-31",
        "",
        "`RW100=3`：340 页面实际使用 **{0} 个 Modbus 点**。".format(point_count),
        "",
        "- 默认位命令写 `1`；Reset 为按下写 `1`、松开写 `0`。",
        "- 没有可信反馈时，状态为未知。",
        "",
        "| 功能码                   | 含义                   |",
        "| ------------------------ | ---------------------- |",
        "| FC05：写 1               | 给开关点写入 1         |",
        "| FC05：按下写 1，松开写 0 | 按住启动，松开停止     |",
        "| FC06：写数值             | 给参数点写入输入的数字 |",
        "| FC16：写多个数值         | 写入连续的 `4X` 点位   |",
        "| FC01：读取开关状态       | 读取 `0X` 点位         |",
        "| FC03：读取数值           | 读取 `4X` 点位         |",
        "",
        "## 逐页面点位",
        "",
    ]

    for page in pages:
        if page == "报警系统":
            continue
        page_rows = [
            row
            for row in rows
            if row["页面"] == page and not is_fault_row(row)
        ]
        if not page_rows:
            continue
        protocol_groups = split_protocol_groups(page_rows)
        lines.extend(["### {0}".format(page), ""])

        for group_rows in protocol_groups:
            action_codes, read_codes = page_function_codes(group_rows)
            action_heading = heading_with_codes("下发值或动作", action_codes)
            read_heading = heading_with_codes("实际读取点", read_codes)
            if len(protocol_groups) > 1:
                lines.extend(
                    ["#### {0}".format(protocol_group_title(group_rows)), ""]
                )
            lines.extend(
                [
                    "| 功能 | 下发点 | {0} | {1} | 实际显示 | 条件 |".format(
                        action_heading, read_heading
                    ),
                    "| --- | --- | --- | --- | --- | --- |",
                ]
            )
            for row in group_rows:
                action = concise_action(row["下发值或动作"])
                if len(action_codes) == 1:
                    prefix = action_codes[0] + "："
                    if action.startswith(prefix):
                        action = action[len(prefix):]
                lines.append(
                    "| {0} | `{1}` | {2} | `{3}` | {4} | {5} |".format(
                        md_escape(row["功能"]),
                        md_escape(row["下发点"]),
                        md_escape(action),
                        md_escape(row["实际读取点"]),
                        md_escape(
                            concise_display(row["原始值到页面显示"], row)
                        ),
                        md_escape(concise_condition(row["页面条件"], row)),
                    )
                )
            lines.append("")

    lines.extend(
        [
            "## 未确认项",
            "",
            "- `4X38/4X39` 回读已确认原始 `10/11` 显示 `1.0/1.1 s`；输入报文编码未确认。",
            "- `4X3/4X44` 文本打包格式未确认，当前不写。",
            "",
        ]
    )
    with io.open(OUTPUT_MD, "w", encoding="utf-8", newline="") as handle:
        handle.write("\n".join(lines))


def write_fault_markdown(rows, point_count):
    fault_rows = [row for row in rows if is_fault_row(row)]
    lines = [
        "# 340 机型故障点位表",
        "",
        "更新时间：2026-07-31",
        "",
        "`RW100=3`：共 **{0} 个故障点**。".format(point_count),
        "",
    ]
    lines.extend(
        [
            "| 故障 | 读取点 | 读取功能码 | 读取值及显示 |",
            "| --- | --- | --- | --- |",
        ]
    )
    for row in fault_rows:
        lines.append(
            "| {0} | `{1}` | {2} | {3} |".format(
                md_escape(row["功能"]),
                md_escape(row["实际读取点"]),
                read_function_code(row),
                md_escape(concise_display(row["原始值到页面显示"], row)),
            )
        )
    lines.append("")
    with io.open(OUTPUT_FAULT_MD, "w", encoding="utf-8", newline="") as handle:
        handle.write("\n".join(lines))


def main():
    unknown_args = [
        arg for arg in sys.argv[1:] if arg != "--overwrite-markdown"
    ]
    if unknown_args:
        raise RuntimeError(
            "unknown arguments: {0}".format(",".join(unknown_args))
        )
    overwrite_markdown = "--overwrite-markdown" in sys.argv[1:]
    review_rows = parse_review_rows()
    rows = filter_340_rows(
        merge_rows(paired_review_rows(review_rows) + extra_rows())
    )
    sort_rows_by_layout(rows)
    point_count = validate_coverage(rows)
    control_count = validate_project_control_pairs(rows)
    validate_340_project()
    write_csv(rows)
    if overwrite_markdown:
        main_rows = [row for row in rows if not is_fault_row(row)]
        fault_rows = [row for row in rows if is_fault_row(row)]
        write_markdown(rows, modbus_point_count(main_rows))
        write_fault_markdown(fault_rows, modbus_point_count(fault_rows))
    print(
        "generated {0} semantic rows across {1} page groups; covered {2} unique Modbus points".format(
            len(rows), len(set(row["页面"] for row in rows)), point_count
        )
    )
    print("matched {0} current project control command/read pairs".format(control_count))
    if overwrite_markdown:
        print(OUTPUT_MD)
        print(OUTPUT_FAULT_MD)
    else:
        print(
            "pass --overwrite-markdown to generate Markdown copies in outputs/page-point-matrix"
        )
    print(OUTPUT_CSV)


if __name__ == "__main__":
    main()
