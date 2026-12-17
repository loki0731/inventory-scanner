from io import BytesIO

from openpyxl import load_workbook

from app.services.software_report import ReportSelection, make_report, render_report


def test_report_respects_group_stale_filter_and_writes_spreadsheet_strings():
    rows = [
        {"name": "=1+2", "version": "8.0.0", "installed_size_bytes": 2048},
        {"name": "Old", "observation_status": "STALE"},
        {"name": "AkelPad", "other_software_reason": "Component"},
    ]
    selection = ReportSelection(
        format="xlsx", include_stale=False, group="applications",
        columns=["installed_size_bytes", "name", "version"],
    )
    report = make_report("Fixture", "192.0.2.1", rows, selection)
    assert report.rows == [[2048, "=1+2", "8.0.0"]]
    sheet = load_workbook(BytesIO(render_report(report, "xlsx"))).active
    assert sheet["A2"].value == 2048 and sheet["A2"].data_type == "n"
    assert sheet["B2"].value == "=1+2" and sheet["B2"].data_type == "s"
    assert sheet["C2"].value == "8.0.0" and sheet["C2"].data_type == "s"
    other = selection.model_copy(update={"group": "other", "columns": ["name"]})
    assert make_report("Fixture", "192.0.2.1", rows, other).rows == [["AkelPad"]]


def test_source_observations_do_not_include_credential_ids():
    rows = [{
        "name": "7-Zip", "version": "25.01", "source": "msi", "observations": [
            {"source": "registry", "raw_name": "7-Zip 25.01", "raw_version": "25.01",
             "evidence": {"credential_id": 3210, "raw_record": {"sensitive": "NOT_FOR_REPORT"}}},
            {"source": "filesystem", "name": "7-Zip", "version": "25.01",
             "evidence": {"path": "C:/Program Files/7-Zip/7z.exe"}},
        ],
    }]
    selection = ReportSelection(format="docx", columns=["observations"])
    cell = make_report("Fixture", "192.0.2.1", rows, selection).rows[0][0]
    assert cell == "registry · 7-Zip 25.01 · 25.01\nfilesystem · 7-Zip · 25.01 · C:/Program Files/7-Zip/7z.exe"


def test_pdf_summary_toggle_preserves_independent_metadata():
    import shutil
    import subprocess
    import pytest
    from app.services.software_report import ReportStyle, SoftwareReport

    if not shutil.which("pdftotext"):
        pytest.skip("PDF text verification requires poppler-utils")
    for enabled in (False, True):
        report = SoftwareReport("Inventory", ["Product"], [1], [["Example"]],
                                metadata=[("Asset scope", "All assets")],
                                style=ReportStyle(include_summary=enabled, cover=True, page_numbers=True))
        content = render_report(report, "pdf")
        text = subprocess.check_output(["pdftotext", "-", "-"], input=content).decode()
        assert ("Summary" in text) == enabled
        assert "All assets" in text and "Example" in text
        first, second = text.strip().split("\f")
        assert first.strip() == "Inventory"
        assert second.strip().splitlines()[-1].strip() == "2"
        assert "Page 2" not in second
        if not enabled:
            assert "Field" not in text and "Value" not in text
