#!/usr/bin/env python3
"""Extract a reusable screen/widget model from a Flexem FStudio project."""

from __future__ import print_function

import argparse
import base64
import collections
import hashlib
import json
import os
import xml.etree.ElementTree as ET


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def child(element, name):
    for item in element:
        if local_name(item.tag) == name:
            return item
    return None


def child_text(element, name):
    item = child(element, name)
    return (item.text or "").strip() if item is not None else ""


def descendant(element, name):
    for item in element.iter():
        if local_name(item.tag) == name:
            return item
    return None


def descendant_text(element, name):
    item = descendant(element, name)
    return (item.text or "").strip() if item is not None else ""


def descendant_texts(element, name):
    return [
        (item.text or "").strip()
        for item in element.iter()
        if local_name(item.tag) == name and (item.text or "").strip()
    ]


def own_elements(element):
    """Walk one widget's properties without inheriting grouped child widgets."""
    yield element
    for item in element:
        if local_name(item.tag) != "GraphicsBase":
            for descendant_item in own_elements(item):
                yield descendant_item


def image_sha256(element):
    encoded = descendant_text(element, "ImageData")
    if not encoded:
        return ""
    try:
        data = base64.b64decode(encoded)
    except (TypeError, ValueError):
        return ""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ""
    return hashlib.sha256(data).hexdigest()


NAMED_COLORS = {
    "Black": (0x000000, 255), "White": (0xFFFFFF, 255),
    "Red": (0xFF0000, 255), "Blue": (0x0000FF, 255),
    "Green": (0x008000, 255), "Gray": (0x808080, 255),
    "Grey": (0x808080, 255), "Yellow": (0xFFFF00, 255),
    "Transparent": (0x000000, 0),
}


def parse_color(value, default_rgb=0, default_alpha=0):
    value = (value or "").strip()
    if value in NAMED_COLORS:
        return NAMED_COLORS[value]
    if value.startswith("#"):
        digits = value[1:]
        try:
            if len(digits) == 8:
                return int(digits[2:], 16), int(digits[:2], 16)
            if len(digits) == 6:
                return int(digits, 16), 255
        except ValueError:
            pass
    return default_rgb, default_alpha


def first_graph_state(graphic):
    graph_property = child(graphic, "GraphProperty")
    if graph_property is None:
        graph_property = child(graphic, "GraphicsesProperty")
    if graph_property is None:
        return None
    for item in graph_property.iter():
        if local_name(item.tag) == "GraphStateInfo":
            return item
    return None


def widget_style(graphic):
    normal = child(graphic, "NormalInfo")
    state = first_graph_state(graphic)
    roots = [root for root in (state, normal, graphic) if root is not None]

    def preferred_text(name):
        for root in roots:
            value = descendant_text(root, name)
            if value:
                return value
        return ""

    bg_rgb, bg_alpha = parse_color(preferred_text("BackgroundFillColor"), 0x06377D, 0)
    border_value = preferred_text("BorderColor") or preferred_text("LineColor")
    border_rgb, border_alpha = parse_color(border_value, 0x5A8CAA, 0)
    text_rgb, text_alpha = parse_color(preferred_text("FontColor"), 0xFFFFFF, 255)
    return {
        "background_rgb": bg_rgb,
        "background_alpha": bg_alpha,
        "border_rgb": border_rgb,
        "border_alpha": border_alpha,
        "text_rgb": text_rgb,
        "text_alpha": text_alpha,
        "border_width": int(number(preferred_text("LineWidth") or
                                   preferred_text("OutlineBorderSize"), 0)),
        "font_size": int(number(preferred_text("FontSize"), 16)),
    }


def maximum_int(element, name):
    values = []
    for value in descendant_texts(element, name):
        try:
            values.append(int(value))
        except ValueError:
            pass
    return max(values) if values else 0


def number(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def xsi_type(element):
    for key, value in element.attrib.items():
        if local_name(key) == "type":
            return value
    return local_name(element.tag)


def position_of(graphic):
    display = child(graphic, "DisplaySettings")
    normal = child(graphic, "NormalInfo")
    candidates = []
    if display is not None:
        candidates.append(descendant(display, "Position"))
        candidates.append(display)
    if normal is not None:
        candidates.append(descendant(normal, "Position"))
    candidates.append(descendant(graphic, "Position"))

    for position in candidates:
        if position is None:
            continue
        width = number(child_text(position, "Width"))
        height = number(child_text(position, "Height"))
        if width > 0 and height > 0:
            return {
                "x": number(child_text(position, "X")),
                "y": number(child_text(position, "Y")),
                "width": width,
                "height": height,
            }
    return None


def condition_values(graphic):
    for control in graphic.iter():
        if local_name(control.tag) != "ConditionControl":
            continue
        if descendant_text(control, "IsLogicControl").lower() != "true":
            continue
        values = []
        for item in control.iter():
            if local_name(item.tag) != "LogicConditionItem":
                continue
            raw = descendant(item, "Raw")
            if raw is None:
                continue
            condition_type = descendant_text(item, "LogicCondition")
            relation = child_text(item, "LogicRelation") or "AND"
            if condition_type == "Word":
                word_condition = descendant(item, "WordCondition")
                variable_a = child(word_condition, "VariableA") if word_condition is not None else None
                variable_b = child(word_condition, "VariableB") if word_condition is not None else None
                expected_a = descendant_text(variable_a, "Constant") if variable_a is not None else "0"
                expected_b = descendant_text(variable_b, "Constant") if variable_b is not None else ""
                comparator_a = child_text(word_condition, "ComparatorA") if word_condition is not None else "Equal"
                comparator_b = child_text(word_condition, "ComparatorB") if word_condition is not None else ""
                within_relation = child_text(word_condition, "Relationship") if word_condition is not None else ""
            else:
                expected_a = "1" if descendant_text(item, "BitStatus") == "On" else "0"
                expected_b = ""
                comparator_a = "Equal"
                comparator_b = ""
                within_relation = ""
            values.append({
                "device_id": child_text(raw, "DeviceId"),
                "register_id": child_text(raw, "RegisterId"),
                "address": child_text(raw, "MainAddress") or child_text(raw, "SubAddress") or "0",
                "value_type": "word" if condition_type == "Word" else "bit",
                "relation": relation,
                "comparator_a": comparator_a or "Equal",
                "expected_a": expected_a or "0",
                "within_relation": within_relation,
                "comparator_b": comparator_b,
                "expected_b": expected_b,
            })
        return values
    return []


def scoped_conditions(graphic, scope):
    """Only enabled conditions in the requested display/operation property."""
    if scope == "display":
        settings = child(graphic, "DisplaySettings")
        settings = child(settings, "Settings") if settings is not None else None
    else:
        settings = child(graphic, "ControlSettingsData")
        settings = child(settings, "EnableControlSettings") if settings is not None else None
    if settings is None:
        return []
    control = child(settings, "ConditionControl")
    if control is None or child_text(control, "EffectiveType") != "Condition":
        return []
    if any(child_text(node, key).lower() == "false"
           for node in (settings, control)
           for key in ("Enabled", "IsEnabled")):
        return []
    return condition_values(control)


def text_library_index(project_dir):
    path = os.path.join(project_dir, "Global", "TextLibConfigInfo.cfg")
    index = {}
    if not os.path.isfile(path):
        return index
    root = ET.parse(path).getroot()
    for item in root.iter():
        if local_name(item.tag) != "TextItemInfo":
            continue
        item_id = child_text(item, "Id")
        languages = collections.defaultdict(list)
        statuses = child(item, "TextStatusInfos")
        if statuses is not None:
            first_status = next((status for status in statuses
                                 if local_name(status.tag) == "TextStatusInfo"), None)
            if first_status is not None:
                for language in first_status.iter():
                    if local_name(language.tag) != "LanguageTextInfo":
                        continue
                    language_id = child_text(language, "LanguageSN")
                    text = child_text(language, "LanguageText")
                    if language_id and text:
                        languages[language_id].append(text)
        if item_id:
            index[item_id] = dict(languages)
    return index


def language_texts(graphic, text_library=None):
    values = collections.defaultdict(list)
    for item in own_elements(graphic):
        name = local_name(item.tag)
        if name == "TagStatusLanguage":
            language = child_text(item, "LanguageId")
            text = child_text(item, "Text")
        elif name == "StaticTextContentInfo":
            language = child_text(item, "LanguageSN")
            text = child_text(item, "LabelContent")
        else:
            continue
        if language and text and text not in values[language]:
            values[language].append(text)

    text_library = text_library or {}
    library_ids = [(item.text or "").strip() for item in own_elements(graphic)
                   if local_name(item.tag) in ("TextLibId", "TextLibraryId")]
    for library_id in library_ids:
        for language, texts in text_library.get(library_id, {}).items():
            for text in texts:
                if text and text not in values[language]:
                    values[language].append(text)
    return dict((key, items) for key, items in values.items())


def tag_states(graphic):
    """Preserve state IDs and each language independently, including duplicates."""
    tag = child(graphic, "Tag")
    statuses = child(tag, "Statuses") if tag is not None else None
    if statuses is None:
        return []
    result = []
    for status in statuses:
        if local_name(status.tag) != "TagStatus":
            continue
        languages = {}
        items = child(status, "Items")
        for item in items if items is not None else []:
            if local_name(item.tag) != "TagStatusLanguage":
                continue
            language = child_text(item, "LanguageId")
            if not language:
                continue
            rgb, alpha = parse_color(descendant_text(item, "FontColor"), 0xFFFFFF, 255)
            languages[language] = {"text": child_text(item, "Text"),
                                   "text_rgb": rgb, "text_alpha": alpha}
        result.append({"id": int(number(child_text(status, "Id"))),
                       "languages": languages})
    return result


def datetime_mode(graphic):
    if xsi_type(graphic) != "CalendarAndTimeInfo":
        return "none"
    return "time" if any(value.lower() == "true"
                         for value in descendant_texts(graphic, "ShowTime")) else "date"


def datetime_timezone(graphic):
    if xsi_type(graphic) != "CalendarAndTimeInfo":
        return ""
    return descendant_text(graphic, "TimeZoneId")


def alarm_view_info(graphic):
    if xsi_type(graphic) != "AlertAndEventInfo":
        return {"category": "none", "show_title": False, "sort": "", "visible_items": []}
    category = descendant_text(graphic, "AlarmCategory") or "Marquee"
    section_name = category + "EventItems"
    section = descendant(graphic, section_name)
    visible_items = []
    if section is not None:
        for item in section:
            if local_name(item.tag) != "AlertAndEventItem":
                continue
            item_type = descendant_text(item, "AlertAndEventType")
            if item_type and descendant_text(item, "IsVisible").lower() == "true":
                visible_items.append(item_type)
    show_title = descendant_text(graphic, category + "ShowTitle").lower() == "true"
    sort_name = "SortDirection" if category != "Statistics" else "StatisticsSortDirection"
    return {
        "category": category.lower(),
        "show_title": show_title,
        "sort": descendant_text(graphic, sort_name),
        "visible_items": visible_items,
    }


def numeric_input_info(graphic):
    if xsi_type(graphic) != "NumericCharInfo":
        return {
            "kind": "none", "max_length": 0, "device_id": "",
            "register_id": "", "address": "", "has_range": False,
            "min_value": "0", "max_value": "0",
        }
    operation = next(iter(descendant_texts(graphic, "OperationAttrib")), "")
    if operation == "NumericInput":
        kind = "numeric"
    elif operation == "CharInput":
        kind = "text"
    else:
        kind = "none"
    try:
        max_length = int(next(iter(descendant_texts(graphic, "CharCount")), "0"))
    except ValueError:
        max_length = 0
    device_id = ""
    register_id = ""
    address = ""
    for item in graphic.iter():
        candidate_device = child_text(item, "DeviceId")
        candidate_address = child_text(item, "MainAddress")
        if candidate_device and candidate_address:
            device_id = candidate_device
            register_id = child_text(item, "RegisterId")
            address = candidate_address
            break
    has_range = descendant_text(graphic, "UseLimit").lower() == "true"
    minimum = "0"
    maximum = "0"
    numeric_limit = descendant(graphic, "NumericLimit")
    if numeric_limit is not None:
        min_limit = child(numeric_limit, "MinLimit")
        max_limit = child(numeric_limit, "MaxLimit")
        if min_limit is not None:
            minimum = descendant_text(min_limit, "Constant") or "0"
        if max_limit is not None:
            maximum = descendant_text(max_limit, "Constant") or "0"
    return {
        "kind": kind,
        "max_length": max(0, min(max_length, 255)),
        "device_id": device_id,
        "register_id": register_id,
        "address": address,
        "has_range": has_range,
        "min_value": minimum,
        "max_value": maximum,
    }


def address_values(graphic):
    values = []
    for item in graphic.iter():
        abbreviation = child_text(item, "Abbreviation")
        device = child_text(item, "DeviceAndAbbreviation")
        value = abbreviation or device
        if value and value not in values:
            values.append(value)
    return values


EXECUTABLE_ACTION_TYPES = {
    "WindowOperSwitchAction",
    "BitSwitchAction",
    "WordSwitchAction",
    "DataTransferSwitchAction",
    "FunctionKeySwitchAction",
    "HMIWindowAction",
}

ACTION_FIELDS = (
    "Window", "WindowId", "WindowName", "FrameId", "PageId", "Function", "FuncType",
    "PulseWidth", "Constant", "KeyboardFuncType", "Key", "SwitchFKeySystemType",
    "ImportExportType", "ExecuteType", "SwitchPage", "SwitchPageType", "ActionType",
    "WordAddressConstant", "WordCount", "BitAddressConstant", "BitStage",
    "Abbreviation", "DeviceAndAbbreviation", "Description",
)


def action_address_nodes(action):
    values = []

    def visit(element, path):
        main_address = child_text(element, "MainAddress")
        register_id = child_text(element, "RegisterId")
        device_id = child_text(element, "DeviceId")
        abbreviation = child_text(element, "Abbreviation")
        if main_address or register_id or device_id or abbreviation:
            values.append({
                "role": "/".join(path),
                "device_id": device_id,
                "register_id": register_id,
                "main_address": main_address,
                "station": child_text(element, "StationNo") or child_text(element, "StationNO"),
                "sub_address": child_text(element, "SubAddress"),
                "abbreviation": abbreviation,
                "address_width": child_text(element, "AddressWidth"),
                "use_word_as_bit": child_text(element, "UseWordRegisterAsBit").lower() == "true",
            })
        for child_item in element:
            visit(child_item, path + [local_name(child_item.tag)])

    visit(action, [xsi_type(action)])
    return values


def action_values(element):
    values = []
    if element is None:
        return values
    for item in element.iter():
        action_type = xsi_type(item)
        if action_type not in EXECUTABLE_ACTION_TYPES:
            continue
        entry = {"type": action_type}
        for key in ACTION_FIELDS:
            field_values = descendant_texts(item, key)
            if field_values:
                entry[key] = field_values[0]
                if len(field_values) > 1:
                    entry[key + "Values"] = field_values
        addresses = action_address_nodes(item)
        if addresses:
            entry["address_nodes"] = addresses
        if action_type == "WordSwitchAction":
            usage = child(item, "Usage")
            loop = child(usage, "ManualCaculate") if usage is not None else None
            if loop is not None:
                entry["manual_calculate"] = {
                    "direction": child_text(loop, "LoopDirection"),
                    "lower": descendant_text(child(loop, "LowerLimit"), "Constant")
                             if child(loop, "LowerLimit") is not None else "",
                    "step": descendant_text(child(loop, "PluseWith"), "Constant")
                            if child(loop, "PluseWith") is not None else "",
                    "upper": descendant_text(child(loop, "UpperLimit"), "Constant")
                             if child(loop, "UpperLimit") is not None else "",
                }
        values.append(entry)
    return values


def control_notification_actions(graphic):
    """Extract enabled before/after operation-notification writes.

    FStudio keeps populated address templates even when their IsNotice flag is
    disabled. Only explicit true flags are executable semantics.
    """
    settings = child(graphic, "ControlSettingsProperty")
    if settings is None:
        return [], []
    before = []
    after = []
    for phase, destination in (("Before", before), ("After", after)):
        enabled = child_text(settings, "IsNoticeBitAddress" + phase).lower() == "true"
        address = child(settings, phase + "BitAddress")
        if not enabled or address is None:
            continue
        device_id = child_text(address, "DeviceId")
        main_address = child_text(address, "MainAddress")
        if not device_id or not main_address:
            continue
        destination.append({
            "type": "ControlNotifyBitAction",
            "notification_phase": phase.lower(),
            "FuncType": child_text(settings, "BitNotifyAction" + phase),
            "PulseWidth": child_text(settings, "PulseWidth" + phase),
            "address_nodes": [{
                "role": "ControlSettingsProperty/" + phase + "BitAddress",
                "device_id": device_id,
                "register_id": child_text(address, "RegisterId"),
                "main_address": main_address,
                "station": child_text(address, "StationNo") or
                           child_text(address, "StationNO"),
                "sub_address": child_text(address, "SubAddress"),
                "abbreviation": child_text(address, "Abbreviation"),
                "address_width": child_text(address, "AddressWidth") or "Bit",
                "use_word_as_bit": child_text(address, "UseWordRegisterAsBit").lower() == "true",
            }],
        })
    return before, after


def graphics_library_index(project_dir):
    library_dir = os.path.join(project_dir, "HMI", "Lib", "Graphics")
    thumbnail_dir = os.path.join(library_dir, "Thumbnails")
    index = {}
    if not os.path.isdir(library_dir):
        return index

    for filename in sorted(os.listdir(library_dir)):
        if not filename.lower().endswith(".fsvg"):
            continue
        path = os.path.join(library_dir, filename)
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError:
            continue
        graph_id = child_text(root, "Id")
        name = child_text(root, "Name") or os.path.splitext(filename)[0]
        candidates = []
        single = os.path.join(thumbnail_dir, name + ".png")
        state_dir = os.path.join(thumbnail_dir, name)
        if os.path.isdir(state_dir):
            candidates.extend(
                os.path.join(state_dir, item)
                for item in sorted(os.listdir(state_dir))
                if item.lower().endswith(".png")
            )
        elif os.path.isfile(single):
            candidates.append(single)
        if not graph_id:
            continue
        hashes = []
        resources = []
        for candidate in candidates:
            with open(candidate, "rb") as stream:
                data = stream.read()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                continue
            hashes.append(hashlib.sha256(data).hexdigest())
            resources.append(os.path.relpath(candidate, project_dir).replace(os.sep, "/"))
        index[graph_id] = {
            "name": name,
            "off_sha256": hashes[0] if hashes else "",
            "on_sha256": hashes[1] if len(hashes) > 1 else hashes[0] if hashes else "",
            "resources": resources,
        }
    return index


def graph_assets(graphic, library):
    graph_property = child(graphic, "GraphProperty")
    if graph_property is None:
        graph_property = child(graphic, "GraphicsesProperty")
    graph_id = child_text(graph_property, "Id") if graph_property is not None else ""
    asset = library.get(graph_id, {})
    return {
        "id": graph_id,
        "name": asset.get("name", ""),
        "off_sha256": asset.get("off_sha256", ""),
        "on_sha256": asset.get("on_sha256", ""),
        "resources": asset.get("resources", []),
    }


def thumbnail_index(project_dir):
    root = os.path.join(project_dir, "HMI", "Lib", "Graphics", "Thumbnails")
    index = collections.defaultdict(list)
    if not os.path.isdir(root):
        return index
    for base, _dirs, files in os.walk(root):
        for filename in files:
            if not filename.lower().endswith(".png"):
                continue
            path = os.path.join(base, filename)
            relative = os.path.relpath(path, project_dir).replace(os.sep, "/")
            index[os.path.splitext(filename)[0]].append(relative)
            index[os.path.basename(base)].append(relative)
    return index


def resource_candidates(graphic_name, thumbnails):
    if not graphic_name:
        return []
    values = []
    for path in thumbnails.get(graphic_name, []):
        if path not in values:
            values.append(path)
    return values


def parse_screen(path, project_dir, thumbnails, text_library, graphics_library):
    root = ET.parse(path).getroot()
    widgets = []
    type_counts = collections.Counter()
    graphics = child(root, "Graphicses")
    if graphics is not None:
        for graphic in graphics.iter():
            if local_name(graphic.tag) != "GraphicsBase":
                continue
            widget_type = xsi_type(graphic)
            type_counts[widget_type] += 1
            graphic_name = child_text(graphic, "GraphicsName")
            graph = graph_assets(graphic, graphics_library)
            notify_before, notify_after = control_notification_actions(graphic)
            widget_actions = notify_before + action_values(graphic) + notify_after
            widgets.append(
                {
                    "type": widget_type,
                    "name": graphic_name,
                    "id": child_text(graphic, "UniqueId"),
                    "component_id": child_text(graphic, "ComponentId"),
                    "z_index": int(number(child_text(graphic, "ZIndex"))),
                    "position": position_of(graphic),
                    "texts": language_texts(graphic, text_library),
                    "tag_states": tag_states(graphic),
                    "addresses": address_values(graphic),
                    "actions": widget_actions,
                    "min_enable_level": maximum_int(graphic, "MinEnableLevel"),
                    "controls_user_level": any(
                        value.lower() == "true"
                        for value in descendant_texts(graphic, "IsControlUserLevel")
                    ),
                    "auto_password_prompt": any(
                        value.lower() == "true"
                        for value in descendant_texts(graphic, "IsAutoPopupPasswordWindow")
                    ),
                    "min_press_time": maximum_int(graphic, "MinPressTime"),
                    "conditions": condition_values(graphic),
                    "display_conditions": scoped_conditions(graphic, "display"),
                    "operate_conditions": scoped_conditions(graphic, "operate"),
                    "input": numeric_input_info(graphic),
                    "datetime_mode": datetime_mode(graphic),
                    "datetime_timezone": datetime_timezone(graphic),
                    "alarm_view": alarm_view_info(graphic),
                    "image_sha256": image_sha256(graphic),
                    "style": widget_style(graphic),
                    "graph_asset": graph,
                    "resources": graph["resources"] or resource_candidates(graphic_name, thumbnails),
                }
            )

    relative = os.path.relpath(path, project_dir).replace(os.sep, "/")
    return {
        "name": child_text(root, "Name"),
        "uuid": child_text(root, "UniqueId"),
        "numeric_id": child_text(root, "Id"),
        "category": relative.split("/")[2] if relative.startswith("HMI/Frame/") else "",
        "source_file": relative,
        "width": int(number(child_text(root, "Width"), 1024)),
        "height": int(number(child_text(root, "Height"), 600)),
        "background": parse_color(descendant_text(child(root, "WindowBackground"),
                                                   "BackgroundColor")
                                  if child(root, "WindowBackground") is not None else "",
                                  0x06377D, 255)[0],
        "widget_count": len(widgets),
        "widget_types": dict(sorted(type_counts.items())),
        "actions": action_values(child(root, "Actions")),
        "widgets": sorted(widgets, key=lambda item: item["z_index"]),
    }


def write_markdown(path, screens):
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("# FStudio screen inventory\n\n")
        stream.write("| Name | Category | ID | Widgets | Main widget types |\n")
        stream.write("| --- | --- | ---: | ---: | --- |\n")
        for screen in screens:
            types = ", ".join(
                "{0}:{1}".format(name, count)
                for name, count in sorted(screen["widget_types"].items(), key=lambda x: (-x[1], x[0]))[:5]
            )
            stream.write(
                "| {0} | {1} | {2} | {3} | {4} |\n".format(
                    screen["name"].replace("|", "\\|"),
                    screen["category"],
                    screen["numeric_id"],
                    screen["widget_count"],
                    types,
                )
            )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project_dir")
    parser.add_argument("--output", default="outputs/fstudio-screen-model/screens.json")
    parser.add_argument("--markdown", default="outputs/fstudio-screen-model/screens.md")
    args = parser.parse_args()

    project_dir = os.path.abspath(args.project_dir)
    thumbnails = thumbnail_index(project_dir)
    text_library = text_library_index(project_dir)
    graphics_library = graphics_library_index(project_dir)
    screens = []
    frame_root = os.path.join(project_dir, "HMI", "Frame")
    for base, _dirs, files in os.walk(frame_root):
        for filename in sorted(files):
            if filename.lower().endswith(".wcfg"):
                screens.append(parse_screen(os.path.join(base, filename), project_dir,
                                            thumbnails, text_library, graphics_library))
    screens.sort(key=lambda item: (item["category"], item["name"], item["numeric_id"]))

    for path in (args.output, args.markdown):
        parent = os.path.dirname(os.path.abspath(path))
        if not os.path.isdir(parent):
            os.makedirs(parent)
    with open(args.output, "w", encoding="utf-8") as stream:
        json.dump({"project": os.path.basename(project_dir), "screen_count": len(screens), "screens": screens},
                  stream, ensure_ascii=False, indent=2)
    write_markdown(args.markdown, screens)
    print("Extracted {0} screens".format(len(screens)))
    print("Wrote {0}".format(args.output))
    print("Wrote {0}".format(args.markdown))


if __name__ == "__main__":
    main()
