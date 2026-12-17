# -*- coding: utf-8 -*-
"""生成 HTML 示例报告（用于交付样例与效果核对）。

用法：
    python tools/make_sample_html.py [报文] [输出] [最多信息体]
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from app import engine  # noqa: E402
from app.pointtable import PointTable, discover_tables  # noqa: E402
from app import paths  # noqa: E402


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        ROOT, "samples", "test_104.log")
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        ROOT, "samples", "示例_解析结果.html")
    limit = int(sys.argv[3]) if len(sys.argv) > 3 else 3000

    found = discover_tables(paths.table_dirs())
    table = PointTable(found[0]) if found else None
    opts = engine.Options(table=table)
    result = engine.parse_file(src, opts)
    engine.write_html([result], dst, opts, max_objects=limit)
    size = os.path.getsize(dst)
    print("示例 HTML：%s（%.1f MB，%d 帧 / %d 信息体）" % (
        dst, size / 1048576.0, len(result.frames), sum(result.cat_objects.values())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
