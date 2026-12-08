# GitHub Pages 网站

网站源文件在 `site/`，使用原生 HTML、CSS 和 SVG，不需要 Node、Python 网站框架或外部 CDN。GitHub Actions 会把当前开发者手册复制到网站目录，发布后可直接下载 PDF。

## 本地预览

在项目根目录执行：

```powershell
New-Item -ItemType Directory -Force _site | Out-Null
Copy-Item -Recurse -Force site\* _site\
Copy-Item -LiteralPath 'manual book\Y-Developer-Manual.pdf' -Destination _site\manual.pdf -Force
python -m http.server 8000 --directory _site
```

打开 `http://localhost:8000/`。Linux 或 macOS 可以用 `mkdir -p _site && cp -R site/. _site/`，再复制 PDF 并启动同一个 Python HTTP 服务。

## 发布

1. 在仓库 **Settings → Pages → Build and deployment** 中把 **Source** 设为 **GitHub Actions**。
2. 将网站和 `.github/workflows/pages.yml` 合入默认分支 `add_struct`。之后每次修改网站、部署工作流或手册 PDF，Actions 都会重新构建并发布。
3. 网站地址为 `https://youshengithub.github.io/y_compiler/`。合并前的功能分支不会自动部署到公开站点。

工作流使用 Pages artifact 发布：构建任务上传静态文件，独立的部署任务取得 `pages: write` 与 `id-token: write` 权限。详细设置见 [GitHub Pages 发布源说明](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site) 和 [自定义 Actions 工作流](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages)。
