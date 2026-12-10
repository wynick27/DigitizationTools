"""PaddleOCR-VL-1.8 request options (AI Studio layout-parsing API)."""
import math

DEFAULT_MODEL = "PaddleOCR-VL-1.8"

# key, Chinese label, type or choices. None always means server default.
OPTIONS = (
    ("useLayoutDetection", "版面分析", bool),
    ("useLayoutDeform", "页面几何形变矫正", bool),
    ("layoutDeformConfThresh", "矫正方向置信度阈值", float),
    ("layoutDeformMinRoll", "最小残余旋转角", float),
    ("layoutDeformMinShear", "最小剪切角", float),
    ("layoutDeformMinKeystone", "最小梯形畸变角", float),
    ("useSealRecognition", "印章识别", bool),
    ("useOcrForImageBlock", "图像块文字识别", bool),
    ("layoutThreshold", "版面区域过滤阈值", "threshold"),
    ("layoutNms", "去除重复或高度重叠框", bool),
    ("layoutUnclipRatio", "检测框扩张系数", "ratio"),
    ("layoutMergeBboxesMode", "重叠框过滤方式", "merge"),
    ("layoutShapeMode", "检测框形状", ("auto", "rect", "quad", "poly")),
    ("layoutSplitFormula", "独立公式拆分", bool),
    ("promptLabel", "关闭版面分析时的识别类型", ("ocr", "formula", "table", "chart")),
    ("formatBlockContent", "块内容格式化", bool),
    ("repetitionPenalty", "重复抑制强度", float),
    ("temperature", "识别温度", float),
    ("topP", "结果可信范围", float),
    ("minPixels", "最小图像像素数", int),
    ("maxPixels", "最大图像像素数", int),
    ("maxNewTokens", "最大生成 Token 数", int),
    ("mergeLayoutBlocks", "合并同类版面块", bool),
    ("markdownIgnoreLabels", "Markdown 忽略类别", list),
    ("vlmExtraArgs", "VLM 额外参数", dict),
    ("prettifyMarkdown", "Markdown 美化", bool),
    ("showFormulaNumber", "显示公式编号", bool),
    ("restructurePages", "重组请求内页面", bool),
    ("mergeTables", "重组时合并跨页表格", bool),
    ("relevelTitles", "重组时识别标题层级", bool),
    ("returnMarkdownImages", "返回 Markdown 图片", bool),
    ("outputFormats", "附加导出格式", list),
    ("visualize", "返回可视化结果图", bool),
)


def resolve_model(model):
    return DEFAULT_MODEL if not model or model == "PaddleOCR-VL-1.5" else model


def validate_options(options):
    for key, _label, kind in OPTIONS:
        value = options.get(key)
        if value is None:
            continue
        valid = True
        if kind is bool:
            valid = type(value) is bool
        elif kind in (int, float):
            valid = type(value) in ((int,) if kind is int else (int, float))
            valid = valid and math.isfinite(value) and value >= 0
            if kind is int or key == "repetitionPenalty":
                valid = valid and value > 0
            if key in ("topP", "layoutDeformConfThresh"):
                valid = valid and value <= 1
        elif kind in (list, dict):
            valid = isinstance(value, kind)
            if kind is list:
                valid = valid and all(isinstance(v, str) for v in value)
            if key == "outputFormats":
                valid = valid and all(v == "docx" for v in value)
        elif isinstance(kind, tuple):
            valid = value in kind
        else:
            values = list(value.values()) if isinstance(value, dict) else value if isinstance(value, list) else [value]
            if kind == "merge":
                valid = not isinstance(value, list) and all(v in ("large", "small", "union") for v in values)
            else:
                valid = (kind == "ratio" or not isinstance(value, list)) and bool(values)
                valid = valid and all(type(v) in (int, float) and math.isfinite(v)
                                      and (v > 0 if kind == "ratio" else 0 <= v <= 1) for v in values)
        if not valid:
            raise ValueError(key)
    if options.get("minPixels") is not None and options.get("maxPixels") is not None:
        if options["minPixels"] > options["maxPixels"]:
            raise ValueError("minPixels > maxPixels")
    if options.get("useLayoutDeform") and options.get("useLayoutDetection") is False:
        raise ValueError("useLayoutDeform / useLayoutDetection")


def build_optional_payload(config, model):
    payload = {key: bool(config.get(key, False)) for key in (
        "useDocOrientationClassify", "useDocUnwarping", "useChartRecognition",
    )}
    # Do not leak VL-1.8-only settings into other models.
    if resolve_model(model) == DEFAULT_MODEL:
        extra = {key: config[key] for key, _, _ in OPTIONS if config.get(key) is not None}
        validate_options(extra)
        payload.update(extra)
    return payload
