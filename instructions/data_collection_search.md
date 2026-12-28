# 数据采集项目查询流程

该流程依赖后端的项目字段和采集查询开放接口。若可访问的采集项目持续返回接口 404，可提供项目级统计，并说明该环境可能尚未部署采集查询接口。

## 确定采集项目

使用用户提供的真实项目 ID 或对话中已确认的项目。按名称查找时，调用 `list_projects` 并指定 `project_type=collection`，检查 `items[].title` 和 `id`。发起选择前先读取寻找候选所需的授权列表分页。仍有多个匹配时，按 [向用户确认](../SKILL.md#向用户确认) 的流程请用户选定。

```bash
python3 scripts/juji_api.py list_projects --params '{"project_type":"collection","page":1,"page_size":20}'
```

## 按字段查记录或统计

先调用 `get_collection_project_fields`，根据实际返回的 `label`、`name` 和选项确认用户所指的字段。使用完整 `field_id`、`operators` 和选项的 `value` 组装查询。自定义字段名、地点的字段类型和选项以本项目为准。遇到同名字段且含义无法确定时请用户选择。

```bash
python3 scripts/juji_api.py get_collection_project_fields --params '{"project_id":123}' --output project-fields.json
```

按用户目标选择 `query_collection_project_data` 的模式。

| 用户问题 | 模式及返回 |
| --- | --- |
| 找出年龄大于 60 岁的采集记录 | `records`。用数字 `60` 和字段支持的 `gt`，通过 `fields` 指定用户需要的列，按 `total_pages` 取所需页。 |
| 长春市有多少条被查重记录 | `count`。组合地点条件和 `system.collection_status eq duplicate`，以 `total_count` 回答。 |
| 最近七天每天多少条，或各状态分别多少条 | `group`。指定 `groupable=true` 的字段，返回 `groups`、`total_count` 和 `total_groups`。 |

用 `logic` 指定 `and` 或 `or`，通过 `conditions` 组合或嵌套筛选。文本地点支持 `contains` 时可用用户所说的地区名。单选地点使用元数据中实际存在的选项值。时间条件使用带时区偏移的 ISO 8601，采用 `gte` 和 `lt` 表示含起点、到终点前的时间范围。空值判断省略 `value`。排序字段须支持排序，分组查询可用分组字段或 `count` 排序。

## 七天采集趋势和图表

「最近七天」默认按北京时间计算，包含今天。用执行时钟取得当前时间，将起点设为六天前本地零点，终点为查询时刻。使用实际地点字段做筛选，按 `system.collected_at` 的 `day` 粒度分组。

下面是 `query.json` 的示例结构。实际执行时使用已确认的项目、字段和当次时间范围。

```json
{
  "project_id": 123,
  "mode": "group",
  "filters": {
    "logic": "and",
    "conditions": [
      {"field_id": "collection.collection_location", "operator": "contains", "value": "长春市"},
      {"field_id": "system.collected_at", "operator": "gte", "value": "2026-12-18T00:00:00+08:00"},
      {"field_id": "system.collected_at", "operator": "lt", "value": "2026-12-24T14:30:00+08:00"}
    ]
  },
  "group_by": [{"field_id": "system.collected_at", "interval": "day"}],
  "sort": [{"field_id": "system.collected_at", "direction": "asc"}],
  "page_size": 100,
  "timezone": "Asia/Shanghai"
}
```

用 `--output` 将查询响应保存为 UTF-8 JSON。查询成功后，在本次任务工作目录用原始分组结果绘图。实际执行时使用 Skill 下的脚本路径和本次任务的输入、输出路径。下方日期示例与上面的筛选区间一致。

```bash
python3 scripts/juji_api.py query_collection_project_data --params-file query.json --output daily-result.json
python3 scripts/collection_chart.py --input daily-result.json --output changchun-daily.png \
  --group-field system.collected_at --start-date 2026-12-18 --end-date 2026-12-24 \
  --title "长春市最近七天采集量" --y-label "条数"
```

报告 `total_count`、项目、地点和统计日期，注明今天的数据截至查询时刻。在同一回复中展示生成的 PNG 图片或附件。绘图脚本校验分页和计数，确认分组完整后补齐没有记录的日期。若有多页分组，保持筛选、排序和页大小一致，读取 `total_pages` 指定的所有页，每页通过一个 `--input` 传给脚本。

### 按状态绘图

只比较采集状态时，使用 `group_by: ["system.collection_status"]`，绘图时传 `--group-field system.collection_status`。脚本按状态选择颜色。传入 `--field-definitions project-fields.json` 优先使用项目字段接口返回的枚举标签。

按日拆分状态时，将上例的 `group_by` 改为 `[{"field_id":"system.collected_at","interval":"day"},"system.collection_status"]`，获取该查询的全部分页后执行下面的命令。

```bash
python3 scripts/collection_chart.py --input daily-status-result.json --output daily-status.png \
  --group-field system.collected_at --group-field system.collection_status \
  --field-definitions project-fields.json --start-date 2026-12-18 --end-date 2026-12-24 \
  --title "长春市每日采集状态" --subtitle "2026-12-18 至 2026-12-24 · 北京时间" --y-label "条数"
```

默认堆叠显示各状态和每日总量，传 `--layout grouped` 可并列比较各状态。需要按项目自定义的状态字段上色时，把对应 `field_id` 同时传给 `--group-field` 和 `--status-field`。使用 `--subtitle` 标注项目、日期、时区或筛选条件。状态为空的记录保留为「未填写」。补零范围限于本次完整查询中实际出现的状态，日期字段和图表口径要一致。查询包含尚未采集的任务且日期口径不明确时，请用户确认采用任务创建日期还是其他日期字段。

整体进度与员工工作量分别参阅 [项目统计](project_progress.md) 和 [员工工作统计](work_statistics.md)。可将真实指标整理成 `[{"label":"显示名称","value":数量}]` 交给同一绘图脚本。状态图中每项另加 `status`，必要时用 `status_label` 指定图例文案。对于可能重叠的计数使用并列图。多个采集项目的按字段统计需分别识别各项目字段并用相同的时间和筛选口径查询。

## 人脸去重额度

使用 `get_enterprise_face_dedup_quota` 查询 API Key 所绑定企业的额度，返回总额度、已用额度和剩余额度。企业和项目额度的展示规则见 [人脸去重额度](face_dedup_quota.md)。

```bash
python3 scripts/juji_api.py get_enterprise_face_dedup_quota
```

| 返回字段 | 含义 |
| --- | --- |
| `total_dedup_face_quota` | 企业总人脸去重额度 |
| `used_dedup_face_quota` | 企业已用人脸去重额度 |
| `remaining_dedup_face_quota` | 企业剩余人脸去重额度 |

企业额度和项目已用额度分别注明统计范围。「被查重多少条」按采集任务状态统计，「用了多少查重额度」用额度接口或者项目统计的额度字段。
