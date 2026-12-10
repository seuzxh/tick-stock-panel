# 文档网站维护

文档站使用 MkDocs Material，内容来自 `docs/`，包含搜索、浅色和深色主题、页面目录及 Mermaid 图。公开地址为 <https://seuzxh.github.io/tick-stock-panel/>。

## 本地预览

使用 Python 3.11，在隔离环境中安装依赖并运行：

```bash
pip install -r requirements-docs.txt
mkdocs serve
```

构建命令为 `mkdocs build --clean`，产物位于被 Git 忽略的 `site/`。Markdown 是唯一文档来源，不直接编辑生成的 HTML。

## 发布

`seuzxh/tick-stock-panel` 仓库的 `feat/gxquotes-default` 分支更新文档或构建配置后，`Documentation Pages` 工作流自动构建并部署。仓库 Pages 的发布来源应选择 GitHub Actions。其他仓库不会自动执行该部署，避免影响上游。GXQuotes 开发分支合入 `main` 后，应同步将工作流触发分支和 `mkdocs.yml` 的编辑链接改为 `main`。

部署前在本地检查构建结果；部署失败时检查 Actions 的 build 和 deploy 日志。站点回滚应通过源分支恢复相应文档提交并重新构建，不直接改生成产物。

## 导航与链接

导航在 `mkdocs.yml` 的 `nav` 中按文档用途维护，与实际目录一致：产品、需求、架构、技术方案、开发、部署运维、调研与历史、验证与验收。每类有独立 `README.md` 索引，Tivelo、GXQuotes、源码导读等作为分类下的专题。

新增页面应同时加入对应分类索引与网站导航。`scripts/docs/site_hooks.py` 将尚未编入导航的 Markdown 放入“其他文档”，仅作为遗漏保护，不替代正式分类。专题首页使用 `navigation.indexes`，点击分类或专题即可进入其索引。

移动文档时同步修复仓库相对链接、代码中的文档路径和导航，并在 `scripts/docs/redirects.json` 记录旧、新 Markdown 路径（相对于 `docs/`）。构建 hook 在旧网站地址生成跳转页，适配目录式与 `.html` 式地址；浏览器脚本保留查询参数及章节锚点，禁用脚本时仍可跳转到新页面。目标缺失或旧地址会覆盖现有页面时构建失败。历史图表及附件随专题迁移并保留内容字节。Git 仓库旧路径由历史版本追溯，跳转仅兼容已发布的网站页面。

清单使用 Markdown 任务列表，网站启用 `pymdownx.tasklist` 显示勾选状态。Archify 的 HTML、SVG、JSON 保持相对链接并随站点发布：HTML 可独立打开交互查看，SVG 嵌入正文，JSON 可供其他 agent 下载复用。更新图表时保留相应源码 JSON 和验证摘要。

Archify 的 HTML／SVG 保持生成器原始字节，以便核对 `verification.json` 中的摘要；`.gitattributes` 仅对这两类生成文件豁免行尾空白检查。Markdown、编辑源 JSON 和脚本仍执行正常检查。

`docs` 内的相对链接由 MkDocs 转为站内地址；指向仓库其他目录的 Markdown 链接由构建 hook 转到 GitHub，图片使用对应原始文件地址。代码块中的示例不改写。SQL、JSON 等参考文件随文档一起提供。

不要将运行数据、密钥或个人文件放入发布目录。已有 `docs/zhihu/` 私人目录不应加入 Git；部署只使用仓库检出的文件。
