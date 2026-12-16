"""Spreadsheet (XLSX/CSV) export and SVG chart generation tools."""

from __future__ import annotations

import base64
import csv
import io
import json
import re

from markupsafe import escape

from odoo import models

try:
    import xlsxwriter
except ImportError:
    xlsxwriter = None

CHART_COLORS = ("#714b67", "#2563eb", "#059669", "#d97706", "#dc2626", "#7c3aed", "#0891b2", "#475569")


def _fmt_br(val: float, unit: str = "") -> str:
    s = f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if s.endswith(",00") and unit != "R$":
        s = s[:-3]
    raw = f"R$ {s}" if unit == "R$" else (f"{s} {unit}".strip() if unit else s)
    return str(escape(raw))


def _safe_cell_str(val) -> str:
    s = str(val if val is not None else "")
    return f"'{s}" if s.startswith(("=", "+", "-", "@", "\t", "\r")) else s


def _safe_filename(title: str, ext: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (title or "relatorio").strip()).strip("_")[:50] or "relatorio"
    return f"{slug}.{ext}"


class ExportToolsMixin(models.AbstractModel):
    _name = "somaza.ai.tools.export"
    _description = "Somaza AI Spreadsheet & Chart Export Mixin"

    def _save_chat_attachment(self, filename: str, raw_bytes: bytes, mimetype: str):
        return self.env["ir.attachment"].sudo().create({
            "name": filename,
            "type": "binary",
            "datas": base64.b64encode(raw_bytes).decode("ascii"),
            "mimetype": mimetype,
            "res_model": "somaza.ai.chat",
            "res_id": self.id,
            "company_id": self.company_id.id,
        })

    def _tool_export_spreadsheet(self, args: dict) -> str:
        title = str(args.get("title") or "Relatorio_Somaza").strip()
        columns = args.get("columns") or []
        rows = args.get("rows") or []
        if not isinstance(columns, list) or not columns or not isinstance(rows, list):
            return json.dumps({"error": "Informe 'columns' e 'rows' válidos para gerar a planilha."})

        cols = [str(c)[:60] for c in columns[:30]]
        limited_rows = rows[:2000]

        if xlsxwriter:
            buf = io.BytesIO()
            wb = xlsxwriter.Workbook(buf, {"in_memory": True, "nan_inf_to_errors": True})
            ws = wb.add_worksheet("Dados")
            hdr_fmt = wb.add_format({"bold": True, "bg_color": "#714b67", "font_color": "#ffffff", "border": 1})
            for c_idx, col_name in enumerate(cols):
                ws.write_string(0, c_idx, _safe_cell_str(col_name), hdr_fmt)
                ws.set_column(c_idx, c_idx, max(14, min(len(col_name) + 6, 40)))
            for r_idx, row in enumerate(limited_rows, start=1):
                vals = row if isinstance(row, (list, tuple)) else [row.get(c, "") if isinstance(row, dict) else "" for c in cols]
                for c_idx in range(len(cols)):
                    val = vals[c_idx] if c_idx < len(vals) else ""
                    if isinstance(val, bool):
                        ws.write_boolean(r_idx, c_idx, val)
                    elif isinstance(val, (int, float)):
                        ws.write_number(r_idx, c_idx, val)
                    else:
                        ws.write_string(r_idx, c_idx, _safe_cell_str(val))
            wb.close()
            raw_bytes = buf.getvalue()
            filename = _safe_filename(title, "xlsx")
            mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            sbuf = io.StringIO()
            writer = csv.writer(sbuf, delimiter=";")
            writer.writerow([_safe_cell_str(c) for c in cols])
            for row in limited_rows:
                vals = row if isinstance(row, (list, tuple)) else [row.get(c, "") if isinstance(row, dict) else "" for c in cols]
                writer.writerow([
                    vals[i] if i < len(vals) and isinstance(vals[i], (int, float, bool)) else _safe_cell_str(vals[i] if i < len(vals) else "")
                    for i in range(len(cols))
                ])
            raw_bytes = ("\ufeff" + sbuf.getvalue()).encode("utf-8")
            filename = _safe_filename(title, "csv")
            mimetype = "text/csv"

        att = self._save_chat_attachment(filename, raw_bytes, mimetype)
        url = f"/web/content/{att.id}?download=true"
        return json.dumps({
            "attachment_id": att.id,
            "filename": filename,
            "rows_exported": len(limited_rows),
            "download_url": url,
            "markdown_link": f"[Baixar {filename}]({url})",
        }, ensure_ascii=False)

    def _tool_render_chart(self, args: dict) -> str:
        chart_type = args.get("chart_type") or "bar"
        if chart_type not in ("bar", "line", "pie"):
            chart_type = "bar"
        title = str(args.get("title") or "Gráfico Somaza").strip()[:90]
        labels = [str(lb)[:28] for lb in (args.get("labels") or [])[:20]]
        raw_vals = (args.get("values") or [])[:20]
        unit = str(args.get("unit") or "").strip()[:12]

        if not labels or len(labels) != len(raw_vals):
            return json.dumps({"error": "Informe 'labels' e 'values' com a mesma quantidade de itens (1 a 20)."})

        values = [self._to_float(v, 0.0) for v in raw_vals]
        if chart_type == "pie" and sum(max(0.0, v) for v in values) <= 0:
            return json.dumps({"error": "Gráfico de pizza exige ao menos um valor positivo."})
        svg_str = self._build_chart_svg(chart_type, title, labels, values, unit)
        filename = _safe_filename(title, "svg")
        att = self._save_chat_attachment(filename, svg_str.encode("utf-8"), "image/svg+xml")
        img_url = f"/web/content/{att.id}"
        dl_url = f"{img_url}?download=true"
        return json.dumps({
            "attachment_id": att.id,
            "filename": filename,
            "image_markdown": f"![{title}]({img_url})",
            "download_link": f"[Baixar gráfico SVG]({dl_url})",
        }, ensure_ascii=False)

    @staticmethod
    def _build_chart_svg(chart_type: str, title: str, labels: list[str], values: list[float], unit: str) -> str:
        w, h = 680, 360
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            'style="font-family:system-ui,-apple-system,sans-serif;background:#ffffff;border-radius:10px;">',
            f'<text x="24" y="30" font-size="16" font-weight="700" fill="#1e293b">{escape(title)}</text>',
        ]
        n = len(labels)

        if chart_type == "pie":
            total = sum(max(0.0, v) for v in values) or 1.0
            cx, cy, r = 175, 200, 115
            import math
            angle = -math.pi / 2
            for idx, (lb, val) in enumerate(zip(labels, values)):
                frac = max(0.0, val) / total
                if frac <= 0:
                    continue
                color = CHART_COLORS[idx % len(CHART_COLORS)]
                if frac >= 0.9999:
                    parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{color}"/>')
                else:
                    a2 = angle + frac * 2 * math.pi
                    x1, y1 = cx + r * math.cos(angle), cy + r * math.sin(angle)
                    x2, y2 = cx + r * math.cos(a2), cy + r * math.sin(a2)
                    large = 1 if frac > 0.5 else 0
                    parts.append(
                        f'<path d="M {cx} {cy} L {x1:.1f} {y1:.1f} A {r} {r} 0 {large} 1 {x2:.1f} {y2:.1f} Z" '
                        f'fill="{color}" stroke="#ffffff" stroke-width="2"/>'
                    )
                    angle = a2
                ly = 70 + idx * 22
                if ly < h - 16:
                    pct = frac * 100
                    parts.append(f'<rect x="330" y="{ly - 11}" width="12" height="12" rx="3" fill="{color}"/>')
                    parts.append(
                        f'<text x="348" y="{ly}" font-size="12" fill="#334155">'
                        f'{escape(lb)} — {_fmt_br(val, unit)} ({pct:.1f}%)</text>'
                    )
        else:
            pad_l, pad_r, pad_t, pad_b = 75, 24, 56, 82 if n > 8 else 64
            cw, ch = w - pad_l - pad_r, h - pad_t - pad_b
            max_v = max([abs(v) for v in values] + [1.0])
            parts.append(f'<line x1="{pad_l}" y1="{pad_t + ch}" x2="{w - pad_r}" y2="{pad_t + ch}" stroke="#cbd5e1"/>')
            for g in (0.25, 0.5, 0.75, 1.0):
                gy = pad_t + ch * (1 - g)
                parts.append(f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{w - pad_r}" y2="{gy:.1f}" stroke="#f1f5f9"/>')
                parts.append(f'<text x="{pad_l - 8}" y="{gy + 4:.1f}" text-anchor="end" font-size="10" fill="#64748b">{_fmt_br(max_v * g, "")}</text>')

            step = cw / max(n, 1)
            def _x_label(x_pos: float, text_val: str) -> str:
                ly = pad_t + ch + 18
                if n > 8:
                    return (
                        f'<text x="{x_pos:.1f}" y="{ly}" text-anchor="end" '
                        f'transform="rotate(-25 {x_pos:.1f} {ly})" font-size="10" fill="#475569">{escape(text_val[:14])}</text>'
                    )
                return f'<text x="{x_pos:.1f}" y="{ly}" text-anchor="middle" font-size="10" fill="#475569">{escape(text_val[:14])}</text>'

            if chart_type == "line":
                pts = []
                for idx, (lb, val) in enumerate(zip(labels, values)):
                    px = pad_l + step * (idx + 0.5)
                    py = pad_t + ch * (1 - max(0.0, val) / max_v)
                    pts.append((px, py, lb, val))
                poly = " ".join(f"{px:.1f},{py:.1f}" for px, py, _, _ in pts)
                parts.append(f'<polyline fill="none" stroke="#714b67" stroke-width="3" points="{poly}"/>')
                for idx, (px, py, lb, val) in enumerate(pts):
                    parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="#714b67" stroke="#ffffff" stroke-width="1.5"/>')
                    if n <= 8 or idx % 2 == 0:
                        parts.append(f'<text x="{px:.1f}" y="{py - 10:.1f}" text-anchor="middle" font-size="10" fill="#1e293b">{_fmt_br(val, unit)}</text>')
                    parts.append(_x_label(px, lb))
            else:
                bar_w = max(14.0, min(46.0, step * 0.62))
                for idx, (lb, val) in enumerate(zip(labels, values)):
                    bh = ch * (max(0.0, val) / max_v)
                    bx = pad_l + step * idx + (step - bar_w) / 2
                    by = pad_t + ch - bh
                    color = CHART_COLORS[idx % len(CHART_COLORS)]
                    parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="4" fill="{color}"/>')
                    if n <= 8 or idx % 2 == 0:
                        parts.append(f'<text x="{bx + bar_w / 2:.1f}" y="{by - 6:.1f}" text-anchor="middle" font-size="10" fill="#1e293b">{_fmt_br(val, unit)}</text>')
                    parts.append(_x_label(bx + bar_w / 2, lb))

        parts.append("</svg>")
        return "".join(parts)
