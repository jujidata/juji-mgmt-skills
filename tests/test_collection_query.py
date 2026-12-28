import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from scripts import collection_chart as charts
from scripts import juji_api


class CollectionQueryTest(unittest.TestCase):
    def test_discovery_and_query_keep_each_enterprise_key_and_project_separate(self):
        tools = juji_api.load_tools()
        enterprises = {
            "test-a": (1, 11, "collection.采集地点"),
            "test-b": (2, 22, "collection.city"),
        }
        requests = []

        def api(request, timeout):
            requests.append(request)
            identity, project, field = enterprises[request.get_header("X-api-key")]
            url = urlsplit(request.full_url)
            if url.path.endswith("/me"):
                response = {"enterprise_id": identity}
            elif url.path.endswith("/enterprise"):
                response = {"id": identity}
            elif url.path.endswith("/projects"):
                self.assertEqual(parse_qs(url.query), {"project_type": ["collection"]})
                response = {"items": [{"id": project}], "has_more": False}
            elif url.path.endswith(f"/{project}/fields"):
                response = {
                    "fields": [
                        {
                            "field_id": field,
                            "label": "采集地点",
                            "operators": ["contains"],
                        }
                    ]
                }
            else:
                self.assertEqual(
                    url.path, f"/api/open-api/v1/projects/{project}/data/query"
                )
                self.assertEqual(url.query, "")
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.get_header("Content-type"), "application/json")
                self.assertEqual(
                    json.loads(request.data),
                    {
                        "mode": "count",
                        "filters": {
                            "logic": "and",
                            "conditions": [
                                {
                                    "field_id": field,
                                    "operator": "contains",
                                    "value": "长春市",
                                },
                                {
                                    "field_id": "collection.age",
                                    "operator": "gt",
                                    "value": 60,
                                },
                            ],
                        },
                        "include_deleted": False,
                    },
                )
                response = {"project_id": project, "total_count": identity}
            return io.BytesIO(json.dumps(response).encode("utf-8"))

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(juji_api, "urlopen", side_effect=api),
        ):
            for key, (identity, project, field) in enterprises.items():
                install = Path(directory) / key
                install.mkdir()
                (install / "api-config.json").write_text(
                    json.dumps({"api_key": key}), encoding="utf-8"
                )
                with patch.object(juji_api, "SKILL_DIR", install):
                    self.assertEqual(
                        juji_api.run_tool(tools["verify_api_key"], {})["enterprise_id"],
                        identity,
                    )
                    self.assertEqual(
                        juji_api.run_tool(tools["get_current_enterprise"], {})["id"],
                        identity,
                    )
                    listing = juji_api.run_tool(
                        tools["list_projects"], {"project_type": "collection"}
                    )
                    self.assertEqual(listing["items"][0]["id"], project)
                    schema = juji_api.run_tool(
                        tools["get_collection_project_fields"], {"project_id": project}
                    )
                    discovered = schema["fields"][0]["field_id"]
                    self.assertEqual(discovered, field)
                    result = juji_api.run_tool(
                        tools["query_collection_project_data"],
                        {
                            "project_id": project,
                            "mode": "count",
                            "include_deleted": False,
                            "filters": {
                                "logic": "and",
                                "conditions": [
                                    {
                                        "field_id": discovered,
                                        "operator": "contains",
                                        "value": "长春市",
                                    },
                                    {
                                        "field_id": "collection.age",
                                        "operator": "gt",
                                        "value": 60,
                                    },
                                ],
                            },
                        },
                    )
                    self.assertEqual(
                        result, {"project_id": project, "total_count": identity}
                    )

        self.assertTrue(
            all(
                request.data is None
                for request in requests
                if request.get_method() == "GET"
            )
        )

    def test_cli_uses_upstream_work_statistics_tool_definitions(self):
        tool = juji_api.load_tools()["get_employee_work_statistics"]
        url = juji_api.build_url(
            tool,
            {
                "target_user_id": 21,
                "start_date": "2026-12-18",
                "end_date": "2026-12-24",
            },
            "https://jujidata.com",
        )
        parsed = urlsplit(url)
        self.assertTrue(parsed.path.endswith("/work-statistics/users/21"))
        self.assertEqual(
            parse_qs(parsed.query),
            {"start_date": ["2026-12-18"], "end_date": ["2026-12-24"]},
        )

    def test_cli_accepts_json_parameter_file(self):
        tools = juji_api.load_tools()
        params = {
            "project_id": 11,
            "mode": "group",
            "group_by": ["system.collection_status"],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "参数.json"
            output = Path(directory) / "统计.json"
            path.write_text(json.dumps(params), encoding="utf-8")
            tool = "query_collection_project_data"
            response = {
                "total_count": 2,
                "groups": [{"collection.city": "长春市", "count": 2}],
            }
            with (
                patch.object(juji_api, "load_tools", return_value=tools),
                patch.object(juji_api, "run_tool", return_value=response) as run,
                patch.object(
                    juji_api.sys,
                    "argv",
                    [
                        "juji_api.py",
                        tool,
                        "--params-file",
                        str(path),
                        "--output",
                        str(output),
                    ],
                ),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(juji_api.main(), 0)
            run.assert_called_once_with(tools[tool], params)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), response)


class CollectionChartTest(unittest.TestCase):
    def setUp(self):
        self.field = "system.collected_at"
        self.result = {
            "project_id": 11,
            "mode": "group",
            "page": 1,
            "page_size": 20,
            "total_pages": 1,
            "total_groups": 2,
            "total_count": 5,
            "groups": [
                {self.field: "2026-12-24", "count": 3},
                {self.field: "2026-12-20", "count": 2},
            ],
        }
        self.date_range = {
            "start_date": date(2026, 12, 18),
            "end_date": date(2026, 12, 24),
        }

    def test_seven_days_are_sorted_and_zero_filled_from_complete_results(self):
        points = charts.grouped_chart_data(
            [self.result], [self.field], **self.date_range
        )
        self.assertEqual(
            [point["label"] for point in points],
            [f"2026-12-{day}" for day in range(18, 25)],
        )
        self.assertEqual([point["value"] for point in points], [0, 0, 2, 0, 0, 0, 3])
        self.assertEqual(
            sum(point["value"] for point in points), self.result["total_count"]
        )

    def test_partial_or_inconsistent_pages_cannot_be_zero_filled(self):
        for invalid in ({"total_pages": 2}, {"total_count": 6}, {"total_groups": 3}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                charts.grouped_chart_data(
                    [{**self.result, **invalid}], [self.field], **self.date_range
                )

    def test_complete_pages_use_project_option_labels(self):
        field = "system.collection_status"
        result = {
            **self.result,
            "total_pages": 2,
            "page_size": 1,
            "groups": [{field: "submitted", "count": 3}],
        }
        second = {**result, "page": 2, "groups": [{field: "duplicate", "count": 2}]}
        definitions = {
            "fields": [
                {
                    "field_id": field,
                    "options": [
                        {"value": "submitted", "label": "已提交"},
                        {"value": "duplicate", "label": "被查重"},
                    ],
                }
            ]
        }
        self.assertEqual(
            charts.grouped_chart_data([second, result], [field], definitions),
            [
                {"label": "已提交", "value": 3},
                {"label": "被查重", "value": 2},
            ],
        )

    def test_daily_status_groups_keep_labels_and_fill_only_missing_counts(self):
        status = "collection.review_status"
        page = {
            **self.result,
            "total_pages": 2,
            "page_size": 1,
            "groups": [{self.field: "2026-12-20", status: "ok", "count": 3}],
        }
        second = {
            **page,
            "page": 2,
            "groups": [{self.field: "2026-12-24", status: None, "count": 2}],
        }
        definitions = {
            "fields": [
                {"field_id": status, "options": [{"value": "ok", "label": "已完成"}]}
            ]
        }
        data = charts.grouped_chart_data(
            [second, page],
            [status, self.field],
            definitions,
            **self.date_range,
            status_field=status,
        )
        self.assertEqual(len(data), 14)
        self.assertEqual(
            {point["status_label"] for point in data}, {"已完成", "未填写"}
        )
        self.assertEqual(
            [
                (point["label"], point["status"], point["value"])
                for point in data
                if point["value"]
            ],
            [("2026-12-20", "ok", 3), ("2026-12-24", None, 2)],
        )
        with self.assertRaisesRegex(ValueError, "尚未取完"):
            charts.grouped_chart_data(
                [page],
                [status, self.field],
                definitions,
                **self.date_range,
                status_field=status,
            )

    def test_custom_status_colors_are_distinct_across_input_orders(self):
        statuses = {
            charts.status_key(value): value for value in ("a", "b", "c", "submitted")
        }
        names = {key: str(value) for key, value in statuses.items()}
        colors = charts.status_colors(statuses, names)
        reordered = dict(reversed(list(statuses.items())))
        self.assertEqual(colors, charts.status_colors(reordered, names))
        self.assertEqual(len(set(colors.values())), len(statuses))

    @unittest.skipUnless(find_spec("matplotlib"), "绘图测试需要安装 requirements.txt")
    def test_chart_cli_draws_the_same_status_colors_in_both_layouts(self):
        from PIL import Image, ImageColor

        status = "system.collection_status"
        rows = [
            {self.field: "2026-12-20", status: "submitted", "count": 3},
            {self.field: "2026-12-20", status: "duplicate", "count": 2},
        ]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "stats.json"
            source.write_text(
                json.dumps({**self.result, "groups": rows}), encoding="utf-8"
            )
            for layout in ("stacked", "grouped"):
                with self.subTest(layout=layout):
                    output = Path(directory) / f"{layout}.png"
                    args = [
                        "chart_visualization.py",
                        "--input",
                        str(source),
                        "--output",
                        str(output),
                        "--group-field",
                        self.field,
                        "--group-field",
                        status,
                        "--layout",
                        layout,
                        "--subtitle",
                        "项目名称 · 北京时间",
                    ]
                    with (
                        patch.object(charts.sys, "argv", args),
                        redirect_stdout(io.StringIO()),
                    ):
                        self.assertEqual(charts.main(), 0)
                    with Image.open(output) as picture:
                        pixels = {
                            color: frequency
                            for frequency, color in picture.convert("RGB").getcolors(
                                100_000
                            )
                        }
                    for label in ("已提交", "被查重"):
                        self.assertGreater(
                            pixels[ImageColor.getrgb(charts.STATUS_COLORS[label])], 500
                        )

    @unittest.skipUnless(find_spec("matplotlib"), "绘图测试需要安装 requirements.txt")
    def test_chart_cli_generates_png_from_group_response(self):
        with tempfile.TemporaryDirectory() as directory:
            source, output = (
                Path(directory) / "stats.json",
                Path(directory) / "长春市.png",
            )
            source.write_text(json.dumps(self.result), encoding="utf-8")
            args = [
                "chart_visualization.py",
                "--input",
                str(source),
                "--output",
                str(output),
                "--group-field",
                self.field,
                "--start-date",
                "2026-12-18",
                "--end-date",
                "2026-12-24",
                "--title",
                "最近七天长春市采集量",
            ]
            with patch.object(charts.sys, "argv", args), redirect_stdout(io.StringIO()):
                self.assertEqual(charts.main(), 0)
            self.assertEqual(output.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")


class ExistingWorkChartTest(unittest.TestCase):
    @unittest.skipUnless(find_spec("matplotlib"), "绘图测试需要安装 requirements.txt")
    def test_existing_work_chart_commands_still_generate_bar_and_line_charts(self):
        work_day = "2026-12-24"
        date_range = {
            "start_date": work_day,
            "end_date": work_day,
            "timezone": "Asia/Shanghai",
        }
        data = {
            "range": date_range,
            "project_ids": [11],
            "employees": [
                {
                    "employee_id": 21,
                    "range": date_range,
                    "daily": [
                        {
                            "date": work_day,
                            "projects": [
                                {
                                    "project_id": 11,
                                    "annotated": 8,
                                    "reviewed": 4,
                                    "returned": 1,
                                    "collected": 2,
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "work.json"
            source.write_text(json.dumps(data), encoding="utf-8")
            for chart_type in ("bar", "line"):
                with self.subTest(chart_type=chart_type):
                    output = Path(directory) / f"work-{chart_type}.png"
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-W",
                            "error::UserWarning",
                            str(scripts / "chart_visualization.py"),
                            "--kind",
                            "project-work-statistics",
                            "--chart-type",
                            chart_type,
                            "--input",
                            str(source),
                            "--output",
                            str(output),
                        ],
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    self.assertEqual(result.stdout.strip(), str(output))
                    self.assertEqual(output.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")


if __name__ == "__main__":
    unittest.main()
