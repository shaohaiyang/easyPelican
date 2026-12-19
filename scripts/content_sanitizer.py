#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布内容匿名化：真名替换、公司/品牌名转拼音。

- 真实姓名 -> 海洋@悟空
- 公司名、品牌名：按 REPLACEMENTS 转为拼音
- Markdown/HTML 中的 http(s) URL 会保留原样，避免来源链接失效
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

# 长词放前面，避免短词先替换后破坏长词
REPLACEMENTS: list[tuple[str, str]] = [
    # 真名
    ("邵" + "海杨", "海洋@悟空"),
    ("ShaoHaiyang", "HaiyangWukong"),
    ("shao haiyang", "haiyang wukong"),
    # 明确要求匿名的公司/品牌
    ("神汽机器人商城", "shenqi jiqiren shangcheng"),
    ("神汽链", "shenqilian"),
    ("神汽", "shenqi"),
    ("墨甲机器人", "mojia jiqiren"),
    ("墨甲", "mojia"),
    # 机器人公司/品牌
    ("宇树 Unitree", "yushu"),
    ("宇树 unitree", "yushu"),
    ("宇树", "yushu"),
    ("Unitree", "yushu"),
    ("启元机器人", "qiyuan jiqiren"),
    ("启元", "qiyuan"),
    ("高擎", "gaoqing"),
    ("Hightorque", "gaoqing"),
    ("松延动力", "songyan dongli"),
    ("松延", "songyan"),
    ("越疆 DOBOT", "yuejiang"),
    ("越疆", "yuejiang"),
    ("DOBOT", "yuejiang"),
    ("智元酷拓", "zhiyuan kuotuo"),
    ("智元", "zhiyuan"),
    ("云深处", "yunshenchu"),
    ("海康", "haikang"),
    ("众擎", "zhongqing"),
    ("优必选", "youbixuan"),
    ("傅利叶", "fuliye"),
    ("星尘智能", "xingchen zhineng"),
    ("银河通用", "yinhe tongyong"),
    ("星动纪元", "xingdong jiyuan"),
    ("逐际动力", "zhuji dongli"),
    ("开普勒", "kaipule"),
    ("乐聚", "leju"),
    ("达闼", "data"),
    ("大疆", "dajiang"),
    ("科大讯飞", "keda xunfei"),
    ("商汤", "shangtang"),
    ("旷视", "kuangshi"),
    ("智谱", "zhipu"),
    ("月之暗面", "yuezhi anmian"),
    # 互联网/云厂商
    ("阿里云", "aliyun"),
    ("腾讯云", "tengxunyun"),
    ("腾讯", "tengxun"),
    ("阿里", "ali"),
    ("字节跳动", "zijietiaodong"),
    ("字节", "zijie"),
    ("抖音", "douyin"),
    ("快手", "kuaishou"),
    ("美团", "meituan"),
    ("京东", "jingdong"),
    ("百度", "baidu"),
    ("华为", "huawei"),
    ("小米", "xiaomi"),
    ("特斯拉", "tesila"),
    ("小鹏", "xiaopeng"),
    ("蔚来", "weilai"),
    ("蜻蜓FM", "qingtingFM"),
    ("又拍云", "youpaiyun"),
    ("UPYUN", "youpaiyun"),
    ("慧星云", "huixingyun"),
    ("DeepSeek", "shenduqiusuo"),
]

URL_RE = re.compile(r"""(https?://[^\s)\]>"'，。；、]+|www\.[^\s)\]>"'，。；、]+)""", re.IGNORECASE)


def sanitize_text(text: str) -> str:
    """替换 URL 之外的文本；URL 原样保留。"""
    parts = URL_RE.split(text)
    for index in range(0, len(parts), 2):
        part = parts[index]
        for old, new in REPLACEMENTS:
            part = part.replace(old, new)
        # “宇树 Unitree”等组合替换后可能变成 “yushu yushu”，统一去重
        part = re.sub(
            r"\b(yushu|qiyuan|gaoqing|songyan|yuejiang|zhiyuan|yunshenchu|"
            r"aliyun|tengxunyun|youpaiyun)\s+\1\b",
            r"\1",
            part,
            flags=re.IGNORECASE,
        )
        parts[index] = part
    return "".join(parts)


def sanitize_file(path: Path) -> bool:
    original = path.read_text(encoding="utf-8")
    updated = sanitize_text(original)
    if updated != original:
        path.write_text(updated, encoding="utf-8")
        return True
    return False


def iter_targets(paths: list[Path]) -> list[Path]:
    targets: list[Path] = []
    for path in paths:
        if path.is_dir():
            targets.extend(
                p for p in path.rglob("*")
                if p.is_file() and p.suffix.lower() in {".md", ".html", ".htm", ".txt"}
            )
        elif path.is_file():
            targets.append(path)
    return sorted(set(targets))


def main() -> int:
    parser = argparse.ArgumentParser(description="发布内容匿名化工具")
    parser.add_argument("paths", nargs="+", type=Path, help="要处理的文件或目录")
    parser.add_argument("--check", action="store_true", help="只检查，不修改")
    args = parser.parse_args()

    changed = 0
    for path in iter_targets([p.resolve() for p in args.paths]):
        try:
            original = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        updated = sanitize_text(original)
        if updated != original:
            changed += 1
            print(f"[{'需替换' if args.check else '已替换'}] {path}")
            if not args.check:
                path.write_text(updated, encoding="utf-8")
    print(f"处理完成：{changed} 个文件{'需要替换' if args.check else '已更新'}。")
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
