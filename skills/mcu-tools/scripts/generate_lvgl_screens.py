#!/usr/bin/env python3
"""Generate compact LVGL descriptors for every screen in an FStudio model."""

from __future__ import print_function

import argparse
import json
import os
import re
import xml.etree.ElementTree as ET
import product_profile
import wash_catalog_build


def designated(fields):
    """Name every field so a struct reorder cannot silently assign the wrong value."""
    return "    {\n" + "".join("        .%s = %s,\n" % pair for pair in fields) + "    },"


ENGLISH_TITLES = {
    "FLink设置界面": "FLink Settings", "WiFi扫描": "WiFi Scan", "主界面": "Home",
    "侧刷设置": "Side Brush Settings", "修改密码": "Change Password", "其他设置": "Other Settings",
    "养护设定": "Maintenance", "出厂设置": "Factory Setup", "初始界面": "Welcome",
    "删除用户权限": "Delete User Permission", "刷组选择340": "Brush Control 340",
    "刷组选择360": "Brush Control 360", "刷组选择370": "Brush Control 370",
    "历史报警": "History Alarm", "参数设定": "Parameter Settings", "取消选项": "Optional Functions",
    "台数显示": "Wash Counter", "启动设置": "Start Settings", "导入工程": "Import Project",
    "导入工程选项": "Import Options", "导入配方": "Import Recipe", "导出工程": "Export Project",
    "导出配方": "Export Recipe", "小刷设置": "Small Brush Settings", "恢复出厂": "Factory Reset",
    "扰民设置": "Quiet Mode", "排水设置": "Drainage Settings", "文件浏览": "File Browser",
    "新增用户权限": "Add User Permission", "更新工程": "Update Project", "权限设置": "Permission Settings",
    "检测到Flink异常": "FLink Error", "检测到Flink更换": "FLink Replacement", "水路选择": "Water System",
    "洗车台数": "Wash Statistics", "用户权限浏览": "User Permissions", "用户权限登录": "User Login",
    "用户权限登录-2": "User Login 2", "绑定成功": "Binding Successful", "联网设置": "Network Settings",
    "车型选择": "Vehicle Type", "顶刷参数设置": "Top Brush Settings", "顶刷退出距离": "Top Brush Exit Distance",
    "风机选择340": "Blower Control 340", "风机选择360  370": "Blower Control 360/370",
    "高级设置": "Advanced Settings", "默认模式": "Default Mode", "公共窗口(50001)": "Common Window",
    "10进制数值键盘（横向）": "Decimal Keypad Landscape", "10进制数值键盘（纵向）": "Decimal Keypad Portrait",
    "16进制数值键盘": "Hexadecimal Keypad", "ascii字母键盘": "ASCII Keyboard", "密码输入": "Password Input",
    "确定执行": "Confirm Action", "系统信息": "System Information", "通讯信息": "Communication Information",
}

SPANISH_TITLES = {
    "FLink设置界面": "Configuración FLink", "WiFi扫描": "Escaneo WiFi", "主界面": "Inicio",
    "侧刷设置": "Ajustes del cepillo lateral", "修改密码": "Cambiar contraseña",
    "其他设置": "Otros ajustes", "养护设定": "Mantenimiento",
    "出厂设置": "Configuración de fábrica", "初始界面": "Bienvenida",
    "删除用户权限": "Eliminar permiso de usuario", "刷组选择340": "Control de cepillos 340",
    "刷组选择360": "Control de cepillos 360", "刷组选择370": "Control de cepillos 370",
    "历史报警": "Historial de alarmas", "参数设定": "Configuración de parámetros",
    "取消选项": "Funciones opcionales", "台数显示": "Contador de lavados",
    "启动设置": "Ajustes de inicio", "导入工程": "Importar proyecto",
    "导入工程选项": "Opciones de importación", "导入配方": "Importar receta",
    "导出工程": "Exportar proyecto", "导出配方": "Exportar receta",
    "小刷设置": "Ajustes del cepillo pequeño", "恢复出厂": "Restablecer fábrica",
    "扰民设置": "Modo silencioso", "排水设置": "Ajustes de drenaje",
    "文件浏览": "Explorador de archivos", "新增用户权限": "Añadir permiso de usuario",
    "更新工程": "Actualizar proyecto", "权限设置": "Configuración de permisos",
    "检测到Flink异常": "Error de FLink", "检测到Flink更换": "Sustitución de FLink",
    "水路选择": "Sistema de agua", "洗车台数": "Estadísticas de lavado",
    "用户权限浏览": "Permisos de usuario", "用户权限登录": "Inicio de sesión",
    "用户权限登录-2": "Inicio de sesión 2", "绑定成功": "Vinculación correcta",
    "联网设置": "Configuración de red", "车型选择": "Tipo de vehículo",
    "顶刷参数设置": "Ajustes del cepillo superior", "顶刷退出距离": "Distancia de salida superior",
    "风机选择340": "Control de sopladores 340", "风机选择360  370": "Control de sopladores 360/370",
    "高级设置": "Configuración avanzada", "默认模式": "Modo predeterminado",
    "公共窗口(50001)": "Ventana común", "10进制数值键盘（横向）": "Teclado decimal horizontal",
    "10进制数值键盘（纵向）": "Teclado decimal vertical", "16进制数值键盘": "Teclado hexadecimal",
    "ascii字母键盘": "Teclado ASCII", "密码输入": "Introducir contraseña",
    "确定执行": "Confirmar acción", "系统信息": "Información del sistema",
    "通讯信息": "Información de comunicación",
}

SPANISH_LABELS = {
    "自启动模式": "Inicio automático",
    "CPU时钟电池故障": "Fallo batería reloj CPU",
    "参数设置": "Parámetros", "养护设定": "Mantenimiento",
    "车型选择": "Tipo de vehículo", "台数显示": "Contador",
    "取消选项": "Opciones",
    "高级设置": "Configuración avanzada",
    "从": "Desde",
    "注意：时钟格式是24小时制！\r\n请勿在洗车运行中修改此界面内容":
        "Nota: el reloj usa el formato de 24 horas.\nNo modifique estos valores durante el lavado.",
    "当前主控CPU时钟         时           分": "Reloj actual de la CPU         h           min",
    "时00分   到         时59分,该时间段内关闭吹风":
        "De las h 00 min a las h 59 min, desactivar el soplado",
    "时00分   到         时59分,该时间段内关闭语音播报":
        "De las h 00 min a las h 59 min, desactivar los avisos de voz",
    "起止月份           月      至           月": "Periodo           mes      a           mes",
    "延迟时间           秒   排水次数": "Retardo           s   Número de drenajes",
    "网络开机中...": "Iniciando la red...",
    "注意：启用该功能需要先设置以下内容\r\n1. 洗车程式需要先设置好默认洗车程式\r\n2. 选择无道闸类型的机器此功能才有效\r\n3. 注意对停车光电进行维护保养，避免机器误启动":
        "Nota: antes de activar esta función:\n1. Configure el programa de lavado predeterminado.\n2. Solo funciona en máquinas sin barrera.\n3. Mantenga el sensor de parada para evitar arranques accidentales.",
    "确定": "Aceptar", "取消": "Cancelar", "保存": "Guardar", "关闭": "Cerrar",
    "用户名：": "Usuario:", "密   码：": "Contraseña:", "密码：": "Contraseña:",
    "新密码：": "Nueva contraseña:", "确认密码：": "Confirmar contraseña:",
    "扫描": "Escanear", "重启": "Reiniciar", "下一页": "Página siguiente",
    "当前路径：": "Ruta actual:", "当前路径:": "Ruta actual:", "输入名称：": "Nombre:",
    "选择路径：": "Seleccionar ruta:", "权限选择": "Seleccionar permiso",
}

VEHICLE_ASSETS_BY_COMPONENT = {
    "8": "UI_ASSET_VEHICLE_SMALL",
    "9": "UI_ASSET_VEHICLE_TAXI",
    "10": "UI_ASSET_VEHICLE_SUV",
    "11": "UI_ASSET_VEHICLE_VAN",
    "12": "UI_ASSET_VEHICLE_REAR_NO_WASH",
    "13": "UI_ASSET_VEHICLE_FRONT_NO_WASH",
}

ALARM_ADDRESS_RE = re.compile(r"^(0X|4X)(\d+)$", re.IGNORECASE)
COM1_MODBUS_DEVICE_ID = "c0f29e33-6bd9-4598-8256-b79e0cee89ac"
LOCAL_DEVICE_ID = "664f2a70-3718-47b7-9601-542c4d48d4cb"
FLINK_DEVICE_ID = "1e7874ea-c63e-4cc2-97ea-b9bff9278b7c"

COMPONENT_TYPE_MAP = {
    "开关/指示灯": "SwitchInfo",
    "数值/字符": "NumericCharInfo",
}

ALARM_ITEM_BITS = {
    "EventOccurDate": 1 << 0,
    "EventOccurTime": 1 << 1,
    "EventContent": 1 << 2,
    "TriggerStatus": 1 << 3,
    "ConfirmStatus": 1 << 4,
    "RestoreDate": 1 << 5,
    "RestoreTime": 1 << 6,
    "ConfirmDate": 1 << 7,
    "ConfirmTime": 1 << 8,
    "EventOccurCount": 1 << 9,
}

STRUCTURAL_WIDGET_KINDS = {
    "StaticTextInfo": "UI_WIDGET_TEXT",
    "RectangleInfo": "UI_WIDGET_RECTANGLE",
    "StaticPictureInfo": "UI_WIDGET_IMAGE",
    "GroupGraphicsInfo": "UI_WIDGET_GROUP",
    "LineInfo": "UI_WIDGET_LINE",
    "CalendarAndTimeInfo": "UI_WIDGET_DATETIME",
    "AlertAndEventInfo": "UI_WIDGET_ALARM_VIEW",
    "FileBrowserInfoDto": "UI_WIDGET_FILE_BROWSER",
    "TouchSourceInfo": "UI_WIDGET_TOUCH_SOURCE",
    "UserRightsBrowserInfo": "UI_WIDGET_USER_BROWSER",
    "SingleSelectorInfo": "UI_WIDGET_SELECTOR",
    "PopupWindowInfo": "UI_WIDGET_POPUP_TRIGGER",
}

# The source parameter page uses hand-placed coordinates with inconsistent
# columns and only a few pixels between the third row and the footer.  Keep the
# source actions and permissions, but normalize its runtime layout to a stable
# 1024x600 grid.
PARAMETER_SCREEN_LAYOUT = {
    # Main 3 x 3 function grid.
    ("SwitchInfo", "10"): (32, 92, 198, 116),
    ("SwitchInfo", "5"): (260, 92, 198, 116),
    ("SwitchInfo", "7"): (488, 92, 198, 116),
    ("SwitchInfo", "11"): (32, 234, 198, 116),
    ("SwitchInfo", "2"): (260, 234, 198, 116),
    ("SwitchInfo", "12"): (488, 234, 198, 116),
    ("SwitchInfo", "8"): (32, 376, 198, 116),
    ("SwitchInfo", "14"): (260, 376, 198, 116),
    ("SwitchInfo", "4"): (488, 376, 198, 116),
    # Right-side system group.
    ("StaticPictureInfo", "1"): (714, 86, 286, 406),
    ("SwitchInfo", "13"): (744, 104, 226, 72),
    ("SwitchInfo", "9"): (744, 194, 226, 72),
    ("SwitchInfo", "3"): (744, 284, 226, 72),
    ("StaticTextInfo", "5"): (744, 362, 226, 48),
    ("NumericCharInfo", "8"): (744, 418, 226, 46),
    # Footer actions.
    ("SwitchInfo", "6"): (488, 512, 198, 68),
    ("SwitchInfo", "1"): (794, 512, 190, 68),
}

DRAINAGE_SCREEN_LAYOUT = {
    ("SwitchInfo", "1"): (750, 14, 54, 54),
    ("StaticTextInfo", "1"): (180, 24, 460, 40),
    ("StaticTextInfo", "2"): (50, 122, 130, 32),
    ("StaticTextInfo", "8"): (220, 88, 140, 28),
    ("NumericCharInfo", "2"): (235, 120, 110, 56),
    ("StaticTextInfo", "9"): (352, 134, 50, 28),
    ("StaticTextInfo", "10"): (415, 134, 60, 28),
    ("StaticTextInfo", "11"): (505, 88, 140, 28),
    ("NumericCharInfo", "3"): (520, 120, 110, 56),
    ("StaticTextInfo", "3"): (50, 268, 130, 32),
    ("StaticTextInfo", "7"): (220, 224, 140, 28),
    ("NumericCharInfo", "4"): (235, 256, 110, 56),
    ("StaticTextInfo", "6"): (352, 270, 50, 28),
    ("StaticTextInfo", "12"): (215, 318, 150, 28),
    ("StaticTextInfo", "5"): (505, 224, 140, 28),
    ("NumericCharInfo", "1"): (520, 256, 110, 56),
    ("StaticTextInfo", "13"): (500, 318, 170, 28),
    ("StaticTextInfo", "4"): (180, 382, 460, 40),
}

DRAINAGE_SCREEN_LABELS = {
    ("StaticTextInfo", "1"): (
        "自动排水设置", "Automatic drainage", "Drenaje automático"),
    ("StaticTextInfo", "2"): (
        "月份范围", "Month range", "Rango de meses"),
    ("StaticTextInfo", "8"): (
        "起始月份", "Start month", "Mes inicial"),
    ("StaticTextInfo", "9"): (
        "月", "month", "mes"),
    ("StaticTextInfo", "10"): (
        "至", "to", "a"),
    ("StaticTextInfo", "11"): (
        "结束月份", "End month", "Mes final"),
    ("StaticTextInfo", "3"): (
        "排水参数", "Drainage", "Drenaje"),
    ("StaticTextInfo", "7"): (
        "延迟时间", "Delay", "Retardo"),
    ("StaticTextInfo", "6"): (
        "秒", "s", "s"),
    ("StaticTextInfo", "12"): (
        "范围 3～250", "Range 3–250", "Rango 3–250"),
    ("StaticTextInfo", "5"): (
        "排水次数", "Drain cycles", "Ciclos de drenaje"),
    ("StaticTextInfo", "13"): (
        "范围 0～9 次", "Range 0–9", "Rango 0–9"),
    ("StaticTextInfo", "4"): (
        "禁用时，排水次数填 0", "Set drain cycles to 0 when disabled",
        "Use 0 ciclos cuando esté desactivado"),
}

SMALL_BRUSH_SCREEN_LAYOUT = {
    ("SwitchInfo", "1"): (632, 14, 54, 54),
    ("StaticTextInfo", "1"): (70, 26, 540, 52),
    ("NumericCharInfo", "1"): (90, 132, 110, 56),
    ("StaticTextInfo", "2"): (235, 120, 395, 72),
    ("StaticTextInfo", "3"): (65, 205, 160, 32),
}

SIDE_BRUSH_SCREEN_LAYOUT = {
    # Brush pressure/offset calibration.
    ("SwitchInfo", "4"): (860, 10, 48, 48),
    ("StaticTextInfo", "1"): (36, 72, 160, 40),
    ("NumericCharInfo", "1"): (196, 64, 92, 54),
    ("StaticTextInfo", "16"): (196, 122, 128, 30),
    ("StaticTextInfo", "2"): (332, 72, 160, 40),
    ("NumericCharInfo", "2"): (492, 64, 92, 54),
    ("StaticTextInfo", "17"): (492, 122, 128, 30),
    ("StaticTextInfo", "4"): (630, 68, 260, 32),
    ("StaticTextInfo", "3"): (630, 104, 260, 48),
    # Mirror-avoidance timing.
    ("StaticTextInfo", "5"): (36, 184, 286, 54),
    ("NumericCharInfo", "3"): (330, 182, 92, 54),
    ("StaticTextInfo", "9"): (430, 194, 52, 32),
    ("StaticTextInfo", "7"): (500, 184, 390, 48),
    ("StaticTextInfo", "6"): (36, 258, 286, 54),
    ("NumericCharInfo", "4"): (330, 256, 92, 54),
    ("StaticTextInfo", "10"): (430, 268, 52, 32),
    ("StaticTextInfo", "8"): (500, 258, 390, 48),
    # Front/rear avoidance distance.
    ("StaticTextInfo", "11"): (36, 344, 160, 40),
    ("NumericCharInfo", "5"): (196, 334, 92, 54),
    ("StaticTextInfo", "15"): (196, 394, 128, 30),
    ("StaticTextInfo", "12"): (332, 344, 160, 40),
    ("NumericCharInfo", "6"): (492, 334, 92, 54),
    ("StaticTextInfo", "18"): (492, 394, 128, 30),
    ("StaticTextInfo", "13"): (630, 338, 260, 40),
    ("StaticTextInfo", "14"): (630, 390, 260, 40),
}

SIDE_BRUSH_SCREEN_LABELS = {
    ("StaticTextInfo", "1"): (
        "车尾刷洗调节", "Rear brush", "Cepillo trasero"),
    ("StaticTextInfo", "2"): (
        "车头刷洗调节", "Front brush", "Cepillo frontal"),
    ("StaticTextInfo", "3"): (
        "范围 -20~20；负值表示侧刷压紧",
        "Range -20 to 20; negative values increase pressure",
        "Rango -20 a 20; valores negativos aumentan la presión"),
    ("StaticTextInfo", "4"): (
        "每个数值 = 25 mm", "1 unit = 25 mm", "1 unidad = 25 mm"),
    ("StaticTextInfo", "5"): (
        "侧刷前进躲避后视镜时间",
        "Forward mirror avoidance",
        "Evitación avance retrovisor"),
    ("StaticTextInfo", "6"): (
        "侧刷后退躲避后视镜时间",
        "Reverse mirror avoidance",
        "Evitación retroceso retrovisor"),
    ("StaticTextInfo", "7"): (
        "范围 0.7~1.5 秒；默认 1.0 秒",
        "Range 0.7-1.5 s; default 1.0 s",
        "Rango 0.7-1.5 s; predet. 1.0 s"),
    ("StaticTextInfo", "8"): (
        "范围 0.7~1.5 秒；默认 1.1 秒",
        "Range 0.7-1.5 s; default 1.1 s",
        "Rango 0.7-1.5 s; predet. 1.1 s"),
    ("StaticTextInfo", "9"): ("秒", "s", "s"),
    ("StaticTextInfo", "10"): ("秒", "s", "s"),
    ("StaticTextInfo", "11"): (
        "车尾躲避距离", "Rear distance", "Distancia trasera"),
    ("StaticTextInfo", "12"): (
        "车头躲避距离", "Front distance", "Distancia frontal"),
    ("StaticTextInfo", "13"): (
        "默认 18，即 450 mm", "Default 18 = 450 mm",
        "Predeterminado 18 = 450 mm"),
    ("StaticTextInfo", "14"): (
        "每个数值 = 25 mm", "1 unit = 25 mm", "1 unidad = 25 mm"),
    ("StaticTextInfo", "15"): (
        "默认值 18", "Default: 18", "Predet.: 18"),
    ("StaticTextInfo", "16"): (
        "默认值 0", "Default: 0", "Predet.: 0"),
    ("StaticTextInfo", "17"): (
        "默认值 0", "Default: 0", "Predet.: 0"),
    ("StaticTextInfo", "18"): (
        "默认值 18", "Default: 18", "Predet.: 18"),
}

START_SCREEN_LAYOUT = {
    ("SwitchInfo", "1"): (692, 14, 54, 54),
    ("StaticTextInfo", "1"): (80, 24, 600, 48),
    ("NumericCharInfo", "1"): (80, 96, 110, 56),
    ("StaticTextInfo", "2"): (220, 90, 470, 68),
    ("StaticTextInfo", "3"): (55, 160, 160, 32),
    ("StaticTextInfo", "4"): (55, 205, 150, 36),
    ("StaticTextInfo", "5"): (220, 195, 480, 48),
    ("StaticTextInfo", "7"): (220, 253, 480, 48),
    ("StaticTextInfo", "8"): (220, 311, 480, 58),
}

START_SCREEN_LABELS = {
    ("StaticTextInfo", "1"): (
        "挡住停车光电是否自动启动",
        "Auto-start when parking sensor is blocked",
        "Arranque automático al bloquear el sensor de estacionamiento"),
    ("StaticTextInfo", "2"): (
        "范围 3～60；小于 3 时关闭自动启动",
        "Range 3-60; values below 3 disable automatic start",
        "Rango 3–60; un valor inferior a 3 desactiva el arranque"),
    ("StaticTextInfo", "3"): (
        "默认值 0", "Default: 0", "Predeterminado: 0"),
    ("StaticTextInfo", "4"): (
        "启用前确认", "Before enabling", "Antes de habilitar"),
    ("StaticTextInfo", "5"): (
        "1. 先设置默认洗车程式",
        "1. Configure the default wash program first",
        "1. Configure primero el programa de lavado predeterminado"),
    ("StaticTextInfo", "7"): (
        "2. 仅适用于无道闸机型",
        "2. Available only on machines without a barrier",
        "2. Solo funciona en máquinas sin barrera"),
    ("StaticTextInfo", "8"): (
        "3. 维护停车光电，避免机器误启动",
        "3. Maintain the parking sensor to prevent accidental starts",
        "3. Mantenga el sensor para evitar arranques accidentales"),
}

OTHER_SCREEN_LAYOUT = {
    ("SwitchInfo", "1"): (690, 12, 54, 54),
    ("StaticTextInfo", "1"): (40, 98, 130, 48),
    ("SwitchInfo", "2"): (180, 75, 180, 88),
    ("StaticTextInfo", "3"): (40, 205, 130, 48),
    ("SwitchInfo", "8"): (180, 180, 180, 88),
    ("StaticTextInfo", "4"): (400, 205, 110, 48),
    ("SwitchInfo", "5"): (520, 180, 190, 88),
    ("StaticTextInfo", "2"): (40, 315, 130, 48),
    ("SwitchInfo", "7"): (180, 290, 180, 88),
    ("StaticTextInfo", "5"): (370, 315, 150, 48),
    ("SwitchInfo", "6"): (520, 290, 190, 88),
}

OTHER_SCREEN_LABELS = {
    ("StaticTextInfo", "5"): (
        "吹风设置", "Blower setting", "Secador de aire"),
    ("SwitchInfo", "7"): (
        "无道闸", "No barrier", "Sin barrera"),
}

TOP_BRUSH_SCREEN_LAYOUT = {
    ("StaticPictureInfo", "1"): (100, 80, 600, 290),
    ("SwitchInfo", "1"): (730, 10, 60, 60),
    ("StaticTextInfo", "5"): (300, 90, 100, 32),
    ("StaticTextInfo", "6"): (420, 90, 100, 32),
    ("StaticTextInfo", "1"): (130, 145, 145, 48),
    ("NumericCharInfo", "2"): (290, 135, 110, 56),
    ("StaticTextInfo", "3"): (420, 145, 60, 32),
    ("StaticTextInfo", "4"): (500, 135, 180, 52),
    ("StaticTextInfo", "2"): (130, 240, 145, 48),
    ("NumericCharInfo", "1"): (290, 230, 110, 56),
    ("StaticTextInfo", "7"): (420, 240, 60, 32),
    ("StaticTextInfo", "8"): (500, 230, 180, 52),
    ("StaticTextInfo", "9"): (300, 300, 390, 48),
    ("SwitchInfo", "2"): (80, 365, 190, 80),
    ("SwitchInfo", "3"): (305, 365, 190, 80),
    ("SwitchInfo", "4"): (530, 365, 190, 80),
    ("StaticTextInfo", "10"): (150, 465, 300, 34),
    ("NumericCharInfo", "3"): (460, 450, 100, 56),
}

FACTORY_RESET_SCREEN_LAYOUT = {
    ("SwitchInfo", "1"): (394, 12, 54, 54),
    ("SwitchInfo", "2"): (60, 115, 340, 120),
}

FACTORY_SETUP_SCREEN_LAYOUT = {
    ("StaticPictureInfo", "1"): (152, 145, 665, 304),
    ("StaticTextInfo", "1"): (320, 156, 380, 36),
    ("StaticTextInfo", "2"): (230, 220, 150, 50),
    ("NumericCharInfo", "3"): (392, 199, 105, 83),
    ("StaticTextInfo", "3"): (530, 210, 250, 70),
    ("RectangleInfo", "1"): (152, 446, 1, 1),
    ("RectangleInfo", "2"): (153, 446, 1, 1),
    ("SwitchInfo", "2"): (230, 340, 560, 76),
}

QUIET_SCREEN_LAYOUT = {
    ("SwitchInfo", "1"): (870, 10, 54, 54),
    ("StaticTextInfo", "1"): (240, 18, 460, 44),
    ("StaticTextInfo", "5"): (50, 88, 165, 32),
    ("StaticTextInfo", "21"): (50, 122, 165, 44),
    ("StaticTextInfo", "2"): (185, 110, 70, 32),
    ("NumericCharInfo", "2"): (260, 96, 96, 54),
    ("StaticTextInfo", "8"): (362, 110, 60, 28),
    ("StaticTextInfo", "14"): (255, 152, 110, 26),
    ("StaticTextInfo", "9"): (430, 110, 45, 30),
    ("NumericCharInfo", "3"): (485, 96, 96, 54),
    ("StaticTextInfo", "10"): (587, 110, 60, 28),
    ("StaticTextInfo", "16"): (480, 152, 110, 26),
    ("StaticTextInfo", "11"): (665, 100, 210, 50),
    ("StaticTextInfo", "4"): (225, 180, 590, 44),
    ("StaticTextInfo", "17"): (50, 238, 165, 32),
    ("StaticTextInfo", "24"): (50, 272, 165, 44),
    ("StaticTextInfo", "18"): (185, 260, 70, 32),
    ("NumericCharInfo", "5"): (260, 246, 96, 54),
    ("StaticTextInfo", "20"): (362, 260, 60, 28),
    ("StaticTextInfo", "25"): (255, 302, 110, 26),
    ("StaticTextInfo", "22"): (430, 260, 45, 30),
    ("NumericCharInfo", "6"): (485, 246, 96, 54),
    ("StaticTextInfo", "23"): (587, 260, 60, 28),
    ("StaticTextInfo", "26"): (480, 302, 110, 26),
    ("StaticTextInfo", "19"): (225, 330, 590, 44),
    ("StaticTextInfo", "3"): (50, 405, 165, 32),
    ("StaticTextInfo", "12"): (220, 390, 120, 44),
    ("NumericCharInfo", "4"): (340, 382, 96, 54),
    ("StaticTextInfo", "13"): (442, 398, 35, 28),
    ("NumericCharInfo", "1"): (485, 382, 96, 54),
    ("StaticTextInfo", "27"): (587, 398, 35, 28),
    ("StaticTextInfo", "7"): (220, 448, 390, 32),
    ("StaticTextInfo", "6"): (650, 390, 230, 32),
    ("StaticTextInfo", "15"): (650, 430, 230, 56),
    ("LineInfo", "1"): (650, 488, 230, 1),
}

QUIET_SCREEN_LABELS = {
    ("StaticTextInfo", "1"): (
        "吹风和语音定时关闭", "Timed blower and voice shutdown",
        "Apagado programado de secado y voz"),
    ("StaticTextInfo", "2"): ("从", "From", "De"),
    ("StaticTextInfo", "3"): (
        "时钟校正", "Clock", "Reloj"),
    ("StaticTextInfo", "4"): (
        "不用吹风定时关闭时，开始和结束都填 0",
        "Set both blower values to 0 to disable the schedule",
        "Use 0 en ambos valores para desactivar el horario de secado"),
    ("StaticTextInfo", "5"): (
        "吹风时段", "Blower", "Secado"),
    ("StaticTextInfo", "6"): (
        "时钟采用 24 小时制", "24-hour clock", "Reloj de 24 horas"),
    ("StaticTextInfo", "7"): (
        "时间有误时可在此校正", "Correct the controller time here",
        "Corrija aquí la hora del controlador"),
    ("StaticTextInfo", "8"): (":00", ":00", ":00"),
    ("StaticTextInfo", "9"): ("至", "to", "a"),
    ("StaticTextInfo", "10"): (":59", ":59", ":59"),
    ("StaticTextInfo", "11"): (
        "该时段关闭吹风", "Blower off in this period",
        "Secado apagado en este período"),
    ("StaticTextInfo", "12"): (
        "当前主控时间", "Current time", "Hora actual"),
    ("StaticTextInfo", "13"): ("时", "h", "h"),
    ("StaticTextInfo", "14"): (
        "0-23", "0-23", "0-23"),
    ("StaticTextInfo", "15"): (
        "洗车运行中请勿修改", "Do not change during a wash",
        "No modificar durante el lavado"),
    ("StaticTextInfo", "16"): (
        "0-23", "0-23", "0-23"),
    ("StaticTextInfo", "17"): (
        "语音时段", "Voice", "Voz"),
    ("StaticTextInfo", "18"): ("从", "From", "De"),
    ("StaticTextInfo", "19"): (
        "不用语音定时关闭时，开始和结束都填 0",
        "Set both voice values to 0 to disable the schedule",
        "Use 0 en ambos valores para desactivar el horario de voz"),
    ("StaticTextInfo", "20"): (":00", ":00", ":00"),
    ("StaticTextInfo", "21"): (
        "定时关闭吹风", "Timed blower", "Secado programado"),
    ("StaticTextInfo", "22"): ("至", "to", "a"),
    ("StaticTextInfo", "23"): (":59", ":59", ":59"),
    ("StaticTextInfo", "24"): (
        "定时关闭语音", "Timed voice", "Voz programada"),
    ("StaticTextInfo", "25"): (
        "0-23", "0-23", "0-23"),
    ("StaticTextInfo", "26"): (
        "0-23", "0-23", "0-23"),
    ("StaticTextInfo", "27"): ("分", "min", "min"),
}

RUNTIME_SCREEN_SIZES = {
    "排水设置": (820, 460),
    "小刷设置": (700, 340),
    "扰民设置": (940, 540),
    "启动设置": (760, 440),
    "其他设置": (760, 420),
    "顶刷参数设置": (800, 520),
    "恢复出厂": (460, 300),
}

SCREEN_LAYOUT_OVERRIDES = {
    "出厂设置": FACTORY_SETUP_SCREEN_LAYOUT,
    "小刷设置": SMALL_BRUSH_SCREEN_LAYOUT,
    "侧刷设置": SIDE_BRUSH_SCREEN_LAYOUT,
    "扰民设置": QUIET_SCREEN_LAYOUT,
    "启动设置": START_SCREEN_LAYOUT,
    "其他设置": OTHER_SCREEN_LAYOUT,
    "顶刷参数设置": TOP_BRUSH_SCREEN_LAYOUT,
    "恢复出厂": FACTORY_RESET_SCREEN_LAYOUT,
}

SCREEN_LABEL_OVERRIDES = {
    "侧刷设置": SIDE_BRUSH_SCREEN_LABELS,
    "扰民设置": QUIET_SCREEN_LABELS,
    "启动设置": START_SCREEN_LABELS,
    "其他设置": OTHER_SCREEN_LABELS,
}

SETTING_ENGLISH_LABELS = {
    "小刷设置": {
        ("StaticTextInfo", "1"): "Small brush rear retraction distance",
        ("StaticTextInfo", "3"): "Default: 0",
    },
    "高级设置": {
        ("StaticTextInfo", "3"): "Month",
        ("StaticTextInfo", "4"): "Day",
        ("StaticTextInfo", "7"): "Enter 2099 if not needed",
    },
}

# English labels for the machine-operation pages. The original Chinese text
# remains the reference for each action and each feedback state.
BRUSH_ENGLISH = {
    "1": "Rotate top brush", "3": "Raise top brush", "4": "Lower top brush",
    "5": "Side brush forward", "6": "Side brush reverse", "8": "Side brush open",
}
OPTION_ENGLISH_STATES = {
    "7": ("Gloss wax ON", "Gloss wax OFF"),
    "10": ("Wheel brush ON", "Wheel brush OFF"),
    "9": ("Top brush ON", "Top brush OFF"),
    "11": ("Side brush ON", "Side brush OFF"),
    "12": ("Bottom spray ON", "Bottom spray OFF"),
    "4": ("Top blower ON", "Top blower OFF"),
    "5": ("RO water ON", "RO water OFF"),
    "6": ("Foam ON", "Foam OFF"),
    "8": ("Mirror bypass ON", "Mirror bypass OFF"),
}
OPERATION_ENGLISH = {
    "车型选择": {("StaticTextInfo", "6"): "Skip rear", ("StaticTextInfo", "7"): "Skip front"},
    "养护设定": {("SwitchInfo", "3"): "Water controls", ("SwitchInfo", "4"): "Brush controls",
             ("SwitchInfo", "7"): "Brush controls", ("SwitchInfo", "9"): "Brush controls",
             ("SwitchInfo", "6"): "Blower controls", ("SwitchInfo", "8"): "Blower controls",
             ("SwitchInfo", "10"): "Alarm history", ("SwitchInfo", "5"): "Return home"},
    "取消选项": {("SwitchInfo", key): value[0] for key, value in OPTION_ENGLISH_STATES.items()},
    "水路选择": {("SwitchInfo", "2"): "Wheel brush water ON", ("SwitchInfo", "3"): "Brush water ON",
             ("SwitchInfo", "5"): "Pre-wash water ON", ("SwitchInfo", "8"): "Foam ON",
             ("SwitchInfo", "9"): "RO water ON", ("SwitchInfo", "10"): "Water wax ON"},
}
for _name in ("刷组选择340", "刷组选择360", "刷组选择370"):
    OPERATION_ENGLISH[_name] = {("SwitchInfo", key): value for key, value in BRUSH_ENGLISH.items()}
OPERATION_ENGLISH["刷组选择340"][("SwitchInfo", "16")] = "Turn small brush out"
OPERATION_ENGLISH["刷组选择360"][("SwitchInfo", "9")] = "Turn small brush out"
OPERATION_ENGLISH["刷组选择370"].update({
    ("SwitchInfo", "9"): "Extend wheel brush", ("SwitchInfo", "10"): "Wheel brush forward",
    ("SwitchInfo", "11"): "Wheel brush reverse", ("SwitchInfo", "12"): "Tilt side brush"})
for _name in ("风机选择340", "风机选择360  370"):
    OPERATION_ENGLISH[_name] = {
        ("SwitchInfo", "8"): "Left top blower ON", ("SwitchInfo", "9"): "Left side blower ON",
        ("SwitchInfo", "10"): "Right top blower ON", ("SwitchInfo", "11"): "Right side blower ON",
        ("SwitchInfo", "12"): "Raise top blower", ("SwitchInfo", "14"): "Lower top blower"}

OPERATION_ENGLISH_STATES = {"取消选项": OPTION_ENGLISH_STATES,
                            "水路选择": {"9": ("RO water ON", "RO water OFF")}}
for _name in ("刷组选择340", "刷组选择360", "刷组选择370"):
    OPERATION_ENGLISH_STATES[_name] = {
        "1": ("Rotate top brush", "Rotate top brush"),
        "6": ("Side brush reverse", "Side brush reverse"),
        "8": ("Side brush open", "Side brush closed")}


def point_symbol(address):
    match = ALARM_ADDRESS_RE.match(address or "")
    if not match:
        raise ValueError("Unsupported Modbus point address: %s" % address)
    prefix = "MB_COIL" if match.group(1).upper() == "0X" else "MB_HR"
    return "%s_%d" % (prefix, int(match.group(2)))


def integer(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def empty_control_action(kind="UI_CONTROL_ACTION_NONE"):
    return {
        "kind": kind,
        "event": "UI_ACTION_EVENT_CLICK",
        "operation": "UI_ACTION_OP_NONE",
        "point": "UI_POINT_NONE",
        "address": 0,
        "address2": 0,
        "register_id": 0,
        "register_id2": 0,
        "value": 0,
        "pulse_ms": 0,
        "argument": "",
    }


def condition_for(value):
    return {
        "source": "UI_CONDITION_SOURCE_LOCAL" if value.get("device_id") == LOCAL_DEVICE_ID
                  else "UI_CONDITION_SOURCE_DISABLED",
        "register_id": integer(value.get("register_id")),
        "address": integer(value.get("address")),
        "expected_a": integer(value.get("expected_a")),
        "expected_b": integer(value.get("expected_b")),
        "comparator_a": {
            "Equal": "UI_CONDITION_EQUAL",
            "GreaterOrEqual": "UI_CONDITION_GREATER_OR_EQUAL",
        }.get(value.get("comparator_a"), "UI_CONDITION_EQUAL"),
        "comparator_b": ({
            "Equal": "UI_CONDITION_EQUAL",
            "GreaterOrEqual": "UI_CONDITION_GREATER_OR_EQUAL",
        }.get(value.get("comparator_b"), "UI_CONDITION_NONE")
                         if value.get("expected_b") not in (None, "") else
                         "UI_CONDITION_NONE"),
        "relation": "UI_CONDITION_OR" if value.get("relation") == "OR" else "UI_CONDITION_AND",
        "within_relation": "UI_CONDITION_OR" if value.get("within_relation") == "OR" else
                           "UI_CONDITION_AND",
    }


def bit_operation(value):
    return {
        "": "UI_ACTION_OP_ON",
        "On": "UI_ACTION_OP_ON",
        "Off": "UI_ACTION_OP_OFF",
        "Switch": "UI_ACTION_OP_TOGGLE",
        "Reset": "UI_ACTION_OP_RESET",
        "OnPulse": "UI_ACTION_OP_ON_PULSE",
        "OffPulse": "UI_ACTION_OP_OFF_PULSE",
    }.get(value or "", "UI_ACTION_OP_NONE")


def action_pulse_ms(action_type, func_type, pulse_width):
    del action_type
    width = float(pulse_width or 0)
    if func_type in ("OnPulse", "OffPulse"):
        # The official FStudio HMI manual defines the configured ON/OFF pulse
        # duration in seconds. PulseWidth is inactive for On/Off/Switch/Reset.
        return integer(width * 1000.0)
    # FStudio serializes PulseWidth on many non-pulse actions. Reset is
    # press-to-ON/release-to-OFF and therefore has no fixed pulse duration.
    return 0


def control_action_for(action, known_uuids):
    action_type = action.get("type", "")
    nodes = action.get("address_nodes", [])
    result = empty_control_action()

    if action_type == "WindowOperSwitchAction":
        window_kind, target = window_action_for({"actions": [action]}, known_uuids)
        result["kind"] = {
            "UI_ACTION_NAVIGATE": "UI_CONTROL_ACTION_NAVIGATE",
            "UI_ACTION_POPUP": "UI_CONTROL_ACTION_POPUP",
            "UI_ACTION_CLOSE": "UI_CONTROL_ACTION_CLOSE",
            "UI_ACTION_CONTROL_BAR": "UI_CONTROL_ACTION_CONTROL_BAR",
        }.get(window_kind, "UI_CONTROL_ACTION_NONE")
        result["argument"] = target
        return result

    if action_type in ("BitSwitchAction", "ControlNotifyBitAction") and nodes:
        node = nodes[0]
        device_id = node.get("device_id", "")
        result["operation"] = bit_operation(action.get("FuncType", ""))
        result["address"] = integer(node.get("main_address") or node.get("sub_address"))
        result["register_id"] = integer(node.get("register_id"))
        result["pulse_ms"] = action_pulse_ms(
            action_type, action.get("FuncType", ""), action.get("PulseWidth", 0))
        if (device_id == COM1_MODBUS_DEVICE_ID and
                node.get("register_id", "") in ("", "0") and
                (node.get("abbreviation", "").startswith("0X") or
                 action_type == "BitSwitchAction")):
            result["kind"] = "UI_CONTROL_ACTION_MODBUS_BIT"
            result["point"] = point_symbol("0X%d" % result["address"])
        elif device_id == LOCAL_DEVICE_ID:
            result["kind"] = "UI_CONTROL_ACTION_LOCAL_BIT"
        elif device_id == FLINK_DEVICE_ID:
            result["kind"] = "UI_CONTROL_ACTION_FLINK_BIT"
        return result

    if action_type == "WordSwitchAction" and nodes:
        node = nodes[0]
        device_id = node.get("device_id", "")
        result["operation"] = ("UI_ACTION_OP_CONSTANT" if action.get("FuncType", "") == "Constant"
                               else "UI_ACTION_OP_NONE")
        result["address"] = integer(node.get("main_address"))
        result["register_id"] = integer(node.get("register_id"))
        result["value"] = integer(action.get("Constant"))
        if device_id == LOCAL_DEVICE_ID:
            result["kind"] = "UI_CONTROL_ACTION_LOCAL_WORD"
            loop = action.get("manual_calculate", {})
            if (result["register_id"] == 65792 and result["address"] == 10050 and
                    loop.get("direction") == "ForwardLoop" and
                    (loop.get("lower"), loop.get("step"), loop.get("upper")) ==
                    ("0", "1", "2")):
                result["operation"] = "UI_ACTION_OP_LANGUAGE_NEXT"
        elif device_id == FLINK_DEVICE_ID:
            result["kind"] = "UI_CONTROL_ACTION_FLINK_WORD"
        return result

    if action_type == "DataTransferSwitchAction":
        result["kind"] = "UI_CONTROL_ACTION_DATA_TRANSFER"
        result["operation"] = "UI_ACTION_OP_COPY"
        result["value"] = integer(action.get("Constant"))
        if nodes:
            result["address"] = integer(nodes[0].get("main_address"))
            result["register_id"] = integer(nodes[0].get("register_id"))
        if len(nodes) > 1:
            result["address2"] = integer(nodes[1].get("main_address"))
            result["register_id2"] = integer(nodes[1].get("register_id"))
        return result

    if action_type == "FunctionKeySwitchAction":
        if action.get("Function") == "Keyboard":
            result["kind"] = "UI_CONTROL_ACTION_KEYBOARD"
            result["operation"] = {
                "Unicode": "UI_ACTION_OP_UNICODE",
                "Backspace": "UI_ACTION_OP_BACKSPACE",
                "Clear": "UI_ACTION_OP_CLEAR",
            }.get(action.get("KeyboardFuncType", ""), "UI_ACTION_OP_NONE")
            result["argument"] = action.get("Key", "")
        else:
            result["kind"] = "UI_CONTROL_ACTION_SYSTEM"
            result["operation"] = "UI_ACTION_OP_IMPORT_EXPORT"
            result["argument"] = action.get("ImportExportType", "")
        return result

    if action_type == "HMIWindowAction":
        action_event = action.get("ActionType", "")
        result["event"] = {
            "WindowQuit": "UI_ACTION_EVENT_SCREEN_QUIT",
            "SlideLeft": "UI_ACTION_EVENT_SLIDE_LEFT",
            "SlideRight": "UI_ACTION_EVENT_SLIDE_RIGHT",
        }.get(action_event, "UI_ACTION_EVENT_SCREEN_ENTER")
        if action.get("ExecuteType") == "SwitchPage":
            result["kind"] = "UI_CONTROL_ACTION_SCREEN_NAVIGATE"
            result["argument"] = action.get("SwitchPage", "")
            return result
        if nodes:
            node = nodes[0]
            result["address"] = integer(node.get("main_address"))
            result["register_id"] = integer(node.get("register_id"))
            result["argument"] = action.get("Abbreviation", "")
            is_bit = "BitAddress" in node.get("role", "")
            if is_bit:
                result["operation"] = ("UI_ACTION_OP_ON" if
                                       action.get("BitAddressConstant", "false").lower() == "true"
                                       else "UI_ACTION_OP_OFF")
            else:
                result["operation"] = "UI_ACTION_OP_CONSTANT"
                result["value"] = integer(action.get("WordAddressConstant"))
            if node.get("device_id") == LOCAL_DEVICE_ID:
                result["kind"] = ("UI_CONTROL_ACTION_LOCAL_BIT" if is_bit
                                  else "UI_CONTROL_ACTION_LOCAL_WORD")
            elif node.get("device_id") == FLINK_DEVICE_ID:
                result["kind"] = ("UI_CONTROL_ACTION_FLINK_BIT" if is_bit
                                  else "UI_CONTROL_ACTION_FLINK_WORD")
        return result

    return result


def load_binding_index(path):
    if not path or not os.path.isfile(path):
        return {}
    with open(path, "r", encoding="utf-8") as stream:
        payload = json.load(stream)

    index = {}
    for item in payload.get("occurrences", []):
        if item.get("usage") == "报警读取" or not item.get("active", True):
            continue
        widget_type = COMPONENT_TYPE_MAP.get(item.get("component_type"))
        if not widget_type:
            continue
        key = (item.get("screen", ""), str(item.get("component_id", "")), widget_type)
        binding = index.setdefault(key, {"read_point": "UI_POINT_NONE",
                                         "write_point": "UI_POINT_NONE"})
        field = "write_point" if item.get("usage") == "写入" else "read_point"
        value = point_symbol(item.get("address"))
        if binding[field] != "UI_POINT_NONE" and binding[field] != value:
            raise ValueError("Multiple %s bindings for %r" % (field, key))
        binding[field] = value
    return index


def ensure_parent(path):
    parent = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(parent):
        os.makedirs(parent)


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def child_text(element, name):
    for child in element:
        if local_name(child.tag) == name:
            return (child.text or "").strip()
    return ""


def c_string(value):
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return '"{0}"'.format(value)


def first_label(widget, language):
    fallback = {
        "侧刷\r\n设置": "Side Brush\nSetting", "小刷\r\n设置": "Small Brush\nSetting",
        "高级设置": "Advanced Setting",
    }
    chinese = widget.get("texts", {}).get("1", [])
    if language == "2" and chinese and chinese[0] in fallback:
        return fallback[chinese[0]]
    values = widget.get("texts", {}).get(language, [])
    if language == "3" and chinese and chinese[0] in SPANISH_LABELS:
        values = [SPANISH_LABELS[chinese[0]]]
    if not values and language == "3" and chinese:
        translated = SPANISH_LABELS.get(chinese[0], "")
        day_match = re.match(r"^(\d{1,2})日$", chinese[0])
        if translated:
            values = [translated]
        elif day_match:
            values = ["Día %s" % day_match.group(1)]
    if not values and language == "2":
        values = []
        for value in widget.get("texts", {}).get("1", []):
            try:
                value.encode("ascii")
                values.append(value)
            except UnicodeEncodeError:
                pass
    return values[0] if values else ""


def window_action_for(widget, known_uuids):
    for action in widget.get("actions", []):
        target = action.get("Window", "")
        if not target:
            continue
        function = action.get("FuncType", "")
        if function == "Close":
            return "UI_ACTION_CLOSE", ""
        if function == "ControlBar":
            return "UI_ACTION_CONTROL_BAR", ""
        if target not in known_uuids:
            return "UI_ACTION_NONE", ""
        if function == "Popup":
            return "UI_ACTION_POPUP", target
        return "UI_ACTION_NAVIGATE", target
    return "UI_ACTION_NONE", ""


def target_for(widget, known_uuids):
    return window_action_for(widget, known_uuids)[1]


def label_states_for(widget, generated, screen_name):
    """Generate only changing labels for a mainboard bit feedback binding."""
    if not generated["read_point"].startswith("MB_COIL_"):
        return []
    states = dict((state["id"], state) for state in widget.get("tag_states", []))
    if 0 not in states or 1 not in states:
        return []
    if states[0].get("languages", {}) == states[1].get("languages", {}):
        return []
    result = []
    for state_id in (0, 1):
        languages = states[state_id].get("languages", {})
        texts = dict((key, [value["text"]]) for key, value in languages.items())
        value = {"state_id": state_id}
        for key, suffix in (("1", "zh"), ("2", "en"), ("3", "es")):
            language = languages.get(key, {})
            text = first_label({"texts": texts}, key)
            if state_id == 0 and language.get("text"):
                text = generated["label_" + suffix]
            if (screen_name == "其他设置" and widget.get("component_id") == "7" and
                    state_id == 1 and key == "3"):
                text = "Con barrera"
            if (screen_name == "主界面" and widget.get("component_id") == "16" and
                    state_id == 1 and key in ("2", "3")):
                text = "Mirror\nbypass" if key == "2" else "Evitar espejo\nretrovisor"
            english_states = OPERATION_ENGLISH_STATES.get(screen_name, {}).get(
                str(widget.get("component_id", "")))
            if key == "2" and english_states is not None:
                text = english_states[state_id]
            value["text_" + suffix] = text
            value["color_" + suffix] = language.get("text_rgb", 0xFFFFFF)
            value["alpha_" + suffix] = language.get("text_alpha", 255)
        result.append(value)
    return result


def selected_widgets(screen, known_uuids, bindings=None):
    values = []
    bindings = bindings or {}
    for widget in screen["widgets"]:
        position = widget.get("position")
        if not position:
            continue
        x = int(round(position["x"]))
        y = int(round(position["y"]))
        width = int(round(position["width"]))
        height = int(round(position["height"]))
        if width <= 0 or height <= 0 or x >= 1024 or y >= 600 or x + width <= 0 or y + height <= 0:
            continue
        widget_type = widget["type"]
        window_action, target = window_action_for(widget, known_uuids)
        label_zh = first_label(widget, "1")
        label_en = first_label(widget, "2")
        label_es = first_label(widget, "3")
        target_titles = known_uuids.get(target, ("", "", ""))
        asset = "UI_ASSET_NONE"
        if widget_type == "SwitchInfo":
            asset = VEHICLE_ASSETS_BY_COMPONENT.get(widget.get("component_id", ""), "UI_ASSET_NONE") \
                    if screen["name"] == "车型选择" else "UI_ASSET_NONE"
            kind = "UI_WIDGET_IMAGE_BUTTON" if asset != "UI_ASSET_NONE" else "UI_WIDGET_BUTTON"
            if not label_zh:
                label_zh = target_titles[0]
            if not label_en:
                label_en = target_titles[1]
            if not label_es:
                label_es = target_titles[2]
        elif widget_type == "NumericCharInfo":
            kind = "UI_WIDGET_VALUE"
            label_zh = label_zh or "0"
            label_en = label_en or "0"
            label_es = label_es or label_en
        elif widget_type in STRUCTURAL_WIDGET_KINDS:
            kind = STRUCTURAL_WIDGET_KINDS[widget_type]
        elif label_zh or label_en or label_es:
            kind = "UI_WIDGET_TEXT"
        elif target:
            kind = "UI_WIDGET_BUTTON"
            label_zh, label_en, label_es = target_titles
        else:
            continue
        binding = bindings.get(
            (screen["name"], str(widget.get("component_id", "")), widget_type),
            {"read_point": "UI_POINT_NONE", "write_point": "UI_POINT_NONE"},
        )
        is_structural = widget_type in STRUCTURAL_WIDGET_KINDS
        image_digest = widget.get("image_sha256", "")
        style = widget.get("style", {})
        source_asset = ("UI_FSTUDIO_ASSET_%s" % image_digest[:16].upper()
                        if image_digest else "UI_FSTUDIO_ASSET_NONE")
        graph_asset = widget.get("graph_asset", {})
        graph_off_digest = graph_asset.get("off_sha256", "")
        graph_on_digest = graph_asset.get("on_sha256", "")
        graph_asset_off = ("UI_FSTUDIO_ASSET_%s" % graph_off_digest[:16].upper()
                           if graph_off_digest else "UI_FSTUDIO_ASSET_NONE")
        graph_asset_on = ("UI_FSTUDIO_ASSET_%s" % graph_on_digest[:16].upper()
                          if graph_on_digest else graph_asset_off)
        preserve_blank_label = is_structural or graph_asset_off != "UI_FSTUDIO_ASSET_NONE"
        input_info = widget.get("input", {})
        input_kind = {
            "numeric": "UI_INPUT_NUMERIC",
            "text": "UI_INPUT_TEXT",
        }.get(input_info.get("kind"), "UI_INPUT_NONE")
        if (screen["uuid"] == "7829bd7e-090e-44b6-acc4-034e9ec67f88" and
                widget_type == "NumericCharInfo" and str(widget.get("component_id")) == "8" and
                input_kind == "UI_INPUT_TEXT" and str(input_info.get("register_id")) == "65792" and
                str(input_info.get("address")) == "10110"):
            input_kind = "UI_INPUT_LOCK_PASSWORD"
            label_zh, label_en, label_es = "修改", "Change", "Cambiar"
        generated_datetime_mode = {
            "date": "UI_DATETIME_DATE",
            "time": "UI_DATETIME_TIME",
        }.get(widget.get("datetime_mode"), "UI_DATETIME_NONE")
        alarm_view = widget.get("alarm_view", {})
        generated_alarm_view_mode = {
            "marquee": "UI_ALARM_VIEW_MARQUEE",
            "history": "UI_ALARM_VIEW_HISTORY",
            "latest": "UI_ALARM_VIEW_LATEST",
            "statistics": "UI_ALARM_VIEW_STATISTICS",
        }.get(alarm_view.get("category"), "UI_ALARM_VIEW_NONE")
        alarm_columns = sum(ALARM_ITEM_BITS.get(item, 0)
                            for item in alarm_view.get("visible_items", []))
        values.append({
            "kind": kind,
            "label_zh": label_zh or ("" if preserve_blank_label else "—"),
            "label_en": label_en or ("" if preserve_blank_label else "-"),
            "label_es": label_es or label_en or ("" if preserve_blank_label else "-"),
            "x": x, "y": y, "width": width, "height": height,
            "z_index": int(widget.get("z_index", 0) or 0),
            "component_id": widget.get("component_id", ""),
            "source_type": widget_type, "target_uuid": target,
            "action": window_action, "asset": asset, "source_asset": source_asset,
            "graph_asset_off": graph_asset_off, "graph_asset_on": graph_asset_on,
            "graph_fill": 1 if graph_asset.get("name") in ("状态标志图",) else 0,
            "read_point": binding["read_point"], "write_point": binding["write_point"],
            "required_level": int(widget.get("min_enable_level", 0) or 0),
            "controls_user_level": 1 if widget.get("controls_user_level") else 0,
            "auto_password_prompt": 1 if widget.get("auto_password_prompt") else 0,
            "background_rgb": int(style.get("background_rgb", 0)),
            "background_alpha": int(style.get("background_alpha", 0)),
            "border_rgb": int(style.get("border_rgb", 0)),
            "border_alpha": int(style.get("border_alpha", 0)),
            "text_rgb": int(style.get("text_rgb", 0xFFFFFF)),
            "text_alpha": int(style.get("text_alpha", 255)),
            "border_width": int(style.get("border_width", 0)),
            "font_size": int(style.get("font_size", 16)),
            "input_kind": input_kind,
            "input_max_length": int(input_info.get("max_length", 0) or 0),
            "input_register_id": int(input_info.get("register_id", 0) or 0),
            "input_address": int(input_info.get("address", 0) or 0),
            "input_min": integer(input_info.get("min_value")),
            "input_max": integer(input_info.get("max_value")),
            "input_has_range": 1 if input_info.get("has_range") else 0,
            "datetime_mode": generated_datetime_mode,
            "min_press_ms": int(widget.get("min_press_time", 0) or 0) * 100,
            "alarm_view_mode": generated_alarm_view_mode,
            "alarm_columns": alarm_columns,
            "alarm_show_title": 1 if alarm_view.get("show_title") else 0,
            "alarm_sort_descending": 1 if alarm_view.get("sort") == "Descending" else 0,
            "control_actions": [control_action_for(action, known_uuids)
                                for action in widget.get("actions", [])],
            "conditions": [condition_for(condition)
                           for condition in widget.get("conditions", [])],
            "display_conditions": [condition_for(condition)
                                   for condition in widget.get("display_conditions", [])],
            "operate_conditions": [condition_for(condition)
                                   for condition in widget.get("operate_conditions", [])],
            "source_uuid": widget.get("id", "") or "",
            "source_widget": widget,
        })
    if screen["name"] == "参数设定":
        for item in values:
            layout = PARAMETER_SCREEN_LAYOUT.get(
                (item["source_type"], str(item["component_id"])))
            if layout is not None:
                item["x"], item["y"], item["width"], item["height"] = layout
            if (item["source_type"], str(item["component_id"])) == \
                    ("StaticTextInfo", "5") and not item["label_en"]:
                item["label_en"] = "Screen lock password"
            if (item["source_type"], str(item["component_id"])) == ("SwitchInfo", "13"):
                # The source uses a non-breaking space missing from the device font.
                item["label_es"] = item["label_es"].replace("\u00a0", " ")
    elif screen["name"] == "排水设置":
        for item in values:
            key = (item["source_type"], str(item["component_id"]))
            layout = DRAINAGE_SCREEN_LAYOUT.get(key)
            if layout is not None:
                item["x"], item["y"], item["width"], item["height"] = layout
            labels = DRAINAGE_SCREEN_LABELS.get(key)
            if labels is not None:
                item["label_zh"], item["label_en"], item["label_es"] = labels
    elif screen["uuid"] == "c5c9a9e2-f453-4568-b611-242d6f281ba4":
        # Keep the original actions and feedback while making home labels fit.
        translations = {
            "9": ("Top brush\nup", "Subir cepillo\nsuperior"),
            "10": ("Top brush\ndown", "Bajar cepillo\nsuperior"),
            "13": ("Side brush\nopen", "Abrir cepillo\nlateral"),
            "14": ("Small brush\nopen", "Abrir cepillo\npequeño"),
            "16": ("Mirror\nbypass", "Evitar espejo\nretrovisor"),
            "15": ("Maintenance", "Mantenimiento"),
            "31": ("Model", "Modelo"),
            "32": ("Counts", "Contador"),
            "23": ("Hold to lock", "Mantener para bloquear"),
        }
        for item in values:
            component = str(item["component_id"])
            if item["source_type"] == "SwitchInfo" and component in translations:
                item["label_en"], item["label_es"] = translations[component]
            if item["source_type"] == "StaticTextInfo" and component == "1":
                item["x"], item["width"] = 13, 135
                item["label_en"] = "Travel pulse"
    elif screen["uuid"] == "8a914e90-1fa5-4637-a037-dc2ae066c390":
        # The original English daily labels are empty and its summary labels
        # overlap their values. Keep the source positions and other languages.
        headings = {"1": "Total:", "2": "Today:", "3": "This month:",
                    "35": "This year:"}
        for item in values:
            if item["source_type"] != "StaticTextInfo":
                continue
            component = str(item["component_id"])
            if component in headings:
                item["label_en"] = headings[component]
            else:
                match = re.match(r"^(\d{1,2})日$", item["label_zh"])
                if match and not item["label_en"]:
                    day = int(match.group(1))
                    if 1 <= day <= 31:
                        suffix = "th" if 11 <= day % 100 <= 13 else {
                            1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
                        item["label_en"] = "%d%s" % (day, suffix)
    elif screen["name"] in SCREEN_LAYOUT_OVERRIDES:
        screen_layout = SCREEN_LAYOUT_OVERRIDES[screen["name"]]
        screen_labels = SCREEN_LABEL_OVERRIDES.get(screen["name"], {})
        for item in values:
            key = (item["source_type"], str(item["component_id"]))
            layout = screen_layout.get(key)
            if layout is not None:
                item["x"], item["y"], item["width"], item["height"] = layout
            labels = screen_labels.get(key)
            if labels is not None:
                item["label_zh"], item["label_en"], item["label_es"] = labels
    english_labels = OPERATION_ENGLISH.get(screen["name"], {})
    setting_labels = SETTING_ENGLISH_LABELS.get(screen["name"], {})
    return_button = None
    if screen["name"] == "高级设置":
        return_button = next((item for item in values
                              if item["source_type"] == "SwitchInfo" and item["component_id"] == "4"), None)
    for item in values:
        key = (item["source_type"], str(item["component_id"]))
        if key in english_labels:
            item["label_en"] = english_labels[key]
        if key in setting_labels:
            item["label_en"] = setting_labels[key]
        if screen["name"] == "高级设置" and key in (
                ("StaticTextInfo", "2"), ("StaticTextInfo", "3"), ("StaticTextInfo", "4")):
            # Chinese and Spanish use the existing CJK font; this size keeps
            # the full English date labels inside their original fields.
            item["font_size"] = 14
        if screen["name"] == "高级设置" and key == ("SwitchInfo", "2") and return_button:
            # The original button image contains Chinese text. Reuse the
            # existing text-free button artwork and keep its control binding.
            item["graph_asset_off"] = return_button["graph_asset_off"]
            item["graph_asset_on"] = return_button["graph_asset_on"]
            item["graph_fill"] = return_button["graph_fill"]
            item["label_zh"], item["label_en"], item["label_es"] = "排水", "Drain", "Drenar"
            item["text_rgb"] = 0xFFFFFF
            item["font_size"] = 18
        if screen["name"] in OPERATION_ENGLISH and item["source_type"] == "SwitchInfo" and key in english_labels:
            item["font_size"] = 18
        item["label_states"] = label_states_for(item.pop("source_widget"), item, screen["name"])
    values.sort(key=lambda item: item["z_index"])
    return values


def descendant_texts(element, name):
    return [
        (item.text or "").strip()
        for item in element.iter()
        if local_name(item.tag) == name and (item.text or "").strip()
    ]


def first_descendant_text(element, name, default=""):
    values = descendant_texts(element, name)
    return values[0] if values else default


def normalize_alarm_text(value):
    return "" if not value or value.upper() == "NULL" else value


def alarm_history_limit(project_dir):
    path = os.path.join(project_dir, "HMI", "System", "AlertAndEventConfigInfo.cfg")
    root = ET.parse(path).getroot()
    for element in root.iter():
        if local_name(element.tag) in ("HisDataSaveSet", "HistoryDataSaveInfo"):
            value = first_descendant_text(element, "MaxItems")
            if value:
                return max(1, integer(value, 1000))
    return 1000


def alarm_records(project_dir):
    """Extract alarms by their bound address; XML order is not address order."""
    path = os.path.join(project_dir, "HMI", "System", "AlertAndEventConfigInfo.cfg")
    root = ET.parse(path).getroot()
    values = []
    seen = set()

    for item in root.iter():
        if local_name(item.tag) != "AlertAndEventItem":
            continue

        labels = {}
        for label in item.iter():
            if local_name(label.tag) == "LableTextInfo":
                labels[child_text(label, "Key")] = child_text(label, "Value")

        logical_addr = ""
        area = ""
        main_addr = 0
        for abbreviation in descendant_texts(item, "Abbreviation"):
            match = ALARM_ADDRESS_RE.match(abbreviation)
            if match:
                area = match.group(1).upper()
                main_addr = int(match.group(2))
                logical_addr = "%s%d" % (area, main_addr)
                break
        if not logical_addr:
            raise ValueError("Alarm item has no external 0X/4X address")

        station = int(first_descendant_text(item, "StationNO", "1"))
        key = (station, area, main_addr)
        if key in seen:
            raise ValueError("Duplicate alarm address: station=%d %s" % (station, logical_addr))
        seen.add(key)

        values.append({
            "logical_addr": logical_addr,
            "area": area,
            "main_addr": main_addr,
            "station": station,
            "trigger_value": int(first_descendant_text(item, "Constant", "1")),
            "source_duration": int(first_descendant_text(item, "Duration", "0")),
            "buzzer": first_descendant_text(item, "IsBuzzer", "false").lower() == "true",
            "text_zh": normalize_alarm_text(labels.get("1", "")),
            "text_en": normalize_alarm_text(labels.get("2", "")),
            "text_es": normalize_alarm_text(labels.get("3", "")),
        })

    values.sort(key=lambda item: (item["station"], 0 if item["area"] == "0X" else 1,
                                  item["main_addr"]))
    return values


def generate_header(path, history_limit=1000):
    content = """#ifndef WASH_GENERATED_SCREENS_H
#define WASH_GENERATED_SCREENS_H

#include <stddef.h>
#include <stdint.h>

#include "protocol/modbus_points.h"
#include "protocol/modbus_types.h"
#include "fstudio_assets.h"
#include "vehicle_assets.h"

#define UI_POINT_NONE (-1)
#define UI_GENERATED_ALARM_HISTORY_LIMIT __ALARM_HISTORY_LIMIT__U

typedef enum {
    UI_ACTION_NONE,
    UI_ACTION_NAVIGATE,
    UI_ACTION_POPUP,
    UI_ACTION_CLOSE,
    UI_ACTION_CONTROL_BAR,
} ui_generated_action_t;

typedef enum {
    UI_CONTROL_ACTION_NONE,
    UI_CONTROL_ACTION_NAVIGATE,
    UI_CONTROL_ACTION_POPUP,
    UI_CONTROL_ACTION_CLOSE,
    UI_CONTROL_ACTION_CONTROL_BAR,
    UI_CONTROL_ACTION_MODBUS_BIT,
    UI_CONTROL_ACTION_LOCAL_BIT,
    UI_CONTROL_ACTION_LOCAL_WORD,
    UI_CONTROL_ACTION_FLINK_BIT,
    UI_CONTROL_ACTION_FLINK_WORD,
    UI_CONTROL_ACTION_DATA_TRANSFER,
    UI_CONTROL_ACTION_KEYBOARD,
    UI_CONTROL_ACTION_SYSTEM,
    UI_CONTROL_ACTION_SCREEN_NAVIGATE,
} ui_control_action_kind_t;

typedef enum {
    UI_ACTION_EVENT_CLICK,
    UI_ACTION_EVENT_SCREEN_ENTER,
    UI_ACTION_EVENT_SCREEN_QUIT,
    UI_ACTION_EVENT_SLIDE_LEFT,
    UI_ACTION_EVENT_SLIDE_RIGHT,
} ui_control_action_event_t;

typedef enum {
    UI_ACTION_OP_NONE,
    UI_ACTION_OP_ON,
    UI_ACTION_OP_OFF,
    UI_ACTION_OP_TOGGLE,
    UI_ACTION_OP_RESET,
    UI_ACTION_OP_ON_PULSE,
    UI_ACTION_OP_OFF_PULSE,
    UI_ACTION_OP_CONSTANT,
    UI_ACTION_OP_COPY,
    UI_ACTION_OP_UNICODE,
    UI_ACTION_OP_BACKSPACE,
    UI_ACTION_OP_CLEAR,
    UI_ACTION_OP_IMPORT_EXPORT,
    UI_ACTION_OP_LANGUAGE_NEXT,
} ui_control_action_operation_t;

typedef struct {
    const char *argument;
    uint32_t address;
    uint32_t address2;
    uint32_t register_id;
    uint32_t register_id2;
    int32_t value;
    int16_t point_id;
    uint16_t pulse_ms;
    uint8_t kind;
    uint8_t event;
    uint8_t operation;
} ui_generated_control_action_t;

typedef enum {
    UI_CONDITION_SOURCE_DISABLED,
    UI_CONDITION_SOURCE_LOCAL,
} ui_condition_source_t;

typedef enum {
    UI_CONDITION_NONE,
    UI_CONDITION_EQUAL,
    UI_CONDITION_GREATER_OR_EQUAL,
} ui_condition_comparator_t;

typedef enum {
    UI_CONDITION_AND,
    UI_CONDITION_OR,
} ui_condition_relation_t;

typedef struct {
    uint32_t register_id;
    uint32_t address;
    int32_t expected_a;
    int32_t expected_b;
    uint8_t source;
    uint8_t comparator_a;
    uint8_t comparator_b;
    uint8_t relation;
    uint8_t within_relation;
} ui_generated_condition_t;

typedef struct {
    const char *text_zh;
    const char *text_en;
    const char *text_es;
    uint32_t color_zh;
    uint32_t color_en;
    uint32_t color_es;
    uint8_t alpha_zh;
    uint8_t alpha_en;
    uint8_t alpha_es;
    uint16_t state_id;
} ui_generated_label_state_t;

typedef enum {
    UI_DATETIME_NONE,
    UI_DATETIME_DATE,
    UI_DATETIME_TIME,
} ui_generated_datetime_mode_t;

typedef enum {
    UI_INPUT_NONE,
    UI_INPUT_NUMERIC,
    UI_INPUT_TEXT,
    UI_INPUT_LOCK_PASSWORD,
} ui_generated_input_kind_t;

typedef enum {
    UI_ALARM_VIEW_NONE,
    UI_ALARM_VIEW_MARQUEE,
    UI_ALARM_VIEW_HISTORY,
    UI_ALARM_VIEW_LATEST,
    UI_ALARM_VIEW_STATISTICS,
} ui_generated_alarm_view_mode_t;

typedef enum {
    UI_WIDGET_TEXT,
    UI_WIDGET_BUTTON,
    UI_WIDGET_VALUE,
    UI_WIDGET_IMAGE_BUTTON,
    UI_WIDGET_RECTANGLE,
    UI_WIDGET_IMAGE,
    UI_WIDGET_GROUP,
    UI_WIDGET_LINE,
    UI_WIDGET_DATETIME,
    UI_WIDGET_ALARM_VIEW,
    UI_WIDGET_FILE_BROWSER,
    UI_WIDGET_TOUCH_SOURCE,
    UI_WIDGET_USER_BROWSER,
    UI_WIDGET_SELECTOR,
    UI_WIDGET_POPUP_TRIGGER,
} ui_generated_widget_kind_t;

typedef struct {
    const char *label_zh;
    const char *label_en;
    const char *label_es;
    int16_t x;
    int16_t y;
    int16_t width;
    int16_t height;
    const char *component_id;
    const char *target_uuid;
    int16_t read_point_id;
    int16_t write_point_id;
    uint8_t required_level;
    uint8_t controls_user_level;
    uint8_t auto_password_prompt;
    uint8_t kind;
    uint8_t action;
    uint8_t asset;
    uint8_t source_asset;
    uint8_t graph_asset_off;
    uint8_t graph_asset_on;
    uint8_t graph_fill;
    uint32_t background_rgb;
    uint32_t border_rgb;
    uint32_t text_rgb;
    uint8_t background_alpha;
    uint8_t border_alpha;
    uint8_t text_alpha;
    uint8_t border_width;
    uint8_t font_size;
    uint16_t control_action_start;
    uint16_t control_action_count;
    uint16_t condition_start;
    uint16_t condition_count;
    uint8_t input_kind;
    uint8_t input_max_length;
    uint32_t input_register_id;
    uint32_t input_address;
    int32_t input_min;
    int32_t input_max;
    uint8_t input_has_range;
    uint8_t datetime_mode;
    uint16_t min_press_ms;
    uint16_t alarm_columns;
    uint8_t alarm_view_mode;
    uint8_t alarm_show_title;
    uint8_t alarm_sort_descending;
    uint16_t label_state_start;
    uint8_t label_state_count;
    uint16_t display_condition_start;
    uint16_t display_condition_count;
    uint16_t operate_condition_start;
    uint16_t operate_condition_count;
    const char *source_uuid;
} ui_generated_widget_t;

typedef struct {
    const char *title_zh;
    const char *title_en;
    const char *title_es;
    const char *uuid;
    const char *category;
    int32_t numeric_id;
    const ui_generated_widget_t *widgets;
    size_t widget_count;
    const int16_t *read_points;
    size_t read_point_count;
    uint16_t control_action_start;
    uint16_t control_action_count;
    uint16_t width;
    uint16_t height;
    uint32_t background_rgb;
} ui_generated_screen_t;

typedef struct {
    const char *logical_addr;
    const char *text_zh;
    const char *text_en;
    const char *text_es;
    uint16_t main_addr;
    uint16_t trigger_value;
    uint16_t source_duration;
    uint8_t station;
    uint8_t area;
    uint8_t buzzer;
} ui_generated_alarm_t;

extern const ui_generated_control_action_t ui_generated_control_actions[];
extern const size_t ui_generated_control_action_count;
extern const ui_generated_condition_t ui_generated_conditions[];
extern const size_t ui_generated_condition_count;
extern const ui_generated_label_state_t ui_generated_label_states[];
extern const size_t ui_generated_label_state_count;
extern const ui_generated_screen_t ui_generated_screens[];
extern const size_t ui_generated_screen_count;
extern const ui_generated_alarm_t ui_generated_alarms[];
extern const size_t ui_generated_alarm_count;

#endif
"""
    content = content.replace("__ALARM_HISTORY_LIMIT__", str(int(history_limit)))
    ensure_parent(path)
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(content)


def generate_source(path, screens, alarms, bindings=None):
    known = dict(
        (screen["uuid"],
         (screen["name"],
          ENGLISH_TITLES.get(screen["name"], screen["name"]),
          SPANISH_TITLES.get(screen["name"], screen["name"])))
        for screen in screens
    )
    lines = ['#include "generated_screens.h"', ""]
    symbols = []
    counts = []
    read_symbols = []
    read_counts = []
    control_actions = []
    conditions = []
    label_states = []
    screen_action_ranges = []
    for index, screen in enumerate(screens):
        widgets = selected_widgets(screen, known, bindings)
        for widget in widgets:
            widget["control_action_start"] = len(control_actions)
            control_actions.extend(widget["control_actions"])
            widget["control_action_count"] = len(widget["control_actions"])
            widget["condition_start"] = len(conditions)
            conditions.extend(widget["conditions"])
            widget["condition_count"] = len(widget["conditions"])
            for scope in ("display", "operate"):
                widget[scope + "_condition_start"] = len(conditions)
                conditions.extend(widget[scope + "_conditions"])
                widget[scope + "_condition_count"] = len(widget[scope + "_conditions"])
            widget["label_state_start"] = len(label_states)
            label_states.extend(widget["label_states"])
            widget["label_state_count"] = len(widget["label_states"])
        screen_action_start = len(control_actions)
        screen_actions = [control_action_for(action, known)
                          for action in screen.get("actions", [])]
        control_actions.extend(screen_actions)
        screen_action_ranges.append((screen_action_start, len(screen_actions)))
        symbol = "screen_{0}_widgets".format(index)
        read_points = []
        for widget in widgets:
            point = widget["read_point"]
            if point != "UI_POINT_NONE" and point not in read_points:
                read_points.append(point)
        read_symbol = "screen_{0}_read_points".format(index)
        symbols.append(symbol if widgets else "NULL")
        counts.append(len(widgets))
        read_symbols.append(read_symbol if read_points else "NULL")
        read_counts.append(len(read_points))
        if not widgets:
            continue
        lines.append("static const ui_generated_widget_t {0}[] = {{".format(symbol))
        for widget in widgets:
            lines.append(designated([
                ("label_zh", c_string(widget["label_zh"])),
                ("label_en", c_string(widget["label_en"])),
                ("label_es", c_string(widget["label_es"])),
                ("x", widget["x"]), ("y", widget["y"]),
                ("width", widget["width"]), ("height", widget["height"]),
                ("component_id", c_string(widget["component_id"])),
                ("target_uuid", c_string(widget["target_uuid"])),
                ("read_point_id", widget["read_point"]),
                ("write_point_id", widget["write_point"]),
                ("required_level", widget["required_level"]),
                ("controls_user_level", widget["controls_user_level"]),
                ("auto_password_prompt", widget["auto_password_prompt"]),
                ("kind", widget["kind"]), ("action", widget["action"]),
                ("asset", widget["asset"]), ("source_asset", widget["source_asset"]),
                ("graph_asset_off", widget["graph_asset_off"]),
                ("graph_asset_on", widget["graph_asset_on"]),
                ("graph_fill", widget["graph_fill"]),
                ("background_rgb", widget["background_rgb"]),
                ("border_rgb", widget["border_rgb"]),
                ("text_rgb", widget["text_rgb"]),
                ("background_alpha", widget["background_alpha"]),
                ("border_alpha", widget["border_alpha"]),
                ("text_alpha", widget["text_alpha"]),
                ("border_width", widget["border_width"]),
                ("font_size", widget["font_size"]),
                ("control_action_start", widget["control_action_start"]),
                ("control_action_count", widget["control_action_count"]),
                ("condition_start", widget["condition_start"]),
                ("condition_count", widget["condition_count"]),
                ("input_kind", widget["input_kind"]),
                ("input_max_length", widget["input_max_length"]),
                ("input_register_id", widget["input_register_id"]),
                ("input_address", widget["input_address"]),
                ("input_min", widget["input_min"]), ("input_max", widget["input_max"]),
                ("input_has_range", widget["input_has_range"]),
                ("datetime_mode", widget["datetime_mode"]),
                ("min_press_ms", widget["min_press_ms"]),
                ("alarm_columns", widget["alarm_columns"]),
                ("alarm_view_mode", widget["alarm_view_mode"]),
                ("alarm_show_title", widget["alarm_show_title"]),
                ("alarm_sort_descending", widget["alarm_sort_descending"]),
                ("label_state_start", widget["label_state_start"]),
                ("label_state_count", widget["label_state_count"]),
                ("display_condition_start", widget["display_condition_start"]),
                ("display_condition_count", widget["display_condition_count"]),
                ("operate_condition_start", widget["operate_condition_start"]),
                ("operate_condition_count", widget["operate_condition_count"]),
                ("source_uuid", c_string(widget["source_uuid"])),
            ]))
        lines.extend(["};", ""])
        if read_points:
            lines.append("static const int16_t {0}[] = {{".format(read_symbol))
            for point in read_points:
                lines.append("    {0},".format(point))
            lines.extend(["};", ""])

    lines.append("const ui_generated_control_action_t ui_generated_control_actions[] = {")
    for action in control_actions:
        lines.append(designated([
            ("argument", c_string(action["argument"])),
            ("address", action["address"]), ("address2", action["address2"]),
            ("register_id", action["register_id"]),
            ("register_id2", action["register_id2"]),
            ("value", action["value"]), ("point_id", action["point"]),
            ("pulse_ms", action["pulse_ms"]), ("kind", action["kind"]),
            ("event", action["event"]), ("operation", action["operation"]),
        ]))
    lines.extend([
        "};",
        "const size_t ui_generated_control_action_count = sizeof(ui_generated_control_actions) / sizeof(ui_generated_control_actions[0]);",
        "",
    ])

    lines.append("const ui_generated_condition_t ui_generated_conditions[] = {")
    for condition in conditions:
        lines.append(designated([
            ("register_id", condition["register_id"]),
            ("address", condition["address"]),
            ("expected_a", condition["expected_a"]),
            ("expected_b", condition["expected_b"]),
            ("source", condition["source"]),
            ("comparator_a", condition["comparator_a"]),
            ("comparator_b", condition["comparator_b"]),
            ("relation", condition["relation"]),
            ("within_relation", condition["within_relation"]),
        ]))
    lines.extend([
        "};",
        "const size_t ui_generated_condition_count = sizeof(ui_generated_conditions) / sizeof(ui_generated_conditions[0]);",
        "",
    ])

    lines.append("const ui_generated_label_state_t ui_generated_label_states[] = {")
    for state in label_states:
        lines.append(designated([
            ("text_zh", c_string(state["text_zh"])),
            ("text_en", c_string(state["text_en"])),
            ("text_es", c_string(state["text_es"])),
            ("color_zh", state["color_zh"]), ("color_en", state["color_en"]),
            ("color_es", state["color_es"]),
            ("alpha_zh", state["alpha_zh"]), ("alpha_en", state["alpha_en"]),
            ("alpha_es", state["alpha_es"]), ("state_id", state["state_id"]),
        ]))
    lines.extend([
        "};",
        "const size_t ui_generated_label_state_count = sizeof(ui_generated_label_states) / sizeof(ui_generated_label_states[0]);",
        "",
    ])

    lines.append("const ui_generated_screen_t ui_generated_screens[] = {")
    for index, screen in enumerate(screens):
        title = ENGLISH_TITLES.get(screen["name"], "FStudio Screen {0}".format(screen["numeric_id"]))
        title_es = SPANISH_TITLES.get(screen["name"], title)
        count = "sizeof({0}) / sizeof({0}[0])".format(symbols[index]) if counts[index] else "0"
        read_count = "sizeof({0}) / sizeof({0}[0])".format(read_symbols[index]) if read_counts[index] else "0"
        action_start, action_count = screen_action_ranges[index]
        runtime_width, runtime_height = RUNTIME_SCREEN_SIZES.get(
            screen["name"],
            (int(round(screen.get("width", 1024))),
             int(round(screen.get("height", 600)))))
        lines.append(designated([
            ("title_zh", c_string(screen["name"])), ("title_en", c_string(title)),
            ("title_es", c_string(title_es)), ("uuid", c_string(screen["uuid"])),
            ("category", c_string(screen["category"])),
            ("numeric_id", int(screen["numeric_id"] or 0)),
            ("widgets", symbols[index]), ("widget_count", count),
            ("read_points", read_symbols[index]), ("read_point_count", read_count),
            ("control_action_start", action_start),
            ("control_action_count", action_count),
            ("width", runtime_width), ("height", runtime_height),
            ("background_rgb", int(screen.get("background", 0x06377D))),
        ]))
    lines.extend(["};", "const size_t ui_generated_screen_count = sizeof(ui_generated_screens) / sizeof(ui_generated_screens[0]);", ""])

    lines.append("const ui_generated_alarm_t ui_generated_alarms[] = {")
    for alarm in alarms:
        area = "MB_AREA_COIL" if alarm["area"] == "0X" else "MB_AREA_HOLDING"
        lines.append(designated([
            ("logical_addr", c_string(alarm["logical_addr"])),
            ("text_zh", c_string(alarm["text_zh"])),
            ("text_en", c_string(alarm["text_en"])),
            ("text_es", c_string(alarm["text_es"])),
            ("main_addr", alarm["main_addr"]),
            ("trigger_value", alarm["trigger_value"]),
            ("source_duration", alarm["source_duration"]),
            ("station", alarm["station"]), ("area", area),
            ("buzzer", 1 if alarm["buzzer"] else 0),
        ]))
    lines.extend([
        "};",
        "const size_t ui_generated_alarm_count = sizeof(ui_generated_alarms) / sizeof(ui_generated_alarms[0]);",
        "",
    ])
    ensure_parent(path)
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))
    return sum(counts)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model", nargs="?")
    parser.add_argument("project_dir", nargs="?")
    parser.add_argument("--profile")
    parser.add_argument("--header", default=None)
    parser.add_argument("--source", default=None)
    parser.add_argument(
        "--bindings",
        default=None,
        help="Detailed FStudio Modbus occurrence JSON",
    )
    parser.add_argument("--catalog-header", default=None)
    parser.add_argument("--catalog-source", default=None)
    parser.add_argument("--map-csv", default=None)
    args = parser.parse_args()
    config = product_profile.load(path=args.profile)
    for field, key in (("model", "model"), ("project_dir", "project"),
                       ("bindings", "bindings"), ("header", "ui_header"), ("source", "ui_source")):
        if getattr(args, field) is None:
            setattr(args, field, os.path.join(product_profile.ROOT, config["paths"][key]))
    with open(args.model, "r", encoding="utf-8") as stream:
        model = json.load(stream)
    screens = product_profile.filter_model(model, product_profile.excluded_screen_uuids(config))["screens"]
    project_dir = os.path.abspath(args.project_dir)
    alarms = alarm_records(project_dir)
    history_limit = alarm_history_limit(project_dir)
    bindings = load_binding_index(os.path.abspath(args.bindings))
    if bool(args.catalog_header) != bool(args.catalog_source):
        parser.error("--catalog-header and --catalog-source must be given together")
    if args.catalog_header:
        catalog_header, catalog_source = args.catalog_header, args.catalog_source
    else:
        catalog_header, catalog_source = wash_catalog_build.default_catalog_paths(args.header)
    known = dict(
        (screen["uuid"],
         (screen["name"],
          ENGLISH_TITLES.get(screen["name"], screen["name"]),
          SPANISH_TITLES.get(screen["name"], screen["name"])))
        for screen in screens
    )
    widgets_by_screen = [selected_widgets(screen, known, bindings) for screen in screens]
    screen_actions = [
        [control_action_for(action, known) for action in screen.get("actions", [])]
        for screen in screens
    ]
    profile_path = os.path.abspath(
        args.profile or os.path.join(product_profile.ROOT, product_profile.DEFAULT_PROFILE))
    profile_parent = os.path.dirname(profile_path)
    if os.path.basename(profile_parent) == "config":
        config_root = os.path.dirname(profile_parent)
    else:
        config_root = product_profile.ROOT
    map_csv = args.map_csv or os.path.join(config_root, config["paths"]["map_csv"])
    # Identity check runs before any generated file is written.
    catalog = wash_catalog_build.build_catalog(
        screens, widgets_by_screen, alarms,
        wash_catalog_build.load_writable_points(map_csv), screen_actions)
    generate_header(args.header, history_limit)
    total = generate_source(args.source, screens, alarms, bindings)
    operation_count = wash_catalog_build.emit_catalog(catalog, catalog_header, catalog_source)
    print("Generated {0} screens and {1} widgets".format(len(screens), total))
    print("Generated {0} and {1}".format(args.header, args.source))
    print("Generated {0} catalog operations in {1}".format(operation_count, catalog_source))


if __name__ == "__main__":
    main()
