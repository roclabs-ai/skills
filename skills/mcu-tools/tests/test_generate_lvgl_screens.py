#!/usr/bin/env python3
"""Regression tests for FStudio screen/alarm generation parity."""

from __future__ import print_function

import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET


from project_test_paths import ROOT, profile_path

import generate_fstudio_assets as asset_generator
import generate_lvgl_screens as generator
import wash_catalog_build as catalog_builder
import extract_fstudio_screens as extractor


MODEL = os.path.join(ROOT, "outputs", "fstudio-screen-model", "screens.json")
PROJECT = profile_path("project")
BINDINGS = os.path.join(
    ROOT, "outputs", "modbus-points-20251212", "2代主控-20251212-Modbus点位明细.json"
)


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def test_state_and_condition_extraction():
    graphic = ET.fromstring("""<GraphicsBase><Tag><Statuses>
      <TagStatus><Id>1</Id><Items><TagStatusLanguage><LanguageId>1</LanguageId>
      <Text>Same</Text><FontStyle><Font><FontColor>#7F123456</FontColor></Font></FontStyle>
      </TagStatusLanguage></Items></TagStatus>
      <TagStatus><Items><TagStatusLanguage><LanguageId>1</LanguageId>
      <Text>Same</Text><FontStyle><Font><FontColor>#FF654321</FontColor></Font></FontStyle>
      </TagStatusLanguage><TagStatusLanguage><LanguageId>2</LanguageId><Text />
      </TagStatusLanguage></Items></TagStatus></Statuses></Tag>
      <Graphicses><GraphicsBase><Tag><Statuses><TagStatus><Items><TagStatusLanguage>
      <LanguageId>1</LanguageId><Text>Child only</Text></TagStatusLanguage></Items>
      </TagStatus></Statuses></Tag></GraphicsBase></Graphicses></GraphicsBase>""")
    states = extractor.tag_states(graphic)
    require([state["id"] for state in states] == [1, 0] and
            states[0]["languages"]["1"]["text"] == "Same" and
            states[1]["languages"]["1"]["text"] == "Same" and
            states[0]["languages"]["1"]["text_rgb"] == 0x123456 and
            states[0]["languages"]["1"]["text_alpha"] == 127 and
            states[1]["languages"]["2"]["text"] == "",
            "state IDs, repeated/empty text and per-language alpha must not be flattened")
    require(extractor.language_texts(graphic) == {"1": ["Same"]},
            "a group must not inherit a child's text")

    def condition_xml(address, expected):
        return ("<ConditionControl><EffectiveType>Condition</EffectiveType>"
                "<EffectiveCondition><IsLogicControl>true</IsLogicControl>"
                "<LogicControlCondition><LogicConditionItems><LogicConditionItem>"
                "<LogicCondition>Word</LogicCondition><WordLogic><Address><Raw>"
                "<DeviceId>" + generator.LOCAL_DEVICE_ID + "</DeviceId>"
                "<RegisterId>65789</RegisterId><MainAddress>" + str(address) + "</MainAddress>"
                "</Raw></Address><WordCondition><VariableA><Constant>" + str(expected) +
                "</Constant></VariableA></WordCondition></WordLogic></LogicConditionItem>"
                "</LogicConditionItems></LogicControlCondition></EffectiveCondition></ConditionControl>")

    conditions = ET.fromstring("<GraphicsBase><DisplaySettings><Settings>" +
                              condition_xml(100, 3) + "</Settings></DisplaySettings>"
                              "<ControlSettingsData><EnableControlSettings>" +
                              condition_xml(101, 4) + "</EnableControlSettings></ControlSettingsData>"
                              "<Graphicses><GraphicsBase><DisplaySettings><Settings>" +
                              condition_xml(102, 5) + "</Settings></DisplaySettings>"
                              "</GraphicsBase></Graphicses></GraphicsBase>")
    require([item["address"] for item in extractor.scoped_conditions(conditions, "display")] == ["100"] and
            [item["address"] for item in extractor.scoped_conditions(conditions, "operate")] == ["101"],
            "display and operation conditions must be independent of each other and grouped children")
    display_control = conditions.find("DisplaySettings/Settings/ConditionControl")
    display_control.find("EffectiveType").text = "Always"
    require(extractor.scoped_conditions(conditions, "display") == [],
            "inactive populated condition templates must not be executed")
    display_control.find("EffectiveType").text = "Condition"
    ET.SubElement(display_control, "Enabled").text = "false"
    require(extractor.scoped_conditions(conditions, "display") == [],
            "explicitly disabled condition controls must not be executed")

    generated = {"read_point": "MB_COIL_1", "label_zh": "Same",
                 "label_en": "fallback", "label_es": ""}
    state_widget = {"tag_states": states}
    converted = generator.label_states_for(state_widget, generated, "Fixture")
    require([state["state_id"] for state in converted] == [0, 1] and
            converted[0]["text_en"] == "" and converted[1]["alpha_zh"] == 127,
            "dynamic generation must use IDs and preserve blank state text / alpha")
    generated["read_point"] = "MB_HR_202"
    require(generator.label_states_for(state_widget, generated, "Fixture") == [],
            "word feedback must not be interpreted as a two-state bit label")


def main():
    test_state_and_condition_extraction()
    with open(MODEL, "r", encoding="utf-8") as stream:
        model = json.load(stream)

    screens = model["screens"]
    require(len(screens) == 44, "expected the 44 product screens")
    require(sum(len(screen["widgets"]) for screen in screens) == 803,
            "source widget inventory changed; review the migration model")

    known = dict(
        (screen["uuid"],
         (screen["name"],
          generator.ENGLISH_TITLES.get(screen["name"], screen["name"]),
          generator.SPANISH_TITLES.get(screen["name"], screen["name"])))
        for screen in screens
    )
    home = next(screen for screen in screens
                if screen["uuid"] == "c5c9a9e2-f453-4568-b611-242d6f281ba4")
    home_widgets = generator.selected_widgets(home, known, generator.load_binding_index(BINDINGS))
    home_buttons = {item["component_id"]: item for item in home_widgets
                    if item["source_type"] == "SwitchInfo"}
    for component, english, spanish in (
            ("9", "Top brush\nup", "Subir cepillo\nsuperior"),
            ("10", "Top brush\ndown", "Bajar cepillo\nsuperior"),
            ("13", "Side brush\nopen", "Abrir cepillo\nlateral"),
            ("14", "Small brush\nopen", "Abrir cepillo\npequeño"),
            ("15", "Maintenance", "Mantenimiento"),
            ("16", "Mirror\nbypass", "Evitar espejo\nretrovisor"),
            ("23", "Hold to lock", "Mantener para bloquear"),
            ("31", "Model", "Modelo"), ("32", "Counts", "Contador")):
        item = home_buttons[component]
        require((item["label_en"], item["label_es"]) == (english, spanish),
                "home button text must remain understandable and fit the screen")
    require([state["text_es"] for state in home_buttons["16"]["label_states"]] ==
            ["Evitar espejo\nretrovisor", "Evitar espejo\nretrovisor"],
            "mirror feedback must retain the readable Spanish label")
    pulse = next(item for item in home_widgets
                 if item["source_type"] == "StaticTextInfo" and item["component_id"] == "1")
    require(pulse["label_en"] == "Travel pulse" and (pulse["x"], pulse["width"]) == (13, 135),
            "the home pulse label must fit above its value")
    bindings = generator.load_binding_index(BINDINGS)
    for name, component, expected in (
            ("车型选择", "6", "Skip rear"), ("车型选择", "7", "Skip front"),
            ("水路选择", "8", "Foam ON"), ("水路选择", "10", "Water wax ON"),
            ("风机选择340", "8", "Left top blower ON"),
            ("风机选择340", "9", "Left side blower ON")):
        page = next(screen for screen in screens if screen["name"] == name)
        item = next(item for item in generator.selected_widgets(page, known, bindings)
                    if item["component_id"] == component and
                    item["source_type"] == ("StaticTextInfo" if name == "车型选择" else "SwitchInfo"))
        require(item["label_en"] == expected, "operation label must match its Chinese meaning")
    for name, component, expected in (
            ("取消选项", "10", ("Wheel brush ON", "Wheel brush OFF")),
            ("取消选项", "8", ("Mirror bypass ON", "Mirror bypass OFF")),
            ("水路选择", "9", ("RO water ON", "RO water OFF")),
            ("刷组选择340", "8", ("Side brush open", "Side brush closed")),
            ("刷组选择360", "8", ("Side brush open", "Side brush closed")),
            ("刷组选择370", "8", ("Side brush open", "Side brush closed"))):
        page = next(screen for screen in screens if screen["name"] == name)
        item = next(item for item in generator.selected_widgets(page, known, bindings)
                    if item["source_type"] == "SwitchInfo" and item["component_id"] == component)
        require(tuple(state["text_en"] for state in item["label_states"]) == expected,
                "operation feedback must distinguish the two states in English")
    statistics = next(screen for screen in screens
                      if screen["uuid"] == "8a914e90-1fa5-4637-a037-dc2ae066c390")
    statistics_text = {item["label_zh"]: item for item in generator.selected_widgets(statistics, known)
                       if item["source_type"] == "StaticTextInfo"}
    day_labels = ("1st 2nd 3rd 4th 5th 6th 7th 8th 9th 10th 11th 12th 13th 14th 15th "
                  "16th 17th 18th 19th 20th 21st 22nd 23rd 24th 25th 26th 27th "
                  "28th 29th 30th 31st").split()
    for day, english in enumerate(day_labels, 1):
        item = statistics_text["%d日" % day]
        require(item["label_en"] == english and item["label_es"] == "Día %d" % day,
                "statistics day labels must be visible in English and Spanish")
    for chinese, english in (("今日台数:", "Today:"), ("本月台数:", "This month:"),
                             ("今年台数:", "This year:"), ("累计总台数:", "Total:")):
        require(statistics_text[chinese]["label_en"] == english,
                "statistics summary labels must fit next to their values")
    widgets = []
    for screen in screens:
        widgets.extend(generator.selected_widgets(screen, known))
    require(len(widgets) == 803,
            "every source widget must have a generated structural descriptor")
    require(sum(1 for widget in widgets if widget["target_uuid"]) == 47,
            "recognized navigate/popup target count changed")
    require(sum(widget["action"] != "UI_ACTION_NONE" for widget in widgets) == 95,
            "source window actions must be represented")
    require(sum(widget["action"] == "UI_ACTION_CLOSE" for widget in widgets) == 34,
            "popup-close actions must retain close semantics")
    require(sum(widget["action"] == "UI_ACTION_CONTROL_BAR" for widget in widgets) == 14,
            "popup control bars must retain non-navigation semantics")
    side_popup = next(screen for screen in screens if screen["name"] == "侧刷设置")
    require(round(side_popup["width"]) == 924 and round(side_popup["height"]) == 479,
            "source popup dimensions must be retained for centered overlays")
    widget_actions = [action for widget in widgets for action in widget["control_actions"]]
    screen_actions = [generator.control_action_for(action, known)
                      for screen in screens for action in screen.get("actions", [])]
    require(len(widget_actions) == 349 and len(screen_actions) == 8,
            "all 357 executable source actions must be represented")
    require(sum(action["kind"] == "UI_CONTROL_ACTION_MODBUS_BIT"
                for action in widget_actions) == 96,
            "92 explicit plus 4 enabled external notification writes must be typed")
    source_notifications = [action for screen in screens for widget in screen["widgets"]
                            for action in widget["actions"]
                            if action["type"] == "ControlNotifyBitAction"]
    require(len(source_notifications) == 6 and
            sum(action["notification_phase"] == "before"
                for action in source_notifications) == 4 and
            sum(action["notification_phase"] == "after"
                for action in source_notifications) == 2,
            "enabled before/after control-notification semantics were not retained")
    external_notifications = [action for action in widget_actions
                              if action["point"] == "MB_COIL_10"]
    require(len(external_notifications) == 4 and
            sum(action["operation"] == "UI_ACTION_OP_ON"
                for action in external_notifications) == 2 and
            sum(action["operation"] == "UI_ACTION_OP_OFF"
                for action in external_notifications) == 2,
            "0X10 enter/leave notification operations were not preserved")
    reset_actions = [action for action in widget_actions
                     if action["operation"] == "UI_ACTION_OP_RESET"]
    require(len(reset_actions) == 6 and
            all(action["pulse_ms"] == 0 for action in reset_actions),
            "FStudio Reset must use press/release events, not PulseWidth timing")
    on_pulse_actions = [action for action in widget_actions
                        if action["operation"] == "UI_ACTION_OP_ON_PULSE"]
    require(len(on_pulse_actions) == 0,
            "product screens have no FStudio ON-pulse actions after file and FLink pages were excluded")
    home_on_points = set(
        action["point"] for action in widget_actions
        if action["point"] in ("MB_COIL_7", "MB_COIL_8", "MB_COIL_9") and
        action["operation"] == "UI_ACTION_OP_ON"
    )
    require(home_on_points == set(("MB_COIL_7", "MB_COIL_8", "MB_COIL_9")),
            "home Start/Pause/Reset must preserve the source default-ON operation")
    require(all(action["pulse_ms"] == 0 for action in widget_actions
                if action["operation"] in
                ("UI_ACTION_OP_ON", "UI_ACTION_OP_OFF", "UI_ACTION_OP_TOGGLE")),
            "non-pulse actions must not retain a misleading runtime pulse duration")
    require(all(action["kind"] != "UI_CONTROL_ACTION_NONE"
                for action in widget_actions + screen_actions),
            "an executable FStudio action was reduced to NONE")
    generated_conditions = [condition for widget in widgets
                            for condition in widget["conditions"]]
    require(len(generated_conditions) == 135 and
            sum(bool(widget["conditions"]) for widget in widgets) == 128,
            "all source enable conditions must be represented")
    require(sum(widget["input_kind"] == "UI_INPUT_NUMERIC" for widget in widgets) == 28 and
            sum(widget["input_kind"] == "UI_INPUT_TEXT" for widget in widgets) == 14 and
            sum(widget["input_kind"] == "UI_INPUT_LOCK_PASSWORD" for widget in widgets) == 1,
            "source NumericInput/CharInput keyboard intent was not preserved")
    require(sum(widget["datetime_mode"] == "UI_DATETIME_DATE" for widget in widgets) == 1 and
            sum(widget["datetime_mode"] == "UI_DATETIME_TIME" for widget in widgets) == 12,
            "source date/time display mode was not preserved")
    source_datetime_widgets = [widget for screen in screens for widget in screen["widgets"]
                               if widget["type"] == "CalendarAndTimeInfo"]
    require(len(source_datetime_widgets) == 13 and
            all(widget["datetime_timezone"] == "China Standard Time"
                for widget in source_datetime_widgets),
            "source CalendarAndTimeInfo timezone changed from UTC+8")
    long_press_widgets = [widget for widget in widgets if widget["min_press_ms"] > 0]
    require(len(long_press_widgets) == 1 and long_press_widgets[0]["min_press_ms"] == 1000 and
            long_press_widgets[0]["component_id"] == "23",
            "source 1-second lock-screen long press was not preserved")
    factory_screen = next(screen for screen in screens if screen["name"] == "出厂设置")
    factory_widgets = generator.selected_widgets(factory_screen, known)
    factory_by_key = dict(
        ((widget["source_type"], str(widget["component_id"])), widget)
        for widget in factory_widgets
    )
    factory_input = factory_by_key[("NumericCharInfo", "3")]
    require(factory_input["input_register_id"] == 65789 and
            factory_input["input_address"] == 100 and
            factory_input["input_has_range"] == 1 and
            factory_input["input_min"] == 1 and factory_input["input_max"] == 10,
            "factory machine-category input must retain RW100 and its 1..10 range")
    require(
        (factory_by_key[("StaticTextInfo", "3")]["x"],
         factory_by_key[("StaticTextInfo", "3")]["y"],
         factory_by_key[("StaticTextInfo", "3")]["width"]) == (530, 210, 250) and
        factory_by_key[("RectangleInfo", "1")]["width"] == 1 and
        factory_by_key[("RectangleInfo", "2")]["width"] == 1,
        "factory model mapping must remain visible instead of being covered")
    alarm_views = [widget for widget in widgets
                   if widget["alarm_view_mode"] != "UI_ALARM_VIEW_NONE"]
    history_views = [widget for widget in alarm_views
                     if widget["alarm_view_mode"] == "UI_ALARM_VIEW_HISTORY"]
    marquee_views = [widget for widget in alarm_views
                     if widget["alarm_view_mode"] == "UI_ALARM_VIEW_MARQUEE"]
    source_alarm_views = [widget for screen in screens for widget in screen["widgets"]
                          if widget["type"] == "AlertAndEventInfo"]
    require(len(history_views) == 1 and history_views[0]["alarm_show_title"] == 1 and
            history_views[0]["alarm_columns"] == 103 and
            history_views[0]["alarm_sort_descending"] == 1,
            "source history title/visible-column/sort metadata was not preserved")
    require(sum(widget["alarm_view"]["category"] == "history"
                for widget in source_alarm_views) == 1 and
            not any(widget["alarm_view"]["category"] == "latest"
                    for widget in source_alarm_views),
            "serialized LatestEventItems must not invent a History/Latest mode switch")
    require(len(marquee_views) == 16 and
            all(widget["alarm_show_title"] == 0 and widget["alarm_columns"] == 6
                for widget in marquee_views),
            "source compact marquee time/content metadata was not preserved")
    require(any(widget["label_es"] and widget["label_es"] != widget["label_en"]
                for widget in widgets), "Spanish widget text was not preserved")
    image_widgets = [widget for widget in widgets
                     if widget["source_asset"] != "UI_FSTUDIO_ASSET_NONE"]
    require(len(image_widgets) == 43, "embedded-image widgets must be mapped")
    assets, image_instances = asset_generator.collect_assets(PROJECT)
    require(len(assets) == 171 and image_instances == 425,
            "embedded/thumbnail FStudio image inventory changed")
    require(sum(widget["graph_asset_off"] != "UI_FSTUDIO_ASSET_NONE"
                for widget in widgets) == 465,
            "referenced graph-library widgets must be mapped")

    bindings = generator.load_binding_index(BINDINGS)
    require(len(bindings) == 174, "expected 174 effective externally bound source widgets")
    bound_widgets = []
    for screen in screens:
        bound_widgets.extend(generator.selected_widgets(screen, known, bindings))
    require(sum(widget["read_point"] != "UI_POINT_NONE" for widget in bound_widgets) == 167,
            "all 167 read-bound widgets must be generated")
    require(sum(widget["write_point"] != "UI_POINT_NONE" for widget in bound_widgets) == 124,
            "all 124 effective write-bound widgets must be generated")
    require(sum(widget["write_point"] != "UI_POINT_NONE" and
                widget["input_kind"] == "UI_INPUT_NUMERIC"
                for widget in bound_widgets) == 26 and
            sum(widget["write_point"] != "UI_POINT_NONE" and
                widget["input_kind"] == "UI_INPUT_TEXT"
                for widget in bound_widgets) == 2,
            "active-profile input widgets lost numeric/text keyboard type")

    maintenance_screen = next(screen for screen in screens
                              if screen["name"] == "养护设定")
    maintenance_widgets = generator.selected_widgets(
        maintenance_screen, known, bindings)
    maintenance_by_component = dict(
        (str(widget["component_id"]), widget)
        for widget in maintenance_widgets
        if widget["source_type"] == "SwitchInfo"
    )
    brush_340_route = maintenance_by_component["7"]
    blower_340_route = maintenance_by_component["8"]
    require(
        brush_340_route["target_uuid"] ==
        "0106a886-646d-4638-ba91-074ddb200c88" and
        [(condition["register_id"], condition["address"],
          condition["expected_a"], condition["relation"])
         for condition in brush_340_route["conditions"]] ==
        [(65789, 100, 3, "UI_CONDITION_AND"),
         (65789, 100, 4, "UI_CONDITION_OR")],
        "Maintenance component 7 must route RW100=3/4 to the source 340 brush page")
    require(
        blower_340_route["target_uuid"] ==
        "1b3690cf-dd5f-446b-ae32-c409b71a59d6" and
        [(condition["register_id"], condition["address"],
          condition["expected_a"], condition["relation"])
         for condition in blower_340_route["conditions"]] ==
        [(65789, 100, 3, "UI_CONDITION_AND")],
        "Maintenance component 8 must route only RW100=3 to the source 340 blower page")

    brush_340_screen = next(screen for screen in screens
                            if screen["name"] == "刷组选择340")
    require(
        brush_340_screen["uuid"] ==
        "0106a886-646d-4638-ba91-074ddb200c88" and
        brush_340_screen["source_file"] ==
        "HMI/Frame/Basic/0106a886-646d-4638-ba91-074ddb200c88.wcfg",
        "340 brush controls must stay tied to the active 2025-12-12 source page")
    brush_340_widgets = generator.selected_widgets(
        brush_340_screen, known, bindings)
    brush_340_controls = dict(
        (str(widget["component_id"]), widget)
        for widget in brush_340_widgets
        if widget["write_point"] != "UI_POINT_NONE"
    )
    expected_brush_340 = {
        "1": ("顶刷旋转", "MB_COIL_51", "MB_COIL_251", "UI_ACTION_OP_ON"),
        "3": ("顶刷升", "MB_COIL_53", "MB_COIL_253", "UI_ACTION_OP_ON"),
        "4": ("顶刷降", "MB_COIL_54", "MB_COIL_254", "UI_ACTION_OP_ON"),
        "5": ("侧刷正传", "MB_COIL_55", "MB_COIL_255", "UI_ACTION_OP_ON"),
        "6": ("侧刷反传", "MB_COIL_56", "MB_COIL_256", "UI_ACTION_OP_ON"),
        "8": ("侧刷开", "MB_COIL_57", "MB_COIL_257", "UI_ACTION_OP_ON"),
        "16": ("小刷转开", "MB_COIL_64", "MB_COIL_264", "UI_ACTION_OP_ON"),
        "2": ("前进", "MB_COIL_65", "MB_COIL_265", "UI_ACTION_OP_RESET"),
    }
    require(set(brush_340_controls) == set(expected_brush_340),
            "340 brush page must contain exactly its eight source write controls")
    for component_id, expected in expected_brush_340.items():
        widget = brush_340_controls[component_id]
        action = widget["control_actions"][0]
        require(
            (widget["label_zh"], widget["write_point"], widget["read_point"],
             action["operation"]) == expected and
            action["point"] == widget["write_point"] and
            action["pulse_ms"] == 0,
            "340 brush component %s command/feedback/action drifted" % component_id)

    blower_340_screen = next(screen for screen in screens
                             if screen["name"] == "风机选择340")
    require(
        blower_340_screen["uuid"] ==
        "1b3690cf-dd5f-446b-ae32-c409b71a59d6" and
        blower_340_screen["source_file"] ==
        "HMI/Frame/Basic/1b3690cf-dd5f-446b-ae32-c409b71a59d6.wcfg",
        "340 blower controls must stay tied to the active 2025-12-12 source page")
    blower_340_widgets = generator.selected_widgets(
        blower_340_screen, known, bindings)
    blower_340_controls = dict(
        (str(widget["component_id"]), widget)
        for widget in blower_340_widgets
        if widget["write_point"] != "UI_POINT_NONE"
    )
    expected_blower_340 = {
        "8": ("左顶风启动", "MB_COIL_93", "MB_COIL_293"),
        "9": ("左侧风启动", "MB_COIL_94", "MB_COIL_294"),
        "10": ("右顶风启动", "MB_COIL_95", "MB_COIL_295"),
        "11": ("右侧风启动", "MB_COIL_96", "MB_COIL_296"),
    }
    require(set(blower_340_controls) == set(expected_blower_340),
            "340 blower page must contain exactly its four source write controls")
    for component_id, expected in expected_blower_340.items():
        widget = blower_340_controls[component_id]
        action = widget["control_actions"][0]
        require(
            (widget["label_zh"], widget["write_point"], widget["read_point"]) ==
            expected and action["point"] == widget["write_point"] and
            action["operation"] == "UI_ACTION_OP_ON" and
            action["pulse_ms"] == 0,
            "340 blower component %s command/feedback/action drifted" % component_id)
    require(
        all(widget["write_point"] not in ("MB_COIL_91", "MB_COIL_92")
            for widget in blower_340_widgets),
        "340 blower page must not inherit 360/370 headwind lift controls")

    protected = [widget for widget in bound_widgets if widget["required_level"] > 0]
    require(len(protected) == 6, "product access-level controls must be retained")
    main_settings = next(
        widget for screen in screens if screen["name"] == "主界面"
        for widget in generator.selected_widgets(screen, known, bindings)
        if widget["component_id"] == "22"
    )
    require(main_settings["required_level"] == 2 and
            main_settings["controls_user_level"] == 1 and
            main_settings["auto_password_prompt"] == 1,
            "Data Setting source access policy was not preserved")
    main_fan_down = next(
        widget for screen in screens if screen["name"] == "主界面"
        for widget in generator.selected_widgets(screen, known, bindings)
        if widget["component_id"] == "18"
    )
    require(len(main_fan_down["conditions"]) == 2 and
            main_fan_down["conditions"][0]["expected_a"] == 1 and
            main_fan_down["conditions"][1]["expected_a"] == 2 and
            main_fan_down["conditions"][1]["relation"] == "UI_CONDITION_OR",
            "main-page local enable condition OR semantics were lost")
    main_screen = next(screen for screen in screens if screen["name"] == "主界面")
    main_widgets = generator.selected_widgets(main_screen, known, bindings)
    feature_categories = [
        ("主界面", "a8ddd871-2221-4ede-b839-4eab251ae0df", [1, 2]),
        ("主界面", "1ccaf485-03b9-43cb-aed7-f80138cd17d4", [1]),
        ("主界面", "0698d78b-9a3d-40be-82a2-fa71c414449c", [1, 2]),
        ("养护设定", "b23da698-53ed-4afa-bce5-f3019a539940", [3, 4]),
        ("养护设定", "363d3da7-f7a5-4fd8-b195-38b008dc6801", [3]),
        ("养护设定", "d8dc8780-be67-468e-9d98-7251da5e7e98", [1]),
        ("养护设定", "78950bd2-498f-468a-a528-6bd786d2ef0a", [1, 2]),
        ("养护设定", "1123b573-9a0c-47c3-90c0-38ebf573a861", [2]),
        ("参数设定", "c0ebdecf-297b-4191-8aeb-b007a4bd43e3", [3, 4, 1]),
        ("取消选项", "d52b3e0b-ea54-42e0-810c-cd207ed123ba", [1]),
        ("水路选择", "d1ffe53a-8555-4ae7-a047-30591251153c", [1]),
    ]
    for screen_name, uuid, categories in feature_categories:
        screen = next(item for item in screens if item["name"] == screen_name)
        widgets = generator.selected_widgets(screen, known, bindings)
        widget = next(item for item in widgets if item["source_uuid"] == uuid)
        operation = catalog_builder.widget_operations(screen, widget, None)[0]
        require([item["expected_a"] for item in operation["conditions"]] == categories and
                operation["conditions"] == widget["display_conditions"],
                "machine feature guard must reach the business catalog: " + uuid)
    display_only = dict(next(item for item in main_widgets
                             if item["source_uuid"] == "1ccaf485-03b9-43cb-aed7-f80138cd17d4"))
    display_only["source_uuid"] = "unrelated-visual-control"
    require(catalog_builder.business_conditions(main_screen["uuid"], display_only) == [],
            "ordinary display conditions must stay out of the operation policy")
    parameter_screen = next(screen for screen in screens
                            if screen["name"] == "参数设定")
    parameter_widgets = generator.selected_widgets(parameter_screen, known, bindings)
    password_widget = next(widget for widget in parameter_widgets
                           if widget["input_kind"] == "UI_INPUT_LOCK_PASSWORD")
    password_ops = dict((op["interaction"], op) for op in
                        catalog_builder.widget_operations(parameter_screen, password_widget, None))
    require(password_ops["click"]["supported"] == 1 and
            password_ops["input"]["supported"] == 0,
            "password click must open the UI while generic integer input stays unsupported")
    parameter_by_key = dict(
        ((widget["source_type"], str(widget["component_id"])), widget)
        for widget in parameter_widgets
    )
    language_widget = parameter_by_key[("SwitchInfo", "6")]
    require(len(language_widget["control_actions"]) == 1 and
            language_widget["control_actions"][0]["operation"] == "UI_ACTION_OP_LANGUAGE_NEXT" and
            language_widget["control_actions"][0]["kind"] == "UI_CONTROL_ACTION_LOCAL_WORD" and
            language_widget["control_actions"][0]["register_id"] == 65792 and
            language_widget["control_actions"][0]["address"] == 10050,
            "the original SRW10050 forward 0..2 loop must generate a language operation")
    parameter_xml = ET.parse(os.path.join(PROJECT, parameter_screen["source_file"])).getroot()
    original_language = next(item for item in parameter_xml.iter()
                             if extractor.local_name(item.tag) == "GraphicsBase" and
                             extractor.xsi_type(item) == "SwitchInfo" and
                             extractor.child_text(item, "ComponentId") == "6")
    original_action = extractor.action_values(original_language)[0]
    require(original_action.get("manual_calculate") == {
                "direction": "ForwardLoop", "lower": "0", "step": "1", "upper": "2"},
            "original Usage/ManualCaculate loop bounds must survive extraction")
    wrong_address = json.loads(json.dumps(original_action))
    wrong_address["address_nodes"][0]["main_address"] = "10051"
    wrong_loop = json.loads(json.dumps(original_action))
    wrong_loop["manual_calculate"]["upper"] = "3"
    require(generator.control_action_for(wrong_address, known)["operation"] == "UI_ACTION_OP_NONE" and
            generator.control_action_for(wrong_loop, known)["operation"] == "UI_ACTION_OP_NONE",
            "unrelated local word loops must not become language controls")

    default_screen = next(screen for screen in screens if screen["name"] == "默认模式")
    default_widgets = dict((widget["component_id"], widget)
                           for widget in generator.selected_widgets(default_screen, known, bindings)
                           if widget["source_type"] == "SwitchInfo")
    require(default_widgets["2"]["read_point"] == "MB_HR_202" and
            default_widgets["2"]["label_states"] == [] and
            [state["text_zh"] for state in default_widgets["3"]["label_states"]] ==
            ["不启动", "立即启动"],
            "default mode word selection must remain unchanged while its bit option stays dynamic")
    other_screen = next(screen for screen in screens if screen["name"] == "其他设置")
    other_gate = next(widget for widget in generator.selected_widgets(other_screen, known, bindings)
                      if widget["source_type"] == "SwitchInfo" and widget["component_id"] == "7")
    gate_states = other_gate["label_states"]
    require([(state["text_zh"], state["text_en"], state["text_es"])
             for state in gate_states] == [
                 ("无道闸", "No barrier", "Sin barrera"),
                 ("有道闸", "NO\r\nBarrier Gate", "Con barrera")],
            "gate labels must retain existing translations and fix only the wrong-language Spanish state")
    wheel_screen = next(screen for screen in screens if screen["name"] == "水路选择")
    wheel = next(widget for widget in generator.selected_widgets(wheel_screen, known, bindings)
                 if widget["source_type"] == "SwitchInfo" and widget["component_id"] == "2")
    require(wheel["display_conditions"][0]["address"] == 100 and
            wheel["display_conditions"][0]["expected_a"] == 1 and
            wheel["operate_conditions"] == [] and wheel["label_states"] == [],
            "water wheel condition must control visibility and unchanged bit labels need no state table")
    require(
        (parameter_by_key[("SwitchInfo", "10")]["x"],
         parameter_by_key[("SwitchInfo", "10")]["y"],
         parameter_by_key[("SwitchInfo", "10")]["width"],
         parameter_by_key[("SwitchInfo", "10")]["height"]) == (32, 92, 198, 116) and
        (parameter_by_key[("SwitchInfo", "4")]["x"],
         parameter_by_key[("SwitchInfo", "4")]["y"],
         parameter_by_key[("SwitchInfo", "4")]["width"],
         parameter_by_key[("SwitchInfo", "4")]["height"]) == (488, 376, 198, 116),
        "parameter main controls must retain the normalized 3x3 grid")
    require(
        (parameter_by_key[("SwitchInfo", "13")]["x"],
         parameter_by_key[("SwitchInfo", "13")]["y"],
         parameter_by_key[("SwitchInfo", "13")]["width"],
         parameter_by_key[("SwitchInfo", "13")]["height"]) == (744, 104, 226, 72) and
        (parameter_by_key[("SwitchInfo", "1")]["x"],
         parameter_by_key[("SwitchInfo", "1")]["y"],
         parameter_by_key[("SwitchInfo", "1")]["width"],
         parameter_by_key[("SwitchInfo", "1")]["height"]) == (794, 512, 190, 68),
        "parameter system and footer controls must retain the normalized layout")
    require(
        parameter_by_key[("StaticTextInfo", "5")]["label_en"] ==
        "Screen lock password" and
        parameter_by_key[("StaticTextInfo", "5")]["height"] == 48,
        "parameter lock-password label must fit every supported language")
    drainage_screen = next(screen for screen in screens
                           if screen["name"] == "排水设置")
    drainage_widgets = generator.selected_widgets(drainage_screen, known, bindings)
    drainage_by_key = dict(
        ((widget["source_type"], str(widget["component_id"])), widget)
        for widget in drainage_widgets
    )
    require(
        (drainage_by_key[("NumericCharInfo", "2")]["x"],
         drainage_by_key[("NumericCharInfo", "2")]["y"]) == (235, 120) and
        (drainage_by_key[("NumericCharInfo", "3")]["x"],
         drainage_by_key[("NumericCharInfo", "3")]["y"]) == (520, 120) and
        (drainage_by_key[("NumericCharInfo", "4")]["x"],
         drainage_by_key[("NumericCharInfo", "4")]["y"]) == (235, 256) and
        (drainage_by_key[("NumericCharInfo", "1")]["x"],
         drainage_by_key[("NumericCharInfo", "1")]["y"]) == (520, 256),
        "drainage values must retain the normalized two-row form")
    require(
        drainage_by_key[("StaticTextInfo", "2")]["label_zh"] == "月份范围" and
        drainage_by_key[("StaticTextInfo", "8")]["label_zh"] == "起始月份" and
        drainage_by_key[("StaticTextInfo", "11")]["label_zh"] == "结束月份" and
        drainage_by_key[("StaticTextInfo", "7")]["label_en"] == "Delay" and
        drainage_by_key[("StaticTextInfo", "5")]["label_es"] == "Ciclos de drenaje" and
        all(drainage_by_key[("StaticTextInfo", component)]["label_zh"]
            for component in ("1", "2", "3", "4", "5", "6", "7", "8",
                              "9", "10", "11", "12", "13")) and
        generator.RUNTIME_SCREEN_SIZES["排水设置"] == (820, 460),
        "drainage labels and expanded popup must retain every source text object")
    expected_parameter_child_sizes = {
        "小刷设置": (700, 340),
        "扰民设置": (940, 540),
        "启动设置": (760, 440),
        "其他设置": (760, 420),
        "顶刷参数设置": (800, 520),
        "恢复出厂": (460, 300),
    }
    require(
        all(generator.RUNTIME_SCREEN_SIZES[name] == size
            for name, size in expected_parameter_child_sizes.items()),
        "parameter child popup dimensions must retain the normalized layout")
    side_widgets = generator.selected_widgets(side_popup, known, bindings)
    side_by_key = dict(
        ((widget["source_type"], str(widget["component_id"])), widget)
        for widget in side_widgets
    )
    require(
        (side_by_key[("SwitchInfo", "4")]["x"],
         side_by_key[("SwitchInfo", "4")]["y"],
         side_by_key[("SwitchInfo", "4")]["width"],
         side_by_key[("SwitchInfo", "4")]["height"]) == (860, 10, 48, 48) and
        (side_by_key[("NumericCharInfo", "1")]["x"],
         side_by_key[("NumericCharInfo", "1")]["y"]) == (196, 64) and
        (side_by_key[("NumericCharInfo", "6")]["x"],
         side_by_key[("NumericCharInfo", "6")]["y"]) == (492, 334),
        "side-brush controls must retain the normalized three-section layout")
    require(
        all(widget["x"] >= 0 and widget["y"] >= 0 and
            widget["x"] + widget["width"] <= 924 and
            widget["y"] + widget["height"] <= 479
            for widget in side_widgets) and
        all(side_by_key[("StaticTextInfo", component)]["label_zh"]
            for component in ("1", "2", "3", "4", "5", "6", "7", "8", "9",
                              "10", "11", "12", "13", "14", "15", "16", "17",
                              "18")) and
        side_by_key[("StaticTextInfo", "3")]["label_en"] ==
        "Range -20 to 20; negative values increase pressure",
        "side-brush text must remain complete and inside the popup")
    quiet_screen = next(screen for screen in screens if screen["name"] == "扰民设置")
    quiet_widgets = generator.selected_widgets(quiet_screen, known, bindings)
    quiet_texts = [widget for widget in quiet_widgets
                   if widget["source_type"] == "StaticTextInfo"]
    require(
        len(quiet_texts) == 27 and
        all(widget["label_zh"] and widget["label_zh"] != "当前路径:"
            for widget in quiet_texts) and
        next(widget for widget in quiet_texts
             if widget["component_id"] == "17")["label_en"] == "Voice",
        "quiet-mode language-specific labels must remain meaningful and visible")
    start_screen = next(screen for screen in screens if screen["name"] == "启动设置")
    start_widgets = generator.selected_widgets(start_screen, known, bindings)
    require(
        next(widget for widget in start_widgets
             if widget["source_type"] == "StaticTextInfo" and
             widget["component_id"] == "5")["label_zh"].startswith("1.") and
        next(widget for widget in start_widgets
             if widget["source_type"] == "StaticTextInfo" and
             widget["component_id"] == "8")["label_es"].startswith("3."),
        "start-setting requirements must be separated in every language")
    top_brush_screen = next(screen for screen in screens
                            if screen["name"] == "顶刷参数设置")
    top_brush_widgets = generator.selected_widgets(top_brush_screen, known, bindings)
    realtime = next(widget for widget in top_brush_widgets
                    if widget["source_type"] == "NumericCharInfo" and
                    widget["component_id"] == "3")
    require(realtime["y"] + realtime["height"] <=
            generator.RUNTIME_SCREEN_SIZES["顶刷参数设置"][1],
            "top-brush real-time value must remain inside the popup")

    alarms = generator.alarm_records(PROJECT)
    require(generator.alarm_history_limit(PROJECT) == 1000,
            "source alarm-history MaxItems must remain 1000")
    alarm_limit_project = tempfile.mkdtemp(prefix="fstudio-alarm-limit-")
    try:
        alarm_system_dir = os.path.join(alarm_limit_project, "HMI", "System")
        os.makedirs(alarm_system_dir)
        with open(os.path.join(alarm_system_dir, "AlertAndEventConfigInfo.cfg"), "w") as stream:
            stream.write("<AlertAndEventConfigInfo><HisDataSaveSet>"
                         "<MaxItems>37</MaxItems></HisDataSaveSet>"
                         "</AlertAndEventConfigInfo>")
        require(generator.alarm_history_limit(alarm_limit_project) == 37,
                "source HisDataSaveSet/MaxItems must override the fallback limit")
    finally:
        shutil.rmtree(alarm_limit_project)
    require(len(alarms) == 51, "all 51 source alarms must be retained")
    require([alarm["main_addr"] for alarm in alarms] == list(range(261, 312)),
            "alarm records must be sorted and contiguous from 4X261 to 4X311")
    require(alarms[0]["logical_addr"] == "4X261" and "皮带脱落" in alarms[0]["text_zh"],
            "4X261 alarm text is misaligned")
    require(alarms[1]["logical_addr"] == "4X262" and "负载异常" in alarms[1]["text_zh"],
            "4X262 alarm text is misaligned")
    require(alarms[0]["source_duration"] == 10 and not alarms[0]["buzzer"],
            "4X261 duration/buzzer settings were not preserved")
    require(alarms[1]["source_duration"] == 5 and alarms[1]["buzzer"],
            "4X262 duration/buzzer settings were not preserved")
    require("correa" in alarms[0]["text_es"].lower(),
            "Spanish alarm text was not preserved")

    temp_dir = tempfile.mkdtemp(prefix="lvgl-screen-test-")
    try:
        header = os.path.join(temp_dir, "generated_screens.h")
        source = os.path.join(temp_dir, "generated_screens.c")
        generator.generate_header(header, generator.alarm_history_limit(PROJECT))
        generator.generate_source(source, screens, alarms, bindings)
        with open(source, "r", encoding="utf-8") as stream:
            generated = stream.read()
        with open(header, "r", encoding="utf-8") as stream:
            generated_header = stream.read()
        require("#define UI_GENERATED_ALARM_HISTORY_LIMIT 1000U" in generated_header,
                "generated header lost source alarm-history capacity")
        require("const ui_generated_alarm_t ui_generated_alarms[]" in generated,
                "typed alarm table missing from generated source")
        require("const ui_generated_label_state_t ui_generated_label_states[]" in generated and
                "uint16_t state_id;" in generated_header and
                "uint16_t display_condition_start;" in generated_header and
                "uint16_t operate_condition_start;" in generated_header,
                "typed state labels and independent condition ranges must reach generated C")
        require(generated.index('"4X261"') < generated.index('"4X262"'),
                "generated alarm source is not address ordered")
        require('.title_zh = "侧刷设置",' in generated and
                '.title_en = "Side Brush Settings",' in generated and
                ".width = 924," in generated and ".height = 479," in generated,
                "generated screen descriptors lost popup width/height")
    finally:
        shutil.rmtree(temp_dir)

    print("all FStudio screen/alarm generation tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
