"""One consistent source-link format for all local Excel reports."""
from pathlib import Path


def excel_text(value):
    """Keep unsupported XML characters visible without changing JSON evidence."""
    if not isinstance(value, str):
        return value
    return "".join(c if c in "\t\n\r" or 0x20 <= ord(c) <= 0xD7FF or
                   0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF
                   else f"[U+{ord(c):04X}]" for c in value)


def link_file(cell, path, label=None):
    if label is not None:
        cell.value = label
    cell.hyperlink = Path(path).resolve().as_uri()
    cell.style = "Hyperlink"


class SourceIndex:
    def __init__(self, workbook):
        self.sheet = workbook.create_sheet("原件索引")
        self.sheet.append(["文件编号", "显示名称", "完整路径", "相关页码", "打开原件"])
        self.rows = {}

    def add(self, identity, paths, pages=()):
        for path in dict.fromkeys(paths):
            key = (identity, str(path))
            if key in self.rows:
                continue
            self.sheet.append([identity, Path(path).name, str(Path(path).resolve()),
                               "、".join(str(p) for p in sorted(set(pages))), "打开原件"])
            row = self.sheet.max_row
            link_file(self.sheet.cell(row, 5), path)
            self.rows[key] = row

    def link(self, cell, entries):
        entries = list(dict.fromkeys((identity, str(path)) for identity, path in entries))
        if not entries:
            return
        if len(entries) == 1:
            link_file(cell, entries[0][1], "打开原件")
        else:
            row = self.rows.get(entries[0])
            if row:
                from openpyxl.worksheet.hyperlink import Hyperlink
                cell.value = "查看原件索引"
                cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'原件索引'!A{row}")
                cell.style = "Hyperlink"
