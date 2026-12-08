# GitHub Pages 网站

网站入口和静态资源放在仓库根目录的 `docs/`：`index.html`、`style.css` 和 `mark.svg`。页面使用原生 HTML、CSS 和 SVG，不需要 Node、Python 网站框架或外部 CDN。GitHub Actions 从 `docs/` 取出网站文件，并把当前开发者手册复制到发布目录，发布后可直接下载 PDF。

## 本地预览

在项目根目录执行：

```powershell
New-Item -ItemType Directory -Force _site | Out-Null
Copy-Item -LiteralPath docs\index.html -Destination _site\index.html -Force
Copy-Item -LiteralPath docs\style.css -Destination _site\style.css -Force
Copy-Item -LiteralPath docs\mark.svg -Destination _site\mark.svg -Force
Copy-Item -LiteralPath 'manual book\Y-Developer-Manual.pdf' -Destination _site\manual.pdf -Force
python -m http.server 8000 --directory _site
```

打开 `http://localhost:8000/`。Linux 或 macOS 可以执行：

```sh
mkdir -p _site
cp docs/index.html docs/style.css docs/mark.svg _site/
cp "manual book/Y-Developer-Manual.pdf" _site/manual.pdf
python -m http.server 8000 --directory _site
```

## 发布

1. 在仓库 **Settings → Pages → Build and deployment** 中把 **Source** 设为 **GitHub Actions**。
2. 将 `docs/index.html`、配套资源和 `.github/workflows/pages.yml` 合入默认分支 `add_struct`。之后每次修改网站资源、部署工作流或手册 PDF，Actions 都会重新构建并发布。
3. 网站地址为 `https://youshengithub.github.io/y_compiler/`。合并前的功能分支不会自动部署到公开站点。

工作流使用 Pages artifact 发布：构建任务从 `docs/` 复制网站入口和资源，附上 PDF 后上传静态文件，独立的部署任务取得 `pages: write` 与 `id-token: write` 权限。GitHub Pages 的“从分支部署”模式也支持选择仓库根目录或 `/docs`；本项目选用 Actions 模式，仓库中的网页源文件仍位于 `/docs`。详细设置见 [GitHub Pages 发布源说明](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site) 和 [自定义 Actions 工作流](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages)。
