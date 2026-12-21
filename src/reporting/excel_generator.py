from __future__ import annotations

import logging
import os
from datetime import datetime

import openpyxl
import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

logger = logging.getLogger(__name__)


def _to_excel_safe_value(val: object) -> object:
    if isinstance(val, bool):
        return val
    if isinstance(val, pd.Timestamp):
        return val.tz_localize(None).to_pydatetime() if val.tzinfo is not None else val.to_pydatetime()
    if isinstance(val, datetime) and val.tzinfo is not None:
        return val.replace(tzinfo=None)
    return val


def export_to_excel_direct(
    output_path: str,
    df_scored_results: pd.DataFrame,
    universe_750_df: pd.DataFrame | None = None,
    open_journal_df: pd.DataFrame | None = None,
    closed_journal_df: pd.DataFrame | None = None,
    universe_label: str = "750",
) -> None:
    """Creates a stylized multi-tab Excel file directly with custom ACTION colors."""
    logger.info("Generating styled Excel report: %s ...", output_path)

    wb = openpyxl.Workbook()
    default_ws = wb.active

    header_blue = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    header_navy = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
    header_grey = PatternFill(start_color="595959", end_color="595959", fill_type="solid")
    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    data_font = Font(name="Calibri", size=10)
    thin_border = Border(
        left=Side(style="thin", color="D9D9D9"),
        right=Side(style="thin", color="D9D9D9"),
        top=Side(style="thin", color="D9D9D9"),
        bottom=Side(style="thin", color="D9D9D9"),
    )
    zebra_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")

    action_styles = {
        "+ADD": {
            "fill": PatternFill(start_color="00B050", end_color="00B050", fill_type="solid"),
            "font": Font(name="Calibri", size=10, bold=True, color="FFFFFF"),
        },
        "HOLD": {
            "fill": PatternFill(start_color="0070C0", end_color="0070C0", fill_type="solid"),
            "font": Font(name="Calibri", size=10, bold=True, color="FFFFFF"),
        },
        "REVIEW": {
            "fill": PatternFill(start_color="FFD966", end_color="FFD966", fill_type="solid"),
            "font": Font(name="Calibri", size=10, bold=True, color="000000"),
        },
        "REPLACE": {
            "fill": PatternFill(start_color="ED7D31", end_color="ED7D31", fill_type="solid"),
            "font": Font(name="Calibri", size=10, bold=True, color="FFFFFF"),
        },
        "EXIT": {
            "fill": PatternFill(start_color="FF0000", end_color="FF0000", fill_type="solid"),
            "font": Font(name="Calibri", size=10, bold=True, color="FFFFFF"),
        },
    }

    sheets_to_write = [
        ("Open-Partial-Journal", open_journal_df),
        ("Closed-Journal", closed_journal_df),
        (f"Universe-{universe_label}-Scores", universe_750_df),
        (f"Python-{universe_label}-Computed-Scores", df_scored_results),
    ]

    created_sheets = 0
    for sheet_name, df in sheets_to_write:
        if df is None or df.empty:
            continue

        ws = wb.create_sheet(title=sheet_name[:31])
        created_sheets += 1
        ws.views.sheetView[0].showGridLines = True

        headers = list(df.columns)
        ws.append(headers)

        for col_idx, col_name in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            if "Temp" in col_name:
                cell.fill = header_navy
            elif col_name in {"ACTION", "REMARKS"}:
                cell.fill = header_grey
            else:
                cell.fill = header_blue

        for row_idx, row in enumerate(df.itertuples(index=False), 2):
            ws.append([_to_excel_safe_value(v) for v in row])
            is_even = row_idx % 2 == 0

            for col_idx in range(1, len(headers) + 1):
                col_name = headers[col_idx - 1]
                cell = ws.cell(row=row_idx, column=col_idx)
                cell.font = data_font
                cell.border = thin_border
                if is_even:
                    cell.fill = zebra_fill

                if col_name == "ACTION" and str(cell.value) in action_styles:
                    cell.fill = action_styles[str(cell.value)]["fill"]
                    cell.font = action_styles[str(cell.value)]["font"]
                    cell.alignment = Alignment(horizontal="center", vertical="center")

                if not isinstance(cell.value, bool) and isinstance(cell.value, (int, float)):
                    if any(k in col_name for k in ("Price", "cost", "LTP", "P&L", "Invested", "Investment")):
                        cell.number_format = "#,##0.00"
                    elif "%" in col_name or "Ratio" in col_name or "SCORE" in col_name:
                        cell.number_format = "0.00"

        ws.freeze_panes = "A2"

        for col in ws.columns:
            col_letter = get_column_letter(col[0].column)
            max_len = max((len("" if c.value is None else str(c.value)) for c in col), default=0)
            ws.column_dimensions[col_letter].width = min(max(max_len + 3, 11), 38)

        logger.info(" -> Created sheet: '%s' (%d rows)", sheet_name, len(df))

    if created_sheets == 0:
        default_ws.title = "Summary"
        default_ws.append(["No data available for export."])
    elif default_ws is not None:
        wb.remove(default_ws)

    parent_dir = os.path.dirname(output_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    wb.save(output_path)
    logger.info("[Success] Direct Excel report saved to: %s", output_path)