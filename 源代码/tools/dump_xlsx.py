# -*- coding: utf-8 -*-
"""Minimal xlsx dumper (stdlib only) for exploring point tables."""
import sys, zipfile, re
import xml.etree.ElementTree as ET

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
RNS = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'


def col_to_idx(ref):
    m = re.match(r'([A-Z]+)', ref)
    if not m:
        return 0
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def read_workbook(path):
    z = zipfile.ZipFile(path)
    shared = []
    if 'xl/sharedStrings.xml' in z.namelist():
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        for si in root.findall(NS + 'si'):
            shared.append(''.join(t.text or '' for t in si.iter(NS + 't')))
    wb = ET.fromstring(z.read('xl/workbook.xml'))
    rels = ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
    relmap = {r.get('Id'): r.get('Target') for r in rels}
    sheets = []
    for sh in wb.find(NS + 'sheets'):
        name = sh.get('name')
        rid = sh.get(RNS + 'id')
        target = relmap.get(rid, '').replace('\\', '/')
        target = target.lstrip('/')
        if target.startswith('xl/'):
            pass
        elif target.startswith('worksheets') or target.startswith('chartsheets'):
            target = 'xl/' + target
        else:
            target = 'xl/' + target
        sheets.append((name, target))
    out = []
    for name, target in sheets:
        root = ET.fromstring(z.read(target))
        rows = []
        for row in root.iter(NS + 'row'):
            cells = {}
            for c in row.findall(NS + 'c'):
                ref = c.get('r') or ''
                t = c.get('t')
                v = c.find(NS + 'v')
                isnode = c.find(NS + 'is')
                if t == 's' and v is not None:
                    val = shared[int(v.text)]
                elif t == 'inlineStr' and isnode is not None:
                    val = ''.join(x.text or '' for x in isnode.iter(NS + 't'))
                elif v is not None:
                    val = v.text
                else:
                    val = ''
                cells[col_to_idx(ref)] = val
            if cells:
                width = max(cells) + 1
                rows.append([cells.get(i, '') for i in range(width)])
        out.append((name, rows))
    return out


if __name__ == '__main__':
    path = sys.argv[1]
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    for name, rows in read_workbook(path):
        print('=' * 20, name, f'rows={len(rows)}')
        for r in rows[:limit]:
            print(' | '.join((x or '').replace('\n', ' ')[:40] for x in r))
