import math
import re
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZipFile, ZIP_DEFLATED


MAX_ROWS = 1048576
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def column_name(index):
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def cell(value, reference, header=False):
    style = ' s="1"' if header else ""
    if value is None:
        return f'<c r="{reference}"{style}/>'
    if type(value) in (int, float) and math.isfinite(value) and abs(value) < 10**15:
        return f'<c r="{reference}"{style}><v>{value}</v></c>'
    # Inline strings keep names/errors beginning with "=" from becoming formulas.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", str(value))[:32767]
    return f'<c r="{reference}" t="inlineStr"{style}><is><t xml:space="preserve">{escape(text)}</t></is></c>'


def write_workbook(destination, sheets):
    """Write an XLSX with streamed rows, splitting sheets at Excel's row limit."""
    names = []
    with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
        for title, headers, rows in sheets:
            iterator = iter(rows)
            sentinel = object()
            next_row = next(iterator, sentinel)
            part = 0
            while True:
                part += 1
                name = title if part == 1 else f"{title[:25]} {part}"
                names.append(name)
                with archive.open(f"xl/worksheets/sheet{len(names)}.xml", "w", force_zip64=True) as stream:
                    def write(text):
                        stream.write(text.encode("utf-8"))

                    write(f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{NS}">')
                    write('<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>')
                    for index, header in enumerate(headers, 1):
                        width = 90 if header in ("Message", "Value") else 38 if "name" in header.lower() else 24
                        write(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>')
                    write("</cols><sheetData>")
                    row_number = 1
                    write('<row r="1">' + "".join(cell(v, f"{column_name(i)}1", True) for i, v in enumerate(headers, 1)) + "</row>")
                    while next_row is not sentinel and row_number < MAX_ROWS:
                        row_number += 1
                        write(f'<row r="{row_number}">' + "".join(
                            cell(v, f"{column_name(i)}{row_number}") for i, v in enumerate(next_row, 1)
                        ) + "</row>")
                        next_row = next(iterator, sentinel)
                    write(f'</sheetData><autoFilter ref="A1:{column_name(len(headers))}{row_number}"/></worksheet>')
                if next_row is sentinel:
                    break

        archive.writestr("[Content_Types].xml",
                         '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         '<Default Extension="xml" ContentType="application/xml"/>'
                         '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                         '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                         + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, len(names) + 1)) + "</Types>")
        archive.writestr("_rels/.rels",
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr("xl/workbook.xml",
                         f'<workbook xmlns="{NS}" xmlns:r="{REL_NS}"><sheets>' + "".join(
                             f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>'
                             for i, name in enumerate(names, 1)
                         ) + "</sheets></workbook>")
        archive.writestr("xl/_rels/workbook.xml.rels",
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(
                             f'<Relationship Id="rId{i}" Type="{REL_NS}/worksheet" Target="worksheets/sheet{i}.xml"/>'
                             for i in range(1, len(names) + 1)
                         ) + f'<Relationship Id="rId{len(names) + 1}" Type="{REL_NS}/styles" Target="styles.xml"/></Relationships>')
        archive.writestr("xl/styles.xml",
                         f'<styleSheet xmlns="{NS}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts>'
                         '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF1763D4"/><bgColor indexed="64"/></patternFill></fill></fills>'
                         '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                         '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs>'
                         '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
