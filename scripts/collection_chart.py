"""从据吉查询结果生成可在 Agent 回复中展示的 PNG 柱状图。"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from colorsys import hls_to_rgb
from datetime import date, timedelta
from pathlib import Path
from textwrap import wrap
from typing import Any
from zlib import crc32

COLLECTION_STATUS_FIELD = "system.collection_status"
DEFAULT_COLOR = "#2563EB"
STATUS_COLORS = {
    "已提交": "#087F68",
    "待采集": "#9B570A",
    "被查重": "#7546B0",
    "图片不合规": "#BB3552",
    "已删除": "#5B6779",
    "已完成": "#087F68",
    "进行中": DEFAULT_COLOR,
    "待审核": "#9B570A",
    "已打回": "#BB3552",
    "未填写": "#6D7889",
}
STATUS_NAMES = {
    "submitted": "已提交",
    "pending": "待采集",
    "duplicate": "被查重",
    "invalid_image": "图片不合规",
    "deleted": "已删除",
    "completed": "已完成",
    "in_progress": "进行中",
    "pending_review": "待审核",
    "returned": "已打回",
}
CUSTOM_COLORS = (
    "#2563EB",
    "#A43D8A",
    "#17758A",
    "#6455AD",
    "#906B22",
    "#AD4E33",
    "#557522",
    "#3767A0",
    "#97385D",
    "#29705F",
    "#695743",
    "#63498A",
)


def status_key(value: Any) -> str:
    if type(value) not in (str, int, float, bool, type(None)) or (
        isinstance(value, float) and not math.isfinite(value)
    ):
        raise ValueError("状态值必须为文本、有限数字、布尔值或空值。")
    return json.dumps(value, ensure_ascii=False)


def status_name(value: Any) -> str:
    if value is None or value == "":
        return "未填写"
    return str(value)


def distinguish_names(names: dict[str, str]) -> dict[str, str]:
    counts = Counter(names.values())
    return {
        key: f"{name}（{key}）" if counts[name] > 1 else name
        for key, name in names.items()
    }


def status_colors(statuses: dict[str, Any], names: dict[str, str]) -> dict[str, str]:
    """优先保留系统状态色，以状态值为自定义状态分配颜色。"""
    preferred = {
        key: STATUS_COLORS.get(names[key])
        or STATUS_COLORS.get(STATUS_NAMES.get(value, status_name(value)))
        for key, value in statuses.items()
    }
    colors = {}
    used = set()
    for key, color in sorted(preferred.items()):
        if color and color not in used:
            colors[key] = color
            used.add(color)
    for key in sorted(statuses.keys() - colors.keys()):
        start = crc32(key.encode("utf-8")) % len(CUSTOM_COLORS)
        palette = CUSTOM_COLORS[start:] + CUSTOM_COLORS[:start]
        color = next(
            (candidate for candidate in palette if candidate not in used), None
        )
        hue = crc32(key.encode("utf-8")) / 2**32
        while color is None or color in used:
            hue = (hue + 0.61803398875) % 1
            channels = [round(channel * 255) for channel in hls_to_rgb(hue, 0.37, 0.60)]
            color = "#{:02X}{:02X}{:02X}".format(*channels)
        colors[key] = color
        used.add(color)
    return colors


def build_chart_data(records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """使用明确给出的类别和数值绘图，缺失数值交由调用方处理。"""
    data = []
    for item in records:
        if not isinstance(item, Mapping):
            raise ValueError("图表数据项必须包含 label 和 value。")
        label, value = item.get("label"), item.get("value")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("图表标签必须为非空字符串。")
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("图表数值必须为非负有限数字。")
        row = {"label": label, "value": value}
        if "status" in item:
            status_key(item["status"])
            name = item.get("status_label", status_name(item["status"]))
            if not isinstance(name, str) or not name.strip():
                raise ValueError("状态标签必须为非空字符串。")
            row.update(status=item["status"], status_label=name)
        data.append(row)
    if any("status" in row for row in data) and any(
        "status" not in row for row in data
    ):
        raise ValueError("按状态绘图时，每条数据都需要 status。")
    return data


def collect_groups(pages: list[dict]) -> list[dict]:
    """校验同一分组查询的分页是否完整，再允许呈现统计值。"""
    keys = ("project_id", "total_count", "total_groups", "page_size", "total_pages")
    if not pages or any(
        not isinstance(page, dict) or page.get("mode") != "group" for page in pages
    ):
        raise ValueError("绘图需要通用数据查询 API 的 group 响应。")
    first = pages[0]
    if any(type(first.get(key)) is not int or first[key] < 0 for key in keys):
        raise ValueError("分组结果缺少有效的查询总数或分页信息。")
    indexed = {}
    for page in pages:
        number, groups = page.get("page"), page.get("groups")
        if any(page.get(key) != first[key] for key in keys):
            raise ValueError("分组分页结果不一致，请按同一查询重新获取各页。")
        if (
            type(number) is not int
            or number < 1
            or number in indexed
            or not isinstance(groups, list)
        ):
            raise ValueError("分组响应包含无效或重复页码。")
        indexed[number] = groups
    if len(indexed) != max(1, first["total_pages"]) or sorted(indexed) != list(
        range(1, len(indexed) + 1)
    ):
        raise ValueError("分组结果尚未取完，请获取全部分页再画图。")
    rows = [row for number in sorted(indexed) for row in indexed[number]]
    if any(
        not isinstance(row, dict)
        or type(row.get("count")) is not int
        or row["count"] < 0
        for row in rows
    ):
        raise ValueError("分组响应包含无效的计数。")
    if (
        len(rows) != first["total_groups"]
        or sum(row["count"] for row in rows) != first["total_count"]
    ):
        raise ValueError("分组数量或计数与 API 总数不一致。")
    return rows


def grouped_chart_data(
    pages: list[dict],
    group_fields: list[str],
    definitions: dict | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    *,
    status_field: str | None = None,
) -> list[dict[str, Any]]:
    rows = collect_groups(pages)
    if not group_fields or len(set(group_fields)) != len(group_fields):
        raise ValueError("请指定本次查询的分组字段，每个字段只指定一次。")
    if any(field not in row for row in rows for field in group_fields):
        raise ValueError("绘图字段与 API 返回的分组字段不一致。")
    keys = {tuple(status_key(row[field]) for field in group_fields) for row in rows}
    if len(keys) != len(rows):
        raise ValueError("分组结果存在重复类别，请复查分页结果。")
    if status_field is not None and status_field not in group_fields:
        raise ValueError("状态字段必须同时通过 --group-field 指定。")
    category_fields = [field for field in group_fields if field != status_field]
    field_definitions = (
        definitions.get("fields") if isinstance(definitions, dict) else None
    )
    if definitions is not None and not isinstance(field_definitions, list):
        raise ValueError("字段定义文件应为项目字段查询 API 的响应。")
    labels: dict[str, dict[str, str]] = {}
    for field in field_definitions or []:
        if (
            not isinstance(field, dict)
            or not isinstance(field.get("field_id"), str)
            or not isinstance(field.get("options"), list)
        ):
            raise ValueError("字段定义缺少有效的 options。")
        labels[field["field_id"]] = {
            status_key(option["value"]): option["label"]
            for option in field["options"]
            if isinstance(option, dict)
            and "value" in option
            and isinstance(option.get("label"), str)
            and option["label"].strip()
        }

    def display(field: str, value: Any) -> str:
        fallback = status_name(value)
        if field == COLLECTION_STATUS_FIELD:
            fallback = STATUS_NAMES.get(value, fallback)
        return labels.get(field, {}).get(status_key(value), fallback)

    statuses = (
        {status_key(row[status_field]): row[status_field] for row in rows}
        if status_field is not None
        else {}
    )
    names = distinguish_names(
        {key: display(status_field, value) for key, value in statuses.items()}
    )
    if start_date is not None or end_date is not None:
        if (
            start_date is None
            or end_date is None
            or start_date > end_date
            or len(category_fields) != 1
        ):
            raise ValueError("每日补零需要一个按天分组的时间字段和有效的起止日期。")
        day_field = category_fields[0]
        days = [
            (start_date + timedelta(days=index)).isoformat()
            for index in range((end_date - start_date).days + 1)
        ]
        if not {row[day_field] for row in rows}.issubset(days):
            raise ValueError("分组结果包含无效日期或超出绘图范围的日期。")
        if not statuses:
            counts = {row[day_field]: row["count"] for row in rows}
            return [{"label": day, "value": counts.get(day, 0)} for day in days]
        by_status = {
            (row[day_field], status_key(row[status_field])): row["count"]
            for row in rows
        }
        return [
            {
                "label": day,
                "value": by_status.get((day, key), 0),
                "status": value,
                "status_label": names[key],
            }
            for day in days
            for key, value in statuses.items()
        ]

    data = []
    for row in rows:
        label = " / ".join(display(field, row[field]) for field in category_fields)
        status = {}
        if status_field is not None:
            value = row[status_field]
            name = names[status_key(value)]
            if not category_fields:
                label = name
            status = {"status": value, "status_label": name}
        data.append({"label": label, "value": row["count"], **status})
    return data


def number_label(value: float) -> str:
    return f"{int(value):,}" if int(value) == value else f"{value:,}"


def draw_status_bars(ax, data: list[dict[str, Any]], layout: str):
    statuses = {}
    names = {}
    by_category = {}
    for row in data:
        value, name = row["status"], row["status_label"]
        key = status_key(value)
        if names.setdefault(key, name) != name:
            raise ValueError("同一个状态值需要使用一致的状态标签。")
        statuses[key] = value
        counts = by_category.setdefault(row["label"], {})
        if key in counts:
            raise ValueError("同一类别和状态只能有一条图表数据，请先汇总。")
        counts[key] = row["value"]

    labels = list(by_category)
    colors = status_colors(statuses, names)
    names = distinguish_names(names)
    positions = list(range(len(labels)))
    if all(
        len(counts) == 1 and label == names[next(iter(counts))]
        for label, counts in by_category.items()
    ):
        keys = [next(iter(counts)) for counts in by_category.values()]
        heights = [by_category[label][key] for label, key in zip(labels, keys)]
        bars = ax.bar(
            positions, heights, width=0.62, color=[colors[key] for key in keys]
        )
        if len(labels) <= 30:
            ax.bar_label(
                bars,
                labels=[number_label(value) for value in heights],
                padding=4,
                fontsize=9,
                color="#24364D",
            )
        return labels, heights

    heights = [
        sum(counts.values()) if layout == "stacked" else max(counts.values())
        for counts in by_category.values()
    ]
    bottoms = [0] * len(labels)
    width = 0.76 / len(statuses)
    # Keep common statuses in a consistent order across projects and dates.
    order = {name: index for index, name in enumerate(STATUS_COLORS)}
    keys = sorted(statuses, key=lambda key: (order.get(names[key], len(order)), key))
    for index, key in enumerate(keys):
        values = [counts.get(key, 0) for counts in by_category.values()]
        style = {
            "color": colors[key],
            "edgecolor": "white",
            "linewidth": 0.8,
            "label": names[key],
        }
        if layout == "stacked":
            bars = ax.bar(positions, values, bottom=bottoms, width=0.68, **style)
            bottoms = [bottom + value for bottom, value in zip(bottoms, values)]
            if len(labels) <= 18:
                threshold = max(heights) * 0.08
                ax.bar_label(
                    bars,
                    label_type="center",
                    color="white",
                    fontsize=9,
                    labels=[
                        number_label(value) if value and value >= threshold else ""
                        for value in values
                    ],
                )
        else:
            offset = (index - (len(keys) - 1) / 2) * width
            bars = ax.bar(
                [position + offset for position in positions], values, width, **style
            )
            if len(labels) * len(keys) <= 36:
                ax.bar_label(
                    bars,
                    padding=4,
                    fontsize=9,
                    color="#24364D",
                    labels=[number_label(value) if value else "" for value in values],
                )
    if layout == "stacked" and len(labels) <= 30:
        for position, total in zip(positions, heights):
            ax.annotate(
                number_label(total),
                (position, total),
                xytext=(0, 5),
                textcoords="offset points",
                ha="center",
                fontsize=9,
                color="#24364D",
            )
    return labels, heights


def save_bar_chart(
    chart_data: list[dict[str, Any]],
    output_path: str | Path,
    title: str = "数据概览",
    x_label: str = "类别",
    y_label: str = "数量",
    *,
    layout: str = "stacked",
    subtitle: str = "",
) -> str:
    """使用无界面的绘图后端，输出包含中文标签和数值的 PNG。"""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
        from matplotlib.ticker import MaxNLocator, StrMethodFormatter
    except ImportError as exc:
        raise RuntimeError(
            "请为当前 Python 环境安装 requirements.txt 中的绘图依赖。"
        ) from exc

    if layout not in {"stacked", "grouped"}:
        raise ValueError("布局必须为 stacked 或 grouped。")
    data = build_chart_data(chart_data)
    has_statuses = bool(data and "status" in data[0])
    labels = [row["label"] for row in data]
    values = [row["value"] for row in data]
    status_labels = [row["status_label"] for row in data] if has_statuses else []
    font_choices = (
        "Microsoft YaHei",
        "Microsoft YaHei UI",
        "PingFang SC",
        "Noto Sans CJK SC",
        "Noto Sans SC",
        "Noto Sans CJK JP",
        "Hiragino Sans GB",
        "SimHei",
        "WenQuanYi Micro Hei",
        "Droid Sans Fallback",
    )
    available = {font.name for font in font_manager.fontManager.ttflist}
    font = next((name for name in font_choices if name in available), None)
    content = [title, subtitle, x_label, y_label, *labels, *status_labels]
    if not font and re.search(r"[\u3400-\u9fff]", "".join(content)):
        raise RuntimeError("当前执行环境缺少中文字体，请安装中文字体后重新生成图表。")

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    category_count = len(set(labels)) if has_statuses else len(labels)
    width = min(19, max(8, category_count * 0.90))
    background, text, muted = "#F7F9FC", "#162640", "#4B5D75"
    with plt.rc_context(
        {
            "font.sans-serif": [font, "DejaVu Sans"] if font else ["DejaVu Sans"],
            "text.parse_math": False,
        }
    ):
        fig, ax = plt.subplots(figsize=(width, 4.6), facecolor=background)
        try:
            ax.set_facecolor("white")
            ax.spines[["top", "right", "left"]].set_visible(False)
            ax.spines["bottom"].set_color("#C7D2E1")
            ax.set_axisbelow(True)
            ax.grid(axis="y", color="#E4EBF4", linewidth=0.85)
            ax.tick_params(axis="both", length=0, pad=7, labelsize=9, colors=muted)
            ax.yaxis.set_major_locator(
                MaxNLocator(
                    nbins=6, integer=all(int(value) == value for value in values)
                )
            )
            if all(int(value) == value for value in values):
                ax.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
            heights = values
            if has_statuses:
                labels, heights = draw_status_bars(ax, data, layout)
            elif labels:
                bars = ax.bar(
                    range(len(labels)), values, width=0.62, color=DEFAULT_COLOR
                )
                if len(labels) <= 30:
                    ax.bar_label(
                        bars,
                        labels=[number_label(value) for value in values],
                        padding=4,
                        fontsize=9,
                        color="#24364D",
                    )
            else:
                ax.set_yticks([])
                ax.text(
                    0.5,
                    0.5,
                    "无匹配数据" if font else "No matching data",
                    ha="center",
                    va="center",
                    color=muted,
                    transform=ax.transAxes,
                )

            dates = bool(labels) and all(
                re.fullmatch(r"\d{4}-\d{2}-\d{2}", label) for label in labels
            )
            if dates and len(labels) > 14:
                step = math.ceil((len(labels) - 1) / 12)
                ticks = [*range(0, len(labels) - 1, step), len(labels) - 1]
            else:
                ticks = list(range(len(labels)))
            tick_labels = ["\n".join(wrap(labels[index], 12)) for index in ticks]
            rotation = 35 if len(ticks) > 14 or (dates and len(ticks) > 7) else 0
            ax.set_xticks(
                ticks,
                tick_labels,
                rotation=rotation,
                ha="right" if rotation else "center",
            )
            ax.set_ylim(0, max(heights, default=0) * 1.19 or 1)
            ax.set_xlabel(x_label, color=muted, labelpad=9)
            ax.set_ylabel(y_label, color=muted, labelpad=9)

            handles, names = ax.get_legend_handles_labels()
            columns = max(
                1, min(5, int(width * 65 / (max(map(len, names), default=1) * 11 + 38)))
            )
            legend_rows = math.ceil(len(names) / columns)
            heading = "\n".join(wrap(title, max(18, int(width * 3.8))))
            detail = "\n".join(wrap(subtitle, max(25, int(width * 6))))
            header_height = (
                0.22
                + 0.33 * len(heading.splitlines())
                + 0.23 * len(detail.splitlines())
            )
            footer_height = (0.19 + 0.25 * legend_rows) if handles else 0
            height = 4.1 + header_height + footer_height
            fig.set_size_inches(width, height)
            fig.text(
                0.045,
                1 - 0.24 / height,
                heading,
                va="top",
                fontsize=19,
                color=text,
                weight="bold",
            )
            if detail:
                fig.text(
                    0.045,
                    1 - (0.26 + 0.33 * len(heading.splitlines())) / height,
                    detail,
                    va="top",
                    fontsize=10,
                    color=muted,
                )
            if handles:
                fig.legend(
                    handles,
                    names,
                    loc="lower left",
                    bbox_to_anchor=(0.042, 0.15 / height),
                    ncol=columns,
                    frameon=False,
                    fontsize=9,
                    labelcolor=text,
                    handlelength=1.3,
                    columnspacing=1.5,
                )
            fig.tight_layout(
                rect=(0.026, footer_height / height, 0.984, 1 - header_height / height)
            )
            fig.savefig(path, dpi=160)
        finally:
            plt.close(fig)
    return str(path.resolve())


def main() -> int:
    parser = argparse.ArgumentParser(description="从据吉分组统计或图表数据生成 PNG")
    parser.add_argument(
        "--input",
        type=Path,
        action="append",
        required=True,
        help="API 响应 JSON，每个分页指定一次",
    )
    parser.add_argument("--output", type=Path, required=True, help="输出 PNG 路径")
    parser.add_argument(
        "--group-field",
        action="append",
        default=[],
        help="图表使用的分组 field_id，可重复",
    )
    parser.add_argument(
        "--field-definitions", type=Path, help="项目字段查询响应，用于显示枚举的标签"
    )
    parser.add_argument("--status-field", help="作为颜色系列的分组字段 ID")
    parser.add_argument(
        "--layout",
        choices=("stacked", "grouped"),
        default="stacked",
        help="状态柱状图布局，默认堆叠",
    )
    parser.add_argument("--start-date", type=date.fromisoformat, help="每日补零的首日")
    parser.add_argument(
        "--end-date", type=date.fromisoformat, help="每日补零的末日，包含当天"
    )
    parser.add_argument("--title", default="数据概览")
    parser.add_argument("--subtitle", default="", help="项目、统计日期或筛选范围")
    parser.add_argument("--x-label")
    parser.add_argument("--y-label", default="数量")
    args = parser.parse_args()
    try:
        if args.output.suffix.lower() != ".png":
            raise ValueError("输出文件应使用 .png 扩展名。")
        responses = [
            json.loads(path.read_text(encoding="utf-8-sig")) for path in args.input
        ]
        if len(responses) == 1 and isinstance(responses[0], list):
            if args.status_field:
                raise ValueError("JSON 数据数组请在每条记录中提供 status。")
            data = responses[0]
        else:
            definitions = (
                json.loads(args.field_definitions.read_text(encoding="utf-8-sig"))
                if args.field_definitions
                else None
            )
            status_field = args.status_field
            if status_field is None and COLLECTION_STATUS_FIELD in args.group_field:
                status_field = COLLECTION_STATUS_FIELD
            data = grouped_chart_data(
                responses,
                args.group_field,
                definitions,
                args.start_date,
                args.end_date,
                status_field=status_field,
            )
        x_label = args.x_label or ("日期" if args.start_date else "类别")
        if (
            args.x_label is None
            and len(args.group_field) == 1
            and (args.group_field[0] == (args.status_field or COLLECTION_STATUS_FIELD))
        ):
            x_label = "状态"
        print(
            save_bar_chart(
                data,
                args.output,
                args.title,
                x_label,
                args.y_label,
                layout=args.layout,
                subtitle=args.subtitle,
            )
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"绘图失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
