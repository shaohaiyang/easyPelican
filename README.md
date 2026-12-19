# easyPelican

将 Markdown / HTML / TXT / DOCX 文章批量转换为 Pelican 博客可识别的 Markdown（自动生成 metadata）。

## 功能

- 从文件名提取日期（`YYYYMMDD-标题`）
- 自动提取标题、生成 slug、摘要、分类与标签
- HTML 转 Markdown（保留表格/代码块/图片链接，自动修复表格空行）
- DOCX（段落/表格）转 Markdown
- 复制本地相对路径图片到 `content/images/<slug>/` 并改写链接
- 增量导入：源文件未变化则跳过（基于 sha256 状态文件）
- 支持 `--dry-run` / `--force` / `--status draft` / 导入为 page

## 安装

```bash
pip install -r requirements.txt
```

## 使用

```bash
# 导入单篇/多篇
python scripts/import_article.py /path/to/post.md /path/to/page.html

# 扫描目录批量导入（默认不递归）
python scripts/import_article.py --all --source ~/Documents/posts

# 递归扫描 + 预览
python scripts/import_article.py --all --recursive --source ~/Documents/posts --dry-run

# 导入为独立页面
python scripts/import_article.py --kind page --output content/pages about.md
```

可选环境变量：

- `PELICAN_AUTHOR`：默认作者（默认 `Author`）
- `PELICAN_IMPORT_SOURCE`：`--source` 的默认值

## 目录约定

脚本按自身位置定位项目根目录（`scripts/` 的上一级）：

- 文章输出：`content/articles/`
- 页面输出：`content/pages/`
- 图片输出：`content/images/<slug>/`
- 导入状态：`content/.import-state.json`

## 内容脱敏

`scripts/content_sanitizer.py` 提供可选的文本脱敏/替换（默认规则可按需修改）：

```bash
python scripts/content_sanitizer.py content/articles
python scripts/content_sanitizer.py --check content/articles
```
